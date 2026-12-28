"""Automated tests for Phases 4-9: WakeWord, Gestures, Automation, Combat Red Mode, and IPC."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from automation import app_control, browser_control, media_control, system_control
from config import settings as settings_mod
from core import desktop_integration
from core.assistant import JarvisAssistant
from core.command_router import CommandRouter
from core.event_manager import AssistantState
from core.hardware import HardwareProfile
from ui.dashboard import JarvisDashboard
from ui.styles.theme import get_palette
from vision.camera import CameraManager
from vision.gesture_controller import GestureDebounceFilter
from vision.hand_tracking import HandTracker, classify_hand_landmarks
from voice.wake_word import WakeWordDetector


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_landmarks(overrides: dict[int, tuple[float, float]]) -> list[SimpleNamespace]:
    base = [(0.5, 0.7) for _ in range(21)]
    for idx, (x, y) in overrides.items():
        base[idx] = (x, y)
    return [SimpleNamespace(x=x, y=y, z=0.0) for x, y in base]


def test_wake_word_detector_onnx_loads_and_predicts() -> None:
    detector = WakeWordDetector(threshold=0.5, cooldown_s=2.0)
    detector.warm_up()
    # Feed 80ms silence chunk (1280 int16 samples)
    triggered, score = detector.process_pcm16(b"\x00\x00" * 1280)
    assert triggered is False
    assert 0.0 <= score <= 1.0


def test_hand_landmark_classification_all_poses_and_mediapipe_run() -> None:
    # 1. Open palm
    palm = _make_landmarks(
        {
            0: (0.5, 0.8), 2: (0.42, 0.68), 3: (0.37, 0.62), 4: (0.30, 0.56),
            5: (0.45, 0.55), 6: (0.45, 0.48), 8: (0.45, 0.30),
            9: (0.50, 0.53), 10: (0.50, 0.45), 12: (0.50, 0.27),
            13: (0.55, 0.55), 14: (0.55, 0.48), 16: (0.55, 0.31),
            17: (0.60, 0.58), 18: (0.60, 0.51), 20: (0.60, 0.35),
        }
    )
    assert classify_hand_landmarks(palm) == "open_palm"

    # 2. Two fingers
    two = _make_landmarks(
        {
            0: (0.5, 0.8), 2: (0.45, 0.68), 3: (0.44, 0.62), 4: (0.46, 0.58),
            5: (0.45, 0.55), 6: (0.45, 0.48), 8: (0.45, 0.28),
            9: (0.50, 0.53), 10: (0.50, 0.45), 12: (0.50, 0.26),
            13: (0.55, 0.55), 14: (0.55, 0.56), 16: (0.55, 0.66),
            17: (0.60, 0.58), 18: (0.60, 0.59), 20: (0.60, 0.69),
        }
    )
    assert classify_hand_landmarks(two) == "two_fingers"

    # 3. Index point
    point = _make_landmarks(
        {
            0: (0.5, 0.8), 2: (0.45, 0.68), 3: (0.44, 0.62), 4: (0.46, 0.58),
            5: (0.45, 0.55), 6: (0.45, 0.48), 8: (0.45, 0.28),
            9: (0.50, 0.53), 10: (0.50, 0.56), 12: (0.50, 0.66),
            13: (0.55, 0.55), 14: (0.55, 0.57), 16: (0.55, 0.66),
            17: (0.60, 0.58), 18: (0.60, 0.59), 20: (0.60, 0.69),
        }
    )
    assert classify_hand_landmarks(point) == "index_point"

    # 4. Thumbs up
    tup = _make_landmarks(
        {
            0: (0.5, 0.72), 2: (0.46, 0.60), 3: (0.45, 0.50), 4: (0.45, 0.36),
            5: (0.46, 0.58), 6: (0.48, 0.60), 8: (0.49, 0.66),
            9: (0.50, 0.62), 10: (0.51, 0.64), 12: (0.52, 0.70),
            13: (0.54, 0.66), 14: (0.55, 0.68), 16: (0.56, 0.74),
            17: (0.58, 0.70), 18: (0.59, 0.72), 20: (0.60, 0.78),
        }
    )
    assert classify_hand_landmarks(tup) == "thumbs_up"

    # 5. Thumbs down
    tdown = _make_landmarks(
        {
            0: (0.5, 0.48), 2: (0.46, 0.56), 3: (0.45, 0.66), 4: (0.45, 0.80),
            5: (0.46, 0.50), 6: (0.48, 0.52), 8: (0.49, 0.58),
            9: (0.50, 0.54), 10: (0.51, 0.56), 12: (0.52, 0.62),
            13: (0.54, 0.58), 14: (0.55, 0.60), 16: (0.56, 0.66),
            17: (0.58, 0.62), 18: (0.59, 0.64), 20: (0.60, 0.70),
        }
    )
    assert classify_hand_landmarks(tdown) == "thumbs_down"

    # Real MediaPipe HandLandmarker execution on a blank RGB frame
    tracker = HandTracker(min_confidence=0.5)
    blank = np.zeros((240, 320, 3), dtype=np.uint8)
    det = tracker.process_rgb(blank)
    assert det.pose_name == "none"
    tracker.close()


def test_gesture_debounce_and_swipe_detection() -> None:
    flt = GestureDebounceFilter(sensitivity=0.7, stability_frames=3, cooldown_s=1.5)
    assert flt.update("open_palm", 0.5, now=1.0) is None
    assert flt.update("open_palm", 0.5, now=1.1) is None
    assert flt.update("open_palm", 0.5, now=1.2) == "open_palm"
    # Cooldown prevents rapid accidental re-trigger
    assert flt.update("open_palm", 0.5, now=1.3) is None
    assert flt.update("open_palm", 0.5, now=1.4) is None
    assert flt.update("open_palm", 0.5, now=1.5) is None

    # Swipe right after cooldown / reset
    flt.reset()
    assert flt.update("none", 0.25, now=3.0) is None
    assert flt.update("none", 0.62, now=3.25) == "swipe_right"


def test_camera_guard_when_no_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(CameraManager, "list_available_devices", staticmethod(lambda: []))
    cam = CameraManager()
    ok, msg = cam.open()
    assert ok is False
    assert "no camera" in msg.lower()
    assert cam.is_open() is False


def test_automation_allowlist_and_command_router(monkeypatch: pytest.MonkeyPatch) -> None:
    router = CommandRouter()

    # Unsafe / non-allowlisted URL blocked
    ok_url, msg_url = browser_control.open_website("file:///etc/passwd")
    assert ok_url is False
    assert "blocked" in msg_url.lower()

    # Mock Popen/run for allowlisted tests so no external browser/volume changes happen during pytest
    launched: list[list[str]] = []
    monkeypatch.setattr(app_control.subprocess, "Popen", lambda cmd, **kw: launched.append(cmd))
    monkeypatch.setattr(browser_control.subprocess, "Popen", lambda cmd, **kw: launched.append(cmd))
    monkeypatch.setattr(media_control, "adjust_volume", lambda act, step=10: (True, f"Audio {act}"))

    d_app = router.route("open chrome")
    assert d_app.handled is True
    assert any("chrome" in str(c) for c in launched)

    d_yt = router.route("open youtube")
    assert d_yt.handled is True
    assert any("youtube.com" in str(c) for c in launched)

    d_search = router.route("search for python tutorials")
    assert d_search.handled is True
    assert any("python+tutorials" in str(c) for c in launched)

    # Combat Red Mode & restore
    d_red = router.route("activate red mode")
    assert d_red.handled is True
    assert d_red.ui_action == "set_theme"
    assert d_red.ui_payload["accent"] == "combat_red"

    d_norm = router.route("normal mode")
    assert d_norm.ui_payload["accent"] == "cyan"

    # Confirmation gate for shutdown
    d_shut = router.route("shutdown computer")
    assert d_shut.handled is True
    assert d_shut.requires_confirmation is True
    d_cancel = router.route("cancel")
    assert "cancelled" in d_cancel.reply.lower()

    # Running processes & top list
    procs = system_control.list_top_processes(3)
    assert len(procs) >= 1


def test_desktop_integration_and_combat_red_dashboard(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qt_app
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    ok, msg = desktop_integration.set_autostart_enabled(True)
    assert ok is True
    assert (tmp_path / ".config" / "autostart" / desktop_integration.DESKTOP_FILE_NAME).exists()
    ok2, _ = desktop_integration.set_autostart_enabled(False)
    assert ok2 is True
    assert not (tmp_path / ".config" / "autostart" / desktop_integration.DESKTOP_FILE_NAME).exists()

    launcher = desktop_integration.install_application_launcher()
    assert launcher.exists()
    assert "--toggle" not in launcher.read_text(encoding="utf-8")
    assert "--toggle" in desktop_integration.desktop_exec_command(toggle=True)

    # Verify combat_red palette & dashboard gesture/theme integration
    red = get_palette("combat_red")
    assert red.accent_primary == "#FF2A4D"

    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings_mod, "CONVERSATIONS_DIR", tmp_path / "conversations")
    cfg = settings_mod.JarvisSettings(ai_provider="gemini", wake_word_enabled=False)
    hw = HardwareProfile(
        os_name="Ubuntu 24.04",
        kernel="7.0",
        architecture="x86_64",
        hostname="test",
        cpu_model="i5-9400F",
        cpu_cores_physical=6,
        cpu_cores_logical=6,
        ram_total_gb=15.6,
        gpu_name="GT 710",
        has_cuda=False,
        compute_mode="CPU Mode",
        has_battery=False,
        battery_note="AC Power",
        display_session="WAYLAND",
        screen_resolution="1920x1080",
        cameras=[],
        audio_inputs=["System Default"],
        audio_outputs=["System Default"],
        ollama_installed=True,
        ollama_running=True,
        ollama_models=["llama3.2:3b"],
    )

    dash = JarvisDashboard(settings=cfg, hardware=hw)
    assert isinstance(dash._assistant, JarvisAssistant)
    dash._handle_command("activate red mode")
    assert dash._settings.hud_accent == "combat_red"
    dash._on_gesture_triggered("swipe_right", "Swipe Right")
    assert dash._view_stack.currentIndex() == 1
    dash._on_gesture_triggered("open_palm", "Open Palm")
    assert dash._paused is True
    assert dash._center_panel._ai_core.state() == AssistantState.PAUSED
    dash.bring_to_front_and_listen(start_mic=False)
    pix = dash.grab()
    assert not pix.isNull()
    dash.close()
