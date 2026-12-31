package com.jarvis.mobile

import android.content.Context
import android.content.Intent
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
    private var latestNodes = JSONArray()
    private var combatCore: Boolean = false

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
    )

    private fun resolvePackageOnDevice(context: Context, query: String): Pair<String, String> {
        val clean = query.lowercase(Locale.ROOT)
            .replace(Regex("^(?:the|my|app|application)\\s+"), "")
            .replace(Regex("\\s+(?:app|application)$"), "")
            .trim()
        APP_ALIASES[clean]?.let { return it }
        for ((alias, pair) in APP_ALIASES) {
            if (clean.contains(alias)) return pair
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
        val cleanedOrig = orig.replace(
            Regex("\\b(?:please|plz|kindly|zara|jara|bhai|sir|yaar|mere\\s+phone\\s+me(?:in)?|phone\\s+me(?:in)?|mobile\\s+me(?:in)?)\\b", RegexOption.IGNORE_CASE),
            " ",
        ).replace(Regex("\\s+"), " ").trim()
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
                            step("wait_ms", mapOf("ms" to 1200)),
                            step("find_click", mapOf("queries" to listOf("Search", "Search…", "com.whatsapp:id/menuitem_search"))),
                            step("wait_ms", mapOf("ms" to 500)),
                            step("find_input", mapOf("queries" to listOf("Search…", "Search", "Type a name or number"), "text" to recip)),
                            step("wait_ms", mapOf("ms" to 900)),
                            step("find_click", mapOf("queries" to listOf(recip), "partial" to true, "skip_first_match_if_search_box" to true)),
                            step("wait_ms", mapOf("ms" to 600)),
                            step("find_input", mapOf("queries" to listOf("Message", "Type a message", "com.whatsapp:id/entry"), "text" to msg)),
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

        // 6. Immediate screen navigation & launch any app on THIS phone
        if (cleaned.contains("scroll down") || cleaned.contains("neeche scroll") || cleaned.contains("niche scroll")) {
            val p = makePlan("scroll_down", "Android UI", "", "Scroll Down", "Scroll down", "", "", false, listOf(step("scroll", mapOf("direction" to "down"))))
            return JSONObject().apply { put("reply", "Scrolling down."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("scroll up") || cleaned.contains("upar scroll")) {
            val p = makePlan("scroll_up", "Android UI", "", "Scroll Up", "Scroll up", "", "", false, listOf(step("scroll", mapOf("direction" to "up"))))
            return JSONObject().apply { put("reply", "Scrolling up."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned in listOf("back", "go back", "piche jao", "peeche jao", "back karo")) {
            val p = makePlan("back", "Android UI", "", "Back", "Navigate Back", "", "", false, listOf(step("global_action", mapOf("name" to "back"))))
            return JSONObject().apply { put("reply", "Going back."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned in listOf("home", "go home", "home screen", "home pe jao")) {
            val p = makePlan("home", "Android UI", "", "Home", "Go Home", "", "", false, listOf(step("global_action", mapOf("name" to "home"))))
            return JSONObject().apply { put("reply", "Going to Home screen."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("read screen") || cleaned.contains("screen padho")) {
            val p = makePlan("read_screen", "Android UI", "", "Scan Screen", "Read visible elements", "", "", false, listOf(step("read_screen", emptyMap())))
            return JSONObject().apply { put("reply", "Scanning phone screen."); put("plan", p); put("execute_now", true) }
        }
        val tapM = Regex("^(?:tap|click|press)\\s+(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (tapM != null) {
            val target = tapM.groupValues[1].trim()
            val p = makePlan("tap", "Android UI", "", "Tap $target", "Tap '$target'", target, "", false, listOf(step("find_click", mapOf("queries" to listOf(target), "partial" to true))))
            return JSONObject().apply { put("reply", "Tapping $target."); put("plan", p); put("execute_now", true) }
        }

        // Live CapCut timeline/editor voice commands (great with Floating Live Bubble!)
        if ((cleaned.contains("split") || cleaned.contains("cut clip")) && (cleaned.contains("capcut") || cleaned.contains("clip") || cleaned.contains("video"))) {
            val p = makePlan("capcut_split", "CapCut", "com.lemon.lvoverseas", "CapCut Split", "Tap Split in CapCut", "Split", "", false, listOf(step("find_click", mapOf("queries" to listOf("Split"), "partial" to true))))
            return JSONObject().apply { put("reply", "Tapping Split in CapCut."); put("plan", p); put("execute_now", true) }
        }
        if ((cleaned.contains("caption") || cleaned.contains("subtitle")) && (cleaned.contains("capcut") || cleaned.contains("lagao") || cleaned.contains("add"))) {
            val p = makePlan("capcut_captions", "CapCut", "com.lemon.lvoverseas", "CapCut Captions", "Tap Auto captions in CapCut", "Auto captions", "", false, listOf(step("find_click", mapOf("queries" to listOf("Auto captions", "Captions", "Text"), "partial" to true))))
            return JSONObject().apply { put("reply", "Opening Auto Captions in CapCut."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("capcut export") || cleaned.contains("export video") || cleaned.contains("video export")) {
            val p = makePlan("capcut_export", "CapCut", "com.lemon.lvoverseas", "CapCut Export", "Tap Export in CapCut", "Export", "", false, listOf(step("find_click", mapOf("queries" to listOf("Export"), "partial" to true))))
            return JSONObject().apply { put("reply", "Tapping Export in CapCut."); put("plan", p); put("execute_now", true) }
        }
        if (cleaned.contains("capcut new project") || cleaned.contains("new project capcut")) {
            val p = makePlan("capcut_new_project", "CapCut", "com.lemon.lvoverseas", "CapCut New Project", "Tap New project in CapCut", "New project", "", false, listOf(step("find_click", mapOf("queries" to listOf("New project"), "partial" to true))))
            return JSONObject().apply { put("reply", "Starting New Project in CapCut."); put("plan", p); put("execute_now", true) }
        }

        val openM = Regex("^(?:open|launch|start)\\s+(.+)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
            ?: Regex("^(.+?)\\s+(?:kholo|khol\\s*do|kholdo|chalao|open\\s*karo|open\\s*krdo)$", RegexOption.IGNORE_CASE).find(cleanedOrig)
        if (openM != null) {
            val q = openM.groupValues[1].trim()
            val (label, pkg) = resolvePackageOnDevice(context, q)
            val p = makePlan("open_app", label, pkg, "Launch $label", "Open $label", label, "", false, listOf(step("launch_app", mapOf("package" to pkg, "app_name" to label))))
            return JSONObject().apply { put("reply", "Opening $label."); put("plan", p); put("execute_now", true) }
        }

        return null
    }

    private fun executeViaAccessibility(plan: JSONObject): JSONObject {
        val acc = JarvisAccessibilityService.instance
            ?: return JSONObject().apply {
                put("ok", false)
                put("message", "Accessibility permission is OFF. Open SETTINGS -> Enable Accessibility for JARVIS.")
            }
        val res = acc.executePlan(plan)
        res.optJSONArray("nodes")?.let { latestNodes = it }
        plan.put("status", if (res.optBoolean("ok")) "executed" else "failed")
        synchronized(recentActions) { recentActions.add(0, plan) }
        return res
    }

    private fun askDeviceGemini(context: Context, userText: String): String {
        val prefs = context.getSharedPreferences("jarvis_companion_prefs", Context.MODE_PRIVATE)
        val key = prefs.getString("device_gemini_key", "")?.trim() ?: ""
        if (key.isEmpty()) {
            return "Standalone Phone Mode active. Try WhatsApp/Instagram/LinkedIn/App commands directly, or add your own Gemini API key in SETTINGS for full conversational AI."
        }
        val url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-lite:generateContent?key=$key"
        val sys = "You are J.A.R.V.I.S Phone Agent. Reply calmly, wittily, and concisely in 1-2 sentences like Tony Stark's JARVIS in the same language (English, Hindi, or Hinglish)."
        val bodyJson = JSONObject().apply {
            put("contents", JSONArray().put(JSONObject().apply {
                put("parts", JSONArray().put(JSONObject().put("text", "$sys\n\nUser: $userText")))
            }))
            put("generationConfig", JSONObject().apply {
                put("temperature", 0.4)
                put("maxOutputTokens", 180)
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
                    "Gemini request returned HTTP ${resp.code}. Check your API key in LINK tab."
                } else {
                    val obj = JSONObject(raw)
                    val cands = obj.optJSONArray("candidates")
                    val text = cands?.optJSONObject(0)?.optJSONObject("content")
                        ?.optJSONArray("parts")?.optJSONObject(0)?.optString("text", "")
                    text?.trim().orEmpty().ifEmpty { "Empty response from Gemini." }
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
                put("ai_model", if (hasGemKey) "gemini-2.5-flash-lite" else "local-router")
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
                val res = executeViaAccessibility(plan)
                JSONObject().put("ok", res.optBoolean("ok")).put("message", res.optString("message")).put("plan", plan).toString()
            }

            "/api/screen/refresh" -> {
                val nodes = JarvisAccessibilityService.instance?.dumpInteractiveNodes() ?: JSONArray()
                latestNodes = nodes
                JSONObject().put("ok", accOn).put("nodes", nodes).toString()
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
                val res = executeViaAccessibility(plan)
                val ok = res.optBoolean("ok")
                val reply = if (ok) "Done on ${plan.optString("app_name")}: ${res.optString("message")}" else res.optString("message")
                JSONObject().put("ok", ok).put("reply", reply).put("plan", plan).toString()
            }

            "/api/cancel" -> {
                val aid = body.optString("action_id", "")
                val plan = pendingPlans.remove(aid)
                JSONObject().put("ok", true).put("reply", if (plan != null) "Cancelled: ${plan.optString("title")}." else "Cancelled.").toString()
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
                            put("reply", confRes.optString("reply"))
                            put("executed", confRes.optBoolean("ok"))
                            put("pending_actions", JSONArray().apply { pendingPlans.values.forEach { put(it) } })
                            put("await_voice_confirm", pendingPlans.isNotEmpty())
                        }.toString()
                    }
                    if (intent == false) {
                        val cancRes = JSONObject(handleLocalApi(context, "/api/cancel", JSONObject().put("action_id", latestEntry.key).toString()))
                        return JSONObject().apply {
                            put("reply", cancRes.optString("reply"))
                            put("executed", false)
                            put("pending_actions", JSONArray().apply { pendingPlans.values.forEach { put(it) } })
                            put("await_voice_confirm", pendingPlans.isNotEmpty())
                        }.toString()
                    }
                }

                val routed = parseLocalRoute(context, text)
                if (routed != null) {
                    val plan = routed.getJSONObject("plan")
                    if (plan.optBoolean("requires_confirmation", false)) {
                        pendingPlans[plan.getString("action_id")] = plan
                        return JSONObject().apply {
                            put("reply", routed.getString("reply"))
                            put("pending_actions", JSONArray().put(plan))
                            put("await_voice_confirm", true)
                            put("executed", false)
                        }.toString()
                    }
                    val exec = executeViaAccessibility(plan)
                    val ok = exec.optBoolean("ok")
                    return JSONObject().apply {
                        put("reply", if (ok) routed.getString("reply") else exec.optString("message"))
                        put("pending_actions", JSONArray())
                        put("await_voice_confirm", false)
                        put("executed", ok)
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
