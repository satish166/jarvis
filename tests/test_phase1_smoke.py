"""Comprehensive Phase 1 test suite for config, hardware probe, telemetry, and PySide6 HUD."""

from __future__ import annotations

import os
from collections import namedtuple
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication

from config import settings as settings_mod
from core.event_manager import AssistantState, EventManager
from core.hardware import HardwareProfile, detect_hardware
from monitoring.system_monitor import SystemMonitor
from ui.components.settings_dialog import SettingsDialog
from ui.dashboard import JarvisDashboard
from ui.styles.theme import get_palette


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_hardware_detection_returns_valid_profile() -> None:
    profile = detect_hardware()
    assert profile.cpu_cores_logical >= 1
    assert profile.cpu_cores_physical >= 1
    assert profile.ram_total_gb > 0
    assert profile.os_name
    assert profile.gpu_name
    assert profile.compute_mode
    assert isinstance(profile.cameras, list)
    assert "System Default" in profile.audio_inputs
    assert "System Default" in profile.audio_outputs


def test_hardware_probe_handles_unreachable_ollama() -> None:
    profile = detect_hardware(ollama_base_url="http://127.0.0.1:19999")
    assert profile.os_name
    assert isinstance(profile.ollama_models, list)


def test_system_monitor_snapshot_and_load_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    monitor = SystemMonitor()
    snap = monitor.sample()
    assert 0.0 <= snap.cpu_percent <= 100.0
    assert 0.0 <= snap.ram_percent <= 100.0
    assert snap.ram_total_gb > 0
    assert snap.status_label in ("OPTIMAL", "ELEVATED", "HIGH LOAD")

    # Simulate laptop battery & elevated load
    FakeBatt = namedtuple("FakeBatt", ["percent", "power_plugged"])
    FakeMem = namedtuple("FakeMem", ["percent", "used", "total"])
    monkeypatch.setattr("monitoring.system_monitor.psutil.cpu_percent", lambda interval=None: 91.2)
    monkeypatch.setattr(
        "monitoring.system_monitor.psutil.virtual_memory",
        lambda: FakeMem(92.0, 14 * 1024**3, 16 * 1024**3),
    )
    monkeypatch.setattr("monitoring.system_monitor.psutil.sensors_battery", lambda: FakeBatt(74.0, False))

    high_snap = monitor.sample()
    assert high_snap.status_label == "HIGH LOAD"
    assert high_snap.battery_percent == 74.0
    assert high_snap.battery_plugged is False


def test_settings_persistence_corrupt_recovery_and_secret_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings_mod, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(settings_mod, "CONVERSATIONS_DIR", tmp_path / "conversations")
    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    cfg = settings_mod.JarvisSettings(
        hud_accent="electric_blue",
        animation_fps=24,
        speech_speed=1.25,
        gesture_sensitivity=0.8,
    )
    settings_mod.save_settings(cfg)
    settings_mod.save_gemini_api_key("test-secret-key-12345")

    assert settings_mod.has_gemini_api_key() is True
    env_mode = (tmp_path / ".env").stat().st_mode & 0o777
    assert env_mode == 0o600

    json_text = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert "test-secret-key-12345" not in json_text

    loaded = settings_mod.load_settings()
    assert loaded.hud_accent == "electric_blue"
    assert loaded.speech_speed == 1.25

    # Clear secret key cleanly
    settings_mod.save_gemini_api_key("")
    assert settings_mod.has_gemini_api_key() is False

    # Corrupt config.json falls back cleanly without crashing
    (tmp_path / "config.json").write_text("{corrupt json!!!", encoding="utf-8")
    fallback = settings_mod.load_settings()
    assert fallback.ollama_model == "llama3.2:3b"


def test_event_manager_dispatch() -> None:
    bus = EventManager()
    received: list[object] = []
    bus.subscribe("state", received.append)
    bus.emit("state", AssistantState.THINKING)
    assert received == [AssistantState.THINKING]


def test_dashboard_all_views_states_commands_and_themes(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qt_app
    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    cfg = settings_mod.JarvisSettings()
    hw = detect_hardware(cfg.ollama_base_url)

    dash = JarvisDashboard(settings=cfg, hardware=hw)
    dash.show()
    QApplication.processEvents()
    assert dash.isVisible()

    # Exercise all 6 AssistantStates through AI Core + Waveform
    for st in (
        AssistantState.IDLE,
        AssistantState.LISTENING,
        AssistantState.THINKING,
        AssistantState.SPEAKING,
        AssistantState.PAUSED,
        AssistantState.MUTED,
    ):
        dash._on_state_selected(st)
        dash._step_animation()
        QApplication.processEvents()
        assert dash._center_panel._ai_core.state() == st

    # Exercise all Phase 1 shell commands
    for cmd in ("help", "status", "hardware", "state speaking", "state invalid", "view system", "view hardware", "view command"):
        dash._handle_command(cmd)
        QApplication.processEvents()

    assert "hardware" in dash._command_history

    # Exercise Quick Actions & Mic Mute toggle & History chip refill
    dash._on_quick_action("mute")
    assert dash._mic_muted is True
    dash._on_quick_action("mute")
    assert dash._mic_muted is False
    dash._on_quick_action("scan")
    dash._on_voice_pill_clicked()
    dash._bottom_dock.history_clicked.emit("status")
    assert dash._center_panel._input.text() == "status"
    dash._on_quick_action("clear")

    # Exercise all 3 HUD theme palettes dynamically
    for accent in ("cyan", "electric_blue", "emerald"):
        dash._apply_theme(get_palette(accent))
        dash._step_animation()
        QApplication.processEvents()

    # Exercise responsive sizes: minimum (1180x720), laptop (1366x768), desktop (1520x900)
    for w, h in ((1180, 720), (1366, 768), (1520, 900)):
        dash.resize(QSize(w, h))
        QApplication.processEvents()
        pix = dash.grab()
        assert not pix.isNull()
        assert pix.width() >= w

    dash.close()


def test_camera_guard_and_settings_dialog(qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    del qt_app
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    cfg = settings_mod.JarvisSettings()
    no_cam_hw = HardwareProfile(
        os_name="Ubuntu 24.04",
        kernel="6.8",
        architecture="x86_64",
        hostname="test-box",
        cpu_model="Test CPU",
        cpu_cores_physical=4,
        cpu_cores_logical=8,
        ram_total_gb=16.0,
        gpu_name="Integrated GPU",
        has_cuda=False,
        compute_mode="CPU Mode",
        has_battery=False,
        battery_note="AC Power • Desktop (No Battery)",
        display_session="WAYLAND",
        screen_resolution="1920x1080",
        cameras=[],
        audio_inputs=["System Default"],
        audio_outputs=["System Default"],
        ollama_installed=True,
        ollama_running=True,
        ollama_models=["llama3.2:3b"],
    )

    dash = JarvisDashboard(settings=cfg, hardware=no_cam_hw)
    assert dash._right_panel._cam_toggle_btn.isEnabled() is False

    dlg = SettingsDialog(cfg, no_cam_hw, palette=dash._palette, parent=dash)
    dlg._accent_combo.setCurrentText("emerald")
    dlg._fps_combo.setCurrentText("15")
    dlg._on_save()
    updated = dlg.updated_settings()
    assert updated.hud_accent == "emerald"
    assert updated.animation_fps == 15

    dlg.close()
    dash.close()
