"""Live dual-channel CPU and RAM sparkline telemetry graph for JARVIS HUD."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, get_palette


class SparklineWidget(QWidget):
    """Lightweight rolling 45-second CPU & RAM history chart."""

    def __init__(
        self,
        palette: HudPalette | None = None,
        capacity: int = 45,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._cpu_history: deque[float] = deque([0.0] * capacity, maxlen=capacity)
        self._ram_history: deque[float] = deque([0.0] * capacity, maxlen=capacity)
        self.setFixedHeight(64)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def push_sample(self, cpu_percent: float, ram_percent: float) -> None:
        self._cpu_history.append(max(0.0, min(100.0, float(cpu_percent))))
        self._ram_history.append(max(0.0, min(100.0, float(ram_percent))))
        self.update()

    def _draw_series(
        self,
        painter: QPainter,
        values: deque[float],
        plot_rect: QRectF,
        color: QColor,
        fill: bool,
    ) -> None:
        if len(values) < 2:
            return
        step_x = plot_rect.width() / float(len(values) - 1)
        path = QPainterPath()
        pts: list[QPointF] = []
        for idx, val in enumerate(values):
            x = plot_rect.left() + idx * step_x
            y = plot_rect.bottom() - (val / 100.0) * plot_rect.height()
            pts.append(QPointF(x, y))
        path.moveTo(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)

        if fill:
            fill_path = QPainterPath(path)
            fill_path.lineTo(pts[-1].x(), plot_rect.bottom())
            fill_path.lineTo(pts[0].x(), plot_rect.bottom())
            fill_path.closeSubpath()
            grad = QLinearGradient(0, plot_rect.top(), 0, plot_rect.bottom())
            c_top = QColor(color)
            c_top.setAlpha(65)
            c_bot = QColor(color)
            c_bot.setAlpha(4)
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(grad))
            painter.drawPath(fill_path)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.5))
        painter.drawPath(path)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0)
        border_c = QColor(self._palette.accent_primary)
        border_c.setAlpha(48)
        bg_c = QColor(self._palette.bg_deep)
        bg_c.setAlpha(185)
        painter.setPen(QPen(border_c, 1.0))
        painter.setBrush(bg_c)
        painter.drawRoundedRect(rect, 6.0, 6.0)

        plot_rect = rect.adjusted(6.0, 17.0, -6.0, -5.0)
        grid_c = QColor(self._palette.accent_primary)
        grid_c.setAlpha(28)
        painter.setPen(QPen(grid_c, 0.8, Qt.PenStyle.DotLine))
        for frac in (0.25, 0.5, 0.75):
            gy = plot_rect.bottom() - frac * plot_rect.height()
            painter.drawLine(QPointF(plot_rect.left(), gy), QPointF(plot_rect.right(), gy))

        cpu_c = QColor(self._palette.accent_primary)
        ram_c = QColor(self._palette.accent_secondary)
        self._draw_series(painter, self._ram_history, plot_rect, ram_c, fill=False)
        self._draw_series(painter, self._cpu_history, plot_rect, cpu_c, fill=True)

        lbl_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 8, QFont.Weight.Bold)
        painter.setFont(lbl_font)
        painter.setPen(cpu_c)
        painter.drawText(QRectF(8.0, 3.0, 120.0, 14.0), Qt.AlignmentFlag.AlignLeft, "━ CPU HISTORY")
        painter.setPen(ram_c)
        painter.drawText(QRectF(rect.right() - 80.0, 3.0, 72.0, 14.0), Qt.AlignmentFlag.AlignRight, "━ RAM")
