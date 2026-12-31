"""Wake word detection for 'Hey Jarvis', 'Suno Jarvis', and custom wake phrases."""

from __future__ import annotations

import logging
import re
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import openwakeword
from openwakeword.model import Model as OWWModel
from PySide6.QtCore import QByteArray, QIODevice, QObject, Signal
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat, QAudioSource, QMediaDevices

from config.settings import DATA_DIR
from voice.speech_to_text import SpeechToTextEngine

logger = logging.getLogger("jarvis.wakeword")

WAKEWORD_DIR = DATA_DIR / "models" / "wakeword"
OWW_RELEASE_BASE = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1"
FRAME_SAMPLES = 1280  # 80 ms at 16 kHz
DEFAULT_WAKE_PHRASES: tuple[str, ...] = ("hey jarvis", "suno jarvis", "jarvis suno", "ok jarvis")
BARGE_IN_STOP_PHRASES: tuple[str, ...] = (
    "ruko jarvis",
    "stop jarvis",
    "jarvis ruko",
    "jarvis stop",
    "band karo",
    "ruk jao",
    "bas karo",
    "ruko",
    "stop",
    "chup",
    "jarvis",
)

_WAKE_PHONETIC_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("सुनो", "suno"),
    ("सुनिए", "suno"),
    ("जार्विस", "jarvis"),
    ("जार्विश", "jarvis"),
    ("जरविस", "jarvis"),
    ("रुको", "ruko"),
    ("बस करो", "bas karo"),
    ("बंद करो", "band karo"),
    ("jarvish", "jarvis"),
    ("jarves", "jarvis"),
    ("jarvis's", "jarvis"),
    ("so no jarvis", "suno jarvis"),
    ("soon o jarvis", "suno jarvis"),
    ("sunno jarvis", "suno jarvis"),
    ("sunao jarvis", "suno jarvis"),
    ("sun o jarvis", "suno jarvis"),
)


def normalize_wake_text(text: str) -> str:
    """Normalize English/Hindi/Hinglish transcripts for reliable wake-phrase matching."""
    norm = re.sub(r"[^\w\s\u0900-\u097F]+", " ", text.lower()).strip()
    norm = re.sub(r"\s+", " ", norm)
    for src, dst in _WAKE_PHONETIC_REPLACEMENTS:
        norm = norm.replace(src, dst)
    return re.sub(r"\s+", " ", norm).strip()


def match_wake_phrase(
    text: str,
    phrases: Sequence[str] = DEFAULT_WAKE_PHRASES,
    allow_barge_in_stops: bool = False,
) -> tuple[str | None, str]:
    """Match configured wake phrases (and optional barge-in stop words) and extract trailing command."""
    norm_text = normalize_wake_text(text)
    if not norm_text:
        return None, ""

    candidates = [normalize_wake_text(p) for p in phrases if p and normalize_wake_text(p)]
    for cand in sorted(candidates, key=len, reverse=True):
        pattern = re.compile(rf"(?:^|\b){re.escape(cand)}(?:\b|$)(.*)$")
        m = pattern.search(norm_text)
        if m:
            trailing = m.group(1).strip()
            return cand, trailing

    if "jarvis" in norm_text and any(w in norm_text.split() for w in ("suno", "sun", "he", "hey", "ok", "okay", "hello")):
        m2 = re.search(r"\bjarvis\b(.*)$", norm_text)
        if m2:
            return "suno jarvis" if "suno" in norm_text else "hey jarvis", m2.group(1).strip()

    if allow_barge_in_stops:
        for stop_cand in BARGE_IN_STOP_PHRASES:
            pat = re.compile(rf"(?:^|\b){re.escape(stop_cand)}(?:\b|$)(.*)$")
            m3 = pat.search(norm_text)
            if m3:
                return stop_cand, m3.group(1).strip()

    return None, ""


def _download_onnx(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".onnx.tmp")
    req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-WakeWord/1.0"})
    with urllib.request.urlopen(req, timeout=30.0) as resp, tmp.open("wb") as fh:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fh.write(chunk)
    tmp.replace(dest)


def ensure_wakeword_models(models_dir: Path = WAKEWORD_DIR) -> Path:
    """Ensure openWakeWord ONNX feature and hey_jarvis models exist cleanly."""
    pkg_models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
    pkg_models_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    for fname in ("embedding_model.onnx", "melspectrogram.onnx", "hey_jarvis_v0.1.onnx"):
        pkg_file = pkg_models_dir / fname
        if not pkg_file.exists() or pkg_file.stat().st_size == 0:
            local_copy = models_dir / fname
            if local_copy.exists() and local_copy.stat().st_size > 0:
                pkg_file.write_bytes(local_copy.read_bytes())
            else:
                logger.info("Downloading openWakeWord ONNX model: %s", fname)
                _download_onnx(f"{OWW_RELEASE_BASE}/{fname}", pkg_file)

    target = models_dir / "hey_jarvis_v0.1.onnx"
    if not target.exists() or target.stat().st_size == 0:
        pkg_wake = pkg_models_dir / "hey_jarvis_v0.1.onnx"
        if pkg_wake.exists():
            target.write_bytes(pkg_wake.read_bytes())
        else:
            _download_onnx(f"{OWW_RELEASE_BASE}/hey_jarvis_v0.1.onnx", target)
    return target


