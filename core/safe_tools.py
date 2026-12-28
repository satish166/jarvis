"""Typed, allowlisted LangChain system tools for natural-language AI Brain execution."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.tools import BaseTool, tool

from automation.app_control import close_application, open_application, open_settings_panel
from automation.browser_control import open_website, search_web
from automation.media_control import adjust_volume, control_media
from automation.system_control import (
    copy_user_path,
    create_user_folder,
    list_top_processes,
    list_user_folder,
    move_user_path,
    open_folder,
    take_screenshot,
)


def build_safe_tools(
    ui_action_sink: list[tuple[str, dict[str, Any]]] | None = None,
    confirmation_setter: Callable[[str, str], str] | None = None,
) -> list[BaseTool]:
    """Build safe predefined OS/file/UI tools bound to Gemini/Ollama (zero raw shell execution)."""

    @tool
    def open_application_tool(app_name: str) -> str:
        """Open a desktop application (e.g., chrome, firefox, vscode, terminal, files, calculator, notepad)."""
        _ok, msg = open_application(app_name)
        return msg

    @tool
    def close_application_tool(app_name: str) -> str:
        """Close an allowlisted running application cleanly (e.g., chrome, firefox, vscode, calculator)."""
        _ok, msg = close_application(app_name)
        return msg

    @tool
    def open_settings_panel_tool(section: str = "") -> str:
        """Open OS System Settings or a specific section: mouse, touchpad, wifi, bluetooth, sound, display, power, keyboard, printers, privacy, appearance, about."""
        _ok, msg = open_settings_panel(section)
        return msg

    @tool
    def open_website_tool(target: str) -> str:
        """Open a known website or valid http(s) URL in the default browser (e.g., youtube, github, google, https://example.com)."""
        _ok, msg = open_website(target)
        return msg

    @tool
    def search_web_tool(query: str, site: str = "google") -> str:
        """Search Google or YouTube for a query in the browser."""
        _ok, msg = search_web(query, site=site)
        return msg

    @tool
    def open_folder_tool(folder: str = "desktop") -> str:
        """Open a user folder in Explorer/Files (desktop, downloads, documents, pictures, home, music, videos, or subfolder path)."""
        _ok, msg = open_folder(folder)
        return msg

    @tool
    def list_folder_tool(folder: str = "desktop") -> str:
        """List files and subfolders inside a user folder (desktop, downloads, documents, home, etc.)."""
        _ok, msg = list_user_folder(folder)
        return msg

    @tool
    def create_folder_tool(folder_name: str, parent_folder: str = "desktop") -> str:
        """Create a new folder inside a user home directory (e.g., parent_folder='desktop' or 'downloads')."""
        _ok, msg = create_user_folder(folder_name, parent_folder=parent_folder)
        return msg

    @tool
    def move_file_or_folder_tool(item_name: str, source_folder: str, destination_folder: str) -> str:
        """Safely move a file or folder between user home locations (e.g., move 'notes.pdf' from 'downloads' to 'desktop')."""
        _ok, msg = move_user_path(item_name, source_folder, destination_folder)
        return msg

    @tool
    def copy_file_or_folder_tool(item_name: str, source_folder: str, destination_folder: str) -> str:
        """Safely copy a file or folder between user home locations."""
        _ok, msg = copy_user_path(item_name, source_folder, destination_folder)
        return msg

    @tool
    def adjust_volume_tool(action: str, step_percent: int = 10) -> str:
        """Control system audio volume: action must be one of up, down, mute, unmute, toggle_mute."""
        _ok, msg = adjust_volume(action, step_percent=step_percent)
        return msg

    @tool
    def control_media_tool(action: str) -> str:
        """Control media playback: play_pause, play, pause, next, previous, stop."""
        _ok, msg = control_media(action)
        return msg

    @tool
    def take_screenshot_tool() -> str:
        """Take a desktop screenshot immediately and save it to Pictures/JARVIS_Screenshots."""
        _ok, msg, _p = take_screenshot()
        return msg

    @tool
    def get_running_processes_tool(limit: int = 8) -> str:
        """Inspect top running processes by memory/CPU usage."""
        procs = list_top_processes(limit)
        return "\n".join(f"{p['name']} (PID {p['pid']}): {p['mem']:.1f}% RAM" for p in procs)

    @tool
    def switch_hud_mode_tool(mode: str) -> str:
        """Switch JARVIS HUD visual/vision mode: combat_red, cyan, electric_blue, emerald, vision, air_mouse_on, air_mouse_off, custom_commands."""
        clean = mode.strip().lower()
        if ui_action_sink is not None:
            if clean in ("combat_red", "cyan", "electric_blue", "emerald"):
                ui_action_sink.append(("set_theme", {"accent": clean}))
            elif clean == "vision":
                ui_action_sink.append(("open_vision", {"enable_camera": True}))
            elif clean == "air_mouse_on":
                ui_action_sink.append(("set_air_mouse", {"enabled": True}))
            elif clean == "air_mouse_off":
                ui_action_sink.append(("set_air_mouse", {"enabled": False}))
            elif clean == "custom_commands":
                ui_action_sink.append(("open_custom_commands", {}))
        return f"HUD mode transition queued: {clean}."

    @tool
    def request_power_confirmation_tool(action: str) -> str:
        """Request user confirmation before shutdown or restart (never executes without explicit confirmation)."""
        act = action.strip().lower()
        if confirmation_setter is not None and act in ("shutdown", "restart"):
            return confirmation_setter(act, f"system {act}")
        return f"Confirmation required before executing {act}. Ask the user to confirm or cancel."

    return [
        open_application_tool,
        close_application_tool,
        open_settings_panel_tool,
        open_website_tool,
        search_web_tool,
        open_folder_tool,
        list_folder_tool,
        create_folder_tool,
        move_file_or_folder_tool,
        copy_file_or_folder_tool,
        adjust_volume_tool,
        control_media_tool,
        take_screenshot_tool,
        get_running_processes_tool,
        switch_hud_mode_tool,
        request_power_confirmation_tool,
    ]
