package com.jarvis.mobile

import android.Manifest
import android.animation.ValueAnimator
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.Locale
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.math.abs
import kotlin.math.min

class JarvisFloatingLiveService : Service() {

    companion object {
        const val CHANNEL_ID = "jarvis_live_bubble_channel"
        const val NOTIF_ID = 4042
        const val ACTION_STOP = "com.jarvis.mobile.LIVE_BUBBLE_STOP"
        const val ACTION_START_LIVE = "com.jarvis.mobile.LIVE_BUBBLE_START_LIVE"
        const val ACTION_TOGGLE_SCREEN_SHARE = "com.jarvis.mobile.LIVE_BUBBLE_SCREEN_SHARE"
        const val ACTION_RUN_GOAL = "com.jarvis.mobile.LIVE_BUBBLE_RUN_GOAL"
        const val EXTRA_AUTO_LISTEN = "auto_listen"
        const val EXTRA_SCREEN_SHARE = "screen_share"
        const val EXTRA_GOAL = "goal"

        @Volatile
        var isRunning: Boolean = false
            private set

        @Volatile
        var isScreenShareActive: Boolean = false
            private set

        fun start(context: Context, autoListen: Boolean = true, screenShare: Boolean = false): Boolean {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(context)) {
                return false
            }
            val intent = Intent(context.applicationContext, JarvisFloatingLiveService::class.java).apply {
                if (autoListen) {
                    action = ACTION_START_LIVE
                    putExtra(EXTRA_AUTO_LISTEN, true)
                }
                putExtra(EXTRA_SCREEN_SHARE, screenShare)
            }
            runCatching {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.applicationContext.startForegroundService(intent)
                } else {
                    context.applicationContext.startService(intent)
                }
            }
            return true
        }

        fun stop(context: Context) {
            context.applicationContext.stopService(Intent(context.applicationContext, JarvisFloatingLiveService::class.java))
        }
    }

    private lateinit var windowManager: WindowManager
    private lateinit var orbParams: WindowManager.LayoutParams
    private lateinit var cardParams: WindowManager.LayoutParams

    private var orbView: LiveOrbView? = null
    private var cardView: LinearLayout? = null
    private var stateBadgeTxt: TextView? = null
    private var transcriptTxt: TextView? = null
    private var talkBtn: Button? = null
    private var screenShareBtn: Button? = null
    private var screenShareEnabled: Boolean = false

    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(14, TimeUnit.SECONDS)
        .build()

    private var recognizer: SpeechRecognizer? = null
    private var bargeInRecognizer: SpeechRecognizer? = null
    private var directAudioEngine: JarvisAudioVoiceEngine? = null
    private var isSpeakingTts: Boolean = false
    private var tts: TextToSpeech? = null
    private var ttsReady: Boolean = false
    private var continuousMode: Boolean = false
    private var isListening: Boolean = false
    private var cardVisible: Boolean = false
    private var orbState: String = "IDLE"
    private var pulseAnim: ValueAnimator? = null

    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "Allow 'Display over other apps' for JARVIS Live Bubble.", Toast.LENGTH_LONG).show()
            stopSelf()
            return
        }

        createNotificationChannel()
        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        isRunning = true
        JarvisWakeService.setUiMicBusy(true)
        windowManager = getSystemService(WINDOW_SERVICE) as WindowManager
        initTextToSpeech()
        buildFloatingViews()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        val goalStr = intent?.getStringExtra(EXTRA_GOAL)?.trim().orEmpty()
        if (intent?.action == ACTION_RUN_GOAL && goalStr.isNotEmpty()) {
            setScreenShareMode(true)
            setCardOpen(true)
            continuousMode = true
            ioExecutor.execute {
                val summary = JarvisLocalEngine.runLiveGoalAgent(this, goalStr) { stepMsg ->
                    setOrbUiState("THINKING", stepMsg)
                }
                mainHandler.post { speak(summary) }
            }
            return START_STICKY
        }
        val reqScreen = intent?.getBooleanExtra(EXTRA_SCREEN_SHARE, false) == true
        if (intent?.action == ACTION_TOGGLE_SCREEN_SHARE || reqScreen) {
            val next = if (intent?.action == ACTION_TOGGLE_SCREEN_SHARE) !screenShareEnabled else true
            setScreenShareMode(next)
            setCardOpen(true)
            if (next) {
                triggerScreenSuggestion()
            }
        }
        val autoListen = intent?.action == ACTION_START_LIVE || (intent?.getBooleanExtra(EXTRA_AUTO_LISTEN, false) == true)
        if (autoListen) {
            JarvisWakeService.setUiMicBusy(true)
            mainHandler.postDelayed({
                if (isRunning) {
                    setCardOpen(true)
                    if (!continuousMode && !isListening) {
                        continuousMode = true
                        startSingleListen()
                    }
                }
            }, 220L)
        }
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun dp(value: Int): Int {
        return TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value.toFloat(),
            resources.displayMetrics
        ).toInt()
    }

    private fun overlayType(): Int {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }
    }

    private fun buildFloatingViews() {
        val dm = resources.displayMetrics
        val orbSize = dp(56)

        orbParams = WindowManager.LayoutParams(
            orbSize,
            orbSize,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dm.widthPixels - orbSize - dp(12)
            y = (dm.heightPixels * 0.42f).toInt()
        }

        val orb = LiveOrbView(this)
        orbView = orb

        val touchSlop = ViewConfiguration.get(this).scaledTouchSlop
        var startX = 0
        var startY = 0
        var downRawX = 0f
        var downRawY = 0f
        var moved = false

        orb.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    startX = orbParams.x
                    startY = orbParams.y
                    downRawX = ev.rawX
                    downRawY = ev.rawY
                    moved = false
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (ev.rawX - downRawX).toInt()
                    val dy = (ev.rawY - downRawY).toInt()
                    if (abs(dx) > touchSlop || abs(dy) > touchSlop) {
                        moved = true
                    }
                    if (moved) {
                        orbParams.x = (startX + dx).coerceIn(dp(4), dm.widthPixels - orbSize - dp(4))
                        orbParams.y = (startY + dy).coerceIn(dp(24), dm.heightPixels - orbSize - dp(24))
                        runCatching { windowManager.updateViewLayout(orb, orbParams) }
                        if (cardVisible) {
                            positionCardNearOrb()
                        }
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    if (!moved) {
                        toggleCard()
                    } else {
                        // Snap horizontally to nearest screen edge like Gemini Live orb
                        val mid = (dm.widthPixels - orbSize) / 2
                        orbParams.x = if (orbParams.x < mid) dp(10) else dm.widthPixels - orbSize - dp(10)
                        runCatching { windowManager.updateViewLayout(orb, orbParams) }
                        if (cardVisible) {
                            positionCardNearOrb()
                        }
                    }
                    true
                }
                else -> false
            }
        }

        windowManager.addView(orb, orbParams)

        pulseAnim = ValueAnimator.ofFloat(0f, 1f).apply {
            duration = 1600L
            repeatCount = ValueAnimator.INFINITE
            repeatMode = ValueAnimator.REVERSE
            addUpdateListener { anim ->
                orb.pulsePhase = anim.animatedValue as Float
                orb.invalidate()
            }
            start()
        }

        val cardWidth = min(dp(264), dm.widthPixels - dp(24))
        cardParams = WindowManager.LayoutParams(
            cardWidth,
            WindowManager.LayoutParams.WRAP_CONTENT,
            overlayType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = dp(12)
            y = dp(72)
        }

        val cardBg = GradientDrawable().apply {
            setColor(Color.parseColor("#EB070D19"))
            cornerRadius = dp(16).toFloat()
            setStroke(dp(1), Color.parseColor("#6622D3EE"))
        }

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardBg
            setPadding(dp(12), dp(10), dp(12), dp(10))
            visibility = View.GONE
        }

        val topRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        val titleTxt = TextView(this).apply {
            text = "JARVIS LIVE"
            setTextColor(Color.parseColor("#E2F4FF"))
            textSize = 11.5f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroupLayoutMatchOrWrap(), 1f)
        }

        val badge = TextView(this).apply {
            text = "IDLE"
            setTextColor(Color.parseColor("#22D3EE"))
            textSize = 10f
            setPadding(dp(6), dp(2), dp(6), dp(2))
        }
        stateBadgeTxt = badge

        val hudBtn = makePillButton("HUD", "#13233C", "#67E8F9") {
            val openHud = Intent(this, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            }
            startActivity(openHud)
            setCardOpen(false)
        }

        val minBtn = makePillButton("—", "#13233C", "#9BB8D3") {
            setCardOpen(false)
        }

        topRow.addView(titleTxt)
        topRow.addView(badge)
        topRow.addView(hudBtn)
        topRow.addView(minBtn)

        val logTxt = TextView(this).apply {
            text = "Tap Talk & speak over CapCut, WhatsApp, or any app (e.g. 'Split', 'Auto captions', 'WhatsApp pe Rahul ko Hi bhejo')."
            setTextColor(Color.parseColor("#C7DCF0"))
            textSize = 11.5f
            maxLines = 4
            ellipsize = TextUtils.TruncateAt.END
            setPadding(0, dp(7), 0, dp(8))
        }
        transcriptTxt = logTxt

        val actionsRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        val tBtn = makePillButton("Talk", "#0E7490", "#FFFFFF", weight = 1f) {
            toggleLiveTalk()
        }
        talkBtn = tBtn

        val screenBtn = makePillButton("Share", "#14223B", "#67E8F9", weight = 0.9f) {
            toggleScreenShare()
        }
        screenShareBtn = screenBtn

        val exitBtn = makePillButton("Close", "#2A121C", "#FDA4AF", weight = 0.7f) {
            stopSelf()
        }

        actionsRow.addView(tBtn)
        actionsRow.addView(screenBtn)
        actionsRow.addView(exitBtn)

        card.addView(topRow)
        card.addView(logTxt)
        card.addView(actionsRow)

        cardView = card
        windowManager.addView(card, cardParams)
    }

    private fun ViewGroupLayoutMatchOrWrap(): Int = LinearLayout.LayoutParams.WRAP_CONTENT

    private fun makePillButton(
        label: String,
        bgHex: String,
        fgHex: String,
        weight: Float = 0f,
        onClick: () -> Unit,
    ): Button {
        val bg = GradientDrawable().apply {
            setColor(Color.parseColor(bgHex))
            cornerRadius = dp(10).toFloat()
            setStroke(1, Color.parseColor("#3367E8F9"))
        }
        return Button(this).apply {
            text = label
            isAllCaps = false
            textSize = 11f
            setTextColor(Color.parseColor(fgHex))
            background = bg
            minHeight = 0
            minimumHeight = dp(32)
            minWidth = 0
            minimumWidth = dp(34)
            setPadding(dp(8), dp(4), dp(8), dp(4))
            val lp = if (weight > 0f) {
                LinearLayout.LayoutParams(0, dp(32), weight).apply { setMargins(dp(3), 0, dp(3), 0) }
            } else {
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(28)).apply { setMargins(dp(4), 0, 0, 0) }
            }
            layoutParams = lp
            setOnClickListener { onClick() }
        }
    }

    private fun setCardOpen(open: Boolean) {
        cardVisible = open
        cardView?.visibility = if (open) View.VISIBLE else View.GONE
        if (open) {
            positionCardNearOrb()
        }
    }

    private fun toggleCard() {
        setCardOpen(!cardVisible)
    }

    private fun positionCardNearOrb() {
        val card = cardView ?: return
        val dm = resources.displayMetrics
        val cw = cardParams.width
        val cardH = if (card.height > 0) card.height else dp(148)
        cardParams.x = (orbParams.x - cw + dp(56)).coerceIn(dp(12), dm.widthPixels - cw - dp(12))
        val aboveY = orbParams.y - cardH - dp(8)
        val belowY = orbParams.y + dp(64)
        cardParams.y = if (aboveY >= dp(28)) aboveY else belowY.coerceAtMost(dm.heightPixels - cardH - dp(16))
        runCatching { windowManager.updateViewLayout(card, cardParams) }
    }

    private fun setOrbUiState(state: String, msg: String? = null) {
        orbState = state
        mainHandler.post {
            orbView?.state = state
            orbView?.invalidate()
            stateBadgeTxt?.text = state
            val color = when (state) {
                "LISTENING" -> "#34D399"
                "THINKING" -> "#FB7185"
                "SPEAKING" -> "#FBBF24"
                else -> "#22D3EE"
            }
            stateBadgeTxt?.setTextColor(Color.parseColor(color))
            if (!msg.isNullOrBlank()) {
                transcriptTxt?.text = msg
            }
            talkBtn?.text = if (continuousMode || isListening) "Stop Mic" else "Talk"
        }
    }

    private fun initTextToSpeech() {
        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                ttsReady = true
                tts?.language = Locale.UK
                tts?.setPitch(0.96f)
                tts?.setSpeechRate(1.01f)
                val preferred = runCatching { tts?.voices }.getOrNull()
                    ?.filter { it.locale?.language == "en" && it.locale?.country == "GB" }
                    ?.sortedByDescending { v ->
                        val n = v.name.lowercase()
                        var score = 0
                        if (n.contains("gbd") || n.contains("rjs") || n.contains("fis") || n.contains("male") || n.contains("george") || n.contains("arthur")) score += 50
                        if (!v.isNetworkConnectionRequired) score += 10
                        score
                    }?.firstOrNull()
                if (preferred != null) {
                    runCatching { tts?.voice = preferred }
                }
                tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {}
                    override fun onDone(utteranceId: String?) {
                        isSpeakingTts = false
                        mainHandler.post { stopBargeInDuringSpeech() }
                        val directActive = directAudioEngine?.isRunning == true
                        JarvisWakeService.setUiMicBusy(continuousMode || directActive)
                        if (directActive) {
                            setOrbUiState("LISTENING")
                        } else if (continuousMode && isRunning) {
                            setOrbUiState("LISTENING")
                            mainHandler.postDelayed({ startSingleListen() }, 320L)
                        } else {
                            setOrbUiState("IDLE")
                        }
                    }

                    @Deprecated("Deprecated in API 21")
                    override fun onError(utteranceId: String?) {
                        isSpeakingTts = false
                        mainHandler.post { stopBargeInDuringSpeech() }
                        JarvisWakeService.setUiMicBusy(continuousMode || directAudioEngine?.isRunning == true)
                        setOrbUiState(if (directAudioEngine?.isRunning == true) "LISTENING" else "IDLE")
                    }
                })
            }
        }
    }

    private fun stopBargeInDuringSpeech() {
        runCatching {
            bargeInRecognizer?.stopListening()
            bargeInRecognizer?.cancel()
            bargeInRecognizer?.destroy()
        }
        bargeInRecognizer = null
    }

    private fun startBargeInDuringSpeech() {
        if (!isRunning || !isSpeakingTts || !SpeechRecognizer.isRecognitionAvailable(this)) return
        stopBargeInDuringSpeech()
        mainHandler.postDelayed({
            if (!isRunning || !isSpeakingTts) return@postDelayed
            runCatching {
                val rec = SpeechRecognizer.createSpeechRecognizer(this)
                bargeInRecognizer = rec
                var cutOffSpeech = false
                var lastSpoken = ""
                rec.setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onError(error: Int) {
                        if (cutOffSpeech) {
                            cutOffSpeech = false
                            stopBargeInDuringSpeech()
                            continuousMode = true
                            val tail = lastSpoken.trim()
                            val pureStop = tail.isBlank() || Regex("^(?:ruko|ruk|stop|chup|band\\s*karo|bas\\s*karo)$", RegexOption.IGNORE_CASE).matches(tail)
                            if (!pureStop) handleVoiceCommand(tail) else startSingleListen()
                            return
                        }
                        if (isSpeakingTts && isRunning && bargeInRecognizer === rec) {
                            mainHandler.postDelayed({ if (isSpeakingTts) startBargeInDuringSpeech() }, 420L)
                        }
                    }

                    override fun onPartialResults(partialResults: Bundle?) {
                        val part = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                        if (part.length < 2) return
                        lastSpoken = part
                        if (!cutOffSpeech && isSpeakingTts) {
                            // Any user speech immediately interrupts TTS while recognizer finishes hearing their full phrase!
                            cutOffSpeech = true
                            isSpeakingTts = false
                            runCatching { tts?.stop() }
                            setOrbUiState("LISTENING", "Hearing: $part")
                        } else if (cutOffSpeech) {
                            mainHandler.post { transcriptTxt?.text = "Hearing: $part" }
                        }
                    }

                    override fun onResults(results: Bundle?) {
                        val full = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                        val chosen = full.ifEmpty { lastSpoken }
                        if (cutOffSpeech || (isSpeakingTts && chosen.length >= 2)) {
                            cutOffSpeech = false
                            isSpeakingTts = false
                            runCatching { tts?.stop() }
                            stopBargeInDuringSpeech()
                            continuousMode = true
                            val pureStop = chosen.isBlank() || Regex("^(?:ruko|ruk|stop|chup|band\\s*karo|bas\\s*karo)$", RegexOption.IGNORE_CASE).matches(chosen)
                            if (!pureStop) handleVoiceCommand(chosen) else startSingleListen()
                            return
                        }
                        if (isSpeakingTts && isRunning && bargeInRecognizer === rec) {
                            mainHandler.postDelayed({ if (isSpeakingTts) startBargeInDuringSpeech() }, 240L)
                        }
                    }

                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                val ri = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN")
                    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                    putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1200L)
                }
                rec.startListening(ri)
            }
        }, 180L)
    }

    private fun speak(text: String) {
        val clean = text.trim()
        if (clean.isEmpty()) {
            if (continuousMode) scheduleNextListen(220L) else setOrbUiState("IDLE")
            return
        }
        setOrbUiState("SPEAKING", clean)
        if (!ttsReady) {
            if (continuousMode) scheduleNextListen(600L) else setOrbUiState("IDLE")
            return
        }
        stopBargeInDuringSpeech()
        JarvisWakeService.setUiMicBusy(true)
        isSpeakingTts = true
        val uttId = "jarvis-live-${UUID.randomUUID()}"
        val p = Bundle().apply { putString(TextToSpeech.Engine.KEY_PARAM_UTTERANCE_ID, uttId) }
        val res = tts?.speak(clean, TextToSpeech.QUEUE_FLUSH, p, uttId)
        if (res != TextToSpeech.SUCCESS) {
            isSpeakingTts = false
            if (continuousMode) scheduleNextListen(500L) else setOrbUiState("IDLE")
        } else if (continuousMode && directAudioEngine?.isRunning != true) {
            startBargeInDuringSpeech()
        }
    }

    private fun startDirectAudioCaptureLoop(): Boolean {
        if (directAudioEngine?.isRunning == true) return true
        val hasMic = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (!hasMic || !JarvisAudioVoiceEngine.hasDirectVoiceBackend(this)) return false
        val eng = JarvisAudioVoiceEngine(
            isTtsSpeaking = { isSpeakingTts },
            onBargeIn = {
                isSpeakingTts = false
                runCatching { tts?.stop() }
                setOrbUiState("LISTENING", "Interrupted — Listening to you…")
            },
            onSpeechStarted = {
                isListening = true
                setOrbUiState("LISTENING", "Direct Voice Active • Speak anything…")
            },
            onAudioReady = { wavBytes ->
                isListening = false
                setOrbUiState("THINKING", "Processing voice directly…")
                ioExecutor.execute {
                    val res = JarvisLocalEngine.processDirectAudioBytes(this@JarvisFloatingLiveService, wavBytes)
                    if (res.optBoolean("fallback_needed", false)) {
                        mainHandler.post {
                            directAudioEngine?.stop()
                            directAudioEngine = null
                            if (continuousMode && isRunning) startSingleListen()
                        }
                        return@execute
                    }
                    val tr = res.optString("transcript", "").trim()
                    val rep = res.optString("reply", "").trim().ifEmpty { "Done." }
                    mainHandler.post {
                        if (tr.isNotEmpty()) transcriptTxt?.text = "You: \"$tr\"\nJARVIS: $rep"
                        speak(rep)
                    }
                }
            },
        )
        val ok = eng.start()
        if (ok) {
            directAudioEngine = eng
            isListening = true
            setOrbUiState("LISTENING", "Direct Voice Live • Speak anytime over CapCut/WhatsApp…")
        }
        return ok
    }

    private fun scheduleNextListen(delayMs: Long = 280L) {
        mainHandler.postDelayed({
            if (isRunning && continuousMode && !isListening) {
                startSingleListen()
            }
        }, delayMs)
    }

    private fun toggleLiveTalk() {
        val micOk = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (!micOk) {
            setOrbUiState("IDLE", "Grant Microphone permission inside JARVIS app first.")
            return
        }
        if (isSpeakingTts) {
            isSpeakingTts = false
            runCatching { tts?.stop() }
            stopBargeInDuringSpeech()
            continuousMode = true
            startSingleListen()
            return
        }
        if (continuousMode || isListening || directAudioEngine?.isRunning == true) {
            continuousMode = false
            isListening = false
            directAudioEngine?.stop()
            directAudioEngine = null
            runCatching {
                recognizer?.cancel()
                recognizer?.destroy()
            }
            recognizer = null
            setOrbUiState("IDLE", "Live Mic paused. Tap Talk to resume.")
        } else {
            continuousMode = true
            startSingleListen()
        }
    }

    private fun startSingleListen() {
        if (!isRunning) return
        if (startDirectAudioCaptureLoop()) return
        if (isListening) return
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            setOrbUiState("IDLE", "Android Speech Recognition unavailable on this device.")
            continuousMode = false
            return
        }
        isListening = true
        JarvisWakeService.setUiMicBusy(true)
        setOrbUiState("LISTENING", "Live • Speak command (e.g. 'WhatsApp kholo', 'Scroll', 'Split')…")

        mainHandler.postDelayed({
            if (!isRunning || !isListening) return@postDelayed
            runCatching {
                val old = recognizer
                recognizer = null
                mainHandler.post { runCatching { old?.destroy() } }
                recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
                    setRecognitionListener(object : RecognitionListener {
                        override fun onReadyForSpeech(params: Bundle?) {}
                        override fun onBeginningOfSpeech() {}
                        override fun onRmsChanged(rmsdB: Float) {}
                        override fun onBufferReceived(buffer: ByteArray?) {}
                        override fun onEndOfSpeech() {}
                        override fun onError(error: Int) {
                            isListening = false
                            val stale = recognizer
                            recognizer = null
                            mainHandler.post { runCatching { stale?.destroy() } }
                            if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                                continuousMode = false
                                setOrbUiState("IDLE", "Grant Microphone permission in Android settings.")
                                return
                            }
                            if (continuousMode && isRunning) {
                                val backoff = if (error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY) 950L else 360L
                                scheduleNextListen(backoff)
                            } else {
                                setOrbUiState("IDLE", "Tap Talk to listen.")
                            }
                        }

                        override fun onResults(results: Bundle?) {
                            isListening = false
                            val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                            if (spoken.isEmpty()) {
                                if (continuousMode) scheduleNextListen(260L) else setOrbUiState("IDLE")
                                return
                            }
                            val lower = spoken.lowercase(Locale.ROOT)
                            if (lower in listOf("stop listening", "band karo", "bas karo", "sleep jarvis", "live band karo", "stop live")) {
                                continuousMode = false
                                speak("Standing by, Sir.")
                                return
                            }
                            handleVoiceCommand(spoken)
                        }

                        override fun onPartialResults(partialResults: Bundle?) {
                            val part = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                            if (!part.isNullOrBlank()) {
                                mainHandler.post { transcriptTxt?.text = "Hearing: $part" }
                            }
                        }

                        override fun onEvent(eventType: Int, params: Bundle?) {}
                    })
                }
                val ri = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-IN")
                    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1500L)
                    putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 1200L)
                }
                recognizer?.startListening(ri)
            }.onFailure {
                isListening = false
                if (continuousMode && isRunning) {
                    scheduleNextListen(900L)
                } else {
                    setOrbUiState("IDLE", "SpeechRecognizer error: ${it.message}")
                }
            }
        }, 160L)
    }

    private fun setScreenShareMode(enable: Boolean) {
        screenShareEnabled = enable
        isScreenShareActive = enable
        JarvisLocalEngine.screenShareActive = enable
        mainHandler.post {
            orbView?.screenSharing = enable
            orbView?.invalidate()
            screenShareBtn?.text = if (enable) "Screen:ON" else "Share"
            screenShareBtn?.setTextColor(Color.parseColor(if (enable) "#34D399" else "#67E8F9"))
        }
    }

    private fun toggleScreenShare() {
        val projActive = JarvisScreenProjectionService.isActive
        if (screenShareEnabled && projActive) {
            JarvisScreenProjectionService.stop(this)
            setScreenShareMode(false)
            setOrbUiState(if (continuousMode) "LISTENING" else "IDLE", "Screen Share paused.")
            return
        }
        setScreenShareMode(true)
        if (!projActive) {
            if (JarvisScreenProjectionService.hasCachedPermission()) {
                JarvisScreenProjectionService.startFromCache(this)
                mainHandler.postDelayed({ triggerScreenSuggestion() }, 600L)
            } else if (JarvisAccessibilityService.instance == null) {
                setOrbUiState("LISTENING", "Granting Screen Share permission…")
                runCatching {
                    startActivity(
                        Intent(this, MainActivity::class.java).apply {
                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                            putExtra(MainActivity.EXTRA_REQUEST_SCREEN_SHARE, true)
                        }
                    )
                }
            } else {
                triggerScreenSuggestion()
            }
        } else {
            triggerScreenSuggestion()
        }
    }

    private fun triggerScreenSuggestion() {
        val acc = JarvisAccessibilityService.instance
        val projReady = JarvisScreenProjectionService.isActive && !JarvisScreenProjectionService.latestFrameB64.isNullOrBlank()
        if (acc == null && !projReady) {
            setOrbUiState("IDLE", "Grant Screen Share or enable Accessibility for live analysis.")
            return
        }
        setOrbUiState("THINKING", "Reading live screen & checking next steps...")
        ioExecutor.execute {
            val res = JarvisLocalEngine.analyzeLiveScreen(
                this,
                "Look at my current screen and suggest what I should do next cleanly.",
                allowScreenshot = true,
            )
            val suggestion = res.optString("suggestion", "Screen analyzed.")
            mainHandler.post { speak(suggestion) }
        }
    }

    private fun handleVoiceCommand(spoken: String) {
        setOrbUiState("THINKING", "You: \"$spoken\"")
        ioExecutor.execute {
            val q = if (JarvisLocalEngine.isLiveAutonomousGoal(spoken)) {
                JarvisLocalEngine.runLiveGoalAgent(this, spoken) { stepMsg ->
                    setOrbUiState("THINKING", stepMsg)
                }
            } else if (screenShareEnabled && (spoken.lowercase(Locale.ROOT).contains("suggest") || spoken.lowercase(Locale.ROOT).contains("kya"))) {
                JarvisLocalEngine.analyzeLiveScreen(this, spoken, allowScreenshot = true).optString("suggestion")
            } else {
                executeCommandAcrossBridgeOrDevice(spoken)
            }
            mainHandler.post { speak(q) }
        }
    }

    private fun executeCommandAcrossBridgeOrDevice(text: String): String {
        val prefs = getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val host = prefs.getString("server_host", "")?.trim().orEmpty()
        val port = prefs.getInt("http_port", 8765)
        val token = prefs.getString("token", "")?.trim().orEmpty()

        // First try ultra-fast on-device Accessibility router for direct app/UI/CapCut actions
        val localRaw = JarvisLocalEngine.handleLocalApi(
            this,
            "/api/chat",
            JSONObject().put("text", text).toString(),
        )
        val localObj = runCatching { JSONObject(localRaw) }.getOrNull()
        val provider = localObj?.optString("provider", "") ?: ""
        if (provider in listOf("local-phone", "local-confirm", "local-cancel", "local-agent", "gemini-vision", "screen-tree")) {
            return localObj?.optString("reply", "Done.") ?: "Done."
        }

        // Next, if paired PC server is reachable on LAN, forward AI query there
        if (host.isNotEmpty() && token.isNotEmpty()) {
            val serverReply = runCatching {
                val req = Request.Builder()
                    .url("http://$host:$port/api/chat")
                    .addHeader("Authorization", "Bearer $token")
                    .post(JSONObject().put("text", text).toString().toRequestBody("application/json".toMediaType()))
                    .build()
                httpClient.newCall(req).execute().use { resp ->
                    if (resp.isSuccessful) {
                        JSONObject(resp.body?.string() ?: "{}").optString("reply", "")
                    } else ""
                }
            }.getOrNull().orEmpty()
            if (serverReply.isNotEmpty()) return serverReply
        }

        return localObj?.optString("reply", "Processed.") ?: "Processed."
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val mgr = getSystemService(NotificationManager::class.java) ?: return
            val chan = NotificationChannel(
                CHANNEL_ID,
                "JARVIS Live Floating Bubble",
                NotificationManager.IMPORTANCE_LOW
            )
            mgr.createNotificationChannel(chan)
        }
    }

    private fun buildNotification(): Notification {
        val openApp = PendingIntent.getActivity(
            this,
            40,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this,
            41,
            Intent(this, JarvisFloatingLiveService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("JARVIS Live Orb Active")
            .setContentText("Drag & tap orb over any app to control via voice")
            .setContentIntent(openApp)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Stop Orb", stopIntent)
            .setOngoing(true)
            .build()
    }

    override fun onDestroy() {
        isRunning = false
        isScreenShareActive = false
        JarvisLocalEngine.screenShareActive = false
        continuousMode = false
        isListening = false
        JarvisWakeService.setUiMicBusy(false)
        pulseAnim?.cancel()
        directAudioEngine?.stop()
        directAudioEngine = null
        stopBargeInDuringSpeech()
        runCatching { recognizer?.destroy() }
        runCatching { tts?.stop(); tts?.shutdown() }
        orbView?.let { runCatching { windowManager.removeView(it) } }
        cardView?.let { runCatching { windowManager.removeView(it) } }
        ioExecutor.shutdownNow()
        super.onDestroy()
    }

    private class LiveOrbView(context: Context) : View(context) {
        var state: String = "IDLE"
        var pulsePhase: Float = 0f
        var screenSharing: Boolean = false

        private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
        private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.parseColor("#E6F7FF")
            textAlign = Paint.Align.CENTER
            isFakeBoldText = true
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val cx = width / 2f
            val cy = height / 2f
            val r = min(cx, cy) - 4f

            val accent = when (state) {
                "LISTENING" -> Color.parseColor("#34D399")
                "THINKING" -> Color.parseColor("#FB7185")
                "SPEAKING" -> Color.parseColor("#FBBF24")
                else -> if (screenSharing) Color.parseColor("#10B981") else Color.parseColor("#22D3EE")
            }

            bgPaint.color = Color.parseColor("#E8070D19")
            canvas.drawCircle(cx, cy, r - 3f, bgPaint)

            ringPaint.color = Color.argb((125 + (110 * pulsePhase).toInt()).coerceIn(60, 255), Color.red(accent), Color.green(accent), Color.blue(accent))
            ringPaint.strokeWidth = 4.2f
            canvas.drawCircle(cx, cy, r - 3f, ringPaint)

            ringPaint.color = Color.argb(110, 56, 189, 248)
            ringPaint.strokeWidth = 2f
            val arcRect = RectF(cx - r * 0.7f, cy - r * 0.7f, cx + r * 0.7f, cy + r * 0.7f)
            val sweepStart = pulsePhase * 120f
            canvas.drawArc(arcRect, sweepStart, 210f, false, ringPaint)

            textPaint.textSize = r * 0.62f
            val fm = textPaint.fontMetrics
            canvas.drawText("J", cx, cy - (fm.ascent + fm.descent) / 2f, textPaint)
        }
    }
}
