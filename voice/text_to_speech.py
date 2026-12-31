"""Local neural Text-to-Speech engine combining Kokoro-82M (MCU JARVIS RP) & Piper TTS."""

from __future__ import annotations

import io
import logging
import os
import re
import threading
import urllib.request
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
from piper_tts import PiperVoice, SynthesisConfig
from scipy import signal

from config.settings import KOKORO_MODELS_DIR, PIPER_MODELS_DIR

logger = logging.getLogger("jarvis.tts")

PIPER_VOICES_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
KOKORO_RELEASE_BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"

KOKORO_VOICE_STYLES: dict[str, tuple[str, float]] = {
    # Natural MCU Paul Bettany JARVIS RP blend: warm baritone authority (bm_george) + human cadence (bm_lewis)
    "jarvis-classic": ("blend_george_lewis", 1.02),
    "kokoro-george": ("bm_george", 1.03),
    "kokoro-daniel": ("bm_daniel", 1.03),
    "kokoro-lewis": ("bm_lewis", 1.02),
}

VOICE_CATALOG: dict[str, str] = {
    "jarvis-classic": "kokoro/jarvis-blend",
    "kokoro-george": "kokoro/bm_george",
    "kokoro-daniel": "kokoro/bm_daniel",
    "kokoro-lewis": "kokoro/bm_lewis",
    "en_GB-northern_english_male-medium": "en/en_GB/northern_english_male/medium/en_GB-northern_english_male-medium",
    "en_GB-alan-medium": "en/en_GB/alan/medium/en_GB-alan-medium",
    "en_US-lessac-medium": "en/en_US/lessac/medium/en_US-lessac-medium",
    "hi_IN-rohan-medium": "hi/hi_IN/rohan/medium/hi_IN-rohan-medium",
}

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_JARVIS_DOTTED_RE = re.compile(r"\bJ\.A\.R\.V\.I\.S\.?(?!\w)", re.IGNORECASE)


def clean_text_for_speech(text: str) -> str:
    """Sanitize markdown/symbols so TTS pronounces JARVIS and Hinglish smoothly."""
    cleaned = _CODE_BLOCK_RE.sub(" code snippet ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _JARVIS_DOTTED_RE.sub("Jarvis", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^[\s•\-\*]+\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def apply_jarvis_console_eq(arr: np.ndarray, sample_rate: int = 24000) -> np.ndarray:
    """Clean studio broadcast EQ: natural baritone warmth and crisp diction with zero metallic comb echo."""
    if arr.size < 64 or sample_rate <= 0:
        return arr

    audio = arr.astype(np.float32, copy=False)
    nyq = sample_rate * 0.5
    hp_norm = min(0.45, 75.0 / nyq)
    lp_norm = min(0.94, 11500.0 / nyq)
    if hp_norm < lp_norm:
        sos_band = signal.butter(2, [hp_norm, lp_norm], btype="bandpass", output="sos")
        audio = signal.sosfilt(sos_band, audio).astype(np.float32)

    body_lo, body_hi = min(0.40, 110.0 / nyq), min(0.45, 230.0 / nyq)
    if body_lo < body_hi:
        sos_body = signal.butter(1, [body_lo, body_hi], btype="bandpass", output="sos")
        audio = audio + 0.10 * signal.sosfilt(sos_body, audio).astype(np.float32)

    air_lo, air_hi = min(0.70, 2800.0 / nyq), min(0.88, 5200.0 / nyq)
    if air_lo < air_hi:
        sos_air = signal.butter(1, [air_lo, air_hi], btype="bandpass", output="sos")
        audio = audio + 0.12 * signal.sosfilt(sos_air, audio).astype(np.float32)

    peak = float(np.max(np.abs(audio)))
    if peak > 1e-4:
        gain = min(1.5, 0.88 / peak) if peak > 0.08 else 1.0
        audio = np.clip(audio * gain, -0.98, 0.98)
    return audio.astype(np.float32, copy=False)


def apply_jarvis_voice_dsp(pcm_bytes: bytes, sample_rate: int = 22050, semitone_shift: float = -0.9) -> bytes:
    """Apply MCU JARVIS acoustic chain to int16 PCM bytes (pitch weight optional + console EQ)."""
    if len(pcm_bytes) < 4 or sample_rate <= 0:
        return pcm_bytes

    arr = np.frombuffer(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)], dtype=np.int16).astype(np.float32) / 32768.0
    if arr.size < 64:
        return pcm_bytes

    if abs(semitone_shift) > 0.05:
        ratio = 2.0 ** (semitone_shift / 12.0)
        dst_len = max(16, int(round(arr.size / ratio)))
        arr = np.interp(np.linspace(0.0, float(arr.size - 1), dst_len), np.arange(arr.size, dtype=np.float32), arr).astype(np.float32)

    processed = apply_jarvis_console_eq(arr, sample_rate=sample_rate)
    return (processed * 32767.0).astype(np.int16).tobytes()


