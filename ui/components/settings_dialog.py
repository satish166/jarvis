"""Modular JARVIS Settings dialog with secure secret handling."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config.settings import JarvisSettings, has_gemini_api_key, save_gemini_api_key
from core.custom_commands import ACTION_TYPE_LABELS, VALID_ACTION_TYPES, CustomCommandStore
from core.desktop_integration import register_gnome_global_shortcut
from core.hardware import HardwareProfile
from ui.styles.theme import DISPLAY_FONT_FAMILY, HudPalette, get_palette


class SettingsDialog(QDialog):
    """HUD-styled configuration modal for Voice, AI Brain, Vision, Startup, Theme & Custom Commands."""

    def __init__(
        self,
        settings: JarvisSettings,
        hardware: HardwareProfile,
        palette: HudPalette | None = None,
        custom_store: CustomCommandStore | None = None,
        initial_tab: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._hardware = hardware
        self._palette = palette or get_palette(settings.hud_accent)
        self._custom_store = custom_store or CustomCommandStore()

        self.setWindowTitle("JARVIS System Settings")
        self.setMinimumSize(640, 560)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QLabel("JARVIS CONFIGURATION MATRIX")
        header.setStyleSheet(
            f"font-family: {DISPLAY_FONT_FAMILY}; font-size: 15px; font-weight: 800; "
            f"letter-spacing: 2.5px; color: {self._palette.accent_primary};"
        )
        root.addWidget(header)

        tabs = QTabWidget()
        tabs.setStyleSheet(
            f"QTabWidget::pane {{ border: 1px solid {self._palette.border_subtle}; "
            f"border-radius: 8px; background-color: {self._palette.bg_panel}; padding: 8px; }}"
            f"QTabBar::tab {{ background: {self._palette.bg_panel_alt}; color: {self._palette.text_secondary}; "
            f"padding: 7px 14px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 4px; }}"
            f"QTabBar::tab:selected {{ background: {self._palette.accent_soft}; "
            f"color: {self._palette.accent_primary}; border: 1px solid {self._palette.accent_primary}; }}"
        )

        # --- Tab 1: AI Brain ---
        ai_tab = QWidget()
        ai_form = QFormLayout(ai_tab)
        ai_form.setSpacing(10)

        self._provider_combo = QComboBox()
        self._provider_combo.addItems(["ollama", "gemini"])
        self._provider_combo.setCurrentText(settings.ai_provider)

        self._ollama_model_combo = QComboBox()
        models = list(dict.fromkeys([settings.ollama_model, *hardware.ollama_models, "llama3.2:3b"]))
        self._ollama_model_combo.addItems([m for m in models if m])
        self._ollama_model_combo.setCurrentText(settings.ollama_model)

        self._gemini_model_combo = QComboBox()
        self._gemini_model_combo.setEditable(True)
        self._gemini_model_combo.addItems(
            list(dict.fromkeys(["gemini-3.5-flash-lite", "gemini-3.5-flash", settings.gemini_model]))
        )
        self._gemini_model_combo.setCurrentText(settings.gemini_model)

        self._gemini_key_edit = QLineEdit()
        self._gemini_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        if has_gemini_api_key():
            self._gemini_key_edit.setPlaceholderText("Configured in .env (leave blank to keep, or enter new key)")
        else:
            self._gemini_key_edit.setPlaceholderText("Optional Gemini API key (stored securely in .env)")

        self._clear_key_cb = QCheckBox("Clear stored Gemini API key on save")

        ai_form.addRow("Primary AI Provider:", self._provider_combo)
        ai_form.addRow("Local Ollama Model:", self._ollama_model_combo)
        ai_form.addRow("Gemini Cloud Model:", self._gemini_model_combo)
        ai_form.addRow("Gemini API Key:", self._gemini_key_edit)
        ai_form.addRow("", self._clear_key_cb)
        tabs.addTab(ai_tab, "AI Brain")

        # --- Tab 2: Voice & Audio ---
        voice_tab = QWidget()
        voice_form = QFormLayout(voice_tab)
        voice_form.setSpacing(10)

        self._wake_word_cb = QCheckBox('Enable Wake Word ("Hey Jarvis" / "Suno Jarvis")')
        self._wake_word_cb.setChecked(settings.wake_word_enabled)

        self._wake_phrases_edit = QLineEdit(", ".join(settings.wake_phrases))
        self._wake_phrases_edit.setPlaceholderText("hey jarvis, suno jarvis, jarvis suno, ok jarvis")

        self._mic_combo = QComboBox()
        mic_choices = list(dict.fromkeys(["System Default", *hardware.audio_inputs]))
        try:
            from PySide6.QtMultimedia import QMediaDevices

            for dev in QMediaDevices.audioInputs():
                if dev.description() not in mic_choices:
                    mic_choices.append(dev.description())
        except Exception:
            pass
        self._mic_combo.addItems(mic_choices)
        if settings.microphone_device in mic_choices:
            self._mic_combo.setCurrentText(settings.microphone_device)

        self._spk_combo = QComboBox()
        spk_choices = list(dict.fromkeys(["System Default", *hardware.audio_outputs]))
        try:
            from PySide6.QtMultimedia import QMediaDevices

            for dev in QMediaDevices.audioOutputs():
                if dev.description() not in spk_choices:
                    spk_choices.append(dev.description())
        except Exception:
            pass
        self._spk_combo.addItems(spk_choices)
        if settings.speaker_device in spk_choices:
            self._spk_combo.setCurrentText(settings.speaker_device)

        self._stt_combo = QComboBox()
        self._stt_combo.addItems(["tiny", "base", "small"])
        self._stt_combo.setCurrentText(settings.stt_model if settings.stt_model in ("tiny", "base", "small") else "base")

        self._voice_combo = QComboBox()
        self._voice_combo.addItems(
            [
                "jarvis-classic",
                "kokoro-george",
                "kokoro-daniel",
                "kokoro-lewis",
                "en_GB-northern_english_male-medium",
                "en_GB-alan-medium",
                "en_US-lessac-medium",
                "hi_IN-rohan-medium",
            ]
        )
        self._voice_combo.setCurrentText(settings.voice_name)

        self._jarvis_fx_cb = QCheckBox("Apply Original JARVIS Holographic Voice DSP (Baritone + Halo)")
        self._jarvis_fx_cb.setChecked(settings.jarvis_voice_fx)

        self._continuous_cb = QCheckBox("Continuous Conversation (Resume listening after reply)")
        self._continuous_cb.setChecked(settings.continuous_voice)

        self._auto_speak_cb = QCheckBox("Speak AI Responses Aloud (Neural MCU JARVIS TTS)")
        self._auto_speak_cb.setChecked(settings.auto_speak_responses)

        speed_row = QHBoxLayout()
        self._speed_slider = QSlider(Qt.Orientation.Horizontal)
        self._speed_slider.setRange(60, 180)
        self._speed_slider.setValue(int(round(settings.speech_speed * 100)))
        self._speed_val_lbl = QLabel(f"{settings.speech_speed:.2f}x")
        self._speed_val_lbl.setFixedWidth(48)
        self._speed_slider.valueChanged.connect(lambda v: self._speed_val_lbl.setText(f"{v / 100.0:.2f}x"))
        speed_row.addWidget(self._speed_slider, 1)
        speed_row.addWidget(self._speed_val_lbl)

        voice_form.addRow("Wake Word:", self._wake_word_cb)
        voice_form.addRow("Wake Phrases:", self._wake_phrases_edit)
        voice_form.addRow("Microphone:", self._mic_combo)
        voice_form.addRow("Speaker Output:", self._spk_combo)
        voice_form.addRow("Whisper STT Model:", self._stt_combo)
        voice_form.addRow("TTS Voice:", self._voice_combo)
        voice_form.addRow("Voice Effect:", self._jarvis_fx_cb)
        voice_form.addRow("Speech Speed:", speed_row)
        voice_form.addRow("", self._continuous_cb)
        voice_form.addRow("", self._auto_speak_cb)
        tabs.addTab(voice_tab, "Voice / Audio")

        # --- Tab 3: Vision & Gestures ---
        vision_tab = QWidget()
        vision_form = QFormLayout(vision_tab)
        vision_form.setSpacing(10)

        self._cam_cb = QCheckBox("Allow Camera Activation (Explicit User Control — Phase 5)")
        self._cam_cb.setChecked(settings.camera_enabled)
        if not hardware.cameras:
            self._cam_cb.setText("Allow Camera Activation (No /dev/video* detected right now)")

        sens_row = QHBoxLayout()
        self._sens_slider = QSlider(Qt.Orientation.Horizontal)
        self._sens_slider.setRange(20, 100)
        self._sens_slider.setValue(int(round(settings.gesture_sensitivity * 100)))
        self._sens_val_lbl = QLabel(f"{settings.gesture_sensitivity:.2f}")
        self._sens_val_lbl.setFixedWidth(48)
        self._sens_slider.valueChanged.connect(lambda v: self._sens_val_lbl.setText(f"{v / 100.0:.2f}"))
        sens_row.addWidget(self._sens_slider, 1)
        sens_row.addWidget(self._sens_val_lbl)

        vision_form.addRow("Camera Access:", self._cam_cb)
        self._cam_source_edit = QLineEdit(settings.camera_source)
        self._cam_source_edit.setPlaceholderText("auto (/dev/video*) or http://<phone-ip>:8080/video")
        self._air_mouse_cb = QCheckBox("Air Mouse Mode (Index move, Pinch click, 2-finger scroll)")
        self._air_mouse_cb.setChecked(settings.air_mouse_enabled)
        vision_form.addRow("Camera Source:", self._cam_source_edit)
        vision_form.addRow("Tony Stark Pointer:", self._air_mouse_cb)
        vision_form.addRow("Gesture Sensitivity:", sens_row)
        tabs.addTab(vision_tab, "Vision / Gestures")

        # --- Tab 4: UI, Theme & Startup ---
        ui_tab = QWidget()
        ui_form = QFormLayout(ui_tab)
        ui_form.setSpacing(10)

        self._accent_combo = QComboBox()
        self._accent_combo.addItems(["cyan", "electric_blue", "emerald", "combat_red"])
        self._accent_combo.setCurrentText(settings.hud_accent)

        self._anim_cb = QCheckBox("Enable Smooth HUD Core & Waveform Animations")
        self._anim_cb.setChecked(settings.animations_enabled)

        self._fps_combo = QComboBox()
        self._fps_combo.addItems(["15", "24", "30", "60"])
        self._fps_combo.setCurrentText(str(settings.animation_fps))

        self._grid_cb = QCheckBox("Render Background Holographic Grid")
        self._grid_cb.setChecked(settings.grid_overlay)

        self._fullscreen_cb = QCheckBox("Launch in Fullscreen Command Center Mode")
        self._fullscreen_cb.setChecked(settings.launch_fullscreen)

        self._autostart_cb = QCheckBox("Launch JARVIS Automatically at Login")
        self._autostart_cb.setChecked(settings.autostart_enabled)

        self._shortcut_btn = QPushButton("REGISTER GLOBAL CTRL+J SHORTCUT")
        self._shortcut_status = QLabel("")
        self._shortcut_status.setObjectName("HudSecondary")
        self._shortcut_btn.clicked.connect(self._on_register_shortcut)

        ui_form.addRow("HUD Accent Theme:", self._accent_combo)
        ui_form.addRow("Animations:", self._anim_cb)
        ui_form.addRow("Target Animation FPS:", self._fps_combo)
        ui_form.addRow("HUD Grid Overlay:", self._grid_cb)
        ui_form.addRow("Startup Display:", self._fullscreen_cb)
        ui_form.addRow("System Startup:", self._autostart_cb)
        ui_form.addRow("Global Shortcut:", self._shortcut_btn)
        ui_form.addRow("", self._shortcut_status)
        tabs.addTab(ui_tab, "HUD / Startup")

        # --- Tab 5: Custom Commands ---
        cmd_tab = QWidget()
        cmd_layout = QVBoxLayout(cmd_tab)
        cmd_layout.setSpacing(8)

        cmd_hint = QLabel(
            "Define custom voice or text triggers mapped to safe actions "
            "(spoken reply, AI prompt, URL, app, folder, or built-in JARVIS command)."
        )
        cmd_hint.setWordWrap(True)
        cmd_hint.setObjectName("HudSecondary")
        cmd_layout.addWidget(cmd_hint)

        self._cmd_list = QListWidget()
        self._cmd_list.setMinimumHeight(130)
        self._cmd_list.currentRowChanged.connect(self._on_cmd_selected)
        cmd_layout.addWidget(self._cmd_list, 1)

        cmd_form = QFormLayout()
        cmd_form.setSpacing(6)
        self._cmd_trigger_edit = QLineEdit()
        self._cmd_trigger_edit.setPlaceholderText('e.g. "subah briefing", "work mode", "suno code kholo"')

        self._cmd_action_combo = QComboBox()
        for act_key in VALID_ACTION_TYPES:
            self._cmd_action_combo.addItem(ACTION_TYPE_LABELS[act_key], act_key)

        self._cmd_value_edit = QLineEdit()
        self._cmd_value_edit.setPlaceholderText(
            "e.g. Good morning sir | https://github.com | vscode | downloads | activate red mode"
        )
        self._cmd_enabled_cb = QCheckBox("Command Enabled")
        self._cmd_enabled_cb.setChecked(True)

        cmd_form.addRow("Trigger Phrase:", self._cmd_trigger_edit)
        cmd_form.addRow("Action Type:", self._cmd_action_combo)
        cmd_form.addRow("Target / Payload:", self._cmd_value_edit)
        cmd_form.addRow("", self._cmd_enabled_cb)
        cmd_layout.addLayout(cmd_form)

        cmd_btns = QHBoxLayout()
        add_cmd_btn = QPushButton("+ ADD / UPDATE")
        add_cmd_btn.setObjectName("PrimaryHudButton")
        add_cmd_btn.clicked.connect(self._on_add_custom_cmd)
        del_cmd_btn = QPushButton("DELETE SELECTED")
        del_cmd_btn.clicked.connect(self._on_delete_custom_cmd)
        preset_btn = QPushButton("+ WORK MODE PRESET")
        preset_btn.clicked.connect(self._on_add_preset_cmd)
        cmd_btns.addWidget(add_cmd_btn)
        cmd_btns.addWidget(del_cmd_btn)
        cmd_btns.addStretch(1)
        cmd_btns.addWidget(preset_btn)
        cmd_layout.addLayout(cmd_btns)

        self._cmd_status_lbl = QLabel("")
        self._cmd_status_lbl.setObjectName("HudSecondary")
        cmd_layout.addWidget(self._cmd_status_lbl)

        tabs.addTab(cmd_tab, "Custom Commands")
        self._refresh_custom_cmd_list()

        if 0 <= initial_tab < tabs.count():
            tabs.setCurrentIndex(initial_tab)

        root.addWidget(tabs, 1)

        # Action Buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("CANCEL")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("SAVE CONFIGURATION")
        save_btn.setObjectName("PrimaryHudButton")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    def _on_register_shortcut(self) -> None:
        _ok, msg = register_gnome_global_shortcut("<Primary>j")
        self._shortcut_status.setText(msg)

    def _refresh_custom_cmd_list(self) -> None:
        self._cmd_list.clear()
        for cmd in self._custom_store.list_all():
            state = "ON" if cmd.enabled else "OFF"
            lbl = ACTION_TYPE_LABELS.get(cmd.action_type, cmd.action_type)
            item = QListWidgetItem(f"[{state}] \"{cmd.trigger}\"  ->  {lbl}: {cmd.value}")
            item.setData(Qt.ItemDataRole.UserRole, cmd.id)
            self._cmd_list.addItem(item)

    def _on_cmd_selected(self, row: int) -> None:
        if row < 0:
            return
        item = self._cmd_list.item(row)
        cmd_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        cmd = next((c for c in self._custom_store.list_all() if c.id == cmd_id), None)
        if cmd is None:
            return
        self._cmd_trigger_edit.setText(cmd.trigger)
        idx = self._cmd_action_combo.findData(cmd.action_type)
        if idx >= 0:
            self._cmd_action_combo.setCurrentIndex(idx)
        self._cmd_value_edit.setText(cmd.value)
        self._cmd_enabled_cb.setChecked(cmd.enabled)

    def _on_add_custom_cmd(self) -> None:
        trig = self._cmd_trigger_edit.text().strip()
        act = str(self._cmd_action_combo.currentData() or "reply")
        val = self._cmd_value_edit.text().strip()
        try:
            saved = self._custom_store.upsert(trig, act, val, enabled=self._cmd_enabled_cb.isChecked())
        except ValueError as exc:
            self._cmd_status_lbl.setText(str(exc))
            return
        self._refresh_custom_cmd_list()
        self._cmd_trigger_edit.clear()
        self._cmd_value_edit.clear()
        self._cmd_status_lbl.setText(f"Saved custom command \"{saved.trigger}\".")

    def _on_delete_custom_cmd(self) -> None:
        item = self._cmd_list.currentItem()
        if item is None:
            return
        cmd_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if self._custom_store.remove(cmd_id):
            self._refresh_custom_cmd_list()
            self._cmd_status_lbl.setText("Deleted custom command.")

    def _on_add_preset_cmd(self) -> None:
        self._custom_store.upsert("work mode", "app", "vscode", enabled=True)
        self._custom_store.upsert("combat alert", "hud_command", "activate red mode", enabled=True)
        self._refresh_custom_cmd_list()
        self._cmd_status_lbl.setText('Added presets: "work mode" & "combat alert".')

    def _on_save(self) -> None:
        if self._clear_key_cb.isChecked():
            save_gemini_api_key("")
        elif self._gemini_key_edit.text().strip():
            save_gemini_api_key(self._gemini_key_edit.text().strip())

        phrases = [p.strip().lower() for p in self._wake_phrases_edit.text().split(",") if p.strip()]
        if not phrases:
            phrases = ["hey jarvis", "suno jarvis", "jarvis suno", "ok jarvis"]

        self._updated_settings = JarvisSettings(
            wake_word_enabled=self._wake_word_cb.isChecked(),
            wake_phrases=phrases,
            microphone_device=self._mic_combo.currentText(),
            speaker_device=self._spk_combo.currentText(),
            ai_provider=self._provider_combo.currentText(),
            ollama_base_url=self._settings.ollama_base_url,
            ollama_model=self._ollama_model_combo.currentText(),
            gemini_model=self._gemini_model_combo.currentText().strip() or "gemini-3.5-flash-lite",
            stt_model=self._stt_combo.currentText(),
            voice_name=self._voice_combo.currentText(),
            jarvis_voice_fx=self._jarvis_fx_cb.isChecked(),
            speech_speed=round(self._speed_slider.value() / 100.0, 2),
            continuous_voice=self._continuous_cb.isChecked(),
            auto_speak_responses=self._auto_speak_cb.isChecked(),
            camera_enabled=self._cam_cb.isChecked(),
            camera_source=self._cam_source_edit.text().strip() or "auto",
            gesture_sensitivity=round(self._sens_slider.value() / 100.0, 2),
            air_mouse_enabled=self._air_mouse_cb.isChecked(),
            launch_fullscreen=self._fullscreen_cb.isChecked(),
            autostart_enabled=self._autostart_cb.isChecked(),
            hud_accent=self._accent_combo.currentText(),
            animations_enabled=self._anim_cb.isChecked(),
            animation_fps=int(self._fps_combo.currentText()),
            grid_overlay=self._grid_cb.isChecked(),
        )
        self.accept()

    def updated_settings(self) -> JarvisSettings:
        return self._updated_settings
