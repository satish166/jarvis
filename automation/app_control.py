"""Cross-platform safe application & system-settings launcher (Ubuntu Linux & Windows)."""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger("jarvis.automation.app")

IS_WINDOWS = platform.system() == "Windows"

# Safe allowlist mapping friendly app names -> Linux executables & process names
APP_ALLOWLIST: dict[str, tuple[list[str], str]] = {
    "chrome": (["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"], "chrome"),
    "google chrome": (["google-chrome", "google-chrome-stable"], "chrome"),
    "browser": (["google-chrome", "firefox", "chromium"], "chrome"),
    "firefox": (["firefox"], "firefox"),
    "vscode": (["code"], "code"),
    "vs code": (["code"], "code"),
    "code": (["code"], "code"),
    "terminal": (["gnome-terminal", "x-terminal-emulator", "kitty", "alacritty"], "gnome-terminal"),
    "files": (["nautilus", "nemo", "thunar", "dolphin"], "nautilus"),
    "file manager": (["nautilus", "nemo", "thunar", "dolphin"], "nautilus"),
    "calculator": (["gnome-calculator", "galculator", "kcalc"], "gnome-calculator"),
    "settings": (["gnome-control-center"], "gnome-control-center"),
    "system monitor": (["gnome-system-monitor"], "gnome-system-monitor"),
    "text editor": (["gnome-text-editor", "gedit", "kate"], "gnome-text-editor"),
}

