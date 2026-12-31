package com.jarvis.mobile

import android.Manifest
import android.annotation.SuppressLint
import android.app.DownloadManager
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.view.ViewGroup
import android.webkit.DownloadListener
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private val prefs by lazy { getSharedPreferences("jarvis_companion_prefs", MODE_PRIVATE) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private val apiExecutor = Executors.newCachedThreadPool()

    private var tts: TextToSpeech? = null
    private var uiRecognizer: SpeechRecognizer? = null
    private var bargeInRecognizer: SpeechRecognizer? = null
    private var isSpeakingTts: Boolean = false
    private var pageReady: Boolean = false
    private var pendingWakeCommand: String? = null
    private var pendingWakeOnly: Boolean = false
    private var pendingLiveAfterOverlay: Boolean = false
    private var pendingGoalAfterOverlay: String? = null
    private var transientStandalone: Boolean = false
    private var fileUploadCallback: ValueCallback<Array<Uri>>? = null
    private lateinit var fileChooserLauncher: ActivityResultLauncher<Intent>
    private lateinit var screenShareLauncher: ActivityResultLauncher<Intent>
    private var pendingOrbScreenShareAfterPerm: Boolean = false
    private var directAudioEngine: JarvisAudioVoiceEngine? = null
    private var pendingStartLiveOrbAfterMic: Boolean = false

    companion object {
        const val EXTRA_REQUEST_SCREEN_SHARE = "jarvis_request_screen_share"
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Seamless Obsidian Aurora edge colors matching HUD
        window.statusBarColor = Color.parseColor("#050811")
        window.navigationBarColor = Color.parseColor("#060A16")

        fileChooserLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            val cb = fileUploadCallback
            fileUploadCallback = null
            if (cb == null) return@registerForActivityResult
            if (result.resultCode == RESULT_OK) {
                val collected = mutableListOf<Uri>()
                val parsed = runCatching {
                    WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data)
                }.getOrNull()
                if (parsed != null && parsed.isNotEmpty()) {
                    collected.addAll(parsed)
                } else {
                    result.data?.clipData?.let { cd ->
                        for (idx in 0 until cd.itemCount) {
                            cd.getItemAt(idx)?.uri?.let { collected.add(it) }
                        }
                    }
                    result.data?.data?.let { single ->
                        if (!collected.contains(single)) collected.add(single)
                    }
                }
                cb.onReceiveValue(if (collected.isNotEmpty()) collected.toTypedArray() else null)
            } else {
                cb.onReceiveValue(null)
            }
        }

        screenShareLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
            val launchOrb = pendingOrbScreenShareAfterPerm
            pendingOrbScreenShareAfterPerm = false
            val data = result.data
            if (result.resultCode == RESULT_OK && data != null) {
                JarvisScreenProjectionService.startWithGrant(this, result.resultCode, data)
                Toast.makeText(this, "Live Screen Share ON!", Toast.LENGTH_SHORT).show()
                if (launchOrb && (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this))) {
                    JarvisFloatingLiveService.start(this, autoListen = true, screenShare = true)
                }
                mainHandler.postDelayed({
                    pushNativeStatusToWeb()
                    webView.evaluateJavascript("window.__jarvisScreenProjectionReady && window.__jarvisScreenProjectionReady(true);", null)
                }, 250L)
            } else {
                Toast.makeText(this, "Screen Share permission cancelled.", Toast.LENGTH_SHORT).show()
                pushNativeStatusToWeb()
            }
        }

        val root = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#050811"))
            fitsSystemWindows = true
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        webView = WebView(this).apply {
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
            setBackgroundColor(Color.parseColor("#050811"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            settings.textZoom = 100
            settings.allowFileAccess = true
            settings.allowFileAccessFromFileURLs = true
            settings.allowUniversalAccessFromFileURLs = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            addJavascriptInterface(JarvisJsBridge(), "JarvisAndroid")

            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    pageReady = true
                    flushPendingWake()
                    pushNativeStatusToWeb()
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?
                ) {
                    if (request?.isForMainFrame == true && !transientStandalone) {
                        transientStandalone = true
                        mainHandler.post {
                            Toast.makeText(
                                this@MainActivity,
                                "PC Server unreachable — switched cleanly to Standalone Phone Mode.",
                                Toast.LENGTH_SHORT
                            ).show()
                            view?.loadUrl("file:///android_asset/webapp/index.html")
                        }
                    }
                }
            }

            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest?) {
                    request?.grant(request.resources)
                }

                override fun onShowFileChooser(
                    webView: WebView?,
                    filePathCallback: ValueCallback<Array<Uri>>?,
                    fileChooserParams: FileChooserParams?
                ): Boolean {
                    fileUploadCallback?.onReceiveValue(null)
                    fileUploadCallback = filePathCallback
                    val acceptVideo = fileChooserParams?.acceptTypes?.any { it.contains("video", ignoreCase = true) } != false
                    val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        type = if (acceptVideo) "video/*" else "*/*"
                        if (fileChooserParams?.mode == FileChooserParams.MODE_OPEN_MULTIPLE) {
                            putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
                        }
                    }
                    return try {
                        fileChooserLauncher.launch(Intent.createChooser(intent, "Select Video Clip"))
                        true
                    } catch (_: ActivityNotFoundException) {
                        val fallback = runCatching { fileChooserParams?.createIntent() }.getOrNull()
                        if (fallback != null) {
                            try {
                                fileChooserLauncher.launch(fallback)
                                return true
                            } catch (_: ActivityNotFoundException) {
                            }
                        }
                        fileUploadCallback?.onReceiveValue(null)
                        fileUploadCallback = null
                        false
                    }
                }
            }

            setDownloadListener(DownloadListener { url, _, contentDisposition, mimeType, _ ->
                runCatching {
                    val fileName = URLUtil.guessFileName(url, contentDisposition, mimeType)
                    val req = DownloadManager.Request(Uri.parse(url)).apply {
                        setMimeType(mimeType ?: "application/octet-stream")
                        setTitle(fileName)
                        setDescription("Downloading from JARVIS Studio")
                        setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                        setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, fileName)
                    }
                    val dm = getSystemService(DOWNLOAD_SERVICE) as DownloadManager
                    dm.enqueue(req)
                    Toast.makeText(this@MainActivity, "Saving $fileName to Downloads", Toast.LENGTH_SHORT).show()
                }.onFailure {
                    Toast.makeText(this@MainActivity, "Open link in Chrome to download.", Toast.LENGTH_SHORT).show()
                }
            })
        }

        root.addView(webView)
        setContentView(root)

        initTextToSpeech()
        ensureRuntimePermissions()
        handleIncomingIntent(intent)
        connectAndLoadUrl()
        if (prefs.getBoolean("wake_enabled", true) && hasMicPermission()) {
            JarvisWakeService.start(this)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
        flushPendingWake()
    }

    override fun onResume() {
        super.onResume()
        JarvisWakeService.setUiMicBusy(true)
        JarvisBridgeClient.notifyStatusChanged(this)
        if (pendingLiveAfterOverlay && (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this))) {
            pendingLiveAfterOverlay = false
            val g = pendingGoalAfterOverlay
            pendingGoalAfterOverlay = null
            if (!g.isNullOrBlank()) {
                val gi = Intent(applicationContext, JarvisFloatingLiveService::class.java).apply {
                    action = JarvisFloatingLiveService.ACTION_RUN_GOAL
                    putExtra(JarvisFloatingLiveService.EXTRA_GOAL, g)
                }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(gi) else startService(gi)
            } else {
                JarvisFloatingLiveService.start(this, autoListen = true)
            }
        }
        pushNativeStatusToWeb()
    }

    override fun onPause() {
        super.onPause()
        if (!JarvisFloatingLiveService.isRunning && prefs.getBoolean("wake_enabled", true) && hasMicPermission()) {
            JarvisWakeService.setUiMicBusy(false)
        }
    }

    override fun onStop() {
        super.onStop()
        if (!JarvisFloatingLiveService.isRunning && prefs.getBoolean("wake_enabled", true) && hasMicPermission()) {
            JarvisWakeService.setUiMicBusy(false)
        }
    }

    override fun onDestroy() {
        stopDirectAudioLoop()
        stopBargeInListener()
        runCatching { uiRecognizer?.destroy() }
        runCatching { tts?.shutdown() }
        super.onDestroy()
    }

    private fun stopDirectAudioLoop() {
        directAudioEngine?.stop()
        directAudioEngine = null
    }

    private fun ensureDirectAudioLoop(): Boolean {
        if (!hasMicPermission() || !JarvisAudioVoiceEngine.hasDirectVoiceBackend(this)) return false
        if (directAudioEngine?.isRunning == true) return true
        val engine = JarvisAudioVoiceEngine(
            isTtsSpeaking = { isSpeakingTts },
            onBargeIn = {
                isSpeakingTts = false
                runCatching { tts?.stop() }
                mainHandler.post {
                    webView.evaluateJavascript("window.__jarvisTtsDone && window.__jarvisTtsDone();", null)
                    webView.evaluateJavascript("const vs = document.querySelector('#voice-status'); if (vs) vs.textContent = 'Interrupted — Listening…';", null)
                }
            },
            onSpeechStarted = {
                mainHandler.post {
                    webView.evaluateJavascript(
                        "document.querySelector('#mic-btn')?.classList.add('listening'); const vs = document.querySelector('#voice-status'); if (vs) vs.textContent = 'Direct Voice • Speak anything…';",
                        null,
                    )
                }
            },
            onAudioReady = { wavBytes ->
                mainHandler.post {
                    webView.evaluateJavascript(
                        "document.querySelector('#mic-btn')?.classList.remove('listening'); const vs = document.querySelector('#voice-status'); if (vs) vs.textContent = 'Sending voice directly to Gemini…';",
                        null,
                    )
                }
                apiExecutor.execute {
                    val res = JarvisLocalEngine.processDirectAudioBytes(this@MainActivity, wavBytes)
                    if (res.optBoolean("fallback_needed", false)) {
                        mainHandler.post {
                            stopDirectAudioLoop()
                            startVoiceInputFallback("en-IN")
                        }
                        return@execute
                    }
                    val tr = res.optString("transcript", "")
                    val rep = res.optString("reply", "")
                    val prov = res.optString("provider", "gemini-direct")
                    val nextCmd = res.optString("next_command", "")
                    val pend = (res.optJSONArray("pending_actions") ?: org.json.JSONArray()).toString()
                    val hasCombat = res.has("combat_core")
                    val combatVal = res.optBoolean("combat_core", false)
                    mainHandler.post {
                        webView.evaluateJavascript(
                            "window.__jarvisDirectVoiceTurn && window.__jarvisDirectVoiceTurn(${JSONObject.quote(tr)}, ${JSONObject.quote(rep)}, ${JSONObject.quote(prov)}, ${JSONObject.quote(nextCmd)}, ${JSONObject.quote(pend)}, ${if (hasCombat) combatVal.toString() else "null"});",
                            null,
                        )
                    }
                }
            },
        )
        val ok = engine.start()
        if (ok) directAudioEngine = engine
        return ok
    }

    private fun startVoiceInputFallback(lang: String) {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            webView.evaluateJavascript("window.__jarvisVoiceError(0);", null)
            return
        }
        val rec = SpeechRecognizer.createSpeechRecognizer(this)
        uiRecognizer = rec
        rec.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onError(error: Int) {
                webView.evaluateJavascript("window.__jarvisVoiceError($error);", null)
            }

            override fun onResults(results: Bundle?) {
                val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""
                webView.evaluateJavascript("window.__jarvisVoiceResult(${JSONObject.quote(spoken)});", null)
            }

            override fun onPartialResults(partialResults: Bundle?) {
                val part = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                if (!part.isNullOrBlank()) {
                    webView.evaluateJavascript("window.__jarvisVoicePartial(${JSONObject.quote(part)});", null)
                }
            }

            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, lang.ifBlank { "en-IN" })
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1500L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 1200L)
        }
        runCatching { rec.startListening(intent) }.onFailure {
            webView.evaluateJavascript("window.__jarvisVoiceError(8);", null)
        }
    }

    private fun stopBargeInListener() {
        runCatching {
            bargeInRecognizer?.stopListening()
            bargeInRecognizer?.cancel()
            bargeInRecognizer?.destroy()
        }
        bargeInRecognizer = null
    }

    private fun startBargeInListener() {
        if (directAudioEngine?.isRunning == true || !hasMicPermission() || !SpeechRecognizer.isRecognitionAvailable(this)) return
        stopBargeInListener()
        mainHandler.postDelayed({
            if (!isSpeakingTts) return@postDelayed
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
                        if (cutOffSpeech && lastSpoken.length >= 2) {
                            val spoken = lastSpoken
                            cutOffSpeech = false
                            stopBargeInListener()
                            webView.evaluateJavascript("window.__jarvisBargeIn(${JSONObject.quote(spoken)});", null)
                            return
                        }
                        if (isSpeakingTts && bargeInRecognizer === rec) {
                            mainHandler.postDelayed({ if (isSpeakingTts) startBargeInListener() }, 420L)
                        }
                    }

                    override fun onPartialResults(partialResults: Bundle?) {
                        val part = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                        if (part.length < 2) return
                        lastSpoken = part
                        if (!cutOffSpeech && isSpeakingTts) {
                            // User spoke ANYTHING -> stop JARVIS voice immediately while keeping this recognizer listening for the full sentence!
                            cutOffSpeech = true
                            isSpeakingTts = false
                            runCatching { tts?.stop() }
                            JarvisWakeService.setUiMicBusy(true)
                            webView.evaluateJavascript("window.__jarvisVoicePartial(${JSONObject.quote(part)});", null)
                        }
                    }

                    override fun onResults(results: Bundle?) {
                        val full = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                        val chosen = full.ifEmpty { lastSpoken }
                        if (cutOffSpeech || (isSpeakingTts && chosen.length >= 2)) {
                            cutOffSpeech = false
                            isSpeakingTts = false
                            runCatching { tts?.stop() }
                            stopBargeInListener()
                            webView.evaluateJavascript("window.__jarvisBargeIn(${JSONObject.quote(chosen)});", null)
                            return
                        }
                        if (isSpeakingTts && bargeInRecognizer === rec) {
                            mainHandler.postDelayed({ if (isSpeakingTts) startBargeInListener() }, 240L)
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

    private fun handleIncomingIntent(inIntent: Intent?) {
        if (inIntent?.getBooleanExtra(EXTRA_REQUEST_SCREEN_SHARE, false) == true) {
            inIntent.removeExtra(EXTRA_REQUEST_SCREEN_SHARE)
            pendingOrbScreenShareAfterPerm = true
            mainHandler.postDelayed({ requestNativeScreenShare() }, 250L)
        }
        val triggered = inIntent?.getBooleanExtra(JarvisWakeService.EXTRA_WAKE_TRIGGERED, false) ?: false
        if (triggered) {
            val cmd = inIntent?.getStringExtra(JarvisWakeService.EXTRA_WAKE_COMMAND)?.trim() ?: ""
            pendingWakeCommand = cmd
            pendingWakeOnly = cmd.isEmpty()
            inIntent?.removeExtra(JarvisWakeService.EXTRA_WAKE_TRIGGERED)
            inIntent?.removeExtra(JarvisWakeService.EXTRA_WAKE_COMMAND)
        }
    }

    private fun requestNativeScreenShare() {
        val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as? MediaProjectionManager ?: return
        runCatching { screenShareLauncher.launch(mgr.createScreenCaptureIntent()) }
    }

    private fun flushPendingWake() {
        if (!pageReady || (!pendingWakeOnly && pendingWakeCommand.isNullOrEmpty())) return
        val cmd = pendingWakeCommand ?: ""
        val wakeOnly = pendingWakeOnly
        pendingWakeCommand = null
        pendingWakeOnly = false
        val jsArg = JSONObject.quote(cmd)
        mainHandler.postDelayed({
            webView.evaluateJavascript("window.__jarvisWakeCommand($jsArg, $wakeOnly);", null)
        }, 350L)
    }

    private fun buildNativeStatusJson(): String {
        val accOn = JarvisAccessibilityService.instance != null
        val ovlOn = Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this)
        val wakePref = prefs.getBoolean("wake_enabled", true)
        val host = prefs.getString("server_host", "") ?: ""
        val httpPort = prefs.getInt("http_port", 8765)
        val token = prefs.getString("token", "") ?: ""
        return JSONObject().apply {
            put("is_native", true)
            put("accessibility", accOn)
            put("overlay", ovlOn)
            put("wake_enabled", wakePref)
            put("wake_running", JarvisWakeService.isRunning)
            put("bubble_running", JarvisFloatingLiveService.isRunning)
            put("screen_share", JarvisScreenProjectionService.isActive || JarvisFloatingLiveService.isScreenShareActive)
            put("standalone", host.isBlank() || token.isBlank())
            put("server_host", host)
            put("http_port", httpPort)
            put("has_token", token.isNotBlank())
        }.toString()
    }

    private fun pushNativeStatusToWeb() {
        if (!pageReady) return
        val json = JSONObject.quote(buildNativeStatusJson())
        mainHandler.post {
            webView.evaluateJavascript("window.__jarvisNativeStatus && window.__jarvisNativeStatus($json);", null)
        }
    }

    private fun selectBritishButlerVoice(engine: TextToSpeech) {
        engine.language = Locale.UK
        engine.setPitch(0.96f)
        engine.setSpeechRate(1.01f)
        val voices = runCatching { engine.voices }.getOrNull() ?: return
        // Prefer Google UK English male neural/local voice variants (gbd, rjs, fis, arthur, george)
        val preferred = voices
            .filter { it.locale?.language == "en" && it.locale?.country == "GB" }
            .sortedByDescending { v ->
                val n = v.name.lowercase()
                var score = 0
                if (n.contains("gbd") || n.contains("rjs") || n.contains("fis") || n.contains("male") || n.contains("ryan") || n.contains("daniel") || n.contains("george") || n.contains("arthur")) score += 50
                if (n.contains("network") || n.contains("neural") || n.contains("wavenet")) score += 8
                if (n.contains("gba") || n.contains("gbb") || n.contains("gbc") || n.contains("female")) score -= 25
                if (!v.isNetworkConnectionRequired) score += 10
                score
            }
            .firstOrNull()
        if (preferred != null) {
            runCatching { engine.voice = preferred }
        }
    }

    private fun initTextToSpeech() {
        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.let { selectBritishButlerVoice(it) }
                tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {}
                    override fun onDone(utteranceId: String?) {
                        mainHandler.post {
                            isSpeakingTts = false
                            stopBargeInListener()
                            JarvisWakeService.setUiMicBusy(directAudioEngine?.isRunning == true || JarvisFloatingLiveService.isRunning)
                            webView.evaluateJavascript("window.__jarvisTtsDone();", null)
                        }
                    }

                    @Deprecated("Deprecated in API 21")
                    override fun onError(utteranceId: String?) {
                        mainHandler.post {
                            isSpeakingTts = false
                            stopBargeInListener()
                            JarvisWakeService.setUiMicBusy(directAudioEngine?.isRunning == true || JarvisFloatingLiveService.isRunning)
                            webView.evaluateJavascript("window.__jarvisTtsDone();", null)
                        }
                    }
                })
            }
        }
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun ensureRuntimePermissions() {
        val perms = mutableListOf<String>()
        if (!hasMicPermission()) perms.add(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            perms.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (perms.isNotEmpty()) {
            ActivityCompat.requestPermissions(this, perms.toTypedArray(), 101)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (prefs.getBoolean("wake_enabled", true) && hasMicPermission()) {
            JarvisWakeService.start(this)
        }
        pushNativeStatusToWeb()
    }

    private fun openOverlayPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(this)) {
            val uri = Uri.parse("package:$packageName")
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, uri))
        }
    }

    private fun applyWakeEnabled(enable: Boolean) {
        prefs.edit().putBoolean("wake_enabled", enable).apply()
        if (enable) {
            if (!hasMicPermission()) {
                ensureRuntimePermissions()
            } else {
                JarvisWakeService.start(this)
            }
        } else {
            JarvisWakeService.stop(this)
        }
        mainHandler.postDelayed({ pushNativeStatusToWeb() }, 250L)
    }

    private fun connectAndLoadUrl() {
        val host = prefs.getString("server_host", "") ?: ""
        val httpPort = prefs.getInt("http_port", 8765)
        val wsPort = prefs.getInt("ws_port", 8766)
        val token = prefs.getString("token", "") ?: ""

        pageReady = false
        transientStandalone = false
        if (host.isBlank() || token.isBlank()) {
            JarvisBridgeClient.disconnect()
            webView.loadUrl("file:///android_asset/webapp/index.html")
            return
        }
        JarvisBridgeClient.connect(this, host, wsPort, token)
        val targetUrl = Uri.Builder()
            .scheme("http")
            .encodedAuthority("$host:$httpPort")
            .appendQueryParameter("token", token)
            .build()
            .toString()
        webView.loadUrl(targetUrl)
    }

    inner class JarvisJsBridge {
        @JavascriptInterface
        fun isNativeApp(): Boolean = true

        @JavascriptInterface
        fun isStandaloneMode(): Boolean {
            if (transientStandalone) return true
            val h = prefs.getString("server_host", "") ?: ""
            val t = prefs.getString("token", "") ?: ""
            return h.isBlank() || t.isBlank()
        }

        @JavascriptInterface
        fun getNativeStatusJson(): String = buildNativeStatusJson()

        @JavascriptInterface
        fun callLocalApiAsync(requestId: String, path: String, bodyJson: String) {
            apiExecutor.execute {
                val resp = JarvisLocalEngine.handleLocalApi(this@MainActivity, path, bodyJson)
                mainHandler.post {
                    webView.evaluateJavascript(
                        "window.__jarvisLocalApiResult(${JSONObject.quote(requestId)}, ${JSONObject.quote(resp)});",
                        null,
                    )
                }
            }
        }

        @JavascriptInterface
        fun openAccessibilitySettings() {
            mainHandler.post { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        }

        @JavascriptInterface
        fun openOverlaySettings() {
            mainHandler.post { openOverlayPermission() }
        }

        @JavascriptInterface
        fun setWakeEnabled(enable: Boolean) {
            mainHandler.post { applyWakeEnabled(enable) }
        }

        @JavascriptInterface
        fun setFloatingBubbleEnabled(enable: Boolean): Boolean {
            val ovlOk = Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this@MainActivity)
            if (enable && !ovlOk) {
                pendingLiveAfterOverlay = true
                mainHandler.post {
                    Toast.makeText(
                        this@MainActivity,
                        "Allow 'Display over other apps' -> JARVIS Live Orb will float & listen over any app!",
                        Toast.LENGTH_LONG
                    ).show()
                    openOverlayPermission()
                }
                return false
            }
            mainHandler.post {
                if (enable) {
                    if (!hasMicPermission()) {
                        ensureRuntimePermissions()
                    }
                    JarvisFloatingLiveService.start(this@MainActivity, autoListen = true)
                } else {
                    JarvisFloatingLiveService.stop(this@MainActivity)
                }
                mainHandler.postDelayed({ pushNativeStatusToWeb() }, 250L)
            }
            return true
        }

        @JavascriptInterface
        fun ensureLiveOverlayHandoff(): Boolean {
            val ovlOk = Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this@MainActivity)
            if (!ovlOk) return false
            mainHandler.post {
                stopDirectAudioLoop()
                isSpeakingTts = false
                stopBargeInListener()
                runCatching { tts?.stop() }
                runCatching {
                    uiRecognizer?.cancel()
                    uiRecognizer?.destroy()
                }
                uiRecognizer = null
                JarvisFloatingLiveService.start(this@MainActivity, autoListen = true)
                mainHandler.postDelayed({ pushNativeStatusToWeb() }, 200L)
            }
            return true
        }

        @JavascriptInterface
        fun startLiveGoal(goal: String): Boolean {
            val ovlOk = Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this@MainActivity)
            if (!ovlOk) {
                pendingLiveAfterOverlay = true
                pendingGoalAfterOverlay = goal
                mainHandler.post {
                    Toast.makeText(
                        this@MainActivity,
                        "Allow 'Display over other apps' -> JARVIS will open CapCut & execute live step-by-step!",
                        Toast.LENGTH_LONG
                    ).show()
                    openOverlayPermission()
                }
                return false
            }
            mainHandler.post {
                stopDirectAudioLoop()
                if (!hasMicPermission()) ensureRuntimePermissions()
                val intent = Intent(applicationContext, JarvisFloatingLiveService::class.java).apply {
                    action = JarvisFloatingLiveService.ACTION_RUN_GOAL
                    putExtra(JarvisFloatingLiveService.EXTRA_GOAL, goal)
                }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(intent) else startService(intent)
                mainHandler.postDelayed({ pushNativeStatusToWeb() }, 250L)
            }
            return true
        }

        @JavascriptInterface
        fun startScreenShareLive(): Boolean {
            mainHandler.post {
                if (JarvisScreenProjectionService.isActive) {
                    JarvisScreenProjectionService.stop(this@MainActivity)
                    if (JarvisFloatingLiveService.isRunning) {
                        val i = Intent(applicationContext, JarvisFloatingLiveService::class.java).apply {
                            action = JarvisFloatingLiveService.ACTION_TOGGLE_SCREEN_SHARE
                        }
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(i) else startService(i)
                    }
                    mainHandler.postDelayed({ pushNativeStatusToWeb() }, 200L)
                    return@post
                }
                pendingOrbScreenShareAfterPerm = (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this@MainActivity))
                if (JarvisScreenProjectionService.hasCachedPermission()) {
                    JarvisScreenProjectionService.startFromCache(this@MainActivity)
                    if (pendingOrbScreenShareAfterPerm) {
                        JarvisFloatingLiveService.start(this@MainActivity, autoListen = true, screenShare = true)
                    }
                    mainHandler.postDelayed({ pushNativeStatusToWeb() }, 250L)
                } else {
                    requestNativeScreenShare()
                }
            }
            return true
        }

        @JavascriptInterface
        fun saveServerConfig(host: String, httpPort: Int, token: String) {
            val h = host.trim()
            val p = if (httpPort > 0) httpPort else 8765
            val t = token.trim()
            prefs.edit()
                .putString("server_host", h)
                .putInt("http_port", p)
                .putInt("ws_port", p + 1)
                .putString("token", t)
                .apply()
            mainHandler.post { connectAndLoadUrl() }
        }

        @JavascriptInterface
        fun startVoiceInput(lang: String) {
            mainHandler.post {
                if (!hasMicPermission()) {
                    ensureRuntimePermissions()
                    webView.evaluateJavascript("window.__jarvisVoiceError(9);", null)
                    return@post
                }
                runCatching { tts?.stop() }
                isSpeakingTts = false
                JarvisWakeService.setUiMicBusy(true)

                // Fast native direct-audio AEC loop (~1.0s to Gemini, zero STT hop, instant any-speech barge-in!)
                if (ensureDirectAudioLoop()) {
                    return@post
                }

                runCatching {
                    uiRecognizer?.cancel()
                    uiRecognizer?.destroy()
                }
                uiRecognizer = null

                mainHandler.postDelayed({
                    startVoiceInputFallback(lang)
                }, 160L)
            }
        }

        @JavascriptInterface
        fun stopSpeaking() {
            mainHandler.post {
                isSpeakingTts = false
                stopBargeInListener()
                runCatching { tts?.stop() }
                JarvisWakeService.setUiMicBusy(directAudioEngine?.isRunning == true || JarvisFloatingLiveService.isRunning)
            }
        }

        @JavascriptInterface
        fun speak(text: String, lang: String) {
            mainHandler.post {
                stopBargeInListener()
                JarvisWakeService.setUiMicBusy(true)
                tts?.let { engine ->
                    if (lang.startsWith("hi")) {
                        engine.language = Locale("hi", "IN")
                        engine.setPitch(0.95f)
                        engine.setSpeechRate(1.02f)
                    } else {
                        selectBritishButlerVoice(engine)
                    }
                }
                val params = Bundle()
                isSpeakingTts = true
                val res = tts?.speak(text, TextToSpeech.QUEUE_FLUSH, params, "jarvis_${System.currentTimeMillis()}")
                if (res != TextToSpeech.SUCCESS) {
                    isSpeakingTts = false
                    JarvisWakeService.setUiMicBusy(false)
                    webView.evaluateJavascript("window.__jarvisTtsDone();", null)
                } else {
                    startBargeInListener()
                }
            }
        }
    }
}
