"""Cross-platform OS & In-Window Mouse Injection Drivers (Windows SendInput, Wayland Portal, XTest, HUD)."""

from __future__ import annotations

import ctypes
import ctypes.util
import json
import logging
import os
import platform
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication

from config.settings import DATA_DIR

logger = logging.getLogger("jarvis.automation.mouse")

IS_WINDOWS = platform.system() == "Windows"
PORTAL_TOKEN_PATH = DATA_DIR / "portal_token.json"
PORTAL_WORKER_PATH = Path(__file__).resolve().parent / "wayland_portal_worker.py"

BTN_LEFT_EVDEV = 272
BTN_RIGHT_EVDEV = 273


@dataclass(frozen=True)
class MouseCapabilities:
    backend_name: str
    os_pointer_ready: bool
    detail: str


class WindowsMouseBackend:
    """Native Win32 user32 SendInput pointer, click, drag-and-drop, and scroll backend."""

    def __init__(self) -> None:
        self._available = False
        self._user32 = None
        if IS_WINDOWS and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            try:
                self._user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                self._available = True
            except Exception:
                self._available = False

    def is_available(self) -> bool:
        return self._available and self._user32 is not None

    def move_absolute(self, norm_x: float, norm_y: float) -> bool:
        if not self.is_available():
            return False
        abs_x = max(0, min(65535, int(norm_x * 65535)))
        abs_y = max(0, min(65535, int(norm_y * 65535)))
        # MOUSEEVENTF_MOVE (0x0001) | MOUSEEVENTF_ABSOLUTE (0x8000) | MOUSEEVENTF_VIRTUALDESK (0x4000)
        self._user32.mouse_event(0xC001, abs_x, abs_y, 0, 0)
        return True

    def button(self, button_num: int, pressed: bool) -> bool:
        if not self.is_available():
            return False
        if button_num == 1:
            flag = 0x0002 if pressed else 0x0004  # LEFTDOWN / LEFTUP
        else:
            flag = 0x0008 if pressed else 0x0010  # RIGHTDOWN / RIGHTUP
        self._user32.mouse_event(flag, 0, 0, 0, 0)
        return True

    def scroll(self, steps: int) -> bool:
        if not self.is_available() or steps == 0:
            return False
        # Windows wheel delta: positive=up, negative=down (opposite of discrete sign where -1=up)
        delta = int(-steps * 120)
        self._user32.mouse_event(0x0800, 0, 0, delta, 0)
        return True


class XTestMouseBackend:
    """ctypes libX11 + libXtst pointer driver (instantaneous on Linux X11 & XWayland apps)."""

    def __init__(self) -> None:
        self._x11 = None
        self._xtst = None
        self._display = None
        self._available = False
        self._init_libs()

    def _init_libs(self) -> None:
        if IS_WINDOWS or not os.environ.get("DISPLAY") or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        try:
            x11_name = ctypes.util.find_library("X11") or "libX11.so.6"
            xtst_name = ctypes.util.find_library("Xtst") or "libXtst.so.6"
            x11 = ctypes.cdll.LoadLibrary(x11_name)
            xtst = ctypes.cdll.LoadLibrary(xtst_name)

            x11.XInitThreads.restype = ctypes.c_int
            x11.XInitThreads()
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            x11.XFlush.argtypes = [ctypes.c_void_p]

            xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
            xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]

            dpy = x11.XOpenDisplay(None)
            if not dpy:
                return
            self._x11 = x11
            self._xtst = xtst
            self._display = dpy
            self._available = True
        except OSError:
            self._available = False

    def is_available(self) -> bool:
        return self._available and self._display is not None

    def move_absolute(self, x_px: int, y_px: int) -> bool:
        if not self.is_available():
            return False
        self._xtst.XTestFakeMotionEvent(self._display, -1, int(x_px), int(y_px), 0)
        self._x11.XFlush(self._display)
        return True

    def button(self, button_num: int, pressed: bool) -> bool:
        if not self.is_available():
            return False
        self._xtst.XTestFakeButtonEvent(self._display, ctypes.c_uint(button_num), 1 if pressed else 0, 0)
        self._x11.XFlush(self._display)
        return True

    def scroll(self, steps: int) -> bool:
        if not self.is_available() or steps == 0:
            return False
        btn = 4 if steps < 0 else 5
        for _ in range(min(6, abs(steps))):
            self.button(btn, True)
            self.button(btn, False)
        return True

    def close(self) -> None:
        if self._display and self._x11:
            try:
                self._x11.XCloseDisplay(self._display)
            except Exception:
                pass
            self._display = None
        self._available = False


