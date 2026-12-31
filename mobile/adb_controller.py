"""Real Android ADB UI Automator Bridge (USB & Wireless Debugging fallback/companion)."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("jarvis.mobile.adb")

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


@dataclass(frozen=True)
class UiNode:
    """Single UI widget extracted from Android UI hierarchy XML."""

    text: str
    content_desc: str
    resource_id: str
    class_name: str
    clickable: bool
    editable: bool
    scrollable: bool
    cx: int
    cy: int

    def matches(self, query: str, partial: bool = True) -> bool:
        q = query.strip().lower()
        if not q:
            return False
        haystacks = (self.text.lower(), self.content_desc.lower(), self.resource_id.lower())
        if partial:
            return any(q in h for h in haystacks if h)
        return any(q == h for h in haystacks if h)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "content_desc": self.content_desc,
            "resource_id": self.resource_id,
            "clickable": self.clickable,
            "editable": self.editable,
            "scrollable": self.scrollable,
            "cx": self.cx,
            "cy": self.cy,
        }


def parse_uiautomator_xml(xml_text: str) -> list[UiNode]:
    """Parse Android `uiautomator dump` XML string into actionable UiNode entries."""
    nodes: list[UiNode] = []
    if not xml_text or "<hierarchy" not in xml_text:
        return nodes
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError as exc:
        logger.warning("Failed to parse UIAutomator XML: %s", exc)
        return nodes

    for elem in root.iter("node"):
        bounds = elem.attrib.get("bounds", "")
        m = _BOUNDS_RE.search(bounds)
        if not m:
            continue
        x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 5))
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        text = elem.attrib.get("text", "")
        desc = elem.attrib.get("content-desc", "")
        rid = elem.attrib.get("resource-id", "")
        cls = elem.attrib.get("class", "")
        clickable = elem.attrib.get("clickable", "false") == "true"
        editable = ("EditText" in cls) or (elem.attrib.get("focusable", "false") == "true" and "Text" in cls)
        scrollable = elem.attrib.get("scrollable", "false") == "true"
        if text or desc or clickable or editable or scrollable:
            nodes.append(
                UiNode(
                    text=text,
                    content_desc=desc,
                    resource_id=rid,
                    class_name=cls,
                    clickable=clickable,
                    editable=editable,
                    scrollable=scrollable,
                    cx=cx,
                    cy=cy,
                )
            )
    return nodes


class AdbBridge:
    """Safe subprocess wrapper around `adb` for Android UI automation over USB or Wi-Fi."""

    def __init__(self, target_serial: str = "") -> None:
        self._target_serial = target_serial.strip()

    def adb_path(self) -> str | None:
        which_adb = shutil.which("adb")
        if which_adb:
            return which_adb
        for candidate in (
            Path.home() / ".android-sdk" / "platform-tools" / "adb",
            Path.home() / "Android" / "Sdk" / "platform-tools" / "adb",
            Path.home() / "AppData" / "Local" / "Android" / "Sdk" / "platform-tools" / "adb.exe",
        ):
            if candidate.is_file():
                return str(candidate)
        return None

    def is_available(self) -> bool:
        return self.adb_path() is not None

    def _run(self, *args: str, timeout: float = 10.0) -> tuple[bool, str]:
        adb = self.adb_path()
        if not adb:
            return False, "adb binary not installed on host PC (`sudo apt install android-tools-adb` or install Android Platform Tools)."
        cmd = [adb]
        if self._target_serial and args[:1] not in (("connect",), ("pair",), ("devices",), ("disconnect",)):
            cmd.extend(["-s", self._target_serial])
        cmd.extend(args)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
            out = (proc.stdout or proc.stderr or "").strip()
            return proc.returncode == 0, out
        except Exception as exc:
            return False, str(exc)

    def list_devices(self) -> list[dict[str, str]]:
        if not self.is_available():
            return []
        ok, out = self._run("devices", "-l")
        if not ok:
            return []
        devices: list[dict[str, str]] = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                serial = parts[0]
                model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), serial)
                devices.append({"serial": serial, "model": model, "state": "online"})
        if devices and not self._target_serial:
            self._target_serial = devices[0]["serial"]
        return devices

    def connect_wireless(self, host_port: str) -> tuple[bool, str]:
        clean = host_port.strip()
        if not re.match(r"^[A-Za-z0-9._-]+:\d{2,5}$", clean):
            return False, "Invalid address. Expected format: <phone-ip>:<port> (e.g. 192.0.2.10:41235)."
        ok, out = self._run("connect", clean, timeout=12.0)
        if ok and "connected" in out.lower():
            self._target_serial = clean
            return True, out
        return False, out or "Could not connect to wireless ADB endpoint."

    def dump_screen(self) -> tuple[bool, list[UiNode], str]:
        ok, out = self._run("shell", "uiautomator", "dump", "/sdcard/jarvis_ui.xml", timeout=12.0)
        if not ok:
            return False, [], out
        ok2, xml_text = self._run("shell", "cat", "/sdcard/jarvis_ui.xml", timeout=10.0)
        if not ok2:
            return False, [], xml_text
        return True, parse_uiautomator_xml(xml_text), ""

    def launch_package(self, package: str) -> tuple[bool, str]:
        if not re.match(r"^[a-zA-Z0-9._]+$", package):
            return False, f"Invalid package identifier: {package}"
        ok, out = self._run("shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")
        return ok, out or f"Launched {package}"

    def screencap_b64(self, max_edge: int = 720) -> tuple[bool, str, str]:
        """Capture live Android screen over ADB and return (ok, jpeg_base64, error)."""
        adb = self.adb_path()
        if not adb:
            return False, "", "adb binary not installed"
        if not self.list_devices():
            return False, "", "No ADB device connected"
        cmd = [adb]
        if self._target_serial:
            cmd.extend(["-s", self._target_serial])
        cmd.extend(["shell", "exec-out", "screencap", "-p"])
        # Note: `adb exec-out screencap -p` is top-level subcommand, not `adb shell exec-out`
        cmd = [adb]
        if self._target_serial:
            cmd.extend(["-s", self._target_serial])
        cmd.extend(["exec-out", "screencap", "-p"])
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=10.0, check=False)
            raw = proc.stdout or b""
            if proc.returncode != 0 or not raw.startswith(b"\x89PNG"):
                return False, "", (proc.stderr or b"").decode("utf-8", errors="ignore").strip() or "screencap failed"
            import base64
            import cv2
            import numpy as np

            arr = np.frombuffer(raw, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is None:
                return False, "", "Failed to decode ADB screenshot PNG"
            h, w = img.shape[:2]
            scale = min(1.0, float(max_edge) / float(max(h, w, 1)))
            if scale < 0.99:
                img = cv2.resize(img, (max(120, int(w * scale)), max(120, int(h * scale))), interpolation=cv2.INTER_AREA)
            ok_enc, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 68])
            if not ok_enc:
                return False, "", "Failed to encode screenshot JPEG"
            return True, base64.b64encode(buf.tobytes()).decode("ascii"), ""
        except Exception as exc:
            return False, "", str(exc)

    def input_text_safe(self, text: str) -> tuple[bool, str]:
        # Escape characters that Android `input text` treats specially
        escaped = (
            text.replace("\\", "\\\\")
            .replace(" ", "%s")
            .replace("&", "\\&")
            .replace("<", "\\<")
            .replace(">", "\\>")
            .replace("'", "\\'")
            .replace('"', '\\"')
            .replace("(", "\\(")
            .replace(")", "\\)")
            .replace(";", "\\;")
        )
        return self._run("shell", "input", "text", escaped)

    def execute_steps(self, steps: list[dict[str, Any]]) -> tuple[bool, str, list[UiNode]]:
        """Execute structured UI automation plan step-by-step on connected ADB device."""
        if not self.list_devices():
            return False, "No ADB device connected (enable Wireless Debugging or connect USB + run adb).", []

        last_nodes: list[UiNode] = []
        logs: list[str] = []
        for step in steps:
            op = str(step.get("op", ""))
            params = step.get("params") or {}
            if op == "wait_ms":
                time.sleep(max(0.05, min(5.0, float(params.get("ms", 400)) / 1000.0)))
            elif op == "launch_app":
                pkg = str(params.get("package", ""))
                ok, msg = self.launch_package(pkg)
                if not ok:
                    return False, msg, last_nodes
                logs.append(f"Launched {pkg}")
            elif op == "deep_link":
                uri = str(params.get("uri", ""))
                ok, msg = self._run("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", uri)
                if not ok:
                    return False, msg, last_nodes
                logs.append(f"Opened {uri}")
            elif op == "global_action":
                name = str(params.get("name", ""))
                key_map = {"back": "4", "home": "3"}
                if name in key_map:
                    self._run("shell", "input", "keyevent", key_map[name])
                elif name == "notifications":
                    self._run("shell", "cmd", "statusbar", "expand-notifications")
                logs.append(f"Navigation {name}")
            elif op == "scroll":
                direction = str(params.get("direction", "down"))
                if direction == "down":
                    self._run("shell", "input", "swipe", "540", "1550", "540", "650", "320")
                else:
                    self._run("shell", "input", "swipe", "540", "650", "540", "1550", "320")
                logs.append(f"Scrolled {direction}")
            elif op == "read_screen":
                ok, nodes, err = self.dump_screen()
                if not ok:
                    return False, err, last_nodes
                last_nodes = nodes
                logs.append(f"Captured {len(nodes)} UI nodes")
            elif op in ("find_click", "find_click_optional", "find_input"):
                ok, nodes, err = self.dump_screen()
                if not ok:
                    if op == "find_click_optional":
                        continue
                    return False, err, last_nodes
                last_nodes = nodes
                queries = [str(q) for q in (params.get("queries") or [])]
                partial = bool(params.get("partial", True))
                matched: UiNode | None = None
                for q in queries:
                    hits = [n for n in nodes if n.matches(q, partial=partial)]
                    if params.get("skip_first_match_if_search_box") and len(hits) > 1:
                        non_edit = [h for h in hits if not h.editable]
                        matched = non_edit[0] if non_edit else hits[1]
                        break
                    if hits:
                        if op == "find_input":
                            ed = [h for h in hits if h.editable]
                            matched = ed[0] if ed else hits[0]
                        else:
                            clk = [h for h in hits if h.clickable]
                            matched = clk[0] if clk else hits[0]
                        break
                if matched is None:
                    if op == "find_click_optional":
                        continue
                    return False, f"Could not find UI element matching {queries} on screen.", last_nodes
                self._run("shell", "input", "tap", str(matched.cx), str(matched.cy))
                if op == "find_input":
                    time.sleep(0.25)
                    ok_txt, err_txt = self.input_text_safe(str(params.get("text", "")))
                    if not ok_txt:
                        return False, err_txt, last_nodes
                logs.append(f"{op}: {queries[0] if queries else ''}")

        return True, " -> ".join(logs) or "Executed via ADB", last_nodes
