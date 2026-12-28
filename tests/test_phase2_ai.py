"""Phase 2 tests: conversation memory, AIManager fallback/streaming, UI worker, and live Ollama."""

from __future__ import annotations

import os
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from config import settings as settings_mod
from core.ai_manager import AIManager, AIResponse
from core.conversation import ConversationMemory
from core.event_manager import AssistantState
from core.hardware import HardwareProfile
from ui.dashboard import JarvisDashboard


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _ollama_is_reachable() -> bool:
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def test_conversation_memory_window_persistence_and_clear(tmp_path: Path) -> None:
    mem = ConversationMemory(conversations_dir=tmp_path, max_window_messages=4)
    for idx in range(3):
        mem.add_user_message(f"user {idx}")
        mem.add_assistant_message(f"bot {idx}", provider="ollama", model="llama3.2:3b")

    assert len(mem.turns) == 6
    window = mem.get_window_turns()
    assert len(window) == 4
    assert [t.content for t in window] == ["user 1", "bot 1", "user 2", "bot 2"]

    saved_path = mem.session_path
    assert saved_path.exists()
    reloaded = ConversationMemory.load_session(saved_path, max_window_messages=4)
    assert reloaded.session_id == mem.session_id
    assert len(reloaded.turns) == 6
    assert reloaded.turns[-1].provider == "ollama"

    # Rollback dangling user turn & clear to fresh session
    reloaded.add_user_message("aborted question")
    reloaded.pop_last_turn_if_user()
    assert reloaded.turns[-1].role == "assistant"

    old_id = reloaded.session_id
    reloaded.clear(start_new_session=True)
    assert reloaded.turns == []
    assert reloaded.session_id != old_id
    assert len(ConversationMemory.list_sessions(tmp_path)) >= 1


