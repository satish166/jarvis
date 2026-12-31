"""Sleek centered harmonic plasma ribbon + Gaussian-tapered voice waveform widget."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from core.event_manager import AssistantState
from ui.styles.theme import HudPalette, get_palette


class WaveformWidget(QWidget):
    """Floating Gaussian-tapered harmonic voice waveform with luminous spline ribbon."""

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._state = AssistantState.IDLE
        self._phase = 0.0
        self._energy = 0.16
        self._target_energy = 0.16
        self._animations_enabled = True
        self.setFixedHeight(44)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def set_state(self, state: AssistantState) -> None:
        self._state = state
        if state in (AssistantState.MUTED, AssistantState.PAUSED):
            self._target_energy = 0.04
        elif state == AssistantState.IDLE:
            self._target_energy = 0.16
        elif state == AssistantState.LISTENING:
            self._target_energy = 0.68
        elif state == AssistantState.THINKING:
            self._target_energy = 0.46
        elif state == AssistantState.SPEAKING:
            self._target_energy = 0.88
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = enabled
        self.update()

    def set_audio_level(self, level: float) -> None:
        """Accept real microphone/output RMS level (0.0 - 1.0)."""
        self._target_energy = max(0.04, min(1.0, float(level)))

    def tick(self, dt: float) -> None:
        if not self._animations_enabled:
            return
        if (
            self._state in (AssistantState.MUTED, AssistantState.PAUSED)
            and abs(self._target_energy - self._energy) < 0.005
        ):
            return
        speed = 2.4 if self._state == AssistantState.IDLE else 6.4
        if self._state == AssistantState.SPEAKING:
            speed = 8.4
        self._phase += dt * speed
        self._energy += (self._target_energy - self._energy) * 0.22
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        if w < 60:
            return
        cy = h * 0.5

        accent = QColor(self._palette.accent_primary)
        secondary = QColor(self._palette.accent_secondary)
        if self._state == AssistantState.MUTED:
            accent = QColor(self._palette.status_crit)
            secondary = QColor(self._palette.status_crit)
        elif self._state == AssistantState.PAUSED:
            accent = QColor(self._palette.status_warn)
            secondary = QColor(self._palette.status_warn)
        elif self._state == AssistantState.THINKING:
            accent = QColor("#A855F7")
            secondary = QColor(self._palette.accent_primary)

        # Keep waveform gracefully inset horizontally with faded horizon line
        margin_x = max(24.0, w * 0.11)
        span_w = max(40.0, w - 2.0 * margin_x)

        axis_grad = QLinearGradient(margin_x, cy, w - margin_x, cy)
        c_edge = QColor(accent)
        c_edge.setAlpha(0)
        c_mid = QColor(accent)
        c_mid.setAlpha(55)
        axis_grad.setColorAt(0.0, c_edge)
        axis_grad.setColorAt(0.5, c_mid)
        axis_grad.setColorAt(1.0, c_edge)
        painter.setPen(QPen(QBrush(axis_grad), 1.0))
        painter.drawLine(QPointF(margin_x, cy), QPointF(w - margin_x, cy))

        # Subtle mirrored harmonic spectrum ticks
        bar_count = 44
        max_amp = (h * 0.40) * self._energy
        for i in range(bar_count):
            t = i / float(bar_count - 1)
            x = margin_x + t * span_w
            envelope = math.sin(t * math.pi) ** 1.35
            harmonic = (
                0.55 * math.sin(t * 15.0 + self._phase)
                + 0.30 * math.cos(t * 28.0 - self._phase * 1.4)
                + 0.15 * math.sin(t * 44.0 + self._phase * 2.1)
            )
            amp = max(1.2, abs(harmonic) * max_amp * envelope)
            bar_c = QColor(accent if i % 2 == 0 else secondary)
            bar_c.setAlpha(int((32 + 125 * self._energy) * envelope))
            painter.setPen(QPen(bar_c, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(x, cy - amp), QPointF(x, cy + amp))

        # Dual overlapping luminous spline ribbons (top + mirrored inverse wave)
        steps = 88
        top_pts: list[QPointF] = []
        bot_pts: list[QPointF] = []
        for s in range(steps + 1):
            t = s / float(steps)
            x = margin_x + t * span_w
            envelope = math.sin(t * math.pi) ** 1.25
            wave = (
                0.58 * math.sin(t * 14.0 + self._phase)
                + 0.28 * math.cos(t * 25.0 - self._phase * 1.5)
                + 0.14 * math.sin(t * 39.0 + self._phase * 2.2)
            )
            y_off = wave * max_amp * 1.08 * envelope
            top_pts.append(QPointF(x, cy - abs(y_off) * 0.92 - 0.8))
            bot_pts.append(QPointF(x, cy + abs(y_off) * 0.92 + 0.8))

        ribbon = QPainterPath(top_pts[0])
        for pt in top_pts[1:]:
            ribbon.lineTo(pt)
        for pt in reversed(bot_pts):
            ribbon.lineTo(pt)
        ribbon.closeSubpath()

        fill_grad = QLinearGradient(margin_x, cy - max_amp, w - margin_x, cy + max_amp)
        f_edge = QColor(accent)
        f_edge.setAlpha(0)
        f_mid = QColor(secondary)
        f_mid.setAlpha(46 if self._state == AssistantState.IDLE else 76)
        fill_grad.setColorAt(0.0, f_edge)
        fill_grad.setColorAt(0.5, f_mid)
        fill_grad.setColorAt(1.0, f_edge)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(fill_grad))
        painter.drawPath(ribbon)

        stroke_grad = QLinearGradient(margin_x, cy, w - margin_x, cy)
        s_edge = QColor(accent)
        s_edge.setAlpha(0)
        s_mid = QColor(accent)
        s_mid.setAlpha(215)
        stroke_grad.setColorAt(0.0, s_edge)
        stroke_grad.setColorAt(0.5, s_mid)
        stroke_grad.setColorAt(1.0, s_edge)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(stroke_grad), 1.4))

        upper_path = QPainterPath(top_pts[0])
        for pt in top_pts[1:]:
            upper_path.lineTo(pt)
        lower_path = QPainterPath(bot_pts[0])
        for pt in bot_pts[1:]:
            lower_path.lineTo(pt)
        painter.drawPath(upper_path)
        painter.drawPath(lower_path)
