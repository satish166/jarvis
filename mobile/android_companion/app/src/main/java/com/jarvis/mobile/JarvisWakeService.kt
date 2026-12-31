package com.jarvis.mobile

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat

class JarvisWakeService : Service() {

    companion object {
        const val CHANNEL_ID = "jarvis_wake_channel"
        const val WAKE_ALERT_CHANNEL_ID = "jarvis_wake_alert_channel"
        const val NOTIF_ID = 4041
        const val EXTRA_WAKE_TRIGGERED = "jarvis_wake_triggered"
        const val EXTRA_WAKE_COMMAND = "jarvis_wake_command"

        private val WAKE_PHRASES = listOf(
            "hey jarvis",
            "suno jarvis",
            "jarvis suno",
            "ok jarvis",
            "hi jarvis",
            "hello jarvis",
        )

        @Volatile
        var isRunning: Boolean = false
            private set

        @Volatile
        var isUiMicActive: Boolean = false
            private set

        private var activeInstance: JarvisWakeService? = null

        fun start(context: Context) {
            val intent = Intent(context.applicationContext, JarvisWakeService::class.java)
            runCatching {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.applicationContext.startForegroundService(intent)
                } else {
                    context.applicationContext.startService(intent)
                }
            }
        }

        fun stop(context: Context) {
            context.applicationContext.stopService(Intent(context.applicationContext, JarvisWakeService::class.java))
        }

        fun setUiMicBusy(busy: Boolean) {
            isUiMicActive = busy
            activeInstance?.let { svc ->
                svc.mainHandler.post {
                    if (busy || JarvisFloatingLiveService.isRunning) {
                        svc.cancelRecognizer()
                    } else if (isRunning) {
                        svc.scheduleRestart(550L)
                    }
                }
            }
        }
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var lastTriggerMs: Long = 0L
    private var isListeningCycle: Boolean = false

