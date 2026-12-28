"""Cross-platform volume and media playback automation (Linux PipeWire/MPRIS & Windows Win32)."""

from __future__ import annotations

import ctypes
import logging
import platform
import shutil
import subprocess

logger = logging.getLogger("jarvis.automation.media")

IS_WINDOWS = platform.system() == "Windows"

_WIN_VK = {
    "up": 0xAF,          # VK_VOLUME_UP
    "down": 0xAE,        # VK_VOLUME_DOWN
    "mute": 0xAD,        # VK_VOLUME_MUTE
    "toggle_mute": 0xAD,
    "play_pause": 0xB3,  # VK_MEDIA_PLAY_PAUSE
    "play": 0xB3,
    "pause": 0xB3,
    "next": 0xB0,        # VK_MEDIA_NEXT_TRACK
    "previous": 0xB1,    # VK_MEDIA_PREV_TRACK
    "stop": 0xB2,        # VK_MEDIA_STOP
}


def _send_win_key(vk_code: int, repeat: int = 1) -> bool:
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        for _ in range(max(1, repeat)):
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, 2, 0)  # KEYEVENTF_KEYUP
        return True
    except Exception:
        return False


def adjust_volume(action: str, step_percent: int = 10) -> tuple[bool, str]:
    """Adjust or mute system audio volume on Linux (wpctl) or Windows (VK_VOLUME_*)."""
    act = action.strip().lower()
    step = max(2, min(30, int(step_percent)))

    if IS_WINDOWS:
        vk = _WIN_VK.get(act)
        if vk is None:
            return False, f"Unsupported volume action: {action}"
        taps = max(1, step // 2) if act in ("up", "down") else 1
        if _send_win_key(vk, repeat=taps):
            return True, f"Audio volume: {act}."
        return False, "Windows audio key dispatch failed."

    wpctl = shutil.which("wpctl")
    if not wpctl:
        return False, "wpctl (PipeWire CLI) is not available."

    if act == "up":
        args = [wpctl, "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{step}%+"]
    elif act == "down":
        args = [wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", f"{step}%-"]
    elif act == "mute":
        args = [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "1"]
    elif act == "unmute":
        args = [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]
    elif act == "toggle_mute":
        args = [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"]
    else:
        return False, f"Unsupported volume action: {action}"

    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=2.0, check=False)
        if res.returncode != 0:
            return False, f"Volume command failed: {res.stderr.strip() or 'unknown error'}"
        cur = subprocess.run(
            [wpctl, "get-volume", "@DEFAULT_AUDIO_SINK@"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        status = cur.stdout.strip() if cur.returncode == 0 else act
        logger.info("Volume adjusted (%s): %s", act, status)
        return True, f"Audio {status}."
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Volume control error: {exc}"


def _list_mpris_players() -> list[str]:
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return []
    try:
        out = subprocess.run(
            [
                gdbus,
                "call",
                "--session",
                "--dest",
                "org.freedesktop.DBus",
                "--object-path",
                "/org/freedesktop/DBus",
                "--method",
                "org.freedesktop.DBus.ListNames",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if out.returncode != 0:
            return []
        tokens = out.stdout.replace("'", " ").replace(",", " ").split()
        return [tok for tok in tokens if tok.startswith("org.mpris.MediaPlayer2.")]
    except (OSError, subprocess.SubprocessError):
        return []


def control_media(action: str) -> tuple[bool, str]:
    """Control active media playback across Linux MPRIS and Windows Media Keys."""
    act = action.strip().lower()
    method_map = {
        "play_pause": "PlayPause",
        "play": "Play",
        "pause": "Pause",
        "next": "Next",
        "previous": "Previous",
        "stop": "Stop",
    }
    method = method_map.get(act)
    if method is None:
        return False, f"Unsupported media action: {action}"

    if IS_WINDOWS:
        vk = _WIN_VK.get(act)
        if vk and _send_win_key(vk, 1):
            return True, f"Media: {act.replace('_', ' ')}."
        return False, "Windows media key dispatch failed."

    playerctl = shutil.which("playerctl")
    if playerctl:
        res = subprocess.run([playerctl, act.replace("_", "-")], capture_output=True, text=True, timeout=2.0, check=False)
        if res.returncode == 0:
            return True, f"Media: {act.replace('_', ' ')}."

    players = _list_mpris_players()
    gdbus = shutil.which("gdbus")
    if not players or not gdbus:
        return False, "No active MPRIS media player detected."

    for bus_name in players:
        res = subprocess.run(
            [
                gdbus,
                "call",
                "--session",
                "--dest",
                bus_name,
                "--object-path",
                "/org/mpris/MediaPlayer2",
                "--method",
                f"org.mpris.MediaPlayer2.Player.{method}",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode == 0:
            return True, f"Media: {act.replace('_', ' ')}."
    return False, "Media player did not accept command."
