"""Local neural Text-to-Speech engine powered by Piper TTS."""

from __future__ import annotations

import logging
import re
import threading
import urllib.request
import wave
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from piper_tts import PiperVoice, SynthesisConfig
from scipy import signal

from config.settings import PIPER_MODELS_DIR

logger = logging.getLogger("jarvis.tts")

PIPER_VOICES_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

VOICE_CATALOG: dict[str, str] = {
    "jarvis-classic": "en/en_GB/northern_english_male/medium/en_GB-northern_english_male-medium",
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
    """Sanitize markdown/symbols so Piper pronounces JARVIS and Hinglish smoothly."""
    cleaned = _CODE_BLOCK_RE.sub(" code snippet ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _JARVIS_DOTTED_RE.sub("Jarvis", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^[\s•\-\*]+\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def apply_jarvis_voice_dsp(pcm_bytes: bytes, sample_rate: int = 22050, semitone_shift: float = -1.1) -> bytes:
    """Apply MCU JARVIS acoustic chain: console EQ, baritone pitch weight, 16ms holographic halo & AI leveling."""
    if len(pcm_bytes) < 4 or sample_rate <= 0:
        return pcm_bytes

    arr = np.frombuffer(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)], dtype=np.int16).astype(np.float32) / 32768.0
    if arr.size < 64:
        return pcm_bytes

    # 1. Subtle baritone pitch shift (~ -1.1 semitones) without vocoder metallic artifacts
    if abs(semitone_shift) > 0.05:
        ratio = 2.0 ** (semitone_shift / 12.0)  # < 1.0 lowers pitch -> longer array, compensated in length_scale
        dst_len = max(16, int(round(arr.size / ratio)))
        arr = np.interp(np.linspace(0.0, float(arr.size - 1), dst_len), np.arange(arr.size, dtype=np.float32), arr).astype(np.float32)

    # 2. Console band-shaping (HPF 95 Hz, LPF <9.6 kHz)
    nyq = sample_rate * 0.5
    hp_norm = min(0.45, 95.0 / nyq)
    lp_norm = min(0.92, 9500.0 / nyq)
    if hp_norm < lp_norm:
        sos_band = signal.butter(2, [hp_norm, lp_norm], btype="bandpass", output="sos")
        arr = signal.sosfilt(sos_band, arr).astype(np.float32)

    # 3. Warm low-baritone body (~175 Hz) + crisp "in-ear Stark HUD" presence (~3.0 kHz)
    body_lo = min(0.40, 120.0 / nyq)
    body_hi = min(0.45, 260.0 / nyq)
    if body_lo < body_hi:
        sos_body = signal.butter(1, [body_lo, body_hi], btype="bandpass", output="sos")
        arr = arr + 0.20 * signal.sosfilt(sos_body, arr).astype(np.float32)

    pres_lo = min(0.70, 2100.0 / nyq)
    pres_hi = min(0.85, 4200.0 / nyq)
    if pres_lo < pres_hi:
        sos_pres = signal.butter(1, [pres_lo, pres_hi], btype="bandpass", output="sos")
        arr = arr + 0.26 * signal.sosfilt(sos_pres, arr).astype(np.float32)

    # 4. Ultra-short Stark holographic double / slapback shimmer (15 ms & 24 ms, no blurry echo)
    d1 = max(1, int(sample_rate * 0.015))
    d2 = max(2, int(sample_rate * 0.024))
    halo = np.copy(arr)
    if arr.size > d1:
        halo[d1:] += 0.085 * arr[:-d1]
    if arr.size > d2:
        halo[d2:] -= 0.050 * arr[:-d2]

    # 5. Soft console saturation + steady AI peak leveling (-1.3 dBFS)
    saturated = np.tanh(halo * 1.15) / np.tanh(1.15)
    peak = float(np.max(np.abs(saturated)))
    if peak > 1e-4:
        target_peak = 0.86
        gain = min(1.8, target_peak / peak) if peak > 0.12 else 1.0
        saturated = np.clip(saturated * gain, -0.98, 0.98)

    return (saturated * 32767.0).astype(np.int16).tobytes()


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
    req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-Voice/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as out_f:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            out_f.write(chunk)
    tmp_path.replace(dest)


def ensure_voice_model(voice_name: str, models_dir: Path = PIPER_MODELS_DIR) -> tuple[Path, Path]:
    """Ensure Piper .onnx and .onnx.json model files exist locally, downloading if absent."""
    rel_stem = VOICE_CATALOG.get(voice_name)
    if rel_stem is None:
        raise ValueError(f"Unsupported voice model: {voice_name}")

    onnx_name = rel_stem.rsplit("/", 1)[-1]
    onnx_path = models_dir / f"{onnx_name}.onnx"
    cfg_path = models_dir / f"{onnx_name}.onnx.json"

    if not onnx_path.exists() or onnx_path.stat().st_size == 0:
        url = f"{PIPER_VOICES_BASE}/{rel_stem}.onnx"
        logger.info("Downloading Piper voice model %s...", voice_name)
        _download_file(url, onnx_path)

    if not cfg_path.exists() or cfg_path.stat().st_size == 0:
        url = f"{PIPER_VOICES_BASE}/{rel_stem}.onnx.json"
        _download_file(url, cfg_path)

    return onnx_path, cfg_path


