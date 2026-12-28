"""Tony Stark holographic Air Mouse mapper: hand kinematics -> smooth cursor, pinch click & scroll."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from vision.hand_tracking import HandKinematics


@dataclass(frozen=True)
class AirMouseFrame:
    """Output frame produced by AirMouseController from a single hand kinematics reading."""

    active: bool
    norm_x: float
    norm_y: float
    event: str  # move | left_down | left_drag | left_up | right_click | scroll_up | scroll_down | clutch | idle
    left_pressed: bool
    scroll_steps: int = 0
    pinch_ratio: float = 1.0


class AirMouseController:
    """Adaptive velocity EMA pointer filter + pinch-hysteresis click/drag/scroll controller."""

    def __init__(
        self,
        sensitivity: float = 0.65,
        margin_x: float = 0.16,
        margin_top: float = 0.14,
        margin_bottom: float = 0.26,
    ) -> None:
        self._sensitivity = max(0.2, min(1.0, float(sensitivity)))
        self._margin_x = margin_x
        self._margin_top = margin_top
        self._margin_bottom = margin_bottom
        self._smooth_x = 0.5
        self._smooth_y = 0.5
        self._has_pos = False
        self._left_down = False
        self._last_right_click_at = float("-inf")
        self._prev_scroll_y: float | None = None

    def set_sensitivity(self, sensitivity: float) -> None:
        self._sensitivity = max(0.2, min(1.0, float(sensitivity)))

    def reset(self) -> None:
        self._has_pos = False
        self._left_down = False
        self._prev_scroll_y = None

    def _map_to_screen(self, raw_x: float, raw_y: float) -> tuple[float, float]:
        span_x = max(0.2, 1.0 - 2.0 * self._margin_x)
        span_y = max(0.2, 1.0 - self._margin_top - self._margin_bottom)
        nx = (raw_x - self._margin_x) / span_x
        ny = (raw_y - self._margin_top) / span_y
        return max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny))

    def process_kinematics(
        self,
        kinematics: HandKinematics | None,
        pose_name: str = "none",
        now: float | None = None,
    ) -> AirMouseFrame:
        """Convert normalized hand kinematics into smooth cursor, pinch click, drag, and scroll events."""
        ts = time.monotonic() if now is None else now
        if kinematics is None:
            self._prev_scroll_y = None
            was_down = self._left_down
            self._left_down = False
            return AirMouseFrame(
                active=False,
                norm_x=self._smooth_x,
                norm_y=self._smooth_y,
                event="left_up" if was_down else "idle",
                left_pressed=False,
            )

        # Open Palm acts as an air-clutch (freezes pointer so hand can reposition comfortably)
        if pose_name == "open_palm":
            self._prev_scroll_y = None
            was_down = self._left_down
            self._left_down = False
            return AirMouseFrame(
                active=True,
                norm_x=self._smooth_x,
                norm_y=self._smooth_y,
                event="left_up" if was_down else "clutch",
                left_pressed=False,
                pinch_ratio=kinematics.pinch_index_ratio,
            )

        idx_x, idx_y = kinematics.index_tip
        target_x, target_y = self._map_to_screen(idx_x, idx_y)

        # Adaptive velocity EMA smoothing + tiny jitter deadzone
        if not self._has_pos:
            self._smooth_x = target_x
            self._smooth_y = target_y
            self._has_pos = True
        else:
            dist = math.hypot(target_x - self._smooth_x, target_y - self._smooth_y)
            if dist >= 0.0022:
                base_min = 0.14 + 0.10 * self._sensitivity
                base_max = 0.55 + 0.22 * self._sensitivity
                speed_factor = min(1.0, dist / 0.12)
                alpha = base_min + (base_max - base_min) * speed_factor
                self._smooth_x += alpha * (target_x - self._smooth_x)
                self._smooth_y += alpha * (target_y - self._smooth_y)

        pinch_idx = kinematics.pinch_index_ratio
        pinch_mid = kinematics.pinch_middle_ratio
        idx_ext, mid_ext, ring_ext, pinky_ext = kinematics.finger_states

        # Scroll gesture: two fingers up, ring/pinky down, not pinching
        if idx_ext and mid_ext and not ring_ext and not pinky_ext and pinch_idx > 0.58:
            scroll_steps = 0
            event = "move"
            if self._prev_scroll_y is not None:
                dy = idx_y - self._prev_scroll_y
                if abs(dy) >= 0.025:
                    scroll_steps = -1 if dy < 0 else 1
                    self._prev_scroll_y = idx_y
                    event = "scroll_up" if scroll_steps < 0 else "scroll_down"
            else:
                self._prev_scroll_y = idx_y
            return AirMouseFrame(
                active=True,
                norm_x=self._smooth_x,
                norm_y=self._smooth_y,
                event=event,
                left_pressed=self._left_down,
                scroll_steps=scroll_steps,
                pinch_ratio=pinch_idx,
            )
        self._prev_scroll_y = None

        # Thumb + Index pinch hysteresis -> Left Click & Drag (wide band prevents drops mid-drag)
        pinch_press_thresh = 0.40 + 0.06 * self._sensitivity
        pinch_release_thresh = pinch_press_thresh + 0.18
        event = "move"

        if not self._left_down and pinch_idx <= pinch_press_thresh:
            self._left_down = True
            event = "left_down"
        elif self._left_down and pinch_idx >= pinch_release_thresh:
            self._left_down = False
            event = "left_up"
        elif self._left_down:
            event = "left_drag"
        elif pinch_mid <= pinch_press_thresh and (ts - self._last_right_click_at) >= 0.7:
            self._last_right_click_at = ts
            event = "right_click"

        return AirMouseFrame(
            active=True,
            norm_x=self._smooth_x,
            norm_y=self._smooth_y,
            event=event,
            left_pressed=self._left_down,
            pinch_ratio=pinch_idx,
        )
