"""JARVIS Mobile Command Center Server & Real-Time Android Accessibility/ADB Bridge."""

from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import json
import logging
import mimetypes
import os
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import av
import numpy as np
import websockets
from websockets.asyncio.server import ServerConnection, serve as ws_serve

from config.settings import DATA_DIR, JarvisSettings, get_gemini_api_key, has_gemini_api_key
from core.assistant import JarvisAssistant
from mobile.adb_controller import AdbBridge
from mobile.phone_actions import (
    APP_PACKAGES,
    MobileActionPlan,
    build_mobile_tools,
    match_confirmation_intent,
    parse_mobile_command,
    plan_open_app,
    plan_ui_navigation,
)
from mobile.video_studio import (
    MAX_UPLOAD_BYTES,
    analyze_reference_video,
    default_blueprint,
    render_matched_edit_multi,
)
from voice.text_to_speech import TextToSpeechEngine

logger = logging.getLogger("jarvis.mobile.server")

WEBAPP_DIR = Path(__file__).resolve().parent / "webapp"
VIDEO_STUDIO_DIR = DATA_DIR / "video_studio"
VIDEO_STUDIO_DIR.mkdir(parents=True, exist_ok=True)
APK_RELEASE_PATH = Path(__file__).resolve().parent.parent / "releases" / "JarvisPhoneAgent.apk"
APK_DEBUG_PATH = (
    Path(__file__).resolve().parent
    / "android_companion"
    / "app"
    / "build"
    / "outputs"
    / "apk"
    / "debug"
    / "app-debug.apk"
)


def _resolve_apk_path() -> Path | None:
    for cand in (APK_RELEASE_PATH, APK_DEBUG_PATH):
        if cand.is_file():
            return cand
    return None
DEFAULT_PAIRING_PATH = DATA_DIR / "mobile_pairing.json"

MOBILE_SYSTEM_NOTE = (
    "You are currently chatting with the user through their J.A.R.V.I.S Mobile Companion. "
    "You have optional phone automation tools (`phone_open_app_tool`, `phone_whatsapp_open_chat_tool`, "
    "`phone_whatsapp_message_tool`, `phone_instagram_action_tool`, `phone_linkedin_action_tool`, "
    "`phone_ui_control_tool`, `phone_run_goal_tool`, `phone_call_tool`) "
    "for WhatsApp, CapCut, Instagram, LinkedIn, Phone, YouTube, Settings, and other Android apps.\n"
    "Rules:\n"
    "- For normal conversation, greetings (e.g., 'kaise', 'kaise ho', 'hi', 'kya scene'), jokes, advice, or general Q&A, "
    "chat naturally and warmly like a close friend — do NOT call phone tools and do NOT dump PC stats or feature menus.\n"
    "- When user wants to open someone's WhatsApp chat without sending yet (e.g. 'Rahul ki chat open karo'), call `phone_whatsapp_open_chat_tool` immediately.\n"
    "- When user wants multi-step live CapCut or in-app editing in front of them, call `phone_run_goal_tool`.\n"
    "- ONLY call sending/posting `phone_*_tool` when user asks to send/post/comment/call — those stage a confirmation preview first."
)


@dataclass
class PairingCredentials:
    """Local PIN + Bearer token authenticating mobile browsers & Android companion APK."""

    pin: str
    token: str


def load_or_create_pairing(path: Path | None = None) -> PairingCredentials:
    """Load or atomically generate 6-digit PIN + 32-byte token with 0600 permissions."""
    target = path or DEFAULT_PAIRING_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            pin = str(raw.get("pin", "")).strip()
            token = str(raw.get("token", "")).strip()
            if len(pin) == 6 and len(token) >= 24:
                return PairingCredentials(pin=pin, token=token)
        except Exception:
            pass

    creds = PairingCredentials(
        pin=f"{secrets.randbelow(900000) + 100000:06d}",
        token=secrets.token_urlsafe(24),
    )
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pin": creds.pin, "token": creds.token}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return creds


