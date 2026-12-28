"""MediaPipe HandLandmarker extraction, landmark drawing, and pose classification."""

from __future__ import annotations

import logging
import math
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision

from config.settings import DATA_DIR

logger = logging.getLogger("jarvis.vision.hands")

HAND_MODEL_PATH = DATA_DIR / "models" / "vision" / "hand_landmarker.task"
HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
)

# MediaPipe 21-landmark hand skeleton edges
HAND_CONNECTIONS: tuple[tuple[int, int], ...] = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
)


@dataclass(frozen=True)
class HandKinematics:
    """Extracted landmark points and scale-invariant pinch metrics for gestures & Air Mouse."""

    wrist_x: float
    wrist_y: float
    index_tip: tuple[float, float]
    thumb_tip: tuple[float, float]
    middle_tip: tuple[float, float]
    pinch_index_ratio: float
    pinch_middle_ratio: float
    finger_states: tuple[bool, bool, bool, bool]


@dataclass(frozen=True)
class HandDetectionResult:
    """Result from running hand landmark detection and pose classification."""

    pose_name: str
    wrist_x: float | None
    wrist_y: float | None
    annotated_rgb: np.ndarray
    kinematics: HandKinematics | None = None


def extract_hand_kinematics(landmarks: Sequence[object]) -> HandKinematics | None:
    """Compute normalized coordinates and scale-invariant thumb/finger pinch ratios."""
    if len(landmarks) < 21:
        return None

    def pt(idx: int) -> tuple[float, float]:
        lm = landmarks[idx]
        return float(getattr(lm, "x")), float(getattr(lm, "y"))

    wrist = pt(0)
    thumb_tip = pt(4)
    index_tip = pt(8)
    middle_mcp = pt(9)
    middle_tip = pt(12)

    palm_scale = max(0.05, math.hypot(middle_mcp[0] - wrist[0], middle_mcp[1] - wrist[1]))
    pinch_idx = math.hypot(thumb_tip[0] - index_tip[0], thumb_tip[1] - index_tip[1]) / palm_scale
    pinch_mid = math.hypot(thumb_tip[0] - middle_tip[0], thumb_tip[1] - middle_tip[1]) / palm_scale

    finger_states = (
        pt(8)[1] < pt(6)[1] - 0.02,
        pt(12)[1] < pt(10)[1] - 0.02,
        pt(16)[1] < pt(14)[1] - 0.02,
        pt(20)[1] < pt(18)[1] - 0.02,
    )
    return HandKinematics(
        wrist_x=wrist[0],
        wrist_y=wrist[1],
        index_tip=index_tip,
        thumb_tip=thumb_tip,
        middle_tip=middle_tip,
        pinch_index_ratio=pinch_idx,
        pinch_middle_ratio=pinch_mid,
        finger_states=finger_states,
    )


def ensure_hand_landmarker_model(model_path: Path = HAND_MODEL_PATH) -> Path:
    """Ensure MediaPipe hand_landmarker.task exists locally."""
    if model_path.exists() and model_path.stat().st_size > 0:
        return model_path
    model_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = model_path.with_suffix(".task.tmp")
    logger.info("Downloading MediaPipe hand_landmarker.task...")
    req = urllib.request.Request(HAND_MODEL_URL, headers={"User-Agent": "JARVIS-Vision/1.0"})
    with urllib.request.urlopen(req, timeout=30.0) as resp, tmp.open("wb") as fh:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fh.write(chunk)
    tmp.replace(model_path)
    return model_path


def classify_hand_landmarks(landmarks: Sequence[object]) -> str:
    """Classify 21 normalized MediaPipe hand landmarks into canonical JARVIS poses."""
    if len(landmarks) < 21:
        return "none"

    def pt(idx: int) -> tuple[float, float]:
        lm = landmarks[idx]
        return float(getattr(lm, "x")), float(getattr(lm, "y"))

    wrist_x, wrist_y = pt(0)
    thumb_mcp_x, thumb_mcp_y = pt(2)
    thumb_ip_x, thumb_ip_y = pt(3)
    thumb_tip_x, thumb_tip_y = pt(4)

    # Finger extension check: tip is further from wrist/higher (smaller y) than PIP joint
    index_ext = pt(8)[1] < pt(6)[1] - 0.02
    middle_ext = pt(12)[1] < pt(10)[1] - 0.02
    ring_ext = pt(16)[1] < pt(14)[1] - 0.02
    pinky_ext = pt(20)[1] < pt(18)[1] - 0.02

    # Thumb lateral extension relative to palm width
    palm_center_x = pt(9)[0]
    thumb_lateral = abs(thumb_tip_x - palm_center_x) > abs(thumb_mcp_x - palm_center_x) + 0.04

    if index_ext and middle_ext and ring_ext and pinky_ext and thumb_lateral:
        return "open_palm"

    if index_ext and middle_ext and not ring_ext and not pinky_ext:
        return "two_fingers"

    if index_ext and not middle_ext and not ring_ext and not pinky_ext:
        return "index_point"

    # Thumbs up / thumbs down: other 4 fingers curled horizontally/inward, thumb vertical
    fingers_curled = (
        abs(pt(8)[0] - pt(5)[0]) < 0.14
        and abs(pt(12)[0] - pt(9)[0]) < 0.14
        and not index_ext
        and not middle_ext
        and not ring_ext
        and not pinky_ext
    )
    if fingers_curled:
        if thumb_tip_y < thumb_ip_y - 0.03 and thumb_tip_y < thumb_mcp_y - 0.05 and thumb_tip_y < wrist_y - 0.04:
            return "thumbs_up"
        if thumb_tip_y > thumb_ip_y + 0.03 and thumb_tip_y > thumb_mcp_y + 0.05 and thumb_tip_y > wrist_y + 0.02:
            return "thumbs_down"

    return "none"


