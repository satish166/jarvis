"""Animated voice waveform visualizer widget."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from core.event_manager import AssistantState
from ui.styles.theme import HudPalette, get_palette


class WaveformWidget(QWidget):
    """Mirrored glowing cyan voice waveform reacting to assistant state and energy."""

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._state = AssistantState.IDLE
        self._phase = 0.0
        self._energy = 0.18
        self._target_energy = 0.18
        self._animations_enabled = True
        self.setMinimumHeight(40)
        self.setMaximumHeight(52)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def set_state(self, state: AssistantState) -> None:
        self._state = state
        if state == AssistantState.MUTED or state == AssistantState.PAUSED:
            self._target_energy = 0.04
        elif state == AssistantState.IDLE:
            self._target_energy = 0.18
        elif state == AssistantState.LISTENING:
            self._target_energy = 0.65
        elif state == AssistantState.THINKING:
            self._target_energy = 0.44
        elif state == AssistantState.SPEAKING:
            self._target_energy = 0.88
        self.update()

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = enabled
        self.update()

    def set_audio_level(self, level: float) -> None:
        """Accept normalized microphone/TTS amplitude in [0.0, 1.0] (Phase 3 ready)."""
        self._target_energy = max(0.04, min(1.0, float(level)))

    def tick(self, dt: float) -> None:
        if not self._animations_enabled:
            return
        if (
            self._state in (AssistantState.MUTED, AssistantState.PAUSED)
            and abs(self._target_energy - self._energy) < 0.005
        ):
            return
        speed = 2.6 if self._state == AssistantState.IDLE else 6.2
        if self._state == AssistantState.SPEAKING:
            speed = 8.4
        self._phase += dt * speed
        self._energy += (self._target_energy - self._energy) * 0.18
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        mid_y = h * 0.5

        # Baseline glow rail
        accent = QColor(self._palette.accent_primary)
        if self._state == AssistantState.MUTED:
            accent = QColor(self._palette.status_crit)
        elif self._state == AssistantState.PAUSED:
            accent = QColor(self._palette.status_warn)

        rail = QColor(accent)
        rail.setAlpha(48)
        painter.setPen(QPen(rail, 1.0))
        painter.drawLine(QPointF(8.0, mid_y), QPointF(w - 8.0, mid_y))

        # Mirrored frequency bars + smooth harmonic envelope
        bar_count = max(28, min(64, int(w // 9)))
        margin_x = 12.0
        usable_w = max(40.0, w - 2.0 * margin_x)
        step_x = usable_w / bar_count
        max_amp = (h * 0.42) * self._energy

        upper_path = QPainterPath()
        lower_path = QPainterPath()

        for i in range(bar_count):
            t = i / max(1, bar_count - 1)
            # Gaussian bell taper so waves peak near the center like JARVIS HUDs
            envelope = math.exp(-((t - 0.5) ** 2) / 0.085)
            wave = (
                0.55 * math.sin(t * 14.0 + self._phase)
                + 0.30 * math.cos(t * 27.0 - self._phase * 1.45)
                + 0.15 * math.sin(t * 43.0 + self._phase * 2.1)
            )
            amp = max(2.0, abs(wave) * max_amp * envelope + 2.0 * envelope)
            x = margin_x + i * step_x + step_x * 0.5

            bar_color = QColor(accent)
            bar_color.setAlpha(int(85 + 160 * envelope))
            painter.setPen(QPen(bar_color, max(1.8, step_x * 0.42), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(x, mid_y - amp), QPointF(x, mid_y + amp))

            if i == 0:
                upper_path.moveTo(x, mid_y - amp)
                lower_path.moveTo(x, mid_y + amp)
            else:
                upper_path.lineTo(x, mid_y - amp)
                lower_path.lineTo(x, mid_y + amp)

        grad = QLinearGradient(QPointF(0, 0), QPointF(w, 0))
        edge_c = QColor(self._palette.accent_secondary)
        edge_c.setAlpha(50)
        mid_c = QColor(accent)
        mid_c.setAlpha(210)
        grad.setColorAt(0.0, edge_c)
        grad.setColorAt(0.5, mid_c)
        grad.setColorAt(1.0, edge_c)

        painter.setPen(QPen(grad, 1.4))
        painter.drawPath(upper_path)
        painter.drawPath(lower_path)
