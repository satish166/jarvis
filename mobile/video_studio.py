"""Reference-video analyzer and automated style-matched video editor (OpenCV + PyAV).

Extracts real shot cuts, aspect ratio, color tone/contrast/saturation/warmth,
and audio beat peaks from an uploaded reference video, produces a CapCut-ready
adjustment blueprint, and can directly render a style-matched cut/color/audio
edit onto a target video on the server.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 120 * 1024 * 1024  # 120 MB safety cap


def _sanitize_filename(name: str, default_ext: str = ".mp4") -> str:
    base = Path(name or "clip").name
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in base).strip("._")
    if not cleaned:
        cleaned = f"clip_{uuid.uuid4().hex[:8]}"
    if "." not in cleaned:
        cleaned = f"{cleaned}{default_ext}"
    return cleaned


def _aspect_label(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "Unknown"
    ratio = width / float(height)
    if abs(ratio - 9.0 / 16.0) < 0.12:
        return "9:16 Vertical (Reels/Shorts/CapCut)"
    if abs(ratio - 16.0 / 9.0) < 0.15:
        return "16:9 Widescreen"
    if abs(ratio - 1.0) < 0.12:
        return "1:1 Square"
    if ratio < 1.0:
        return f"Portrait ({width}x{height})"
    return f"Landscape ({width}x{height})"


@dataclass
class VideoEditBlueprint:
    ref_file: str
    width: int
    height: int
    fps: float
    duration_s: float
    aspect_label: str
    cut_timestamps_s: list[float] = field(default_factory=list)
    segment_durations_s: list[float] = field(default_factory=list)
    avg_cut_duration_s: float = 2.0
    pacing_style: str = "Balanced Narrative"
    mean_luma: float = 128.0
    contrast_std: float = 48.0
    saturation_mean: float = 95.0
    warmth_rb_ratio: float = 1.0
    channel_means_bgr: list[float] = field(default_factory=lambda: [128.0, 128.0, 128.0])
    color_mood: str = "Neutral Natural"
    has_audio: bool = False
    beat_peaks_s: list[float] = field(default_factory=list)
    capcut_recipe: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_audio_beats(video_path: Path, max_seconds: float = 90.0) -> tuple[bool, list[float]]:
    """Decode audio envelope with PyAV and locate rhythmic energy peaks in seconds."""
    try:
        with av.open(str(video_path)) as container:
            if not container.streams.audio:
                return False, []
            stream = container.streams.audio[0]
            resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=16000)
            chunks: list[np.ndarray] = []
            max_samples = int(max_seconds * 16000)
            collected = 0
            for frame in container.decode(stream):
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray().reshape(-1)
                    chunks.append(arr)
                    collected += arr.size
                    if collected >= max_samples:
                        break
                if collected >= max_samples:
                    break
            if not chunks:
                return False, []
            pcm = np.concatenate(chunks).astype(np.float32, copy=False)
    except Exception as exc:
        logger.debug("Audio beat extraction skipped for %s: %s", video_path.name, exc)
        return False, []

    win = 800  # 50 ms at 16 kHz
    n_win = pcm.size // win
    if n_win < 4:
        return True, []
    rms = np.sqrt(np.mean(pcm[: n_win * win].reshape(n_win, win) ** 2, axis=1) + 1e-9)
    thresh = float(np.mean(rms) + 0.65 * np.std(rms))
    peaks: list[float] = []
    min_gap_bins = 8  # >= 400 ms between beats
    last_idx = -min_gap_bins
    for idx in range(1, n_win - 1):
        if idx - last_idx < min_gap_bins:
            continue
        if rms[idx] >= thresh and rms[idx] >= rms[idx - 1] and rms[idx] >= rms[idx + 1]:
            peaks.append(round(idx * 0.05, 2))
            last_idx = idx
    return True, peaks[:48]


def analyze_reference_video(video_path: str | Path) -> VideoEditBlueprint:
    """Analyze shot cuts, color grading profile, aspect ratio, and beat peaks of a reference clip."""
    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError(f"Reference video not found: {path}")

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Unable to open reference video: {path.name}")

    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 720)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1280)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if fps <= 1.0 or fps > 120.0:
            fps = 30.0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration_s = (frame_count / fps) if frame_count > 0 else 0.0

        # Analyze ~10 frames per second so even 60s HD clips analyze in <1s
        sample_step = max(1, int(round(fps / 10.0)))
        prev_hist: np.ndarray | None = None
        cuts_s: list[float] = [0.0]
        last_cut_t = 0.0

        luma_vals: list[float] = []
        contrast_vals: list[float] = []
        sat_vals: list[float] = []
        bgr_accum = np.zeros(3, dtype=np.float64)
        sampled_n = 0

        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if idx % sample_step == 0:
                t_sec = round(idx / fps, 2)
                small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
                hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
                v_chan = hsv[:, :, 2].astype(np.float32)
                s_chan = hsv[:, :, 1].astype(np.float32)
                luma_vals.append(float(np.mean(v_chan)))
                contrast_vals.append(float(np.std(v_chan)))
                sat_vals.append(float(np.mean(s_chan)))
                bgr_accum += np.mean(small.reshape(-1, 3), axis=0)
                sampled_n += 1

                hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
                cv2.normalize(hist, hist)
                if prev_hist is not None and (t_sec - last_cut_t) >= 0.45:
                    corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
                    if corr < 0.72:
                        cuts_s.append(t_sec)
                        last_cut_t = t_sec
                prev_hist = hist
            idx += 1

        if duration_s <= 0.0 and idx > 0:
            duration_s = idx / fps
    finally:
        cap.release()

    duration_s = max(0.4, round(duration_s, 2))
    has_audio, beat_peaks = _extract_audio_beats(path)

    # Merge beat cadence when continuous single-shot clip had zero visual cuts
    if len(cuts_s) <= 1 and len(beat_peaks) >= 3:
        cuts_s = [0.0] + [b for b in beat_peaks if 0.5 < b < (duration_s - 0.35)]
    elif len(cuts_s) <= 1 and duration_s > 2.4:
        step = round(max(1.2, min(2.5, duration_s / 3.0)), 2)
        t = step
        while t < duration_s - 0.35:
            cuts_s.append(round(t, 2))
            t += step

    seg_durations: list[float] = []
    for i, start_t in enumerate(cuts_s):
        end_t = cuts_s[i + 1] if i + 1 < len(cuts_s) else duration_s
        seg_len = round(max(0.35, end_t - start_t), 2)
        seg_durations.append(seg_len)

    avg_cut = round(sum(seg_durations) / max(1, len(seg_durations)), 2)
    if avg_cut <= 1.25:
        pacing = "Fast Viral Reels Cuts"
    elif avg_cut <= 2.6:
        pacing = "Dynamic Beat-Synced Montage"
    else:
        pacing = "Smooth Cinematic Pacing"

    mean_luma = round(float(np.mean(luma_vals)) if luma_vals else 128.0, 1)
    contrast_std = round(float(np.mean(contrast_vals)) if contrast_vals else 48.0, 1)
    sat_mean = round(float(np.mean(sat_vals)) if sat_vals else 95.0, 1)
    bgr_mean = (bgr_accum / max(1, sampled_n)).tolist() if sampled_n else [128.0, 128.0, 128.0]
    warmth = round(float(bgr_mean[2]) / max(12.0, float(bgr_mean[0])), 2)

    if mean_luma < 92.0 and warmth < 1.0:
        mood = "Moody Cool Dark Contrast"
    elif warmth >= 1.15:
        mood = "Warm Golden Film"
    elif sat_mean >= 125.0:
        mood = "Vibrant Punchy Color"
    elif contrast_std >= 58.0:
        mood = "High-Contrast Editorial"
    else:
        mood = "Clean Natural Tone"

    # Translate metrics directly into CapCut UI adjustment cues (-50..+50 scale)
    cc_bright = int(round(max(-35, min(35, (mean_luma - 125.0) * 0.45))))
    cc_contrast = int(round(max(-30, min(40, (contrast_std - 46.0) * 0.85))))
    cc_sat = int(round(max(-35, min(40, (sat_mean - 95.0) * 0.45))))
    cc_temp = int(round(max(-35, min(35, (warmth - 1.0) * 55.0))))
    aspect_lbl = _aspect_label(width, height)

    recipe = [
        f"Ratio -> {aspect_lbl.split(' ')[0]} ({width}x{height} @ {fps:.0f}fps)",
        f"Cut Cadence -> {len(seg_durations)} clips, avg {avg_cut:.2f}s ({pacing})",
        f"CapCut Adjust -> Brightness {cc_bright:+d}, Contrast {cc_contrast:+d}, Saturation {cc_sat:+d}, Temp {cc_temp:+d} ({mood})",
        "Transitions -> Subtle beat punch zoom at each cut point",
    ]
    if has_audio:
        recipe.append(f"Audio Sync -> {len(beat_peaks)} detected energy/beat peaks in reference track")

    return VideoEditBlueprint(
        ref_file=path.name,
        width=width,
        height=height,
        fps=round(fps, 2),
        duration_s=duration_s,
        aspect_label=aspect_lbl,
        cut_timestamps_s=cuts_s,
        segment_durations_s=seg_durations,
        avg_cut_duration_s=avg_cut,
        pacing_style=pacing,
        mean_luma=mean_luma,
        contrast_std=contrast_std,
        saturation_mean=sat_mean,
        warmth_rb_ratio=warmth,
        channel_means_bgr=[round(float(x), 1) for x in bgr_mean],
        color_mood=mood,
        has_audio=has_audio,
        beat_peaks_s=beat_peaks,
        capcut_recipe=recipe,
    )


def _center_crop_resize(frame: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    h, w = frame.shape[:2]
    if w == out_w and h == out_h:
        return frame
    src_ratio = w / float(h)
    dst_ratio = out_w / float(out_h)
    if src_ratio > dst_ratio:
        new_w = max(2, int(round(h * dst_ratio)))
        x0 = max(0, (w - new_w) // 2)
        cropped = frame[:, x0 : x0 + new_w]
    else:
        new_h = max(2, int(round(w / dst_ratio)))
        y0 = max(0, (h - new_h) // 2)
        cropped = frame[y0 : y0 + new_h, :]
    interp = cv2.INTER_AREA if (cropped.shape[1] > out_w or cropped.shape[0] > out_h) else cv2.INTER_LINEAR
    return cv2.resize(cropped, (out_w, out_h), interpolation=interp)


def _apply_style_grade(
    frame: np.ndarray,
    blueprint: VideoEditBlueprint,
    zoom_factor: float = 1.0,
) -> np.ndarray:
    """Apply reference-matched color temperature, contrast, saturation, and punch zoom."""
    out = frame
    if zoom_factor > 1.002:
        h, w = out.shape[:2]
        cw = max(16, int(round(w / zoom_factor)))
        ch = max(16, int(round(h / zoom_factor)))
        x0 = max(0, (w - cw) // 2)
        y0 = max(0, (h - ch) // 2)
        out = cv2.resize(out[y0 : y0 + ch, x0 : x0 + cw], (w, h), interpolation=cv2.INTER_LINEAR)

    # Soft channel warmth/balance blend toward reference BGR balance + contrast + saturation
    ref_b, ref_g, ref_r = blueprint.channel_means_bgr
    cur_means = np.mean(out.reshape(-1, 3), axis=0)
    gain_b = float(np.clip((ref_b + 24.0) / max(24.0, float(cur_means[0]) + 24.0), 0.82, 1.22))
    gain_g = float(np.clip((ref_g + 24.0) / max(24.0, float(cur_means[1]) + 24.0), 0.85, 1.18))
    gain_r = float(np.clip((ref_r + 24.0) / max(24.0, float(cur_means[2]) + 24.0), 0.82, 1.22))

    # Blend 55% toward exact match so original skin tones/exposure stay believable
    gains = np.array(
        [1.0 + 0.55 * (gain_b - 1.0), 1.0 + 0.55 * (gain_g - 1.0), 1.0 + 0.55 * (gain_r - 1.0)],
        dtype=np.float32,
    )
    graded = np.clip(out.astype(np.float32) * gains, 0.0, 255.0)

    # Contrast & saturation nudge
    cur_std = float(np.std(graded))
    if cur_std > 6.0:
        alpha = float(np.clip(1.0 + 0.45 * ((blueprint.contrast_std / cur_std) - 1.0), 0.88, 1.24))
        mean_val = float(np.mean(graded))
        graded = np.clip((graded - mean_val) * alpha + mean_val, 0.0, 255.0)

    hsv = cv2.cvtColor(graded.astype(np.uint8), cv2.COLOR_BGR2HSV).astype(np.float32)
    cur_sat = float(np.mean(hsv[:, :, 1]))
    if cur_sat > 4.0:
        sat_mult = float(np.clip(1.0 + 0.45 * ((blueprint.saturation_mean / cur_sat) - 1.0), 0.78, 1.32))
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * sat_mult, 0.0, 255.0)
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)


def _encode_bgr_frames_to_mp4(
    frames_iter: Any,
    out_path: Path,
    out_w: int,
    out_h: int,
    out_fps: float,
) -> str:
    """Encode BGR numpy frames to H.264/MPEG4 MP4 cleanly using PyAV without deprecation warnings."""
    codec_used = "mpeg4"
    frames_list = list(frames_iter)
    for candidate_codec in ("libx264", "mpeg4"):
        try:
            with av.open(str(out_path), mode="w") as container:
                stream = container.add_stream(candidate_codec, rate=int(round(out_fps)))
                stream.cctx.width = out_w
                stream.cctx.height = out_h
                stream.cctx.pix_fmt = "yuv420p"

                for styled in frames_list:
                    rgb = cv2.cvtColor(styled, cv2.COLOR_BGR2RGB)
                    vframe = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                    for pkt in stream.encode(vframe):
                        container.mux(pkt)
                for pkt in stream.encode():
                    container.mux(pkt)
            codec_used = candidate_codec
            return codec_used
        except Exception as exc:
            logger.debug("Codec %s unavailable (%s); trying next.", candidate_codec, exc)
    if not out_path.is_file():
        raise RuntimeError("Failed to encode rendered video stream.")
    return codec_used


def _mux_audio_into_mp4(
    raw_video_path: Path,
    audio_source_path: Path | None,
    final_output_path: Path,
    target_duration_s: float,
) -> bool:
    """Remux encoded H264/MPEG4 video + AAC audio cleanly using PyAV (no external ffmpeg CLI required)."""
    if audio_source_path is None or not audio_source_path.is_file():
        return False

    try:
        with av.open(str(audio_source_path)) as ain:
            if not ain.streams.audio:
                return False
            with av.open(str(raw_video_path)) as vin, av.open(str(final_output_path), mode="w") as out:
                v_in = vin.streams.video[0]
                v_out = out.add_stream(v_in.codec_context.name, rate=v_in.average_rate or 30)
                v_out.cctx.width = v_in.width
                v_out.cctx.height = v_in.height
                v_out.cctx.pix_fmt = "yuv420p"

                a_in = ain.streams.audio[0]
                a_out = out.add_stream("aac", rate=44100)
                a_out.layout = "stereo"
                resampler = av.audio.resampler.AudioResampler(format="fltp", layout="stereo", rate=44100)

                for frame in vin.decode(v_in):
                    for pkt in v_out.encode(frame):
                        out.mux(pkt)
                for pkt in v_out.encode():
                    out.mux(pkt)

                max_samples = int(max(0.5, target_duration_s) * 44100)
                written = 0
                for aframe in ain.decode(a_in):
                    for rframe in resampler.resample(aframe):
                        if written >= max_samples:
                            break
                        written += rframe.samples
                        for pkt in a_out.encode(rframe):
                            out.mux(pkt)
                    if written >= max_samples:
                        break
                for pkt in a_out.encode():
                    out.mux(pkt)
        return final_output_path.is_file() and final_output_path.stat().st_size > 1024
    except Exception as exc:
        logger.warning("PyAV audio mux failed (%s); preserving video-only render.", exc)
        return False


def default_blueprint() -> VideoEditBlueprint:
    """Smart vertical 9:16 highlight blueprint used when user drops raw clips without a reference video."""
    return VideoEditBlueprint(
        ref_file="auto_reels_blueprint",
        width=720,
        height=1280,
        fps=30.0,
        duration_s=12.0,
        aspect_label="9:16 Vertical (Reels/Shorts/CapCut)",
        cut_timestamps_s=[0.0, 1.5, 3.0, 4.5, 6.0, 7.5, 9.0, 10.5],
        segment_durations_s=[1.5, 1.5, 1.5, 1.5, 1.5, 1.5, 1.5, 1.5],
        avg_cut_duration_s=1.5,
        pacing_style="Dynamic Beat-Synced Montage",
        mean_luma=126.0,
        contrast_std=52.0,
        saturation_mean=110.0,
        warmth_rb_ratio=1.04,
        channel_means_bgr=[124.0, 126.0, 130.0],
        color_mood="Vibrant Natural Contrast",
        has_audio=False,
        beat_peaks_s=[],
        capcut_recipe=[
            "Ratio -> 9:16 Vertical Reels default (no reference uploaded)",
            "Cut Cadence -> 1.5s highlight montage prioritizing sharpest dynamic clips",
        ],
    )


def evaluate_candidate_clip(
    src_path: Path,
    blueprint: VideoEditBlueprint,
    out_w: int,
    out_h: int,
    max_frames: int = 900,
) -> dict[str, Any]:
    """Crop a candidate clip to target ratio and score sharpness, action motion, exposure, and style fit."""
    cap = cv2.VideoCapture(str(src_path))
    if not cap.isOpened():
        raise ValueError(f"Unable to open target video: {src_path.name}")

    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if src_fps <= 1.0 or src_fps > 120.0:
            src_fps = 30.0

        src_frames: list[np.ndarray] = []
        frame_scores: list[float] = []
        sharp_vals: list[float] = []
        motion_vals: list[float] = []
        light_vals: list[float] = []
        prev_gray: np.ndarray | None = None

        while len(src_frames) < max_frames:
            ok, fr = cap.read()
            if not ok or fr is None:
                break
            cropped = _center_crop_resize(fr, out_w, out_h)
            src_frames.append(cropped)

            # Evaluate quality every 4th frame cleanly for fast scoring
            if len(src_frames) % 4 == 1:
                tiny = cv2.resize(cropped, (160, 224) if out_h >= out_w else (224, 160), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(tiny, cv2.COLOR_BGR2GRAY)
                sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
                sharp_norm = min(100.0, sharp / 4.5)

                mean_luma = float(np.mean(gray))
                # Best exposure around midtone 95..165
                light_norm = max(15.0, 100.0 - abs(mean_luma - 128.0) * 0.72)

                if prev_gray is not None:
                    diff = float(np.mean(cv2.absdiff(gray, prev_gray)))
                    # Sweet spot motion 4..26; reward dynamic movement, lightly penalize extreme blur/shake
                    motion_norm = min(100.0, diff * 4.5) if diff <= 26.0 else max(35.0, 100.0 - (diff - 26.0) * 2.2)
                else:
                    motion_norm = 55.0
                prev_gray = gray

                composite = 0.42 * sharp_norm + 0.33 * motion_norm + 0.25 * light_norm
                sharp_vals.append(sharp_norm)
                motion_vals.append(motion_norm)
                light_vals.append(light_norm)
                frame_scores.append(composite)
            else:
                frame_scores.append(frame_scores[-1] if frame_scores else 60.0)
    finally:
        cap.release()

    if not src_frames:
        raise ValueError(f"Target video {src_path.name} contained zero readable frames.")

    total_n = len(src_frames)
    dur_s = round(total_n / src_fps, 2)
    win_len = max(8, min(total_n, int(round(max(1.2, blueprint.avg_cut_duration_s) * src_fps))))

    best_start = 0
    best_win_score = -1.0
    if total_n > win_len:
        step = max(1, win_len // 4)
        for st in range(0, total_n - win_len + 1, step):
            avg_s = sum(frame_scores[st : st + win_len]) / win_len
            if avg_s > best_win_score:
                best_win_score = avg_s
                best_start = st
    else:
        best_win_score = sum(frame_scores) / max(1, len(frame_scores))

    avg_sharp = round(float(np.mean(sharp_vals)) if sharp_vals else 55.0, 1)
    avg_motion = round(float(np.mean(motion_vals)) if motion_vals else 55.0, 1)
    avg_light = round(float(np.mean(light_vals)) if light_vals else 65.0, 1)
    overall = round(min(99.0, max(20.0, 0.45 * best_win_score + 0.55 * (sum(frame_scores) / max(1, len(frame_scores))))), 1)

    if overall >= 78.0:
        verdict = "Top Pick • Sharp & Dynamic"
    elif overall >= 62.0:
        verdict = "Good Shot • Balanced Lighting"
    elif overall >= 46.0:
        verdict = "Usable Cut • Subtle Motion"
    else:
        verdict = "Low Light / Soft Focus"

    return {
        "file": src_path.name,
        "path": src_path,
        "fps": src_fps,
        "frames": src_frames,
        "score": overall,
        "sharpness": avg_sharp,
        "motion": avg_motion,
        "lighting": avg_light,
        "verdict": verdict,
        "duration_s": dur_s,
        "best_start_idx": best_start,
        "best_end_idx": min(total_n, best_start + win_len),
        "best_window_s": [round(best_start / src_fps, 2), round(min(total_n, best_start + win_len) / src_fps, 2)],
    }


def render_matched_edit_multi(
    target_paths: list[str | Path],
    blueprint: VideoEditBlueprint | dict[str, Any] | None,
    output_path: str | Path,
    reference_audio_path: str | Path | None = None,
    use_reference_audio: bool = False,
    export_best_clips: bool = True,
) -> dict[str, Any]:
    """Rank 1..N raw clips by visual quality, auto-crop best segments into final edit + individual editable clips."""
    if not target_paths:
        raise ValueError("Please upload at least 1 raw target video.")

    t0 = time.perf_counter()
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    bp = (
        default_blueprint()
        if blueprint is None
        else (VideoEditBlueprint(**blueprint) if isinstance(blueprint, dict) else blueprint)
    )

    if bp.height > bp.width:
        out_w, out_h = 720, 1280
    elif bp.width == bp.height:
        out_w, out_h = 720, 720
    else:
        out_w, out_h = 1280, 720
    out_w -= out_w % 2
    out_h -= out_h % 2
    out_fps = round(min(30.0, max(20.0, bp.fps or 30.0)), 2)

    candidates = [evaluate_candidate_clip(Path(p), bp, out_w, out_h, max_frames=900) for p in target_paths]
    candidates.sort(key=lambda c: c["score"], reverse=True)

    # Export individual best-cropped clips so the user can also edit any clip manually in CapCut/VN
    rankings_summary: list[dict[str, Any]] = []
    if export_best_clips:
        for rank_idx, cand in enumerate(candidates[:6], start=1):
            st = cand["best_start_idx"]
            en = cand["best_end_idx"]
            graded_clip = [_apply_style_grade(cand["frames"][i], bp, zoom_factor=1.0) for i in range(st, en)]
            clip_name = f"clip_rank{rank_idx}_{Path(cand['file']).stem}_{int(time.time())}.mp4"
            clip_out = out.parent / clip_name
            tmp_clip = clip_out.with_name(f".tmp_{clip_out.stem}.mp4")
            _encode_bgr_frames_to_mp4(graded_clip, tmp_clip, out_w, out_h, out_fps)
            clip_dur = len(graded_clip) / out_fps
            if not _mux_audio_into_mp4(tmp_clip, cand["path"], clip_out, clip_dur):
                tmp_clip.replace(clip_out)
            elif tmp_clip.exists():
                tmp_clip.unlink(missing_ok=True)
            rankings_summary.append({
                "rank": rank_idx,
                "file": cand["file"],
                "score": cand["score"],
                "verdict": cand["verdict"],
                "sharpness": cand["sharpness"],
                "motion": cand["motion"],
                "lighting": cand["lighting"],
                "best_window_s": cand["best_window_s"],
                "cropped_file": clip_name,
            })
    else:
        for rank_idx, cand in enumerate(candidates, start=1):
            rankings_summary.append({
                "rank": rank_idx,
                "file": cand["file"],
                "score": cand["score"],
                "verdict": cand["verdict"],
                "sharpness": cand["sharpness"],
                "motion": cand["motion"],
                "lighting": cand["lighting"],
                "best_window_s": cand["best_window_s"],
                "cropped_file": "",
            })

    # Assemble final reference-paced montage picking strongest clips prominently
    active_pool = [c for c in candidates if c["score"] >= 42.0] or candidates[:1]
    total_avail_dur = sum(c["duration_s"] for c in active_pool)
    desired_dur = min(max(1.5, bp.duration_s), max(2.0, total_avail_dur * 1.1), 45.0)
    desired_frames = max(12, int(round(desired_dur * out_fps)))

    seg_durs = bp.segment_durations_s or [1.5]
    rendered_bgr: list[np.ndarray] = []
    cut_boundaries: set[int] = {0}
    cur_out = 0
    seg_idx = 0

    while cur_out < desired_frames:
        cand = active_pool[seg_idx % len(active_pool)]
        frames = cand["frames"]
        c_fps = cand["fps"]
        c_len = len(frames)
        seg_sec = seg_durs[seg_idx % len(seg_durs)]
        seg_frames = max(6, min(int(round(seg_sec * out_fps)), desired_frames - cur_out))

        # Anchor inside the highest-scored highlight window first, then diversify
        if seg_idx < len(active_pool):
            start_idx = cand["best_start_idx"]
        else:
            anchor_ratio = ((seg_idx * 0.6180339) % 1.0)
            start_idx = int(anchor_ratio * max(0, c_len - 2))

        cut_boundaries.add(cur_out)
        for k in range(seg_frames):
            src_i = (start_idx + int(round(k * (c_fps / out_fps)))) % c_len
            zoom = 1.045 - 0.007 * k if k <= 5 else 1.0
            rendered_bgr.append(_apply_style_grade(frames[src_i], bp, zoom_factor=zoom))
            cur_out += 1
        seg_idx += 1

    tmp_video = out.with_name(f".tmp_{out.stem}.mp4")
    codec_used = _encode_bgr_frames_to_mp4(rendered_bgr, tmp_video, out_w, out_h, out_fps)

    audio_src: Path | None = (
        Path(reference_audio_path)
        if use_reference_audio and reference_audio_path
        else active_pool[0]["path"]
    )
    actual_dur = len(rendered_bgr) / out_fps
    muxed = _mux_audio_into_mp4(tmp_video, audio_src, out, actual_dur)
    if not muxed:
        tmp_video.replace(out)
    elif tmp_video.exists():
        tmp_video.unlink(missing_ok=True)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "ok": True,
        "output_file": out.name,
        "output_path": str(out),
        "width": out_w,
        "height": out_h,
        "fps": out_fps,
        "duration_s": round(actual_dur, 2),
        "frames_rendered": len(rendered_bgr),
        "segments_matched": len(cut_boundaries),
        "clips_evaluated": len(candidates),
        "audio_source": "reference" if (muxed and use_reference_audio) else ("target" if muxed else "none"),
        "codec": codec_used,
        "render_ms": elapsed_ms,
        "color_mood": bp.color_mood,
        "pacing_style": bp.pacing_style,
        "rankings": rankings_summary,
    }


def render_matched_edit(
    target_path: str | Path,
    blueprint: VideoEditBlueprint | dict[str, Any] | None,
    output_path: str | Path,
    reference_audio_path: str | Path | None = None,
    use_reference_audio: bool = False,
) -> dict[str, Any]:
    """Single-clip convenience wrapper delegating to multi-clip highlight matcher."""
    return render_matched_edit_multi(
        target_paths=[target_path],
        blueprint=blueprint,
        output_path=output_path,
        reference_audio_path=reference_audio_path,
        use_reference_audio=use_reference_audio,
        export_best_clips=False,
    )
