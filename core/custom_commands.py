"""Persistent user-defined Custom Commands engine using safe allowlisted action types."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from automation.app_control import open_application
from automation.browser_control import open_website
from automation.system_control import ALLOWLISTED_FOLDERS, open_folder
from config import settings as settings_mod

logger = logging.getLogger("jarvis.custom_commands")

VALID_ACTION_TYPES: tuple[str, ...] = (
    "reply",
    "ai_prompt",
    "website",
    "app",
    "folder",
    "hud_command",
)

ACTION_TYPE_LABELS: dict[str, str] = {
    "reply": "Speak / Reply Text",
    "ai_prompt": "Run AI Prompt",
    "website": "Open Website URL",
    "app": "Open Application",
    "folder": "Open Folder",
    "hud_command": "Execute JARVIS Command",
}


@dataclass
class CustomCommand:
    """User-configured custom voice/text trigger mapped to a safe JARVIS action."""

    id: str
    trigger: str
    action_type: str
    value: str
    enabled: bool = True

    def normalized_trigger(self) -> str:
        return normalize_trigger(self.trigger)


def normalize_trigger(text: str) -> str:
    """Normalize command text and strip punctuation/wake-word prefixes."""
    cleaned = re.sub(r"[?!.,]+$", "", text.strip().lower()).strip()
    cleaned = re.sub(r"^(?:hey\s+jarvis|suno\s+jarvis|jarvis\s+suno|ok\s+jarvis|jarvis)[,\s:]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def open_user_home_folder(folder_value: str) -> tuple[bool, str]:
    """Safely open either an allowlisted folder name or a subdirectory within $HOME."""
    raw = folder_value.strip()
    if raw.lower() in ALLOWLISTED_FOLDERS:
        return open_folder(raw.lower())

    expanded = Path(raw).expanduser()
    if not expanded.is_absolute():
        expanded = Path.home() / expanded
    resolved = expanded.resolve()
    home_root = Path.home().resolve()

    if resolved != home_root and not resolved.is_relative_to(home_root):
        return False, f"Blocked folder outside home directory: {folder_value}"
    if not resolved.exists() or not resolved.is_dir():
        return False, f"Folder does not exist: {resolved}"

    opener = shutil.which("xdg-open")
    if not opener:
        return False, "xdg-open is unavailable."
    try:
        subprocess.Popen([opener, str(resolved)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True, f"Opened folder {resolved}."
    except OSError as exc:
        return False, f"Could not open folder: {exc}"


class CustomCommandStore:
    """Loads, persists, edits, and matches user-defined CustomCommand rules."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._commands: list[CustomCommand] = []
        self.load()

    @property
    def storage_path(self) -> Path:
        return self._path or settings_mod.CUSTOM_COMMANDS_PATH

    def list_all(self) -> list[CustomCommand]:
        return list(self._commands)

    def load(self) -> list[CustomCommand]:
        path = self.storage_path
        if not path.exists():
            self._commands = []
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else raw.get("commands", [])
            loaded: list[CustomCommand] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                action_type = str(item.get("action_type", "")).strip()
                trigger = str(item.get("trigger", "")).strip()
                value = str(item.get("value", "")).strip()
                if action_type in VALID_ACTION_TYPES and trigger and value:
                    loaded.append(
                        CustomCommand(
                            id=str(item.get("id") or uuid.uuid4().hex[:8]),
                            trigger=trigger,
                            action_type=action_type,
                            value=value,
                            enabled=bool(item.get("enabled", True)),
                        )
                    )
            self._commands = loaded
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to parse %s (%s); keeping empty custom command list.", path.name, exc)
            self._commands = []
        return list(self._commands)

    def save(self) -> None:
        path = self.storage_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        payload = {"commands": [asdict(cmd) for cmd in self._commands]}
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)

    def upsert(
        self,
        trigger: str,
        action_type: str,
        value: str,
        *,
        cmd_id: str | None = None,
        enabled: bool = True,
    ) -> CustomCommand:
        clean_trigger = trigger.strip()
        clean_value = value.strip()
        if not clean_trigger or not clean_value:
            raise ValueError("Trigger phrase and action target cannot be empty.")
        if action_type not in VALID_ACTION_TYPES:
            raise ValueError(f"Unsupported action type: {action_type}")

        norm = normalize_trigger(clean_trigger)
        existing = None
        if cmd_id:
            existing = next((c for c in self._commands if c.id == cmd_id), None)
        if existing is None:
            existing = next((c for c in self._commands if c.normalized_trigger() == norm), None)

        if existing is not None:
            existing.trigger = clean_trigger
            existing.action_type = action_type
            existing.value = clean_value
            existing.enabled = enabled
            saved = existing
        else:
            saved = CustomCommand(
                id=cmd_id or uuid.uuid4().hex[:8],
                trigger=clean_trigger,
                action_type=action_type,
                value=clean_value,
                enabled=enabled,
            )
            self._commands.append(saved)

        self.save()
        return saved

    def remove(self, cmd_id: str) -> bool:
        before = len(self._commands)
        self._commands = [c for c in self._commands if c.id != cmd_id]
        if len(self._commands) != before:
            self.save()
            return True
        return False

    def match(self, text: str) -> CustomCommand | None:
        norm = normalize_trigger(text)
        if not norm:
            return None
        enabled_cmds = [c for c in self._commands if c.enabled]
        for cmd in sorted(enabled_cmds, key=lambda c: len(c.normalized_trigger()), reverse=True):
            trig = cmd.normalized_trigger()
            if not trig:
                continue
            if norm == trig or norm.startswith(f"{trig} ") or norm.endswith(f" {trig}"):
                return cmd
        return None


def execute_safe_custom_action(cmd: CustomCommand) -> tuple[bool, str, str]:
    """Execute reply/website/app/folder safely; ai_prompt and hud_command return dispatch info."""
    if cmd.action_type == "reply":
        return True, cmd.value, ""
    if cmd.action_type == "website":
        ok, msg = open_website(cmd.value)
        return ok, msg, ""
    if cmd.action_type == "app":
        ok, msg = open_application(cmd.value)
        return ok, msg, ""
    if cmd.action_type == "folder":
        ok, msg = open_user_home_folder(cmd.value)
        return ok, msg, ""
    if cmd.action_type == "ai_prompt":
        return True, "", "ai_prompt"
    if cmd.action_type == "hud_command":
        return True, "", "hud_command"
    return False, f"Unsupported custom action '{cmd.action_type}'.", ""
