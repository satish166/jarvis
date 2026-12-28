"""Segmented cyan LED-style HUD progress bar (inspired by Iron Man HUD)."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui.styles.theme import HudPalette, get_palette


class _SegmentedStrip(QWidget):
    """Internal painted segmented bar strip."""

    def __init__(self, palette: HudPalette, segments: int = 20, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._segments = segments
        self._value = 0.0
        self.setFixedHeight(10)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def set_value(self, percent: float) -> None:
        self._value = max(0.0, min(100.0, float(percent)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        gap = 3.0
        total_w = float(self.width())
        seg_w = max(2.0, (total_w - gap * (self._segments - 1)) / self._segments)
        lit_count = round((self._value / 100.0) * self._segments)

        base_color = QColor(self._palette.accent_primary)
        if self._value >= 85.0:
            base_color = QColor(self._palette.status_crit)
        elif self._value >= 68.0:
            base_color = QColor(self._palette.status_warn)

        inactive = QColor(self._palette.accent_primary)
        inactive.setAlpha(34)
        for idx in range(self._segments):
            x = idx * (seg_w + gap)
            rect = QRectF(x, 1.0, seg_w, self.height() - 2.0)
            if idx < lit_count:
                color = QColor(base_color)
                if idx == lit_count - 1:
                    color = QColor("#FFFFFF")
                else:
                    # Slight intensity ramp toward leading segment
                    ratio = 0.58 + 0.42 * (idx / max(1, lit_count - 1))
                    color.setAlpha(int(255 * ratio))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(rect, 1.5, 1.5)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(inactive)
                painter.drawRoundedRect(rect, 1.5, 1.5)


class SegmentedTelemetryBar(QWidget):
    """Labeled segmented HUD metric bar with live readout."""

    def __init__(
        self,
        title: str,
        palette: HudPalette | None = None,
        segments: int = 20,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self._title_lbl = QLabel(title.upper())
        self._title_lbl.setObjectName("HudSecondary")
        self._title_lbl.setStyleSheet("font-size: 11px; font-weight: 700; letter-spacing: 1px;")
        self._value_lbl = QLabel("0%")
        self._value_lbl.setObjectName("HudMono")
        self._value_lbl.setStyleSheet("font-size: 11px;")
        top.addWidget(self._title_lbl)
        top.addStretch(1)
        top.addWidget(self._value_lbl)

        self._strip = _SegmentedStrip(self._palette, segments=segments)
        layout.addLayout(top)
        layout.addWidget(self._strip)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._strip.set_palette(palette)

    def set_metric(self, percent: float, readout: str) -> None:
        self._value_lbl.setText(readout)
        self._strip.set_value(percent)