def contains_devanagari(text: str) -> bool:
    """Return True if text contains Hindi Devanagari script characters."""
    matches = _DEVANAGARI_RE.findall(text)
    return len(matches) >= 3


def select_voice_for_text(text: str, preferred_voice: str) -> str:
    """Route Devanagari Hindi text to Hindi voice and English/Hinglish to preferred voice."""
    if contains_devanagari(text):
        return "hi_IN-rohan-medium"
    if preferred_voice in VOICE_CATALOG:
        return preferred_voice
    return "jarvis-classic"


def _download_file(url: str, dest: Path, timeout: float = 60.0) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".tmp")
    req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-Voice/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out_f:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out_f.write(chunk)
    tmp_path.replace(dest)


def ensure_kokoro_models(models_dir: Path = KOKORO_MODELS_DIR) -> tuple[Path, Path]:
    """Ensure quantized Kokoro INT8 ONNX model and voice pack exist locally."""
    onnx_path = models_dir / "kokoro-v1.0.int8.onnx"
    voices_path = models_dir / "voices-v1.0.bin"

    if not onnx_path.exists() or onnx_path.stat().st_size == 0:
        logger.info("Downloading Kokoro INT8 neural voice model...")
        _download_file(f"{KOKORO_RELEASE_BASE}/kokoro-v1.0.int8.onnx", onnx_path, timeout=90.0)

    if not voices_path.exists() or voices_path.stat().st_size == 0:
        logger.info("Downloading Kokoro multi-speaker voice embeddings...")
        _download_file(f"{KOKORO_RELEASE_BASE}/voices-v1.0.bin", voices_path, timeout=90.0)

    return onnx_path, voices_path


def ensure_voice_model(voice_name: str, models_dir: Path = PIPER_MODELS_DIR) -> tuple[Path, Path]:
    """Ensure Piper .onnx and .onnx.json model files exist locally, downloading if absent."""
    if voice_name in KOKORO_VOICE_STYLES:
        voice_name = "en_GB-northern_english_male-medium"
    rel_stem = VOICE_CATALOG.get(voice_name)
    if rel_stem is None or rel_stem.startswith("kokoro/"):
        raise ValueError(f"Unsupported Piper voice model: {voice_name}")

    onnx_name = rel_stem.rsplit("/", 1)[-1]
    onnx_path = models_dir / f"{onnx_name}.onnx"
    cfg_path = models_dir / f"{onnx_name}.onnx.json"

    if not onnx_path.exists() or onnx_path.stat().st_size == 0:
        _download_file(f"{PIPER_VOICES_BASE}/{rel_stem}.onnx", onnx_path)

    if not cfg_path.exists() or cfg_path.stat().st_size == 0:
        _download_file(f"{PIPER_VOICES_BASE}/{rel_stem}.onnx.json", cfg_path)

    return onnx_path, cfg_path


