package com.jarvis.mobile

import android.content.Context
import android.content.Intent
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.Uri
import android.provider.MediaStore
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * Fully standalone on-device phone automation + AI planner so any Android user can run
 * JarvisPhoneAgent.apk on their phone with zero PC or external account required.
 */
object JarvisLocalEngine {

    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(25, TimeUnit.SECONDS)
        .build()

    private val pendingPlans = ConcurrentHashMap<String, JSONObject>()
    private val recentActions = mutableListOf<JSONObject>()
    private val recentMessages = mutableListOf<JSONObject>()
    private val deviceChatHistory = mutableListOf<Pair<String, String>>()
    private var latestNodes = JSONArray()
    private var combatCore: Boolean = false
    @Volatile
    var screenShareActive: Boolean = false
    @Volatile
    var lastSuggestedCommand: String = ""

    private val APP_ALIASES = mapOf(
        "whatsapp" to Pair("WhatsApp", "com.whatsapp"),
        "whatsapp business" to Pair("WhatsApp Business", "com.whatsapp.w4b"),
        "wa" to Pair("WhatsApp", "com.whatsapp"),
        "instagram" to Pair("Instagram", "com.instagram.android"),
        "insta" to Pair("Instagram", "com.instagram.android"),
        "ig" to Pair("Instagram", "com.instagram.android"),
        "linkedin" to Pair("LinkedIn", "com.linkedin.android"),
        "youtube" to Pair("YouTube", "com.google.android.youtube"),
        "yt" to Pair("YouTube", "com.google.android.youtube"),
        "chrome" to Pair("Chrome", "com.android.chrome"),
        "gmail" to Pair("Gmail", "com.google.android.gm"),
        "email" to Pair("Gmail", "com.google.android.gm"),
        "telegram" to Pair("Telegram", "org.telegram.messenger"),
        "phone" to Pair("Phone", "com.google.android.dialer"),
        "dialer" to Pair("Phone", "com.google.android.dialer"),
        "messages" to Pair("Messages", "com.google.android.apps.messaging"),
        "sms" to Pair("Messages", "com.google.android.apps.messaging"),
        "camera" to Pair("Camera", "com.android.camera2"),
        "spotify" to Pair("Spotify", "com.spotify.music"),
        "maps" to Pair("Google Maps", "com.google.android.apps.maps"),
        "settings" to Pair("Settings", "com.android.settings"),
        "files" to Pair("Files", "com.google.android.documentsui"),
        "play store" to Pair("Play Store", "com.android.vending"),
        "capcut" to Pair("CapCut", "com.lemon.lvoverseas"),
        "capcut editor" to Pair("CapCut", "com.lemon.lvoverseas"),
        "calculator" to Pair("Calculator", "com.google.android.calculator"),
        "clock" to Pair("Clock", "com.google.android.deskclock"),
        "vn" to Pair("VN", "com.frontrow.vlog"),
        "inshot" to Pair("InShot", "com.camerasideas.instashot"),
        "paytm" to Pair("Paytm", "net.one97.paytm"),
        "phonepe" to Pair("PhonePe", "com.phonepe.app"),
        "gpay" to Pair("GPay", "com.google.android.apps.nbu.paisa.user"),
    )

