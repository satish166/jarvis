"""Cross-platform safe system actions: screenshots, $HOME files/folders, processes, & power."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import psutil

logger = logging.getLogger("jarvis.automation.system")

IS_WINDOWS = platform.system() == "Windows"

ALLOWLISTED_FOLDERS: dict[str, Path] = {
    "home": Path.home(),
    "desktop": Path.home() / "Desktop",
    "downloads": Path.home() / "Downloads",
    "download": Path.home() / "Downloads",
    "documents": Path.home() / "Documents",
    "document": Path.home() / "Documents",
    "pictures": Path.home() / "Pictures",
    "music": Path.home() / "Music",
    "videos": Path.home() / "Videos",
    "jarvis": Path(__file__).resolve().parent.parent,
    "screenshots": Path.home() / "Pictures" / "JARVIS_Screenshots",
}


def resolve_safe_user_path(raw_path: str) -> Path | None:
    """Resolve a relative, folder-alias, or ~/ path strictly inside $HOME."""
    cleaned = raw_path.strip().strip("\"'")
    if not cleaned:
        return None
    low = cleaned.lower()
    if low in ALLOWLISTED_FOLDERS:
        return ALLOWLISTED_FOLDERS[low].resolve()

    # Support shortcuts like "downloads/report.pdf" or "desktop/myfolder"
    parts = cleaned.replace("\\", "/").split("/", 1)
    head = parts[0].lower()
    if head in ALLOWLISTED_FOLDERS:
        candidate = ALLOWLISTED_FOLDERS[head] / parts[1] if len(parts) > 1 else ALLOWLISTED_FOLDERS[head]
    else:
        expanded = Path(cleaned).expanduser()
        candidate = expanded if expanded.is_absolute() else (Path.home() / expanded)

    try:
        resolved = candidate.resolve()
    except OSError:
        return None

    home_root = Path.home().resolve()
    if resolved != home_root and not resolved.is_relative_to(home_root):
        return None
    return resolved


def take_screenshot() -> tuple[bool, str, Path | None]:
    """Capture desktop screenshot using GNOME Wayland D-Bus, QScreen (Windows/X11), or import."""
    out_dir = Path.home() / "Pictures" / "JARVIS_Screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"jarvis_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"

    if not IS_WINDOWS:
        gdbus = shutil.which("gdbus")
        if gdbus:
            res = subprocess.run(
                [
                    gdbus,
                    "call",
                    "--session",
                    "--dest",
                    "org.gnome.Shell.Screenshot",
                    "--object-path",
                    "/org/gnome/Shell/Screenshot",
                    "--method",
                    "org.gnome.Shell.Screenshot.Screenshot",
                    "false",
                    "false",
                    str(target),
                ],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            if res.returncode == 0 and target.exists() and target.stat().st_size > 0:
                logger.info("Screenshot saved via GNOME Shell DBus: %s", target)
                return True, f"Screenshot saved to {target}", target

    try:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            pix = screen.grabWindow(0)
            if not pix.isNull() and pix.save(str(target), "PNG") and target.exists() and target.stat().st_size > 0:
                logger.info("Screenshot saved via QScreen: %s", target)
                return True, f"Screenshot saved to {target}", target
    except Exception:
        pass

    if not IS_WINDOWS:
        imp = shutil.which("import")
        if imp:
            res = subprocess.run([imp, "-window", "root", str(target)], capture_output=True, timeout=5.0, check=False)
            if res.returncode == 0 and target.exists() and target.stat().st_size > 0:
                return True, f"Screenshot saved to {target}", target

    return False, "Screenshot capture is restricted or unavailable on this session.", None


def open_folder(folder_key_or_path: str) -> tuple[bool, str]:
    """Open an allowlisted or $HOME folder safely via Explorer (Windows) or xdg-open (Linux)."""
    resolved = resolve_safe_user_path(folder_key_or_path)
    if resolved is None:
        return False, f"Blocked folder outside your home directory: '{folder_key_or_path}'."
    resolved.mkdir(parents=True, exist_ok=True)
    try:
        if IS_WINDOWS:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return True, f"Opened folder {resolved}."
        opener = shutil.which("xdg-open")
        if not opener:
            return False, "xdg-open is unavailable."
        subprocess.Popen([opener, str(resolved)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True, f"Opened folder {resolved}."
    except OSError as exc:
        return False, f"Failed to open folder: {exc}"


def list_user_folder(folder_key_or_path: str = "desktop") -> tuple[bool, str]:
    """List files and folders inside a safe user directory."""
    resolved = resolve_safe_user_path(folder_key_or_path)
    if resolved is None:
        return False, f"Blocked path outside home directory: '{folder_key_or_path}'."
    if not resolved.exists() or not resolved.is_dir():
        return False, f"Folder not found: {resolved}"

    entries = sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    if not entries:
        return True, f"Folder {resolved.name} is empty."
    lines = [f"{'[DIR] ' if p.is_dir() else '[FILE]'} {p.name}" for p in entries[:25]]
    extra = f"\n... and {len(entries) - 25} more" if len(entries) > 25 else ""
    return True, f"Contents of {resolved}:\n" + "\n".join(lines) + extra


def create_user_folder(folder_name: str, parent_folder: str = "desktop") -> tuple[bool, str]:
    """Create a folder inside an allowlisted user directory."""
    parent = resolve_safe_user_path(parent_folder)
    if parent is None:
        return False, f"Blocked parent folder outside home directory: '{parent_folder}'."
    clean_name = Path(folder_name.strip()).name
    if not clean_name or clean_name in (".", ".."):
        return False, "Invalid folder name."
    target = (parent / clean_name).resolve()
    if not target.is_relative_to(Path.home().resolve()):
        return False, "Blocked target outside home directory."
    target.mkdir(parents=True, exist_ok=True)
    return True, f"Created folder: {target}"


def move_user_path(item_name: str, src_folder: str, dst_folder: str) -> tuple[bool, str]:
    """Safely move a file or folder between user home locations (non-destructive)."""
    src_base = resolve_safe_user_path(src_folder)
    dst_dir = resolve_safe_user_path(dst_folder)
    if src_base is None or dst_dir is None:
        return False, "Blocked file move outside your user home directory."

    # Support either item_name="foo.txt" in src_folder or direct relative path in item_name
    clean_item = item_name.strip().strip("\"'")
    src_path = (src_base / clean_item).resolve() if src_base.is_dir() else src_base
    if not src_path.exists():
        # Try case-insensitive match inside src_base
        if src_base.is_dir():
            matched = next((p for p in src_base.iterdir() if p.name.lower() == clean_item.lower()), None)
            if matched is not None:
                src_path = matched.resolve()
    if not src_path.exists():
        return False, f"Could not find '{clean_item}' inside {src_base}."

    home_root = Path.home().resolve()
    if not src_path.is_relative_to(home_root):
        return False, "Source path outside home directory is blocked."

    dst_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dst_dir / src_path.name).resolve()
    if dest_path.exists():
        return False, f"Target already contains '{src_path.name}' in {dst_dir}."
    try:
        shutil.move(str(src_path), str(dest_path))
        logger.info("Moved %s -> %s", src_path, dest_path)
        return True, f"Moved '{src_path.name}' from {src_base.name} to {dst_dir}."
    except OSError as exc:
        return False, f"Move failed: {exc}"


def copy_user_path(item_name: str, src_folder: str, dst_folder: str) -> tuple[bool, str]:
    """Safely copy a file or folder inside the user home directory."""
    src_base = resolve_safe_user_path(src_folder)
    dst_dir = resolve_safe_user_path(dst_folder)
    if src_base is None or dst_dir is None:
        return False, "Blocked file copy outside your user home directory."

    clean_item = item_name.strip().strip("\"'")
    src_path = (src_base / clean_item).resolve()
    if not src_path.exists() and src_base.is_dir():
        matched = next((p for p in src_base.iterdir() if p.name.lower() == clean_item.lower()), None)
        if matched is not None:
            src_path = matched.resolve()
    if not src_path.exists():
        return False, f"Could not find '{clean_item}' inside {src_base}."

    dst_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dst_dir / src_path.name).resolve()
    if dest_path.exists():
        return False, f"Target already contains '{src_path.name}' in {dst_dir}."
    try:
        if src_path.is_dir():
            shutil.copytree(src_path, dest_path)
        else:
            shutil.copy2(src_path, dest_path)
        return True, f"Copied '{src_path.name}' to {dst_dir}."
    except OSError as exc:
        return False, f"Copy failed: {exc}"


def list_top_processes(limit: int = 8) -> list[dict[str, object]]:
    """Return top running processes sorted by memory footprint."""
    rows: list[dict[str, object]] = []
    for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = proc.info
            rows.append(
                {
                    "pid": int(info["pid"]),
                    "name": str(info.get("name") or "unknown"),
                    "cpu": float(info.get("cpu_percent") or 0.0),
                    "mem": float(info.get("memory_percent") or 0.0),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    rows.sort(key=lambda r: (float(r["mem"]), float(r["cpu"])), reverse=True)
    return rows[: max(1, min(25, limit))]


def execute_confirmed_power_action(action: str) -> tuple[bool, str]:
    """Execute shutdown or restart ONLY after explicit user confirmation."""
    act = action.strip().lower()
    if act not in ("shutdown", "restart"):
        return False, f"Unknown power action: {action}"

    if IS_WINDOWS:
        flag = "/s" if act == "shutdown" else "/r"
        try:
            subprocess.Popen(["shutdown", flag, "/t", "3"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, f"Initiated Windows {act} in 3 seconds."
        except OSError as exc:
            return False, f"Failed to initiate {act}: {exc}"

    systemctl = shutil.which("systemctl")
    if not systemctl:
        return False, "systemctl is unavailable."
    cmd = [systemctl, "poweroff" if act == "shutdown" else "reboot"]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True, f"Initiated system {act}."
    except OSError as exc:
        return False, f"Failed to initiate {act}: {exc}"
