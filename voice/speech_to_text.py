"""Multilingual Speech-to-Text engine using CPU-optimized faster-whisper."""

from __future__ import annotations

import logging
import os
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

from config.settings import WHISPER_MODELS_DIR

logger = logging.getLogger("jarvis.stt")

VALID_STT_MODELS = ("tiny", "base", "small")
MULTILINGUAL_PROMPT = (
    "JARVIS, Namaste, kaise ho, kya haal hai, system status, explain LangChain in Hindi, "
    "open Chrome, take a screenshot."
)
_HALLUCINATION_PHRASES = {
    "thank you.",
    "thank you",
    "thanks for watching.",
    "thanks for watching",
    "you",
    "bye.",
}


@dataclass(frozen=True)
class TranscriptionResult:
    """Result from speech-to-text transcription."""

    text: str
    language: str
    language_probability: float
    duration_s: float
    latency_ms: int


class SpeechToTextEngine:
    """CPU-friendly multilingual STT using faster-whisper with int8 quantization."""

    def __init__(
        self,
        model_size: str = "base",
        models_dir: Path = WHISPER_MODELS_DIR,
        cpu_threads: int | None = None,
    ) -> None:
        self._model_size = model_size if model_size in VALID_STT_MODELS else "base"
        self._models_dir = models_dir
        default_threads = min(6, max(2, (os.cpu_count() or 4) - 1))
        self._cpu_threads = max(1, int(cpu_threads or default_threads))
        self._model: WhisperModel | None = None
        self._lock = threading.Lock()

    @property
    def model_size(self) -> str:
        return self._model_size

    def set_model_size(self, model_size: str) -> None:
        normalized = model_size if model_size in VALID_STT_MODELS else "base"
        if normalized != self._model_size:
            with self._lock:
                self._model_size = normalized
                self._model = None

    def _get_model(self) -> WhisperModel:
        with self._lock:
            if self._model is None:
                self._models_dir.mkdir(parents=True, exist_ok=True)
                logger.info("Loading faster-whisper model '%s' (int8, CPU)...", self._model_size)
                self._model = WhisperModel(
                    self._model_size,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=self._cpu_threads,
                    download_root=str(self._models_dir),
                )
                logger.info("faster-whisper model '%s' ready.", self._model_size)
            return self._model

    def warm_up(self) -> None:
        """Eagerly load the Whisper model into memory."""
        self._get_model()

    def transcribe_pcm16(
        self,
        pcm_bytes: bytes,
        sample_rate: int = 16000,
        initial_prompt: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe 16-bit mono PCM audio bytes into text."""
        if not pcm_bytes or sample_rate <= 0:
            return TranscriptionResult("", "", 0.0, 0.0, 0)

        audio_i16 = np.frombuffer(pcm_bytes, dtype=np.int16)
        duration_s = len(audio_i16) / float(sample_rate)
        if duration_s < 0.25:
            return TranscriptionResult("", "", 0.0, duration_s, 0)

        audio_f32 = audio_i16.astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(audio_f32 * audio_f32)))
        if rms < 0.003:
            return TranscriptionResult("", "", 0.0, duration_s, 0)

        started = time.monotonic()
        model = self._get_model()
        segments, info = model.transcribe(
            audio_f32,
            beam_size=1,
            best_of=1,
            vad_filter=True,
            initial_prompt=initial_prompt or MULTILINGUAL_PROMPT,
            condition_on_previous_text=False,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip()).strip()
        if text.lower() in _HALLUCINATION_PHRASES and rms < 0.015:
            text = ""

        latency_ms = int((time.monotonic() - started) * 1000)
        lang = getattr(info, "language", "") or ""
        lang_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
        logger.info(
            "STT transcribed %.2fs audio in %dms [lang=%s (%.2f)]: %r",
            duration_s,
            latency_ms,
            lang,
            lang_prob,
            text,
        )
        return TranscriptionResult(
            text=text,
            language=lang,
            language_probability=lang_prob,
            duration_s=round(duration_s, 2),
            latency_ms=latency_ms,
        )

    def transcribe_wav(self, wav_path: Path) -> TranscriptionResult:
        """Load a mono 16-bit WAV file and transcribe its speech."""
        with wave.open(str(wav_path), "rb") as wf:
            sample_rate = wf.getframerate()
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())

        if sampwidth != 2:
            raise ValueError(f"Expected 16-bit PCM WAV, got sample width {sampwidth}")
        if channels > 1:
            arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, channels)
            raw = arr[:, 0].astype(np.int16).tobytes()
        return self.transcribe_pcm16(raw, sample_rate=sample_rate)