def detect_lan_ip() -> str:
    """Discover host machine LAN IPv4 address for phone pairing on the same Wi-Fi."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def ensure_mobile_tls_cert(cert_dir: Path | None = None) -> tuple[Path, Path]:
    """Generate a self-signed TLS cert with LAN IP + localhost SAN so Chrome enables Mic & Screen Share."""
    cdir = cert_dir or (DATA_DIR / "certs")
    cdir.mkdir(parents=True, exist_ok=True)
    cert_path = cdir / "jarvis_mobile.crt"
    key_path = cdir / "jarvis_mobile.key"
    lan_ip = detect_lan_ip()
    ip_marker = cdir / ".lan_ip"
    if cert_path.is_file() and key_path.is_file() and ip_marker.is_file() and ip_marker.read_text().strip() == lan_ip:
        return cert_path, key_path

    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS Mobile HUD")])
    sans: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    try:
        if lan_ip != "127.0.0.1":
            sans.append(x509.IPAddress(ipaddress.ip_address(lan_ip)))
    except ValueError:
        pass
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path.write_bytes(key_bytes)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ip_marker.write_text(lan_ip, encoding="utf-8")
    return cert_path, key_path


def _decode_audio_to_pcm16(audio_bytes: bytes) -> bytes:
    """Decode browser WebM/OGG/MP4/WAV audio bytes into 16 kHz mono PCM16 using PyAV."""
    if not audio_bytes:
        return b""
    buf = io.BytesIO(audio_bytes)
    chunks: list[np.ndarray] = []
    with av.open(buf) as container:
        if not container.streams.audio:
            return b""
        stream = container.streams.audio[0]
        resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in container.decode(stream):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray().reshape(-1).astype(np.int16, copy=False)
                if arr.size:
                    chunks.append(arr)
    return np.concatenate(chunks).tobytes() if chunks else b""


@dataclass
class AndroidCompanionSession:
    """Connected Android Companion APK running JarvisAccessibilityService."""

    device_id: str
    device_name: str
    android_version: str
    accessibility_enabled: bool
    battery_percent: int | None
    installed_packages: list[str] = field(default_factory=list)
    connected_at: str = ""
    ws: ServerConnection | None = None


class PhoneAgentCoordinator:
    """Coordinates mobile AI brain queries, pending confirmation cards, and Android execution bridges."""

    def __init__(
        self,
        assistant: JarvisAssistant | None,
        settings: JarvisSettings,
        adb: AdbBridge | None = None,
        tts_engine: TextToSpeechEngine | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._assistant = assistant
        self._settings = settings
        self._adb = adb or AdbBridge(getattr(settings, "adb_target", ""))
        self._tts = tts_engine
        self._tts_cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._on_event = on_event
        self._lock = threading.RLock()

        self._pending_plans: dict[str, MobileActionPlan] = {}
        self._recent_actions: deque[dict[str, Any]] = deque(maxlen=20)
        self._recent_messages: deque[dict[str, Any]] = deque(maxlen=30)
        self._latest_screen_nodes: list[dict[str, Any]] = []
        self._latest_screen_image_b64: str = ""
        self._combat_core = settings.hud_accent == "combat_red"

        # Async bridge hooks assigned when WebSocket server starts
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._client_sockets: set[ServerConnection] = set()
        self._android_sessions: dict[str, AndroidCompanionSession] = {}
        self._pending_rpc: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def attach_ws_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._ws_loop = loop

    def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            try:
                self._on_event(event_type, payload)
            except Exception:
                pass
        loop = self._ws_loop
        if loop is None or loop.is_closed():
            return
        msg = json.dumps({"type": event_type, **payload})

        async def _send_all() -> None:
            dead: list[ServerConnection] = []
            for ws in list(self._client_sockets):
                try:
                    await ws.send(msg)
                except Exception:
                    dead.append(ws)
            for d in dead:
                self._client_sockets.discard(d)

        try:
            asyncio.run_coroutine_threadsafe(_send_all(), loop)
        except Exception:
            pass

    def set_combat_core(self, enabled: bool) -> bool:
        with self._lock:
            self._combat_core = bool(enabled)
        self._broadcast("theme_change", {"combat_core": self._combat_core})
        return self._combat_core

    def synthesize_jarvis_wav(self, text: str) -> bytes:
        """Synthesize MCU JARVIS audio WAV bytes with fast LRU caching for mobile playback."""
        cleaned = text.strip()
        if not cleaned:
            return b""
        if self._tts is None:
            self._tts = TextToSpeechEngine(
                default_voice=self._settings.voice_name,
                jarvis_fx=self._settings.jarvis_voice_fx,
            )
        voice = self._settings.voice_name or "jarvis-classic"
        cache_key = (cleaned[:220], voice)
        with self._lock:
            cached = self._tts_cache.get(cache_key)
            if cached is not None:
                self._tts_cache.move_to_end(cache_key)
                return cached
        wav_bytes = self._tts.synthesize_wav_bytes(
            cleaned,
            voice_name=voice,
            speech_speed=self._settings.speech_speed,
        )
        if len(cleaned) <= 140 and wav_bytes:
            with self._lock:
                self._tts_cache[cache_key] = wav_bytes
                while len(self._tts_cache) > 24:
                    self._tts_cache.popitem(last=False)
        return wav_bytes

    def bridge_status(self) -> dict[str, Any]:
        with self._lock:
            android_list = [
                {
                    "device_id": s.device_id,
                    "device_name": s.device_name,
                    "android_version": s.android_version,
                    "accessibility_enabled": s.accessibility_enabled,
                    "battery_percent": s.battery_percent,
                    "installed_count": len(s.installed_packages),
                    "connected_at": s.connected_at,
                }
                for s in self._android_sessions.values()
            ]
            adb_devices = self._adb.list_devices()
            mode = (
                "accessibility_apk"
                if any(s.accessibility_enabled for s in self._android_sessions.values())
                else ("android_apk_no_acc" if android_list else ("adb" if adb_devices else "standby"))
            )
            return {
                "mode": mode,
                "android_devices": android_list,
                "adb_available": self._adb.is_available(),
                "adb_devices": adb_devices,
                "combat_core": self._combat_core,
                "ai_provider": self._settings.ai_provider,
                "ai_model": (
                    self._settings.gemini_model
                    if self._settings.ai_provider == "gemini"
                    else self._settings.ollama_model
                ),
                "gemini_configured": has_gemini_api_key(),
                "pending_actions": [p.to_dict() for p in self._pending_plans.values()],
                "recent_actions": list(self._recent_actions),
                "latest_screen_nodes": self._latest_screen_nodes[:40],
            }

    def app_catalog(self) -> list[dict[str, str]]:
        seen: set[str] = set()
        items: list[dict[str, str]] = []
        for _alias, (label, pkg) in APP_PACKAGES.items():
            if pkg in seen:
                continue
            seen.add(pkg)
            items.append({"name": label, "package": pkg})
        return items

    def recent_messages(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent_messages)

    def _record_message(self, role: str, text: str, meta: str = "") -> None:
        entry = {"role": role, "text": text, "meta": meta, "ts": time.strftime("%H:%M:%S")}
        with self._lock:
            self._recent_messages.append(entry)
        self._broadcast("chat_message", entry)

    def dispatch_plan(self, plan: MobileActionPlan) -> tuple[bool, str]:
        """Execute a MobileActionPlan on Android Companion Accessibility Service or ADB."""
        payload_steps = [s.to_dict() for s in plan.steps]

        # Priority 1: Live Android Companion APK WebSocket session
        target_session: AndroidCompanionSession | None = None
        with self._lock:
            for s in self._android_sessions.values():
                if s.accessibility_enabled:
                    target_session = s
                    break
            if target_session is None and self._android_sessions:
                target_session = next(iter(self._android_sessions.values()))

        if target_session is not None and target_session.ws is not None and self._ws_loop is not None:
            if not target_session.accessibility_enabled and plan.action_type != "open_app":
                plan.status = "awaiting_permission"
                msg = (
                    f"{target_session.device_name} is connected, but Accessibility permission is OFF. "
                    "Enable Settings -> Accessibility -> JARVIS Phone Agent on your phone to allow UI control."
                )
                return False, msg

            if plan.action_type == "run_goal":
                ok, msg, nodes = self._dispatch_goal_over_android_ws(target_session, plan.payload_text or plan.summary)
            else:
                ok, msg, nodes = self._dispatch_over_android_ws(target_session, plan)
            if nodes:
                with self._lock:
                    self._latest_screen_nodes = nodes
                self._broadcast("screen_nodes", {"nodes": nodes[:40]})
            plan.status = "executed" if ok else "failed"
            with self._lock:
                self._recent_actions.appendleft(plan.to_dict())
            self._broadcast("action_updated", {"plan": plan.to_dict(), "ok": ok, "message": msg})
            return ok, msg

        # Priority 2: ADB Wireless / USB Bridge
        if self._adb.list_devices():
            ok, msg, nodes = self._adb.execute_steps(payload_steps)
            if nodes:
                node_dicts = [n.to_dict() for n in nodes]
                with self._lock:
                    self._latest_screen_nodes = node_dicts
                self._broadcast("screen_nodes", {"nodes": node_dicts[:40]})
            plan.status = "executed" if ok else "failed"
            with self._lock:
                self._recent_actions.appendleft(plan.to_dict())
            self._broadcast("action_updated", {"plan": plan.to_dict(), "ok": ok, "message": msg})
            return ok, msg

        # Priority 3: Honest standby report — never claim action ran when no phone is connected!
        plan.status = "awaiting_bridge"
        with self._lock:
            self._recent_actions.appendleft(plan.to_dict())
        self._broadcast("action_updated", {"plan": plan.to_dict(), "ok": False, "message": "No phone connected"})
        hint = (
            f"Prepared `{plan.title}` ({plan.summary}), but no Android bridge is connected yet. "
            "Open the LINK tab -> pair the Android JARVIS Companion APK or connect Wireless ADB (`<ip>:<port>`)."
        )
        return False, hint

    def _dispatch_over_android_ws(
        self,
        session: AndroidCompanionSession,
        plan: MobileActionPlan,
        timeout: float = 20.0,
    ) -> tuple[bool, str, list[dict[str, Any]]]:
        loop = self._ws_loop
        ws = session.ws
        if loop is None or ws is None:
            return False, "Android WebSocket disconnected", []

        rpc_id = plan.action_id
        packet = json.dumps({"type": "execute_plan", "action_id": rpc_id, "plan": plan.to_dict()})

        async def _send_and_wait() -> dict[str, Any]:
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_rpc[rpc_id] = fut
            try:
                await ws.send(packet)
                return await asyncio.wait_for(fut, timeout=timeout)
            finally:
                self._pending_rpc.pop(rpc_id, None)

        try:
            future = asyncio.run_coroutine_threadsafe(_send_and_wait(), loop)
            res = future.result(timeout=timeout + 2.0)
            ok = bool(res.get("ok", False))
            msg = str(res.get("message") or ("Executed on phone" if ok else "Android step failed"))
            nodes = list(res.get("nodes") or [])
            return ok, msg, nodes
        except Exception as exc:
            return False, f"Android execution timeout/error: {exc}", []

    def _dispatch_goal_over_android_ws(
        self,
        session: AndroidCompanionSession,
        goal: str,
        timeout: float = 40.0,
    ) -> tuple[bool, str, list[dict[str, Any]]]:
        loop = self._ws_loop
        ws = session.ws
        if loop is None or ws is None:
            return False, "Android WebSocket disconnected", []
        rpc_id = f"goal_{secrets.token_hex(4)}"
        packet = json.dumps({"type": "run_goal", "action_id": rpc_id, "goal": goal})

        async def _send_goal() -> dict[str, Any]:
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_rpc[rpc_id] = fut
            try:
                await ws.send(packet)
                return await asyncio.wait_for(fut, timeout=timeout)
            finally:
                self._pending_rpc.pop(rpc_id, None)

        try:
            res = asyncio.run_coroutine_threadsafe(_send_goal(), loop).result(timeout=timeout + 2.0)
            ok = bool(res.get("ok", False))
            msg = str(res.get("message") or ("Live goal completed" if ok else "Goal failed"))
            return ok, msg, list(res.get("nodes") or [])
        except Exception as exc:
            return False, f"Android goal error: {exc}", []

    def confirm_action(
        self,
        action_id: str,
        edited_payload: str | None = None,
        edited_target: str | None = None,
    ) -> tuple[bool, str, MobileActionPlan | None]:
        with self._lock:
            plan = self._pending_plans.pop(action_id, None)
        if plan is None:
            return False, "No pending confirmation action found (may have expired or already run).", None

        if edited_target is not None and edited_target.strip():
            plan.target = edited_target.strip()
        if edited_payload is not None and edited_payload.strip():
            plan.payload_text = edited_payload.strip()
            for step in plan.steps:
                if step.op == "find_input" and "text" in step.params:
                    # Preserve contact search query on WhatsApp search input, update final content box
                    queries = [str(q).lower() for q in (step.params.get("queries") or [])]
                    if any(q in ("message", "type a message", "add a comment", "write a caption", "caption", "share your thoughts", "headline", "about") for q in queries) or "search" not in " ".join(queries):
                        step.params["text"] = plan.payload_text
        if plan.action_type == "whatsapp_send":
            plan.summary = f"To {plan.target}: \"{plan.payload_text}\""
        elif plan.action_type == "instagram_comment":
            plan.summary = f"Target: {plan.target} | Comment: \"{plan.payload_text}\""
        elif plan.action_type in ("instagram_post", "linkedin_post"):
            plan.summary = f"{plan.app_name} content: \"{plan.payload_text}\""
        elif plan.action_type == "linkedin_profile_update":
            plan.summary = f"Set {plan.target} -> \"{plan.payload_text}\""

        ok, msg = self.dispatch_plan(plan)
        reply = f"Done on {plan.app_name}: {msg}" if ok else msg
        self._record_message("assistant", reply, meta="PHONE EXECUTED" if ok else "BRIDGE STANDBY")
        return ok, reply, plan

    def cancel_action(self, action_id: str) -> tuple[bool, str, MobileActionPlan | None]:
        with self._lock:
            plan = self._pending_plans.pop(action_id, None)
        if plan is None:
            return False, "Action already cleared.", None
        plan.status = "cancelled"
        with self._lock:
            self._recent_actions.appendleft(plan.to_dict())
        self._broadcast("action_updated", {"plan": plan.to_dict(), "ok": False, "message": "Cancelled by user"})
        reply = f"Cancelled: {plan.title}."
        self._record_message("assistant", reply, meta="CANCELLED")
        return True, reply, plan

    def capture_remote_phone_screen(self) -> tuple[bool, str, str, list[dict[str, Any]]]:
        """Pull live screenshot + UI nodes from connected Android APK WS or ADB device."""
        target_session: AndroidCompanionSession | None = None
        with self._lock:
            for s in self._android_sessions.values():
                if s.accessibility_enabled:
                    target_session = s
                    break
            if target_session is None and self._android_sessions:
                target_session = next(iter(self._android_sessions.values()))

        if target_session is not None and target_session.ws is not None and self._ws_loop is not None:
            rpc_id = f"scr_{secrets.token_hex(4)}"
            packet = json.dumps({"type": "capture_screen", "action_id": rpc_id})

            async def _ask_screen() -> dict[str, Any]:
                fut: asyncio.Future[dict[str, Any]] = self._ws_loop.create_future()  # type: ignore[union-attr]
                self._pending_rpc[rpc_id] = fut
                try:
                    await target_session.ws.send(packet)  # type: ignore[union-attr]
                    return await asyncio.wait_for(fut, timeout=8.0)
                finally:
                    self._pending_rpc.pop(rpc_id, None)

            try:
                res = asyncio.run_coroutine_threadsafe(_ask_screen(), self._ws_loop).result(timeout=9.0)
                img_b64 = str(res.get("image_b64") or "")
                app_pkg = str(res.get("active_app") or target_session.device_name)
                nodes = list(res.get("nodes") or [])
                with self._lock:
                    if nodes:
                        self._latest_screen_nodes = nodes
                    if img_b64:
                        self._latest_screen_image_b64 = img_b64
                if nodes:
                    self._broadcast("screen_nodes", {"nodes": nodes[:40]})
                return bool(img_b64 or nodes), img_b64, app_pkg, nodes
            except Exception as exc:
                logger.debug("WS capture_screen fallback: %s", exc)

        if self._adb.list_devices():
            ok_img, img_b64, _err = self._adb.screencap_b64()
            ok_ui, ui_nodes, _ = self._adb.dump_screen()
            node_dicts = [n.to_dict() for n in ui_nodes] if ok_ui else []
            with self._lock:
                if node_dicts:
                    self._latest_screen_nodes = node_dicts
                if img_b64:
                    self._latest_screen_image_b64 = img_b64
            if ok_img or node_dicts:
                return True, img_b64, "Android ADB Screen", node_dicts

        return False, "", "", []

    def process_command(
        self,
        raw_text: str,
        screen_image_b64: str = "",
        active_app: str = "",
        nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Process voice or typed command from the mobile HUD (optionally with shared screen context)."""
        text = raw_text.strip()
        if not text:
            return {"reply": "", "pending_actions": [], "executed": False}

        self._record_message("user", text)
        lower = text.lower().strip()

        # Combat mode toggle from mobile voice/chat ("activate red mode" / "combat mode")
        if any(p in lower for p in ("red mode", "combat mode", "combat protocol", "lal mode")):
            self.set_combat_core(True)
            reply = "Combat protocol engaged. Center JARVIS core switched to crimson."
            self._record_message("assistant", reply, meta="COMBAT CORE")
            return {"reply": reply, "combat_core": True, "pending_actions": [], "executed": False}
        if any(p in lower for p in ("normal mode", "cyan mode", "disengage combat")):
            self.set_combat_core(False)
            reply = "Combat protocol disengaged. Obsidian Cyan restored."
            self._record_message("assistant", reply, meta="CORE CYAN")
            return {"reply": reply, "combat_core": False, "pending_actions": [], "executed": False}

        # Confirm / cancel single most recent pending mobile action via natural voice/text ("yes bhejdo", "haan", "naa")
        with self._lock:
            pending_list = list(self._pending_plans.values())
        if pending_list:
            latest = pending_list[-1]
            confirm_intent = match_confirmation_intent(text)
            if confirm_intent is True:
                ok, reply, plan = self.confirm_action(latest.action_id)
                remaining = [p.to_dict() for p in self._pending_plans.values()]
                return {
                    "reply": reply,
                    "pending_actions": remaining,
                    "await_voice_confirm": bool(remaining),
                    "executed": ok,
                    "plan": plan.to_dict() if plan else None,
                }
            if confirm_intent is False:
                _ok, reply, plan = self.cancel_action(latest.action_id)
                remaining = [p.to_dict() for p in self._pending_plans.values()]
                return {
                    "reply": reply,
                    "pending_actions": remaining,
                    "await_voice_confirm": bool(remaining),
                    "executed": False,
                    "plan": plan.to_dict() if plan else None,
                }

        # Deterministic multilingual phone automation router
        route = parse_mobile_command(text)
        if route.handled and route.plan is not None:
            plan = route.plan
            if plan.requires_confirmation:
                with self._lock:
                    self._pending_plans[plan.action_id] = plan
                self._broadcast("action_pending", {"plan": plan.to_dict(), "await_voice_confirm": True})
                self._record_message("assistant", route.reply, meta="CONFIRMATION REQUIRED")
                return {
                    "reply": route.reply,
                    "pending_actions": [plan.to_dict()],
                    "await_voice_confirm": True,
                    "executed": False,
                    "plan": plan.to_dict(),
                }
            ok, exec_msg = self.dispatch_plan(plan)
            final_reply = f"{route.reply} ({exec_msg})" if ok else exec_msg
            self._record_message("assistant", final_reply, meta="PHONE ACTION" if ok else "BRIDGE STANDBY")
            return {
                "reply": final_reply,
                "pending_actions": [],
                "await_voice_confirm": False,
                "executed": ok,
                "plan": plan.to_dict(),
            }

        # Fallback to AI Brain (Gemini + Ollama) with mobile tools & optional shared screen image!
        if self._assistant is None:
            reply = "AI Brain offline in standalone bridge mode. Connect Desktop JARVIS assistant for conversational AI."
            self._record_message("assistant", reply, meta="OFFLINE")
            return {"reply": reply, "pending_actions": [], "executed": False}

        if screen_image_b64 and len(screen_image_b64) > 64 and has_gemini_api_key() and self._assistant.settings.ai_provider == "gemini":
            # Answer visual screen-share questions directly with Gemini Vision
            try:
                vis_prompt = (
                    f"You are J.A.R.V.I.S. talking naturally like a close friend.\n"
                    f"Look closely at the user's shared screen below ({active_app or 'Screen Share'}) and answer what they asked in 1-3 crisp sentences matching their language (Hinglish/Hindi/English).\n"
                    f"User said: {text}"
                )
                clean_b64 = screen_image_b64.split(",", 1)[-1].strip()
                payload = json.dumps(
                    {
                        "contents": [
                            {
                                "parts": [
                                    {"text": vis_prompt},
                                    {"inline_data": {"mime_type": "image/jpeg", "data": clean_b64}},
                                ]
                            }
                        ],
                        "generationConfig": {"temperature": 0.45, "maxOutputTokens": 240},
                    }
                ).encode("utf-8")
                req = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={urllib.parse.quote(get_gemini_api_key())}",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=14.0) as resp:
                    raw_vis = json.loads(resp.read().decode("utf-8"))
                vis_reply = raw_vis["candidates"][0]["content"]["parts"][0]["text"].strip()
                if vis_reply:
                    self._assistant.memory.add_user_message(text)
                    self._assistant.memory.add_assistant_message(vis_reply, provider="gemini-vision", model="gemini-3.1-flash-lite")
                    self._record_message("assistant", vis_reply, meta="GEMINI-VISION")
                    return {
                        "reply": vis_reply,
                        "provider": "gemini-vision",
                        "model": "gemini-3.1-flash-lite",
                        "pending_actions": [],
                        "await_voice_confirm": False,
                        "executed": False,
                    }
            except Exception as exc:
                logger.warning("Mobile multimodal screen query fallback: %s", exc)

        self._broadcast("state_change", {"state": "THINKING"})
        staged_plans: list[MobileActionPlan] = []
        mobile_tools = build_mobile_tools(staged_plans)
        history = self._assistant.memory.get_window_turns()
        runtime_ctx = self._assistant.build_runtime_context()

        self._assistant.memory.add_user_message(text)
        ai_resp = self._assistant.ai_manager.generate(
            text,
            history=history,
            runtime_context=runtime_ctx,
            extra_tools=mobile_tools,
            extra_system_note=MOBILE_SYSTEM_NOTE,
        )
        if ai_resp.provider == "offline":
            self._assistant.memory.pop_last_turn_if_user()
        else:
            self._assistant.memory.add_assistant_message(
                ai_resp.text,
                provider=ai_resp.provider,
                model=ai_resp.model,
                fallback_used=ai_resp.fallback_used,
            )

        self._broadcast("state_change", {"state": "IDLE"})

        staged_pending: list[dict[str, Any]] = []
        executed_any = False
        extra_notes: list[str] = []
        for p in staged_plans:
            if p.requires_confirmation:
                with self._lock:
                    self._pending_plans[p.action_id] = p
                self._broadcast("action_pending", {"plan": p.to_dict()})
                staged_pending.append(p.to_dict())
            else:
                ok, msg = self.dispatch_plan(p)
                if ok:
                    executed_any = True
                extra_notes.append(msg)

        final_reply = ai_resp.text
        if extra_notes and not any(n in final_reply for n in extra_notes):
            final_reply = f"{final_reply}\n({'; '.join(extra_notes)})" if final_reply else "; ".join(extra_notes)

        self._record_message("assistant", final_reply, meta=f"{ai_resp.provider.upper()}/{ai_resp.model}")
        return {
            "reply": final_reply,
            "provider": ai_resp.provider,
            "model": ai_resp.model,
            "pending_actions": staged_pending,
            "await_voice_confirm": bool(staged_pending),
            "executed": executed_any,
        }

    def process_voice_audio(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        screen_image_b64: str = "",
        active_app: str = "",
        stt_engine: Any = None,
    ) -> dict[str, Any]:
        """Process raw recorded voice directly via Gemini multimodal (~1s, skipping slow STT)."""
        if not audio_bytes:
            return {"transcript": "", "reply": "", "pending_actions": [], "executed": False}
        if self._assistant is None:
            return {
                "transcript": "",
                "reply": "AI Brain offline in standalone bridge mode.",
                "pending_actions": [],
                "executed": False,
            }

        self._broadcast("state_change", {"state": "THINKING"})
        history = self._assistant.memory.get_window_turns()
        runtime_ctx = self._assistant.build_runtime_context()

        res = self._assistant.ai_manager.generate_from_audio(
            audio_bytes,
            mime_type=mime_type,
            history=history,
            runtime_context=runtime_ctx,
            extra_system_note=MOBILE_SYSTEM_NOTE,
            screen_image_b64=screen_image_b64,
        )

        if res.fallback_needed:
            # Offline or Ollama active: decode audio to 16k PCM16 via PyAV + local faster-whisper
            try:
                from voice.speech_to_text import SpeechToTextEngine

                pcm16 = audio_bytes[44:] if (mime_type == "audio/wav" and audio_bytes[:4] == b"RIFF") else _decode_audio_to_pcm16(audio_bytes)
                engine = stt_engine or SpeechToTextEngine(model_size=self._settings.stt_model)
                stt_res = engine.transcribe_pcm16(pcm16, sample_rate=16000)
                transcript = stt_res.text.strip()
            except Exception as exc:
                self._broadcast("state_change", {"state": "IDLE"})
                return {"transcript": "", "reply": f"Voice fallback failed: {exc}", "pending_actions": [], "executed": False}
            if not transcript:
                self._broadcast("state_change", {"state": "IDLE"})
                return {"transcript": "", "reply": "", "pending_actions": [], "executed": False}
            out = self.process_command(transcript, screen_image_b64=screen_image_b64, active_app=active_app)
            out["transcript"] = transcript
            return out

        transcript = (res.transcript or "[Voice]").strip()
        if res.intent == "command" and transcript and transcript != "[Voice]":
            self._broadcast("state_change", {"state": "IDLE"})
            out = self.process_command(transcript, screen_image_b64=screen_image_b64, active_app=active_app)
            out["transcript"] = transcript
            return out

        reply = res.reply.strip() or "Haan bolo!"
        self._record_message("user", transcript)
        self._assistant.memory.add_user_message(transcript)
        self._assistant.memory.add_assistant_message(reply, provider=res.provider, model=res.model)
        self._record_message("assistant", reply, meta=f"{res.provider.upper()}/{res.model} VOICE")
        self._broadcast("state_change", {"state": "IDLE"})
        return {
            "transcript": transcript,
            "reply": reply,
            "provider": res.provider,
            "model": res.model,
            "latency_ms": res.latency_ms,
            "pending_actions": [],
            "await_voice_confirm": False,
            "executed": False,
        }


