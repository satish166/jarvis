"""Configuration, logging, and secure credential management for JARVIS."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from dotenv import dotenv_values, load_dotenv, set_key

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = DATA_DIR / "logs"
CONVERSATIONS_DIR = DATA_DIR / "conversations"
MODELS_DIR = DATA_DIR / "models"
PIPER_MODELS_DIR = MODELS_DIR / "piper"
KOKORO_MODELS_DIR = MODELS_DIR / "kokoro"
WHISPER_MODELS_DIR = MODELS_DIR / "whisper"
CONFIG_JSON_PATH = DATA_DIR / "config.json"
CUSTOM_COMMANDS_PATH = DATA_DIR / "custom_commands.json"
ENV_PATH = BASE_DIR / ".env"

VALID_ACCENTS = ("cyan", "electric_blue", "emerald", "combat_red")


@dataclass
class JarvisSettings:
    """Non-secret user preferences persisted locally in data/config.json."""

    wake_word_enabled: bool = False
    wake_phrases: list[str] = field(
        default_factory=lambda: ["hey jarvis", "suno jarvis", "jarvis suno", "ok jarvis"]
    )
    microphone_device: str = "System Default"
    speaker_device: str = "System Default"
    ai_provider: str = "gemini"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    gemini_model: str = "gemini-3.5-flash-lite"
    stt_model: str = "base"
    voice_name: str = "jarvis-classic"
    jarvis_voice_fx: bool = True
    speech_speed: float = 1.0
    continuous_voice: bool = True
    auto_speak_responses: bool = True
    camera_enabled: bool = False
    camera_source: str = "auto"
    gesture_sensitivity: float = 0.65
    air_mouse_enabled: bool = False
    mobile_bridge_enabled: bool = True
    mobile_bridge_port: int = 8765
    adb_target: str = ""
    launch_fullscreen: bool = False
    autostart_enabled: bool = False
    hud_accent: str = "cyan"
    animations_enabled: bool = True
    animation_fps: int = 24
    grid_overlay: bool = True


def ensure_data_dirs() -> None:
    """Ensure local runtime directories exist."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    CONVERSATIONS_DIR.mkdir(parents=True, exist_ok=True)
    PIPER_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    KOKORO_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    WHISPER_MODELS_DIR.mkdir(parents=True, exist_ok=True)


def setup_logging(level: str | None = None) -> logging.Logger:
    """Configure console and rotating file logging without exposing secrets."""
    ensure_data_dirs()
    resolved_level_name = (level or os.environ.get("JARVIS_LOG_LEVEL", "INFO")).upper()
    resolved_level = getattr(logging, resolved_level_name, logging.INFO)

    logger = logging.getLogger("jarvis")
    logger.setLevel(resolved_level)
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        LOGS_DIR / "jarvis.log",
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(resolved_level)
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(resolved_level)
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.propagate = False
    return logger


def load_settings() -> JarvisSettings:
    """Load environment variables and merge persisted JSON settings."""
    ensure_data_dirs()
    if ENV_PATH.exists():
        load_dotenv(dotenv_path=ENV_PATH, override=False)

    defaults = JarvisSettings(
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "llama3.2:3b"),
        gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        launch_fullscreen=os.environ.get("JARVIS_FULLSCREEN", "false").lower() == "true",
    )

    if not CONFIG_JSON_PATH.exists():
        return defaults

    try:
        raw: dict[str, Any] = json.loads(CONFIG_JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logging.getLogger("jarvis.config").warning(
            "Failed to parse %s (%s); using defaults.", CONFIG_JSON_PATH.name, exc
        )
        return defaults

    merged = asdict(defaults)
    for key, value in raw.items():
        if key in merged and value is not None:
            merged[key] = value

    if merged["gemini_model"] in ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-flash-latest"):
        merged["gemini_model"] = "gemini-3.5-flash-lite"
    if not isinstance(merged.get("wake_phrases"), list) or not merged["wake_phrases"]:
        merged["wake_phrases"] = ["hey jarvis", "suno jarvis", "jarvis suno", "ok jarvis"]
    else:
        merged["wake_phrases"] = [str(p).strip().lower() for p in merged["wake_phrases"] if str(p).strip()]
    if merged["hud_accent"] not in VALID_ACCENTS:
        merged["hud_accent"] = "cyan"
    merged["animation_fps"] = max(15, min(60, int(merged["animation_fps"])))
    merged["speech_speed"] = max(0.6, min(1.8, float(merged["speech_speed"])))
    merged["gesture_sensitivity"] = max(0.2, min(1.0, float(merged["gesture_sensitivity"])))
    merged["mobile_bridge_port"] = max(1024, min(65535, int(merged["mobile_bridge_port"])))
    return JarvisSettings(**merged)


def save_settings(settings: JarvisSettings) -> None:
    """Persist non-secret user preferences atomically to data/config.json."""
    ensure_data_dirs()
    tmp_path = CONFIG_JSON_PATH.with_suffix(".json.tmp")
    payload = json.dumps(asdict(settings), indent=2)
    tmp_path.write_text(payload + "\n", encoding="utf-8")
    tmp_path.replace(CONFIG_JSON_PATH)


def get_gemini_api_key() -> str:
    """Return configured Gemini API key from environment or .env without logging it."""
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    if ENV_PATH.exists():
        values = dotenv_values(ENV_PATH)
        return (values.get("GEMINI_API_KEY") or "").strip()
    return ""


def has_gemini_api_key() -> bool:
    """Return True if a non-empty Gemini API key is configured in env or .env."""
    return bool(get_gemini_api_key())


def save_gemini_api_key(api_key: str) -> None:
    """Store or clear GEMINI_API_KEY in .env with restrictive file permissions."""
    cleaned = api_key.strip()
    if cleaned:
        os.environ["GEMINI_API_KEY"] = cleaned
    else:
        os.environ.pop("GEMINI_API_KEY", None)

    if not ENV_PATH.exists():
        ENV_PATH.touch(mode=0o600)

    try:
        os.chmod(ENV_PATH, 0o600)
    except OSError:
        pass

    set_key(str(ENV_PATH), "GEMINI_API_KEY", cleaned, quote_mode="never")
    try:
        os.chmod(ENV_PATH, 0o600)
    except OSError:
        pass
