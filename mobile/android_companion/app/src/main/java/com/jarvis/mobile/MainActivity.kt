package com.jarvis.mobile

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.Executors

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var statusTxt: TextView
    private lateinit var wakeBtn: Button
    private val prefs by lazy { getSharedPreferences("jarvis_companion_prefs", MODE_PRIVATE) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private val apiExecutor = Executors.newCachedThreadPool()

    private var tts: TextToSpeech? = null
    private var uiRecognizer: SpeechRecognizer? = null
    private var pageReady: Boolean = false
    private var pendingWakeCommand: String? = null
    private var pendingWakeOnly: Boolean = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#050811"))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        // Top native status strip for Accessibility, Overlay ("open on Hey Jarvis"), Wake Service & Server
        val nativeStrip = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(18, 14, 18, 10)
            setBackgroundColor(Color.parseColor("#0A1328"))
        }

        statusTxt = TextView(this).apply {
            setTextColor(Color.parseColor("#9BB8D3"))
            textSize = 10.5f
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }

        val accBtn = Button(this).apply {
            text = "ACC"
            textSize = 9.5f
            setOnClickListener { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        }

        val overlayBtn = Button(this).apply {
            text = "OVERLAY"
            textSize = 9.5f
            setOnClickListener { openOverlayPermission() }
        }

        wakeBtn = Button(this).apply {
            text = "WAKE"
            textSize = 9.5f
            setOnClickListener { toggleWakeService() }
        }

        val serverBtn = Button(this).apply {
            text = "SERVER"
            textSize = 9.5f
            setOnClickListener { promptServerSetup() }
        }

        nativeStrip.addView(statusTxt)
        nativeStrip.addView(accBtn)
        nativeStrip.addView(overlayBtn)
        nativeStrip.addView(wakeBtn)
        nativeStrip.addView(serverBtn)
        root.addView(nativeStrip)

        webView = WebView(this).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            setBackgroundColor(Color.parseColor("#050811"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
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
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(request: PermissionRequest?) {
                    request?.grant(request.resources)
                }
            }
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
        refreshNativeStatusStrip()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIncomingIntent(intent)
        flushPendingWake()
    }

    override fun onResume() {
        super.onResume()
        JarvisBridgeClient.notifyStatusChanged(this)
        refreshNativeStatusStrip()
    }

    override fun onStop() {
        super.onStop()
        JarvisWakeService.setUiMicBusy(false)
    }

    override fun onDestroy() {
        runCatching { uiRecognizer?.destroy() }
        runCatching { tts?.shutdown() }
        super.onDestroy()
    }

    private fun handleIncomingIntent(inIntent: Intent?) {
        val triggered = inIntent?.getBooleanExtra(JarvisWakeService.EXTRA_WAKE_TRIGGERED, false) ?: false
        if (triggered) {
            val cmd = inIntent?.getStringExtra(JarvisWakeService.EXTRA_WAKE_COMMAND)?.trim() ?: ""
            pendingWakeCommand = cmd
            pendingWakeOnly = cmd.isEmpty()
            inIntent?.removeExtra(JarvisWakeService.EXTRA_WAKE_TRIGGERED)
            inIntent?.removeExtra(JarvisWakeService.EXTRA_WAKE_COMMAND)
        }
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

    private fun selectBritishButlerVoice(engine: TextToSpeech) {
        engine.language = Locale.UK
        engine.setPitch(0.88f)
        engine.setSpeechRate(1.06f)
        val voices = runCatching { engine.voices }.getOrNull() ?: return
        // Prefer Google UK English male neural/local voice variants (gbd, rjs, gbc, fis)
        val preferred = voices
            .filter { it.locale?.language == "en" && it.locale?.country == "GB" }
            .sortedByDescending { v ->
                val n = v.name.lowercase()
                var score = 0
                if (n.contains("gbd") || n.contains("rjs") || n.contains("fis") || n.contains("male") || n.contains("ryan") || n.contains("daniel")) score += 50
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
                            JarvisWakeService.setUiMicBusy(false)
                            webView.evaluateJavascript("window.__jarvisTtsDone();", null)
                        }
                    }

                    @Deprecated("Deprecated in API 21")
                    override fun onError(utteranceId: String?) {
                        mainHandler.post {
                            JarvisWakeService.setUiMicBusy(false)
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
        refreshNativeStatusStrip()
    }

    private fun openOverlayPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(this)) {
            val uri = Uri.parse("package:$packageName")
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, uri))
        }
    }

    private fun toggleWakeService() {
        val next = !JarvisWakeService.isRunning
        prefs.edit().putBoolean("wake_enabled", next).apply()
        if (next) {
            if (!hasMicPermission()) {
                ensureRuntimePermissions()
                return
            }
            JarvisWakeService.start(this)
        } else {
            JarvisWakeService.stop(this)
        }
        mainHandler.postDelayed({ refreshNativeStatusStrip() }, 250L)
    }

    private fun refreshNativeStatusStrip() {
        val accOn = JarvisAccessibilityService.instance != null
        val ovlOn = Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(this)
        val wakeOn = JarvisWakeService.isRunning
        statusTxt.text = "ACC:${if (accOn) "ON" else "OFF"} • OVL:${if (ovlOn) "ON" else "OFF"}"
        statusTxt.setTextColor(Color.parseColor(if (accOn && ovlOn) "#34D399" else "#FBBF24"))
        wakeBtn.text = if (wakeOn) "WAKE:ON" else "WAKE:OFF"
    }

    private fun connectAndLoadUrl() {
        val host = prefs.getString("server_host", "") ?: ""
        val httpPort = prefs.getInt("http_port", 8765)
        val wsPort = prefs.getInt("ws_port", 8766)
        val token = prefs.getString("token", "") ?: ""

        pageReady = false
        if (host.isBlank() || token.isBlank()) {
            // Standalone universal phone mode — works on ANY device without needing a PC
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

    private fun promptServerSetup() {
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 20, 40, 10)
        }
        val hostInput = EditText(this).apply {
            hint = "Optional PC Server IP (leave blank for Standalone Phone Mode)"
            setText(prefs.getString("server_host", ""))
        }
        val portInput = EditText(this).apply {
            hint = "HTTP Port (default 8765)"
            setText(prefs.getInt("http_port", 8765).toString())
        }
        val tokenInput = EditText(this).apply {
            hint = "Pairing Token (if linking to PC)"
            setText(prefs.getString("token", ""))
        }
        layout.addView(hostInput)
        layout.addView(portInput)
        layout.addView(tokenInput)

        AlertDialog.Builder(this)
            .setTitle("JARVIS Connection Mode")
            .setView(layout)
            .setPositiveButton("Connect PC") { _, _ ->
                val h = hostInput.text.toString().trim()
                val p = portInput.text.toString().toIntOrNull() ?: 8765
                val t = tokenInput.text.toString().trim()
                prefs.edit()
                    .putString("server_host", h)
                    .putInt("http_port", p)
                    .putInt("ws_port", p + 1)
                    .putString("token", t)
                    .apply()
                connectAndLoadUrl()
            }
            .setNeutralButton("Standalone Mode") { _, _ ->
                prefs.edit()
                    .putString("server_host", "")
                    .putString("token", "")
                    .apply()
                connectAndLoadUrl()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    inner class JarvisJsBridge {
        @JavascriptInterface
        fun isNativeApp(): Boolean = true

        @JavascriptInterface
        fun isStandaloneMode(): Boolean {
            val h = prefs.getString("server_host", "") ?: ""
            val t = prefs.getString("token", "") ?: ""
            return h.isBlank() || t.isBlank()
        }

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
        fun startVoiceInput(lang: String) {
            mainHandler.post {
                if (!hasMicPermission()) {
                    ensureRuntimePermissions()
                    webView.evaluateJavascript("window.__jarvisVoiceError();", null)
                    return@post
                }
                JarvisWakeService.setUiMicBusy(true)
                runCatching { uiRecognizer?.destroy() }
                val rec = SpeechRecognizer.createSpeechRecognizer(this@MainActivity)
                uiRecognizer = rec
                rec.setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onError(error: Int) {
                        JarvisWakeService.setUiMicBusy(false)
                        webView.evaluateJavascript("window.__jarvisVoiceError();", null)
                    }

                    override fun onResults(results: Bundle?) {
                        JarvisWakeService.setUiMicBusy(false)
                        val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: ""
                        webView.evaluateJavascript("window.__jarvisVoiceResult(${JSONObject.quote(spoken)});", null)
                    }

                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, lang.ifBlank { "en-IN" })
                    putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                }
                runCatching { rec.startListening(intent) }.onFailure {
                    JarvisWakeService.setUiMicBusy(false)
                    webView.evaluateJavascript("window.__jarvisVoiceError();", null)
                }
            }
        }

        @JavascriptInterface
        fun speak(text: String, lang: String) {
            mainHandler.post {
                JarvisWakeService.setUiMicBusy(true)
                tts?.let { engine ->
                    if (lang.startsWith("hi")) {
                        engine.language = Locale("hi", "IN")
                        engine.setPitch(0.92f)
                        engine.setSpeechRate(1.05f)
                    } else {
                        selectBritishButlerVoice(engine)
                    }
                }
                val params = Bundle()
                val res = tts?.speak(text, TextToSpeech.QUEUE_FLUSH, params, "jarvis_${System.currentTimeMillis()}")
                if (res != TextToSpeech.SUCCESS) {
                    JarvisWakeService.setUiMicBusy(false)
                    webView.evaluateJavascript("window.__jarvisTtsDone();", null)
                }
            }
        }
    }
}
