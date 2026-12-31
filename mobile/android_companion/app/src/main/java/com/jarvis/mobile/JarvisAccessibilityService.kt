package com.jarvis.mobile

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream

class JarvisAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: JarvisAccessibilityService? = null
            private set
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        JarvisBridgeClient.notifyStatusChanged(this)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Passive inspection happens on demand via read_screen or plan execution.
    }

    override fun onInterrupt() {
        // No-op
    }

    override fun onDestroy() {
        if (instance === this) {
            instance = null
        }
        JarvisBridgeClient.notifyStatusChanged(this)
        super.onDestroy()
    }

    fun getActivePackageName(): String =
        rootInActiveWindow?.packageName?.toString()?.trim().orEmpty()

    fun captureScreenBase64(callback: (String?) -> Unit) {
        if (JarvisScreenProjectionService.isActive) {
            val projFrame = JarvisScreenProjectionService.latestFrameB64
            if (!projFrame.isNullOrBlank()) {
                callback(projFrame)
                return
            }
        }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            callback(null)
            return
        }
        runCatching {
            takeScreenshot(
                Display.DEFAULT_DISPLAY,
                mainExecutor,
                object : TakeScreenshotCallback {
                    override fun onSuccess(screenshot: ScreenshotResult) {
                        runCatching {
                            val hw = Bitmap.wrapHardwareBuffer(screenshot.hardwareBuffer, screenshot.colorSpace)
                            screenshot.hardwareBuffer.close()
                            if (hw == null) {
                                callback(null)
                                return
                            }
                            val soft = hw.copy(Bitmap.Config.ARGB_8888, false)
                            hw.recycle()
                            val maxEdge = 720f
                            val scale = minOf(1f, maxEdge / maxOf(soft.width, soft.height).toFloat())
                            val scaled = if (scale < 0.99f) {
                                val nw = (soft.width * scale).toInt().coerceAtLeast(160)
                                val nh = (soft.height * scale).toInt().coerceAtLeast(160)
                                Bitmap.createScaledBitmap(soft, nw, nh, true).also { soft.recycle() }
                            } else soft
                            val baos = ByteArrayOutputStream()
                            scaled.compress(Bitmap.CompressFormat.JPEG, 68, baos)
                            scaled.recycle()
                            callback(Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP))
                        }.onFailure { callback(null) }
                    }

                    override fun onFailure(errorCode: Int) {
                        callback(null)
                    }
                },
            )
        }.onFailure { callback(null) }
    }

    fun dumpInteractiveNodes(): JSONArray {
        val result = JSONArray()
        val root = rootInActiveWindow ?: return result
        collectNodes(root, result)
        return result
    }

    private fun collectNodes(node: AccessibilityNodeInfo?, out: JSONArray) {
        if (node == null || out.length() >= 160) return
        val txt = node.text?.toString()?.trim() ?: ""
        val hint = if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            node.hintText?.toString()?.trim() ?: ""
        } else ""
        val desc = node.contentDescription?.toString()?.trim() ?: ""
        val rid = node.viewIdResourceName ?: ""
        val cls = node.className?.toString() ?: ""
        val editable = node.isEditable || cls.contains("EditText")
        val labelTxt = txt.ifEmpty { desc.ifEmpty { hint } }
        val rect = Rect()
        node.getBoundsInScreen(rect)
        val visibleOnScreen = rect.width() >= 4 && rect.height() >= 4 && rect.right > 0 && rect.bottom > 0
        if (visibleOnScreen && (labelTxt.isNotEmpty() || node.isClickable || editable || node.isScrollable)) {
            val obj = JSONObject()
            obj.put("text", txt)
            obj.put("hint", hint)
            obj.put("content_desc", desc)
            obj.put("label", labelTxt)
            obj.put("resource_id", rid)
            obj.put("clickable", node.isClickable)
            obj.put("editable", editable)
            obj.put("scrollable", node.isScrollable)
            obj.put("cx", rect.centerX())
            obj.put("cy", rect.centerY())
            out.put(obj)
        }
        for (i in 0 until node.childCount) {
            collectNodes(node.getChild(i), out)
        }
    }

    private fun findMatchingNodes(
        node: AccessibilityNodeInfo?,
        query: String,
        partial: Boolean,
        out: MutableList<AccessibilityNodeInfo>
    ) {
        if (node == null) return
        val q = query.trim().lowercase()
        val txt = node.text?.toString()?.trim()?.lowercase() ?: ""
        val desc = node.contentDescription?.toString()?.trim()?.lowercase() ?: ""
        val hint = if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
            node.hintText?.toString()?.trim()?.lowercase() ?: ""
        } else ""
        val rid = node.viewIdResourceName?.trim()?.lowercase() ?: ""

        val matched = if (partial) {
            (txt.isNotEmpty() && txt.contains(q)) ||
                (desc.isNotEmpty() && desc.contains(q)) ||
                (hint.isNotEmpty() && hint.contains(q)) ||
                (rid.isNotEmpty() && rid.contains(q))
        } else {
            txt == q || desc == q || hint == q || rid == q
        }
        if (matched) {
            out.add(node)
        }
        for (i in 0 until node.childCount) {
            findMatchingNodes(node.getChild(i), query, partial, out)
        }
    }

    private fun clickNodeOrAncestor(target: AccessibilityNodeInfo): Boolean {
        val dm = resources.displayMetrics
        val targetRect = Rect()
        target.getBoundsInScreen(targetRect)

        // First try clicking the target leaf itself if clickable
        if (target.isClickable && target.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
            return true
        }
        // Only climb to a tight parent wrapper (avoid wide RecyclerView toolbars in CapCut/Instagram!)
        var cur: AccessibilityNodeInfo? = target.parent
        var hops = 0
        while (cur != null && hops < 3) {
            if (cur.isClickable) {
                val pRect = Rect()
                cur.getBoundsInScreen(pRect)
                val tightWrapper = pRect.width() < (dm.widthPixels * 0.72f) && pRect.height() < (dm.heightPixels * 0.25f)
                if (tightWrapper && cur.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                    return true
                }
                break
            }
            cur = cur.parent
            hops++
        }
        if (targetRect.width() > 2 && targetRect.height() > 2) {
            return tapCoordinates(targetRect.centerX().toFloat(), targetRect.centerY().toFloat())
        }
        return false
    }

    private fun tapCoordinates(x: Float, y: Float): Boolean {
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 65L)
        return dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    private fun findFirstEditableNode(node: AccessibilityNodeInfo?, out: MutableList<AccessibilityNodeInfo>) {
        if (node == null) return
        val cls = node.className?.toString() ?: ""
        if (node.isEditable || cls.contains("EditText")) {
            out.add(node)
        }
        for (i in 0 until node.childCount) {
            findFirstEditableNode(node.getChild(i), out)
        }
    }

    private fun swipeDirection(direction: String): Boolean {
        val dm = resources.displayMetrics
        val (startX, startY, endX, endY) = when (direction) {
            "up" -> arrayOf(dm.widthPixels * 0.5f, dm.heightPixels * 0.25f, dm.widthPixels * 0.5f, dm.heightPixels * 0.78f)
            "left" -> arrayOf(dm.widthPixels * 0.80f, dm.heightPixels * 0.55f, dm.widthPixels * 0.20f, dm.heightPixels * 0.55f)
            "right" -> arrayOf(dm.widthPixels * 0.20f, dm.heightPixels * 0.55f, dm.widthPixels * 0.80f, dm.heightPixels * 0.55f)
            else -> arrayOf(dm.widthPixels * 0.5f, dm.heightPixels * 0.78f, dm.widthPixels * 0.5f, dm.heightPixels * 0.25f)
        }
        val path = Path().apply {
            moveTo(startX, startY)
            lineTo(endX, endY)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 280L)
        return dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    private fun setNodeText(node: AccessibilityNodeInfo, value: String): Boolean {
        clickNodeOrAncestor(node)
        node.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        runCatching { Thread.sleep(100L) }
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, value)
        }
        if (node.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) {
            return true
        }
        val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
        clipboard?.setPrimaryClip(ClipData.newPlainText("jarvis_input", value))
        return node.performAction(AccessibilityNodeInfo.ACTION_PASTE)
    }

    fun executePlan(plan: JSONObject): JSONObject {
        val steps = plan.optJSONArray("steps") ?: JSONArray()
        val logs = mutableListOf<String>()
        var lastNodes = JSONArray()

        for (i in 0 until steps.length()) {
            val step = steps.getJSONObject(i)
            val op = step.optString("op")
            val params = step.optJSONObject("params") ?: JSONObject()

            when (op) {
                "wait_ms" -> {
                    val ms = params.optLong("ms", 400L).coerceIn(50L, 4000L)
                    Thread.sleep(ms)
                }
                "launch_app" -> {
                    val pkg = params.optString("package")
                    val appLabel = params.optString("app_name")
                    var intent = if (pkg.contains('.')) packageManager.getLaunchIntentForPackage(pkg) else null
                    if (intent == null) {
                        // Dynamic fallback across ALL installed launcher apps on whichever phone is running this APK
                        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                        val matchQuery = (appLabel.ifBlank { pkg }).lowercase()
                        val resolved = packageManager.queryIntentActivities(mainIntent, 0).firstOrNull { ri ->
                            val lbl = ri.loadLabel(packageManager)?.toString()?.lowercase() ?: ""
                            lbl == matchQuery || lbl.contains(matchQuery)
                        }
                        val foundPkg = resolved?.activityInfo?.packageName
                        if (!foundPkg.isNullOrBlank()) {
                            intent = packageManager.getLaunchIntentForPackage(foundPkg)
                        }
                    }
                    if (intent == null) {
                        return JSONObject().apply {
                            put("ok", false)
                            put("message", "App '${appLabel.ifBlank { pkg }}' not installed on this phone.")
                        }
                    }
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                    startActivity(intent)
                    logs.add("Launched ${appLabel.ifBlank { pkg }}")
                }
                "deep_link" -> {
                    val uri = Uri.parse(params.optString("uri"))
                    val intent = Intent(Intent.ACTION_VIEW, uri).apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    }
                    startActivity(intent)
                    logs.add("Opened $uri")
                }
                "global_action" -> {
                    when (params.optString("name")) {
                        "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
                        "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
                        "notifications" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
                        "recents" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
                        "screenshot" -> {
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                                performGlobalAction(GLOBAL_ACTION_TAKE_SCREENSHOT)
                            }
                        }
                    }
                    logs.add("Nav ${params.optString("name")}")
                }
                "tap_shutter" -> {
                    val root = rootInActiveWindow
                    val shutterQueries = listOf(
                        "shutter", "take photo", "take picture", "capture",
                        "shutter_button", "camera_shutter", "take a photo", "photo",
                    )
                    var clicked = false
                    if (root != null) {
                        for (q in shutterQueries) {
                            val hits = mutableListOf<AccessibilityNodeInfo>()
                            findMatchingNodes(root, q, true, hits)
                            val target = hits.firstOrNull { it.isClickable } ?: hits.firstOrNull()
                            if (target != null && clickNodeOrAncestor(target)) {
                                clicked = true
                                break
                            }
                        }
                    }
                    if (!clicked) {
                        val dm = resources.displayMetrics
                        val w = dm.widthPixels.toFloat()
                        val h = dm.heightPixels.toFloat()
                        val nodes = dumpInteractiveNodes()
                        var bestX = w * 0.50f
                        var bestY = h * 0.845f
                        var bestDist = Float.MAX_VALUE
                        for (nIdx in 0 until nodes.length()) {
                            val obj = nodes.getJSONObject(nIdx)
                            if (!obj.optBoolean("clickable", false)) continue
                            val nx = obj.optDouble("cx", 0.0).toFloat()
                            val ny = obj.optDouble("cy", 0.0).toFloat()
                            if (nx in (w * 0.32f)..(w * 0.68f) && ny in (h * 0.70f)..(h * 0.94f)) {
                                val dist = kotlin.math.abs(nx - w * 0.50f) + kotlin.math.abs(ny - h * 0.84f)
                                if (dist < bestDist) {
                                    bestDist = dist
                                    bestX = nx
                                    bestY = ny
                                }
                            }
                        }
                        tapCoordinates(bestX, bestY)
                        clicked = true
                    }
                    logs.add(if (clicked) "Shutter tapped" else "Shutter skipped")
                }
                "tap_first_media" -> {
                    val dm = resources.displayMetrics
                    val w = dm.widthPixels.toFloat()
                    val h = dm.heightPixels.toFloat()
                    val nodes = dumpInteractiveNodes()
                    var pickedX = -1f
                    var pickedY = -1f
                    // Prefer duration-labeled video thumbnails (e.g. 00:08) or upper grid media cell
                    for (nIdx in 0 until nodes.length()) {
                        val obj = nodes.getJSONObject(nIdx)
                        val lbl = obj.optString("label", "")
                        val nx = obj.optDouble("cx", 0.0).toFloat()
                        val ny = obj.optDouble("cy", 0.0).toFloat()
                        if (ny in (h * 0.16f)..(h * 0.72f) && Regex("\\d{1,2}:\\d{2}").containsMatchIn(lbl)) {
                            pickedX = nx
                            pickedY = ny
                            break
                        }
                    }
                    if (pickedX < 0f) {
                        for (nIdx in 0 until nodes.length()) {
                            val obj = nodes.getJSONObject(nIdx)
                            if (!obj.optBoolean("clickable", false)) continue
                            val nx = obj.optDouble("cx", 0.0).toFloat()
                            val ny = obj.optDouble("cy", 0.0).toFloat()
                            if (ny in (h * 0.22f)..(h * 0.55f) && nx in (w * 0.05f)..(w * 0.95f)) {
                                pickedX = nx
                                pickedY = ny
                                break
                            }
                        }
                    }
                    if (pickedX < 0f) {
                        pickedX = w * 0.20f
                        pickedY = h * 0.34f
                    }
                    tapCoordinates(pickedX, pickedY)
                    logs.add("Selected top clip")
                }
                "scroll" -> {
                    val dir = params.optString("direction", "down").lowercase()
                    swipeDirection(dir)
                    logs.add("Scroll $dir")
                }
                "tap_xy" -> {
                    val tx = params.optDouble("x", -1.0).toFloat()
                    val ty = params.optDouble("y", -1.0).toFloat()
                    if (tx < 0f || ty < 0f) {
                        return JSONObject().apply {
                            put("ok", false)
                            put("message", "Invalid tap coordinates.")
                        }
                    }
                    tapCoordinates(tx, ty)
                    logs.add("Tapped (${tx.toInt()},${ty.toInt()})")
                }
                "read_screen" -> {
                    lastNodes = dumpInteractiveNodes()
                    logs.add("Read ${lastNodes.length()} UI nodes")
                }
                "find_click", "find_click_optional", "find_input" -> {
                    val root = rootInActiveWindow
                    if (root == null) {
                        if (op == "find_click_optional") continue
                        return JSONObject().apply {
                            put("ok", false)
                            put("message", "No active window accessible on screen.")
                        }
                    }
                    val queries = params.optJSONArray("queries") ?: JSONArray()
                    val partial = params.optBoolean("partial", true)
                    var targetNode: AccessibilityNodeInfo? = null

                    for (qIdx in 0 until queries.length()) {
                        val query = queries.getString(qIdx)
                        val hits = mutableListOf<AccessibilityNodeInfo>()
                        findMatchingNodes(root, query, partial, hits)
                        if (hits.isNotEmpty()) {
                            targetNode = if (op == "find_input") {
                                hits.firstOrNull { it.isEditable } ?: hits.first()
                            } else if (params.optBoolean("skip_first_match_if_search_box", false)) {
                                val nonSearch = hits.filter { h ->
                                    val rid = h.viewIdResourceName?.lowercase() ?: ""
                                    !h.isEditable && !rid.contains("search")
                                }
                                nonSearch.firstOrNull { it.isClickable }
                                    ?: nonSearch.firstOrNull()
                                    ?: if (hits.size > 1) hits[1] else null
                            } else {
                                hits.firstOrNull { it.isClickable } ?: hits.first()
                            }
                            break
                        }
                    }

                    if (targetNode == null && op == "find_input" && params.optBoolean("fallback_any_editable", false)) {
                        val edits = mutableListOf<AccessibilityNodeInfo>()
                        findFirstEditableNode(root, edits)
                        targetNode = edits.firstOrNull { it.isFocused } ?: edits.lastOrNull()
                    }

                    if (targetNode == null) {
                        if (op == "find_click_optional") continue
                        lastNodes = dumpInteractiveNodes()
                        return JSONObject().apply {
                            put("ok", false)
                            put("message", "Element not visible on phone screen.")
                            put("nodes", lastNodes)
                        }
                    }

                    val ok = if (op == "find_input") {
                        setNodeText(targetNode, params.optString("text"))
                    } else {
                        clickNodeOrAncestor(targetNode)
                    }
                    if (!ok && op != "find_click_optional") {
                        return JSONObject().apply {
                            put("ok", false)
                            put("message", "Failed interacting with target element.")
                        }
                    }
                    logs.add(op)
                }
            }
        }

        if (lastNodes.length() == 0) {
            lastNodes = dumpInteractiveNodes()
        }
        return JSONObject().apply {
            put("ok", true)
            put("message", logs.joinToString(" -> ").ifEmpty { "Executed" })
            put("nodes", lastNodes)
        }
    }
}
