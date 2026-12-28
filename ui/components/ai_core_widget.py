"""Animated central Tony Stark JARVIS AI Core widget (QPainter HUD)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.event_manager import AssistantState
from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette


def _build_fibonacci_sphere(count: int) -> list[tuple[float, float, float]]:
    """Generate evenly distributed 3D unit sphere points once at startup."""
    points: list[tuple[float, float, float]] = []
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(count):
        y = 1.0 - (i / float(count - 1)) * 2.0
        radius = math.sqrt(max(0.0, 1.0 - y * y))
        theta = golden_angle * i
        x = math.cos(theta) * radius
        z = math.sin(theta) * radius
        points.append((x, y, z))
    return points


class AICoreWidget(QWidget):
    """Layered holographic AI core with radar reticle, orbitals, and 3D particle sphere."""

    _SPHERE_POINTS = _build_fibonacci_sphere(56)

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._state = AssistantState.IDLE
        self._phase = 0.0
        self._animations_enabled = True
        self._backdrop_cache: QPixmap | None = None
        self._cached_key: tuple[int, int, str, str] | None = None
        self._hud_meta_left = "NEURAL ENGINE"
        self._hud_meta_right = "CPU/CLOUD HYBRID"
        self._session_turns = 0
        self.setMinimumSize(220, 170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_hud_telemetry(self, left_label: str, right_label: str, turns: int) -> None:
        self._hud_meta_left = left_label
        self._hud_meta_right = right_label
        self._session_turns = turns
        self.update()

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._backdrop_cache = None
        self.update()

    def set_state(self, state: AssistantState) -> None:
        self._state = state
        self._backdrop_cache = None
        self.update()

    def state(self) -> AssistantState:
        return self._state

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = enabled
        self.update()

    def tick(self, dt: float) -> None:
        if not self._animations_enabled:
            return
        speed_map = {
            AssistantState.IDLE: 1.0,
            AssistantState.LISTENING: 1.85,
            AssistantState.THINKING: 2.75,
            AssistantState.SPEAKING: 2.25,
            AssistantState.PAUSED: 0.35,
            AssistantState.MUTED: 0.35,
        }
        self._phase += dt * speed_map.get(self._state, 1.0)
        self.update()

    def _state_colors(self) -> tuple[QColor, QColor]:
        primary = QColor(self._palette.accent_primary)
        secondary = QColor(self._palette.accent_secondary)
        is_combat = self._palette.name == "combat_red"
        if self._state == AssistantState.LISTENING:
            if is_combat:
                primary = QColor("#FF4563")
                secondary = QColor("#FF9E00")
            else:
                primary = QColor("#00F5D4")
                secondary = QColor(self._palette.accent_primary)
        elif self._state == AssistantState.THINKING:
            if is_combat:
                primary = QColor("#FF6B00")
                secondary = QColor("#FF2A4D")
            else:
                primary = QColor("#38B6FF")
                secondary = QColor("#7B61FF")
        elif self._state == AssistantState.SPEAKING:
            if is_combat:
                primary = QColor("#FF2A4D")
                secondary = QColor("#FFB020")
            else:
                primary = QColor("#00F5A0")
                secondary = QColor(self._palette.accent_primary)
        elif self._state == AssistantState.PAUSED:
            primary = QColor(self._palette.status_warn)
        elif self._state == AssistantState.MUTED:
            primary = QColor(self._palette.status_crit)
        return primary, secondary

    def _ensure_backdrop(self, w: int, h: int, primary: QColor, secondary: QColor) -> QPixmap:
        key = (w, h, self._palette.name, self._state.value)
        if self._backdrop_cache is not None and self._cached_key == key:
            return self._backdrop_cache

        pixmap = QPixmap(max(1, w), max(1, h))
        pixmap.fill(Qt.GlobalColor.transparent)
        bp = QPainter(pixmap)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx, cy = w * 0.5, h * 0.5
        radius = min(float(w), float(h)) * 0.43

        aura = QRadialGradient(QPointF(cx, cy), radius * 1.25)
        c0 = QColor(primary)
        c0.setAlpha(68 if self._state in (AssistantState.LISTENING, AssistantState.SPEAKING) else 45)
        c1 = QColor(secondary)
        c1.setAlpha(20)
        aura.setColorAt(0.0, c0)
        aura.setColorAt(0.55, c1)
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        bp.setBrush(aura)
        bp.setPen(Qt.PenStyle.NoPen)
        bp.drawEllipse(QPointF(cx, cy), radius * 1.25, radius * 1.25)

        floor_rx = radius * 1.15
        floor_ry = radius * 0.24
        floor_cy = cy + radius * 0.62
        floor_color = QColor(primary)
        floor_color.setAlpha(55)
        bp.setBrush(Qt.BrushStyle.NoBrush)
        bp.setPen(QPen(floor_color, 1.0, Qt.PenStyle.DotLine))
        bp.drawEllipse(QPointF(cx, floor_cy), floor_rx, floor_ry)
        bp.drawEllipse(QPointF(cx, floor_cy), floor_rx * 0.72, floor_ry * 0.72)

        outer_r = radius * 1.0
        tick_c = QColor(primary)
        for deg in range(0, 360, 5):
            rad = math.radians(deg)
            is_major = deg % 30 == 0
            tick_len = 8.0 if is_major else 3.5
            r_in = outer_r - tick_len
            tick_c.setAlpha(155 if is_major else 65)
            bp.setPen(QPen(tick_c, 1.4 if is_major else 0.9))
            bp.drawLine(
                QPointF(cx + math.cos(rad) * r_in, cy + math.sin(rad) * r_in),
                QPointF(cx + math.cos(rad) * outer_r, cy + math.sin(rad) * outer_r),
            )

        bp.end()
        self._backdrop_cache = pixmap
        self._cached_key = key
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        iw, ih = self.width(), self.height()
        w, h = float(iw), float(ih)
        cx, cy = w * 0.5, h * 0.5
        radius = min(w, h) * 0.43

        primary, secondary = self._state_colors()
        breath = 1.0 + 0.035 * math.sin(self._phase * 2.2)
        if self._state == AssistantState.SPEAKING:
            breath = 1.0 + 0.065 * math.sin(self._phase * 5.0)
        elif self._state == AssistantState.LISTENING:
            breath = 1.0 + 0.05 * math.sin(self._phase * 3.4)

        # 1-3. Cached atmospheric aura, perspective floor ring, and degree tick ring
        painter.drawPixmap(0, 0, self._ensure_backdrop(iw, ih, primary, secondary))
        outer_r = radius * 1.0

        # Conical radar sweep beam inside outer reticle (Ref 2)
        radar_angle = (self._phase * (32.0 if self._state == AssistantState.IDLE else 68.0)) % 360.0
        sweep_grad = QConicalGradient(QPointF(cx, cy), -radar_angle)
        sweep_lead = QColor(primary)
        sweep_lead.setAlpha(58 if self._state != AssistantState.IDLE else 30)
        sweep_fade = QColor(primary)
        sweep_fade.setAlpha(0)
        sweep_grad.setColorAt(0.0, sweep_lead)
        sweep_grad.setColorAt(0.14, sweep_fade)
        sweep_grad.setColorAt(1.0, sweep_fade)
        painter.setBrush(QBrush(sweep_grad))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPie(
            QRectF(cx - outer_r * 0.94, cy - outer_r * 0.94, outer_r * 1.88, outer_r * 1.88),
            int(-radar_angle * 16),
            50 * 16,
        )

        # Multi-pass Stark Arc Reactor turbine ring & counter-rotating HUD arcs
        rot1 = (self._phase * 22.0) % 360.0
        rot2 = (-self._phase * 34.0) % 360.0
        arc_rect1 = QRectF(cx - outer_r * 0.92, cy - outer_r * 0.92, outer_r * 1.84, outer_r * 1.84)
        for width_px, alpha in ((5.5, 42), (2.2, 195)):
            arc_c1 = QColor(primary)
            arc_c1.setAlpha(alpha)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(arc_c1, width_px, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            for start in (0, 90, 180, 270):
                painter.drawArc(arc_rect1, int((start + rot1) * 16), 44 * 16)

        arc_rect2 = QRectF(cx - outer_r * 0.78, cy - outer_r * 0.78, outer_r * 1.56, outer_r * 1.56)
        arc_c2 = QColor(secondary)
        arc_c2.setAlpha(175)
        painter.setPen(QPen(arc_c2, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        for start in (25, 145, 265):
            painter.drawArc(arc_rect2, int((start + rot2) * 16), 62 * 16)

        # Inner 6-blade Arc Reactor ring
        turbine_r = outer_r * 0.68
        turb_rect = QRectF(cx - turbine_r, cy - turbine_r, turbine_r * 2.0, turbine_r * 2.0)
        turb_c = QColor(primary)
        turb_c.setAlpha(110)
        painter.setPen(QPen(turb_c, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        turb_rot = (self._phase * 14.0) % 360.0
        for blade in range(6):
            painter.drawArc(turb_rect, int((blade * 60 + turb_rot) * 16), 34 * 16)

        # 4. Tilted holographic elliptical orbits (Ref 1)
        for tilt, speed_mult, alpha in ((-24.0, 0.9, 105), (26.0, -1.25, 85)):
            painter.save()
            painter.translate(cx, cy)
            painter.rotate(tilt)
            orbit_c = QColor(primary)
            orbit_c.setAlpha(alpha)
            painter.setPen(QPen(orbit_c, 1.0))
            rx, ry = radius * 1.12, radius * 0.34
            painter.drawEllipse(QPointF(0, 0), rx, ry)
            angle = self._phase * speed_mult
            nx = math.cos(angle) * rx
            ny = math.sin(angle) * ry
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(nx, ny), 3.0, 3.0)
            painter.restore()

        # 5. Inner glowing 3D Fibonacci neural sphere (Ref 1)
        sphere_r = radius * 0.62 * breath
        sphere_ring = QColor(primary)
        sphere_ring.setAlpha(135)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(sphere_ring, 1.6))
        painter.drawEllipse(QPointF(cx, cy), sphere_r, sphere_r)

        # Active state pulse ring
        if self._state in (AssistantState.LISTENING, AssistantState.THINKING, AssistantState.SPEAKING):
            pulse_prog = (self._phase * 0.55) % 1.0
            pulse_r = sphere_r + pulse_prog * (radius * 0.36)
            pulse_c = QColor(primary)
            pulse_c.setAlpha(int((1.0 - pulse_prog) * 160))
            painter.setPen(QPen(pulse_c, 1.8))
            painter.drawEllipse(QPointF(cx, cy), pulse_r, pulse_r)

        # Rotate & project 3D sphere constellation dots
        yaw = self._phase * 0.55
        pitch = 0.38 * math.sin(self._phase * 0.32)
        cos_y, sin_y = math.cos(yaw), math.sin(yaw)
        cos_p, sin_p = math.cos(pitch), math.sin(pitch)

        projected: list[tuple[float, float, float]] = []
        for x, y, z in self._SPHERE_POINTS:
            # Y-axis rotation
            rx = x * cos_y + z * sin_y
            rz = -x * sin_y + z * cos_y
            # X-axis tilt
            ry = y * cos_p - rz * sin_p
            fz = y * sin_p + rz * cos_p
            sx = cx + rx * sphere_r * 0.94
            sy = cy + ry * sphere_r * 0.94
            projected.append((sx, sy, fz))

        # Sparse wireframe mesh lines on front hemisphere
        line_c = QColor(primary)
        for i in range(0, len(projected), 2):
            x1, y1, z1 = projected[i]
            if z1 < -0.1:
                continue
            for j in range(i + 1, min(i + 7, len(projected))):
                x2, y2, z2 = projected[j]
                if z2 < -0.1:
                    continue
                dist_sq = (x1 - x2) ** 2 + (y1 - y2) ** 2
                if dist_sq < (sphere_r * 0.55) ** 2:
                    line_c.setAlpha(int(48 * ((z1 + z2) * 0.5 + 1.0) * 0.5))
                    painter.setPen(QPen(line_c, 0.8))
                    painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        for sx, sy, fz in projected:
            depth = (fz + 1.0) * 0.5  # [0, 1]
            dot_c = QColor("#FFFFFF" if depth > 0.78 else primary)
            dot_c.setAlpha(int(45 + 200 * depth))
            painter.setBrush(dot_c)
            painter.setPen(Qt.PenStyle.NoPen)
            dot_r = 1.1 + 1.9 * depth
            painter.drawEllipse(QPointF(sx, sy), dot_r, dot_r)

        # 6. Dark frosted core medallion behind typography for crystal contrast
        c_deep = QColor(self._palette.bg_deep)
        c_deep.setAlpha(215)
        c_mid = QColor(self._palette.bg_mid)
        c_mid.setAlpha(155)
        c_clear = QColor(self._palette.bg_mid)
        c_clear.setAlpha(0)
        medallion = QRadialGradient(QPointF(cx, cy), sphere_r * 0.62)
        medallion.setColorAt(0.0, c_deep)
        medallion.setColorAt(0.75, c_mid)
        medallion.setColorAt(1.0, c_clear)
        painter.setBrush(medallion)
        painter.drawEllipse(QPointF(cx, cy), sphere_r * 0.62, sphere_r * 0.62)

        # Core title + state readout
        title_font = QFont(DISPLAY_FONT_FAMILY.split(",")[0].strip(), max(13, int(radius * 0.16)), QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 4.0)
        painter.setFont(title_font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(
            QRectF(cx - radius * 1.1, cy - 24, radius * 2.2, 28),
            Qt.AlignmentFlag.AlignCenter,
            "JARVIS",
        )

        sub_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), max(7, int(radius * 0.085)), QFont.Weight.Bold)
        sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
        painter.setFont(sub_font)
        painter.setPen(primary)
        painter.drawText(
            QRectF(cx - radius * 1.1, cy + 4, radius * 2.2, 20),
            Qt.AlignmentFlag.AlignCenter,
            f"AI CORE • {self._state.value}",
        )

        # Corner holographic micro-readouts inside AI chamber (Ref 1 + Ref 2)
        if w >= 360 and h >= 220:
            hud_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 8)
            painter.setFont(hud_font)
            muted_c = QColor(self._palette.text_muted)
            painter.setPen(muted_c)
            painter.drawText(QRectF(8, 4, 170, 16), Qt.AlignmentFlag.AlignLeft, self._hud_meta_left)
            painter.drawText(QRectF(w - 178, 4, 170, 16), Qt.AlignmentFlag.AlignRight, self._hud_meta_right)
            painter.drawText(
                QRectF(8, h - 18, 150, 16),
                Qt.AlignmentFlag.AlignLeft,
                f"SESSION TURNS: {self._session_turns}",
            )
            painter.drawText(
                QRectF(w - 158, h - 18, 150, 16),
                Qt.AlignmentFlag.AlignRight,
                f"MODE: {self._state.value}",
            )
