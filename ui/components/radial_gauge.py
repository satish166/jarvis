"""Circular HUD arc gauge widget with smooth value interpolation."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette


class RadialGauge(QWidget):
    """Animated circular HUD meter for CPU, RAM, disk, and core health."""

    def __init__(
        self,
        label: str,
        palette: HudPalette | None = None,
        size: int = 86,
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
        # Smooth ease step when called periodically; immediate convergence when close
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
        pad = 9.0
        rect = QRectF(pad, pad, side - 2 * pad, side - 2 * pad)
        center = rect.center()

        # Subtle outer guide ring
        guide_color = QColor(self._palette.accent_primary)
        guide_color.setAlpha(42)
        painter.setPen(QPen(guide_color, 1.0, Qt.PenStyle.DashLine))
        painter.drawEllipse(rect.adjusted(-3, -3, 3, 3))

        # Background arc track (270 deg sweep starting at 225 deg)
        track_color = QColor(self._palette.accent_primary)
        track_color.setAlpha(38)
        track_pen = QPen(track_color, 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawArc(rect, 225 * 16, -270 * 16)

        # Glowing active arc
        active_color = self._active_color()
        sweep = -270.0 * (self._display_value / 100.0)
        if abs(sweep) > 0.5:
            glow_color = QColor(active_color)
            glow_color.setAlpha(55)
            painter.setPen(QPen(glow_color, 12.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, 225 * 16, int(sweep * 16))

            grad = QConicalGradient(center, 225)
            grad.setColorAt(0.0, active_color)
            grad.setColorAt(0.65, QColor(self._palette.accent_secondary))
            grad.setColorAt(1.0, active_color)
            painter.setPen(QPen(grad, 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, 225 * 16, int(sweep * 16))

        # Center percentage text
        painter.setPen(QColor(self._palette.text_primary))
        val_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 13, QFont.Weight.Bold)
        painter.setFont(val_font)
        painter.drawText(rect.adjusted(0, -6, 0, -4), Qt.AlignmentFlag.AlignCenter, f"{int(round(self._display_value))}%")

        # Label underneath
        painter.setPen(QColor(self._palette.accent_primary))
        lbl_font = QFont(DISPLAY_FONT_FAMILY.split(",")[0].strip(), 8, QFont.Weight.Bold)
        lbl_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.3)
        painter.setFont(lbl_font)
        painter.drawText(rect.adjusted(0, 26, 0, 2), Qt.AlignmentFlag.AlignCenter, self._label)

        if self._subtext:
            painter.setPen(QColor(self._palette.text_secondary))
            sub_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 7)
            painter.setFont(sub_font)
            painter.drawText(
                QRectF(4, side - 17, side - 8, 13),
                Qt.AlignmentFlag.AlignCenter,
                self._subtext,
            )
