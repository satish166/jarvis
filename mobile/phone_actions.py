"""Safe confirmation-gated Android app automation planner & multilingual intent router."""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

from langchain_core.tools import BaseTool, tool

# Canonical Android package names for instant launching & Accessibility targeting
APP_PACKAGES: dict[str, tuple[str, str]] = {
    "whatsapp": ("WhatsApp", "com.whatsapp"),
    "whatsapp business": ("WhatsApp Business", "com.whatsapp.w4b"),
    "wa": ("WhatsApp", "com.whatsapp"),
    "instagram": ("Instagram", "com.instagram.android"),
    "insta": ("Instagram", "com.instagram.android"),
    "ig": ("Instagram", "com.instagram.android"),
    "linkedin": ("LinkedIn", "com.linkedin.android"),
    "youtube": ("YouTube", "com.google.android.youtube"),
    "yt": ("YouTube", "com.google.android.youtube"),
    "chrome": ("Chrome", "com.android.chrome"),
    "gmail": ("Gmail", "com.google.android.gm"),
    "email": ("Gmail", "com.google.android.gm"),
    "telegram": ("Telegram", "org.telegram.messenger"),
    "phone": ("Phone", "com.google.android.dialer"),
    "dialer": ("Phone", "com.google.android.dialer"),
    "call": ("Phone", "com.google.android.dialer"),
    "messages": ("Messages", "com.google.android.apps.messaging"),
    "sms": ("Messages", "com.google.android.apps.messaging"),
    "camera": ("Camera", "com.android.camera2"),
    "spotify": ("Spotify", "com.spotify.music"),
    "maps": ("Google Maps", "com.google.android.apps.maps"),
    "settings": ("Settings", "com.android.settings"),
    "files": ("Files", "com.google.android.documentsui"),
    "play store": ("Play Store", "com.android.vending"),
    "calculator": ("Calculator", "com.google.android.calculator"),
    "clock": ("Clock", "com.google.android.deskclock"),
    "contacts": ("Contacts", "com.android.contacts"),
    "x": ("X", "com.twitter.android"),
    "twitter": ("X", "com.twitter.android"),
    "snapchat": ("Snapchat", "com.snapchat.android"),
    "facebook": ("Facebook", "com.facebook.katana"),
    "capcut": ("CapCut", "com.lemon.lvoverseas"),
    "capcut editor": ("CapCut", "com.lemon.lvoverseas"),
}

CONFIRM_REQUIRED_TYPES = frozenset(
    {
        "whatsapp_send",
        "instagram_comment",
        "instagram_post",
        "linkedin_post",
        "linkedin_profile_update",
        "phone_call",
        "sms_send",
    }
)


@dataclass
class MobileActionStep:
    """Single atomic UI operation executable by Android AccessibilityService or ADB."""

    op: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"op": self.op, "params": dict(self.params)}


@dataclass
class MobileActionPlan:
    """Structured phone automation plan (either immediate or 1-tap Confirm-gated)."""

    action_id: str
    action_type: str
    app_name: str
    package_name: str
    title: str
    summary: str
    target: str = ""
    payload_text: str = ""
    requires_confirmation: bool = False
    status: str = "pending"  # pending | executed | cancelled | failed
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%H:%M:%S"))
    steps: list[MobileActionStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["steps"] = [s.to_dict() for s in self.steps]
        return data


@dataclass
class MobileRouteResult:
    """Result from evaluating a user command for Android phone automation."""

    handled: bool
    reply: str = ""
    plan: MobileActionPlan | None = None
    execute_now: bool = False


def resolve_app_package(app_query: str) -> tuple[str, str]:
    """Resolve user app phrase into (Display Name, Android Package) or ('Title', custom package)."""
    clean = re.sub(r"^(?:the|my|app|application)\s+", "", app_query.strip().lower())
    clean = re.sub(r"\s+(?:app|application)$", "", clean).strip()
    if clean in APP_PACKAGES:
        return APP_PACKAGES[clean]
    for alias, (label, pkg) in APP_PACKAGES.items():
        if re.search(rf"\b{re.escape(alias)}\b", clean):
            return label, pkg
    if "." in clean and " " not in clean:
        return clean.split(".")[-1].title(), clean
    return clean.title() or "Unknown App", clean


def make_plan_id() -> str:
    return f"mob_{uuid.uuid4().hex[:10]}"


def plan_open_app(app_query: str) -> MobileActionPlan:
    """Create immediate plan to launch any Android app."""
    label, pkg = resolve_app_package(app_query)
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="open_app",
        app_name=label,
        package_name=pkg,
        title=f"Launch {label}",
        summary=f"Open {label} on Android device",
        target=label,
        requires_confirmation=False,
        steps=[MobileActionStep("launch_app", {"package": pkg, "app_name": label})],
    )