    internal fun openSystemCamera(context: Context, selfie: Boolean = false): Pair<Boolean, String> {
        val intent = Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            if (selfie) {
                putExtra("android.intent.extras.CAMERA_FACING", 1)
                putExtra("android.intent.extras.LENS_FACING_FRONT", 1)
                putExtra("com.google.assistant.extra.USE_FRONT_CAMERA", true)
            }
        }
        return runCatching {
            context.startActivity(intent)
            Pair(true, if (selfie) "Selfie camera opened." else "Camera opened.")
        }.getOrElse {
            launchAppDirect(context, "com.android.camera2", "Camera")
        }
    }

    private fun toggleTorch(context: Context, turnOn: Boolean): Pair<Boolean, String> {
        return runCatching {
            val cm = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
            val camId = cm.cameraIdList.firstOrNull() ?: return Pair(false, "No camera flash found.")
            cm.setTorchMode(camId, turnOn)
            Pair(true, if (turnOn) "Flashlight turned ON." else "Flashlight turned OFF.")
        }.getOrElse {
            Pair(false, "Unable to toggle flashlight: ${it.message}")
        }
    }

    private fun adjustPhoneVolume(context: Context, direction: String): Pair<Boolean, String> {
        return runCatching {
            val am = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
            when (direction) {
                "up" -> {
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI)
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, 0)
                    Pair(true, "Volume increased.")
                }
                "down" -> {
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI)
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, 0)
                    Pair(true, "Volume lowered.")
                }
                "mute" -> {
                    am.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_TOGGLE_MUTE, AudioManager.FLAG_SHOW_UI)
                    Pair(true, "Audio mute toggled.")
                }
                else -> Pair(true, "Volume unchanged.")
            }
        }.getOrElse { Pair(false, "Volume control error: ${it.message}") }
    }

    internal fun launchAppDirect(context: Context, pkg: String, appLabel: String): Pair<Boolean, String> {
        val pm = context.packageManager
        val qLow = appLabel.ifBlank { pkg }.lowercase(Locale.ROOT)
        if (qLow == "camera" || pkg == "com.android.camera2") {
            return openSystemCamera(context, selfie = false)
        }
        var launchIntent = if (pkg.contains('.')) pm.getLaunchIntentForPackage(pkg) else null
        if (launchIntent == null) {
            val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            val synonymPool = when {
                qLow.contains("gallery") || qLow.contains("photo") -> listOf("gallery", "photos", "media", qLow)
                qLow.contains("music") || qLow.contains("song") -> listOf("spotify", "music", "yt music", qLow)
                qLow.contains("browser") -> listOf("chrome", "browser", "internet", qLow)
                qLow.contains("video editor") || qLow.contains("edit") -> listOf("capcut", "vn", "inshot", qLow)
                else -> listOf(qLow)
            }
            val resolved = pm.queryIntentActivities(mainIntent, 0).firstOrNull { ri ->
                val lbl = ri.loadLabel(pm)?.toString()?.lowercase(Locale.ROOT) ?: ""
                val p = ri.activityInfo?.packageName?.lowercase(Locale.ROOT) ?: ""
                synonymPool.any { s -> lbl == s || lbl.contains(s) || p.contains(s) }
            }
            val foundPkg = resolved?.activityInfo?.packageName
            if (!foundPkg.isNullOrBlank()) {
                launchIntent = pm.getLaunchIntentForPackage(foundPkg)
            }
        }
        if (launchIntent == null) {
            return Pair(false, "App '${appLabel.ifBlank { pkg }}' not found on this phone.")
        }
        return runCatching {
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            context.startActivity(launchIntent)
            Pair(true, "Opened ${appLabel.ifBlank { pkg }}")
        }.getOrElse {
            Pair(false, "Unable to open ${appLabel.ifBlank { pkg }}: ${it.message}")
        }
    }

    private fun resolvePackageOnDevice(context: Context, query: String): Pair<String, String> {
        val clean = query.lowercase(Locale.ROOT)
            .replace(Regex("^(?:the|my|app|application)\\s+"), "")
            .replace(Regex("\\s+(?:app|application)$"), "")
            .trim()
        APP_ALIASES[clean]?.let { return it }
        for ((alias, pair) in APP_ALIASES) {
            if (alias.length <= 3) {
                if (Regex("\\b${Regex.escape(alias)}\\b").containsMatchIn(clean)) return pair
            } else if (clean.contains(alias)) {
                return pair
            }
        }
        // Dynamic lookup across ALL installed launcher apps on whichever phone is running this APK
        val pm = context.packageManager
        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        for (ri in pm.queryIntentActivities(mainIntent, 0)) {
            val label = ri.loadLabel(pm)?.toString() ?: ""
            val pkg = ri.activityInfo?.packageName ?: continue
            if (label.equals(clean, ignoreCase = true) || label.lowercase(Locale.ROOT).contains(clean)) {
                return Pair(label, pkg)
            }
        }
        return Pair(clean.replaceFirstChar { it.uppercaseChar() }.ifEmpty { "App" }, clean)
    }

    private fun step(op: String, params: Map<String, Any>): JSONObject {
        val pObj = JSONObject()
        for ((k, v) in params) {
            when (v) {
                is List<*> -> {
                    val arr = JSONArray()
                    v.forEach { arr.put(it) }
                    pObj.put(k, arr)
                }
                else -> pObj.put(k, v)
            }
        }
        return JSONObject().apply {
            put("op", op)
            put("params", pObj)
        }
    }

    private fun makePlan(
        actionType: String,
        appName: String,
        pkg: String,
        title: String,
        summary: String,
        target: String,
        payloadText: String,
        requiresConfirm: Boolean,
        steps: List<JSONObject>,
    ): JSONObject {
        val id = "mob_${UUID.randomUUID().toString().replace("-", "").take(10)}"
        val stepsArr = JSONArray().apply { steps.forEach { put(it) } }
        return JSONObject().apply {
            put("action_id", id)
            put("action_type", actionType)
            put("app_name", appName)
            put("package_name", pkg)
            put("title", title)
            put("summary", summary)
            put("target", target)
            put("payload_text", payloadText)
            put("requires_confirmation", requiresConfirm)
            put("status", "pending")
            put("steps", stepsArr)
        }
    }

    fun matchConfirmationIntent(rawText: String): Boolean? {
        val norm = rawText.lowercase(Locale.ROOT)
            .replace(Regex("[^\\w\\s']"), " ")
            .replace(Regex("\\s+"), " ")
            .trim()
        if (norm.isEmpty()) return null
        val words = norm.split(" ")
        if (words.size > 7) return null
        if (words.any { it in listOf("ko", "to", "open", "scroll", "profile", "headline") } &&
            words.any { it in listOf("whatsapp", "instagram", "insta", "linkedin") }
        ) {
            return null
        }

        val negPhrases = listOf(
            "rehne do", "rhne do", "rehnedo", "mat bhejo", "mat bhej",
            "mat karo", "mat kro", "ruk jao", "nahi bhejo", "naa bhejo",
            "don't send", "dont send", "do not send",
        )
        if (negPhrases.any { norm.contains(it) }) return false
        val negTokens = setOf(
            "no", "n", "na", "naa", "nahi", "nahin", "nhi", "mat", "nope",
            "cancel", "stop", "abort", "ruko", "chhodo", "chodo", "hato", "hatao", "galat",
        )
        if (words.any { it in negTokens }) return false

        val posPhrases = listOf(
            "bhej do", "bhejdo", "kar do", "kr do", "krdo", "jaane do", "jane do",
            "post karo", "post krdo", "comment karo", "comment krdo", "send it",
            "go ahead", "do it", "theek hai", "thik hai", "haanji", "hanji", "haan ji",
        )
        if (posPhrases.any { norm.contains(it) }) return true
        val posTokens = setOf(
            "yes", "y", "yeah", "yep", "yup", "haan", "haa", "han", "ha", "ji",
            "ok", "okay", "confirm", "confirmed", "sure", "proceed", "send",
            "bhejo", "karo", "kro", "post", "bilkul", "zaroor", "jarur", "sahi",
            "theek", "thik", "done", "execute", "apply", "save",
        )
        if (words.any { it in posTokens }) return true
        return null
    }

    private fun parseLocalRoute(context: Context, rawText: String): JSONObject? {
        val orig = rawText.replace(Regex("\\s+"), " ").trim()
        val cleanedOrig = orig
            .replace(Regex("^(?:hey|ok|hi|hello|suno)?\\s*jarvis[,:\\s-]*", RegexOption.IGNORE_CASE), "")
            .replace(Regex("\\b(?:please|plz|kindly|zara|jara|bhai|sir|yaar|ab|now|mere\\s+phone\\s+me(?:in)?|phone\\s+me(?:in)?|mobile\\s+me(?:in)?)\\b", RegexOption.IGNORE_CASE), " ")
            .replace(Regex("\\s+"), " ")
            .trim()
        val cleaned = cleanedOrig.lowercase(Locale.ROOT)

        // 1. WhatsApp message
        val waPats = listOf(
            Regex("^(.+?)\\s+ko\\s+whatsapp\\s+(?:par|pe|pr|me|mein)?\\s*(?:msg|message|text)\\s*(?:kar\\s*do|kr\\s*do|krdo|karo|bhej\\s*do|bhejo|send\\s*(?:karo|krdo)?)(?:\\s+(?:ki|ke|that)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE),
            Regex("^whatsapp\\s+(?:par|pe|pr|me|mein)?\\s*(.+?)\\s+ko\\s+(?:msg|message|text)\\s*(?:kar\\s*do|kr\\s*do|krdo|karo|bhej\\s*do|bhejo|send)?(?:\\s+(?:ki|ke|that)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE),
            Regex("^(?:send\\s+(?:a\\s+)?)?whatsapp\\s+(?:message|msg)\\s+to\\s+(.+?)(?:\\s+(?:saying|that|msg)\\b|\\s*[:\\-])\\s*(.+)$", RegexOption.IGNORE_CASE),
            Regex("^(?:message|msg|text)\\s+(.+?)\\s+on\\s+whatsapp(?:\\s+(?:saying|that)\\b|\\s*[:\\-])\\s*(.+)$", RegexOption.IGNORE_CASE),
        )
        for (pat in waPats) {
            val m = pat.find(cleanedOrig)
            if (m != null) {
                val recip = m.groupValues[1].trim(' ', '\'', '"')
                val msg = m.groupValues[2].trim(' ', '\'', '"')
                if (recip.isNotEmpty() && msg.isNotEmpty()) {
                    val plan = makePlan(
                        "whatsapp_send", "WhatsApp", "com.whatsapp", "Send WhatsApp Message",
                        "To $recip: \"$msg\"", recip, msg, true,
                        listOf(
                            step("launch_app", mapOf("package" to "com.whatsapp", "app_name" to "WhatsApp")),
                            step("wait_ms", mapOf("ms" to 1400)),
                            step("find_click_optional", mapOf("queries" to listOf("Ask Meta AI or Search", "Search…", "Search", "com.whatsapp:id/menuitem_search", "com.whatsapp:id/search_bar_text"), "partial" to true)),
                            step("wait_ms", mapOf("ms" to 650)),
                            step("find_input", mapOf("queries" to listOf("Search…", "Ask Meta AI or Search", "Search", "Type a name or number", "com.whatsapp:id/search_src_text"), "text" to recip, "fallback_any_editable" to true)),
                            step("wait_ms", mapOf("ms" to 1100)),
                            step("find_click", mapOf("queries" to listOf(recip), "partial" to true, "skip_first_match_if_search_box" to true)),
                            step("wait_ms", mapOf("ms" to 650)),
                            step("find_input", mapOf("queries" to listOf("Message", "Type a message", "com.whatsapp:id/entry"), "text" to msg, "fallback_any_editable" to true)),
                            step("wait_ms", mapOf("ms" to 300)),
                            step("find_click", mapOf("queries" to listOf("Send", "com.whatsapp:id/send"))),
                        ),
                    )
                    return JSONObject().apply {
                        put("reply", "WhatsApp preview ready for $recip. Say Yes bhejdo to send, or No to cancel.")
                        put("plan", plan)
                    }
                }
            }
        }

        // 1b. Open specific WhatsApp chat immediately right in front of user
        val waOpenChatPats = listOf(
            Regex("^whatsapp\\s+(?:par|pe|pr|me|mein)\\s*(.+?)\\s+(?:ki|ka|ke)\\s+chat\\s*(?:open\\s*karo|open\\s*krdo|open\\s*kar\\s*do|open|kholo|khol\\s*do|khol|dikhao)$", RegexOption.IGNORE_CASE),
            Regex("^whatsapp\\s+(?:par|pe|pr|me|mein)\\s+(?:open|kholo|khol|search|show|find)\\s+(.+?)(?:\\s+(?:ki|ka|ke)?\\s*chat)?$", RegexOption.IGNORE_CASE),
            Regex("^(?:open|show|search)\\s+(.+?)(?:'s)?\\s+(?:whatsapp\\s+)?chat(?:\\s+(?:on|in)\\s+whatsapp)?$", RegexOption.IGNORE_CASE),
            Regex("^(.+?)\\s+(?:ki|ka|ke)\\s+(?:whatsapp\\s+)?chat\\s*(?:open\\s*karo|open\\s*krdo|open\\s*kar\\s*do|open|kholo|khol\\s*do|khol|dikhao)(?:\\s+(?:whatsapp\\s+(?:par|pe|pr|me|mein)|on\\s+whatsapp))?$", RegexOption.IGNORE_CASE),
            Regex("^whatsapp\\s+(?:par|pe|pr|me|mein)\\s+(.+?)\\s+(?:ko\\s+)?(?:open\\s*(?:karo|krdo|kar\\s*do)?|kholo|khol\\s*do|khol)$", RegexOption.IGNORE_CASE),
        )
        for (pat in waOpenChatPats) {
            val m = pat.find(cleanedOrig)
            if (m != null) {
                val rawRecip = m.groupValues[1].trim(' ', '\'', '"')
                    .replace(Regex("\\b(?:whatsapp|chat|ka|ki|ke|on|in|open|karo|krdo|kar|do|kholo|khol)\\b", RegexOption.IGNORE_CASE), " ")
                    .replace(Regex("\\s+"), " ")
                    .trim()
                if (rawRecip.isNotEmpty() && rawRecip.lowercase(Locale.ROOT) !in listOf("whatsapp", "app", "chat", "chats", "ko", "par", "pe", "pr")) {
                    val plan = makePlan(
                        "whatsapp_open_chat", "WhatsApp", "com.whatsapp", "Open $rawRecip Chat",
                        "Open WhatsApp and open $rawRecip's chat", rawRecip, "", false,
                        listOf(
                            step("launch_app", mapOf("package" to "com.whatsapp", "app_name" to "WhatsApp")),
                            step("wait_ms", mapOf("ms" to 1400)),
                            step("find_click_optional", mapOf("queries" to listOf("Ask Meta AI or Search", "Search…", "Search", "com.whatsapp:id/menuitem_search", "com.whatsapp:id/search_bar_text"), "partial" to true)),
                            step("wait_ms", mapOf("ms" to 650)),
                            step("find_input", mapOf("queries" to listOf("Search…", "Ask Meta AI or Search", "Search", "Type a name or number", "com.whatsapp:id/search_src_text"), "text" to rawRecip, "fallback_any_editable" to true)),
                            step("wait_ms", mapOf("ms" to 1100)),
                            step("find_click", mapOf("queries" to listOf(rawRecip), "partial" to true, "skip_first_match_if_search_box" to true)),
                        ),
                    )
                    return JSONObject().apply {
                        put("reply", "Opening $rawRecip's WhatsApp chat right in front of you, Sir. Next tell me what to type or say 'scroll'!")
                        put("plan", plan)
                        put("execute_now", true)
                    }
                }
            }
        }

        // 2. Instagram comment
        val igCommentPats = listOf(
            Regex("^(?:instagram|insta)\\s+(?:par|pe|pr|me|mein)?\\s*(?:post|reel|photo|video)?\\s*(?:par|pe|pr)?\\s*comment\\s*(?:kar\\s*do|kr\\s*do|krdo|karo|kro|krow)?(?:\\s+(?:ki|ke)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE),
            Regex("^comment\\s+(.+?)\\s+on\\s+(?:instagram|insta)(?:\\s+(.+))?$", RegexOption.IGNORE_CASE),
        )
        for (pat in igCommentPats) {
            val m = pat.find(cleanedOrig)
            if (m != null) {
                val commentTxt = m.groupValues[1].trim(' ', '\'', '"')
                if (commentTxt.isNotEmpty()) {
                    val plan = makePlan(
                        "instagram_comment", "Instagram", "com.instagram.android", "Post Instagram Comment",
                        "Comment: \"$commentTxt\"", "Current Post / Reel", commentTxt, true,
                        listOf(
                            step("launch_app", mapOf("package" to "com.instagram.android", "app_name" to "Instagram")),
                            step("wait_ms", mapOf("ms" to 1400)),
                            step("find_click", mapOf("queries" to listOf("Comment", "Add a comment…", "Comments"))),
                            step("wait_ms", mapOf("ms" to 700)),
                            step("find_input", mapOf("queries" to listOf("Add a comment", "Comment", "Add a comment…"), "text" to commentTxt)),
                            step("wait_ms", mapOf("ms" to 350)),
                            step("find_click", mapOf("queries" to listOf("Post", "Send"))),
                        ),
                    )
                    return JSONObject().apply {
                        put("reply", "Instagram comment preview ready. Say Yes kar do to post, or No to cancel.")
                        put("plan", plan)
                    }
                }
            }
        }

        // 3. Instagram post
        val igPost = Regex("^(?:instagram|insta)\\s+(?:par|pe|pr|me|mein)?\\s*post\\s*(?:kar\\s*do|kr\\s*do|krdo|karo|kro|lagao|dal\\s*do|daal\\s*do)(?:\\s+(?:caption|with\\s+caption|ki|ke)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(?:create|make|publish)\\s+(?:an?\\s+)?(?:instagram|insta)\\s+post(?:\\s+(?:with\\s+caption|saying|about)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (igPost != null) {
            val caption = igPost.groupValues[1].trim(' ', '\'', '"')
            val plan = makePlan(
                "instagram_post", "Instagram", "com.instagram.android", "Publish Instagram Post",
                "Caption: \"$caption\"", "Instagram Feed", caption, true,
                listOf(
                    step("launch_app", mapOf("package" to "com.instagram.android", "app_name" to "Instagram")),
                    step("wait_ms", mapOf("ms" to 1400)),
                    step("find_click", mapOf("queries" to listOf("Create", "New post"))),
                    step("wait_ms", mapOf("ms" to 900)),
                    step("find_click_optional", mapOf("queries" to listOf("Next"))),
                    step("wait_ms", mapOf("ms" to 700)),
                    step("find_click_optional", mapOf("queries" to listOf("Next"))),
                    step("wait_ms", mapOf("ms" to 700)),
                    step("find_input", mapOf("queries" to listOf("Write a caption", "Caption"), "text" to caption)),
                    step("wait_ms", mapOf("ms" to 350)),
                    step("find_click", mapOf("queries" to listOf("Share"))),
                ),
            )
            return JSONObject().apply {
                put("reply", "Instagram post preview ready. Say Yes kar do to share, or No to cancel.")
                put("plan", plan)
            }
        }

        // 4. LinkedIn profile update
        val liProf = Regex("^linkedin\\s+(?:par|pe|pr)?\\s*(?:profile\\s+)?update\\s*(?:kar\\s*do|kr\\s*do|krdo|karo|kro|karni\\s+hai|krni\\s+h)?\\s*(?:headline|bio|about|summary)?(?:\\s+(?:to|as|ko|karo|kro)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (liProf != null) {
            val valTxt = liProf.groupValues[1].replace(Regex("^(?:headline|bio|about|summary)\\s+(?:(?:to|as|ko)\\s+)?", RegexOption.IGNORE_CASE), "").trim(' ', '\'', '"')
            val fieldName = if (cleaned.contains("about") || cleaned.contains("bio")) "About" else "Headline"
            val plan = makePlan(
                "linkedin_profile_update", "LinkedIn", "com.linkedin.android", "Update LinkedIn $fieldName",
                "Set $fieldName -> \"$valTxt\"", fieldName, valTxt, true,
                listOf(
                    step("launch_app", mapOf("package" to "com.linkedin.android", "app_name" to "LinkedIn")),
                    step("wait_ms", mapOf("ms" to 1400)),
                    step("find_click", mapOf("queries" to listOf("View profile", "My profile", "Profile"))),
                    step("wait_ms", mapOf("ms" to 900)),
                    step("find_click", mapOf("queries" to listOf("Edit intro", "Edit profile", "Edit"))),
                    step("wait_ms", mapOf("ms" to 800)),
                    step("find_input", mapOf("queries" to listOf(fieldName, "Headline"), "text" to valTxt)),
                    step("wait_ms", mapOf("ms" to 350)),
                    step("find_click", mapOf("queries" to listOf("Save"))),
                ),
            )
            return JSONObject().apply {
                put("reply", "LinkedIn $fieldName preview ready. Say Yes kar do to update, or No to cancel.")
                put("plan", plan)
            }
        }

        // 5. LinkedIn post
        val liPost = Regex("^linkedin\\s+(?:par|pe|pr|me|mein)?\\s*post\\s*(?:kar\\s*do|kr\\s*do|krdo|karo|kro|likh\\s*do|share\\s*karo)(?:\\s+(?:about|ki|ke)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(?:create|make|publish|share)\\s+(?:a\\s+)?linkedin\\s+post(?:\\s+(?:about|saying)\\b|\\s*[:\\-])?\\s*(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (liPost != null) {
            val postBody = liPost.groupValues[1].trim(' ', '\'', '"')
            val plan = makePlan(
                "linkedin_post", "LinkedIn", "com.linkedin.android", "Publish LinkedIn Post",
                "Post: \"$postBody\"", "LinkedIn Feed", postBody, true,
                listOf(
                    step("launch_app", mapOf("package" to "com.linkedin.android", "app_name" to "LinkedIn")),
                    step("wait_ms", mapOf("ms" to 1500)),
                    step("find_click", mapOf("queries" to listOf("Post", "Start a post"))),
                    step("wait_ms", mapOf("ms" to 800)),
                    step("find_input", mapOf("queries" to listOf("Share your thoughts", "What do you want to talk about"), "text" to postBody)),
                    step("wait_ms", mapOf("ms" to 400)),
                    step("find_click", mapOf("queries" to listOf("Post"))),
                ),
            )
            return JSONObject().apply {
                put("reply", "LinkedIn post preview ready. Say Yes post karo to publish, or No to cancel.")
                put("plan", plan)
            }
        }

        // 6. Camera capture, Hardware Flashlight / Volume / Screenshot, YouTube/Google deep search, & live screen control
        if (listOf("pic click", "photo click", "click photo", "click pic", "take photo", "take a photo", "take picture", "photo khicho", "pic lo", "selfie lo", "selfie click").any { cleaned.contains(it) }) {
            val isSelfie = cleaned.contains("selfie")
            val activePkg = JarvisAccessibilityService.instance?.getActivePackageName()?.lowercase(Locale.ROOT).orEmpty()
            val cameraAlreadyOpen = activePkg.contains("camera")
            val stepList = mutableListOf<JSONObject>()
            if (!cameraAlreadyOpen) {
                stepList.add(step("open_camera", mapOf("selfie" to isSelfie)))
                stepList.add(step("wait_ms", mapOf("ms" to 2000)))
            }
            stepList.add(step("tap_shutter", emptyMap()))
            val p = makePlan(
                "click_photo", "Camera", "", "Capture Photo",
                if (isSelfie) "Open selfie camera & click photo" else "Open camera & click photo",
                "Shutter", "", false, stepList,
            )
            return JSONObject().apply {
                put("reply", if (cameraAlreadyOpen) "Clicking photo now." else "Opening camera and clicking your photo.")
                put("plan", p)
                put("execute_now", true)
            }
        }

        if (listOf("torch on", "flashlight on", "torch jalao", "flashlight jalao", "flash on", "light on").any { cleaned.contains(it) }) {
            val p = makePlan("hardware_torch", "Flashlight", "", "Torch ON", "Enable camera torch", "ON", "", false, listOf(step("hardware_torch", mapOf("on" to true))))
            return JSONObject().apply { put("reply", "Flashlight ON."); put("plan", p); put("execute_now", true) }
        }
        if (listOf("torch off", "flashlight off", "torch band", "flashlight band", "flash off").any { cleaned.contains(it) }) {
            val p = makePlan("hardware_torch", "Flashlight", "", "Torch OFF", "Disable camera torch", "OFF", "", false, listOf(step("hardware_torch", mapOf("on" to false))))
            return JSONObject().apply { put("reply", "Flashlight OFF."); put("plan", p); put("execute_now", true) }
        }
        if (listOf("volume up", "volume badhao", "awaaz badhao", "sound up", "increase volume").any { cleaned.contains(it) }) {
            val p = makePlan("hardware_volume", "Volume", "", "Volume Up", "Increase volume", "up", "", false, listOf(step("hardware_volume", mapOf("dir" to "up"))))
            return JSONObject().apply { put("reply", "Volume increased."); put("plan", p); put("execute_now", true) }
        }
        if (listOf("volume down", "volume kam", "awaaz kam", "sound down", "decrease volume").any { cleaned.contains(it) }) {
            val p = makePlan("hardware_volume", "Volume", "", "Volume Down", "Decrease volume", "down", "", false, listOf(step("hardware_volume", mapOf("dir" to "down"))))
            return JSONObject().apply { put("reply", "Volume lowered."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned in listOf("mute", "mute karo", "unmute", "sound band karo")) {
            val p = makePlan("hardware_volume", "Volume", "", "Toggle Mute", "Mute toggle", "mute", "", false, listOf(step("hardware_volume", mapOf("dir" to "mute"))))
            return JSONObject().apply { put("reply", "Audio mute toggled."); put("plan", p); put("execute_now", true) }
        }
        if (listOf("screenshot lo", "take screenshot", "capture screen", "screenshot").any { cleaned.contains(it) }) {
            val p = makePlan("screenshot", "Android UI", "", "Screenshot", "Take phone screenshot", "", "", false, listOf(step("global_action", mapOf("name" to "screenshot"))))
            return JSONObject().apply { put("reply", "Taking screenshot."); put("plan", p); put("execute_now", true) }
        }

        val ytSearch = Regex("^(?:youtube|yt)\\s+(?:par|pe|pr|me)?\\s*(.+?)\\s+(?:chalao|play\\s*karo|search\\s*karo|lagao|open\\s*karo)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(?:play|search)\\s+(.+?)\\s+on\\s+youtube$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (ytSearch != null) {
            val q = ytSearch.groupValues[1].trim(' ', '\'', '"')
            val url = "https://www.youtube.com/results?search_query=${java.net.URLEncoder.encode(q, "UTF-8")}"
            val p = makePlan("open_url", "YouTube", "com.google.android.youtube", "YouTube Search", "Search YouTube: $q", url, "", false, listOf(step("open_url", mapOf("url" to url))))
            return JSONObject().apply { put("reply", "Searching $q on YouTube."); put("plan", p); put("execute_now", true) }
        }

        val gSearch = Regex("^google\\s+(?:par|pe|pr|me)?\\s*(?:search\\s*(?:karo|krdo)?\\s*)?(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^search\\s+(?:google\\s+(?:for\\s+)?)?(.+?)\\s+on\\s+google$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (gSearch != null) {
            val q = gSearch.groupValues[1].trim(' ', '\'', '"')
            if (q.isNotEmpty() && !q.equals("open", ignoreCase = true)) {
                val url = "https://www.google.com/search?q=${java.net.URLEncoder.encode(q, "UTF-8")}"
                val p = makePlan("open_url", "Chrome", "com.android.chrome", "Google Search", "Search Google: $q", url, "", false, listOf(step("open_url", mapOf("url" to url))))
                return JSONObject().apply { put("reply", "Searching Google for $q."); put("plan", p); put("execute_now", true) }
            }
        }

        // Immediate live screen navigation, typing, tapping & launch ANY app on THIS phone
        if (cleaned.contains("scroll down") || cleaned.contains("neeche scroll") || cleaned.contains("niche scroll") || cleaned.contains("neeche karo") || cleaned.contains("niche karo") || cleaned.contains("swipe up")) {
            val p = makePlan("scroll_down", "Android UI", "", "Scroll Down", "Scroll down", "", "", false, listOf(step("scroll", mapOf("direction" to "down"))))
            return JSONObject().apply { put("reply", "Scrolling down."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("scroll up") || cleaned.contains("upar scroll") || cleaned.contains("upar karo") || cleaned.contains("oopar scroll") || cleaned.contains("swipe down")) {
            val p = makePlan("scroll_up", "Android UI", "", "Scroll Up", "Scroll up", "", "", false, listOf(step("scroll", mapOf("direction" to "up"))))
            return JSONObject().apply { put("reply", "Scrolling up."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("scroll left") || cleaned.contains("swipe left") || cleaned.contains("left swipe") || cleaned.contains("left karo") || cleaned.contains("aage scroll")) {
            val p = makePlan("scroll_left", "Android UI", "", "Swipe Left", "Scroll left", "", "", false, listOf(step("scroll", mapOf("direction" to "left"))))
            return JSONObject().apply { put("reply", "Swiping left."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("scroll right") || cleaned.contains("swipe right") || cleaned.contains("right swipe") || cleaned.contains("right karo") || cleaned.contains("peeche scroll")) {
            val p = makePlan("scroll_right", "Android UI", "", "Swipe Right", "Scroll right", "", "", false, listOf(step("scroll", mapOf("direction" to "right"))))
            return JSONObject().apply { put("reply", "Swiping right."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned in listOf("back", "go back", "piche jao", "peeche jao", "back karo", "back krdo", "wapas jao")) {
            val p = makePlan("back", "Android UI", "", "Back", "Navigate Back", "", "", false, listOf(step("global_action", mapOf("name" to "back"))))
            return JSONObject().apply { put("reply", "Going back."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned in listOf("home", "go home", "home screen", "home pe jao", "home jao")) {
            val p = makePlan("home", "Android UI", "", "Home", "Go Home", "", "", false, listOf(step("global_action", mapOf("name" to "home"))))
            return JSONObject().apply { put("reply", "Going to Home screen."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("read screen") || cleaned.contains("screen padho") || cleaned.contains("scan screen")) {
            val p = makePlan("read_screen", "Android UI", "", "Scan Screen", "Read visible elements", "", "", false, listOf(step("read_screen", emptyMap())))
            return JSONObject().apply { put("reply", "Scanning phone screen."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned in listOf("send", "send karo", "send krdo", "send kar do", "send dabao", "msg send karo", "message send karo")) {
            val p = makePlan("tap_send", "Android UI", "", "Send", "Tap Send", "Send", "", false, listOf(step("find_click", mapOf("queries" to listOf("Send", "com.whatsapp:id/send", "Post", "Done"), "partial" to true))))
            return JSONObject().apply { put("reply", "Tapping Send."); put("plan", p); put("execute_now", true) }
        }

        // Live type / likho command on whatever app screen is open (WhatsApp, Chrome, IG, Notes, etc.)
        val typeM = Regex("^(?:type|write|likho|enter|msg\\s+type\\s*karo|message\\s+likho)\\s*(?:karo|krdo|kar\\s*do)?\\s*[:\\-]?\\s*(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(.+?)\\s+(?:type\\s*karo|type\\s*krdo|type\\s*kar\\s*do|likh\\s*do|likho)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (typeM != null) {
            val txt = typeM.groupValues[1].trim(' ', '\'', '"')
            if (txt.isNotEmpty()) {
                val p = makePlan(
                    "type_text", "Android UI", "", "Type Text", "Type '$txt'", txt, txt, false,
                    listOf(step("find_input", mapOf("queries" to listOf("Message", "Type a message", "Add a comment", "Write a caption", "Search", "Search…"), "text" to txt, "fallback_any_editable" to true)))
                )
                return JSONObject().apply { put("reply", "Typed: $txt"); put("plan", p); put("execute_now", true) }
            }
        }

        // Live search on active app
        val searchM = Regex("^(?:search|dhundo)\\s+(?:karo\\s+)?(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(.+?)\\s+(?:search\\s*karo|search\\s*krdo|search\\s*kar\\s*do)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (searchM != null) {
            val q = searchM.groupValues[1].trim(' ', '\'', '"')
            if (q.isNotEmpty()) {
                val p = makePlan(
                    "search_ui", "Android UI", "", "Search $q", "Search '$q'", q, q, false,
                    listOf(
                        step("find_click_optional", mapOf("queries" to listOf("Search", "Search…", "com.whatsapp:id/menuitem_search"), "partial" to true)),
                        step("wait_ms", mapOf("ms" to 350)),
                        step("find_input", mapOf("queries" to listOf("Search", "Search…", "Ask Meta AI or Search"), "text" to q, "fallback_any_editable" to true)),
                    )
                )
                return JSONObject().apply { put("reply", "Searching $q."); put("plan", p); put("execute_now", true) }
            }
        }

        // Flexible Hinglish + English tap/click on open app
        val tapM = Regex("^(?:tap|click|press|dabao|select)\\s+(?:on\\s+)?(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(.+?)\\s+(?:par|pe|pr|ko)?\\s*(?:tap\\s*karo|click\\s*karo|click\\s*krdo|dabao|daba\\s*do|select\\s*karo)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (tapM != null) {
            val target = tapM.groupValues[1].trim(' ', '\'', '"')
            if (target.isNotEmpty()) {
                val p = makePlan("tap", "Android UI", "", "Tap $target", "Tap '$target'", target, "", false, listOf(step("find_click", mapOf("queries" to listOf(target), "partial" to true))))
                return JSONObject().apply { put("reply", "Tapping $target."); put("plan", p); put("execute_now", true) }
            }
        }

        // Live CapCut timeline/editor voice commands (work seamlessly over CapCut via Floating Live Bubble!)
        if (listOf("first video", "pehla video", "pahla video", "top video", "video select", "clip select", "select clip", "select video", "add clip", "add video", "video add", "clip add").any { cleaned.contains(it) }) {
            val p = makePlan(
                "capcut_pick_media", "CapCut", "com.lemon.lvoverseas", "Pick Video Clip", "Select top video & tap Add", "Add", "", false,
                listOf(step("tap_first_media", emptyMap()), step("wait_ms", mapOf("ms" to 450)), step("find_click_optional", mapOf("queries" to listOf("Add (1)", "Add", "Next"), "partial" to true))),
            )
            return JSONObject().apply { put("reply", "Selecting top video clip."); put("plan", p); put("execute_now", true) }
        }
        if ((cleaned.contains("split") || cleaned.contains("cut clip")) && (cleaned.contains("capcut") || cleaned.contains("clip") || cleaned.contains("video") || cleaned == "split")) {
            val p = makePlan("capcut_split", "CapCut", "com.lemon.lvoverseas", "CapCut Split", "Tap Split in CapCut", "Split", "", false, listOf(step("find_click", mapOf("queries" to listOf("Split"), "partial" to true))))
            return JSONObject().apply { put("reply", "Tapping Split in CapCut."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("caption") || cleaned.contains("subtitle")) {
            val p = makePlan("capcut_captions", "CapCut", "com.lemon.lvoverseas", "CapCut Captions", "Tap Auto captions", "Auto captions", "", false, listOf(step("find_click", mapOf("queries" to listOf("Auto captions", "Captions", "Text"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Auto Captions."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("filter") && (cleaned.contains("capcut") || cleaned.contains("lagao") || cleaned == "filter" || cleaned == "filters")) {
            val p = makePlan("capcut_filter", "CapCut", "com.lemon.lvoverseas", "CapCut Filters", "Tap Filters", "Filters", "", false, listOf(step("find_click", mapOf("queries" to listOf("Filters", "Filter"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Filters."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("adjust") || cleaned.contains("color grade")) {
            val p = makePlan("capcut_adjust", "CapCut", "com.lemon.lvoverseas", "CapCut Adjust", "Tap Adjust", "Adjust", "", false, listOf(step("find_click", mapOf("queries" to listOf("Adjust"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Adjust color tools."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("music lagao") || cleaned.contains("add audio") || cleaned.contains("audio add") || cleaned == "audio" || cleaned == "music") {
            val p = makePlan("capcut_audio", "CapCut", "com.lemon.lvoverseas", "CapCut Audio", "Tap Audio", "Audio", "", false, listOf(step("find_click", mapOf("queries" to listOf("Audio", "Sounds"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Audio tools."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("text add") || cleaned.contains("add text") || cleaned.contains("text lagao") || cleaned == "text") {
            val p = makePlan("capcut_text", "CapCut", "com.lemon.lvoverseas", "CapCut Text", "Tap Text", "Text", "", false, listOf(step("find_click", mapOf("queries" to listOf("Text"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Text tool."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("effect lagao") || cleaned.contains("add effect") || cleaned == "effect" || cleaned == "effects") {
            val p = makePlan("capcut_effects", "CapCut", "com.lemon.lvoverseas", "CapCut Effects", "Tap Effects", "Effects", "", false, listOf(step("find_click", mapOf("queries" to listOf("Effects"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Effects."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("speed badhao") || cleaned.contains("slow motion") || cleaned.contains("slow mo") || cleaned == "speed") {
            val p = makePlan("capcut_speed", "CapCut", "com.lemon.lvoverseas", "CapCut Speed", "Tap Speed", "Speed", "", false, listOf(step("find_click", mapOf("queries" to listOf("Speed"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Speed controls."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("overlay lagao") || cleaned.contains("add overlay") || cleaned == "overlay") {
            val p = makePlan("capcut_overlay", "CapCut", "com.lemon.lvoverseas", "CapCut Overlay", "Tap Overlay", "Overlay", "", false, listOf(step("find_click", mapOf("queries" to listOf("Overlay"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Overlay."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("aspect ratio") || cleaned.contains("ratio 9") || cleaned == "ratio") {
            val p = makePlan("capcut_ratio", "CapCut", "com.lemon.lvoverseas", "CapCut Ratio", "Tap Aspect ratio", "Aspect ratio", "", false, listOf(step("find_click", mapOf("queries" to listOf("Aspect ratio", "Ratio"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Aspect Ratio."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("trim karo") || cleaned.contains("crop karo") || cleaned.contains("trim clip") || cleaned.contains("crop clip")) {
            val p = makePlan("capcut_edit", "CapCut", "com.lemon.lvoverseas", "CapCut Edit", "Tap Edit", "Edit", "", false, listOf(step("find_click", mapOf("queries" to listOf("Edit"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Edit/Crop tools."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("export video") || cleaned.contains("video export") || cleaned.contains("capcut export") || cleaned == "export") {
            val p = makePlan("capcut_export", "CapCut", "com.lemon.lvoverseas", "CapCut Export", "Tap Export", "Export", "", false, listOf(step("find_click", mapOf("queries" to listOf("Export"), "partial" to true))))
            return JSONObject().apply { put("reply", "Tapping Export."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("new project")) {
            val p = makePlan("capcut_new_project", "CapCut", "com.lemon.lvoverseas", "CapCut New Project", "Tap New project", "New project", "", false, listOf(step("find_click", mapOf("queries" to listOf("New project"), "partial" to true))))
            return JSONObject().apply { put("reply", "Starting New Project in CapCut."); put("plan", p); put("execute_now", true) }
        }

        val openM = Regex("^(?:open|launch|start|switch\\s+to)\\s+(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(.+?)\\s+(?:kholo|khol\\s*do|khol\\s*de|kholdo|khol|chalao|chalu\\s*karo|chalu\\s*krdo|chala\\s*do|open\\s*karo|open\\s*krdo|open\\s*kar\\s*do|open\\s*kr\\s*do|open|lagao)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        val openQuery = openM?.groupValues?.get(1)?.trim()
            ?: if (APP_ALIASES.containsKey(cleaned)) cleaned else null
        if (openQuery != null) {
            val cleanTarget = openQuery.lowercase(Locale.ROOT)
            val (label, pkg) = resolvePackageOnDevice(context, openQuery)
            val looksKnownOrApp = pkg.contains('.') || pkg != cleanTarget || cleaned.contains(" app")
            val conversationalWords = setOf("kaise", "kya", "kyu", "kyon", "how", "what", "why", "who", "when", "where")
            if (looksKnownOrApp && !conversationalWords.contains(cleanTarget)) {
                val p = makePlan("open_app", label, pkg, "Launch $label", "Open $label", label, "", false, listOf(step("launch_app", mapOf("package" to pkg, "app_name" to label))))
                return JSONObject().apply { put("reply", "Opening $label."); put("plan", p); put("execute_now", true) }
            }
        }

        return null
    }

    private fun executeViaAccessibility(context: Context, plan: JSONObject): JSONObject {
        val actionType = plan.optString("action_type")
        if (actionType == "open_app") {
            val pkg = plan.optString("package_name")
            val lbl = plan.optString("app_name")
            val (ok, msg) = launchAppDirect(context, pkg, lbl)
            plan.put("status", if (ok) "executed" else "failed")
            synchronized(recentActions) { recentActions.add(0, plan) }
            return JSONObject().apply {
                put("ok", ok)
                put("message", msg)
            }
        }
        if (actionType == "hardware_torch") {
            val turnOn = plan.optJSONArray("steps")?.optJSONObject(0)?.optJSONObject("params")?.optBoolean("on", true) ?: true
            val (ok, msg) = toggleTorch(context, turnOn)
            return JSONObject().apply { put("ok", ok); put("message", msg) }
        }
        if (actionType == "hardware_volume") {
            val dir = plan.optJSONArray("steps")?.optJSONObject(0)?.optJSONObject("params")?.optString("dir", "up") ?: "up"
            val (ok, msg) = adjustPhoneVolume(context, dir)
            return JSONObject().apply { put("ok", ok); put("message", msg) }
        }
        if (actionType == "open_url") {
            val url = plan.optJSONArray("steps")?.optJSONObject(0)?.optJSONObject("params")?.optString("url", "") ?: ""
            val ok = runCatching {
                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                true
            }.getOrDefault(false)
            return JSONObject().apply { put("ok", ok); put("message", if (ok) "Opened $url" else "Failed to open URL") }
        }

        // For Camera Photo Capture: handle opening camera natively first even before Accessibility takes over for shutter tap
        if (actionType == "click_photo") {
            val steps = plan.optJSONArray("steps") ?: JSONArray()
            val cleanedSteps = JSONArray()
            var waitFirst = 0L
            for (i in 0 until steps.length()) {
                val st = steps.getJSONObject(i)
                when (st.optString("op")) {
                    "open_camera" -> {
                        val isSelfie = st.optJSONObject("params")?.optBoolean("selfie", false) ?: false
                        val (camOk, camMsg) = openSystemCamera(context, isSelfie)
                        if (!camOk) return JSONObject().apply { put("ok", false); put("message", camMsg) }
                    }
                    "wait_ms" -> waitFirst = st.optJSONObject("params")?.optLong("ms", 1800L) ?: 1800L
                    else -> cleanedSteps.put(st)
                }
            }
            if (waitFirst > 0L) runCatching { Thread.sleep(waitFirst) }
            val acc = JarvisAccessibilityService.instance
                ?: return JSONObject().apply {
                    put("ok", true)
                    put("message", "Camera opened! Enable Accessibility in SETTINGS so JARVIS can auto-tap Shutter for you.")
                }
            val subPlan = JSONObject(plan.toString()).put("steps", cleanedSteps)
            val res = acc.executePlan(subPlan)
            plan.put("status", if (res.optBoolean("ok")) "executed" else "failed")
            return res
        }

        val acc = JarvisAccessibilityService.instance
            ?: return JSONObject().apply {
                put("ok", false)
                put("message", "Accessibility permission is OFF. Open SETTINGS -> Enable Accessibility for JARVIS so I can tap, scroll & type inside apps.")
            }
        val res = acc.executePlan(plan)
        res.optJSONArray("nodes")?.let { latestNodes = it }
        plan.put("status", if (res.optBoolean("ok")) "executed" else "failed")
        synchronized(recentActions) { recentActions.add(0, plan) }
        return res
    }

    fun isLiveAutonomousGoal(rawText: String): Boolean {
        val low = rawText.lowercase(Locale.ROOT)
        if ((low.contains("capcut") && (low.contains("edit") || low.contains("samne") || low.contains("video"))) ||
            (low.contains("samne") && low.contains("edit")) ||
            low.contains("live edit")
        ) {
            return true
        }
        return false
    }

    fun runLiveGoalAgent(
        context: Context,
        goal: String,
        onProgress: (String) -> Unit,
    ): String {
        val goalLow = goal.lowercase(Locale.ROOT)
        val isCapCutEdit = goalLow.contains("capcut") || goalLow.contains("video edit") || goalLow.contains("samne")
        val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val host = prefs.getString("server_host", "")?.trim().orEmpty()
        val port = prefs.getInt("http_port", 8765)
        val token = prefs.getString("token", "")?.trim().orEmpty()
        val gemKey = prefs.getString("device_gemini_key", "")?.trim().orEmpty()

        val history = mutableListOf<String>()

        // Always open target app cleanly first in front of user
        if (isCapCutEdit) {
            onProgress("Step 1: Opening CapCut in front of you...")
            val (okOpen, openMsg) = launchAppDirect(context, "com.lemon.lvoverseas", "CapCut")
            if (!okOpen) return openMsg
            history.add("Opened CapCut")
            runCatching { Thread.sleep(3200L) }
        }

        val acc = JarvisAccessibilityService.instance
        if (acc == null) {
            return if (isCapCutEdit) {
                "CapCut opened! Turn ON Accessibility in JARVIS Settings so I can tap New Project, select video, Split, Captions, and Edit right in front of you."
            } else {
                "Accessibility permission is OFF. Turn ON Accessibility in JARVIS Settings for live step-by-step control."
            }
        }

        var pickedMediaOnce = false
        var appliedFilterOnce = false
        var splashWaits = 0
        var dismissedPopupCount = 0
        var finalSummary = "CapCut editor is active in front of you, Sir. Speak any next step like 'Split', 'Filters', 'Auto captions', or 'Export'!"

        for (stepIdx in 0 until 12) {
            val activePkg = acc.getActivePackageName()
            val nodes = acc.dumpInteractiveNodes()
            latestNodes = nodes

            var decided: JSONObject? = null

            // Prefer Multimodal Vision planner when PC Server or On-Device Gemini Key is configured
            if ((host.isNotEmpty() && token.isNotEmpty()) || gemKey.isNotEmpty()) {
                var imgB64: String? = null
                val latch = java.util.concurrent.CountDownLatch(1)
                acc.captureScreenBase64 { b64 ->
                    imgB64 = b64
                    latch.countDown()
                }
                runCatching { latch.await(2200L, TimeUnit.MILLISECONDS) }

                if (host.isNotEmpty() && token.isNotEmpty()) {
                    decided = runCatching {
                        val payload = JSONObject().apply {
                            put("goal", goal)
                            put("step_index", stepIdx)
                            put("history", JSONArray(history))
                            put("image_b64", imgB64 ?: "")
                            put("active_app", activePkg)
                            put("nodes", nodes)
                        }
                        val req = Request.Builder()
                            .url("http://$host:$port/api/agent/next_step")
                            .addHeader("Authorization", "Bearer $token")
                            .post(payload.toString().toRequestBody("application/json".toMediaType()))
                            .build()
                        httpClient.newCall(req).execute().use { resp ->
                            if (resp.isSuccessful) JSONObject(resp.body?.string() ?: "{}") else null
                        }
                    }.getOrNull()
                }
                if (decided == null && gemKey.isNotEmpty()) {
                    decided = decideStepWithDeviceGemini(gemKey, goal, stepIdx, history, imgB64, activePkg, nodes)
                }
            }

            // Deterministic offline CapCut live choreographer if no Vision planner responded (or splash wait needed)
            if (decided == null && isCapCutEdit) {
                val labels = (0 until nodes.length()).mapNotNull {
                    nodes.optJSONObject(it)?.optString("label", "")?.trim()?.takeIf { l -> l.isNotEmpty() }
                }
                val hasExact = { q: String -> labels.any { it.equals(q, ignoreCase = true) } }
                val hasLabel = { q: String -> labels.any { it.equals(q, ignoreCase = true) || it.contains(q, ignoreCase = true) } }
                val popupMatch = if (dismissedPopupCount < 3) {
                    listOf("Agree and continue", "Agree", "While using the app", "Only this time", "Allow", "Not now", "Maybe later", "Skip", "No thanks", "Got it")
                        .firstOrNull { p -> hasExact(p) }
                } else null
                val inTimeline = hasExact("Split") || (hasExact("Audio") && hasExact("Text")) || hasExact("Export")

                decided = when {
                    popupMatch != null -> {
                        dismissedPopupCount++
                        JSONObject().put("op", "tap_label").put("target", popupMatch).put("say", "Dismissing '$popupMatch' popup...")
                    }
                    !hasLabel("New project") && !pickedMediaOnce && !inTimeline && hasExact("Edit") ->
                        JSONObject().put("op", "tap_label").put("target", "Edit").put("say", "Opening CapCut Edit tab...")
                    hasLabel("New project") ->
                        JSONObject().put("op", "tap_label").put("target", "New project").put("say", "Tapping New project in CapCut...")
                    (hasLabel("Videos") || hasLabel("Photos") || hasLabel("Recents") || hasLabel("Albums")) && !pickedMediaOnce -> {
                        pickedMediaOnce = true
                        JSONObject().put("op", "tap_first_media").put("say", "Selecting top video clip from gallery...")
                    }
                    hasLabel("Add (1)") ->
                        JSONObject().put("op", "tap_label").put("target", "Add (1)").put("say", "Adding clip to CapCut timeline...")
                    hasLabel("Add") && pickedMediaOnce ->
                        JSONObject().put("op", "tap_label").put("target", "Add").put("say", "Loading clip into CapCut timeline...")
                    inTimeline && !appliedFilterOnce -> {
                        appliedFilterOnce = true
                        when {
                            goalLow.contains("caption") || goalLow.contains("subtitle") ->
                                JSONObject().put("op", "tap_label").put("target", if (hasLabel("Auto captions")) "Auto captions" else "Text").put("say", "Clip loaded! Opening Captions right in front of you...")
                            goalLow.contains("split") || goalLow.contains("cut") ->
                                JSONObject().put("op", "tap_label").put("target", "Split").put("say", "Clip loaded! Tapping Split in front of you...")
                            goalLow.contains("audio") || goalLow.contains("music") ->
                                JSONObject().put("op", "tap_label").put("target", "Audio").put("say", "Clip loaded! Opening Audio tools...")
                            goalLow.contains("adjust") || goalLow.contains("color") ->
                                JSONObject().put("op", "tap_label").put("target", "Adjust").put("say", "Clip loaded! Opening Adjust tools...")
                            hasLabel("Filters") ->
                                JSONObject().put("op", "tap_label").put("target", "Filters").put("say", "Clip loaded! Opening Filters right in front of you...")
                            hasLabel("Edit") ->
                                JSONObject().put("op", "tap_label").put("target", "Edit").put("say", "Clip loaded! Opening Edit tools in front of you...")
                            else ->
                                JSONObject().put("op", "done").put("say", "CapCut timeline is ready in front of you! Tell me 'Split', 'Auto captions', 'Filters', 'Adjust', or 'Export'.")
                        }
                    }
                    labels.size < 3 && splashWaits < 3 -> {
                        splashWaits++
                        JSONObject().put("op", "wait_ms").put("ms", 1400).put("say", "Waiting for CapCut splash screen to load...")
                    }
                    else -> JSONObject().put("op", "done").put("say", "CapCut timeline is ready in front of you! Tell me 'Split', 'Auto captions', 'Filters', 'Adjust', or 'Export'.")
                }
            }

            if (decided == null) break
            val op = decided.optString("op", "done")
            val say = decided.optString("say", "").trim()
            if (say.isNotEmpty()) {
                onProgress(say)
                finalSummary = say
            }
            if (op == "done") {
                return finalSummary
            }

            val stepObj = when (op) {
                "launch_app" -> {
                    val appName = decided.optString("app", "CapCut")
                    val (l, p) = resolvePackageOnDevice(context, appName)
                    launchAppDirect(context, p, l)
                    history.add("Launched $l")
                    runCatching { Thread.sleep(1700L) }
                    continue
                }
                "tap_label" -> step("find_click", mapOf("queries" to listOf(decided.optString("target")), "partial" to true))
                "tap_xy" -> step("tap_xy", mapOf("x" to decided.optInt("x", 0), "y" to decided.optInt("y", 0)))
                "tap_first_media" -> step("tap_first_media", emptyMap())
                "tap_shutter" -> step("tap_shutter", emptyMap())
                "type_text" -> step("find_input", mapOf("queries" to listOf("Message", "Type a message", "Search", "Text"), "text" to decided.optString("text"), "fallback_any_editable" to true))
                "scroll" -> step("scroll", mapOf("direction" to decided.optString("direction", "down")))
                "wait_ms" -> step("wait_ms", mapOf("ms" to decided.optLong("ms", 1000L)))
                else -> {
                    return finalSummary
                }
            }
            val res = acc.executePlan(JSONObject().put("steps", JSONArray().put(stepObj)))
            history.add("$op(${decided.optString("target", "")}) -> ${res.optBoolean("ok")}")
            runCatching { Thread.sleep(1150L) }
        }
        return finalSummary
    }

    private fun decideStepWithDeviceGemini(
        key: String,
        goal: String,
        stepIdx: Int,
        history: List<String>,
        imgB64: String?,
        activePkg: String,
        nodes: JSONArray,
    ): JSONObject? {
        val compactNodes = JSONArray()
        for (i in 0 until minOf(nodes.length(), 40)) {
            val n = nodes.optJSONObject(i) ?: continue
            val lbl = n.optString("label", "").trim()
            if (lbl.isNotEmpty() || n.optBoolean("clickable") || n.optBoolean("editable")) {
                compactNodes.put(JSONObject().apply {
                    put("label", lbl.take(55))
                    put("clickable", n.optBoolean("clickable"))
                    put("editable", n.optBoolean("editable"))
                    put("cx", n.optInt("cx"))
                    put("cy", n.optInt("cy"))
                })
            }
        }
        val prompt = "You are JARVIS Autonomous Android Agent executing a user's request step-by-step live in front of them.\n" +
            "Goal: $goal\nStep: $stepIdx\nActive Package: $activePkg\nPrevious: ${history.joinToString("; ").ifEmpty { "None" }}\n" +
            "Visible Nodes: $compactNodes\n\n" +
            "If splash screen is loading (nodes < 3), return op=\"wait_ms\" ms=1300. If popup/ad/permission (Skip, Close, Not now, Agree, Allow) blocks UI, dismiss it first. For CapCut, ensure Edit tab -> New project -> tap_first_media -> Add -> Filters/Split/Captions.\n" +
            "Reply ONLY with valid JSON for the SINGLE next action:\n" +
            "Allowed `op`: \"launch_app\"(app), \"tap_label\"(target), \"tap_xy\"(x,y), \"tap_first_media\", \"tap_shutter\", \"type_text\"(text), \"scroll\"(direction=down|up|left|right), \"wait_ms\"(ms), \"done\".\n" +
            "Schema: {\"op\":\"...\",\"target\":\"\",\"text\":\"\",\"app\":\"\",\"direction\":\"\",\"x\":0,\"y\":0,\"ms\":900,\"say\":\"brief status\"}"

        val parts = JSONArray().put(JSONObject().put("text", prompt))
        if (!imgB64.isNullOrBlank()) {
            parts.put(JSONObject().put("inline_data", JSONObject().put("mime_type", "image/jpeg").put("data", imgB64)))
        }
        val body = JSONObject().apply {
            put("contents", JSONArray().put(JSONObject().put("parts", parts)))
            put("generationConfig", JSONObject().apply {
                put("temperature", 0.2)
                put("maxOutputTokens", 240)
            })
        }
        val req = Request.Builder()
            .url("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key=$key")
            .post(body.toString().toRequestBody("application/json".toMediaType()))
            .build()
        return runCatching {
            httpClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) null else {
                    val raw = JSONObject(resp.body?.string() ?: "{}")
                        .optJSONArray("candidates")?.optJSONObject(0)
                        ?.optJSONObject("content")?.optJSONArray("parts")
                        ?.optJSONObject(0)?.optString("text", "")?.trim().orEmpty()
                    val cleaned = raw.trim('`').removePrefix("json").trim()
                    JSONObject(cleaned)
                }
            }
        }.getOrNull()
    }

    fun analyzeLiveScreen(context: Context, question: String, allowScreenshot: Boolean = true): JSONObject {
        val acc = JarvisAccessibilityService.instance
        val projFrame = JarvisScreenProjectionService.latestFrameB64
        val projActive = JarvisScreenProjectionService.isActive && !projFrame.isNullOrBlank()
        if (acc == null && !projActive) {
            return JSONObject().apply {
                put("ok", false)
                put("suggestion", "Screen Share permission grant karein ya Accessibility ON karein tab JARVIS live screen dekh sakta hai.")
                put("next_command", "")
            }
        }

        val activePkg = acc?.getActivePackageName().orEmpty().ifEmpty { if (projActive) "Android Live Screen" else "" }
        val nodes = acc?.dumpInteractiveNodes() ?: JSONArray()
        latestNodes = nodes

        var imgB64: String? = if (projActive) projFrame else null
        if (imgB64.isNullOrBlank() && allowScreenshot && acc != null) {
            val latch = java.util.concurrent.CountDownLatch(1)
            acc.captureScreenBase64 { b64 ->
                imgB64 = b64
                latch.countDown()
            }
            runCatching { latch.await(2600L, TimeUnit.MILLISECONDS) }
        }

        val q = question.ifBlank { "What is on my screen right now and what should I do next?" }
        val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val host = prefs.getString("server_host", "")?.trim().orEmpty()
        val port = prefs.getInt("http_port", 8765)
        val token = prefs.getString("token", "")?.trim().orEmpty()

        // Priority 1: Paired PC Server Multimodal Screen-Share Analyzer
        if (host.isNotEmpty() && token.isNotEmpty()) {
            val srvObj = runCatching {
                val payload = JSONObject().apply {
                    put("question", q)
                    put("image_b64", imgB64 ?: "")
                    put("active_app", activePkg)
                    put("nodes", nodes)
                }
                val req = Request.Builder()
                    .url("http://$host:$port/api/screen/analyze")
                    .addHeader("Authorization", "Bearer $token")
                    .post(payload.toString().toRequestBody("application/json".toMediaType()))
                    .build()
                httpClient.newCall(req).execute().use { resp ->
                    if (resp.isSuccessful) JSONObject(resp.body?.string() ?: "{}") else null
                }
            }.getOrNull()
            if (srvObj != null && srvObj.optBoolean("ok", false)) {
                val nextCmd = srvObj.optString("next_command", "").trim()
                if (nextCmd.isNotEmpty()) lastSuggestedCommand = nextCmd
                return srvObj
            }
        }

        val labels = mutableListOf<String>()
        for (i in 0 until nodes.length()) {
            val lbl = nodes.optJSONObject(i)?.optString("label", "")?.trim().orEmpty()
            if (lbl.isNotEmpty() && lbl !in labels) labels.add(lbl)
        }
        val labelSummary = labels.take(28).joinToString(", ")

        // Priority 2: On-Device Gemini Vision Multimodal REST API
        val key = prefs.getString("device_gemini_key", "")?.trim().orEmpty()
        if (key.isNotEmpty()) {
            val parts = JSONArray().put(
                JSONObject().put(
                    "text",
                    "You are JARVIS Live Screen Share Assistant. Look at the active Android screen and controls.\n" +
                        "Reply ONLY in valid JSON with keys:\n" +
                        "- \"suggestion\": 1-2 short natural sentences (English/Hinglish) describing what's visible & advising exact next step.\n" +
                        "- \"next_command\": short actionable JARVIS command like \"tap Split\" or \"scroll down\" or \"\" if none.\n\n" +
                        "Active package: $activePkg\nVisible controls: $labelSummary\nUser question: $q"
                )
            )
            if (!imgB64.isNullOrBlank()) {
                parts.put(
                    JSONObject().put(
                        "inline_data",
                        JSONObject().put("mime_type", "image/jpeg").put("data", imgB64)
                    )
                )
            }
            val bodyJson = JSONObject().apply {
                put("contents", JSONArray().put(JSONObject().put("parts", parts)))
                put("generationConfig", JSONObject().apply {
                    put("temperature", 0.3)
                    put("maxOutputTokens", 240)
                })
            }
            val req = Request.Builder()
                .url("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key=$key")
                .post(bodyJson.toString().toRequestBody("application/json".toMediaType()))
                .build()
            val gemParsed = runCatching {
                httpClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) null else {
                        val txt = JSONObject(resp.body?.string() ?: "{}")
                            .optJSONArray("candidates")?.optJSONObject(0)
                            ?.optJSONObject("content")?.optJSONArray("parts")
                            ?.optJSONObject(0)?.optString("text", "")?.trim().orEmpty()
                        val cleanedJson = txt.trim('`').removePrefix("json").trim()
                        if (cleanedJson.startsWith("{")) JSONObject(cleanedJson)
                        else JSONObject().put("suggestion", txt).put("next_command", "")
                    }
                }
            }.getOrNull()
            if (gemParsed != null && gemParsed.optString("suggestion", "").isNotBlank()) {
                val nextCmd = gemParsed.optString("next_command", "").trim()
                if (nextCmd.isNotEmpty()) lastSuggestedCommand = nextCmd
                return JSONObject().apply {
                    put("ok", true)
                    put("provider", if (!imgB64.isNullOrBlank()) "gemini-vision" else "gemini")
                    put("suggestion", gemParsed.optString("suggestion"))
                    put("next_command", nextCmd)
                }
            }
        }

        // Priority 3: Local Interactive Nodes Advisor (works offline in ANY app!)
        val suggestion = if (labels.isNotEmpty()) {
            val cmd = "tap ${labels.first()}"
            lastSuggestedCommand = cmd
            "On ${activePkg.substringAfterLast('.').ifEmpty { "Screen" }}, I see: ${labels.take(6).joinToString(", ")}. Tell me which option to tap or ask me to apply '$cmd'."
        } else {
            "I am monitoring your screen ($activePkg). Ask me to scroll, swipe, type, or tap any visible option."
        }
        return JSONObject().apply {
            put("ok", true)
            put("provider", "screen-tree")
            put("suggestion", suggestion)
            put("next_command", lastSuggestedCommand)
        }
    }

    private fun tryUniversalScreenAction(context: Context, rawText: String): JSONObject? {
        val acc = JarvisAccessibilityService.instance ?: return null
        val lower = rawText.lowercase(Locale.ROOT).trim()

        // 1. User asking for screen-share analysis / next-step suggestions
        val wantsSuggestion = listOf(
            "what should i do", "kya karu", "kya kru", "aage kya", "age kya",
            "suggest", "suggestion", "screen dekho", "dekho screen", "what's on screen",
            "screen share", "screenshare", "help me", "guide me", "kahan dabau", "kha dabau",
        ).any { lower.contains(it) }
        if (wantsSuggestion) {
            val res = analyzeLiveScreen(context, rawText, allowScreenshot = true)
            return JSONObject().apply {
                put("provider", res.optString("provider", "screen-tree"))
                put("reply", res.optString("suggestion"))
                put("next_command", res.optString("next_command", ""))
                put("pending_actions", JSONArray())
                put("await_voice_confirm", false)
                put("executed", false)
            }
        }

        // 2. Follow-up approval of JARVIS's suggested next step
        if (lastSuggestedCommand.isNotEmpty() && lower in listOf("do it", "haan karo", "kar do", "krdo", "apply it", "yes do it", "yahi karo")) {
            val cmd = lastSuggestedCommand
            lastSuggestedCommand = ""
            return JSONObject(handleLocalApi(context, "/api/chat", JSONObject().put("text", cmd).toString()))
        }

        // 3. Universal fuzzy match across LIVE visible UI elements inside ANY open app!
        val hasExplicitUiVerb = Regex("\\b(?:tap|click|press|select|dabao|click\\s*karo|tap\\s*karo)\\b").containsMatchIn(lower)
        val isCasualChat = Regex(
            "\\b(?:kaise|kaisa|kaisi|kya|kyu|kyon|kab|kaun|kahan|hello|hi|hey|hii|hlo|aur|bhai|yaar|dost|how|what|why|who|when|where|good\\s+morning|good\\s+night|thanks|thank\\s+you|acha|accha|theek|thik|mast|badhiya|badiya|sunao|batao)\\b",
        ).containsMatchIn(lower)
        if (!hasExplicitUiVerb && (isCasualChat || lower.endsWith("?"))) return null

        val stopWords = setOf(
            "the", "and", "for", "my", "this", "that", "button", "option", "icon",
            "tap", "click", "press", "select", "open", "karo", "krdo", "kar", "do",
            "dabao", "par", "pe", "pr", "ko", "me", "mein", "please", "jarvis",
            "kaise", "kya", "ho", "hai", "hain", "hum", "tum", "aap", "bhai", "yaar",
        )
        val tokens = lower.replace(Regex("[^\\w\\s]"), " ").split(Regex("\\s+")).filter { it.length >= 3 && it !in stopWords }
        if (tokens.isEmpty()) return null

        val nodes = acc.dumpInteractiveNodes()
        var bestScore = 0
        var bestNode: JSONObject? = null
        for (i in 0 until nodes.length()) {
            val n = nodes.optJSONObject(i) ?: continue
            val lbl = n.optString("label", "").trim()
            if (lbl.isEmpty()) continue
            val lblLow = lbl.lowercase(Locale.ROOT)
            var score = 0
            for (tok in tokens) {
                if (lblLow == tok) score += 5
                else if (Regex("\\b${Regex.escape(tok)}\\b").containsMatchIn(lblLow)) score += 3
                else if (hasExplicitUiVerb && lblLow.contains(tok)) score += 2
            }
            if (score > 0 && n.optBoolean("clickable", false)) score += 1
            if (score > bestScore) {
                bestScore = score
                bestNode = n
            }
        }
        val minScore = if (hasExplicitUiVerb) 3 else 5
        if (bestNode != null && bestScore >= minScore) {
            val label = bestNode.optString("label")
            val p = makePlan(
                "tap", "Active Screen", acc.getActivePackageName(),
                "Tap $label", "Tap '$label'", label, "", false,
                listOf(step("find_click", mapOf("queries" to listOf(label), "partial" to true))),
            )
            val exec = executeViaAccessibility(context, p)
            return JSONObject().apply {
                put("provider", "local-phone")
                put("reply", if (exec.optBoolean("ok")) "Tapped '$label'." else exec.optString("message"))
                put("pending_actions", JSONArray())
                put("await_voice_confirm", false)
                put("executed", exec.optBoolean("ok"))
            }
        }
        return null
    }

    fun processDirectAudioBytes(context: Context, wavBytes: ByteArray): JSONObject {
        val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val host = prefs.getString("server_host", "")?.trim().orEmpty()
        val port = prefs.getInt("http_port", 8765)
        val token = prefs.getString("token", "")?.trim().orEmpty()
        val gemKey = prefs.getString("device_gemini_key", "")?.trim().orEmpty()
        val audioB64 = JarvisAudioVoiceEngine.encodeWavBase64(wavBytes)

        var scrB64 = if (JarvisScreenProjectionService.isActive) JarvisScreenProjectionService.latestFrameB64.orEmpty() else ""
        if (scrB64.isEmpty() && screenShareActive) {
            JarvisAccessibilityService.instance?.let { acc ->
                val latch = java.util.concurrent.CountDownLatch(1)
                acc.captureScreenBase64 { b ->
                    scrB64 = b ?: ""
                    latch.countDown()
                }
                runCatching { latch.await(1600L, TimeUnit.MILLISECONDS) }
            }
        }
        val activePkg = JarvisAccessibilityService.instance?.getActivePackageName().orEmpty()

        // Priority 1: Direct PC Server `/api/voice_chat` (no STT hop on phone!)
        if (host.isNotEmpty() && token.isNotEmpty()) {
            val srvObj = runCatching {
                val payload = JSONObject().apply {
                    put("audio_b64", audioB64)
                    put("mime_type", "audio/wav")
                    put("screen_image_b64", scrB64)
                    put("active_app", activePkg)
                }
                val req = Request.Builder()
                    .url("http://$host:$port/api/voice_chat")
                    .addHeader("Authorization", "Bearer $token")
                    .post(payload.toString().toRequestBody("application/json".toMediaType()))
                    .build()
                httpClient.newCall(req).execute().use { resp ->
                    if (resp.isSuccessful) JSONObject(resp.body?.string() ?: "{}") else null
                }
            }.getOrNull()
            if (srvObj != null && !srvObj.optString("reply", "").isNullOrBlank()) {
                val tr = srvObj.optString("transcript", "").trim()
                val cmdExecutedOrPending = srvObj.optBoolean("executed", false) ||
                    (srvObj.optJSONArray("pending_actions")?.length() ?: 0) > 0
                if (tr.isNotEmpty() && !cmdExecutedOrPending && activePkg.isNotEmpty()) {
                    // Check if on-device CapCut/Accessibility route can also execute straight on phone!
                    val localAttempt = runCatching {
                        JSONObject(handleLocalApi(context, "/api/chat", JSONObject().put("text", tr).toString()))
                    }.getOrNull()
                    if (localAttempt != null && localAttempt.optBoolean("executed", false)) {
                        localAttempt.put("transcript", tr)
                        return localAttempt
                    }
                }
                return srvObj
            }
        }

        // Priority 2: Direct On-Device Gemini Audio -> Single-Shot Response (~1.0s)
        if (gemKey.isNotEmpty()) {
            val sys = "You are J.A.R.V.I.S. talking warmly and naturally like a close real friend ('bhai / yaar' in Hinglish, natural friend in English).\n" +
                "Active Phone App: ${activePkg.ifEmpty { "Unknown" }}\n" +
                "Listen directly to the user's audio (English/Hindi/Hinglish) and return ONLY JSON:\n" +
                "- \"transcript\": exact phrase the user spoke\n" +
                "- \"intent\": \"command\" if asking to open/control any phone app (CapCut/WhatsApp/Instagram/Camera/Split/Filter/Text/Export/Scroll/Tap) else \"chat\"\n" +
                "- \"reply\": concise natural friendly answer (1-2 crisp sentences, or empty if command)"
            val parts = JSONArray().put(JSONObject().put("text", "Understand the user's voice turn and output the JSON object."))
            if (scrB64.length > 64) {
                parts.put(JSONObject().put("inline_data", JSONObject().put("mime_type", "image/jpeg").put("data", scrB64)))
            }
            parts.put(JSONObject().put("inline_data", JSONObject().put("mime_type", "audio/wav").put("data", audioB64)))

            val contentsArr = JSONArray()
            val histCopy = synchronized(deviceChatHistory) { deviceChatHistory.toList() }
            for ((role, msg) in histCopy.takeLast(8)) {
                contentsArr.put(JSONObject().put("role", role).put("parts", JSONArray().put(JSONObject().put("text", msg))))
            }
            contentsArr.put(JSONObject().put("role", "user").put("parts", parts))

            val bodyJson = JSONObject().apply {
                put("system_instruction", JSONObject().put("parts", JSONArray().put(JSONObject().put("text", sys))))
                put("contents", contentsArr)
                put("generationConfig", JSONObject().apply {
                    put("temperature", 0.45)
                    put("maxOutputTokens", 240)
                })
            }
            val req = Request.Builder()
                .url("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key=$gemKey")
                .post(bodyJson.toString().toRequestBody("application/json".toMediaType()))
                .build()
            val parsedTurn = runCatching {
                httpClient.newCall(req).execute().use { resp ->
                    if (!resp.isSuccessful) null else {
                        val txt = JSONObject(resp.body?.string() ?: "{}")
                            .optJSONArray("candidates")?.optJSONObject(0)
                            ?.optJSONObject("content")?.optJSONArray("parts")
                            ?.optJSONObject(0)?.optString("text", "")?.trim().orEmpty()
                        JarvisAudioVoiceEngine.parseTurnJson(txt)
                    }
                }
            }.getOrNull()

            if (parsedTurn != null) {
                val transcript = parsedTurn.optString("transcript", "").trim()
                val intent = parsedTurn.optString("intent", "chat").lowercase(Locale.ROOT)
                val reply = parsedTurn.optString("reply", "").trim()
                if (intent == "command" && transcript.isNotEmpty()) {
                    val routed = JSONObject(handleLocalApi(context, "/api/chat", JSONObject().put("text", transcript).toString()))
                    routed.put("transcript", transcript)
                    return routed
                }
                val finalReply = reply.ifEmpty { "Haan bhai, bolo!" }
                if (transcript.isNotEmpty()) {
                    synchronized(deviceChatHistory) {
                        deviceChatHistory.add(Pair("user", transcript))
                        deviceChatHistory.add(Pair("model", finalReply))
                        while (deviceChatHistory.size > 12) deviceChatHistory.removeAt(0)
                    }
                }
                return JSONObject().apply {
                    put("transcript", transcript)
                    put("reply", finalReply)
                    put("provider", "gemini-direct")
                    put("pending_actions", JSONArray())
                    put("await_voice_confirm", false)
                    put("executed", false)
                }
            }
        }

        return JSONObject().put("fallback_needed", true).put("reply", "")
    }

    private fun askDeviceGemini(context: Context, userText: String): String {
        val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val key = prefs.getString("device_gemini_key", "")?.trim() ?: ""
        if (key.isEmpty()) {
            val lower = userText.lowercase(Locale.ROOT).trim()
            if (Regex("\\b(?:kaise|kaisa|kaisi|kya haal|how are you|what'?s up|sup)\\b").containsMatchIn(lower)) {
                return "Sab badhiya yaar! Tu suna, kya scene chal raha hai aaj?"
            }
            if (Regex("\\b(?:hi|hello|hey|hii|hlo|namaste|aur bhai)\\b").containsMatchIn(lower)) {
                return "Hey bhai! Bolo kya haal hai, kya karna hai aaj?"
            }
            return "Main abhi offline phone mode me hoon yaar — WhatsApp/Instagram/App commands seedha bol de, ya full casual AI chat ke liye SETTINGS me apna Gemini API key save kar de."
        }
        val url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key=$key"
        val sys = "You are J.A.R.V.I.S., talking warmly and naturally like a close real friend ('bhai / yaar' tone in casual Hinglish, warm human buddy in English). Always reply directly to what the user just asked in 1-3 crisp sentences, matching their language (Hinglish, Hindi, or English). Never dump random device specs or robotic capability lists unless asked."
        val contentsArr = JSONArray()
        val histCopy = synchronized(deviceChatHistory) { deviceChatHistory.toList() }
        for ((role, msg) in histCopy) {
            contentsArr.put(JSONObject().apply {
                put("role", role)
                put("parts", JSONArray().put(JSONObject().put("text", msg)))
            })
        }
        contentsArr.put(JSONObject().apply {
            put("role", "user")
            put("parts", JSONArray().put(JSONObject().put("text", userText)))
        })
        val bodyJson = JSONObject().apply {
            put("system_instruction", JSONObject().put("parts", JSONArray().put(JSONObject().put("text", sys))))
            put("contents", contentsArr)
            put("generationConfig", JSONObject().apply {
                put("temperature", 0.55)
                put("maxOutputTokens", 220)
            })
        }
        val req = Request.Builder()
            .url(url)
            .post(bodyJson.toString().toRequestBody("application/json".toMediaType()))
            .build()
        return runCatching {
            httpClient.newCall(req).execute().use { resp ->
                val raw = resp.body?.string() ?: ""
                if (!resp.isSuccessful) {
                    "Gemini request returned HTTP ${resp.code}. Check your API key in SETTINGS."
                } else {
                    val obj = JSONObject(raw)
                    val cands = obj.optJSONArray("candidates")
                    val text = cands?.optJSONObject(0)?.optJSONObject("content")
                        ?.optJSONArray("parts")?.optJSONObject(0)?.optString("text", "")
                    val replyText = text?.trim().orEmpty().ifEmpty { "Empty response from Gemini." }
                    synchronized(deviceChatHistory) {
                        deviceChatHistory.add(Pair("user", userText))
                        deviceChatHistory.add(Pair("model", replyText))
                        while (deviceChatHistory.size > 12) deviceChatHistory.removeAt(0)
                    }
                    replyText
                }
            }
        }.getOrElse { "Network error reaching Gemini: ${it.message}" }
    }

    fun getInstalledLauncherCatalog(context: Context): JSONArray {
        val out = JSONArray()
        val seen = HashSet<String>()
        for ((_, pair) in APP_ALIASES) {
            if (seen.add(pair.second)) {
                out.put(JSONObject().put("name", pair.first).put("package", pair.second))
            }
        }
        val pm = context.packageManager
        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        for (ri in pm.queryIntentActivities(mainIntent, 0)) {
            val pkg = ri.activityInfo?.packageName ?: continue
            if (out.length() >= 24) break
            if (seen.add(pkg)) {
                val label = ri.loadLabel(pm)?.toString() ?: pkg
                out.put(JSONObject().put("name", label).put("package", pkg))
            }
        }
        return out
    }

    fun handleLocalApi(context: Context, path: String, bodyJson: String): String {
        val body = runCatching { JSONObject(bodyJson.ifBlank { "{}" }) }.getOrDefault(JSONObject())
        val accOn = JarvisAccessibilityService.instance != null
        val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val hasGemKey = !prefs.getString("device_gemini_key", "").isNullOrBlank()

        fun buildBridgeObj(): JSONObject {
            val pendingArr = JSONArray().apply { pendingPlans.values.forEach { put(it) } }
            return JSONObject().apply {
                put("mode", if (accOn) "accessibility_apk" else "android_apk_no_acc")
                put("standalone", true)
                put("combat_core", combatCore)
                put("ai_provider", if (hasGemKey) "gemini" else "on-device")
                put("ai_model", if (hasGemKey) "gemini-3.1-flash-lite" else "local-router")
                put("has_device_gemini_key", hasGemKey)
                put("accessibility_enabled", accOn)
                put("pending_actions", pendingArr)
                put("latest_screen_nodes", latestNodes)
                put("android_devices", JSONArray().put(JSONObject().apply {
                    put("device_name", android.os.Build.MODEL)
                    put("accessibility_enabled", accOn)
                }))
                put("adb_devices", JSONArray())
                put("adb_available", false)
            }
        }

        return when (path) {
            "/api/bootstrap" -> JSONObject().apply {
                put("ws_port", 0)
                put("standalone", true)
                put("apk_ready", true)
                put("bridge", buildBridgeObj())
                put("apps", getInstalledLauncherCatalog(context))
                put("messages", JSONArray().apply { recentMessages.forEach { put(it) } })
            }.toString()

            "/api/status" -> buildBridgeObj().toString()

            "/api/theme" -> {
                combatCore = body.optBoolean("combat_core", false)
                JSONObject().put("ok", true).put("combat_core", combatCore).toString()
            }

            "/api/device_gemini_key" -> {
                val key = body.optString("api_key", "").trim()
                prefs.edit().putString("device_gemini_key", key).apply()
                JSONObject().put("ok", true).put("has_key", key.isNotEmpty()).put("bridge", buildBridgeObj()).toString()
            }

            "/api/app/launch" -> {
                val appQ = body.optString("app", "").trim()
                val (label, pkg) = resolvePackageOnDevice(context, appQ)
                val plan = makePlan("open_app", label, pkg, "Launch $label", "Open $label", label, "", false, listOf(step("launch_app", mapOf("package" to pkg, "app_name" to label))))
                val res = executeViaAccessibility(context, plan)
                JSONObject().put("ok", res.optBoolean("ok")).put("message", res.optString("message")).put("plan", plan).toString()
            }

            "/api/screen/refresh" -> {
                val nodes = JarvisAccessibilityService.instance?.dumpInteractiveNodes() ?: JSONArray()
                latestNodes = nodes
                JSONObject().put("ok", accOn).put("nodes", nodes).toString()
            }

            "/api/screen/analyze" -> {
                analyzeLiveScreen(
                    context,
                    body.optString("question", ""),
                    allowScreenshot = body.optBoolean("capture", true),
                ).toString()
            }

            "/api/confirm" -> {
                val aid = body.optString("action_id", "")
                val edited = if (body.has("payload_text")) body.optString("payload_text", "") else null
                val plan = pendingPlans.remove(aid)
                    ?: return JSONObject().put("ok", false).put("reply", "No pending action found.").toString()
                if (!edited.isNullOrBlank()) {
                    plan.put("payload_text", edited)
                    val steps = plan.optJSONArray("steps") ?: JSONArray()
                    for (i in 0 until steps.length()) {
                        val s = steps.getJSONObject(i)
                        if (s.optString("op") == "find_input") {
                            val qs = s.optJSONObject("params")?.optJSONArray("queries")?.toString()?.lowercase(Locale.ROOT) ?: ""
                            if (!qs.contains("search")) {
                                s.optJSONObject("params")?.put("text", edited)
                            }
                        }
                    }
                }
                val res = executeViaAccessibility(context, plan)
                val ok = res.optBoolean("ok")
                val reply = if (ok) "Done on ${plan.optString("app_name")}: ${res.optString("message")}" else res.optString("message")
                JSONObject().put("ok", ok).put("provider", "local-confirm").put("reply", reply).put("plan", plan).toString()
            }

            "/api/cancel" -> {
                val aid = body.optString("action_id", "")
                val plan = pendingPlans.remove(aid)
                JSONObject().put("ok", true).put("provider", "local-cancel").put("reply", if (plan != null) "Cancelled: ${plan.optString("title")}." else "Cancelled.").toString()
            }

            "/api/chat" -> {
                val text = body.optString("text", "").trim()
                if (text.isEmpty()) return JSONObject().put("reply", "").toString()
                val lower = text.lowercase(Locale.ROOT)

                if (listOf("red mode", "combat mode", "lal mode").any { lower.contains(it) }) {
                    combatCore = true
                    return JSONObject().put("reply", "Combat core engaged. Center JARVIS circle switched to Crimson.").put("combat_core", true).put("pending_actions", JSONArray()).toString()
                }
                if (listOf("normal mode", "cyan mode", "disengage combat").any { lower.contains(it) }) {
                    combatCore = false
                    return JSONObject().put("reply", "Combat protocol disengaged. Obsidian Cyan restored.").put("combat_core", false).put("pending_actions", JSONArray()).toString()
                }

                // Voice follow-up confirmation ("yes bhejdo", "haan", "naa")
                val latestEntry = pendingPlans.entries.lastOrNull()
                if (latestEntry != null) {
                    val intent = matchConfirmationIntent(text)
                    if (intent == true) {
                        val confRes = JSONObject(handleLocalApi(context, "/api/confirm", JSONObject().put("action_id", latestEntry.key).toString()))
                        return JSONObject().apply {
                            put("provider", "local-confirm")
                            put("reply", confRes.optString("reply"))
                            put("executed", confRes.optBoolean("ok"))
                            put("pending_actions", JSONArray().apply { pendingPlans.values.forEach { put(it) } })
                            put("await_voice_confirm", pendingPlans.isNotEmpty())
                        }.toString()
                    }
                    if (intent == false) {
                        val cancRes = JSONObject(handleLocalApi(context, "/api/cancel", JSONObject().put("action_id", latestEntry.key).toString()))
                        return JSONObject().apply {
                            put("provider", "local-cancel")
                            put("reply", cancRes.optString("reply"))
                            put("executed", false)
                            put("pending_actions", JSONArray().apply { pendingPlans.values.forEach { put(it) } })
                            put("await_voice_confirm", pendingPlans.isNotEmpty())
                        }.toString()
                    }
                }

                // Autonomous live multi-step editing/task execution right in front of user
                if (isLiveAutonomousGoal(text)) {
                    val msg = runLiveGoalAgent(context, text) {}
                    return JSONObject().apply {
                        put("provider", "local-agent")
                        put("reply", msg)
                        put("pending_actions", JSONArray())
                        put("await_voice_confirm", false)
                        put("executed", true)
                    }.toString()
                }

                // Compound commands ("WhatsApp kholo aur scroll down karo", "Camera open karke pic click karo", etc.)
                val compoundSep = Regex("\\s+(?:aur\\s+phir|uske\\s+baad|and\\s+then|aur|phir|then)\\s+|\\s+(?:khol\\s*ke|kholke|open\\s*karke|open\\s*krke|karke|krke)\\s+", RegexOption.IGNORE_CASE)
                val routedSingle = parseLocalRoute(context, text)
                if (routedSingle == null && compoundSep.containsMatchIn(text)) {
                    val segs = text.split(compoundSep).map { it.trim() }.filter { it.isNotEmpty() }
                    if (segs.size >= 2) {
                        val firstCmd = if (Regex("(?:khol\\s*ke|kholke|open\\s*karke|open\\s*krke)", RegexOption.IGNORE_CASE).containsMatchIn(text) &&
                            !segs[0].lowercase(Locale.ROOT).contains("open") &&
                            !segs[0].lowercase(Locale.ROOT).contains("khol")
                        ) {
                            "open ${segs[0]}"
                        } else {
                            segs[0]
                        }
                        val subReplies = mutableListOf<String>()
                        var anyExec = false
                        val firstRes = JSONObject(handleLocalApi(context, "/api/chat", JSONObject().put("text", firstCmd).toString()))
                        subReplies.add(firstRes.optString("reply"))
                        anyExec = anyExec || firstRes.optBoolean("executed", false)
                        if (firstRes.optJSONArray("pending_actions")?.length() ?: 0 == 0) {
                            runCatching { Thread.sleep(1700L) }
                            val secondRes = JSONObject(handleLocalApi(context, "/api/chat", JSONObject().put("text", segs.drop(1).joinToString(" ")).toString()))
                            subReplies.add(secondRes.optString("reply"))
                            anyExec = anyExec || secondRes.optBoolean("executed", false)
                        }
                        return JSONObject().apply {
                            put("provider", "local-phone")
                            put("reply", subReplies.filter { it.isNotBlank() }.joinToString(" "))
                            put("pending_actions", JSONArray())
                            put("await_voice_confirm", false)
                            put("executed", anyExec)
                        }.toString()
                    }
                }

                val routed = routedSingle
                if (routed != null) {
                    val plan = routed.getJSONObject("plan")
                    if (plan.optBoolean("requires_confirmation", false)) {
                        pendingPlans[plan.getString("action_id")] = plan
                        return JSONObject().apply {
                            put("provider", "local-phone")
                            put("reply", routed.getString("reply"))
                            put("pending_actions", JSONArray().put(plan))
                            put("await_voice_confirm", true)
                            put("executed", false)
                        }.toString()
                    }
                    val exec = executeViaAccessibility(context, plan)
                    val ok = exec.optBoolean("ok")
                    return JSONObject().apply {
                        put("provider", "local-phone")
                        put("action_type", plan.optString("action_type"))
                        put("reply", if (ok) routed.getString("reply") else exec.optString("message"))
                        put("pending_actions", JSONArray())
                        put("await_voice_confirm", false)
                        put("executed", ok)
                    }.toString()
                }

                // Universal screen-aware action or visual suggestion if user is operating inside ANY open app
                val universalRes = tryUniversalScreenAction(context, text)
                if (universalRes != null) {
                    return universalRes.toString()
                }

                // Open-ended fallback: if Accessibility is ON and (Device Gemini key OR PC Server Bridge) exists,
                // handle UI commands inside ANY open app (especially CapCut / Instagram / WhatsApp!)
                val hostSrv = prefs.getString("server_host", "")?.trim().orEmpty()
                val tokSrv = prefs.getString("token", "")?.trim().orEmpty()
                val hasVisionBackend = hasGemKey || (hostSrv.isNotEmpty() && tokSrv.isNotEmpty())
                val accSvc = JarvisAccessibilityService.instance
                val activePkg = accSvc?.getActivePackageName()?.lowercase(Locale.ROOT).orEmpty()
                val inThirdPartyApp = activePkg.isNotEmpty() && !activePkg.contains("com.jarvis.mobile")
                val isQuestionOrCasual = lower.endsWith("?") || Regex(
                    "\\b(?:kaise|kaisa|kaisi|kyu|kyon|what|how|why|who|when|where|batao|samjhao|explain|matlab)\\b",
                ).containsMatchIn(lower)
                val looksUiCommand = inThirdPartyApp || Regex(
                    "\\b(?:karo|krdo|click|tap|edit|open|send|post|search|play|lagao|banao|dikhao|chala|add|select|crop|trim|cut|split|export)\\b",
                    RegexOption.IGNORE_CASE,
                ).containsMatchIn(text)
                if (!isQuestionOrCasual && accSvc != null && hasVisionBackend && looksUiCommand) {
                    val goalMsg = runLiveGoalAgent(context, text) {}
                    return JSONObject().apply {
                        put("provider", "local-agent")
                        put("reply", goalMsg)
                        put("pending_actions", JSONArray())
                        put("await_voice_confirm", false)
                        put("executed", true)
                    }.toString()
                }

                val aiReply = askDeviceGemini(context, text)
                JSONObject().apply {
                    put("reply", aiReply)
                    put("provider", if (hasGemKey) "gemini" else "on-device")
                    put("pending_actions", JSONArray())
                    put("await_voice_confirm", false)
                    put("executed", false)
                }.toString()
            }

            else -> JSONObject().put("error", "Unknown local endpoint").toString()
        }
    }
}
