"""Phase 3 tests: Piper TTS, faster-whisper STT, SentenceAccumulator, VoiceManager, and HUD."""

from __future__ import annotations

import os
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from config import settings as settings_mod
from core.ai_manager import AIResponse
from core.conversation import ConversationMemory
from core.event_manager import AssistantState
from core.hardware import HardwareProfile
from ui.dashboard import JarvisDashboard
from voice.speech_to_text import SpeechToTextEngine, TranscriptionResult
from voice.text_to_speech import (
    TextToSpeechEngine,
    clean_text_for_speech,
    contains_devanagari,
    select_voice_for_text,
)
from voice.voice_manager import SentenceAccumulator, VoiceManager


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_text_cleaning_and_hindi_voice_routing() -> None:
    raw = "**Hello**, check [this link](https://example.com)\n- item one\n```python\nx=1\n```"
    cleaned = clean_text_for_speech(raw)
    assert "**" not in cleaned
    assert "```" not in cleaned
    assert "this link" in cleaned

    assert contains_devanagari("नमस्ते जार्विस") is True
    assert contains_devanagari("kase ho bhai") is False
    assert select_voice_for_text("नमस्ते जार्विस, कैसे हो?", "en_GB-alan-medium") == "hi_IN-rohan-medium"
    assert select_voice_for_text("Main bilkul theek hoon", "en_GB-alan-medium") == "en_GB-alan-medium"


def test_sentence_accumulator_streaming_splits() -> None:
    acc = SentenceAccumulator(min_chars=12)
    assert acc.push("Good ") == []
    assert acc.push("morning, sir. ") == ["Good morning, sir."]
    assert acc.push("Systems are ") == []
    assert acc.push("nominal! Next") == ["Systems are nominal!"]
    assert acc.flush() == "Next"
    assert acc.flush() == ""


def test_stt_silence_and_short_clip_gates() -> None:
    stt = SpeechToTextEngine(model_size="base")
    # Short clip < 0.25s returns empty without loading Whisper
    res_short = stt.transcribe_pcm16(b"\x00\x00" * 100, sample_rate=16000)
    assert res_short.text == ""
    # 1s of pure digital silence returns empty without loading Whisper
    res_silent = stt.transcribe_pcm16(b"\x00\x00" * 16000, sample_rate=16000)
    assert res_silent.text == ""


def test_voice_manager_mute_missing_mic_and_interruption(qt_app: QApplication) -> None:
    del qt_app
    cfg = settings_mod.JarvisSettings(auto_speak_responses=False)

    class FakeTTS:
        def set_default_voice(self, _v: str) -> None:
            pass

        def synthesize_chunks(self, text, voice_name=None, speech_speed=1.0, stop_event=None, frame_ms=40):
            del text, voice_name, speech_speed, frame_ms
            chunk = b"\x01\x00" * 882  # ~40ms at 22050 Hz
            for _ in range(30):
                if stop_event is not None and stop_event.is_set():
                    return
                time.sleep(0.01)
                yield chunk, 22050

    vm = VoiceManager(cfg, tts_engine=FakeTTS())  # type: ignore[arg-type]
    errors: list[str] = []
    vm.error_occurred.connect(errors.append)

    vm.set_muted(True)
    assert vm.is_muted() is True
    assert vm.toggle_voice_session() is False
    assert any("muted" in e.lower() for e in errors)

    vm.set_muted(False)
    vm.enqueue_speech("Testing long spoken sentence that will be interrupted.")
    assert vm.is_speaking() is True
    vm.interrupt_speech()
    assert vm.is_speaking() is False
    vm.shutdown()