class WakeWordDetector:
    """Processes 16 kHz PCM16 frames through openWakeWord ONNX with cooldown debounce."""

    def __init__(
        self,
        threshold: float = 0.5,
        cooldown_s: float = 2.5,
        models_dir: Path = WAKEWORD_DIR,
    ) -> None:
        self._threshold = max(0.1, min(0.95, float(threshold)))
        self._cooldown_s = max(0.5, float(cooldown_s))
        self._models_dir = models_dir
        self._model: OWWModel | None = None
        self._pcm_buffer = bytearray()
        self._last_trigger_at = float("-inf")

    def _ensure_model(self) -> OWWModel:
        if self._model is None:
            wake_onnx = ensure_wakeword_models(self._models_dir)
            self._model = OWWModel(
                wakeword_models=[str(wake_onnx)],
                inference_framework="onnx",
            )
            logger.info("openWakeWord ONNX model loaded (%s)", wake_onnx.name)
        return self._model

    def warm_up(self) -> None:
        self._ensure_model()

    def reset(self) -> None:
        self._pcm_buffer.clear()
        if self._model is not None:
            try:
                self._model.reset()
            except Exception:
                pass

    def process_pcm16(self, pcm_bytes: bytes) -> tuple[bool, float]:
        """Feed 16 kHz mono int16 PCM bytes; return (triggered, max_score)."""
        if not pcm_bytes:
            return False, 0.0

        self._pcm_buffer.extend(pcm_bytes)
        frame_bytes = FRAME_SAMPLES * 2
        if len(self._pcm_buffer) < frame_bytes:
            return False, 0.0

        model = self._ensure_model()
        max_score = 0.0
        triggered = False
        now = time.monotonic()

        while len(self._pcm_buffer) >= frame_bytes:
            chunk = bytes(self._pcm_buffer[:frame_bytes])
            del self._pcm_buffer[:frame_bytes]
            arr = np.frombuffer(chunk, dtype=np.int16)
            preds = model.predict(arr)
            for val in preds.values():
                score = float(val)
                if score > max_score:
                    max_score = score
            if max_score >= self._threshold and (now - self._last_trigger_at) >= self._cooldown_s:
                self._last_trigger_at = now
                triggered = True
                self.reset()
                break

        return triggered, max_score


class WakePhraseGate:
    """Energy-gated ring buffer that extracts short vocal bursts (~0.45-2.2s) for custom wake words."""

    def __init__(self, speech_rms: float = 260.0) -> None:
        self._speech_rms = speech_rms
        self._pre_roll: deque[bytes] = deque(maxlen=4)
        self._active_chunks: list[bytes] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._capturing = False

    def reset(self) -> None:
        self._pre_roll.clear()
        self._active_chunks.clear()
        self._speech_frames = 0
        self._silence_frames = 0
        self._capturing = False

    def push_pcm16(self, pcm_bytes: bytes) -> bytes | None:
        """Feed mono 16 kHz PCM bytes; return completed utterance PCM clip when ready, else None."""
        if len(pcm_bytes) < 2:
            return None
        arr = np.frombuffer(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)], dtype=np.int16)
        if len(arr) == 0:
            return None
        rms = float(np.sqrt(np.mean(arr.astype(np.float32) ** 2)))

        if not self._capturing:
            self._pre_roll.append(pcm_bytes)
            if rms >= self._speech_rms:
                self._speech_frames += 1
                if self._speech_frames >= 2:
                    self._capturing = True
                    self._active_chunks = list(self._pre_roll)
                    self._silence_frames = 0
            else:
                self._speech_frames = 0
            return None

        self._active_chunks.append(pcm_bytes)
        if rms < self._speech_rms:
            self._silence_frames += 1
        else:
            self._silence_frames = 0

        total_bytes = sum(len(c) for c in self._active_chunks)
        if self._silence_frames >= 4 or total_bytes >= 16000 * 2 * 2.2:
            clip = b"".join(self._active_chunks)
            self.reset()
            return clip if len(clip) >= 16000 * 2 * 0.45 else None
        return None


