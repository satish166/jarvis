"""Debounced hand gesture controller mapping camera poses/swipes to JARVIS actions."""

from __future__ import annotations

import logging
import time
from collections import deque

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from automation.mouse_control import MouseDriver
from vision.air_mouse import AirMouseController, AirMouseFrame
from vision.camera import CameraManager
from vision.hand_tracking import HandKinematics, HandTracker, draw_hud_landmarks

logger = logging.getLogger("jarvis.vision.gesture")

GESTURE_LABELS: dict[str, str] = {
    "open_palm": "Open Palm (Pause/Resume)",
    "thumbs_up": "Thumbs Up (Confirm)",
    "thumbs_down": "Thumbs Down (Cancel)",
    "index_point": "Index Point (Select)",
    "two_fingers": "Two Fingers (Play/Pause)",
    "swipe_left": "Swipe Left (Prev Panel)",
    "swipe_right": "Swipe Right (Next Panel)",
}


class GestureDebounceFilter:
    """Prevents accidental repeated triggers via stability frames and cooldowns."""

    def __init__(
        self,
        sensitivity: float = 0.65,
        stability_frames: int = 3,
        cooldown_s: float = 1.6,
    ) -> None:
        self._sensitivity = max(0.2, min(1.0, float(sensitivity)))
        self._stability_frames = max(2, stability_frames)
        self._cooldown_s = max(0.6, cooldown_s)
        self._wrist_history: deque[tuple[float, float]] = deque(maxlen=8)
        self._last_pose = "none"
        self._pose_streak = 0
        self._last_fire_at: dict[str, float] = {}

    def set_sensitivity(self, sensitivity: float) -> None:
        self._sensitivity = max(0.2, min(1.0, float(sensitivity)))

    def reset(self) -> None:
        self._wrist_history.clear()
        self._last_pose = "none"
        self._pose_streak = 0

    def update(self, pose_name: str, wrist_x: float | None, now: float | None = None) -> str | None:
        """Feed one detection frame; return triggered gesture_id or None."""
        ts = time.monotonic() if now is None else now

        # 1. Swipe velocity detection (higher sensitivity -> smaller swipe distance needed)
        if wrist_x is not None:
            self._wrist_history.append((ts, wrist_x))
            swipe_threshold = 0.34 - (self._sensitivity * 0.14)  # [0.20..0.31]
            oldest_ts, oldest_x = self._wrist_history[0]
            dt = ts - oldest_ts
            if 0.08 <= dt <= 0.50:
                dx = wrist_x - oldest_x
                if abs(dx) >= swipe_threshold:
                    swipe_id = "swipe_right" if dx > 0 else "swipe_left"
                    self._wrist_history.clear()
                    last_ts = self._last_fire_at.get(swipe_id)
                    if last_ts is None or (ts - last_ts) >= self._cooldown_s:
                        self._last_fire_at[swipe_id] = ts
                        return swipe_id
        else:
            self._wrist_history.clear()

        # 2. Static pose stability check
        if pose_name == "none":
            self._last_pose = "none"
            self._pose_streak = 0
            return None

        if pose_name == self._last_pose:
            self._pose_streak += 1
        else:
            self._last_pose = pose_name
            self._pose_streak = 1

        if self._pose_streak >= self._stability_frames:
            last_ts = self._last_fire_at.get(pose_name)
            if last_ts is None or (ts - last_ts) >= self._cooldown_s:
                self._last_fire_at[pose_name] = ts
                self._pose_streak = 0
                return pose_name
        return None


