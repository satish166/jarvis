"""Floating Obsidian Glass top HUD header with segmented view capsule & isolated combat switch."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ui.components.hud_panel import HudPanel
from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette, hex_rgba


class _ArcEmblem(QWidget):
    """Minimal glowing arc-reactor emblem in top-left header."""

    def __init__(self, palette: HudPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setFixedSize(32, 32)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        accent = QColor(self._palette.accent_primary)
        secondary = QColor(self._palette.accent_secondary)

        halo = QColor(accent)
        halo.setAlpha(46)
        painter.setBrush(halo)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(cx, cy), 15.0, 15.0)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(accent, 1.6))
        painter.drawEllipse(QPointF(cx, cy), 13.0, 13.0)
        soft = QColor(secondary)
        soft.setAlpha(170)
        painter.setPen(QPen(soft, 1.2, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), 8.6, 8.6)

        painter.setBrush(QColor("#F4FAFF"))
        painter.setPen(QPen(accent, 1.5))
        painter.drawEllipse(QPointF(cx, cy), 3.4, 3.4)


class HeaderBar(HudPanel):
    """Sleek floating Obsidian Glass command bar."""

    view_changed = Signal(str)
    combat_toggled = Signal()
    fullscreen_requested = Signal()
    settings_requested = Signal()

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(title="", badge="", palette=palette, parent=parent)
        self._palette = palette or get_palette("cyan")
        self._combat_active = False
        self.setFixedHeight(56)
        self._root_layout.setContentsMargins(14, 6, 14, 6)

        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Brand + Live Status
        self._emblem = _ArcEmblem(self._palette)
        layout.addWidget(self._emblem)

        brand_col = QVBoxLayout()
        brand_col.setContentsMargins(0, 0, 0, 0)
        brand_col.setSpacing(0)
        self._brand_title = QLabel("J.A.R.V.I.S")
        self._brand_title.setStyleSheet(
            f"font-family: {DISPLAY_FONT_FAMILY}; font-size: 15px; font-weight: 800; "
            f"letter-spacing: 3.2px; color: {self._palette.text_primary};"
        )
        self._brand_sub = QLabel("STARK COMMAND")
        self._brand_sub.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 8.5px; letter-spacing: 1.8px; "
            f"color: {self._palette.accent_primary};"
        )
        brand_col.addWidget(self._brand_title)
        brand_col.addWidget(self._brand_sub)
        layout.addLayout(brand_col)

        self._sys_status_pill = QLabel("● OPTIMAL")
        self._sys_status_pill.setToolTip("System Status: OPTIMAL")
        self._sys_status_pill.setObjectName("StatusPill")
        layout.addWidget(self._sys_status_pill)

        # Translucent Navigation Capsule
        nav_capsule = QFrame()
        nav_capsule.setObjectName("NavCapsule")
        nav_row = QHBoxLayout(nav_capsule)
        nav_row.setContentsMargins(4, 3, 4, 3)
        nav_row.setSpacing(3)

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
            btn.setFixedHeight(26)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if view_key == "command":
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked=False, k=view_key: self.view_changed.emit(k))
            self._nav_group.addButton(btn)
            self._nav_buttons[view_key] = btn
            nav_row.addWidget(btn)
        layout.addWidget(nav_capsule)

        layout.addStretch(1)

        # Center Date & Digital Clock
        clock_col = QVBoxLayout()
        clock_col.setContentsMargins(0, 0, 0, 0)
        clock_col.setSpacing(0)
        self._date_lbl = QLabel("")
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._date_lbl.setStyleSheet(
            f"font-size: 10px; color: {self._palette.text_secondary}; letter-spacing: 0.8px;"
        )
        self._time_lbl = QLabel("")
        self._time_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        time_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 14, QFont.Weight.Bold)
        self._time_lbl.setFont(time_font)
        self._time_lbl.setStyleSheet(f"color: {self._palette.accent_primary};")
        clock_col.addWidget(self._date_lbl)
        clock_col.addWidget(self._time_lbl)
        layout.addLayout(clock_col)

        layout.addStretch(1)

        # Right Action Strip
        self._combat_btn = QPushButton("⚡ COMBAT")
        self._combat_btn.setToolTip("Toggle isolated crimson glow on center AI Core")
        self._combat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._combat_btn.setFixedHeight(28)
        self._combat_btn.clicked.connect(self.combat_toggled.emit)
        layout.addWidget(self._combat_btn)

        self._fullscreen_btn = QPushButton("[ ] FULLSCREEN")
        self._fullscreen_btn.setToolTip("Toggle Fullscreen Command Center (F11)")
        self._fullscreen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fullscreen_btn.setFixedHeight(28)
        self._fullscreen_btn.clicked.connect(self.fullscreen_requested.emit)
        layout.addWidget(self._fullscreen_btn)

        self._settings_btn = QPushButton("◈ SETTINGS")
        self._settings_btn.setToolTip("Open JARVIS Configuration")
        self._settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_btn.setFixedHeight(28)
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self._settings_btn)

        self._operator_pill = QLabel("OPERATOR")
        self._operator_pill.setObjectName("StatusPill")
        self._operator_pill.setToolTip("Operator • Local Session")
        layout.addWidget(self._operator_pill)

        self.body_layout.addLayout(layout)
        self.update_clock()

    def set_palette(self, palette: HudPalette) -> None:
        super().set_palette(palette)
        self._palette = palette
        self._emblem.set_palette(palette)
        self._brand_title.setStyleSheet(
            f"font-family: {DISPLAY_FONT_FAMILY}; font-size: 15px; font-weight: 800; "
            f"letter-spacing: 3.2px; color: {palette.text_primary};"
        )
        self._brand_sub.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 8.5px; letter-spacing: 1.8px; "
            f"color: {palette.accent_primary};"
        )
        self._date_lbl.setStyleSheet(
            f"font-size: 10px; color: {palette.text_secondary}; letter-spacing: 0.8px;"
        )
        self._time_lbl.setStyleSheet(f"color: {palette.accent_primary};")
        self._apply_combat_button_style()

    def set_active_view(self, view_key: str) -> None:
        btn = self._nav_buttons.get(view_key)
        if btn is not None:
            btn.setChecked(True)

    def _apply_combat_button_style(self) -> None:
        if self._combat_active:
            self._combat_btn.setStyleSheet(
                "QPushButton { background-color: rgba(255, 42, 77, 46); color: #FF6B81; "
                "border: 1px solid rgba(255, 42, 77, 175); border-radius: 9px; padding: 4px 10px; font-weight: 700; }"
                "QPushButton:hover { background-color: rgba(255, 42, 77, 72); color: #FFFFFF; }"
            )
        else:
            self._combat_btn.setStyleSheet("")

    def set_combat_state(self, is_combat: bool) -> None:
        self._combat_active = is_combat
        self._combat_btn.setText("⚡ NORMAL" if is_combat else "⚡ COMBAT")
        self._apply_combat_button_style()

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
            f"background-color: {hex_rgba(color, 20)};"
            f"border: 1px solid {hex_rgba(color, 130)};"
            f"border-radius: 10px;"
            f"padding: 2px 9px;"
            f"font-family: {MONO_FONT_FAMILY};"
            f"font-size: 10px;"
            f"font-weight: 700;"
            f"color: {color};"
        )

    def update_clock(self) -> None:
        now = datetime.now()
        self._date_lbl.setText(now.strftime("%a, %d %b %Y"))
        self._time_lbl.setText(now.strftime("%I:%M:%S %p").lstrip("0"))