def test_dashboard_voice_transcript_to_ai_and_interrupt(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qt_app
    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings_mod, "CONVERSATIONS_DIR", tmp_path / "conversations")
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")

    cfg = settings_mod.JarvisSettings(ai_provider="ollama", ollama_model="llama3.2:3b", auto_speak_responses=True)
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
        ollama_models=["llama3.2:3b"],
    )

    dash = JarvisDashboard(settings=cfg, hardware=hw)
    dash._memory = ConversationMemory(conversations_dir=tmp_path / "conversations")

    spoken_sentences: list[str] = []
    monkeypatch.setattr(dash._voice_manager, "has_real_speaker", lambda: True)
    monkeypatch.setattr(dash._voice_manager, "enqueue_speech", spoken_sentences.append)

    def fake_generate(user_text, history=None, runtime_context="", on_token=None, cancel_event=None):
        del user_text, history, runtime_context, cancel_event
        reply = "Good morning, sir. All voice systems are operational."
        if on_token:
            for word in reply.split(" "):
                on_token(word + " ")
        return AIResponse(text=reply, provider="ollama", model="llama3.2:3b", latency_ms=20)

    monkeypatch.setattr(dash._ai_manager, "generate", fake_generate)

    # Simulate recognized voice transcript entering dashboard
    dash._voice_manager.transcript_ready.emit("System check please", "en")
    deadline = time.monotonic() + 3.0
    while dash._ai_thread is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)
    QApplication.processEvents()

    assert len(dash._memory.turns) == 2
    assert dash._memory.turns[0].content == "System check please"
    assert len(spoken_sentences) >= 1
    assert "Good morning, sir." in " ".join(spoken_sentences)
    dash.close()


def test_real_piper_tts_to_faster_whisper_stt_roundtrip(tmp_path: Path) -> None:
    """End-to-end CPU check: Piper neural TTS generates real speech WAV -> Whisper transcribes it."""
    tts = TextToSpeechEngine(default_voice="en_GB-alan-medium")
    wav_path = tmp_path / "jarvis_phrase.wav"
    tts.synthesize_to_wav("Good morning. Jarvis systems are online.", wav_path, speech_speed=1.0)
    assert wav_path.exists() and wav_path.stat().st_size > 10000

    # Verify streaming slice generation & stop_event interruption
    stop_evt = threading.Event()
    chunks = []
    for idx, (pcm, rate) in enumerate(tts.synthesize_chunks("Testing speech interruption.", stop_event=stop_evt)):
        chunks.append((len(pcm), rate))
        if idx >= 1:
            stop_evt.set()
    assert len(chunks) == 2
    assert chunks[0][1] == 22050

    # Resample 22050 Hz -> 16000 Hz mono PCM16 using numpy linear interp for Whisper STT check
    with wave.open(str(wav_path), "rb") as wf:
        src_rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    src_i16 = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    dst_len = int(len(src_i16) * 16000 / src_rate)
    resampled = np.interp(
        np.linspace(0, len(src_i16) - 1, dst_len),
        np.arange(len(src_i16)),
        src_i16,
    ).astype(np.int16)

    stt = SpeechToTextEngine(model_size="base")
    res: TranscriptionResult = stt.transcribe_pcm16(resampled.tobytes(), sample_rate=16000)
    assert res.text
    lower = res.text.lower()
    assert "jarvis" in lower or "morning" in lower or "online" in lower


