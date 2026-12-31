"""Holographic optical sensor & targeting radar viewport for Vision & Gestures."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, get_palette


class VisionPreviewWidget(QWidget):
    """Displays tactical radar standby when off/absent and live camera frames in Phase 5."""

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._has_camera = False
        self._active = False
        self._angle = 0.0
        self._frame: QPixmap | None = None
        self.setFixedHeight(62)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def set_sensor_state(self, has_camera: bool, active: bool) -> None:
        self._has_camera = has_camera
        self._active = active
        self.update()

    def set_frame(self, pixmap: QPixmap | None) -> None:
        """Display an OpenCV camera frame (Phase 5 integration)."""
        self._frame = pixmap
        self.update()

    def tick(self, dt: float) -> None:
        if self._frame is not None:
            return
        self._angle = (self._angle + dt * 55.0) % 360.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0)
        frame_border = QColor(self._palette.accent_primary)
        frame_border.setAlpha(60)
        frame_bg = QColor(self._palette.bg_deep)
        frame_bg.setAlpha(215)
        painter.setPen(QPen(frame_border, 1.0))
        painter.setBrush(frame_bg)
        painter.drawRoundedRect(rect, 7.0, 7.0)

        if self._frame is not None and not self._frame.isNull():
            scaled = self._frame.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(0, 0, scaled)
            return

        # Tactical radar standby visualization
        cx, cy = rect.center().x(), rect.center().y()
        rad = min(rect.width(), rect.height()) * 0.39
        accent = QColor(self._palette.accent_primary if self._has_camera else self._palette.text_muted)

        ring_c = QColor(accent)
        ring_c.setAlpha(75)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(ring_c, 1.0, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), rad, rad)
        painter.drawEllipse(QPointF(cx, cy), rad * 0.55, rad * 0.55)
        painter.drawLine(QPointF(cx - rad - 8, cy), QPointF(cx + rad + 8, cy))
        painter.drawLine(QPointF(cx, cy - rad - 4), QPointF(cx, cy + rad + 4))

        # Radar sweep sector
        sweep = QConicalGradient(QPointF(cx, cy), -self._angle)
        lead = QColor(accent)
        lead.setAlpha(115 if self._has_camera else 55)
        trail = QColor(accent)
        trail.setAlpha(0)
        sweep.setColorAt(0.0, lead)
        sweep.setColorAt(0.18, trail)
        sweep.setColorAt(1.0, trail)
        painter.setBrush(QBrush(sweep))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPie(
            QRectF(cx - rad, cy - rad, rad * 2.0, rad * 2.0),
            int(-self._angle * 16),
            65 * 16,
        )

        # Corner targeting brackets
        painter.setPen(QPen(accent, 1.4))
        b = 8.0
        painter.drawLine(QPointF(rect.left() + 6, rect.top() + 6 + b), QPointF(rect.left() + 6, rect.top() + 6))
        painter.drawLine(QPointF(rect.left() + 6, rect.top() + 6), QPointF(rect.left() + 6 + b, rect.top() + 6))
        painter.drawLine(QPointF(rect.right() - 6, rect.bottom() - 6 - b), QPointF(rect.right() - 6, rect.bottom() - 6))
        painter.drawLine(QPointF(rect.right() - 6, rect.bottom() - 6), QPointF(rect.right() - 6 - b, rect.bottom() - 6))

        label = "OPTICAL SENSOR READY (OFF)" if self._has_camera else "OPTICAL SENSOR: NO /dev/video*"
        font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 8, QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(QColor(self._palette.text_secondary))
        painter.drawText(rect.adjusted(8, 0, -8, -4), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, label)
