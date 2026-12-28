"""Top HUD header bar with arc emblem, status pill, live clock, view tabs, and actions."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette, hex_rgba


class _ArcEmblem(QWidget):
    """Mini circular JARVIS arc-reactor emblem in top-left header."""

    def __init__(self, palette: HudPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setFixedSize(36, 36)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        accent = QColor(self._palette.accent_primary)
        painter.setPen(QPen(accent, 1.8))
        painter.drawEllipse(QPointF(cx, cy), 15.0, 15.0)
        soft = QColor(accent)
        soft.setAlpha(140)
        painter.setPen(QPen(soft, 1.4, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), 10.5, 10.5)
        painter.setBrush(accent)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx, cy), 4.2, 4.2)


class HeaderBar(QWidget):
    """Top command center HUD bar."""

    view_changed = Signal(str)
    combat_toggled = Signal()
    fullscreen_requested = Signal()
    settings_requested = Signal()

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self.setFixedHeight(64)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)

        # Left brand + status + navigation tabs
        self._emblem = _ArcEmblem(self._palette)
        layout.addWidget(self._emblem)

        brand_col = QVBoxLayout()
        brand_col.setContentsMargins(0, 0, 0, 0)
        brand_col.setSpacing(1)
        self._brand_title = QLabel("J.A.R.V.I.S")
        self._brand_title.setStyleSheet(
            f"font-family: {DISPLAY_FONT_FAMILY}; font-size: 16px; font-weight: 800; "
            f"letter-spacing: 3px; color: {self._palette.text_primary};"
        )
        self._brand_sub = QLabel("COMMAND CENTER")
        self._brand_sub.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 9px; letter-spacing: 1.8px; "
            f"color: {self._palette.accent_primary};"
        )
        brand_col.addWidget(self._brand_title)
        brand_col.addWidget(self._brand_sub)
        layout.addLayout(brand_col)

        self._sys_status_pill = QLabel("● OPTIMAL")
        self._sys_status_pill.setToolTip("System Status: OPTIMAL")
        self._sys_status_pill.setObjectName("StatusPill")
        layout.addWidget(self._sys_status_pill)

        # Navigation tabs
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: dict[str, QPushButton] = {}
        for view_key, label in (
            ("command", "HUD"),
            ("vision", "VISION"),
            ("system", "TELEMETRY"),
            ("hardware", "HARDWARE"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("NavTabButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if view_key == "command":
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked=False, k=view_key: self.view_changed.emit(k))
            self._nav_group.addButton(btn)
            self._nav_buttons[view_key] = btn
            layout.addWidget(btn)

        layout.addStretch(1)

        # Center-right live HUD clock & date (Ref 1 + Ref 2)
        clock_col = QVBoxLayout()
        clock_col.setContentsMargins(0, 0, 0, 0)
        clock_col.setSpacing(0)
        self._date_lbl = QLabel("")
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._date_lbl.setStyleSheet(
            f"font-size: 11px; color: {self._palette.text_secondary}; letter-spacing: 0.6px;"
        )
        self._time_lbl = QLabel("")
        self._time_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        time_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 16, QFont.Weight.Bold)
        self._time_lbl.setFont(time_font)
        self._time_lbl.setStyleSheet(f"color: {self._palette.accent_primary};")
        clock_col.addWidget(self._date_lbl)
        clock_col.addWidget(self._time_lbl)
        layout.addLayout(clock_col)

        layout.addStretch(1)

        # Right action controls
        self._combat_btn = QPushButton("⚡ COMBAT")
        self._combat_btn.setToolTip("Toggle Stark Combat Red Protocol HUD")
        self._combat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._combat_btn.clicked.connect(self.combat_toggled.emit)
        layout.addWidget(self._combat_btn)

        self._fullscreen_btn = QPushButton("[ ] FULLSCREEN")
        self._fullscreen_btn.setToolTip("Toggle Fullscreen Command Center (F11)")
        self._fullscreen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fullscreen_btn.clicked.connect(self.fullscreen_requested.emit)
        layout.addWidget(self._fullscreen_btn)

        self._settings_btn = QPushButton("◈ SETTINGS")
        self._settings_btn.setToolTip("Open JARVIS Configuration")
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self._settings_btn)

        self._operator_pill = QLabel("OPERATOR")
        self._operator_pill.setObjectName("StatusPill")
        self._operator_pill.setToolTip("Operator • Local Session")
        layout.addWidget(self._operator_pill)

        self.update_clock()

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._emblem.set_palette(palette)
        self._brand_sub.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 9px; letter-spacing: 1.8px; "
            f"color: {palette.accent_primary};"
        )
        self._time_lbl.setStyleSheet(f"color: {palette.accent_primary};")

    def set_active_view(self, view_key: str) -> None:
        btn = self._nav_buttons.get(view_key)
        if btn is not None:
            btn.setChecked(True)

    def set_combat_state(self, is_combat: bool) -> None:
        self._combat_btn.setText("⚡ NORMAL" if is_combat else "⚡ COMBAT")

    def set_fullscreen_state(self, is_fullscreen: bool) -> None:
        self._fullscreen_btn.setText("[▪] WINDOWED" if is_fullscreen else "[ ] FULLSCREEN")

    def update_system_status(self, status_label: str) -> None:
        color = self._palette.status_ok
        if status_label == "AI ACTIVE":
            color = self._palette.accent_primary
        elif status_label == "ELEVATED":
            color = self._palette.status_warn
        elif status_label == "HIGH LOAD":
            color = self._palette.status_crit
        self._sys_status_pill.setText(f"● {status_label}")
        self._sys_status_pill.setToolTip(f"System Status: {status_label}")
        self._sys_status_pill.setStyleSheet(
            f"background-color: {hex_rgba(self._palette.accent_primary, 16)};"
            f"border: 1px solid {color};"
            f"border-radius: 11px;"
            f"padding: 3px 10px;"
            f"font-family: {MONO_FONT_FAMILY};"
            f"font-size: 11px;"
            f"font-weight: 700;"
            f"color: {color};"
        )

    def update_clock(self) -> None:
        now = datetime.now()
        self._date_lbl.setText(now.strftime("%a, %d %b %Y"))
        self._time_lbl.setText(now.strftime("%I:%M:%S %p").lstrip("0"))