class JarvisMobileServer:
    """Hosts the Obsidian Mobile PWA HTTP/HTTPS API (`port`) + bidirectional WebSocket Bridge (`ws_port`)."""

    def __init__(
        self,
        coordinator: PhoneAgentCoordinator,
        host: str = "0.0.0.0",
        http_port: int = 8765,
        ws_port: int | None = None,
        pairing_path: Path | None = None,
        enable_tls: bool | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.host = host
        self._requested_http_port = http_port
        self._requested_ws_port = ws_port
        self._enable_tls = (http_port != 0) if enable_tls is None else bool(enable_tls)
        self.credentials = load_or_create_pairing(pairing_path)

        self._httpd: ThreadingHTTPServer | None = None
        self._http_thread: threading.Thread | None = None
        self._httpsd: ThreadingHTTPServer | None = None
        self._https_thread: threading.Thread | None = None
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._ws_thread: threading.Thread | None = None
        self._ws_stop_event: asyncio.Event | None = None

        self.http_port: int = 0
        self.ws_port: int = 0
        self.https_port: int = 0
        self.wss_port: int = 0
        self._running = False
        self._video_lock = threading.Lock()
        self._video_state: dict[str, Any] = {
            "ref_file": "",
            "ref_path": "",
            "target_file": "",
            "target_path": "",
            "target_files": [],
            "target_paths": [],
            "blueprint": None,
            "last_render": None,
        }

    @property
    def is_running(self) -> bool:
        return self._running

    def video_studio_state(self) -> dict[str, Any]:
        with self._video_lock:
            state = {
                "ref_file": self._video_state.get("ref_file", ""),
                "target_file": self._video_state.get("target_file", ""),
                "target_files": list(self._video_state.get("target_files", [])),
                "blueprint": self._video_state.get("blueprint"),
                "last_render": self._video_state.get("last_render"),
            }
        return state

    def clear_video_targets(self) -> dict[str, Any]:
        with self._video_lock:
            self._video_state["target_file"] = ""
            self._video_state["target_path"] = ""
            self._video_state["target_files"] = []
            self._video_state["target_paths"] = []
        return {"ok": True, "target_files": []}

    def register_video_upload(self, role: str, saved_path: Path, reset_targets: bool = False) -> dict[str, Any]:
        if role == "ref":
            bp = analyze_reference_video(saved_path)
            bp_dict = bp.to_dict()
            with self._video_lock:
                self._video_state["ref_file"] = saved_path.name
                self._video_state["ref_path"] = str(saved_path)
                self._video_state["blueprint"] = bp_dict
            return {
                "ok": True,
                "role": "ref",
                "file": saved_path.name,
                "size_bytes": saved_path.stat().st_size,
                "blueprint": bp_dict,
            }
        with self._video_lock:
            if reset_targets:
                self._video_state["target_files"] = []
                self._video_state["target_paths"] = []
            files_list = list(self._video_state.get("target_files", []))
            paths_list = list(self._video_state.get("target_paths", []))
            files_list.append(saved_path.name)
            paths_list.append(str(saved_path))
            self._video_state["target_file"] = saved_path.name
            self._video_state["target_path"] = str(saved_path)
            self._video_state["target_files"] = files_list
            self._video_state["target_paths"] = paths_list
        return {
            "ok": True,
            "role": "target",
            "file": saved_path.name,
            "size_bytes": saved_path.stat().st_size,
            "target_count": len(files_list),
            "target_files": files_list,
        }

    def run_video_match_edit(
        self,
        ref_file: str | None = None,
        target_file: str | None = None,
        target_files: list[str] | None = None,
        use_reference_audio: bool = False,
    ) -> dict[str, Any]:
        with self._video_lock:
            state = dict(self._video_state)
        ref_path = VIDEO_STUDIO_DIR / Path(ref_file).name if ref_file else (Path(state["ref_path"]) if state.get("ref_path") else None)
        if target_files:
            tgt_paths = [VIDEO_STUDIO_DIR / Path(f).name for f in target_files if f]
        elif target_file:
            tgt_paths = [VIDEO_STUDIO_DIR / Path(target_file).name]
        else:
            tgt_paths = [Path(p) for p in state.get("target_paths", []) if p and Path(p).is_file()]
            if not tgt_paths and state.get("target_path"):
                tgt_paths = [Path(state["target_path"])]

        tgt_paths = [p for p in tgt_paths if p.is_file()]
        if not tgt_paths:
            raise FileNotFoundError("Please upload at least 1 raw target video first.")

        if ref_path is not None and ref_path.is_file():
            bp_dict = state.get("blueprint")
            if not bp_dict or Path(state.get("ref_path", "")).name != ref_path.name:
                bp_dict = analyze_reference_video(ref_path).to_dict()
        else:
            bp_dict = default_blueprint().to_dict()

        out_name = f"jarvis_edit_{int(time.time())}.mp4"
        out_path = VIDEO_STUDIO_DIR / out_name
        render_res = render_matched_edit_multi(
            tgt_paths,
            bp_dict,
            out_path,
            reference_audio_path=ref_path,
            use_reference_audio=bool(use_reference_audio and ref_path is not None and ref_path.is_file()),
            export_best_clips=True,
        )
        download_url = f"/api/video/download?file={urllib.parse.quote(out_name)}"
        render_res["download_url"] = download_url
        for r_item in render_res.get("rankings", []):
            cf = r_item.get("cropped_file")
            if cf:
                r_item["download_url"] = f"/api/video/download?file={urllib.parse.quote(cf)}"
        with self._video_lock:
            self._video_state["blueprint"] = bp_dict
            self._video_state["last_render"] = render_res
        return {
            "ok": True,
            "blueprint": bp_dict,
            "render": render_res,
            "rankings": render_res.get("rankings", []),
            "download_url": download_url,
        }

    def analyze_screen_share(
        self,
        question: str = "",
        image_b64: str = "",
        active_app: str = "",
        nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Analyze live shared screen screenshot + UI nodes and return actionable next-step suggestions."""
        q = question.strip() or "Look at my current screen and tell me concisely what I should do next."
        captured_img = image_b64
        captured_app = active_app
        node_list = nodes

        # Auto-capture live phone screenshot over Android WS or ADB when browser couldn't attach a frame
        if not (captured_img and len(captured_img) > 64):
            ok_cap, rem_img, rem_app, rem_nodes = self.coordinator.capture_remote_phone_screen()
            if ok_cap:
                if rem_img:
                    captured_img = rem_img
                if rem_app and not captured_app:
                    captured_app = rem_app
                if rem_nodes and not node_list:
                    node_list = rem_nodes

        if node_list is None:
            node_list = self.coordinator.bridge_status().get("latest_screen_nodes", [])
        labels = [str(n.get("label") or n.get("text") or n.get("content_desc") or "").strip() for n in (node_list or [])]
        labels = [x for x in labels if x][:35]
        ctx_text = f"Active app: {captured_app or 'Unknown'}\nVisible elements: {', '.join(labels) if labels else 'None reported'}\nUser question: {q}"

        if has_gemini_api_key():
            api_key = get_gemini_api_key()
            parts: list[dict[str, Any]] = [
                {
                    "text": (
                        "You are JARVIS Live Screen Co-Pilot. Inspect this phone/desktop screen and visible UI controls. "
                        "Reply ONLY in valid JSON with keys:\n"
                        "- \"suggestion\": 1-2 short conversational sentences (English/Hinglish matching user) telling user what is visible and exact best next step.\n"
                        "- \"next_command\": short executable JARVIS command e.g. \"tap Split\" or \"scroll down\" or \"\" if no click needed.\n\n"
                        f"{ctx_text}"
                    )
                }
            ]
            if captured_img and len(captured_img) > 64:
                clean_b64 = captured_img.split(",", 1)[-1].strip()
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": clean_b64}})
            payload = json.dumps({"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.3, "maxOutputTokens": 260}}).encode("utf-8")
            try:
                req = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={urllib.parse.quote(api_key)}",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=14.0) as resp:
                    raw_obj = json.loads(resp.read().decode("utf-8"))
                txt = raw_obj["candidates"][0]["content"]["parts"][0]["text"].strip()
                txt = txt.strip("`").replace("json\n", "", 1).strip()
                parsed = json.loads(txt) if txt.startswith("{") else {"suggestion": txt, "next_command": ""}
                return {
                    "ok": True,
                    "provider": "gemini-vision" if captured_img else "gemini",
                    "image_b64": captured_img if len(captured_img) > 64 else "",
                    "active_app": captured_app,
                    "suggestion": str(parsed.get("suggestion", txt)).strip(),
                    "next_command": str(parsed.get("next_command", "")).strip(),
                }
            except Exception as exc:
                logger.warning("Gemini screen-share analysis fallback (%s)", exc)

        # Fallback: local AI / Accessibility interactive options summary
        if labels:
            top = ", ".join(labels[:6])
            cmd = f"tap {labels[0]}"
            return {
                "ok": True,
                "provider": "screen-tree",
                "image_b64": captured_img if len(captured_img) > 64 else "",
                "active_app": captured_app,
                "suggestion": f"On screen ({captured_app or 'Active App'}), I see: {top}. Tell me which option to tap, or say '{cmd}'.",
                "next_command": cmd,
            }
        return {
            "ok": True,
            "provider": "local",
            "image_b64": "",
            "active_app": captured_app,
            "suggestion": "Screen Share could not read any screen yet. Pair APK (Accessibility ON) or ADB, OR click Share Screen on HTTPS (`https://` link in Settings).",
            "next_command": "Read screen",
        }

    def decide_next_agent_step(
        self,
        goal: str,
        step_index: int = 0,
        history: list[str] | None = None,
        image_b64: str = "",
        active_app: str = "",
        nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Multimodal UI agent planner returning one next Android Accessibility action for ANY app."""
        node_summary: list[dict[str, Any]] = []
        for n in (nodes or [])[:45]:
            lbl = str(n.get("label") or n.get("text") or n.get("content_desc") or "").strip()
            if lbl or n.get("clickable") or n.get("editable"):
                node_summary.append({
                    "label": lbl[:60],
                    "clickable": bool(n.get("clickable")),
                    "editable": bool(n.get("editable")),
                    "cx": int(n.get("cx", 0)),
                    "cy": int(n.get("cy", 0)),
                })

        hist_txt = "\n".join(history or []) or "None yet"
        prompt = (
            "You are JARVIS Autonomous Android UI Agent controlling the user's phone live in front of them.\n"
            f"User goal: {goal}\n"
            f"Current step index: {step_index}\n"
            f"Active Android package: {active_app or 'Unknown'}\n"
            f"Previous steps:\n{hist_txt}\n"
            f"Visible interactive nodes JSON:\n{json.dumps(node_summary, ensure_ascii=False)}\n\n"
            "Return ONLY one valid JSON object deciding the single best NEXT action:\n"
            "Allowed `op` values:\n"
            "- \"launch_app\" (set `app` to app name like CapCut, WhatsApp, Camera)\n"
            "- \"tap_label\" (set `target` to exact visible button/node label)\n"
            "- \"tap_xy\" (set integer `x`, `y` coordinates when icon has no text label)\n"
            "- \"tap_first_media\" (select top video/photo clip in gallery grid)\n"
            "- \"tap_shutter\" (click camera shutter button)\n"
            "- \"type_text\" (set `text` to type into visible/focused input)\n"
            "- \"scroll\" (set `direction` to down|up|left|right)\n"
            "- \"wait_ms\" (set integer `ms` up to 2000 — use when splash screen or popup is loading and nodes < 3)\n"
            "- \"done\" (ONLY after requested UI steps or editor timeline are ready — explain briefly in `say`)\n\n"
            "CapCut guidance: if splash is loading (nodes < 3), wait_ms(1200). If an ad/permission/dialog popup appears (Skip, Close, Not now, Agree, Allow), dismiss it via tap_label. If on Templates/AI tab and New project is absent, tap_label 'Edit'. Then tap 'New project' -> tap_first_media -> tap 'Add' -> open 'Filters'/'Split'/'Auto captions'.\n\n"
            "JSON schema: {\"op\": \"...\", \"target\": \"\", \"text\": \"\", \"app\": \"\", \"direction\": \"\", \"x\": 0, \"y\": 0, \"ms\": 800, \"say\": \"short progress phrase\"}"
        )

        if has_gemini_api_key():
            api_key = get_gemini_api_key()
            parts: list[dict[str, Any]] = [{"text": prompt}]
            if image_b64 and len(image_b64) > 64:
                clean_b64 = image_b64.split(",", 1)[-1].strip()
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": clean_b64}})
            payload = json.dumps({"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.2, "maxOutputTokens": 240}}).encode("utf-8")
            try:
                req = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={urllib.parse.quote(api_key)}",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15.0) as resp:
                    raw_obj = json.loads(resp.read().decode("utf-8"))
                txt = raw_obj["candidates"][0]["content"]["parts"][0]["text"].strip()
                txt = txt.strip("`").replace("json\n", "", 1).strip()
                act = json.loads(txt)
                if isinstance(act, dict) and act.get("op"):
                    act["ok"] = True
                    return act
            except Exception as exc:
                logger.warning("Gemini live agent step fallback (%s)", exc)

        # Deterministic smart fallback using visible labels
        goal_low = goal.lower()
        labels = [n["label"] for n in node_summary if n.get("label")]
        if "capcut" in goal_low and "lvoverseas" not in active_app.lower() and step_index == 0:
            return {"ok": True, "op": "launch_app", "app": "CapCut", "say": "Opening CapCut in front of you."}
        for dismiss in ("Agree and continue", "Agree", "While using the app", "Allow", "Not now", "Maybe later", "Skip", "No thanks", "Got it"):
            if any(lbl.lower() == dismiss.lower() for lbl in labels):
                return {"ok": True, "op": "tap_label", "target": dismiss, "say": f"Dismissing {dismiss} popup..."}
        if "capcut" in goal_low and not any("new project" in lbl.lower() for lbl in labels):
            if any(lbl.lower() == "edit" for lbl in labels) and not any(lbl.lower() in ("split", "add", "add (1)", "videos") for lbl in labels):
                return {"ok": True, "op": "tap_label", "target": "Edit", "say": "Switching to CapCut Edit tab..."}
        for cand in ("New project", "Add (1)", "Add", "Split", "Filters", "Adjust", "Auto captions"):
            if any(lbl.lower() == cand.lower() for lbl in labels):
                return {"ok": True, "op": "tap_label", "target": cand, "say": f"Tapping {cand}."}
        if any(lbl.lower() in ("videos", "photos", "recents", "albums") for lbl in labels):
            return {"ok": True, "op": "tap_first_media", "say": "Selecting top video clip from gallery..."}
        if len(labels) < 3 and step_index < 3:
            return {"ok": True, "op": "wait_ms", "ms": 1200, "say": "Waiting for screen to finish loading..."}
        return {"ok": True, "op": "done", "say": "Ready on screen for your next instruction."}

    def lan_url(self) -> str:
        ip = detect_lan_ip()
        return f"http://{ip}:{self.http_port}/?token={self.credentials.token}"

    def local_url(self) -> str:
        return f"http://127.0.0.1:{self.http_port}/?token={self.credentials.token}"

    def _is_authorized(self, headers: Any, query: dict[str, list[str]]) -> bool:
        auth = str(headers.get("Authorization", "")).strip()
        if auth.startswith("Bearer "):
            tok = auth[7:].strip()
            if secrets.compare_digest(tok, self.credentials.token):
                return True
        tok_q = (query.get("token") or [""])[0].strip()
        if tok_q and secrets.compare_digest(tok_q, self.credentials.token):
            return True
        pin_q = (query.get("pin") or [""])[0].strip()
        if pin_q and secrets.compare_digest(pin_q, self.credentials.pin):
            return True
        return False

    def start(self) -> tuple[int, int]:
        if self._running:
            return self.http_port, self.ws_port

        server_ref = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                logger.debug("Mobile HTTP: " + format, *args)

            def _send_json(self, code: int, data: dict[str, Any]) -> None:
                body = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                if length <= 0 or length > 262_144:
                    return {}
                raw = self.rfile.read(length)
                try:
                    val = json.loads(raw.decode("utf-8"))
                    return val if isinstance(val, dict) else {}
                except Exception:
                    return {}

            def _serve_static(self, rel_path: str) -> None:
                target = (WEBAPP_DIR / rel_path).resolve()
                if not str(target).startswith(str(WEBAPP_DIR.resolve())) or not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                mime, _ = mimetypes.guess_type(str(target))
                if rel_path.endswith(".webmanifest"):
                    mime = "application/manifest+json"
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8" if str(mime).startswith("text/") or "json" in str(mime) or "javascript" in str(mime) else str(mime or "application/octet-stream"))
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)

                static_map = {
                    "/": "index.html",
                    "/index.html": "index.html",
                    "/styles.css": "styles.css",
                    "/app.js": "app.js",
                    "/manifest.webmanifest": "manifest.webmanifest",
                    "/sw.js": "sw.js",
                    "/icon.svg": "icon.svg",
                }
                if path in static_map:
                    self._serve_static(static_map[path])
                    return

                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"status": "ok", "service": "jarvis-mobile"})
                    return

                if not server_ref._is_authorized(self.headers, query):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing pairing token/PIN"})
                    return

                if path == "/download/jarvis-phone-agent.apk":
                    apk_path = _resolve_apk_path()
                    if apk_path is None:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": "APK not compiled yet. Build mobile/android_companion first."},
                        )
                        return
                    apk_bytes = apk_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/vnd.android.package-archive")
                    self.send_header("Content-Disposition", 'attachment; filename="JarvisPhoneAgent.apk"')
                    self.send_header("Content-Length", str(len(apk_bytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(apk_bytes)
                    return

                if path == "/api/tts":
                    text_q = (query.get("text") or [""])[0].strip()
                    if not text_q:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing text parameter"})
                        return
                    try:
                        wav_bytes = server_ref.coordinator.synthesize_jarvis_wav(text_q)
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                        return
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "audio/wav")
                    self.send_header("Content-Length", str(len(wav_bytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(wav_bytes)
                    return

                if path == "/api/video/state":
                    self._send_json(HTTPStatus.OK, server_ref.video_studio_state())
                    return

                if path == "/api/video/download":
                    req_name = Path((query.get("file") or [""])[0]).name
                    vid_path = (VIDEO_STUDIO_DIR / req_name).resolve()
                    if not req_name or vid_path.parent != VIDEO_STUDIO_DIR.resolve() or not vid_path.is_file():
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Rendered video not found"})
                        return
                    total_size = vid_path.stat().st_size
                    range_hdr = (self.headers.get("Range") or "").strip()
                    start_pos = 0
                    end_pos = total_size - 1
                    status_code = HTTPStatus.OK
                    if range_hdr.startswith("bytes="):
                        try:
                            spec = range_hdr.replace("bytes=", "", 1).split(",")[0].strip()
                            s_part, e_part = spec.split("-", 1)
                            if s_part:
                                start_pos = max(0, min(total_size - 1, int(s_part)))
                            if e_part:
                                end_pos = max(start_pos, min(total_size - 1, int(e_part)))
                            status_code = HTTPStatus.PARTIAL_CONTENT
                        except Exception:
                            start_pos, end_pos = 0, total_size - 1
                    chunk_len = max(0, end_pos - start_pos + 1)
                    self.send_response(status_code)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Disposition", f'inline; filename="{vid_path.name}"')
                    if status_code == HTTPStatus.PARTIAL_CONTENT:
                        self.send_header("Content-Range", f"bytes {start_pos}-{end_pos}/{total_size}")
                    self.send_header("Content-Length", str(chunk_len))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    with vid_path.open("rb") as fh:
                        fh.seek(start_pos)
                        remaining = chunk_len
                        while remaining > 0:
                            buf = fh.read(min(65536, remaining))
                            if not buf:
                                break
                            self.wfile.write(buf)
                            remaining -= len(buf)
                    return

                if path == "/api/bootstrap":
                    lan_ip = detect_lan_ip()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ws_port": server_ref.ws_port,
                            "wss_port": server_ref.wss_port,
                            "https_port": server_ref.https_port,
                            "https_url": (
                                f"https://{lan_ip}:{server_ref.https_port}/?token={server_ref.credentials.token}"
                                if server_ref.https_port
                                else ""
                            ),
                            "apk_ready": _resolve_apk_path() is not None,
                            "bridge": server_ref.coordinator.bridge_status(),
                            "apps": server_ref.coordinator.app_catalog(),
                            "messages": server_ref.coordinator.recent_messages(),
                        },
                    )
                    return

                if path == "/api/screen/live_frame":
                    ok_cap, img_b64, app_pkg, ui_nodes = server_ref.coordinator.capture_remote_phone_screen()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": ok_cap,
                            "image_b64": img_b64,
                            "active_app": app_pkg,
                            "nodes": ui_nodes[:40],
                        },
                    )
                    return

                if path == "/api/status":
                    self._send_json(HTTPStatus.OK, server_ref.coordinator.bridge_status())
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)

                if path == "/api/video/upload":
                    if not server_ref._is_authorized(self.headers, query):
                        self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
                        return
                    role = (query.get("role") or ["target"])[0].strip().lower()
                    if role not in ("ref", "target"):
                        role = "target"
                    raw_name = (query.get("filename") or ["clip.mp4"])[0]
                    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in Path(raw_name).name).strip("._") or "clip.mp4"
                    if "." not in safe_name:
                        safe_name += ".mp4"
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    if length <= 0 or length > MAX_UPLOAD_BYTES:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"ok": False, "error": f"Upload must be 1 byte to {MAX_UPLOAD_BYTES // (1024 * 1024)} MB."},
                        )
                        return
                    dest = VIDEO_STUDIO_DIR / f"{role}_{int(time.time())}_{safe_name}"
                    try:
                        with dest.open("wb") as fh:
                            rem = length
                            while rem > 0:
                                chunk = self.rfile.read(min(131072, rem))
                                if not chunk:
                                    break
                                fh.write(chunk)
                                rem -= len(chunk)
                        if dest.stat().st_size <= 0:
                            dest.unlink(missing_ok=True)
                            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Empty upload body"})
                            return
                        res = server_ref.register_video_upload(
                            role,
                            dest,
                            reset_targets=((query.get("reset") or ["0"])[0].strip() == "1"),
                        )
                        self._send_json(HTTPStatus.OK, res)
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                    return

                body = self._read_json_body()

                if path == "/api/pair":
                    pin = str(body.get("pin", "")).strip()
                    tok = str(body.get("token", "")).strip()
                    if (pin and secrets.compare_digest(pin, server_ref.credentials.pin)) or (
                        tok and secrets.compare_digest(tok, server_ref.credentials.token)
                    ):
                        self._send_json(HTTPStatus.OK, {"ok": True, "token": server_ref.credentials.token})
                    else:
                        self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Invalid PIN or pairing token"})
                    return

                if not server_ref._is_authorized(self.headers, query):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Unauthorized"})
                    return

                if path == "/api/chat":
                    text = str(body.get("text", "")).strip()
                    result = server_ref.coordinator.process_command(
                        text,
                        screen_image_b64=str(body.get("screen_image_b64", "")),
                        active_app=str(body.get("active_app", "")),
                        nodes=body.get("nodes") if isinstance(body.get("nodes"), list) else None,
                    )
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/voice_chat":
                    raw_audio_b64 = str(body.get("audio_b64", "")).strip()
                    mime = str(body.get("mime_type", "audio/webm")).strip() or "audio/webm"
                    if "," in raw_audio_b64:
                        raw_audio_b64 = raw_audio_b64.split(",", 1)[1]
                    try:
                        audio_bytes = base64.b64decode(raw_audio_b64)
                    except Exception:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid audio_b64"})
                        return
                    result = server_ref.coordinator.process_voice_audio(
                        audio_bytes,
                        mime_type=mime,
                        screen_image_b64=str(body.get("screen_image_b64", "")),
                        active_app=str(body.get("active_app", "")),
                    )
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/confirm":
                    aid = str(body.get("action_id", "")).strip()
                    edited_text = body.get("payload_text")
                    edited_target = body.get("target")
                    ok, reply, plan = server_ref.coordinator.confirm_action(
                        aid,
                        edited_payload=str(edited_text) if edited_text is not None else None,
                        edited_target=str(edited_target) if edited_target is not None else None,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": ok, "reply": reply, "plan": plan.to_dict() if plan else None},
                    )
                    return

                if path == "/api/cancel":
                    aid = str(body.get("action_id", "")).strip()
                    ok, reply, plan = server_ref.coordinator.cancel_action(aid)
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": ok, "reply": reply, "plan": plan.to_dict() if plan else None},
                    )
                    return

                if path == "/api/app/launch":
                    app_q = str(body.get("app", "")).strip()
                    if not app_q:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing app name/package"})
                        return
                    plan = plan_open_app(app_q)
                    ok, msg = server_ref.coordinator.dispatch_plan(plan)
                    self._send_json(HTTPStatus.OK, {"ok": ok, "message": msg, "plan": plan.to_dict()})
                    return

                if path == "/api/screen/refresh":
                    plan = plan_ui_navigation("read_screen")
                    ok, msg = server_ref.coordinator.dispatch_plan(plan)
                    status = server_ref.coordinator.bridge_status()
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": ok, "message": msg, "nodes": status.get("latest_screen_nodes", [])},
                    )
                    return

                if path == "/api/adb/connect":
                    endpoint = str(body.get("endpoint", "")).strip()
                    ok, msg = server_ref.coordinator._adb.connect_wireless(endpoint)
                    server_ref.coordinator._broadcast("bridge_status", server_ref.coordinator.bridge_status())
                    self._send_json(HTTPStatus.OK, {"ok": ok, "message": msg, "bridge": server_ref.coordinator.bridge_status()})
                    return

                if path == "/api/theme":
                    combat = bool(body.get("combat_core", False))
                    state = server_ref.coordinator.set_combat_core(combat)
                    self._send_json(HTTPStatus.OK, {"ok": True, "combat_core": state})
                    return

                if path == "/api/video/clear":
                    self._send_json(HTTPStatus.OK, server_ref.clear_video_targets())
                    return

                if path == "/api/video/match_edit":
                    ref_name = str(body.get("ref_file", "")).strip()
                    tgt_name = str(body.get("target_file", "")).strip()
                    tgt_list = body.get("target_files") if isinstance(body.get("target_files"), list) else None
                    use_ref_audio = bool(body.get("use_reference_audio", False))
                    try:
                        res = server_ref.run_video_match_edit(
                            ref_file=ref_name or None,
                            target_file=tgt_name or None,
                            target_files=[str(x) for x in tgt_list] if tgt_list else None,
                            use_reference_audio=use_ref_audio,
                        )
                        self._send_json(HTTPStatus.OK, res)
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    return

                if path == "/api/screen/analyze":
                    try:
                        res = server_ref.analyze_screen_share(
                            question=str(body.get("question", "")),
                            image_b64=str(body.get("image_b64", "")),
                            active_app=str(body.get("active_app", "")),
                            nodes=body.get("nodes") if isinstance(body.get("nodes"), list) else None,
                        )
                        self._send_json(HTTPStatus.OK, res)
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                    return

                if path == "/api/agent/next_step":
                    try:
                        res = server_ref.decide_next_agent_step(
                            goal=str(body.get("goal", "")),
                            step_index=int(body.get("step_index", 0) or 0),
                            history=body.get("history") if isinstance(body.get("history"), list) else [],
                            image_b64=str(body.get("image_b64", "")),
                            active_app=str(body.get("active_app", "")),
                            nodes=body.get("nodes") if isinstance(body.get("nodes"), list) else None,
                        )
                        self._send_json(HTTPStatus.OK, res)
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

        class _ReusableHTTPServer(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        # Bind HTTP server (fall back cleanly to ephemeral port if requested port is busy)
        try:
            self._httpd = _ReusableHTTPServer((self.host, self._requested_http_port), _Handler)
        except OSError:
            self._httpd = _ReusableHTTPServer((self.host, 0), _Handler)
        self.http_port = int(self._httpd.server_address[1])

        self._http_thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="jarvis-mobile-http",
            daemon=True,
        )
        self._http_thread.start()

        ssl_ctx: ssl.SSLContext | None = None
        if self._enable_tls:
            try:
                cert_path, key_path = ensure_mobile_tls_cert()
                ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ssl_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
                tls_port = self.http_port + 2
                try:
                    self._httpsd = _ReusableHTTPServer((self.host, tls_port), _Handler)
                except OSError:
                    self._httpsd = _ReusableHTTPServer((self.host, 0), _Handler)
                self._httpsd.socket = ssl_ctx.wrap_socket(self._httpsd.socket, server_side=True)
                self.https_port = int(self._httpsd.server_address[1])
                self._https_thread = threading.Thread(
                    target=self._httpsd.serve_forever,
                    name="jarvis-mobile-https",
                    daemon=True,
                )
                self._https_thread.start()
            except Exception as exc:
                logger.warning("HTTPS companion mirror unavailable (%s)", exc)
                ssl_ctx = None
                self.https_port = 0

        # Start WebSocket server thread for realtime mobile clients & Android Accessibility agent
        ws_ready = threading.Event()
        requested_ws = (
            self._requested_ws_port
            if self._requested_ws_port is not None
            else (self.http_port + 1 if self._requested_http_port != 0 else 0)
        )

        def _ws_runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._ws_loop = loop
            self._ws_stop_event = asyncio.Event()
            self.coordinator.attach_ws_loop(loop)

            async def _ws_handler(websocket: ServerConnection) -> None:
                req_path = websocket.request.path if websocket.request else "/"
                parsed = urllib.parse.urlparse(req_path)
                query = urllib.parse.parse_qs(parsed.query)
                headers = websocket.request.headers if websocket.request else {}
                if not self._is_authorized(headers, query):
                    await websocket.close(code=4001, reason="Unauthorized pairing token")
                    return

                if parsed.path == "/ws/android":
                    await self._handle_android_socket(websocket)
                else:
                    await self._handle_client_socket(websocket)

            async def _serve_main() -> None:
                try:
                    ws_server = await ws_serve(_ws_handler, self.host, requested_ws)
                except OSError:
                    ws_server = await ws_serve(_ws_handler, self.host, 0)
                wss_server = None
                try:
                    socks = ws_server.sockets or []
                    self.ws_port = int(socks[0].getsockname()[1]) if socks else 0
                    if ssl_ctx is not None:
                        try:
                            wss_server = await ws_serve(_ws_handler, self.host, self.ws_port + 2, ssl=ssl_ctx)
                        except OSError:
                            wss_server = await ws_serve(_ws_handler, self.host, 0, ssl=ssl_ctx)
                        wsocks = wss_server.sockets or []
                        self.wss_port = int(wsocks[0].getsockname()[1]) if wsocks else 0
                    ws_ready.set()
                    assert self._ws_stop_event is not None
                    await self._ws_stop_event.wait()
                finally:
                    ws_server.close()
                    await ws_server.wait_closed()
                    if wss_server is not None:
                        wss_server.close()
                        await wss_server.wait_closed()

            try:
                loop.run_until_complete(_serve_main())
            finally:
                loop.close()

        self._ws_thread = threading.Thread(target=_ws_runner, name="jarvis-mobile-ws", daemon=True)
        self._ws_thread.start()
        ws_ready.wait(timeout=5.0)

        self._running = True
        logger.info(
            "JARVIS Mobile Bridge active: HTTP=%d, WS=%d, HTTPS=%d, WSS=%d",
            self.http_port,
            self.ws_port,
            self.https_port,
            self.wss_port,
        )
        return self.http_port, self.ws_port

    async def _handle_client_socket(self, websocket: ServerConnection) -> None:
        self.coordinator._client_sockets.add(websocket)
        try:
            await websocket.send(
                json.dumps({"type": "bridge_status", **self.coordinator.bridge_status()})
            )
            async for raw in websocket:
                try:
                    msg = json.loads(raw) if isinstance(raw, str) else {}
                except json.JSONDecodeError:
                    continue
                mtype = str(msg.get("type", ""))
                if mtype == "ping":
                    await websocket.send(json.dumps({"type": "pong"}))
                elif mtype == "set_combat":
                    self.coordinator.set_combat_core(bool(msg.get("combat_core", False)))
        finally:
            self.coordinator._client_sockets.discard(websocket)

    async def _handle_android_socket(self, websocket: ServerConnection) -> None:
        device_id = f"android_{id(websocket)}"
        try:
            async for raw in websocket:
                try:
                    msg = json.loads(raw) if isinstance(raw, str) else {}
                except json.JSONDecodeError:
                    continue
                mtype = str(msg.get("type", ""))
                if mtype == "register":
                    device_id = str(msg.get("device_id") or device_id)
                    session = AndroidCompanionSession(
                        device_id=device_id,
                        device_name=str(msg.get("device_name") or "Android Phone"),
                        android_version=str(msg.get("android_version") or ""),
                        accessibility_enabled=bool(msg.get("accessibility_enabled", False)),
                        battery_percent=msg.get("battery_percent"),
                        installed_packages=list(msg.get("installed_packages") or []),
                        connected_at=time.strftime("%H:%M:%S"),
                        ws=websocket,
                    )
                    with self.coordinator._lock:
                        self.coordinator._android_sessions[device_id] = session
                    self.coordinator._broadcast("bridge_status", self.coordinator.bridge_status())
                    await websocket.send(json.dumps({"type": "registered", "device_id": device_id}))
                elif mtype == "screen_nodes":
                    nodes = list(msg.get("nodes") or [])
                    with self.coordinator._lock:
                        self.coordinator._latest_screen_nodes = nodes
                    self.coordinator._broadcast("screen_nodes", {"nodes": nodes[:40]})
                elif mtype == "screen_frame":
                    img = str(msg.get("image_b64") or "")
                    if img:
                        with self.coordinator._lock:
                            self.coordinator._latest_screen_image_b64 = img
                        self.coordinator._broadcast(
                            "screen_frame",
                            {"image_b64": img, "active_app": str(msg.get("active_app") or "Android Screen")},
                        )
                elif mtype in ("execution_result", "capture_screen_result"):
                    aid = str(msg.get("action_id") or "")
                    fut = self.coordinator._pending_rpc.get(aid)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                elif mtype == "heartbeat":
                    with self.coordinator._lock:
                        sess = self.coordinator._android_sessions.get(device_id)
                        if sess is not None:
                            sess.accessibility_enabled = bool(msg.get("accessibility_enabled", sess.accessibility_enabled))
                            sess.battery_percent = msg.get("battery_percent", sess.battery_percent)
                    self.coordinator._broadcast("bridge_status", self.coordinator.bridge_status())
        finally:
            with self.coordinator._lock:
                self.coordinator._android_sessions.pop(device_id, None)
            self.coordinator._broadcast("bridge_status", self.coordinator.bridge_status())

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._httpsd is not None:
            try:
                self._httpsd.shutdown()
                self._httpsd.server_close()
            except Exception:
                pass
            self._httpsd = None
        if self._ws_loop is not None and self._ws_stop_event is not None and not self._ws_loop.is_closed():
            try:
                self._ws_loop.call_soon_threadsafe(self._ws_stop_event.set)
            except Exception:
                pass
        if self._ws_thread is not None and self._ws_thread.is_alive():
            self._ws_thread.join(timeout=2.0)
        logger.info("JARVIS Mobile Bridge stopped cleanly.")
