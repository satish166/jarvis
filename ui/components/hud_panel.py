"""Glassmorphic chamfered holographic HUD panel container."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui.styles.theme import HudPalette, get_palette, hex_rgba


class HudPanel(QFrame):
    """Translucent dark-navy HUD card with chamfered corners and glowing brackets."""

    def __init__(
        self,
        title: str = "",
        badge: str = "",
        palette: HudPalette | None = None,
        chamfer: int = 12,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._chamfer = chamfer
        self._title_text = title.upper() if title else ""
        self._badge_text = badge.upper() if badge else ""
        self._badge_color: str | None = None
        self._highlighted = False
        self._frame_cache: QPixmap | None = None
        self._cached_size = (-1, -1)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(14, 12, 14, 12)
        self._root_layout.setSpacing(8)

        self._title_label: QLabel | None = None
        self._badge_label: QLabel | None = None

        if self._title_text or self._badge_text:
            header = QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 2)
            header.setSpacing(8)

            self._dot = QLabel("●")
            self._dot.setFixedWidth(12)
            self._dot.setStyleSheet(
                f"color: {self._palette.accent_primary}; font-size: 9px; background: transparent;"
            )
            header.addWidget(self._dot)

            self._title_label = QLabel(self._title_text)
            self._title_label.setObjectName("HudSectionTitle")
            header.addWidget(self._title_label)
            header.addStretch(1)

            if self._badge_text:
                self._badge_label = QLabel(self._badge_text)
                self._badge_label.setObjectName("StatusPill")
                header.addWidget(self._badge_label)

            self._root_layout.addLayout(header)
        else:
            self._dot = None

        self.body_layout = QVBoxLayout()
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(8)
        self._root_layout.addLayout(self.body_layout, 1)

    def set_palette(self, palette: HudPalette) -> None:
        """Update panel colors dynamically when theme accent changes."""
        self._palette = palette
        self._frame_cache = None
        if self._dot is not None:
            self._dot.setStyleSheet(
                f"color: {palette.accent_primary}; font-size: 9px; background: transparent;"
            )
        if self._badge_label is not None and self._badge_color is not None:
            self.set_badge(self._badge_label.text(), self._badge_color)
        self.update()

    def set_badge(self, text: str, color: str | None = None) -> None:
        """Update optional header status pill text and accent color."""
        if self._badge_label is None:
            return
        self._badge_label.setText(text.upper())
        self._badge_color = color
        if color:
            self._badge_label.setStyleSheet(
                f"background-color: {hex_rgba(self._palette.accent_primary, 18)};"
                f"border: 1px solid {color};"
                f"border-radius: 10px;"
                f"padding: 2px 8px;"
                f"font-size: 10px;"
                f"font-weight: 700;"
                f"color: {color};"
            )

    def set_highlighted(self, highlighted: bool) -> None:
        """Toggle emphasized border glow."""
        self._highlighted = highlighted
        self._frame_cache = None
        self.update()

    def _ensure_frame_cache(self) -> QPixmap:
        iw, ih = max(1, self.width()), max(1, self.height())
        if self._frame_cache is not None and self._cached_size == (iw, ih):
            return self._frame_cache

        pixmap = QPixmap(iw, ih)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(iw) - 2.0
        h = float(ih) - 2.0
        c = float(min(self._chamfer, max(4, int(min(w, h) * 0.14))))
        x0, y0 = 1.0, 1.0
        x1, y1 = x0 + w, y0 + h

        path = QPainterPath()
        path.moveTo(x0 + c, y0)
        path.lineTo(x1 - 4.0, y0)
        path.lineTo(x1, y0 + 4.0)
        path.lineTo(x1, y1 - c)
        path.lineTo(x1 - c, y1)
        path.lineTo(x0 + 4.0, y1)
        path.lineTo(x0, y1 - 4.0)
        path.lineTo(x0, y0 + c)
        path.closeSubpath()

        grad = QLinearGradient(QPointF(0, y0), QPointF(0, y1))
        if self._palette.name == "combat_red":
            grad.setColorAt(0.0, QColor(42, 8, 16, 210))
            grad.setColorAt(0.5, QColor(28, 5, 11, 198))
            grad.setColorAt(1.0, QColor(18, 3, 7, 216))
        else:
            grad.setColorAt(0.0, QColor(9, 26, 48, 205))
            grad.setColorAt(0.5, QColor(6, 18, 34, 192))
            grad.setColorAt(1.0, QColor(4, 13, 26, 212))
        painter.fillPath(path, grad)

        accent = QColor(self._palette.accent_primary)
        border_color = QColor(accent)
        border_color.setAlpha(155 if self._highlighted else 68)
        painter.setPen(QPen(border_color, 1.2 if self._highlighted else 1.0))
        painter.drawPath(path)

        top_glow = QColor(accent)
        top_glow.setAlpha(140 if self._highlighted else 80)
        painter.setPen(QPen(top_glow, 1.4))
        painter.drawLine(QPointF(x0 + c + 8.0, y0 + 1.0), QPointF(x0 + min(w * 0.42, 130.0), y0 + 1.0))

        bracket_color = QColor(accent)
        bracket_color.setAlpha(230 if self._highlighted else 175)
        painter.setPen(QPen(bracket_color, 2.0))
        b = 11.0
        painter.drawLine(QPointF(x0, y0 + c + b), QPointF(x0, y0 + c))
        painter.drawLine(QPointF(x0, y0 + c), QPointF(x0 + c, y0))
        painter.drawLine(QPointF(x0 + c, y0), QPointF(x0 + c + b, y0))
        painter.drawLine(QPointF(x1, y1 - c - b), QPointF(x1, y1 - c))
        painter.drawLine(QPointF(x1, y1 - c), QPointF(x1 - c, y1))
        painter.drawLine(QPointF(x1 - c, y1), QPointF(x1 - c - b, y1))

        painter.end()
        self._frame_cache = pixmap
        self._cached_size = (iw, ih)
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        cache = self._ensure_frame_cache()
        painter = QPainter(self)
        rect = event.rect()
        painter.drawPixmap(rect, cache, rect)