def draw_hud_landmarks(
    rgb_frame: np.ndarray,
    landmarks: Sequence[object],
    accent_rgb: tuple[int, int, int] = (0, 229, 255),
    kinematics: HandKinematics | None = None,
) -> None:
    """Draw Stark HUD-styled neon hand skeleton, targeting reticle, & pinch beam onto RGB image."""
    h, w, _ = rgb_frame.shape
    pts: list[tuple[int, int]] = []
    for lm in landmarks:
        px = max(0, min(w - 1, int(float(getattr(lm, "x")) * w)))
        py = max(0, min(h - 1, int(float(getattr(lm, "y")) * h)))
        pts.append((px, py))

    for a, b in HAND_CONNECTIONS:
        if a < len(pts) and b < len(pts):
            cv2.line(rgb_frame, pts[a], pts[b], accent_rgb, 2, cv2.LINE_AA)

    for idx, (px, py) in enumerate(pts):
        radius = 5 if idx in (4, 8, 12, 16, 20) else 3
        color = (255, 255, 255) if idx in (4, 8, 12, 16, 20) else accent_rgb
        cv2.circle(rgb_frame, (px, py), radius, color, -1, cv2.LINE_AA)

    # Stark Holographic Index Targeting Reticle & Thumb-Index Pinch Gauge
    if len(pts) >= 21:
        idx_pt = pts[8]
        thumb_pt = pts[4]
        pinched = kinematics is not None and kinematics.pinch_index_ratio <= 0.44
        reticle_color = (0, 255, 170) if pinched else (255, 255, 255)
        cv2.circle(rgb_frame, idx_pt, 14, reticle_color, 1, cv2.LINE_AA)
        cv2.circle(rgb_frame, idx_pt, 21, accent_rgb, 1, cv2.LINE_AA)
        cv2.line(rgb_frame, thumb_pt, idx_pt, reticle_color, 2 if pinched else 1, cv2.LINE_AA)


class HandTracker:
    """MediaPipe HandLandmarker wrapper with lazy initialization and HUD drawing."""

    def __init__(self, min_confidence: float = 0.65, model_path: Path = HAND_MODEL_PATH) -> None:
        self._confidence = max(0.2, min(0.95, float(min_confidence)))
        self._model_path = model_path
        self._landmarker: mp_vision.HandLandmarker | None = None

    def set_confidence(self, confidence: float) -> None:
        clamped = max(0.2, min(0.95, float(confidence)))
        if abs(clamped - self._confidence) > 0.05:
            self._confidence = clamped
            self.close()

    def _ensure_landmarker(self) -> mp_vision.HandLandmarker:
        if self._landmarker is None:
            path = ensure_hand_landmarker_model(self._model_path)
            opts = mp_vision.HandLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(path)),
                num_hands=1,
                min_hand_detection_confidence=self._confidence,
                min_hand_presence_confidence=self._confidence,
                min_tracking_confidence=self._confidence,
            )
            self._landmarker = mp_vision.HandLandmarker.create_from_options(opts)
        return self._landmarker

    def process_rgb(
        self,
        rgb_frame: np.ndarray,
        accent_rgb: tuple[int, int, int] = (0, 229, 255),
    ) -> HandDetectionResult:
        """Detect hand landmarks, annotate RGB image, and classify static gesture pose."""
        annotated = rgb_frame.copy()
        detector = self._ensure_landmarker()
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
        result = detector.detect(mp_img)

        if not result.hand_landmarks:
            return HandDetectionResult(pose_name="none", wrist_x=None, wrist_y=None, annotated_rgb=annotated)

        landmarks = result.hand_landmarks[0]
        kinematics = extract_hand_kinematics(landmarks)
        draw_hud_landmarks(annotated, landmarks, accent_rgb=accent_rgb, kinematics=kinematics)
        pose = classify_hand_landmarks(landmarks)
        wrist_x = float(landmarks[0].x)
        wrist_y = float(landmarks[0].y)
        return HandDetectionResult(
            pose_name=pose,
            wrist_x=wrist_x,
            wrist_y=wrist_y,
            annotated_rgb=annotated,
            kinematics=kinematics,
        )

    def close(self) -> None:
        if self._landmarker is not None:
            self._landmarker.close()
            self._landmarker = None