def plan_whatsapp_message(recipient: str, message: str) -> MobileActionPlan:
    """Create confirmation-gated plan to search a contact and send a WhatsApp message."""
    clean_recip = recipient.strip()
    clean_msg = message.strip()
    steps = [
        MobileActionStep("launch_app", {"package": "com.whatsapp", "app_name": "WhatsApp"}),
        MobileActionStep("wait_ms", {"ms": 1400}),
        MobileActionStep(
            "find_click_optional",
            {"queries": ["Ask Meta AI or Search", "Search…", "Search", "com.whatsapp:id/menuitem_search", "com.whatsapp:id/search_bar_text"], "partial": True},
        ),
        MobileActionStep("wait_ms", {"ms": 650}),
        MobileActionStep(
            "find_input",
            {
                "queries": ["Search…", "Ask Meta AI or Search", "Search", "Type a name or number", "com.whatsapp:id/search_src_text"],
                "text": clean_recip,
                "fallback_any_editable": True,
            },
        ),
        MobileActionStep("wait_ms", {"ms": 1100}),
        MobileActionStep("find_click", {"queries": [clean_recip], "partial": True, "skip_first_match_if_search_box": True}),
        MobileActionStep("wait_ms", {"ms": 650}),
        MobileActionStep("find_input", {"queries": ["Message", "Type a message", "com.whatsapp:id/entry"], "text": clean_msg, "fallback_any_editable": True}),
        MobileActionStep("wait_ms", {"ms": 300}),
        MobileActionStep("find_click", {"queries": ["Send", "com.whatsapp:id/send"]}),
    ]
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="whatsapp_send",
        app_name="WhatsApp",
        package_name="com.whatsapp",
        title="Send WhatsApp Message",
        summary=f"To {clean_recip}: \"{clean_msg}\"",
        target=clean_recip,
        payload_text=clean_msg,
        requires_confirmation=True,
        steps=steps,
    )


def plan_whatsapp_open_chat(recipient: str) -> MobileActionPlan:
    """Create immediate live plan to open WhatsApp and navigate right into a contact's chat."""
    clean_recip = recipient.strip()
    steps = [
        MobileActionStep("launch_app", {"package": "com.whatsapp", "app_name": "WhatsApp"}),
        MobileActionStep("wait_ms", {"ms": 1400}),
        MobileActionStep(
            "find_click_optional",
            {"queries": ["Ask Meta AI or Search", "Search…", "Search", "com.whatsapp:id/menuitem_search", "com.whatsapp:id/search_bar_text"], "partial": True},
        ),
        MobileActionStep("wait_ms", {"ms": 650}),
        MobileActionStep(
            "find_input",
            {
                "queries": ["Search…", "Ask Meta AI or Search", "Search", "Type a name or number", "com.whatsapp:id/search_src_text"],
                "text": clean_recip,
                "fallback_any_editable": True,
            },
        ),
        MobileActionStep("wait_ms", {"ms": 1100}),
        MobileActionStep("find_click", {"queries": [clean_recip], "partial": True, "skip_first_match_if_search_box": True}),
    ]
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="whatsapp_open_chat",
        app_name="WhatsApp",
        package_name="com.whatsapp",
        title=f"Open {clean_recip} Chat",
        summary=f"Open WhatsApp and jump straight into {clean_recip}'s chat",
        target=clean_recip,
        requires_confirmation=False,
        steps=steps,
    )


def plan_instagram_comment(comment: str, target_hint: str = "") -> MobileActionPlan:
    """Create confirmation-gated plan to open Instagram comment sheet and post a comment."""
    clean_comment = comment.strip()
    clean_target = target_hint.strip() or "Current / Latest Post or Reel"
    steps = [
        MobileActionStep("launch_app", {"package": "com.instagram.android", "app_name": "Instagram"}),
        MobileActionStep("wait_ms", {"ms": 1400}),
        MobileActionStep("find_click", {"queries": ["Comment", "Add a comment…", "Comments"]}),
        MobileActionStep("wait_ms", {"ms": 700}),
        MobileActionStep("find_input", {"queries": ["Add a comment", "Comment", "Add a comment…"], "text": clean_comment}),
        MobileActionStep("wait_ms", {"ms": 350}),
        MobileActionStep("find_click", {"queries": ["Post", "Send"]}),
    ]
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="instagram_comment",
        app_name="Instagram",
        package_name="com.instagram.android",
        title="Post Instagram Comment",
        summary=f"Target: {clean_target} | Comment: \"{clean_comment}\"",
        target=clean_target,
        payload_text=clean_comment,
        requires_confirmation=True,
        steps=steps,
    )


def plan_instagram_post(caption: str) -> MobileActionPlan:
    """Create confirmation-gated plan to compose an Instagram post with caption."""
    clean_caption = caption.strip()
    steps = [
        MobileActionStep("launch_app", {"package": "com.instagram.android", "app_name": "Instagram"}),
        MobileActionStep("wait_ms", {"ms": 1400}),
        MobileActionStep("find_click", {"queries": ["Create", "New post", "com.instagram.android:id/creation_tab"]}),
        MobileActionStep("wait_ms", {"ms": 900}),
        MobileActionStep("find_click_optional", {"queries": ["Next"]}),
        MobileActionStep("wait_ms", {"ms": 700}),
        MobileActionStep("find_click_optional", {"queries": ["Next"]}),
        MobileActionStep("wait_ms", {"ms": 700}),
        MobileActionStep("find_input", {"queries": ["Write a caption", "Caption"], "text": clean_caption}),
        MobileActionStep("wait_ms", {"ms": 350}),
        MobileActionStep("find_click", {"queries": ["Share"]}),
    ]
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="instagram_post",
        app_name="Instagram",
        package_name="com.instagram.android",
        title="Publish Instagram Post",
        summary=f"Caption: \"{clean_caption}\"",
        target="Instagram Feed Post",
        payload_text=clean_caption,
        requires_confirmation=True,
        steps=steps,
    )


