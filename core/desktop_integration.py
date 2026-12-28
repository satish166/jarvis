"""Cross-platform desktop startup, global Ctrl+J registration, and IPC helpers (Linux & Windows)."""

from __future__ import annotations

import ast
import logging
import os
import platform
import shutil
import subprocess
from pathlib import Path

from config.settings import BASE_DIR

logger = logging.getLogger("jarvis.desktop")

IS_WINDOWS = platform.system() == "Windows"
DESKTOP_FILE_NAME = "jarvis-assistant.desktop"
WINDOWS_STARTUP_BAT = "JARVIS_AI_Startup.bat"
GNOME_MEDIA_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
GNOME_CUSTOM_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"


def python_executable() -> Path:
    if IS_WINDOWS:
        win_pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
        win_py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
        if win_pyw.exists():
            return win_pyw
        if win_py.exists():
            return win_py
        return Path("python")
    venv_py = BASE_DIR / ".venv" / "bin" / "python"
    return venv_py if venv_py.exists() else Path("python3")


def desktop_exec_command(toggle: bool = False) -> str:
    py = python_executable()
    main_py = BASE_DIR / "main.py"
    flag = " --toggle" if toggle else ""
    return f'"{py}" "{main_py}"{flag}'


def desktop_entry_content(toggle: bool = False) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=JARVIS AI Assistant\n"
        "Comment=Personal AI Command Center & Voice Assistant\n"
        f"Exec={desktop_exec_command(toggle=toggle)}\n"
        f"Path={BASE_DIR}\n"
        "Terminal=false\n"
        "Categories=Utility;ArtificialIntelligence;\n"
        "StartupNotify=true\n"
    )


def install_application_launcher() -> Path:
    """Install Linux .desktop entry or return Windows launcher script path."""
    if IS_WINDOWS:
        launcher = BASE_DIR / "Launch_JARVIS.bat"
        launcher.write_text(f'@echo off\ncd /d "{BASE_DIR}"\nstart "" {desktop_exec_command(toggle=False)}\n', encoding="utf-8")
        return launcher
    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    target = apps_dir / DESKTOP_FILE_NAME
    target.write_text(desktop_entry_content(toggle=False), encoding="utf-8")
    return target


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    """Enable/disable login autostart across Windows Startup folder and Linux XDG autostart."""
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        startup_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        target = startup_dir / WINDOWS_STARTUP_BAT
        try:
            if enabled:
                startup_dir.mkdir(parents=True, exist_ok=True)
                target.write_text(f'@echo off\ncd /d "{BASE_DIR}"\nstart "" {desktop_exec_command(toggle=False)}\n', encoding="utf-8")
                return True, f"Windows Autostart enabled ({target})"
            if target.exists():
                target.unlink()
            return True, "Windows Autostart disabled"
        except OSError as exc:
            return False, f"Windows Autostart update failed: {exc}"

    autostart_dir = Path.home() / ".config" / "autostart"
    target = autostart_dir / DESKTOP_FILE_NAME
    try:
        if enabled:
            autostart_dir.mkdir(parents=True, exist_ok=True)
            target.write_text(desktop_entry_content(toggle=False), encoding="utf-8")
            logger.info("Enabled JARVIS desktop autostart: %s", target)
            return True, f"Autostart enabled ({target})"
        if target.exists():
            target.unlink()
            logger.info("Removed JARVIS desktop autostart: %s", target)
        return True, "Autostart disabled"
    except OSError as exc:
        return False, f"Autostart update failed: {exc}"


def register_gnome_global_shortcut(binding: str = "<Primary>j") -> tuple[bool, str]:
    """Register global Ctrl+J on GNOME Wayland/X11; on Windows Ctrl+J registers via Win32 hotkey in main.py."""
    if IS_WINDOWS:
        return True, "Windows native Ctrl+J global hotkey activates while JARVIS is running"

    gsettings = shutil.which("gsettings")
    if not gsettings:
        return False, "gsettings not available (non-GNOME desktop)"

    try:
        res = subprocess.run(
            [gsettings, "get", GNOME_MEDIA_SCHEMA, "custom-keybindings"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode != 0:
            return False, "GNOME media-keys schema unavailable"

        raw = res.stdout.strip()
        if raw.startswith("@as "):
            raw = raw[4:].strip()
        existing: list[str] = list(ast.literal_eval(raw)) if raw and raw != "[]" else []

        target_slot: str | None = None
        for slot in existing:
            name_res = subprocess.run(
                [gsettings, "get", f"{GNOME_MEDIA_SCHEMA}.custom-keybinding:{slot}", "name"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if "JARVIS" in name_res.stdout:
                target_slot = slot
                break

        if target_slot is None:
            idx = 0
            while f"{GNOME_CUSTOM_BASE}/custom{idx}/" in existing:
                idx += 1
            target_slot = f"{GNOME_CUSTOM_BASE}/custom{idx}/"
            existing.append(target_slot)
            subprocess.run(
                [gsettings, "set", GNOME_MEDIA_SCHEMA, "custom-keybindings", str(existing)],
                check=True,
                timeout=2.0,
            )

        schema_path = f"{GNOME_MEDIA_SCHEMA}.custom-keybinding:{target_slot}"
        cmd = f"{python_executable()} {BASE_DIR / 'main.py'} --toggle"
        subprocess.run([gsettings, "set", schema_path, "name", "JARVIS Command Center"], check=True, timeout=2.0)
        subprocess.run([gsettings, "set", schema_path, "command", cmd], check=True, timeout=2.0)
        subprocess.run([gsettings, "set", schema_path, "binding", binding], check=True, timeout=2.0)
        logger.info("Registered GNOME global shortcut %s -> %s", binding, cmd)
        return True, f"Global shortcut Ctrl+J registered ({target_slot})"
    except (OSError, subprocess.SubprocessError, ValueError, SyntaxError) as exc:
        logger.warning("Could not register GNOME shortcut: %s", exc)
        return False, f"Shortcut registration failed: {exc}"
