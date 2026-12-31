"""Minimalist Obsidian Glass circular arc gauge widget with smooth value interpolation."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette


class RadialGauge(QWidget):
    """Animated thin-stroke circular HUD meter for CPU, RAM, and storage."""

    def __init__(
        self,
        label: str,
        palette: HudPalette | None = None,
        size: int = 80,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._label = label.upper()
        self._palette = palette or get_palette("cyan")
        self._target_value = 0.0
        self._display_value = 0.0
        self._subtext = ""
        self.setFixedSize(size, size)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def set_value(self, value: float, subtext: str = "") -> None:
        self._target_value = max(0.0, min(100.0, float(value)))
        self._subtext = subtext
        delta = self._target_value - self._display_value
        if abs(delta) < 0.5:
            self._display_value = self._target_value
        else:
            self._display_value += delta * 0.45
        self.update()

    def step_animation(self) -> None:
        """Advance eased gauge motion if animations are enabled."""
        delta = self._target_value - self._display_value
        if abs(delta) > 0.25:
            self._display_value += delta * 0.22
            self.update()

    def _active_color(self) -> QColor:
        if self._display_value >= 85.0:
            return QColor(self._palette.status_crit)
        if self._display_value >= 68.0:
            return QColor(self._palette.status_warn)
        return QColor(self._palette.accent_primary)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        side = float(min(self.width(), self.height()))
        pad = 8.5
        rect = QRectF(pad, pad, side - 2 * pad, side - 2 * pad)
        center = rect.center()
        outer_r = rect.width() * 0.5 + 3.0

        # Subtle delicate precision outer ticks (12 clock positions)
        tick_c = QColor(self._palette.accent_primary)
        tick_c.setAlpha(46)
        painter.setPen(QPen(tick_c, 0.9))
        for i in range(12):
            ang = i * (math.tau / 12.0)
            p1 = QPointF(center.x() + math.cos(ang) * (outer_r - 2.0), center.y() + math.sin(ang) * (outer_r - 2.0))
            p2 = QPointF(center.x() + math.cos(ang) * outer_r, center.y() + math.sin(ang) * outer_r)
            painter.drawLine(p1, p2)

        # Clean recessed arc track
        track_color = QColor(self._palette.accent_primary)
        track_color.setAlpha(30)
        painter.setPen(QPen(track_color, 4.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect, 225 * 16, -270 * 16)

        # Luminous sleek active arc
        active_color = self._active_color()
        sweep = -270.0 * (self._display_value / 100.0)
        if abs(sweep) > 0.5:
            glow_color = QColor(active_color)
            glow_color.setAlpha(48)
            painter.setPen(QPen(glow_color, 9.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, 225 * 16, int(sweep * 16))

            grad = QConicalGradient(center, 225)
            grad.setColorAt(0.0, active_color)
            grad.setColorAt(0.65, QColor(self._palette.accent_secondary))
            grad.setColorAt(1.0, active_color)
            painter.setPen(QPen(grad, 4.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, 225 * 16, int(sweep * 16))

        # Crisp center readout
        painter.setPen(QColor(self._palette.text_primary))
        val_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 12, QFont.Weight.Bold)
        painter.setFont(val_font)
        painter.drawText(rect.adjusted(0, -6, 0, -4), Qt.AlignmentFlag.AlignCenter, f"{int(round(self._display_value))}%")

        painter.setPen(QColor(self._palette.accent_primary))
        lbl_font = QFont(DISPLAY_FONT_FAMILY.split(",")[0].strip(), 8, QFont.Weight.Bold)
        lbl_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.3)
        painter.setFont(lbl_font)
        painter.drawText(rect.adjusted(0, 25, 0, 2), Qt.AlignmentFlag.AlignCenter, self._label)

        if self._subtext:
            painter.setPen(QColor(self._palette.text_secondary))
            sub_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 7)
            painter.setFont(sub_font)
            painter.drawText(
                QRectF(4, side - 16, side - 8, 12),
                Qt.AlignmentFlag.AlignCenter,
                self._subtext,
            )