class PortalMouseBackend(QObject):
    """GNOME Wayland ScreenCast + RemoteDesktop bridge via system python3 PyGObject Gio."""

    authorization_changed = Signal(bool, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._proc: subprocess.Popen[str] | None = None
        self._authorized = False
        self._lock = threading.Lock()

    def is_authorized(self) -> bool:
        return self._authorized and self._proc is not None and self._proc.poll() is None

    def request_authorization(self) -> tuple[bool, str]:
        if self.is_authorized():
            return True, "Wayland GNOME RemoteDesktop active"
        if IS_WINDOWS:
            return False, "Wayland Portal is Linux-only (Windows uses native SendInput)."

        sys_py = shutil.which("python3") or "/usr/bin/python3"
        if not Path(sys_py).exists() or not PORTAL_WORKER_PATH.exists():
            return False, "System python3 Wayland bridge unavailable."

        self.reset()
        try:
            self._proc = subprocess.Popen(
                [sys_py, "-u", str(PORTAL_WORKER_PATH), str(PORTAL_TOKEN_PATH)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            threading.Thread(target=self._reader_loop, name="JarvisPortalReader", daemon=True).start()
            return True, "Awaiting GNOME RemoteDesktop authorization..."
        except OSError as exc:
            return False, f"Failed to start Wayland bridge: {exc}"

    def _reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            raw = line.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            ev = msg.get("event")
            text = str(msg.get("message") or "")
            if ev == "ready":
                self._authorized = True
                self.authorization_changed.emit(True, text or "Wayland RemoteDesktop active")
            elif ev == "error":
                self._authorized = False
                self.authorization_changed.emit(False, text or "Wayland RemoteDesktop error")
                break
        if self._authorized:
            self._authorized = False

    def _send_cmd(self, payload: dict[str, object]) -> bool:
        if not self.is_authorized() or self._proc is None or self._proc.stdin is None:
            return False
        with self._lock:
            try:
                self._proc.stdin.write(json.dumps(payload) + "\n")
                self._proc.stdin.flush()
                return True
            except OSError:
                self._authorized = False
                return False

    def move_normalized(self, nx: float, ny: float) -> bool:
        return self._send_cmd({"op": "move", "nx": nx, "ny": ny})

    def button(self, button_num: int, pressed: bool) -> bool:
        evdev_btn = BTN_LEFT_EVDEV if button_num == 1 else BTN_RIGHT_EVDEV
        return self._send_cmd({"op": "btn", "b": evdev_btn, "p": 1 if pressed else 0})

    def scroll(self, steps: int) -> bool:
        return self._send_cmd({"op": "scroll", "s": int(steps)})

    def reset(self) -> None:
        self._authorized = False
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
                    self._proc.stdin.flush()
            except OSError:
                pass
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except Exception:
                pass
            self._proc = None


class MouseDriver(QObject):
    """Cross-platform Air Mouse OS pointer dispatcher (Windows SendInput / Wayland Portal / XTest / HUD)."""

    backend_changed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._win = WindowsMouseBackend()
        self._xtest = XTestMouseBackend()
        self._portal = PortalMouseBackend(self)
        self._portal.authorization_changed.connect(lambda _ok, msg: self.backend_changed.emit(msg))

    @staticmethod
    def primary_screen_size() -> tuple[int, int]:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.geometry()
            return max(320, geo.width()), max(240, geo.height())
        return 1920, 1080

    def capabilities(self) -> MouseCapabilities:
        if self._win.is_available():
            return MouseCapabilities("Windows SendInput", True, "Windows OS Drag & Drop Active")
        if self._portal.is_authorized():
            return MouseCapabilities("Wayland Portal", True, "GNOME RemoteDesktop Active (Drag & Drop Ready)")
        if self._xtest.is_available():
            session = os.environ.get("XDG_SESSION_TYPE", "").lower()
            note = (
                "XWayland/X11 Active (Click 'GRANT WAYLAND' to drag files in GNOME Files/Settings)"
                if session == "wayland"
                else "X11 Drag & Drop Active"
            )
            return MouseCapabilities("XTest", True, note)
        return MouseCapabilities("HUD Reticle", False, "In-Window JARVIS Pointer Active")

    def authorize_wayland_portal(self) -> tuple[bool, str]:
        return self._portal.request_authorization()

    def move_normalized(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        w, h = self.primary_screen_size()
        px = max(0, min(w - 1, int(norm_x * w)))
        py = max(0, min(h - 1, int(norm_y * h)))
        if self._win.is_available():
            self._win.move_absolute(norm_x, norm_y)
        elif self._portal.is_authorized():
            self._portal.move_normalized(norm_x, norm_y)
        elif self._xtest.is_available():
            self._xtest.move_absolute(px, py)
        return px, py

    def set_left_button(self, pressed: bool) -> None:
        if self._win.is_available():
            self._win.button(1, pressed)
        elif self._portal.is_authorized():
            self._portal.button(1, pressed)
        elif self._xtest.is_available():
            self._xtest.button(1, pressed)

    def right_click(self) -> None:
        if self._win.is_available():
            self._win.button(3, True)
            self._win.button(3, False)
        elif self._portal.is_authorized():
            self._portal.button(3, True)
            self._portal.button(3, False)
        elif self._xtest.is_available():
            self._xtest.button(3, True)
            self._xtest.button(3, False)

    def scroll(self, steps: int) -> None:
        if self._win.is_available():
            self._win.scroll(steps)
        elif self._portal.is_authorized():
            self._portal.scroll(steps)
        elif self._xtest.is_available():
            self._xtest.scroll(steps)

    def shutdown(self) -> None:
        self._portal.reset()
        self._xtest.close()
