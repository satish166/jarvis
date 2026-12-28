"""Tests for Suno Jarvis wake phrases, Custom Commands, Tony Stark Air Mouse, Vision Lab, & Gemini."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config import settings as settings_mod
from core.ai_manager import AIManager
from core.command_router import CommandRouter
from core.custom_commands import CustomCommandStore, open_user_home_folder
from core.hardware import HardwareProfile
from ui.components.settings_dialog import SettingsDialog
from ui.dashboard import JarvisDashboard
from vision.air_mouse import AirMouseController
from vision.hand_tracking import extract_hand_kinematics
from voice.speech_to_text import TranscriptionResult
from voice.wake_word import WakePhraseGate, WakeWordListener, match_wake_phrase


def _get_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def _fake_hw() -> HardwareProfile:
    return HardwareProfile(
        os_name="Ubuntu 24.04",
        kernel="7.0",
        architecture="x86_64",
        hostname="jarvis-test",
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


def _make_landmarks(points: dict[int, tuple[float, float]]) -> list[SimpleNamespace]:
    lms = [SimpleNamespace(x=0.5, y=0.6) for _ in range(21)]
    for idx, (x, y) in points.items():
        lms[idx] = SimpleNamespace(x=x, y=y)
    return lms


def test_suno_jarvis_wake_phrase_matching_and_gate() -> None:
    hit, tail = match_wake_phrase("Suno Jarvis!")
    assert hit == "suno jarvis"
    assert tail == ""

    hit_hi, tail_hi = match_wake_phrase("सुनो जार्विस open chrome")
    assert hit_hi == "suno jarvis"
    assert tail_hi == "open chrome"

    hit_hey, tail_hey = match_wake_phrase("Hey Jarvish status batao")
    assert hit_hey == "hey jarvis"
    assert tail_hey == "status batao"

    miss, _ = match_wake_phrase("hello python world")
    assert miss is None

    # WakePhraseGate stays quiet on silence, captures loud bursts then flushes on trailing silence
    gate = WakePhraseGate(speech_rms=250.0)
    quiet = np.zeros(1280, dtype=np.int16).tobytes()
    assert gate.push_pcm16(quiet) is None

    loud = (np.ones(1280, dtype=np.int16) * 2000).tobytes()
    for _ in range(8):
        assert gate.push_pcm16(loud) is None
    clip = None
    for _ in range(5):
        clip = gate.push_pcm16(quiet)
        if clip is not None:
            break
    assert clip is not None and len(clip) >= 16000

    # End-to-end WakeWordListener phrase dispatch with stubbed STT
    _get_qapp()
    fake_stt = SimpleNamespace(
        transcribe_pcm16=lambda *_a, **_kw: TranscriptionResult("Suno Jarvis open youtube", "en", 0.9, 1.0, 20)
    )
    listener = WakeWordListener(stt_engine=fake_stt)
    events: list[tuple[str, float, str]] = []
    listener.wake_phrase_detected.connect(lambda p, s, t: events.append((p, s, t)))
    listener._active = True
    listener._phrase_check_inflight = True
    listener._run_phrase_check(clip, ["hey jarvis", "suno jarvis"])
    QApplication.processEvents()
    listener.stop()
    listener.deleteLater()
    QApplication.processEvents()
    assert events and events[0][0] == "suno jarvis" and events[0][2] == "open youtube"


def test_custom_commands_persistence_routing_and_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_mod, "CUSTOM_COMMANDS_PATH", tmp_path / "custom_commands.json")
    store = CustomCommandStore(tmp_path / "custom_commands.json")

    store.upsert("morning briefing", "ai_prompt", "Give me a crisp morning focus brief")
    store.upsert("bhai intro", "reply", "Namaste sir, main JARVIS hoon!")
    store.upsert("danger folder", "folder", "/etc")
    store.upsert("my combat", "hud_command", "activate red mode")

    # Reload from disk
    reloaded = CustomCommandStore(tmp_path / "custom_commands.json")
    assert len(reloaded.list_all()) == 4

    ok_etc, msg_etc = open_user_home_folder("/etc")
    assert ok_etc is False
    assert "blocked" in msg_etc.lower()

    router = CommandRouter(custom_store=reloaded)
    dec_reply = router.route("Suno Jarvis bhai intro")
    assert dec_reply.handled is True
    assert "Namaste" in dec_reply.reply

    dec_ai = router.route("morning briefing")
    assert dec_ai.handled is True
    assert dec_ai.ui_action == "ai_prompt"
    assert "focus brief" in dec_ai.ui_payload["prompt"]

    dec_hud = router.route("my combat")
    assert dec_hud.handled is True
    assert dec_hud.ui_action == "set_theme"
    assert dec_hud.ui_payload["accent"] == "combat_red"

    # SettingsDialog Custom Commands tab UI test
    _get_qapp()
    dlg = SettingsDialog(settings_mod.JarvisSettings(), _fake_hw(), custom_store=reloaded, initial_tab=4)
    dlg._cmd_trigger_edit.setText("test trigger")
    dlg._cmd_value_edit.setText("system status")
    dlg._on_add_custom_cmd()
    assert reloaded.match("test trigger") is not None
    dlg.close()
    dlg.deleteLater()
    QApplication.processEvents()


def test_tony_stark_air_mouse_kinematics_pinch_scroll_and_clutch() -> None:
    # Build extended index landmarks for pointing + open pinch
    base_pts = {
        0: (0.50, 0.70),
        4: (0.40, 0.56),
        6: (0.52, 0.45),
        8: (0.52, 0.28),
        9: (0.50, 0.52),
        10: (0.55, 0.54),
        12: (0.55, 0.62),
        14: (0.58, 0.56),
        16: (0.58, 0.65),
        18: (0.62, 0.58),
        20: (0.62, 0.67),
    }
    kin = extract_hand_kinematics(_make_landmarks(base_pts))
    assert kin is not None
    assert kin.finger_states == (True, False, False, False)
    assert kin.pinch_index_ratio > 0.6

    ctrl = AirMouseController(sensitivity=0.7)
    f_move = ctrl.process_kinematics(kin, pose_name="index_point", now=1.0)
    assert f_move.active is True
    assert f_move.event == "move"
    assert 0.0 <= f_move.norm_x <= 1.0

    # Pinch thumb(4) close to index(8) -> left_down then left_drag
    pinch_pts = dict(base_pts)
    pinch_pts[4] = (0.51, 0.30)
    kin_pinch = extract_hand_kinematics(_make_landmarks(pinch_pts))
    assert kin_pinch is not None and kin_pinch.pinch_index_ratio < 0.35
    f_down = ctrl.process_kinematics(kin_pinch, pose_name="none", now=1.05)
    assert f_down.event == "left_down" and f_down.left_pressed is True
    f_drag = ctrl.process_kinematics(kin_pinch, pose_name="none", now=1.10)
    assert f_drag.event == "left_drag" and f_drag.left_pressed is True
    f_up = ctrl.process_kinematics(kin, pose_name="index_point", now=1.15)
    assert f_up.event == "left_up" and f_up.left_pressed is False

    # Open palm clutch freezes coordinates
    f_clutch = ctrl.process_kinematics(kin, pose_name="open_palm", now=1.20)
    assert f_clutch.event == "clutch"

    # Two fingers up -> vertical scroll
    scroll_pts = dict(base_pts)
    scroll_pts[12] = (0.55, 0.30)  # middle extended
    kin_s1 = extract_hand_kinematics(_make_landmarks(scroll_pts))
    ctrl.process_kinematics(kin_s1, pose_name="two_fingers", now=1.30)
    scroll_pts[8] = (0.52, 0.20)  # move upward cleanly
    kin_s2 = extract_hand_kinematics(_make_landmarks(scroll_pts))
    f_scroll = ctrl.process_kinematics(kin_s2, pose_name="two_fingers", now=1.35)
    assert f_scroll.event == "scroll_up" and f_scroll.scroll_steps == -1


def test_dashboard_vision_lab_air_mouse_and_gemini_reroute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings_mod, "CONVERSATIONS_DIR", tmp_path / "conversations")
    monkeypatch.setattr(settings_mod, "CUSTOM_COMMANDS_PATH", tmp_path / "custom_commands.json")

    _get_qapp()
    cfg = settings_mod.JarvisSettings(ai_provider="gemini", gemini_model="gemini-3.5-flash-lite", wake_word_enabled=False)
    dash = JarvisDashboard(settings=cfg, hardware=_fake_hw())

    # "camera dikhao" opens Vision Lab (view stack index 1)
    dash._handle_command("camera dikhao")
    assert dash._view_stack.currentIndex() == 1

    # Simulated Tony Stark hand motion & pinch updates Vision Lab cleanly without camera hardware
    frame = dash._gesture_ctrl.process_simulated_hand(0.45, 0.40, pinched=True)
    dash._vision_lab.update_air_frame(frame)
    assert frame.left_pressed is True
    assert "0." in dash._vision_lab._pointer_lbl.text()

    # Engage/Disengage Air Mouse via text command
    dash._handle_command("enable air mouse")
    assert dash._gesture_ctrl.is_air_mouse_enabled() is True
    dash._handle_command("disable air mouse")
    assert dash._gesture_ctrl.is_air_mouse_enabled() is False

    # Verify AIManager auto-reroutes slow/404/504 primary model -> gemini-3.5-flash-lite cleanly
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaDummyTestKey")
    bad_cfg = settings_mod.JarvisSettings(ai_provider="gemini", gemini_model="gemini-2.5-flash")
    am = AIManager(bad_cfg)

    class _FakeErr(RuntimeError):
        pass

    def _fake_for(model_name: str, api_key: str):
        if model_name == "gemini-2.5-flash":
            return SimpleNamespace(invoke=lambda _m: (_ for _ in ()).throw(_FakeErr("404 NOT_FOUND")))
        return SimpleNamespace(invoke=lambda _m: SimpleNamespace(content="Rerouted via lite OK"))

    monkeypatch.setattr(am, "_create_gemini_client_for", _fake_for)
    res = am.generate("hi", [])
    assert res.provider == "gemini"
    assert res.model == "gemini-3.5-flash-lite"
    assert res.fallback_used is True
    assert "Rerouted via lite OK" in res.text

    dash.close()
    dash.deleteLater()
    QApplication.processEvents()


def test_cross_platform_settings_file_ops_tools_and_deadline_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from automation import app_control, system_control
    from core import desktop_integration
    from core.ai_manager import _is_quota_or_credit_error

    # 1. DEADLINE_EXCEEDED must never trigger false quota-exhaustion
    assert _is_quota_or_credit_error(RuntimeError("504 DEADLINE_EXCEEDED")) is False
    assert _is_quota_or_credit_error(RuntimeError("429 RESOURCE_EXHAUSTED")) is True

    # 2. Safe file/folder create, list, move, copy inside mocked HOME + block outside $HOME
    fake_home = tmp_path / "home"
    (fake_home / "Downloads").mkdir(parents=True)
    (fake_home / "Desktop").mkdir(parents=True)
    (fake_home / "Downloads" / "tony.txt").write_text("mark 85", encoding="utf-8")

    monkeypatch.setattr(Path, "home", staticmethod(lambda: fake_home))
    monkeypatch.setitem(system_control.ALLOWLISTED_FOLDERS, "downloads", fake_home / "Downloads")
    monkeypatch.setitem(system_control.ALLOWLISTED_FOLDERS, "desktop", fake_home / "Desktop")
    monkeypatch.setitem(system_control.ALLOWLISTED_FOLDERS, "home", fake_home)

    ok_dir, _ = system_control.create_user_folder("StarkFiles", parent_folder="desktop")
    assert ok_dir is True and (fake_home / "Desktop" / "StarkFiles").is_dir()

    ok_mv, msg_mv = system_control.move_user_path("tony.txt", "downloads", "desktop/StarkFiles")
    assert ok_mv is True, msg_mv
    assert (fake_home / "Desktop" / "StarkFiles" / "tony.txt").exists()
    assert not (fake_home / "Downloads" / "tony.txt").exists()

    ok_cp, _ = system_control.copy_user_path("tony.txt", "desktop/StarkFiles", "downloads")
    assert ok_cp is True and (fake_home / "Downloads" / "tony.txt").exists()

    ok_bad, _ = system_control.move_user_path("passwd", "/etc", "desktop")
    assert ok_bad is False

    # 3. Natural Hinglish Settings & File Routing (Linux & Windows)
    launched_cmds: list[list[str]] = []
    monkeypatch.setattr(app_control, "IS_WINDOWS", False)
    monkeypatch.setattr(app_control.shutil, "which", lambda c: f"/usr/bin/{c}")
    monkeypatch.setattr(app_control.subprocess, "Popen", lambda cmd, **kw: launched_cmds.append(cmd))

    router = CommandRouter()
    d_mouse = router.route("bhaiya zara mouse ki settings open krdo please")
    assert d_mouse.handled is True
    assert ["/usr/bin/gnome-control-center", "mouse"] in launched_cmds

    # Windows ms-settings URI + startup coverage
    win_uris: list[str] = []
    monkeypatch.setattr(app_control, "IS_WINDOWS", True)
    monkeypatch.setattr(app_control.os, "startfile", lambda uri: win_uris.append(uri), raising=False)
    ok_win, _ = app_control.open_settings_panel("mouse")
    assert ok_win is True and win_uris == ["ms-settings:mousetouchpad"]

    monkeypatch.setattr(desktop_integration, "IS_WINDOWS", True)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    ok_ws, _ = desktop_integration.set_autostart_enabled(True)
    assert ok_ws is True
    assert (tmp_path / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / desktop_integration.WINDOWS_STARTUP_BAT).exists()

    # 4. Safe LangChain tool call roundtrip in AIManager
    from langchain_core.messages import AIMessage

    class ToolCallingGemini:
        def __init__(self):
            self.calls = 0

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{"name": "open_settings_panel_tool", "args": {"section": "wifi"}, "id": "t1", "type": "tool_call"}],
                )
            return AIMessage(content="Wi-Fi Settings open kar di hain, sir.")

    monkeypatch.setenv("GEMINI_API_KEY", "AIzaDummyKey")
    am = AIManager(settings_mod.JarvisSettings(ai_provider="gemini"))
    monkeypatch.setattr(am, "_create_gemini_client", lambda _k: ToolCallingGemini())
    resp = am.generate("zara wifi setting khol dena", [])
    assert resp.provider == "gemini"
    assert "Wi-Fi Settings" in resp.text
    assert "ms-settings:network-wifi" in win_uris


def test_original_jarvis_voice_dsp_and_intelligibility(tmp_path: Path) -> None:
    import wave
    from voice.text_to_speech import TextToSpeechEngine, apply_jarvis_voice_dsp, clean_text_for_speech
    from voice.speech_to_text import SpeechToTextEngine

    assert "Jarvis systems" in clean_text_for_speech("J.A.R.V.I.S. systems online")

    tts = TextToSpeechEngine(default_voice="jarvis-classic", jarvis_fx=True)
    wav_path = tmp_path / "jarvis_classic.wav"
    tts.synthesize_to_wav("Good afternoon, sir. J.A.R.V.I.S. systems are fully operational.", wav_path)
    assert wav_path.exists() and wav_path.stat().st_size > 15000

    # Verify DSP modifies audio shape while preserving non-silent intelligible speech for Whisper
    tone_in = (np.sin(np.linspace(0, 100, 4410)) * 12000).astype(np.int16).tobytes()
    tone_out = apply_jarvis_voice_dsp(tone_in, sample_rate=22050)
    assert tone_out != tone_in and len(tone_out) > 4000

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    src = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    dst_len = int(len(src) * 16000 / sr)
    resamp = np.interp(np.linspace(0, len(src) - 1, dst_len), np.arange(len(src)), src).astype(np.int16)

    stt = SpeechToTextEngine(model_size="base")
    tr = stt.transcribe_pcm16(resamp.tobytes(), sample_rate=16000)
    assert tr.text
    low = tr.text.lower()
    assert any(w in low for w in ("jarvis", "sir", "systems", "operational", "afternoon"))