WINDOWS_APP_ALLOWLIST: dict[str, tuple[list[str], str]] = {
    "chrome": ([r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome.exe"], "chrome.exe"),
    "google chrome": ([r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome.exe"], "chrome.exe"),
    "edge": (["msedge.exe"], "msedge.exe"),
    "browser": (["chrome.exe", "msedge.exe", "firefox.exe"], "chrome.exe"),
    "firefox": (["firefox.exe"], "firefox.exe"),
    "vscode": (["code.cmd", "code.exe", "code"], "Code.exe"),
    "vs code": (["code.cmd", "code.exe", "code"], "Code.exe"),
    "code": (["code.cmd", "code.exe", "code"], "Code.exe"),
    "terminal": (["wt.exe", "powershell.exe", "cmd.exe"], "WindowsTerminal.exe"),
    "powershell": (["powershell.exe"], "powershell.exe"),
    "cmd": (["cmd.exe"], "cmd.exe"),
    "files": (["explorer.exe"], "explorer.exe"),
    "file explorer": (["explorer.exe"], "explorer.exe"),
    "file manager": (["explorer.exe"], "explorer.exe"),
    "explorer": (["explorer.exe"], "explorer.exe"),
    "calculator": (["calc.exe"], "CalculatorApp.exe"),
    "notepad": (["notepad.exe"], "notepad.exe"),
    "paint": (["mspaint.exe"], "mspaint.exe"),
    "task manager": (["taskmgr.exe"], "Taskmgr.exe"),
    "control panel": (["control.exe"], "control.exe"),
}

# Settings panel mappings -> (gnome-control-center panel, Windows ms-settings URI)
SETTINGS_PANEL_MAP: dict[str, tuple[str, str]] = {
    "": ("", "ms-settings:"),
    "main": ("", "ms-settings:"),
    "system": ("", "ms-settings:system"),
    "mouse": ("mouse", "ms-settings:mousetouchpad"),
    "touchpad": ("mouse", "ms-settings:devices-touchpad"),
    "mouse & touchpad": ("mouse", "ms-settings:mousetouchpad"),
    "wifi": ("wifi", "ms-settings:network-wifi"),
    "wi-fi": ("wifi", "ms-settings:network-wifi"),
    "network": ("network", "ms-settings:network"),
    "bluetooth": ("bluetooth", "ms-settings:bluetooth"),
    "sound": ("sound", "ms-settings:sound"),
    "audio": ("sound", "ms-settings:sound"),
    "volume": ("sound", "ms-settings:sound"),
    "display": ("display", "ms-settings:display"),
    "screen": ("display", "ms-settings:display"),
    "power": ("power", "ms-settings:powersleep"),
    "battery": ("power", "ms-settings:batterysaver"),
    "keyboard": ("keyboard", "ms-settings:keyboard"),
    "printers": ("printers", "ms-settings:printers"),
    "appearance": ("background", "ms-settings:personalization"),
    "wallpaper": ("background", "ms-settings:personalization-background"),
    "notifications": ("notifications", "ms-settings:notifications"),
    "privacy": ("privacy", "ms-settings:privacy"),
    "apps": ("applications", "ms-settings:appsfeatures"),
    "users": ("users", "ms-settings:accounts"),
    "about": ("info-overview", "ms-settings:about"),
}


def resolve_app_binary(app_name: str) -> tuple[str, str | None, str]:
    """Return (canonical_name, executable_path, proc_name) for an allowlisted app."""
    key = app_name.strip().lower()
    table = WINDOWS_APP_ALLOWLIST if IS_WINDOWS else APP_ALLOWLIST
    entry = table.get(key)
    if entry is None:
        return key, None, ""
    candidates, proc_name = entry
    for cmd in candidates:
        p = Path(cmd)
        if p.is_absolute() and p.exists():
            return key, str(p), proc_name
        found = shutil.which(cmd)
        if found:
            return key, found, proc_name
    return key, None, proc_name


def _discover_linux_desktop_app(app_name: str) -> tuple[str, str] | None:
    """Safely find an installed .desktop application ID on Linux (zero shell execution)."""
    needle = re.sub(r"[^a-z0-9]+", " ", app_name.lower()).strip()
    if not needle or len(needle) < 2:
        return None
    dirs = [Path("/usr/share/applications"), Path.home() / ".local" / "share" / "applications"]
    for d in dirs:
        if not d.exists():
            continue
        for desktop_file in sorted(d.glob("*.desktop")):
            stem_norm = re.sub(r"[^a-z0-9]+", " ", desktop_file.stem.lower()).strip()
            if needle == stem_norm or needle in stem_norm.split():
                return desktop_file.stem, str(desktop_file)
            try:
                content = desktop_file.read_text(encoding="utf-8", errors="ignore")[:1800]
                m = re.search(r"^Name=(.+)$", content, flags=re.MULTILINE)
                if m:
                    disp = re.sub(r"[^a-z0-9]+", " ", m.group(1).lower()).strip()
                    if needle == disp or disp.startswith(f"{needle} "):
                        return desktop_file.stem, str(desktop_file)
            except OSError:
                continue
    return None


def open_settings_panel(section: str = "") -> tuple[bool, str]:
    """Open OS System Settings (or a specific section like mouse, wifi, bluetooth, sound, display)."""
    norm = re.sub(r"\s+(?:settings|setting|ki|ka|ke|panel)$", "", section.strip().lower()).strip()
    if norm in ("settings", "system settings"):
        norm = ""

    pair = SETTINGS_PANEL_MAP.get(norm)
    if pair is None:
        # Fuzzy match section keyword
        for key, val in SETTINGS_PANEL_MAP.items():
            if key and key in norm:
                pair = val
                norm = key
                break
    if pair is None:
        pair = ("", "ms-settings:")
        label = "System Settings"
    else:
        label = f"{norm.title()} Settings" if norm else "System Settings"

    linux_panel, win_uri = pair
    if IS_WINDOWS:
        try:
            os.startfile(win_uri)  # type: ignore[attr-defined]
            logger.info("Opened Windows Settings (%s -> %s)", label, win_uri)
            return True, f"Opened {label}."
        except OSError as exc:
            return False, f"Could not open {label}: {exc}"

    gcc = shutil.which("gnome-control-center")
    if gcc:
        cmd = [gcc, linux_panel] if linux_panel else [gcc]
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            logger.info("Opened GNOME Settings panel: %s", cmd)
            return True, f"Opened {label}."
        except OSError as exc:
            return False, f"Could not open {label}: {exc}"

    return False, "System Settings utility (gnome-control-center) is not installed."


def open_application(app_name: str) -> tuple[bool, str]:
    """Launch an allowlisted or installed desktop application without shell injection."""
    clean = app_name.strip().lower()
    if clean == "settings" or clean.endswith(" settings") or clean.endswith(" setting"):
        return open_settings_panel(clean)

    canonical, exe_path, _proc = resolve_app_binary(clean)
    table = WINDOWS_APP_ALLOWLIST if IS_WINDOWS else APP_ALLOWLIST
    if canonical in table:
        if exe_path is None:
            return False, f"Application '{canonical}' is not installed on this system."
        try:
            subprocess.Popen(
                [exe_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=not IS_WINDOWS,
            )
            logger.info("Launched allowlisted app: %s (%s)", canonical, exe_path)
            return True, f"Opened {canonical.title()}."
        except OSError as exc:
            logger.error("Failed to launch %s: %s", canonical, exc)
            return False, f"Could not open {canonical}: {exc}"

    # Fallback: installed Linux .desktop app launcher via gio/gtk-launch
    if not IS_WINDOWS:
        match = _discover_linux_desktop_app(clean)
        if match is not None:
            desktop_id, desktop_path = match
            gio = shutil.which("gio")
            gtk_launch = shutil.which("gtk-launch")
            cmd = [gio, "launch", desktop_path] if gio else ([gtk_launch, desktop_id] if gtk_launch else None)
            if cmd:
                try:
                    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                    logger.info("Launched installed desktop app: %s (%s)", desktop_id, cmd[0])
                    return True, f"Opened {app_name.strip().title()}."
                except OSError as exc:
                    return False, f"Could not open {app_name}: {exc}"

    return False, f"Application '{app_name}' is not in the safe allowlist or installed desktop menu."


def close_application(app_name: str) -> tuple[bool, str]:
    """Gracefully terminate an allowlisted desktop application without shell injection."""
    canonical, _exe_path, proc_name = resolve_app_binary(app_name)
    table = WINDOWS_APP_ALLOWLIST if IS_WINDOWS else APP_ALLOWLIST
    if canonical not in table or not proc_name:
        return False, f"Closing '{app_name}' is not permitted outside the safe allowlist."

    try:
        cmd = ["taskkill", "/IM", proc_name, "/F"] if IS_WINDOWS else ["pkill", "-x", proc_name]
        completed = subprocess.run(cmd, capture_output=True, text=True, timeout=3.0, check=False)
        if completed.returncode == 0:
            logger.info("Closed allowlisted process: %s", proc_name)
            return True, f"Closed {canonical.title()}."
        return False, f"{canonical.title()} does not appear to be running."
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Failed to close {canonical}: {exc}"