def test_suno_jarvis_barge_in_interrupts_speech_and_continues_conversation(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saying 'Suno Jarvis' while speaking cuts off TTS, enables continuous voice, and runs trailing commands."""
    from voice.wake_word import match_wake_phrase

    del qt_app
    # Standby mode ignores casual 'ruko'/'stop', while barge-in mode triggers immediately
    assert match_wake_phrase("ruko", allow_barge_in_stops=False)[0] is None
    assert match_wake_phrase("ruko", allow_barge_in_stops=True)[0] == "ruko"
    hit, tail = match_wake_phrase("Suno Jarvis what time is it", allow_barge_in_stops=True)
    assert hit == "suno jarvis" and tail == "what time is it"

    monkeypatch.setattr(settings_mod, "CONFIG_JSON_PATH", tmp_path / "config.json")
    monkeypatch.setattr(settings_mod, "CONVERSATIONS_DIR", tmp_path / "conversations")
    monkeypatch.setattr(settings_mod, "ENV_PATH", tmp_path / ".env")
    cfg = settings_mod.JarvisSettings(
        ai_provider="ollama",
        wake_word_enabled=False,
        continuous_voice=True,
        auto_speak_responses=False,
        mobile_bridge_enabled=False,
    )
    hw = HardwareProfile(
        os_name="Ubuntu 24.04",
        kernel="7.0",
        architecture="x86_64",
        hostname="test-box",
        cpu_model="i5-9400F",
        cpu_cores_physical=6,
        cpu_cores_logical=6,
        ram_total_gb=15.6,
        gpu_name="None",
        has_cuda=False,
        compute_mode="CPU Mode",
        has_battery=False,
        battery_note="AC Power",
        display_session="WAYLAND",
        screen_resolution="1920x1080",
        cameras=[],
        audio_inputs=["System Default"],
        audio_outputs=["System Default"],
        ollama_installed=False,
        ollama_running=False,
        ollama_models=[],
    )
    dash = JarvisDashboard(settings=cfg, hardware=hw)
    stopped: list[bool] = []
    monkeypatch.setattr(dash, "_stop_generation", lambda: stopped.append(True))
    dash._voice_manager._speaking = True

    dash._on_wake_phrase_triggered("suno jarvis", 0.92, "what time is it")
    QApplication.processEvents()

    assert stopped == [True]
    assert dash._voice_manager.is_voice_session_active() is True
    assert any("current time" in t.content.lower() for t in dash._memory.turns if t.role == "assistant")
    dash.close()


def test_any_speech_barge_in_and_direct_gemini_audio(qt_app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    """Speaking ANYTHING mid-TTS interrupts immediately; direct audio path skips Whisper when Gemini active."""
    import io
    import json as json_mod
    from core.ai_manager import AIManager

    del qt_app
    cfg = settings_mod.JarvisSettings(ai_provider="gemini", continuous_voice=True, auto_speak_responses=False)

    class SlowTTS:
        def set_default_voice(self, _v: str) -> None:
            pass

        def synthesize_chunks(self, text, voice_name=None, speech_speed=1.0, stop_event=None, frame_ms=40):
            del text, voice_name, speech_speed, frame_ms
            chunk = b"\x02\x00" * 640
            for _ in range(40):
                if stop_event is not None and stop_event.is_set():
                    return
                time.sleep(0.01)
                yield chunk, 16000

    vm = VoiceManager(cfg, tts_engine=SlowTTS())  # type: ignore[arg-type]
    barge_hits: list[bool] = []
    vm.barge_in_detected.connect(lambda: barge_hits.append(True))

    vm.enqueue_speech("Bahut lambi line bol raha hoon abhi...")
    assert vm.is_speaking() is True

    # Subtle ambient noise below threshold does not interrupt
    quiet_pcm = (np.ones(640, dtype=np.int16) * 200).tobytes()
    assert vm.feed_barge_in_pcm16(quiet_pcm) is False
    assert vm.is_speaking() is True

    # User speaks anything above dynamic threshold (2 consecutive frames -> immediate barge-in)
    loud_pcm = (np.sin(np.linspace(0, 20, 640)) * 9000).astype(np.int16).tobytes()
    vm.feed_barge_in_pcm16(loud_pcm)
    triggered = vm.feed_barge_in_pcm16(loud_pcm)
    assert triggered is True
    assert barge_hits == [True]
    assert vm.is_speaking() is False
    assert vm.is_voice_session_active() is True
    vm.shutdown()

    # Direct raw-audio generation bypasses Whisper STT when Gemini key is present
    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-gemini-key")
    mgr = AIManager(cfg)

    class _FakeResp:
        def __init__(self, payload: dict) -> None:
            self._raw = json_mod.dumps(payload).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=16.0: _FakeResp(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"transcript": "kaise ho bhai", "intent": "chat", "reply": "Mast yaar! Tu suna?"}'
                                }
                            ]
                        }
                    }
                ]
            }
        ),
    )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(loud_pcm)

    res = mgr.generate_from_audio(buf.getvalue(), mime_type="audio/wav")
    assert res.fallback_needed is False
    assert res.transcript == "kaise ho bhai"
    assert res.intent == "chat"
    assert "Mast yaar" in res.reply
