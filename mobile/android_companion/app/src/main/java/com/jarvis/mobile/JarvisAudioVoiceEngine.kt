package com.jarvis.mobile

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.util.Base64
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

/**
 * Low-latency hardware-AEC microphone loop that:
 * 1) Interrupts TTS the instant the user speaks ANYTHING (true voice barge-in)
 * 2) Captures raw 16 kHz mono WAV and sends audio directly to Gemini / PC `/api/voice_chat`
 *    skipping slow on-device speech-to-text conversion.
 */
class JarvisAudioVoiceEngine(
    private val isTtsSpeaking: () -> Boolean,
    private val onBargeIn: () -> Unit,
    private val onSpeechStarted: () -> Unit,
    private val onAudioReady: (wavBytes: ByteArray) -> Unit,
    private val onLevel: ((Float) -> Unit)? = null,
    private val onUnavailable: ((String) -> Unit)? = null,
) {
    @Volatile
    private var running = false
    private var workerThread: Thread? = null

    val isRunning: Boolean
        get() = running

    @SuppressLint("MissingPermission")
    fun start(): Boolean {
        if (running) return true
        val sampleRate = 16000
        val minBuf = AudioRecord.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBuf <= 0) {
            onUnavailable?.invoke("AudioRecord unavailable on device")
            return false
        }

        val rec = runCatching {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBuf * 2, 16000 * 2),
            )
        }.getOrNull()

        if (rec == null || rec.state != AudioRecord.STATE_INITIALIZED) {
            runCatching { rec?.release() }
            onUnavailable?.invoke("Microphone stream failed to initialize")
            return false
        }

        val aec = runCatching {
            if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(rec.audioSessionId)?.apply { enabled = true } else null
        }.getOrNull()
        val ns = runCatching {
            if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(rec.audioSessionId)?.apply { enabled = true } else null
        }.getOrNull()

        running = true
        workerThread = Thread({
            val frameShorts = 640 // 40 ms @ 16 kHz
            val readBuf = ShortArray(frameShorts)
            val preRoll = ArrayDeque<ByteArray>()
            val captured = ByteArrayOutputStream()
            var capturing = false
            var voiceTicks = 0
            var bargeTicks = 0
            var silenceMs = 0L
            var captureStartMs = 0L

            try {
                rec.startRecording()
                while (running) {
                    val read = rec.read(readBuf, 0, frameShorts)
                    if (read <= 0) continue

                    var sumSq = 0.0
                    val byteBuf = ByteBuffer.allocate(read * 2).order(ByteOrder.LITTLE_ENDIAN)
                    for (i in 0 until read) {
                        val s = readBuf[i]
                        byteBuf.putShort(s)
                        val f = s / 32768.0
                        sumSq += f * f
                    }
                    val rms = sqrt(sumSq / read).toFloat()
                    onLevel?.invoke(minOf(1f, rms * 5.2f))
                    val frameBytes = byteBuf.array()

                    preRoll.addLast(frameBytes)
                    while (preRoll.size > 10) preRoll.removeFirst()

                    val now = System.currentTimeMillis()
                    if (!capturing) {
                        if (isTtsSpeaking()) {
                            // Require clear user speech over speaker echo before cutting TTS
                            if (rms >= 0.056f) {
                                bargeTicks++
                                if (bargeTicks >= 2) {
                                    bargeTicks = 0
                                    onBargeIn()
                                    captured.reset()
                                    preRoll.forEach { captured.write(it) }
                                    capturing = true
                                    silenceMs = 0L
                                    captureStartMs = now
                                    onSpeechStarted()
                                }
                            } else {
                                bargeTicks = 0
                            }
                        } else {
                            if (rms >= 0.032f) {
                                voiceTicks++
                                if (voiceTicks >= 2) {
                                    voiceTicks = 0
                                    captured.reset()
                                    preRoll.forEach { captured.write(it) }
                                    capturing = true
                                    silenceMs = 0L
                                    captureStartMs = now
                                    onSpeechStarted()
                                }
                            } else {
                                voiceTicks = 0
                            }
                        }
                    } else {
                        captured.write(frameBytes)
                        val frameMs = (read * 1000L) / sampleRate
                        if (rms >= 0.024f) {
                            silenceMs = 0L
                        } else {
                            silenceMs += frameMs
                        }

                        if (silenceMs >= 640L || (now - captureStartMs) >= 11500L) {
                            val rawPcm = captured.toByteArray()
                            captured.reset()
                            capturing = false
                            silenceMs = 0L
                            if (rawPcm.size >= 16000 * 2 / 4) {
                                onAudioReady(wrapPcm16AsWav(rawPcm, sampleRate))
                            }
                        }
                    }
                }
            } catch (_: Exception) {
            } finally {
                runCatching { rec.stop() }
                runCatching { rec.release() }
                runCatching { aec?.release() }
                runCatching { ns?.release() }
                running = false
            }
        }, "JarvisAudioVoiceLoop").apply {
            isDaemon = true
            start()
        }
        return true
    }

    fun stop() {
        running = false
        runCatching { workerThread?.interrupt() }
        workerThread = null
    }

    companion object {
        fun wrapPcm16AsWav(pcmBytes: ByteArray, sampleRate: Int = 16000): ByteArray {
            val totalDataLen = pcmBytes.size + 36
            val byteRate = sampleRate * 2
            val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
                put("RIFF".toByteArray())
                putInt(totalDataLen)
                put("WAVEfmt ".toByteArray())
                putInt(16)
                putShort(1.toShort()) // PCM
                putShort(1.toShort()) // Mono
                putInt(sampleRate)
                putInt(byteRate)
                putShort(2.toShort())
                putShort(16.toShort())
                put("data".toByteArray())
                putInt(pcmBytes.size)
            }.array()
            return header + pcmBytes
        }

        fun hasDirectVoiceBackend(context: Context): Boolean {
            val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
            val gem = prefs.getString("device_gemini_key", "")?.trim().orEmpty()
            val host = prefs.getString("server_host", "")?.trim().orEmpty()
            val token = prefs.getString("token", "")?.trim().orEmpty()
            return gem.isNotEmpty() || (host.isNotEmpty() && token.isNotEmpty())
        }

        fun encodeWavBase64(wavBytes: ByteArray): String =
            Base64.encodeToString(wavBytes, Base64.NO_WRAP)

        fun parseTurnJson(rawText: String): JSONObject {
            val cleaned = rawText.trim().removePrefix("```json").removePrefix("```").removeSuffix("```").trim()
            val start = cleaned.indexOf('{')
            val end = cleaned.lastIndexOf('}')
            if (start >= 0 && end > start) {
                runCatching { return JSONObject(cleaned.substring(start, end + 1)) }
            }
            return JSONObject().put("transcript", "").put("intent", "chat").put("reply", cleaned)
        }
    }
}
