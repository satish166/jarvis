"""Modern translucent obsidian glass HUD panel container."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ui.styles.theme import HudPalette, get_palette, hex_rgba


class HudPanel(QFrame):
    """Sleek rounded obsidian glass card with subtle rim light and crisp section header."""

    def __init__(
        self,
        title: str = "",
        badge: str = "",
        palette: HudPalette | None = None,
        chamfer: int = 14,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._radius = float(max(10, min(18, chamfer)))
        self._title_text = title.upper() if title else ""
        self._badge_text = badge.upper() if badge else ""
        self._badge_color: str | None = None
        self._highlighted = False
        self._frame_cache: QPixmap | None = None
        self._cached_size = (-1, -1)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(14, 11, 14, 11)
        self._root_layout.setSpacing(8)

        self._title_label: QLabel | None = None
        self._badge_label: QLabel | None = None
        self._accent_bar: QFrame | None = None

        if self._title_text or self._badge_text:
            header = QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 3)
            header.setSpacing(8)

            self._accent_bar = QFrame()
            self._accent_bar.setFixedSize(3, 12)
            self._accent_bar.setStyleSheet(
                f"background-color: {self._palette.accent_primary}; border-radius: 1.5px; border: none;"
            )
            header.addWidget(self._accent_bar)

            self._title_label = QLabel(self._title_text)
            self._title_label.setObjectName("HudSectionTitle")
            header.addWidget(self._title_label)
            header.addStretch(1)

            if self._badge_text:
                self._badge_label = QLabel(self._badge_text)
                self._badge_label.setObjectName("StatusPill")
                header.addWidget(self._badge_label)

            self._root_layout.addLayout(header)

        self.body_layout = QVBoxLayout()
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(7)
        self._root_layout.addLayout(self.body_layout, 1)

    def set_palette(self, palette: HudPalette) -> None:
        """Update panel colors dynamically when theme accent changes."""
        self._palette = palette
        self._frame_cache = None
        if self._accent_bar is not None:
            self._accent_bar.setStyleSheet(
                f"background-color: {palette.accent_primary}; border-radius: 1.5px; border: none;"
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
                f"background-color: {hex_rgba(color, 22)};"
                f"border: 1px solid {hex_rgba(color, 110)};"
                f"border-radius: 9px;"
                f"padding: 2px 8px;"
                f"font-size: 9.5px;"
                f"font-weight: 700;"
                f"color: {color};"
            )

    def set_highlighted(self, highlighted: bool) -> None:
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

        rect = QRectF(1.0, 1.0, float(iw) - 2.0, float(ih) - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)

        grad = QLinearGradient(QPointF(0, rect.top()), QPointF(0, rect.bottom()))
        if self._palette.name == "combat_red":
            grad.setColorAt(0.0, QColor(36, 12, 18, 200))
            grad.setColorAt(1.0, QColor(18, 7, 11, 212))
        else:
            grad.setColorAt(0.0, QColor(16, 25, 45, 190))
            grad.setColorAt(0.55, QColor(11, 18, 33, 182))
            grad.setColorAt(1.0, QColor(8, 13, 25, 198))
        painter.fillPath(path, grad)

        # Crisp modern glass rim + subtle top specular highlight
        accent = QColor(self._palette.accent_primary)
        rim = QColor(150, 215, 255, 44) if self._palette.name != "combat_red" else QColor(255, 75, 100, 75)
        if self._highlighted:
            rim = QColor(accent)
            rim.setAlpha(135)
        painter.setPen(QPen(rim, 1.1 if self._highlighted else 1.0))
        painter.drawPath(path)

        sheen = QLinearGradient(QPointF(rect.left() + 20, rect.top()), QPointF(rect.right() - 20, rect.top()))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 28))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(QPen(sheen, 1.0))
        painter.drawLine(
            QPointF(rect.left() + self._radius, rect.top() + 0.5),
            QPointF(rect.right() - self._radius, rect.top() + 0.5),
        )

        # Subtle header divider
        if self._title_text:
            div = QColor(accent)
            div.setAlpha(30)
            painter.setPen(QPen(div, 0.8))
            painter.drawLine(QPointF(rect.left() + 14.0, rect.top() + 31.0), QPointF(rect.right() - 14.0, rect.top() + 31.0))

        painter.end()
        self._frame_cache = pixmap
        self._cached_size = (iw, ih)
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        cache = self._ensure_frame_cache()
        painter = QPainter(self)
        rect = event.rect()
        painter.drawPixmap(rect, cache, rect)
