package com.jarvis.mobile

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build
import android.provider.Settings
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

object JarvisBridgeClient {

    private val client = OkHttpClient.Builder()
        .pingInterval(20, TimeUnit.SECONDS)
        .build()

    private val executor = Executors.newSingleThreadExecutor()
    private var webSocket: WebSocket? = null
    private var activeContext: Context? = null
    private var serverHost: String = ""
    private var wsPort: Int = 8766
    private var token: String = ""

    fun connect(context: Context, host: String, port: Int, pairingToken: String) {
        activeContext = context.applicationContext
        serverHost = host.trim()
        wsPort = port
        token = pairingToken.trim()
        if (serverHost.isEmpty() || token.isEmpty()) return

        JarvisScreenProjectionService.onFrameCaptured = { b64 ->
            val ws = webSocket
            if (ws != null) {
                val activePkg = JarvisAccessibilityService.instance?.getActivePackageName().orEmpty().ifEmpty { "Android Screen" }
                val payload = JSONObject().apply {
                    put("type", "screen_frame")
                    put("image_b64", b64)
                    put("active_app", activePkg)
                }
                ws.send(payload.toString())
            }
        }

        disconnect()
        val url = "ws://$serverHost:$wsPort/ws/android?token=$token"
        val req = Request.Builder().url(url).build()
        webSocket = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                sendRegistration(ws, context.applicationContext)
            }

            override fun onMessage(ws: WebSocket, text: String) {
                executor.execute { handleIncoming(ws, text) }
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                // Companion UI remains available; user can reconnect from header/LINK tab.
            }
        })
    }

    fun disconnect() {
        webSocket?.close(1000, "Reconnect")
        webSocket = null
    }

    fun notifyStatusChanged(context: Context) {
        val ws = webSocket ?: return
        val hb = JSONObject().apply {
            put("type", "heartbeat")
            put("accessibility_enabled", JarvisAccessibilityService.instance != null)
            put("battery_percent", readBatteryPercent(context))
        }
        ws.send(hb.toString())
    }

    private fun readBatteryPercent(context: Context): Int? {
        val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        return if (level >= 0 && scale > 0) (level * 100) / scale else null
    }

    private fun sendRegistration(ws: WebSocket, context: Context) {
        val deviceId = Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID)
            ?: "${Build.MANUFACTURER}_${Build.MODEL}"
        val pkgArray = JSONArray()
        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        for (info in context.packageManager.queryIntentActivities(mainIntent, 0)) {
            info.activityInfo?.packageName?.let { pkgArray.put(it) }
        }
        val reg = JSONObject().apply {
            put("type", "register")
            put("device_id", deviceId)
            put("device_name", "${Build.MANUFACTURER.uppercase()} ${Build.MODEL}")
            put("android_version", Build.VERSION.RELEASE ?: "Android")
            put("accessibility_enabled", JarvisAccessibilityService.instance != null)
            put("battery_percent", readBatteryPercent(context))
            put("installed_packages", pkgArray)
        }
        ws.send(reg.toString())
    }

    private fun handleIncoming(ws: WebSocket, raw: String) {
        val msg = runCatching { JSONObject(raw) }.getOrNull() ?: return
        val msgType = msg.optString("type")
        if (msgType == "run_goal") {
            val actionId = msg.optString("action_id")
            val goal = msg.optString("goal")
            val ctx = activeContext
            val summary = if (ctx != null && goal.isNotBlank()) {
                JarvisLocalEngine.runLiveGoalAgent(ctx, goal) {}
            } else "Missing context or goal"
            ws.send(
                JSONObject().apply {
                    put("type", "execution_result")
                    put("action_id", actionId)
                    put("ok", true)
                    put("message", summary)
                }.toString()
            )
            return
        }
        if (msgType == "capture_screen") {
            val actionId = msg.optString("action_id")
            val acc = JarvisAccessibilityService.instance
            val nodes = acc?.dumpInteractiveNodes() ?: JSONArray()
            val activePkg = acc?.getActivePackageName().orEmpty()
            var imgB64: String? = null
            if (acc != null) {
                val latch = java.util.concurrent.CountDownLatch(1)
                acc.captureScreenBase64 { b64 ->
                    imgB64 = b64
                    latch.countDown()
                }
                runCatching { latch.await(2600L, TimeUnit.MILLISECONDS) }
            }
            val resp = JSONObject().apply {
                put("type", "capture_screen_result")
                put("action_id", actionId)
                put("ok", acc != null)
                put("image_b64", imgB64 ?: "")
                put("active_app", activePkg)
                put("nodes", nodes)
            }
            ws.send(resp.toString())
            return
        }
        if (msgType != "execute_plan") return

        val actionId = msg.optString("action_id")
        val plan = msg.optJSONObject("plan") ?: return
        val acc = JarvisAccessibilityService.instance
        val ctx = activeContext

        val result = if (plan.optString("action_type") == "open_app" && ctx != null) {
            val (ok, resMsg) = JarvisLocalEngine.launchAppDirect(
                ctx,
                plan.optString("package_name"),
                plan.optString("app_name"),
            )
            JSONObject().apply {
                put("ok", ok)
                put("message", resMsg)
            }
        } else if (acc == null) {
            JSONObject().apply {
                put("ok", false)
                put("message", "Enable Settings -> Accessibility -> JARVIS Phone Agent first.")
            }
        } else {
            acc.executePlan(plan)
        }

        val reply = JSONObject().apply {
            put("type", "execution_result")
            put("action_id", actionId)
            put("ok", result.optBoolean("ok", false))
            put("message", result.optString("message", ""))
            result.optJSONArray("nodes")?.let { put("nodes", it) }
        }
        ws.send(reply.toString())
    }
}