def plan_linkedin_post(post_text: str) -> MobileActionPlan:
    """Create confirmation-gated plan to publish a LinkedIn feed post."""
    clean_text = post_text.strip()
    steps = [
        MobileActionStep("launch_app", {"package": "com.linkedin.android", "app_name": "LinkedIn"}),
        MobileActionStep("wait_ms", {"ms": 1500}),
        MobileActionStep("find_click", {"queries": ["Post", "Start a post", "Share post"]}),
        MobileActionStep("wait_ms", {"ms": 800}),
        MobileActionStep("find_input", {"queries": ["Share your thoughts", "What do you want to talk about", "thoughts"], "text": clean_text}),
        MobileActionStep("wait_ms", {"ms": 400}),
        MobileActionStep("find_click", {"queries": ["Post"]}),
    ]
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="linkedin_post",
        app_name="LinkedIn",
        package_name="com.linkedin.android",
        title="Publish LinkedIn Post",
        summary=f"Post content: \"{clean_text}\"",
        target="LinkedIn Feed",
        payload_text=clean_text,
        requires_confirmation=True,
        steps=steps,
    )


def plan_linkedin_profile_update(field_name: str, new_value: str) -> MobileActionPlan:
    """Create confirmation-gated plan to edit & save a LinkedIn profile section."""
    clean_field = field_name.strip().title() or "Headline"
    clean_val = new_value.strip()
    query_candidates = (
        ["Headline", "Edit intro"] if "head" in clean_field.lower()
        else ["About", "Summary"] if "about" in clean_field.lower() or "bio" in clean_field.lower()
        else [clean_field, "Headline", "Name"]
    )
    steps = [
        MobileActionStep("launch_app", {"package": "com.linkedin.android", "app_name": "LinkedIn"}),
        MobileActionStep("wait_ms", {"ms": 1400}),
        MobileActionStep("find_click", {"queries": ["View profile", "My profile", "Profile"]}),
        MobileActionStep("wait_ms", {"ms": 900}),
        MobileActionStep("find_click", {"queries": ["Edit intro", "Edit profile", "Edit"]}),
        MobileActionStep("wait_ms", {"ms": 800}),
        MobileActionStep("find_input", {"queries": query_candidates, "text": clean_val}),
        MobileActionStep("wait_ms", {"ms": 350}),
        MobileActionStep("find_click", {"queries": ["Save"]}),
    ]
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="linkedin_profile_update",
        app_name="LinkedIn",
        package_name="com.linkedin.android",
        title=f"Update LinkedIn {clean_field}",
        summary=f"Set {clean_field} -> \"{clean_val}\"",
        target=clean_field,
        payload_text=clean_val,
        requires_confirmation=True,
        steps=steps,
    )


def plan_phone_call(recipient_or_number: str) -> MobileActionPlan:
    """Create confirmation-gated phone call action."""
    clean = recipient_or_number.strip()
    steps = [
        MobileActionStep("deep_link", {"uri": f"tel:{quote(clean)}"}) if re.match(r"^[+\d\s()-]{5,}$", clean)
        else MobileActionStep("launch_app", {"package": "com.google.android.dialer", "app_name": "Phone"}),
    ]
    if not re.match(r"^[+\d\s()-]{5,}$", clean):
        steps.extend([
            MobileActionStep("wait_ms", {"ms": 900}),
            MobileActionStep("find_click_optional", {"queries": ["Search contacts", "Search"]}),
            MobileActionStep("find_input", {"queries": ["Search contacts", "Search"], "text": clean}),
            MobileActionStep("wait_ms", {"ms": 600}),
            MobileActionStep("find_click", {"queries": [clean, "Call"]}),
        ])
    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type="phone_call",
        app_name="Phone",
        package_name="com.google.android.dialer",
        title="Place Phone Call",
        summary=f"Call {clean}",
        target=clean,
        payload_text=clean,
        requires_confirmation=True,
        steps=steps,
    )


def plan_ui_navigation(action: str, detail: str = "") -> MobileActionPlan:
    """Immediate UI navigation/read action (scroll, tap, type, back, home, read_screen)."""
    clean_act = action.strip().lower()
    if clean_act == "scroll_down":
        steps = [MobileActionStep("scroll", {"direction": "down"})]
        summary = "Scroll down on current Android screen"
    elif clean_act == "scroll_up":
        steps = [MobileActionStep("scroll", {"direction": "up"})]
        summary = "Scroll up on current Android screen"
    elif clean_act == "scroll_left":
        steps = [MobileActionStep("scroll", {"direction": "left"})]
        summary = "Swipe left on current Android screen"
    elif clean_act == "scroll_right":
        steps = [MobileActionStep("scroll", {"direction": "right"})]
        summary = "Swipe right on current Android screen"
    elif clean_act == "back":
        steps = [MobileActionStep("global_action", {"name": "back"})]
        summary = "Press Android Back navigation"
    elif clean_act == "home":
        steps = [MobileActionStep("global_action", {"name": "home"})]
        summary = "Return to Android Home screen"
    elif clean_act == "notifications":
        steps = [MobileActionStep("global_action", {"name": "notifications"})]
        summary = "Expand Android Notification shade"
    elif clean_act == "read_screen":
        steps = [MobileActionStep("read_screen", {})]
        summary = "Inspect visible text and clickable buttons on active phone screen"
    elif clean_act == "screenshot":
        steps = [MobileActionStep("global_action", {"name": "screenshot"})]
        summary = "Capture phone screenshot"
    elif clean_act == "click_photo":
        steps = [
            MobileActionStep("deep_link", {"uri": "camera://still"}),
            MobileActionStep("wait_ms", {"ms": 1800}),
            MobileActionStep("tap_shutter", {}),
        ]
        summary = "Open phone camera and capture photo"
    elif clean_act == "tap_first_media":
        steps = [
            MobileActionStep("tap_first_media", {}),
            MobileActionStep("wait_ms", {"ms": 450}),
            MobileActionStep("find_click_optional", {"queries": ["Add (1)", "Add", "Next"], "partial": True}),
        ]
        summary = "Select first video/clip and tap Add"
    elif clean_act == "tap":
        steps = [MobileActionStep("find_click", {"queries": [detail.strip()], "partial": True})]
        summary = f"Tap UI element matching '{detail.strip()}'"
    else:
        steps = [
            MobileActionStep(
                "find_input",
                {
                    "queries": ["Message", "Type a message", "Add a comment", "Search", "Post", "Write a caption"],
                    "text": detail.strip(),
                    "fallback_any_editable": True,
                },
            )
        ]
        summary = f"Type '{detail.strip()}' into focused input"

    return MobileActionPlan(
        action_id=make_plan_id(),
        action_type=clean_act,
        app_name="Android UI",
        package_name="",
        title=f"Phone {clean_act.replace('_', ' ').title()}",
        summary=summary,
        target=detail.strip(),
        requires_confirmation=False,
        steps=steps,
    )