class TextToSpeechEngine:
    """Thread-safe neural TTS using Kokoro-82M (MCU JARVIS RP) with Piper offline fallback."""

    def __init__(
        self,
        default_voice: str = "jarvis-classic",
        models_dir: Path = PIPER_MODELS_DIR,
        kokoro_dir: Path = KOKORO_MODELS_DIR,
        jarvis_fx: bool = True,
    ) -> None:
        self._default_voice = default_voice if default_voice in VOICE_CATALOG else "jarvis-classic"
        self._models_dir = models_dir
        self._kokoro_dir = kokoro_dir
        self._jarvis_fx = bool(jarvis_fx)
        self._piper_voices: dict[str, PiperVoice] = {}
        self._kokoro: Any = None
        self._kokoro_failed = False
        self._kokoro_styles: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._warmed = False

    @property
    def default_voice(self) -> str:
        return self._default_voice

    def set_default_voice(self, voice_name: str) -> None:
        if voice_name in VOICE_CATALOG:
            self._default_voice = voice_name

    def set_jarvis_fx(self, enabled: bool) -> None:
        self._jarvis_fx = bool(enabled)

    def _get_kokoro(self) -> Any:
        with self._lock:
            if self._kokoro is not None:
                return self._kokoro
            if self._kokoro_failed:
                raise RuntimeError("Kokoro unavailable")
            try:
                import onnxruntime as ort
                from kokoro_onnx import Kokoro

                onnx_path, voices_path = ensure_kokoro_models(self._kokoro_dir)
                opts = ort.SessionOptions()
                cores = os.cpu_count() or 4
                opts.intra_op_num_threads = min(6, max(2, cores - 1))
                opts.inter_op_num_threads = 1
                sess = ort.InferenceSession(
                    str(onnx_path),
                    sess_options=opts,
                    providers=["CPUExecutionProvider"],
                )
                self._kokoro = Kokoro.from_session(sess, str(voices_path))
                logger.info("Kokoro-82M INT8 JARVIS voice ready (%d ONNX threads)", opts.intra_op_num_threads)
                return self._kokoro
            except Exception as exc:
                self._kokoro_failed = True
                logger.warning("Kokoro TTS unavailable (%s); falling back cleanly to Piper.", exc)
                raise

    def _resolve_kokoro_style(self, voice_name: str) -> tuple[Any, float]:
        style_key, default_speed = KOKORO_VOICE_STYLES[voice_name]
        if style_key in self._kokoro_styles:
            return self._kokoro_styles[style_key], default_speed
        kokoro = self._get_kokoro()
        if style_key == "blend_george_lewis":
            george = kokoro.get_voice_style("bm_george")
            lewis = kokoro.get_voice_style("bm_lewis")
            vec = 0.85 * george + 0.15 * lewis
        elif style_key == "blend_george_daniel":
            george = kokoro.get_voice_style("bm_george")
            daniel = kokoro.get_voice_style("bm_daniel")
            vec = 0.82 * george + 0.18 * daniel
        else:
            vec = kokoro.get_voice_style(style_key)
        self._kokoro_styles[style_key] = vec
        return vec, default_speed

    def _get_piper_voice(self, voice_name: str) -> PiperVoice:
        with self._lock:
            cached = self._piper_voices.get(voice_name)
            if cached is not None:
                return cached
            try:
                onnx_path, cfg_path = ensure_voice_model(voice_name, self._models_dir)
            except Exception as exc:
                if voice_name in ("jarvis-classic", "en_GB-northern_english_male-medium"):
                    logger.warning("Fallback to local en_GB-alan-medium (%s)", exc)
                    onnx_path, cfg_path = ensure_voice_model("en_GB-alan-medium", self._models_dir)
                else:
                    raise
            logger.info("Loading Piper voice '%s' from %s", voice_name, onnx_path.name)
            voice = PiperVoice.load(str(onnx_path), config_path=str(cfg_path))
            self._piper_voices[voice_name] = voice
            return voice

    def warm_up(self) -> None:
        """Eagerly load default voice engine into RAM to eliminate cold first-reply latency."""
        if self._warmed:
            return
        try:
            if self._default_voice in KOKORO_VOICE_STYLES:
                vec, spd = self._resolve_kokoro_style(self._default_voice)
                _ = self._get_kokoro().create("Ready.", voice=vec, speed=spd, lang="en-gb")
            else:
                self._get_piper_voice(self._default_voice)
            self._warmed = True
        except Exception:
            pass

    def synthesize_chunks(
        self,
        text: str,
        voice_name: str | None = None,
        speech_speed: float = 1.0,
        stop_event: threading.Event | None = None,
        frame_ms: int = 40,
    ) -> Iterator[tuple[bytes, int]]:
        """Yield (pcm_int16_bytes, sample_rate) slices cleanly with low-latency barge-in."""
        spoken = clean_text_for_speech(text)
        if not spoken:
            return

        chosen_voice = select_voice_for_text(spoken, voice_name or self._default_voice)
        clamped_speed = max(0.6, min(1.8, float(speech_speed)))

        # Primary MCU JARVIS RP Path: Kokoro-82M INT8 (blended bm_george + bm_daniel)
        if chosen_voice in KOKORO_VOICE_STYLES:
            try:
                kokoro = self._get_kokoro()
                style_vec, base_speed = self._resolve_kokoro_style(chosen_voice)
                if stop_event is not None and stop_event.is_set():
                    return
                with self._lock:
                    samples, rate = kokoro.create(
                        spoken,
                        voice=style_vec,
                        speed=round(base_speed * clamped_speed, 3),
                        lang="en-gb",
                    )
                if stop_event is not None and stop_event.is_set():
                    return
                arr = samples.astype(np.float32, copy=False)
                if self._jarvis_fx:
                    arr = apply_jarvis_console_eq(arr, sample_rate=int(rate))
                raw = (np.clip(arr, -0.98, 0.98) * 32767.0).astype(np.int16).tobytes()
                frame_bytes = max(640, int(int(rate) * (frame_ms / 1000.0)) * 2)
                for offset in range(0, len(raw), frame_bytes):
                    if stop_event is not None and stop_event.is_set():
                        return
                    yield raw[offset : offset + frame_bytes], int(rate)
                return
            except Exception as exc:
                logger.warning("Kokoro synthesis fallback to Piper (%s)", exc)
                chosen_voice = "en_GB-northern_english_male-medium"

        # Piper TTS path (Hindi Devanagari + classic Piper voice selections + offline fallback)
        try:
            voice = self._get_piper_voice(chosen_voice)
        except Exception as exc:
            logger.warning("Failed loading Piper voice %s (%s); using en_GB-alan-medium", chosen_voice, exc)
            voice = self._get_piper_voice("en_GB-alan-medium")

        use_fx = self._jarvis_fx or chosen_voice == "jarvis-classic"
        base_length = (1.0 / clamped_speed) * (0.94 if use_fx else 1.0)
        syn_cfg = SynthesisConfig(
            length_scale=round(base_length, 3),
            noise_scale=0.45 if use_fx else 0.50,
            sentence_silence=0.14,
        )

        for audio_chunk in voice.synthesize(spoken, syn_config=syn_cfg):
            if stop_event is not None and stop_event.is_set():
                break
            raw = audio_chunk.audio_int16_bytes
            rate = int(audio_chunk.sample_rate)
            if use_fx:
                raw = apply_jarvis_voice_dsp(raw, sample_rate=rate, semitone_shift=-0.8)
            frame_bytes = max(640, int(rate * (frame_ms / 1000.0)) * 2)
            for offset in range(0, len(raw), frame_bytes):
                if stop_event is not None and stop_event.is_set():
                    return
                yield raw[offset : offset + frame_bytes], rate

    def synthesize_wav_bytes(
        self,
        text: str,
        voice_name: str | None = None,
        speech_speed: float = 1.0,
    ) -> bytes:
        """Synthesize spoken audio into in-memory mono WAV bytes (used by Mobile /api/tts)."""
        pcm_parts: list[bytes] = []
        sample_rate = 24000
        for chunk, rate in self.synthesize_chunks(
            text, voice_name=voice_name, speech_speed=speech_speed, frame_ms=160
        ):
            pcm_parts.append(chunk)
            sample_rate = rate
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(b"".join(pcm_parts))
        return buf.getvalue()

    def synthesize_to_wav(
        self,
        text: str,
        output_path: Path,
        voice_name: str | None = None,
        speech_speed: float = 1.0,
    ) -> Path:
        """Synthesize text directly to a mono 16-bit WAV file."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(
            self.synthesize_wav_bytes(text, voice_name=voice_name, speech_speed=speech_speed)
        )
        return output_path