def test_ai_manager_gemini_missing_key_falls_back_to_ollama(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    class FakeOllama:
        def stream(self, messages):
            assert any("[VERIFIED_RUNTIME_CONTEXT]" in str(m.content) for m in messages)
            yield SimpleNamespace(content="Main bilkul theek hoon! ")
            yield SimpleNamespace(content="Bataiye kya madad karun?")

    cfg = settings_mod.JarvisSettings(ai_provider="gemini", ollama_model="llama3.2:3b")
    mgr = AIManager(cfg)
    monkeypatch.setattr(mgr, "_create_ollama_client", lambda _m=None: FakeOllama())

    tokens: list[str] = []
    resp = mgr.generate(
        "kase ho",
        runtime_context="CPU=15%",
        on_token=tokens.append,
    )
    assert resp.provider == "ollama"
    assert resp.model == "llama3.2:3b"
    assert resp.fallback_used is True
    assert "not configured" in resp.fallback_reason.lower()
    assert "".join(tokens) == resp.text
    assert "theek hoon" in resp.text


def test_ai_manager_gemini_quota_exhausted_falls_back_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key-for-mock-test")

    class QuotaGemini:
        def invoke(self, _messages):
            raise RuntimeError("429 ResourceExhausted: Quota exceeded for Gemini credits")

    class FakeOllama:
        def invoke(self, _messages):
            return SimpleNamespace(content="Switched smoothly to local Ollama, sir.")

    cfg = settings_mod.JarvisSettings()
    assert cfg.ai_provider == "gemini"
    mgr = AIManager(cfg)
    monkeypatch.setattr(mgr, "_create_gemini_client", lambda _k: QuotaGemini())
    monkeypatch.setattr(mgr, "_create_ollama_client", lambda _m=None: FakeOllama())

    resp = mgr.generate("hello jarvis")
    assert resp.provider == "ollama"
    assert resp.fallback_used is True
    assert resp.quota_exhausted is True
    assert "quota" in resp.fallback_reason.lower() or "credit" in resp.fallback_reason.lower()


def test_ai_manager_gemini_error_falls_back_and_offline_handled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key-for-mock-test")

    class BrokenGemini:
        def invoke(self, _messages):
            raise ConnectionError("Cloud unreachable")

    class BrokenOllama:
        def invoke(self, _messages):
            raise ConnectionError("Ollama daemon offline")

    cfg = settings_mod.JarvisSettings(ai_provider="gemini", ollama_model="llama3.2:3b")
    mgr = AIManager(cfg)
    monkeypatch.setattr(mgr, "_create_gemini_client", lambda _k: BrokenGemini())
    monkeypatch.setattr(mgr, "_create_ollama_client", lambda _m=None: BrokenOllama())

    resp = mgr.generate("hello")
    assert resp.provider == "offline"
    assert resp.fallback_used is True
    assert "Ollama" in resp.text
    assert resp.error


def test_ai_manager_gemini_success_when_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key-for-mock-test")

    class GoodGemini:
        def invoke(self, _messages):
            return SimpleNamespace(content="Gemini cloud response ready.")

    cfg = settings_mod.JarvisSettings(ai_provider="gemini", gemini_model="gemini-3.5-flash")
    mgr = AIManager(cfg)
    monkeypatch.setattr(mgr, "_create_gemini_client", lambda _k: GoodGemini())

    resp = mgr.generate("status check")
    assert resp.provider == "gemini"
    assert resp.model == "gemini-3.5-flash"
    assert resp.fallback_used is False
    assert resp.text == "Gemini cloud response ready."


def test_dashboard_async_streaming_and_model_selector(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qt_app
    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings_mod, "CONVERSATIONS_DIR", tmp_path / "conversations")
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")

    cfg = settings_mod.JarvisSettings(ai_provider="ollama", ollama_model="llama3.2:3b")
    hw = HardwareProfile(
        os_name="Ubuntu 24.04",
        kernel="7.0",
        architecture="x86_64",
        hostname="test-box",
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
        ollama_models=["llama3.2:3b", "llama3.2:1b"],
    )

    dash = JarvisDashboard(settings=cfg, hardware=hw)
    dash._memory = ConversationMemory(conversations_dir=tmp_path / "conversations")

    def fake_generate(user_text, history=None, runtime_context="", on_token=None, cancel_event=None):
        del history, runtime_context, cancel_event
        if on_token:
            on_token("Main theek hoon, ")
            on_token("sir!")
        return AIResponse(
            text="Main theek hoon, sir!",
            provider="ollama",
            model=dash._settings.ollama_model,
            latency_ms=42,
        )

    monkeypatch.setattr(dash._ai_manager, "generate", fake_generate)

    # Switch model from dashboard selector AND quick provider switch button
    idx = dash._right_panel._model_selector.findData("ollama|llama3.2:1b")
    assert idx >= 0
    dash._right_panel._model_selector.setCurrentIndex(idx)
    assert dash._settings.ollama_model == "llama3.2:1b"

    dash._right_panel._on_quick_provider_switch()
    assert dash._settings.ai_provider == "gemini"
    dash._right_panel._on_quick_provider_switch()
    assert dash._settings.ai_provider == "ollama"

    # Submit Hinglish natural message through dashboard
    dash._handle_command("kase ho")
    deadline = time.monotonic() + 3.0
    while dash._ai_thread is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)
    QApplication.processEvents()

    assert dash._center_panel._ai_core.state() == AssistantState.IDLE
    assert len(dash._memory.turns) == 2
    assert dash._memory.turns[0].content == "kase ho"
    assert dash._memory.turns[1].content == "Main theek hoon, sir!"
    assert dash._memory.session_path.exists()
    dash.close()


@pytest.mark.skipif(not _ollama_is_reachable(), reason="Live Ollama daemon not reachable")
def test_live_ollama_multilingual_and_conversation_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    cfg = settings_mod.JarvisSettings(ai_provider="ollama", ollama_model="llama3.2:3b")
    mgr = AIManager(cfg)
    mem = ConversationMemory(conversations_dir=tmp_path)

    # 1. Hinglish greeting
    mem.add_user_message("kase ho")
    r1 = mgr.generate("kase ho", history=mem.get_window_turns(exclude_last=True))
    assert r1.provider == "ollama"
    assert not r1.error
    assert len(r1.text) > 5
    mem.add_assistant_message(r1.text, provider=r1.provider, model=r1.model)

    # 2. Memory follow-up test
    mem.add_user_message("My project code name is Phoenix-42. Remember it.")
    r2 = mgr.generate(
        "My project code name is Phoenix-42. Remember it.",
        history=mem.get_window_turns(exclude_last=True),
    )
    assert not r2.error
    mem.add_assistant_message(r2.text, provider=r2.provider, model=r2.model)

    mem.add_user_message("What is my project code name?")
    r3 = mgr.generate(
        "What is my project code name?",
        history=mem.get_window_turns(exclude_last=True),
    )
    assert not r3.error
    assert "phoenix" in r3.text.lower() or "42" in r3.text