def match_confirmation_intent(raw_text: str) -> bool | None:
    """Classify short natural English/Hindi/Hinglish follow-ups as Confirm (True), Cancel (False), or Unrelated (None)."""
    text = raw_text.strip()
    if not text:
        return None
    norm = re.sub(r"[^\w\s']", " ", text.lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return None

    # Ignore brand-new multi-argument commands (e.g., "Rahul ko whatsapp msg krdo hi")
    words = norm.split()
    if len(words) > 7:
        return None
    if any(marker in words for marker in ("ko", "to", "open", "scroll", "profile", "headline")) and (
        "whatsapp" in words or "instagram" in words or "insta" in words or "linkedin" in words
    ):
        return None

    # Negative / Cancellation intent takes priority ("haan mat bhejo", "naa rehne do", "ok cancel")
    neg_phrases = (
        "rehne do",
        "rhne do",
        "rehnedo",
        "mat bhejo",
        "mat bhej",
        "mat karo",
        "mat kro",
        "mat kr",
        "ruk jao",
        "nahi bhejo",
        "nahi chahiye",
        "na bhejo",
        "naa bhejo",
        "don't send",
        "dont send",
        "do not send",
    )
    if any(p in norm for p in neg_phrases):
        return False

    neg_tokens = {
        "no", "n", "na", "naa", "nahi", "nahin", "nhi", "mat", "nope",
        "cancel", "stop", "abort", "ruko", "chhodo", "chodo", "hato", "hatao", "galat",
    }
    if any(tok in neg_tokens for tok in words):
        return False

    # Positive / Confirmation intent ("yes", "yes bhejdo", "haan bhej do", "haa", "ok kar do")
    pos_phrases = (
        "bhej do",
        "bhejdo",
        "kar do",
        "kr do",
        "krdo",
        "jaane do",
        "jane do",
        "post karo",
        "post krdo",
        "comment karo",
        "comment krdo",
        "send it",
        "go ahead",
        "do it",
        "theek hai",
        "thik hai",
        "haanji",
        "hanji",
        "haan ji",
    )
    if any(p in norm for p in pos_phrases):
        return True

    pos_tokens = {
        "yes", "y", "yeah", "yep", "yup", "haan", "haa", "han", "ha", "ji",
        "ok", "okay", "confirm", "confirmed", "sure", "proceed", "send",
        "bhejo", "karo", "kro", "post", "bilkul", "zaroor", "jarur", "sahi",
        "theek", "thik", "done", "execute", "apply", "save",
    }
    if any(tok in pos_tokens for tok in words):
        return True

    return None


def parse_mobile_command(raw_text: str) -> MobileRouteResult:
    """Parse English, Hindi, and Hinglish mobile automation commands deterministically."""
    text = raw_text.strip()
    if not text:
        return MobileRouteResult(handled=False)

    orig_norm = re.sub(r"\s+", " ", text).strip()
    cleaned_orig = re.sub(
        r"^(?:hey|ok|hi|hello|suno)?\s*jarvis[,:\s-]*",
        "",
        orig_norm,
        flags=re.IGNORECASE,
    )
    cleaned_orig = re.sub(
        r"\b(?:please|plz|kindly|zara|jara|bhai|sir|yaar|ab|now|mere\s+phone\s+me(?:in)?|phone\s+me(?:in)?|mobile\s+me(?:in)?)\b",
        " ",
        cleaned_orig,
        flags=re.IGNORECASE,
    )
    cleaned_orig = re.sub(r"\s+", " ", cleaned_orig).strip()
    cleaned = cleaned_orig.lower()

    # 1. WhatsApp message patterns (Hinglish & English, preserving message/contact casing)
    wa_patterns = [
        # "Rahul ko whatsapp par/pe msg krdo ki hello"
        r"^(.+?)\s+ko\s+whatsapp\s+(?:par|pe|pr|me|mein)?\s*(?:msg|message|text)\s*(?:kar\s*do|kr\s*do|krdo|karo|bhej\s*do|bhejo|send\s*(?:karo|krdo)?)(?:\s+(?:ki|ke|that)\b|\s*[:\-])?\s*(.+)$",
        # "whatsapp par/pr Rahul ko msg kro hello"
        r"^whatsapp\s+(?:par|pe|pr|me|mein)?\s*(.+?)\s+ko\s+(?:msg|message|text)\s*(?:kar\s*do|kr\s*do|krdo|karo|bhej\s*do|bhejo|send)?(?:\s+(?:ki|ke|that)\b|\s*[:\-])?\s*(.+)$",
        # "send whatsapp message to Rahul saying hello"
        r"^(?:send\s+(?:a\s+)?)?whatsapp\s+(?:message|msg)\s+to\s+(.+?)(?:\s+(?:saying|that|msg)\b|\s*[:\-])\s*(.+)$",
        # "message Rahul on whatsapp: hello"
        r"^(?:message|msg|text)\s+(.+?)\s+on\s+whatsapp(?:\s+(?:saying|that)\b|\s*[:\-])\s*(.+)$",
    ]
    for pat in wa_patterns:
        m = re.match(pat, cleaned_orig, flags=re.IGNORECASE)
        if m:
            recip = m.group(1).strip(" '\"")
            body = m.group(2).strip(" '\"")
            if recip and body:
                plan = plan_whatsapp_message(recip, body)
                return MobileRouteResult(
                    handled=True,
                    reply=f"WhatsApp preview ready for {plan.target}. Say Yes bhejdo to send, or No to cancel.",
                    plan=plan,
                )

    # 1b. Open specific WhatsApp chat immediately right in front of user
    wa_open_chat_patterns = [
        r"^whatsapp\s+(?:par|pe|pr|me|mein)\s*(.+?)\s+(?:ki|ka|ke)\s+chat\s*(?:open\s*karo|open\s*krdo|open\s*kar\s*do|open|kholo|khol\s*do|khol|dikhao)$",
        r"^whatsapp\s+(?:par|pe|pr|me|mein)\s+(?:open|kholo|khol|search|show|find)\s+(.+?)(?:\s+(?:ki|ka|ke)?\s*chat)?$",
        r"^(?:open|show|search)\s+(.+?)(?:'s)?\s+(?:whatsapp\s+)?chat(?:\s+(?:on|in)\s+whatsapp)?$",
        r"^(.+?)\s+(?:ki|ka|ke)\s+(?:whatsapp\s+)?chat\s*(?:open\s*karo|open\s*krdo|open\s*kar\s*do|open|kholo|khol\s*do|khol|dikhao)(?:\s+(?:whatsapp\s+(?:par|pe|pr|me|mein)|on\s+whatsapp))?$",
        r"^whatsapp\s+(?:par|pe|pr|me|mein)\s+(.+?)\s+(?:ko\s+)?(?:open\s*(?:karo|krdo|kar\s*do)?|kholo|khol\s*do|khol)$",
    ]
    for pat in wa_open_chat_patterns:
        m = re.match(pat, cleaned_orig, flags=re.IGNORECASE)
        if m:
            recip = re.sub(
                r"\b(?:whatsapp|chat|ka|ki|ke|on|in|open|karo|krdo|kar|do|kholo|khol)\b",
                " ",
                m.group(1).strip(" '\""),
                flags=re.I,
            )
            recip = re.sub(r"\s+", " ", recip).strip()
            if recip and recip.lower() not in ("whatsapp", "app", "chat", "chats", "ko", "par", "pe", "pr"):
                plan = plan_whatsapp_open_chat(recip)
                return MobileRouteResult(
                    handled=True,
                    reply=f"Opening {plan.target}'s WhatsApp chat right in front of you, Sir. Next tell me what to type or say 'scroll'!",
                    plan=plan,
                )

    # 2. Instagram comment patterns
    ig_comment_patterns = [
        r"^(?:instagram|insta)\s+(?:par|pe|pr|me|mein)?\s*(?:post|reel|photo|video)?\s*(?:par|pe|pr)?\s*comment\s*(?:kar\s*do|kr\s*do|krdo|karo|kro|krow|karna\s+hai)?(?:\s+(?:ki|ke)\b|\s*[:\-])?\s*(.+)$",
        r"^comment\s+(.+?)\s+on\s+(?:instagram|insta)(?:\s+(.+))?$",
        r"^(?:post|add)\s+(?:a\s+)?comment\s+(?:on\s+(?:instagram|insta)\s+)?(?:(?:saying|that)\b\s*|:\s*)?(.+)$",
    ]
    for pat in ig_comment_patterns:
        m = re.match(pat, cleaned_orig, flags=re.IGNORECASE)
        if m and ("insta" in cleaned or "instagram" in cleaned):
            comment_txt = m.group(1).strip(" '\"")
            target_hint = m.group(2).strip(" '\"") if m.lastindex and m.lastindex >= 2 and m.group(2) else ""
            if comment_txt:
                plan = plan_instagram_comment(comment_txt, target_hint=target_hint)
                return MobileRouteResult(
                    handled=True,
                    reply="Instagram comment preview ready. Say Yes kar do to post, or No to cancel.",
                    plan=plan,
                )

    # 3. Instagram post patterns
    ig_post_patterns = [
        r"^(?:instagram|insta)\s+(?:par|pe|pr|me|mein)?\s*post\s*(?:kar\s*do|kr\s*do|krdo|karo|kro|lagao|dal\s*do|daal\s*do)(?:\s+(?:caption|with\s+caption|ki|ke)\b|\s*[:\-])?\s*(.+)$",
        r"^(?:create|make|publish)\s+(?:an?\s+)?(?:instagram|insta)\s+post(?:\s+(?:with\s+caption|saying|about)\b|\s*[:\-])?\s*(.+)$",
    ]
    for pat in ig_post_patterns:
        m = re.match(pat, cleaned_orig, flags=re.IGNORECASE)
        if m:
            caption = m.group(1).strip(" '\"")
            if caption:
                plan = plan_instagram_post(caption)
                return MobileRouteResult(
                    handled=True,
                    reply="Instagram post preview ready. Say Yes kar do to share, or No to cancel.",
                    plan=plan,
                )

    # 4. LinkedIn profile update patterns
    li_prof_patterns = [
        r"^linkedin\s+(?:par|pe|pr)?\s*(?:profile\s+)?update\s*(?:kar\s*do|kr\s*do|krdo|karo|kro|karni\s+hai|krni\s+h)?\s*(?:headline|bio|about|summary)?(?:\s+(?:to|as|ko|karo|kro)\b|\s*[:\-])?\s*(.+)$",
        r"^update\s+(?:my\s+)?linkedin\s+(headline|bio|about|profile)(?:\s+(?:to|as|with)\b|\s*[:\-])?\s*(.+)$",
    ]
    for pat in li_prof_patterns:
        m = re.match(pat, cleaned_orig, flags=re.IGNORECASE)
        if m:
            if m.lastindex and m.lastindex >= 2:
                field_name, new_val = m.group(1), m.group(2)
            else:
                field_name = "Headline" if "headline" in cleaned else ("About" if "about" in cleaned or "bio" in cleaned else "Profile")
                new_val = m.group(1)
            new_val = re.sub(r"^(?:headline|bio|about|summary)\s+(?:(?:to|as|ko)\s+)?", "", new_val.strip(" '\""), flags=re.I)
            if new_val:
                plan = plan_linkedin_profile_update(field_name, new_val)
                return MobileRouteResult(
                    handled=True,
                    reply=f"LinkedIn {plan.target} preview ready. Say Yes kar do to update, or No to cancel.",
                    plan=plan,
                )

    # 5. LinkedIn post patterns
    li_post_patterns = [
        r"^linkedin\s+(?:par|pe|pr|me|mein)?\s*post\s*(?:kar\s*do|kr\s*do|krdo|karo|kro|likh\s*do|share\s*karo)(?:\s+(?:about|ki|ke)\b|\s*[:\-])?\s*(.+)$",
        r"^(?:create|make|publish|share)\s+(?:a\s+)?linkedin\s+post(?:\s+(?:about|saying)\b|\s*[:\-])?\s*(.+)$",
    ]
    for pat in li_post_patterns:
        m = re.match(pat, cleaned_orig, flags=re.IGNORECASE)
        if m:
            post_body = m.group(1).strip(" '\"")
            if post_body:
                plan = plan_linkedin_post(post_body)
                return MobileRouteResult(
                    handled=True,
                    reply="LinkedIn post preview ready. Say Yes post karo to publish, or No to cancel.",
                    plan=plan,
                )

    # 6. Call patterns
    m_call = re.match(r"^(?:call|dial|phone\s+karo|call\s+karo|call\s+krdo)\s+(.+?)(?:\s+ko)?$", cleaned_orig, flags=re.I)
    if not m_call:
        m_call = re.match(r"^(.+?)\s+ko\s+call\s*(?:karo|krdo|kar\s*do|lagao)$", cleaned_orig, flags=re.I)
    if m_call:
        target = m_call.group(1).strip(" '\"")
        if target:
            plan = plan_phone_call(target)
            return MobileRouteResult(
                handled=True,
                reply=f"Call confirmation armed for {target}. Tap Confirm to dial.",
                plan=plan,
            )

    # 7. Immediate live UI control: scroll, swipe, back, home, send, type, search, tap
    if any(k in cleaned for k in ("scroll down", "neeche scroll", "niche scroll", "neeche karo", "niche karo", "swipe up")):
        return MobileRouteResult(handled=True, reply="Scrolling down on phone.", plan=plan_ui_navigation("scroll_down"), execute_now=True)
    if any(k in cleaned for k in ("scroll up", "upar scroll", "upar karo", "oopar scroll", "swipe down")):
        return MobileRouteResult(handled=True, reply="Scrolling up on phone.", plan=plan_ui_navigation("scroll_up"), execute_now=True)
    if any(k in cleaned for k in ("scroll left", "swipe left", "left swipe", "left karo", "aage scroll")):
        return MobileRouteResult(handled=True, reply="Swiping left on phone.", plan=plan_ui_navigation("scroll_left"), execute_now=True)
    if any(k in cleaned for k in ("scroll right", "swipe right", "right swipe", "right karo", "peeche scroll")):
        return MobileRouteResult(handled=True, reply="Swiping right on phone.", plan=plan_ui_navigation("scroll_right"), execute_now=True)
    if cleaned in ("back", "go back", "piche jao", "peeche jao", "back karo", "back krdo", "wapas jao"):
        return MobileRouteResult(handled=True, reply="Going back.", plan=plan_ui_navigation("back"), execute_now=True)
    if cleaned in ("home", "go home", "home screen", "home pe jao", "home jao"):
        return MobileRouteResult(handled=True, reply="Going to Android Home.", plan=plan_ui_navigation("home"), execute_now=True)
    if any(k in cleaned for k in ("read screen", "screen padho", "scan screen", "screen pe kya", "what is on screen")):
        return MobileRouteResult(handled=True, reply="Inspecting active phone screen elements.", plan=plan_ui_navigation("read_screen"), execute_now=True)
    if cleaned in ("send", "send karo", "send krdo", "send kar do", "send dabao", "msg send karo", "message send karo"):
        return MobileRouteResult(handled=True, reply="Tapping Send.", plan=plan_ui_navigation("tap", "Send"), execute_now=True)

    m_type = re.match(r"^(?:type|write|likho|enter|msg\s+type\s*karo|message\s+likho)\s*(?:karo|krdo|kar\s*do)?\s*[:\-]?\s*(.+)$", cleaned_orig, flags=re.I)
    if not m_type:
        m_type = re.match(r"^(.+?)\s+(?:type\s*karo|type\s*krdo|type\s*kar\s*do|likh\s*do|likho)$", cleaned_orig, flags=re.I)
    if m_type:
        txt = m_type.group(1).strip(" '\"")
        if txt:
            return MobileRouteResult(handled=True, reply=f"Typed '{txt}' on phone.", plan=plan_ui_navigation("type", txt), execute_now=True)

    # 7b. Camera photo capture & screenshot (must run BEFORE generic tap regex ending in 'click karo')
    if any(k in cleaned for k in ("pic click", "photo click", "click photo", "click pic", "take photo", "take a photo", "take picture", "photo khicho", "selfie lo", "pic lo")):
        return MobileRouteResult(
            handled=True,
            reply="Opening camera and clicking your photo.",
            plan=plan_ui_navigation("click_photo"),
            execute_now=True,
        )
    if any(k in cleaned for k in ("screenshot lo", "take screenshot", "capture screen")):
        return MobileRouteResult(
            handled=True,
            reply="Taking screenshot on your phone.",
            plan=plan_ui_navigation("screenshot"),
            execute_now=True,
        )

    m_tap = re.match(r"^(?:tap|click|press|dabao|select)\s+(?:on\s+)?(.+)$", cleaned, flags=re.I)
    if not m_tap:
        m_tap = re.match(r"^(.+?)\s+(?:par|pe|pr|ko)?\s*(?:tap\s*karo|click\s*karo|click\s*krdo|dabao|daba\s*do|select\s*karo)$", cleaned, flags=re.I)
    if m_tap:
        target = m_tap.group(1).strip(" '\"")
        if target:
            return MobileRouteResult(handled=True, reply=f"Tapping '{target}' on phone.", plan=plan_ui_navigation("tap", target), execute_now=True)

    # 7c. Live CapCut / Video Editor UI control (works via ADB, WS APK, or Floating Live Orb)
    if any(k in cleaned for k in ("first video", "pehla video", "pahla video", "top video", "video select", "clip select", "select clip", "select video", "add clip", "add video", "video add", "clip add")):
        return MobileRouteResult(handled=True, reply="Selecting top video clip & adding to timeline.", plan=plan_ui_navigation("tap_first_media"), execute_now=True)
    if any(k in cleaned for k in ("split", "cut clip", "clip split")) and (any(k in cleaned for k in ("capcut", "clip", "video", "timeline")) or cleaned == "split"):
        return MobileRouteResult(handled=True, reply="Tapping Split in CapCut.", plan=plan_ui_navigation("tap", "Split"), execute_now=True)
    if any(k in cleaned for k in ("auto caption", "captions lagao", "subtitle", "captions")):
        return MobileRouteResult(handled=True, reply="Opening Auto Captions in CapCut.", plan=plan_ui_navigation("tap", "Auto captions"), execute_now=True)
    if any(k in cleaned for k in ("capcut export", "export video", "video export")) or cleaned == "export":
        return MobileRouteResult(handled=True, reply="Tapping Export in CapCut.", plan=plan_ui_navigation("tap", "Export"), execute_now=True)
    if any(k in cleaned for k in ("capcut new project", "new project capcut", "new project")):
        return MobileRouteResult(handled=True, reply="Starting New Project in CapCut.", plan=plan_ui_navigation("tap", "New project"), execute_now=True)
    if "filter" in cleaned and any(k in cleaned for k in ("capcut", "lagao", "filter", "filters")):
        return MobileRouteResult(handled=True, reply="Opening Filters in CapCut.", plan=plan_ui_navigation("tap", "Filters"), execute_now=True)
    if "adjust" in cleaned or "color grade" in cleaned:
        return MobileRouteResult(handled=True, reply="Opening Adjust color controls in CapCut.", plan=plan_ui_navigation("tap", "Adjust"), execute_now=True)
    if any(k in cleaned for k in ("music lagao", "add audio", "audio add", "gaana lagao")) or cleaned in ("audio", "music"):
        return MobileRouteResult(handled=True, reply="Opening Audio tools in CapCut.", plan=plan_ui_navigation("tap", "Audio"), execute_now=True)
    if any(k in cleaned for k in ("text add", "add text", "text lagao", "text likho")) or cleaned == "text":
        return MobileRouteResult(handled=True, reply="Opening Text tool in CapCut.", plan=plan_ui_navigation("tap", "Text"), execute_now=True)
    if any(k in cleaned for k in ("effect lagao", "add effect", "effects lagao")) or cleaned in ("effect", "effects"):
        return MobileRouteResult(handled=True, reply="Opening Effects in CapCut.", plan=plan_ui_navigation("tap", "Effects"), execute_now=True)
    if any(k in cleaned for k in ("speed badhao", "slow motion", "slow mo", "speed change", "fast karo")) or cleaned == "speed":
        return MobileRouteResult(handled=True, reply="Opening Speed controls in CapCut.", plan=plan_ui_navigation("tap", "Speed"), execute_now=True)
    if any(k in cleaned for k in ("overlay lagao", "add overlay")) or cleaned == "overlay":
        return MobileRouteResult(handled=True, reply="Opening Overlay in CapCut.", plan=plan_ui_navigation("tap", "Overlay"), execute_now=True)
    if any(k in cleaned for k in ("aspect ratio", "ratio 9", "reel ratio")) or cleaned == "ratio":
        return MobileRouteResult(handled=True, reply="Opening Aspect Ratio options in CapCut.", plan=plan_ui_navigation("tap", "Aspect ratio"), execute_now=True)
    if any(k in cleaned for k in ("trim karo", "crop karo", "trim clip", "crop clip")):
        return MobileRouteResult(handled=True, reply="Opening Edit/Crop tools in CapCut.", plan=plan_ui_navigation("tap", "Edit"), execute_now=True)

    # 8. Open app on phone
    m_open = re.match(r"^(?:open|launch|start|switch\s+to)\s+(.+)$", cleaned, flags=re.I)
    if not m_open:
        m_open = re.match(r"^(.+?)\s+(?:kholo|khol\s*do|khol\s*de|kholdo|khol|chalao|chalu\s*karo|chalu\s*krdo|chala\s*do|open\s*karo|open\s*krdo|open\s*kar\s*do|open\s*kr\s*do|open|lagao)$", cleaned, flags=re.I)
    if m_open:
        candidate = m_open.group(1).strip()
        label, pkg = resolve_app_package(candidate)
        if pkg != candidate or any(w in cleaned for w in ("phone", "mobile", "app", *APP_PACKAGES.keys())):
            plan = plan_open_app(candidate)
            return MobileRouteResult(
                handled=True,
                reply=f"Launching {plan.app_name} on Android.",
                plan=plan,
                execute_now=True,
            )

    return MobileRouteResult(handled=False)


def build_mobile_tools(plan_sink: list[MobileActionPlan]) -> list[BaseTool]:
    """Build typed LangChain tools so Gemini/Ollama can stage mobile UI automation plans safely."""

    @tool
    def phone_open_app_tool(app_name: str) -> str:
        """Open any Android app on the user's phone (whatsapp, instagram, linkedin, youtube, chrome, gmail, phone, settings, etc.)."""
        plan = plan_open_app(app_name)
        plan_sink.append(plan)
        return f"Queued immediate phone app launch: {plan.app_name} ({plan.package_name})."

    @tool
    def phone_whatsapp_message_tool(recipient_name: str, message_text: str) -> str:
        """Stage a WhatsApp message to send on the user's Android phone (previewed for 1-tap user confirmation before sending)."""
        plan = plan_whatsapp_message(recipient_name, message_text)
        plan_sink.append(plan)
        return f"Staged WhatsApp confirmation card for {plan.target}: '{plan.payload_text}'. Ask the user to tap Confirm."

    @tool
    def phone_whatsapp_open_chat_tool(contact_name: str) -> str:
        """Open WhatsApp live on the user's phone, search the contact, and open their chat screen right in front of the user (no confirmation gate)."""
        plan = plan_whatsapp_open_chat(contact_name)
        plan_sink.append(plan)
        return f"Opening {plan.target}'s WhatsApp chat live on screen."

    @tool
    def phone_instagram_action_tool(action: str, text_content: str, target_hint: str = "") -> str:
        """Stage an Instagram action on the phone: action must be 'comment' or 'post', with the exact comment/caption text (1-tap confirmation required)."""
        act = action.strip().lower()
        if act == "comment":
            plan = plan_instagram_comment(text_content, target_hint=target_hint)
        else:
            plan = plan_instagram_post(text_content)
        plan_sink.append(plan)
        return f"Staged {plan.title} confirmation card: '{plan.payload_text}'. Ask the user to tap Confirm."

    @tool
    def phone_linkedin_action_tool(action: str, content_text: str, profile_field: str = "Headline") -> str:
        """Stage a LinkedIn action on the phone: action must be 'post' or 'profile_update', with exact text (1-tap confirmation required)."""
        act = action.strip().lower()
        if "profile" in act or "update" in act:
            plan = plan_linkedin_profile_update(profile_field, content_text)
        else:
            plan = plan_linkedin_post(content_text)
        plan_sink.append(plan)
        return f"Staged {plan.title} confirmation card: '{plan.payload_text}'. Ask the user to tap Confirm."

    @tool
    def phone_ui_control_tool(action: str, element_text: str = "") -> str:
        """Control the active phone screen immediately (works inside CapCut, Instagram, WhatsApp & any app): action in ('tap', 'type', 'scroll_down', 'scroll_up', 'scroll_left', 'scroll_right', 'back', 'home', 'read_screen', 'notifications', 'tap_first_media', 'screenshot', 'click_photo')."""
        plan = plan_ui_navigation(action, element_text)
        plan_sink.append(plan)
        return f"Queued phone UI action: {plan.summary}."

    @tool
    def phone_run_goal_tool(goal: str) -> str:
        """Execute a multi-step live task directly inside an open Android app such as CapCut (e.g. 'CapCut me new project bana ke video add aur filter lagao')."""
        plan = MobileActionPlan(
            action_id=make_plan_id(),
            action_type="run_goal",
            app_name="CapCut / Android",
            package_name="com.lemon.lvoverseas",
            title="Live Autonomous Goal",
            summary=goal.strip(),
            target=goal.strip(),
            payload_text=goal.strip(),
            requires_confirmation=False,
            steps=[],
        )
        plan_sink.append(plan)
        return f"Queued live phone goal agent: {goal.strip()}."

    @tool
    def phone_call_tool(contact_or_number: str) -> str:
        """Stage a phone call on the user's Android phone (1-tap confirmation required)."""
        plan = plan_phone_call(contact_or_number)
        plan_sink.append(plan)
        return f"Staged call confirmation card for {plan.target}. Ask the user to tap Confirm."

    return [
        phone_open_app_tool,
        phone_whatsapp_open_chat_tool,
        phone_whatsapp_message_tool,
        phone_instagram_action_tool,
        phone_linkedin_action_tool,
        phone_ui_control_tool,
        phone_run_goal_tool,
        phone_call_tool,
    ]