class WakeWordListener(QObject):
    """Low-CPU standby mic listener supporting 'Hey Jarvis', 'Suno Jarvis', & custom wake phrases."""

    wake_word_detected = Signal(str, float)
    wake_phrase_detected = Signal(str, float, str)
    status_changed = Signal(bool)
    error_occurred = Signal(str)

    _phrase_clip_checked = Signal(str, str)

    def __init__(
        self,
        microphone_device: str = "System Default",
        threshold: float = 0.5,
        stt_engine: SpeechToTextEngine | None = None,
        wake_phrases: Sequence[str] = DEFAULT_WAKE_PHRASES,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._microphone_device = microphone_device
        self._detector = WakeWordDetector(threshold=threshold)
        self._stt_engine = stt_engine
        self._wake_phrases = list(wake_phrases) if wake_phrases else list(DEFAULT_WAKE_PHRASES)
        self._phrase_gate = WakePhraseGate()
        self._barge_in_mode = False
        self._phrase_check_inflight = False
        self._media_devices = QMediaDevices(self)
        self._audio_source: QAudioSource | None = None
        self._io: QIODevice | None = None
        self._active = False
        self._capture_channels = 1
        self._phrase_clip_checked.connect(self._on_phrase_clip_checked)

    def is_active(self) -> bool:
        return self._active

    def set_microphone_device(self, device_name: str) -> None:
        self._microphone_device = device_name

    def set_wake_phrases(self, phrases: Sequence[str]) -> None:
        cleaned = [str(p).strip() for p in phrases if str(p).strip()]
        self._wake_phrases = cleaned or list(DEFAULT_WAKE_PHRASES)

    def set_stt_engine(self, engine: SpeechToTextEngine | None) -> None:
        self._stt_engine = engine

    def set_barge_in_mode(self, enabled: bool) -> None:
        """Raise gate threshold slightly & allow quick stop words while JARVIS is speaking."""
        enabled = bool(enabled)
        if self._barge_in_mode != enabled:
            self._barge_in_mode = enabled
            self._phrase_gate = WakePhraseGate(speech_rms=360.0 if enabled else 260.0)

    def _resolve_input_device(self) -> QAudioDevice | None:
        inputs = self._media_devices.audioInputs()
        if not inputs:
            return None
        if self._microphone_device and self._microphone_device != "System Default":
            for dev in inputs:
                if self._microphone_device in dev.description() or dev.description() in self._microphone_device:
                    return dev
        return self._media_devices.defaultAudioInput()

    def start(self) -> bool:
        if self._active:
            return True
        device = self._resolve_input_device()
        if device is None or device.isNull():
            return False

        try:
            self._detector.warm_up()
        except Exception as exc:
            logger.warning("Wake word model initialization failed: %s", exc)
            self.error_occurred.emit(f"Wake word unavailable: {exc}")
            return False

        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)

        self._capture_channels = max(1, fmt.channelCount())
        self._detector.reset()
        self._audio_source = QAudioSource(device, fmt, self)
        self._io = self._audio_source.start()
        if self._io is None:
            self._audio_source.deleteLater()
            self._audio_source = None
            return False

        self._io.readyRead.connect(self._on_audio_ready)
        self._active = True
        self.status_changed.emit(True)
        logger.info("WakeWordListener active on %s", device.description())
        return True

    def stop(self) -> None:
        if self._audio_source is not None:
            self._audio_source.stop()
            self._audio_source.deleteLater()
            self._audio_source = None
        self._io = None
        self._detector.reset()
        self._phrase_gate.reset()
        if self._active:
            self._active = False
            self.status_changed.emit(False)

    def _on_audio_ready(self) -> None:
        if self._io is None or not self._active:
            return
        qbytes: QByteArray = self._io.readAll()
        raw = bytes(qbytes.data())
        if len(raw) < 2:
            return
        if self._capture_channels > 1:
            samples = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype=np.int16)
            trim = len(samples) - (len(samples) % self._capture_channels)
            raw = samples[:trim].reshape(-1, self._capture_channels)[:, 0].astype(np.int16).tobytes()

        triggered, score = self._detector.process_pcm16(raw)
        if triggered:
            self._phrase_gate.reset()
            logger.info("Wake word 'Hey Jarvis' detected (score=%.2f)", score)
            self.stop()
            self.wake_word_detected.emit("hey_jarvis", score)
            self.wake_phrase_detected.emit("hey jarvis", score, "")
            return

        if self._stt_engine is not None and not self._phrase_check_inflight:
            clip = self._phrase_gate.push_pcm16(raw)
            if clip is not None:
                self._phrase_check_inflight = True
                phrases_snap = list(self._wake_phrases)
                barge_snap = self._barge_in_mode
                threading.Thread(
                    target=self._run_phrase_check,
                    args=(clip, phrases_snap, barge_snap),
                    name="JarvisWakePhraseCheck",
                    daemon=True,
                ).start()

    def _run_phrase_check(self, clip: bytes, phrases: list[str], allow_barge_in: bool = False) -> None:
        matched = ""
        trailing = ""
        try:
            prompt = ", ".join(phrases[:6]) + ", सुनो जार्विस, ruko, stop."
            res = self._stt_engine.transcribe_pcm16(clip, sample_rate=16000, initial_prompt=prompt)  # type: ignore[union-attr]
            hit, tail = match_wake_phrase(res.text, phrases, allow_barge_in_stops=allow_barge_in)
            if hit:
                matched = hit
                trailing = tail
        except Exception as exc:
            logger.debug("Wake phrase STT check skipped: %s", exc)
        self._phrase_clip_checked.emit(matched, trailing)

    def _on_phrase_clip_checked(self, matched: str, trailing: str) -> None:
        self._phrase_check_inflight = False
        if not matched or not self._active:
            return
        logger.info("Wake phrase '%s' detected via Whisper gate (trailing=%r)", matched, trailing)
        self.stop()
        self.wake_word_detected.emit(matched, 0.92)
        self.wake_phrase_detected.emit(matched, 0.92, trailing)