class TextToSpeechEngine:
    """Thread-safe local neural TTS engine using PiperVoice with MCU JARVIS DSP & streaming PCM."""

    def __init__(
        self,
        default_voice: str = "jarvis-classic",
        models_dir: Path = PIPER_MODELS_DIR,
        jarvis_fx: bool = True,
    ) -> None:
        self._default_voice = default_voice if default_voice in VOICE_CATALOG else "jarvis-classic"
        self._models_dir = models_dir
        self._jarvis_fx = bool(jarvis_fx)
        self._voices: dict[str, PiperVoice] = {}
        self._lock = threading.Lock()

    @property
    def default_voice(self) -> str:
        return self._default_voice

    def set_default_voice(self, voice_name: str) -> None:
        if voice_name in VOICE_CATALOG:
            self._default_voice = voice_name

    def set_jarvis_fx(self, enabled: bool) -> None:
        self._jarvis_fx = bool(enabled)

    def _get_voice(self, voice_name: str) -> PiperVoice:
        with self._lock:
            cached = self._voices.get(voice_name)
            if cached is not None:
                return cached
            try:
                onnx_path, cfg_path = ensure_voice_model(voice_name, self._models_dir)
            except Exception as exc:
                if voice_name == "jarvis-classic":
                    logger.warning("Failed downloading %s (%s); using local en_GB-alan-medium baseline.", voice_name, exc)
                    onnx_path, cfg_path = ensure_voice_model("en_GB-alan-medium", self._models_dir)
                else:
                    raise
            logger.info("Loading Piper voice '%s' from %s", voice_name, onnx_path.name)
            voice = PiperVoice.load(str(onnx_path), config_path=str(cfg_path))
            self._voices[voice_name] = voice
            return voice

    def synthesize_chunks(
        self,
        text: str,
        voice_name: str | None = None,
        speech_speed: float = 1.0,
        stop_event: threading.Event | None = None,
        frame_ms: int = 40,
    ) -> Iterator[tuple[bytes, int]]:
        """Yield (pcm_int16_bytes, sample_rate) slices with optional MCU JARVIS DSP & low-latency barge-in."""
        spoken = clean_text_for_speech(text)
        if not spoken:
            return

        chosen_voice = select_voice_for_text(spoken, voice_name or self._default_voice)
        try:
            voice = self._get_voice(chosen_voice)
        except Exception as exc:
            if chosen_voice != self._default_voice:
                logger.warning("Failed loading voice %s (%s); falling back to %s", chosen_voice, exc, self._default_voice)
                voice = self._get_voice(self._default_voice)
            else:
                raise

        use_fx = self._jarvis_fx or chosen_voice == "jarvis-classic"
        clamped_speed = max(0.6, min(1.8, float(speech_speed)))
        # Slight synthesis tempo compensation when pitch-shifting baritone down -1.1 semitones
        base_length = (1.0 / clamped_speed) * (0.94 if use_fx else 1.0)
        syn_cfg = SynthesisConfig(
            length_scale=round(base_length, 3),
            noise_scale=0.44 if use_fx else 0.50,
            sentence_silence=0.18,
        )

        for audio_chunk in voice.synthesize(spoken, syn_config=syn_cfg):
            if stop_event is not None and stop_event.is_set():
                break
            raw = audio_chunk.audio_int16_bytes
            rate = int(audio_chunk.sample_rate)
            if use_fx:
                raw = apply_jarvis_voice_dsp(raw, sample_rate=rate, semitone_shift=-1.1)
            frame_bytes = max(640, int(rate * (frame_ms / 1000.0)) * 2)
            for offset in range(0, len(raw), frame_bytes):
                if stop_event is not None and stop_event.is_set():
                    return
                yield raw[offset : offset + frame_bytes], rate

    def synthesize_to_wav(
        self,
        text: str,
        output_path: Path,
        voice_name: str | None = None,
        speech_speed: float = 1.0,
    ) -> Path:
        """Synthesize text directly to a mono 16-bit WAV file (with JARVIS DSP when enabled)."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        pcm_parts: list[bytes] = []
        sample_rate = 22050
        for chunk, rate in self.synthesize_chunks(text, voice_name=voice_name, speech_speed=speech_speed, frame_ms=120):
            pcm_parts.append(chunk)
            sample_rate = rate

        with wave.open(str(output_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(b"".join(pcm_parts))
        return output_path
