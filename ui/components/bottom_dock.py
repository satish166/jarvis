"""Sleek Obsidian Glass bottom command history, floating voice pill, and quick actions."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from config.settings import JarvisSettings
from ui.components.hud_panel import HudPanel
from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette


class _SignalRail(QWidget):
    """Minimal tapered harmonic dot rail flanking the center voice capsule."""

    def __init__(self, palette: HudPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self.setFixedHeight(20)
        self.setMinimumWidth(40)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        cy = self.height() * 0.5

        base = QColor(self._palette.accent_primary)
        base.setAlpha(45)
        painter.setPen(QPen(base, 1.0))
        painter.drawLine(QPointF(4.0, cy), QPointF(w - 4.0, cy))

        dot_count = max(5, int(w // 15))
        step = (w - 16.0) / float(max(1, dot_count - 1))
        for i in range(dot_count):
            x = 8.0 + i * step
            c = QColor(self._palette.accent_primary if i % 2 == 0 else self._palette.accent_secondary)
            c.setAlpha(70 if i % 3 else 160)
            painter.setBrush(c)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(x, cy), 1.8 if i % 3 else 2.4, 1.8 if i % 3 else 2.4)


class BottomDock(HudPanel):
    """Sleek floating Obsidian Glass bottom control dock."""

    history_clicked = Signal(str)
    voice_pill_clicked = Signal()
    quick_action_triggered = Signal(str)

    def __init__(
        self,
        settings: JarvisSettings,
        palette: HudPalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(title="", badge="", palette=palette, parent=parent)
        self._palette = palette or get_palette("cyan")
        self._settings = settings
        self.setFixedHeight(58)
        self._root_layout.setContentsMargins(14, 6, 14, 6)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)

        hist_lbl = QLabel("HISTORY:")
        hist_lbl.setStyleSheet(
            f"font-family: {DISPLAY_FONT_FAMILY}; font-size: 10px; font-weight: 700; "
            f"letter-spacing: 1.5px; color: {self._palette.text_muted};"
        )
        row.addWidget(hist_lbl)

        self._history_row = QHBoxLayout()
        self._history_row.setSpacing(6)
        self._history_placeholder = QLabel("No commands yet")
        self._history_placeholder.setObjectName("HudMuted")
        self._history_row.addWidget(self._history_placeholder)
        row.addLayout(self._history_row)

        row.addStretch(1)

        # Center glowing pill button flanked by minimalist signal rails
        self._rail_left = _SignalRail(self._palette)
        self._voice_btn = QPushButton()
        self._voice_btn.setObjectName("PrimaryHudButton")
        self._voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._voice_btn.setMinimumWidth(220)
        self._voice_btn.setFixedHeight(34)
        self._voice_btn.clicked.connect(self.voice_pill_clicked.emit)
        self._rail_right = _SignalRail(self._palette)
        row.addWidget(self._rail_left, 1)
        row.addWidget(self._voice_btn)
        row.addWidget(self._rail_right, 1)

        row.addStretch(1)

        for action_id, label, tooltip in (
            ("mobile", "PHONE", "Connect your Android phone (Mobile HUD URL, PIN & Accessibility/ADB)"),
            ("scan", "SYS SCAN", "Re-scan host hardware & Ollama capabilities"),
            ("commands", "COMMANDS", "Create or edit custom voice/text commands"),
            ("mute", "MIC MUTE", "Toggle microphone mute state (Ctrl+M)"),
            ("clear", "NEW CHAT", "Clear stream & start fresh conversation session"),
            ("fullscreen", "FULLSCREEN", "Toggle fullscreen command center (F11)"),
            ("settings", "SETTINGS", "Open JARVIS settings"),
        ):
            btn = QPushButton(label)
            btn.setToolTip(tooltip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(28)
            btn.setStyleSheet(
                f"font-family: {MONO_FONT_FAMILY}; font-size: 10px; padding: 4px 10px; border-radius: 9px;"
            )
            btn.clicked.connect(lambda _c=False, a=action_id: self.quick_action_triggered.emit(a))
            row.addWidget(btn)

        self.body_layout.addLayout(row)
        self.refresh_voice_status(settings, mic_muted=False)

    def set_palette(self, palette: HudPalette) -> None:
        super().set_palette(palette)
        self._palette = palette
        self._rail_left.set_palette(palette)
        self._rail_right.set_palette(palette)

    def refresh_voice_status(
        self,
        settings: JarvisSettings,
        mic_muted: bool,
        listening: bool = False,
        speaking: bool = False,
        has_mic: bool = True,
    ) -> None:
        self._settings = settings
        if mic_muted:
            self._voice_btn.setText("⊘ MIC MUTED • VOICE PAUSED")
        elif speaking:
            self._voice_btn.setText("◉ SPEAKING... • CLICK TO INTERRUPT")
        elif listening:
            self._voice_btn.setText("◉ LISTENING... • CLICK TO STOP")
        elif not has_mic:
            self._voice_btn.setText("◉ VOICE READY (NO MIC CONNECTED)")
        elif settings.wake_word_enabled:
            self._voice_btn.setText('◉ "HEY / SUNO JARVIS" ARMED')
        else:
            self._voice_btn.setText("◉ TALK TO JARVIS • CONTINUOUS VOICE")

    def set_history(self, commands: list[str]) -> None:
        while self._history_row.count():
            item = self._history_row.takeAt(0)
            widget = item.widget() if item else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        recent = commands[-4:]
        if not recent:
            placeholder = QLabel("No commands yet")
            placeholder.setObjectName("HudMuted")
            self._history_row.addWidget(placeholder)
            return

        for cmd in reversed(recent):
            short = cmd if len(cmd) <= 18 else cmd[:16] + "…"
            chip = QPushButton(short)
            chip.setObjectName("HistoryChip")
            chip.setToolTip(f"Re-fill command: {cmd}")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _c=False, c=cmd: self.history_clicked.emit(c))
            self._history_row.addWidget(chip)