class GestureController(QObject):
    """Explicitly toggled OpenCV + MediaPipe gesture loop at throttled 15 FPS."""

    camera_state_changed = Signal(bool)
    frame_ready = Signal(QPixmap)
    pose_changed = Signal(str)
    gesture_triggered = Signal(str, str)
    air_mouse_updated = Signal(object)
    air_mouse_state_changed = Signal(bool, str)
    error_occurred = Signal(str)

    def __init__(
        self,
        sensitivity: float = 0.65,
        camera: CameraManager | None = None,
        tracker: HandTracker | None = None,
        mouse_driver: MouseDriver | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._camera = camera or CameraManager()
        self._tracker = tracker or HandTracker(min_confidence=max(0.45, sensitivity))
        self._debounce = GestureDebounceFilter(sensitivity=sensitivity)
        self._air_mouse = AirMouseController(sensitivity=sensitivity)
        self._mouse_driver = mouse_driver or MouseDriver(self)
        self._air_mouse_enabled = False
        self._accent_rgb = (0, 229, 255)
        self._camera_source = "auto"
        self._enabled = False

        self._timer = QTimer(self)
        self._timer.setInterval(45)  # ~22 FPS responsive hand tracking & smooth air mouse
        self._timer.timeout.connect(self._poll_frame)
        self._mouse_driver.backend_changed.connect(
            lambda msg: self.air_mouse_state_changed.emit(self._air_mouse_enabled, msg)
        )

    def is_enabled(self) -> bool:
        return self._enabled

    def is_air_mouse_enabled(self) -> bool:
        return self._air_mouse_enabled

    @property
    def mouse_driver(self) -> MouseDriver:
        return self._mouse_driver

    def set_camera_source(self, source: str) -> None:
        self._camera_source = (source or "auto").strip() or "auto"

    def set_sensitivity(self, sensitivity: float) -> None:
        self._debounce.set_sensitivity(sensitivity)
        self._air_mouse.set_sensitivity(sensitivity)
        self._tracker.set_confidence(max(0.45, sensitivity))

    def set_accent_rgb(self, rgb: tuple[int, int, int]) -> None:
        self._accent_rgb = rgb

    def set_air_mouse_enabled(self, enabled: bool) -> tuple[bool, str]:
        self._air_mouse_enabled = bool(enabled)
        if not self._air_mouse_enabled:
            self._mouse_driver.set_left_button(False)
            self._air_mouse.reset()
            self.air_mouse_state_changed.emit(False, "Air Mouse disengaged")
            return True, "Air Mouse disabled."

        caps = self._mouse_driver.capabilities()
        self.air_mouse_state_changed.emit(True, caps.detail)
        return True, f"Air Mouse active ({caps.backend_name}: {caps.detail})."

    def enable(self, source: str | None = None) -> tuple[bool, str]:
        if source is not None:
            self.set_camera_source(source)
        if self._enabled:
            return True, "Camera already enabled."
        ok, msg = self._camera.open(self._camera_source)
        if not ok:
            self.error_occurred.emit(msg)
            self.camera_state_changed.emit(False)
            return False, msg

        self._debounce.reset()
        self._air_mouse.reset()
        self._enabled = True
        self._timer.start()
        self.camera_state_changed.emit(True)
        return True, msg

    def disable(self) -> None:
        self._timer.stop()
        self._enabled = False
        self._debounce.reset()
        self._mouse_driver.set_left_button(False)
        self._air_mouse.reset()
        self._camera.release()
        self.pose_changed.emit("Camera Off")
        self.camera_state_changed.emit(False)

    def _apply_air_mouse(self, kinematics: HandKinematics | None, pose_name: str) -> None:
        if not self._air_mouse_enabled:
            return
        frame: AirMouseFrame = self._air_mouse.process_kinematics(kinematics, pose_name=pose_name)
        if frame.active and frame.event != "clutch":
            self._mouse_driver.move_normalized(frame.norm_x, frame.norm_y)
        if frame.event == "left_down":
            self._mouse_driver.set_left_button(True)
        elif frame.event == "left_up":
            self._mouse_driver.set_left_button(False)
        elif frame.event == "right_click":
            self._mouse_driver.right_click()
        elif frame.event in ("scroll_up", "scroll_down") and frame.scroll_steps != 0:
            self._mouse_driver.scroll(frame.scroll_steps)
        self.air_mouse_updated.emit(frame)

    def process_simulated_hand(self, norm_x: float, norm_y: float, pinched: bool = False) -> AirMouseFrame:
        """Drive HUD reticle & Air Mouse kinematics from the interactive simulator pad when no camera is attached."""
        kin = HandKinematics(
            wrist_x=norm_x,
            wrist_y=min(0.98, norm_y + 0.16),
            index_tip=(norm_x, norm_y),
            thumb_tip=(norm_x + (0.015 if pinched else 0.08), norm_y + (0.015 if pinched else 0.09)),
            middle_tip=(norm_x + 0.04, norm_y + 0.06),
            pinch_index_ratio=0.22 if pinched else 0.88,
            pinch_middle_ratio=0.95,
            finger_states=(True, False, False, False),
        )
        frame = self._air_mouse.process_kinematics(kin, pose_name="index_point")
        self.air_mouse_updated.emit(frame)
        return frame

    def _poll_frame(self) -> None:
        if not self._enabled:
            return
        rgb = self._camera.read_rgb_frame()
        if rgb is None:
            return

        try:
            det = self._tracker.process_rgb(rgb, accent_rgb=self._accent_rgb)
        except Exception as exc:
            logger.error("Hand tracking frame error: %s", exc)
            self.error_occurred.emit(f"Gesture tracker error: {exc}")
            self.disable()
            return

        h, w, ch = det.annotated_rgb.shape
        qimg = QImage(det.annotated_rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
        self.frame_ready.emit(QPixmap.fromImage(qimg))

        pose_label = GESTURE_LABELS.get(det.pose_name, "Tracking..." if det.wrist_x is not None else "No Hand")
        self.pose_changed.emit(pose_label)
        self._apply_air_mouse(det.kinematics, det.pose_name)

        if not self._air_mouse_enabled or det.pose_name in ("open_palm", "thumbs_up", "thumbs_down"):
            triggered = self._debounce.update(det.pose_name, det.wrist_x)
            if triggered is not None:
                desc = GESTURE_LABELS.get(triggered, triggered)
                logger.info("Gesture triggered: %s (%s)", triggered, desc)
                self.gesture_triggered.emit(triggered, desc)

    def shutdown(self) -> None:
        self.disable()
        self._mouse_driver.shutdown()
        self._tracker.close()
