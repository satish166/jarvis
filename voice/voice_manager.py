"""Voice session coordinator: QtMultimedia audio I/O, VAD capture, STT, TTS, and interruption."""

from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QByteArray, QIODevice, QObject, QThread, QTimer, Signal
from PySide6.QtMultimedia import QAudio, QAudioDevice, QAudioFormat, QAudioSink, QAudioSource, QMediaDevices

from config.settings import JarvisSettings
from voice.speech_to_text import SpeechToTextEngine, TranscriptionResult
from voice.text_to_speech import TextToSpeechEngine

logger = logging.getLogger("jarvis.voice")

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")


class SentenceAccumulator:
    """Buffers streamed LLM tokens and emits complete sentences for low-latency TTS."""

    def __init__(self, min_chars: int = 18) -> None:
        self._buffer = ""
        self._min_chars = min_chars

    def push(self, token: str) -> list[str]:
        if not token:
            return []
        self._buffer += token
        parts = _SENTENCE_SPLIT_RE.split(self._buffer)
        if len(parts) <= 1:
            return []

        ready: list[str] = []
        carry = ""
        for piece in parts[:-1]:
            candidate = f"{carry} {piece}".strip() if carry else piece.strip()
            if len(candidate) >= self._min_chars:
                ready.append(candidate)
                carry = ""
            else:
                carry = candidate
        self._buffer = f"{carry} {parts[-1]}".lstrip() if carry else parts[-1]
        return ready

    def flush(self) -> str:
        rem = self._buffer.strip()
        self._buffer = ""
        return rem


@dataclass(frozen=True)
class _TTSJob:
    gen_id: int
    text: str
    voice_name: str
    speech_speed: float


class _STTWorker(QObject):
    """Runs faster-whisper transcription off the Qt UI thread."""

    finished_result = Signal(object)
    failed = Signal(str)

    def __init__(self, engine: SpeechToTextEngine, pcm_bytes: bytes, sample_rate: int = 16000) -> None:
        super().__init__()
        self._engine = engine
        self._pcm_bytes = pcm_bytes
        self._sample_rate = sample_rate

    def run(self) -> None:
        try:
            res = self._engine.transcribe_pcm16(self._pcm_bytes, sample_rate=self._sample_rate)
            self.finished_result.emit(res)
        except Exception as exc:
            logger.error("STT worker failed: %s", exc)
            self.failed.emit(str(exc))


