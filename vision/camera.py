"""Explicit user-controlled OpenCV webcam capture (never runs silently in background)."""

from __future__ import annotations

import logging
import platform
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger("jarvis.vision.camera")


class CameraManager:
    """Manages explicit on-demand webcam capture via OpenCV."""

    def __init__(self, device_index: int = 0) -> None:
        self._device_index = device_index
        self._cap: cv2.VideoCapture | None = None

    @staticmethod
    def list_available_devices() -> list[str]:
        if platform.system() != "Windows":
            return sorted(str(p) for p in Path("/dev").glob("video*"))
        found: list[str] = []
        for idx in range(3):
            cap = cv2.VideoCapture(idx, getattr(cv2, "CAP_DSHOW", 0))
            if cap and cap.isOpened():
                found.append(f"Camera {idx}")
            if cap:
                cap.release()
        return found

    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def open(self, device_source: str | int | None = None) -> tuple[bool, str]:
        """Explicitly open local /dev/video* webcam or user-configured IP camera URL."""
        if device_source is not None and not isinstance(device_source, str):
            self._device_index = int(device_source)
            target: str | int = self._device_index
            is_network = False
        elif isinstance(device_source, str) and device_source.strip().lower() not in ("", "auto"):
            cleaned = device_source.strip()
            is_network = cleaned.startswith(("http://", "https://", "rtsp://"))
            if cleaned.isdigit():
                self._device_index = int(cleaned)
                target = self._device_index
            else:
                target = cleaned
        else:
            target = self._device_index
            is_network = False

        if self.is_open():
            return True, "Camera already active."

        if not is_network and isinstance(target, int) and not self.list_available_devices():
            return False, "No camera device (/dev/video*) connected."

        cap = cv2.VideoCapture(target)
        if not cap or not cap.isOpened():
            if cap:
                cap.release()
            return False, f"Unable to open camera source '{target}'."

        if not is_network:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_FPS, 24)
        self._cap = cap
        logger.info("Camera opened explicitly (source=%s)", target)
        return True, f"Camera active ({target})."

    def read_rgb_frame(self) -> np.ndarray | None:
        """Read a single mirrored RGB frame if camera is open."""
        if not self.is_open() or self._cap is None:
            return None
        ok, bgr = self._cap.read()
        if not ok or bgr is None:
            return None
        flipped = cv2.flip(bgr, 1)
        return cv2.cvtColor(flipped, cv2.COLOR_BGR2RGB)

    def release(self) -> None:
        """Immediately release webcam hardware so no background capture continues."""
        if self._cap is not None:
            self._cap.release()
            self._cap = None
            logger.info("Camera released.")
