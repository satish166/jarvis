"""Center HUD panel: animated AI Core, state controls, waveform, mic, response feed & input."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.event_manager import AssistantState
from ui.components.ai_core_widget import AICoreWidget
from ui.components.hud_panel import HudPanel
from ui.components.waveform_widget import WaveformWidget
from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, get_palette, hex_rgba


class _MessageCard(QFrame):
    """Single holographic conversation entry card with optional replay/copy actions."""

    speak_clicked = Signal(str)

    def __init__(self, sender: str, text: str, palette: HudPalette, is_user: bool) -> None:
        super().__init__()
        self._is_user = is_user
        self._palette = palette
        self._accent = palette.accent_secondary if is_user else palette.accent_primary
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 8, 12, 8)
        col.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)

        self._timestamp = datetime.now().strftime("%H:%M:%S")
        self._meta = QLabel(f"{sender.upper()}  •  {self._timestamp}")
        self._meta.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        header.addWidget(self._meta, 1)

        if not is_user:
            copy_btn = QPushButton("COPY")
            copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            copy_btn.setToolTip("Copy response text")
            copy_btn.setStyleSheet(
                f"font-family: {MONO_FONT_FAMILY}; font-size: 9px; padding: 2px 7px; border-radius: 4px;"
            )
            copy_btn.clicked.connect(self._copy_body)

            speak_btn = QPushButton("SPEAK")
            speak_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            speak_btn.setToolTip("Read response aloud via Piper TTS")
            speak_btn.setStyleSheet(
                f"font-family: {MONO_FONT_FAMILY}; font-size: 9px; padding: 2px 7px; border-radius: 4px;"
            )
            speak_btn.clicked.connect(lambda: self.speak_clicked.emit(self._body.text()))
            header.addWidget(copy_btn)
            header.addWidget(speak_btn)

        self._body = QLabel(text)
        self._body.setWordWrap(True)
        self._body.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self._body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        col.addLayout(header)
        col.addWidget(self._body)
        self.set_palette(palette)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._accent = palette.accent_secondary if self._is_user else palette.accent_primary
        bg = palette.bg_panel_alt if self._is_user else palette.bg_panel
        border = hex_rgba(palette.accent_primary, 42)
        self.setStyleSheet(
            f"QFrame {{ background-color: {bg}; border: 1px solid {border}; "
            f"border-left: 3px solid {self._accent}; border-radius: 8px; }}"
        )
        self._meta.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 10px; font-weight: 700; "
            f"color: {self._accent}; letter-spacing: 1px;"
        )
        self._body.setStyleSheet(f"font-size: 12.5px; color: {palette.text_primary}; line-height: 1.38;")

    def _copy_body(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(self._body.text())

    def set_body_text(self, text: str) -> None:
        self._body.setText(text)

    def set_meta(self, sender: str, suffix: str = "") -> None:
        tail = f"  •  {suffix}" if suffix else ""
        self._meta.setText(f"{sender.upper()}  •  {self._timestamp}{tail}")


class CenterPanel(QWidget):
    """Central command stage hosting AI Core, waveform, conversation log, and command input."""

    command_submitted = Signal(str)
    stop_requested = Signal()
    voice_talk_requested = Signal()
    speak_requested = Signal(str)
    state_selected = Signal(AssistantState)
    mic_toggled = Signal(bool)

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._mic_muted = False
        self._busy = False
        self._streaming_card: _MessageCard | None = None
        self._streaming_buffer: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # 1. AI Core + State Selector + Waveform Chamber
        self._core_panel = HudPanel("JARVIS AI CORE", badge="PHASE 1 HUD", palette=self._palette)
        self._core_panel.set_highlighted(True)

        self._ai_core = AICoreWidget(palette=self._palette)
        self._core_panel.body_layout.addWidget(self._ai_core, 1)

        # State preview & status selector pills
        state_row = QHBoxLayout()
        state_row.setSpacing(6)
        state_row.addStretch(1)
        self._state_group = QButtonGroup(self)
        self._state_group.setExclusive(True)
        self._state_buttons: dict[AssistantState, QPushButton] = {}
        for st in (
            AssistantState.IDLE,
            AssistantState.LISTENING,
            AssistantState.THINKING,
            AssistantState.SPEAKING,
        ):
            btn = QPushButton(st.value)
            btn.setObjectName("StatePill")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if st == AssistantState.IDLE:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c=False, s=st: self.state_selected.emit(s))
            self._state_group.addButton(btn)
            self._state_buttons[st] = btn
            state_row.addWidget(btn)
        state_row.addStretch(1)
        self._core_panel.body_layout.addLayout(state_row)

        # Waveform + Mic status strip
        self._waveform = WaveformWidget(palette=self._palette)
        self._core_panel.body_layout.addWidget(self._waveform)

        mic_row = QHBoxLayout()
        mic_row.setSpacing(8)
        self._mic_status_lbl = QLabel("VOICE: INITIALIZING AUDIO...")
        self._mic_status_lbl.setObjectName("HudMono")
        self._mic_status_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.text_secondary};")

        self._talk_btn = QPushButton("◉ TALK")
        self._talk_btn.setObjectName("PrimaryHudButton")
        self._talk_btn.setToolTip("Start voice input, commit speech, or interrupt speaking")
        self._talk_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._talk_btn.clicked.connect(self.voice_talk_requested.emit)

        self._mic_btn = QPushButton("◉ MUTE MIC")
        self._mic_btn.setCheckable(True)
        self._mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mic_btn.clicked.connect(self._on_mic_clicked)

        mic_row.addWidget(self._mic_status_lbl, 1)
        mic_row.addWidget(self._talk_btn)
        mic_row.addWidget(self._mic_btn)
        self._core_panel.body_layout.addLayout(mic_row)

        layout.addWidget(self._core_panel, 3)

        # 2. Conversation Response Stream + Command Prompt
        self._comms_panel = HudPanel("COMMAND & RESPONSE STREAM", badge="AI BRAIN LIVE", palette=self._palette)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setMinimumHeight(130)
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.viewport().setStyleSheet("background: transparent;")
        self._auto_scroll = True
        self._scroll.verticalScrollBar().rangeChanged.connect(self._on_scroll_range_changed)
        self._msg_container = QWidget()
        self._msg_container.setStyleSheet("background: transparent;")
        self._msg_layout = QVBoxLayout(self._msg_container)
        self._msg_layout.setContentsMargins(0, 0, 4, 0)
        self._msg_layout.setSpacing(8)
        self._msg_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._msg_container)
        self._comms_panel.body_layout.addWidget(self._scroll, 1)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self._input = QLineEdit()
        self._input.setPlaceholderText("Ask JARVIS in English, Hindi, or Hinglish (or /help, /status, /clear)...")
        self._input.returnPressed.connect(self._submit)

        self._send_btn = QPushButton("EXECUTE")
        self._send_btn.setObjectName("PrimaryHudButton")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.clicked.connect(self._on_action_btn_clicked)

        input_row.addWidget(self._input, 1)
        input_row.addWidget(self._send_btn)
        self._comms_panel.body_layout.addLayout(input_row)

        layout.addWidget(self._comms_panel, 2)

    def _on_mic_clicked(self, checked: bool) -> None:
        self._mic_muted = checked
        self.set_mic_muted(checked)
        self.mic_toggled.emit(checked)

    def _on_action_btn_clicked(self) -> None:
        if self._busy:
            self.stop_requested.emit()
        else:
            self._submit()

    def _submit(self) -> None:
        if self._busy:
            return
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self.command_submitted.emit(text)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._input.setEnabled(not busy)
        self._send_btn.setText("STOP" if busy else "EXECUTE")
        self._comms_panel.set_badge("THINKING..." if busy else "AI BRAIN LIVE", self._palette.accent_primary)

    def set_input_text(self, text: str, focus: bool = True) -> None:
        self._input.setText(text)
        if focus:
            self._input.setFocus()

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._core_panel.set_palette(palette)
        self._comms_panel.set_palette(palette)
        self._ai_core.set_palette(palette)
        self._waveform.set_palette(palette)
        for i in range(self._msg_layout.count()):
            card = self._msg_layout.itemAt(i).widget()
            if isinstance(card, _MessageCard):
                card.set_palette(palette)
        self.set_state(self._ai_core.state())
        self.set_mic_muted(self._mic_muted)
        self._comms_panel.set_badge("THINKING..." if self._busy else "AI BRAIN LIVE", palette.accent_primary)

    def set_animations_enabled(self, enabled: bool) -> None:
        self._ai_core.set_animations_enabled(enabled)
        self._waveform.set_animations_enabled(enabled)

    def tick(self, dt: float) -> None:
        self._ai_core.tick(dt)
        self._waveform.tick(dt)

    def set_state(self, state: AssistantState) -> None:
        self._ai_core.set_state(state)
        self._waveform.set_state(state)
        btn = self._state_buttons.get(state)
        if btn is not None:
            btn.setChecked(True)
        self._core_panel.set_badge(state.value, self._palette.accent_primary)

    def set_core_telemetry(self, left_label: str, right_label: str, turns: int) -> None:
        self._ai_core.set_hud_telemetry(left_label, right_label, turns)

    def set_waveform_level(self, level: float) -> None:
        self._waveform.set_audio_level(level)

    def set_voice_status(self, status_text: str, talk_label: str = "◉ TALK", color: str | None = None) -> None:
        self._mic_status_lbl.setText(status_text)
        chosen = color or self._palette.text_secondary
        self._mic_status_lbl.setStyleSheet(f"font-size: 11px; color: {chosen};")
        self._talk_btn.setText(talk_label)

    def set_mic_muted(self, muted: bool) -> None:
        self._mic_muted = muted
        self._mic_btn.setChecked(muted)
        if muted:
            self._mic_btn.setText("⊘ UNMUTE MIC")
            self._talk_btn.setEnabled(False)
            self._mic_status_lbl.setText("MIC: MUTED (AUDIO CAPTURE DISABLED)")
            self._mic_status_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.status_crit};")
            self.set_state(AssistantState.MUTED)
        else:
            self._mic_btn.setText("◉ MUTE MIC")
            self._talk_btn.setEnabled(True)
            self._mic_status_lbl.setText("VOICE: READY • CLICK TALK TO SPEAK")
            self._mic_status_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.text_secondary};")
            if self._ai_core.state() == AssistantState.MUTED:
                self.set_state(AssistantState.IDLE)

    def _scroll_to_bottom(self) -> None:
        if self._auto_scroll:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(bar.maximum())

    def _on_scroll_range_changed(self, _min_val: int, max_val: int) -> None:
        if self._auto_scroll:
            self._scroll.verticalScrollBar().setValue(max_val)

    def add_message(self, sender: str, text: str, is_user: bool = False, meta_suffix: str = "") -> _MessageCard:
        card = _MessageCard(sender, text, self._palette, is_user=is_user)
        card.speak_clicked.connect(self.speak_requested.emit)
        if meta_suffix:
            card.set_meta(sender, meta_suffix)
        self._auto_scroll = True
        self._msg_layout.addWidget(card)
        QTimer.singleShot(0, self._scroll_to_bottom)
        return card

    def begin_assistant_stream(self, sender: str = "JARVIS") -> None:
        """Create a placeholder card that updates live as tokens arrive."""
        self._streaming_buffer.clear()
        self._streaming_card = self.add_message(sender, "Thinking...", is_user=False)

    def append_stream_token(self, token: str) -> None:
        """Append streamed token text into the active assistant card."""
        if self._streaming_card is None or not token:
            return
        self._streaming_buffer.append(token)
        self._streaming_card.set_body_text("".join(self._streaming_buffer))
        if self._auto_scroll:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(bar.maximum())

    def finish_assistant_stream(self, final_text: str, meta_suffix: str = "") -> None:
        """Finalize the streaming assistant card with cleaned text and model badge."""
        if self._streaming_card is None:
            self.add_message("JARVIS", final_text, is_user=False, meta_suffix=meta_suffix)
        else:
            self._streaming_card.set_body_text(final_text)
            self._streaming_card.set_meta("JARVIS", meta_suffix)
            self._streaming_card = None
            self._streaming_buffer.clear()
        QTimer.singleShot(0, self._scroll_to_bottom)

    def clear_messages(self) -> None:
        self._streaming_card = None
        self._streaming_buffer.clear()
        while self._msg_layout.count() > 0:
            item = self._msg_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