class VoiceManager(QObject):
    """Coordinates real microphone input, VAD, faster-whisper STT, and interruptible Piper TTS."""

    devices_changed = Signal(list, list)
    listening_changed = Signal(bool)
    transcribing_changed = Signal(bool)
    speaking_changed = Signal(bool)
    muted_changed = Signal(bool)
    input_level_changed = Signal(float)
    output_level_changed = Signal(float)
    transcript_ready = Signal(str, str)
    audio_captured = Signal(bytes, int)
    barge_in_detected = Signal()
    speech_finished = Signal()
    status_message = Signal(str)
    error_occurred = Signal(str)

    _pcm_ready = Signal(int, bytes, int)
    _synth_done = Signal(int)
    _tts_error = Signal(int, str)

    def __init__(
        self,
        settings: JarvisSettings,
        stt_engine: SpeechToTextEngine | None = None,
        tts_engine: TextToSpeechEngine | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._stt = stt_engine or SpeechToTextEngine(model_size=settings.stt_model)
        self._tts = tts_engine or TextToSpeechEngine(default_voice=settings.voice_name, jarvis_fx=settings.jarvis_voice_fx)

        self._media_devices = QMediaDevices(self)
        self._media_devices.audioInputsChanged.connect(self._on_devices_updated)
        self._media_devices.audioOutputsChanged.connect(self._on_devices_updated)

        self._muted = False
        self._voice_session_active = False
        self._direct_audio_mode = False
        self._listening = False
        self._transcribing = False
        self._speaking = False

        # Audio capture state (16 kHz mono int16)
        self._audio_source: QAudioSource | None = None
        self._capture_io: QIODevice | None = None
        self._barge_source: QAudioSource | None = None
        self._barge_io: QIODevice | None = None
        self._barge_channels = 1
        self._barge_pre_roll: deque[bytes] = deque(maxlen=10)
        self._barge_voice_frames = 0
        self._current_output_rms = 0.0
        self._pre_roll: deque[bytes] = deque(maxlen=12)
        self._speech_chunks: list[bytes] = []
        self._speech_active = False
        self._consecutive_voice_frames = 0
        self._silence_started_at: float | None = None
        self._utterance_started_at: float = 0.0
        self._stt_thread: QThread | None = None
        self._stt_worker: _STTWorker | None = None

        # Audio playback & Piper worker state
        self._audio_sink: QAudioSink | None = None
        self._playback_io: QIODevice | None = None
        self._sink_rate: int = 0
        self._pending_playback = bytearray()
        self._speech_gen_id = 0
        self._synth_active_jobs = 0
        self._stop_event = threading.Event()
        self._tts_queue: queue.Queue[_TTSJob | None] = queue.Queue()
        self._tts_thread_stop = False

        self._pcm_ready.connect(self._on_pcm_ready)
        self._synth_done.connect(self._on_synth_done)
        self._tts_error.connect(self._on_tts_error)

        self._playback_pump = QTimer(self)
        self._playback_pump.setInterval(20)
        self._playback_pump.timeout.connect(self._pump_playback_buffer)

        self._tts_thread = threading.Thread(target=self._tts_worker_loop, name="JarvisTTSWorker", daemon=True)
        self._tts_thread.start()

        # Quietly pre-warm neural TTS in background so first spoken reply has zero cold-start delay
        self._tts_warmup_thread: threading.Thread | None = None
        if hasattr(self._tts, "warm_up") and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            self._tts_warmup_thread = threading.Thread(
                target=self._tts.warm_up,
                name="JarvisTTSWarmup",
                daemon=True,
            )
            self._tts_warmup_thread.start()

    # --- Device Discovery ---

    def available_input_names(self) -> list[str]:
        return [d.description() for d in self._media_devices.audioInputs()]

    def available_output_names(self) -> list[str]:
        return [d.description() for d in self._media_devices.audioOutputs()]

    def has_real_microphone(self) -> bool:
        return len(self._media_devices.audioInputs()) > 0

    def has_real_speaker(self) -> bool:
        outputs = self._media_devices.audioOutputs()
        return any("dummy output" not in d.description().lower() for d in outputs)

    def _on_devices_updated(self) -> None:
        inputs = self.available_input_names()
        outputs = self.available_output_names()
        self.devices_changed.emit(inputs, outputs)
        logger.info("Audio devices updated: inputs=%s, outputs=%s", inputs, outputs)

    def _resolve_input_device(self) -> QAudioDevice | None:
        inputs = self._media_devices.audioInputs()
        if not inputs:
            return None
        pref = self._settings.microphone_device
        if pref and pref != "System Default":
            for dev in inputs:
                if pref in dev.description() or dev.description() in pref:
                    return dev
        return self._media_devices.defaultAudioInput()

    def _resolve_output_device(self) -> QAudioDevice | None:
        outputs = self._media_devices.audioOutputs()
        if not outputs:
            return None
        pref = self._settings.speaker_device
        if pref and pref != "System Default":
            for dev in outputs:
                if pref in dev.description() or dev.description() in pref:
                    return dev
        return self._media_devices.defaultAudioOutput()

    # --- Properties & Settings ---

    @property
    def stt_engine(self) -> SpeechToTextEngine:
        return self._stt

    def is_muted(self) -> bool:
        return self._muted

    def is_listening(self) -> bool:
        return self._listening

    def is_speaking(self) -> bool:
        return self._speaking

    def is_transcribing(self) -> bool:
        return self._transcribing

    def is_voice_session_active(self) -> bool:
        return self._voice_session_active

    def set_voice_session_active(self, active: bool) -> None:
        """Enable or disable continuous multi-turn voice listening."""
        self._voice_session_active = bool(active) and not self._muted

    def set_direct_audio_mode(self, enabled: bool) -> None:
        """Send captured PCM directly to multimodal LLM when True; else use local STT."""
        self._direct_audio_mode = bool(enabled)

    def finish_direct_audio(self) -> None:
        """Clear busy/transcribing state after external direct-audio inference finishes."""
        if self._transcribing:
            self._transcribing = False
            self.transcribing_changed.emit(False)

    def is_barge_in_monitoring(self) -> bool:
        return self._barge_source is not None

    def resume_continuous_listening(self, delay_ms: int = 260) -> None:
        """Re-arm mic automatically when a continuous voice session turn completes."""
        if (
            self._voice_session_active
            and not self._muted
            and not self._listening
            and not self._speaking
            and not self._transcribing
            and self._settings.continuous_voice
            and self.has_real_microphone()
        ):
            QTimer.singleShot(max(50, int(delay_ms)), self.start_listening)

    def update_settings(self, settings: JarvisSettings) -> None:
        self._settings = settings
        self._stt.set_model_size(settings.stt_model)
        self._tts.set_default_voice(settings.voice_name)
        if hasattr(self._tts, "set_jarvis_fx"):
            self._tts.set_jarvis_fx(settings.jarvis_voice_fx)

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if muted:
            self._voice_session_active = False
            self.stop_listening()
        self.muted_changed.emit(muted)
        self.status_message.emit("Microphone muted" if muted else "Microphone unmuted")

    # --- Microphone Capture + Energy VAD ---

    def toggle_voice_session(self) -> bool:
        """Toggle continuous voice conversation on/off (or interrupt if speaking)."""
        if self._speaking:
            self.interrupt_speech()
            if not self._muted and self.has_real_microphone():
                self._voice_session_active = True
                self.start_listening()
            return True

        if self._listening:
            self._voice_session_active = False
            self.stop_listening()
            return False

        if self._muted:
            self.error_occurred.emit("Microphone is muted. Unmute first to speak.")
            return False

        if not self.has_real_microphone():
            self.error_occurred.emit(
                "No active microphone detected on PipeWire/ALSA. Plug in a microphone or headset."
            )
            return False

        self._voice_session_active = self._settings.continuous_voice
        return self.start_listening()

    def start_listening(self) -> bool:
        if self._muted or self._listening or self._transcribing:
            return False
        device = self._resolve_input_device()
        if device is None or device.isNull():
            self.error_occurred.emit("No microphone input device available.")
            return False

        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)

        self._capture_sample_rate = fmt.sampleRate()
        self._capture_channels = fmt.channelCount()
        self._pre_roll.clear()
        self._speech_chunks.clear()
        self._speech_active = False
        self._consecutive_voice_frames = 0
        self._silence_started_at = None
        self._utterance_started_at = time.monotonic()

        self._stop_barge_in_monitor()
        self._audio_source = QAudioSource(device, fmt, self)
        self._capture_io = self._audio_source.start()
        if self._capture_io is None:
            self._audio_source.deleteLater()
            self._audio_source = None
            self.error_occurred.emit("Failed to open microphone audio stream.")
            return False

        self._capture_io.readyRead.connect(self._on_mic_ready_read)
        self._listening = True
        self.listening_changed.emit(True)
        self.status_message.emit(f"Listening on {device.description()}")
        return True

    def _start_barge_in_monitor(self) -> None:
        """Listen quietly for ANY human voice interruption while JARVIS is speaking."""
        if (
            self._barge_source is not None
            or self._muted
            or self._listening
            or not (self._voice_session_active or self._settings.continuous_voice)
            or not self.has_real_microphone()
            or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen"
        ):
            return
        device = self._resolve_input_device()
        if device is None or device.isNull():
            return
        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._barge_channels = max(1, fmt.channelCount())
        self._barge_pre_roll.clear()
        self._barge_voice_frames = 0
        self._barge_source = QAudioSource(device, fmt, self)
        self._barge_io = self._barge_source.start()
        if self._barge_io is None:
            self._barge_source.deleteLater()
            self._barge_source = None
            return
        self._barge_io.readyRead.connect(self._on_barge_ready_read)

    def _stop_barge_in_monitor(self) -> None:
        if self._barge_source is not None:
            self._barge_source.stop()
            self._barge_source.deleteLater()
            self._barge_source = None
        self._barge_io = None
        self._barge_voice_frames = 0

    def _on_barge_ready_read(self) -> None:
        if self._barge_io is None or not self._speaking:
            return
        raw = bytes(self._barge_io.readAll().data())
        if len(raw) < 2:
            return
        if self._barge_channels > 1:
            samples = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype=np.int16)
            trim = len(samples) - (len(samples) % self._barge_channels)
            raw = samples[:trim].reshape(-1, self._barge_channels)[:, 0].astype(np.int16).tobytes()
        self.feed_barge_in_pcm16(raw)

    def feed_barge_in_pcm16(self, pcm_bytes: bytes) -> bool:
        """Process mono 16 kHz PCM during TTS playback; interrupt on ANY human speech."""
        if not self._speaking or self._muted or len(pcm_bytes) < 2:
            return False
        samples = np.frombuffer(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)], dtype=np.int16)
        if not len(samples):
            return False
        norm = samples.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(norm * norm)))
        self._barge_pre_roll.append(pcm_bytes)

        # Dynamic echo-guard floor so speaker bleed alone doesn't trigger self-interruption
        thresh = max(0.062, self._current_output_rms * 0.58) if self._current_output_rms >= 0.025 else 0.036
        if rms >= thresh:
            self._barge_voice_frames += 1
        else:
            self._barge_voice_frames = 0

        if self._barge_voice_frames < 2:
            return False

        saved_pre_roll = list(self._barge_pre_roll)
        self._barge_pre_roll.clear()
        self._barge_voice_frames = 0
        self.interrupt_speech()
        self._voice_session_active = True
        self.barge_in_detected.emit()
        self.status_message.emit("Interrupted by your voice — Listening")
        if self.has_real_microphone() and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            if self.start_listening() and saved_pre_roll:
                self._speech_chunks = list(saved_pre_roll)
                self._pre_roll.clear()
                self._speech_active = True
                self._silence_started_at = None
                self._utterance_started_at = time.monotonic()
        return True

    def stop_listening(self) -> None:
        if self._audio_source is not None:
            self._audio_source.stop()
            self._audio_source.deleteLater()
            self._audio_source = None
        self._capture_io = None
        if self._listening:
            self._listening = False
            self.input_level_changed.emit(0.0)
            self.listening_changed.emit(False)

    def finish_utterance_now(self) -> None:
        """Manually commit buffered microphone audio to STT immediately."""
        if not self._listening:
            return
        pcm = b"".join(self._speech_chunks) if self._speech_chunks else b"".join(self._pre_roll)
        self.stop_listening()
        if pcm:
            self._run_stt(pcm, getattr(self, "_capture_sample_rate", 16000))

    def _on_mic_ready_read(self) -> None:
        if self._capture_io is None or not self._listening:
            return
        raw_qbytes: QByteArray = self._capture_io.readAll()
        raw = bytes(raw_qbytes.data())
        if len(raw) < 2:
            return

        samples = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype=np.int16)
        if getattr(self, "_capture_channels", 1) > 1:
            channels = self._capture_channels
            trim = len(samples) - (len(samples) % channels)
            samples = samples[:trim].reshape(-1, channels)[:, 0]
            raw = samples.astype(np.int16).tobytes()

        norm = samples.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(norm * norm))) if len(norm) else 0.0
        self.input_level_changed.emit(min(1.0, rms * 5.5))

        now = time.monotonic()
        if not self._speech_active:
            self._pre_roll.append(raw)
            if rms >= 0.024:
                self._consecutive_voice_frames += 1
                if self._consecutive_voice_frames >= 2:
                    self._speech_active = True
                    self._silence_started_at = None
                    self._utterance_started_at = now
                    self._speech_chunks.extend(self._pre_roll)
                    self._pre_roll.clear()
            else:
                self._consecutive_voice_frames = 0
            return

        # Currently capturing speech
        self._speech_chunks.append(raw)
        if rms >= 0.018:
            self._silence_started_at = None
        else:
            if self._silence_started_at is None:
                self._silence_started_at = now
            elif (now - self._silence_started_at) >= 0.55:
                self._commit_captured_speech()
                return

        if (now - self._utterance_started_at) >= 15.0:
            self._commit_captured_speech()

    def _commit_captured_speech(self) -> None:
        pcm = b"".join(self._speech_chunks)
        rate = getattr(self, "_capture_sample_rate", 16000)
        self.stop_listening()
        if self._direct_audio_mode and pcm:
            self._transcribing = True
            self.transcribing_changed.emit(True)
            self.audio_captured.emit(pcm, rate)
            return
        self._run_stt(pcm, rate)

    def _run_stt(self, pcm_bytes: bytes, sample_rate: int) -> None:
        if self._transcribing:
            return
        self._transcribing = True
        self.transcribing_changed.emit(True)

        thread = QThread(self)
        worker = _STTWorker(self._stt, pcm_bytes, sample_rate=sample_rate)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished_result.connect(self._on_stt_result)
        worker.failed.connect(self._on_stt_failed)
        worker.finished_result.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_stt_refs)
        self._stt_thread = thread
        self._stt_worker = worker
        thread.start()

    def _clear_stt_refs(self) -> None:
        self._stt_thread = None
        self._stt_worker = None

    def _on_stt_result(self, result: TranscriptionResult) -> None:
        self._transcribing = False
        self.transcribing_changed.emit(False)
        if result.text:
            self.transcript_ready.emit(result.text, result.language)
        else:
            self.status_message.emit("No speech recognized; standing by")
            if self._voice_session_active and not self._muted and not self._speaking:
                QTimer.singleShot(180, self.start_listening)

    def _on_stt_failed(self, err: str) -> None:
        self._transcribing = False
        self.transcribing_changed.emit(False)
        self.error_occurred.emit(f"Speech recognition failed: {err}")

    # --- Text-to-Speech Streaming & Instant Barge-In Interruption ---

    def enqueue_speech(self, text: str) -> None:
        """Queue text for local Piper TTS playback."""
        cleaned = text.strip()
        if not cleaned:
            return
        if self._listening:
            self.stop_listening()

        self._stop_event.clear()
        self._synth_active_jobs += 1
        if not self._speaking:
            self._speaking = True
            self.speaking_changed.emit(True)
            self._start_barge_in_monitor()

        self._tts_queue.put(
            _TTSJob(
                gen_id=self._speech_gen_id,
                text=cleaned,
                voice_name=self._settings.voice_name,
                speech_speed=self._settings.speech_speed,
            )
        )

    def interrupt_speech(self) -> None:
        """Immediately halt active speech synthesis and audio playback."""
        self._stop_barge_in_monitor()
        self._speech_gen_id += 1
        self._stop_event.set()
        self._synth_active_jobs = 0
        self._current_output_rms = 0.0
        self._pending_playback.clear()

        while not self._tts_queue.empty():
            try:
                self._tts_queue.get_nowait()
                self._tts_queue.task_done()
            except queue.Empty:
                break

        self._playback_pump.stop()
        if self._audio_sink is not None:
            self._audio_sink.reset()
            self._audio_sink.stop()
        self._playback_io = None

        if self._speaking:
            self._speaking = False
            self.output_level_changed.emit(0.0)
            self.speaking_changed.emit(False)
            self.status_message.emit("Speech interrupted")

    def _tts_worker_loop(self) -> None:
        while not self._tts_thread_stop:
            try:
                job = self._tts_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            if job is None:
                self._tts_queue.task_done()
                break

            try:
                if job.gen_id == self._speech_gen_id and not self._stop_event.is_set():
                    for pcm_chunk, rate in self._tts.synthesize_chunks(
                        job.text,
                        voice_name=job.voice_name,
                        speech_speed=job.speech_speed,
                        stop_event=self._stop_event,
                    ):
                        if job.gen_id != self._speech_gen_id or self._stop_event.is_set():
                            break
                        self._pcm_ready.emit(job.gen_id, pcm_chunk, rate)
            except Exception as exc:
                logger.error("Piper TTS synthesis failed: %s", exc)
                self._tts_error.emit(job.gen_id, str(exc))
            finally:
                self._synth_done.emit(job.gen_id)
                self._tts_queue.task_done()

    def _ensure_audio_sink(self, sample_rate: int) -> bool:
        if self._audio_sink is not None and self._sink_rate == sample_rate and self._playback_io is not None:
            if self._audio_sink.state() == QAudio.State.StoppedState:
                self._playback_io = self._audio_sink.start()
            return self._playback_io is not None

        if self._audio_sink is not None:
            self._audio_sink.stop()
            self._audio_sink.deleteLater()
            self._audio_sink = None
            self._playback_io = None

        device = self._resolve_output_device()
        if device is None or device.isNull():
            return False

        fmt = QAudioFormat()
        fmt.setSampleRate(sample_rate)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._audio_sink = QAudioSink(device, fmt, self)
        self._audio_sink.setBufferSize(max(16384, sample_rate))
        self._playback_io = self._audio_sink.start()
        self._sink_rate = sample_rate
        return self._playback_io is not None

    def _on_pcm_ready(self, gen_id: int, pcm_bytes: bytes, sample_rate: int) -> None:
        if gen_id != self._speech_gen_id or self._stop_event.is_set():
            return
        if not self._ensure_audio_sink(sample_rate):
            self._synth_active_jobs = 0
            self._pending_playback.clear()
            if self._speaking:
                self._speaking = False
                self.output_level_changed.emit(0.0)
                self.speaking_changed.emit(False)
            self.error_occurred.emit("Audio output stream unavailable.")
            return
        self._pending_playback.extend(pcm_bytes)
        self._pump_playback_buffer()
        if not self._playback_pump.isActive():
            self._playback_pump.start()

    def _pump_playback_buffer(self) -> None:
        if self._playback_io is not None and self._audio_sink is not None and self._pending_playback:
            free = self._audio_sink.bytesFree()
            if free > 0:
                to_write = bytes(self._pending_playback[:free])
                written = self._playback_io.write(to_write)
                if written > 0:
                    del self._pending_playback[:written]
                    samples = np.frombuffer(to_write[: written - (written % 2)], dtype=np.int16)
                    if len(samples):
                        rms = float(np.sqrt(np.mean((samples.astype(np.float32) / 32768.0) ** 2)))
                        self._current_output_rms = rms
                        self.output_level_changed.emit(min(1.0, rms * 4.5))

        if not self._pending_playback and self._synth_active_jobs <= 0:
            sink_idle = (
                self._audio_sink is None
                or self._audio_sink.state() == QAudio.State.IdleState
                or self._audio_sink.bytesFree() >= self._audio_sink.bufferSize()
            )
            if sink_idle:
                self._playback_pump.stop()
                self._stop_barge_in_monitor()
                self._current_output_rms = 0.0
                self.output_level_changed.emit(0.0)
                if self._speaking:
                    self._speaking = False
                    self.speaking_changed.emit(False)
                    self.speech_finished.emit()
                    if self._voice_session_active and not self._muted and self._settings.continuous_voice:
                        QTimer.singleShot(250, self.start_listening)

    def _on_synth_done(self, gen_id: int) -> None:
        if gen_id != self._speech_gen_id:
            return
        self._synth_active_jobs = max(0, self._synth_active_jobs - 1)
        if not self._pending_playback and self._synth_active_jobs == 0 and not self._playback_pump.isActive():
            self._playback_pump.start()

    def _on_tts_error(self, gen_id: int, err: str) -> None:
        if gen_id != self._speech_gen_id:
            return
        self.error_occurred.emit(f"TTS unavailable: {err}")

    def shutdown(self) -> None:
        """Cleanly terminate capture, playback, and background threads."""
        self._voice_session_active = False
        self._stop_barge_in_monitor()
        self.stop_listening()
        self.interrupt_speech()
        self._tts_thread_stop = True
        self._tts_queue.put(None)
        if self._stt_thread is not None and self._stt_thread.isRunning():
            self._stt_thread.quit()
            self._stt_thread.wait(1500)
        if self._tts_thread.is_alive():
            self._tts_thread.join(timeout=1.5)
        if self._tts_warmup_thread is not None and self._tts_warmup_thread.is_alive():
            self._tts_warmup_thread.join(timeout=5.0)