    private val unlockReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                Intent.ACTION_USER_PRESENT, Intent.ACTION_SCREEN_ON -> {
                    if (!isUiMicActive && isRunning) {
                        scheduleRestart(350L)
                    }
                }
                Intent.ACTION_SCREEN_OFF -> {
                    cancelRecognizer()
                }
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        activeInstance = this
        isRunning = true
        createNotificationChannels()

        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_USER_PRESENT)
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
        }
        registerReceiver(unlockReceiver, filter)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val hasMic = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasMic) {
            stopSelf()
            return START_NOT_STICKY
        }

        val notif = buildPersistentNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        if (!isUiMicActive) {
            scheduleRestart(250L)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        isRunning = false
        if (activeInstance === this) activeInstance = null
        mainHandler.removeCallbacksAndMessages(null)
        cancelRecognizer()
        runCatching { unregisterReceiver(unlockReceiver) }
        super.onDestroy()
    }

    private fun createNotificationChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ID,
                "JARVIS Wake Listener",
                NotificationManager.IMPORTANCE_LOW
            )
        )
        nm.createNotificationChannel(
            NotificationChannel(
                WAKE_ALERT_CHANNEL_ID,
                "JARVIS Wake Activation",
                NotificationManager.IMPORTANCE_HIGH
            )
        )
    }

    private fun buildPersistentNotification(): Notification {
        val launchIntent = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        val pi = PendingIntent.getActivity(
            this, 0, launchIntent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("J.A.R.V.I.S Armed")
            .setContentText("Say \"Hey Jarvis\" or \"Suno Jarvis\" after unlock")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .setContentIntent(pi)
            .build()
    }

    private fun cancelRecognizer() {
        isListeningCycle = false
        runCatching {
            recognizer?.stopListening()
            recognizer?.cancel()
            recognizer?.destroy()
        }
        recognizer = null
    }

    private fun isMicClaimedElsewhere(): Boolean =
        isUiMicActive || JarvisFloatingLiveService.isRunning

    private fun scheduleRestart(delayMs: Long) {
        mainHandler.removeCallbacksAndMessages(null)
        mainHandler.postDelayed({
            if (isRunning && !isMicClaimedElsewhere() && !isListeningCycle) {
                startWakeListeningCycle()
            }
        }, delayMs)
    }

    private fun startWakeListeningCycle() {
        if (isMicClaimedElsewhere() || !SpeechRecognizer.isRecognitionAvailable(this)) return
        cancelRecognizer()
        isListeningCycle = true

        val rec = SpeechRecognizer.createSpeechRecognizer(this)
        recognizer = rec
        rec.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {
                isListeningCycle = false
            }

            override fun onError(error: Int) {
                isListeningCycle = false
                if (isRunning && !isMicClaimedElsewhere()) {
                    val wait = if (error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY) 1200L else 600L
                    scheduleRestart(wait)
                }
            }

            override fun onPartialResults(partialResults: Bundle?) {
                val list = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: return
                checkWakeMatches(list, fromFinal = false)
            }

            override fun onResults(results: Bundle?) {
                isListeningCycle = false
                val list = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                val handled = list != null && checkWakeMatches(list, fromFinal = true)
                if (!handled && isRunning && !isMicClaimedElsewhere()) {
                    scheduleRestart(350L)
                }
            }

            override fun onEvent(eventType: Int, params: Bundle?) {}
        })

        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
        }
        runCatching { rec.startListening(intent) }.onFailure {
            isListeningCycle = false
            scheduleRestart(1200L)
        }
    }

    private fun checkWakeMatches(candidates: List<String>, fromFinal: Boolean): Boolean {
        val now = System.currentTimeMillis()
        if (now - lastTriggerMs < 2500L) return false

        for (raw in candidates) {
            val lower = raw.lowercase().replace(Regex("\\s+"), " ").trim()
            for (phrase in WAKE_PHRASES) {
                val idx = lower.indexOf(phrase)
                if (idx >= 0) {
                    val trailing = raw.substring(idx + phrase.length).trim(' ', ',', '.', ':', '-')
                    // On partial result with plain wake word ("hey jarvis"), wait briefly or launch immediately
                    if (!fromFinal && trailing.isEmpty() && lower != phrase) {
                        continue
                    }
                    lastTriggerMs = now
                    cancelRecognizer()
                    launchJarvisHud(trailing)
                    return true
                }
            }
        }
        return false
    }

    private fun launchJarvisHud(trailingCommand: String) {
        val prefs = getSharedPreferences("jarvis_companion_prefs", MODE_PRIVATE)
        val host = prefs.getString("server_host", "") ?: ""
        val wsPort = prefs.getInt("ws_port", 8766)
        val token = prefs.getString("token", "") ?: ""
        if (host.isNotBlank() && token.isNotBlank()) {
            JarvisBridgeClient.connect(this, host, wsPort, token)
        }

        val launchIntent = Intent(this, MainActivity::class.java).apply {
            addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or
                    Intent.FLAG_ACTIVITY_SINGLE_TOP or
                    Intent.FLAG_ACTIVITY_REORDER_TO_FRONT
            )
            putExtra(EXTRA_WAKE_TRIGGERED, true)
            putExtra(EXTRA_WAKE_COMMAND, trailingCommand)
        }

        // Direct activity launch works automatically when Overlay permission or AccessibilityService is enabled
        runCatching { startActivity(launchIntent) }

        // Fallback high-priority notification in case OEM restricts background launch without Overlay permission
        val pi = PendingIntent.getActivity(
            this,
            102,
            launchIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val wakeNotif = NotificationCompat.Builder(this, WAKE_ALERT_CHANNEL_ID)
            .setContentTitle("J.A.R.V.I.S Activated")
            .setContentText(if (trailingCommand.isNotBlank()) trailingCommand else "Listening for your command...")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setFullScreenIntent(pi, true)
            .setAutoCancel(true)
            .build()
        getSystemService(NotificationManager::class.java).notify(NOTIF_ID + 1, wakeNotif)
    }
}
