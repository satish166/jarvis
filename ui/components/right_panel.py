"""Right HUD sidebar streamlined into 3 balanced Obsidian Glass cards."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config.settings import JarvisSettings, has_gemini_api_key
from core.hardware import HardwareProfile
from ui.components.hud_panel import HudPanel
from ui.components.vision_preview import VisionPreviewWidget
from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, get_palette, hex_rgba


class RightPanel(QWidget):
    """Displays AI engine switcher, camera/hand-gesture controls, and live activity + guard."""

    camera_toggle_requested = Signal(bool)
    air_mouse_toggle_requested = Signal(bool)
    open_vision_requested = Signal()
    rescan_cameras_requested = Signal()
    model_selected = Signal(str, str)

    def __init__(
        self,
        hardware: HardwareProfile,
        settings: JarvisSettings,
        palette: HudPalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._hardware = hardware
        self._settings = settings
        self._palette = palette or get_palette("cyan")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setStyleSheet("background: transparent;")
        outer.addWidget(scroll)

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        container.setMinimumWidth(240)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(2, 0, 0, 0)
        layout.setSpacing(9)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll.setWidget(container)

        # Card 1: Neural Engine & Provider Switcher
        self._brain_panel = HudPanel("NEURAL ENGINE", badge="READY", palette=self._palette)
        self._brain_panel.body_layout.setSpacing(5)
        self._brain_status_lbl = QLabel()
        self._brain_status_lbl.setWordWrap(True)
        self._brain_status_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600;")

        provider_row = QHBoxLayout()
        provider_row.setSpacing(8)
        self._gemini_card = QLabel("GEMINI\nSTANDBY")
        self._gemini_card.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._gemini_card.setFixedHeight(38)
        self._gemini_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._ollama_card = QLabel("OLLAMA\nREADY")
        self._ollama_card.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ollama_card.setFixedHeight(38)
        self._ollama_card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        provider_row.addWidget(self._gemini_card, 1)
        provider_row.addWidget(self._ollama_card, 1)

        self._model_selector = QComboBox()
        self._model_selector.setToolTip("Select active local Ollama or cloud Gemini model")
        self._model_selector.currentIndexChanged.connect(self._on_model_combo_changed)

        self._active_model_lbl = QLabel()
        self._active_model_lbl.setWordWrap(True)
        self._active_model_lbl.setObjectName("HudMono")
        self._active_model_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.accent_primary};")

        self._cloud_status_lbl = QLabel()
        self._cloud_status_lbl.setWordWrap(True)
        self._cloud_status_lbl.setObjectName("HudSecondary")
        self._cloud_status_lbl.setStyleSheet("font-size: 11px;")

        self._switch_provider_btn = QPushButton("SWITCH TO OLLAMA (LOCAL)")
        self._switch_provider_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._switch_provider_btn.setToolTip("Switch active chat provider between Gemini Cloud and local Ollama")
        self._switch_provider_btn.clicked.connect(self._on_quick_provider_switch)

        self._brain_panel.body_layout.addWidget(self._brain_status_lbl)
        self._brain_panel.body_layout.addLayout(provider_row)
        self._brain_panel.body_layout.addWidget(self._model_selector)
        self._brain_panel.body_layout.addWidget(self._active_model_lbl)
        self._brain_panel.body_layout.addWidget(self._cloud_status_lbl)
        self._brain_panel.body_layout.addWidget(self._switch_provider_btn)
        layout.addWidget(self._brain_panel)

        # Card 2: Vision, Optical Feed & Air Mouse
        self._vision_panel = HudPanel("VISION & GESTURES", badge="STANDBY", palette=self._palette)
        self._vision_panel.body_layout.setSpacing(5)
        self._vision_preview = VisionPreviewWidget(palette=self._palette)
        self._vision_preview.set_sensor_state(bool(hardware.cameras), active=False)

        self._cam_status_lbl = QLabel()
        self._cam_status_lbl.setWordWrap(True)
        self._cam_status_lbl.setStyleSheet("font-size: 11.5px; font-weight: 600;")

        self._gesture_status_lbl = QLabel(
            "Gestures: Open Palm • Thumbs • Index • 2-Finger • Swipe"
        )
        self._gesture_status_lbl.setWordWrap(True)
        self._gesture_status_lbl.setObjectName("HudSecondary")
        self._gesture_status_lbl.setStyleSheet("font-size: 11px;")

        cam_btn_row = QHBoxLayout()
        cam_btn_row.setSpacing(6)
        self._cam_toggle_btn = QPushButton("ENABLE CAMERA")
        self._cam_toggle_btn.setCheckable(True)
        self._cam_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cam_toggle_btn.clicked.connect(lambda checked: self.camera_toggle_requested.emit(checked))
        self._air_mouse_btn = QPushButton("AIR MOUSE")
        self._air_mouse_btn.setCheckable(True)
        self._air_mouse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._air_mouse_btn.setToolTip("Control cursor with hand & pinch click (Tony Stark style)")
        self._air_mouse_btn.clicked.connect(lambda checked: self.air_mouse_toggle_requested.emit(checked))
        self._vision_lab_btn = QPushButton("OPEN VISION LAB")
        self._vision_lab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._vision_lab_btn.clicked.connect(self.open_vision_requested.emit)
        cam_btn_row.addWidget(self._cam_toggle_btn, 1)
        cam_btn_row.addWidget(self._air_mouse_btn, 1)

        self._vision_panel.body_layout.addWidget(self._vision_preview)
        self._vision_panel.body_layout.addWidget(self._cam_status_lbl)
        self._vision_panel.body_layout.addWidget(self._gesture_status_lbl)
        self._vision_panel.body_layout.addLayout(cam_btn_row)
        self._vision_panel.body_layout.addWidget(self._vision_lab_btn)
        layout.addWidget(self._vision_panel)

        # Card 3: Unified Live Activity Feed + Automation Safe Guard Footer
        self._feed_panel = HudPanel("LIVE ACTIVITY & GUARD", badge="LIVE", palette=self._palette)
        self._feed_layout = QVBoxLayout()
        self._feed_layout.setContentsMargins(0, 0, 0, 0)
        self._feed_layout.setSpacing(6)
        self._feed_panel.body_layout.addLayout(self._feed_layout)

        self._guard_box = QFrame()
        self._guard_box.setObjectName("HudTelemetryBox")
        guard_col = QVBoxLayout(self._guard_box)
        guard_col.setContentsMargins(10, 7, 10, 7)
        guard_col.setSpacing(2)
        guard_hdr = QLabel("AUTOMATION SAFE GUARD • ALLOWLIST ACTIVE")
        guard_hdr.setObjectName("HudSectionTitle")
        guard_hdr.setStyleSheet("font-size: 9.5px; letter-spacing: 1.2px;")
        self._auto_status_lbl = QLabel(
            "Apps, browser, media, volume & screenshots enabled. Sensitive actions confirm."
        )
        self._auto_status_lbl.setWordWrap(True)
        self._auto_status_lbl.setObjectName("HudSecondary")
        self._auto_status_lbl.setStyleSheet("font-size: 10.5px;")
        guard_col.addWidget(guard_hdr)
        guard_col.addWidget(self._auto_status_lbl)

        self._feed_panel.body_layout.addStretch(1)
        self._feed_panel.body_layout.addWidget(self._guard_box)

        # Compatibility alias pointing to _feed_panel
        self._auto_panel = self._feed_panel
        layout.addWidget(self._feed_panel, 1)

        self.refresh_status(settings)

    def tick_vision(self, dt: float) -> None:
        self._vision_preview.tick(dt)

    def set_camera_frame(self, pixmap: QPixmap | None) -> None:
        self._vision_preview.set_frame(pixmap)

    def set_camera_active(self, active: bool) -> None:
        self._vision_preview.set_sensor_state(bool(self._hardware.cameras), active=active)
        self._cam_toggle_btn.blockSignals(True)
        self._cam_toggle_btn.setChecked(active)
        self._cam_toggle_btn.blockSignals(False)
        if active:
            self._cam_toggle_btn.setText("DISABLE CAMERA")
            self._cam_status_lbl.setText("Camera Active (Live Landmarks)")
            self._vision_panel.set_badge("LIVE", self._palette.status_ok)
        elif self._hardware.cameras:
            self._cam_toggle_btn.setText("ENABLE CAMERA")
            self._cam_status_lbl.setText(f"Camera Detected: {', '.join(self._hardware.cameras)} (Off)")
            self._vision_panel.set_badge("READY", self._palette.accent_primary)
            self._vision_preview.set_frame(None)
        else:
            self._cam_toggle_btn.setText("ENABLE CAMERA")
            self._vision_panel.set_badge("STANDBY", self._palette.text_muted)
            self._vision_preview.set_frame(None)

    def set_air_mouse_active(self, active: bool) -> None:
        self._air_mouse_btn.blockSignals(True)
        self._air_mouse_btn.setChecked(active)
        self._air_mouse_btn.setText("AIR MOUSE: ON" if active else "AIR MOUSE")
        self._air_mouse_btn.blockSignals(False)

    def set_gesture_pose(self, pose_text: str) -> None:
        self._gesture_status_lbl.setText(pose_text)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        for panel in (self._brain_panel, self._vision_panel, self._feed_panel):
            panel.set_palette(palette)
        self._vision_preview.set_palette(palette)
        self._active_model_lbl.setStyleSheet(f"font-size: 11px; color: {palette.accent_primary};")
        self._feed_panel.set_badge("LIVE", palette.accent_primary)
        for i in range(self._feed_layout.count()):
            row_frame = self._feed_layout.itemAt(i).widget()
            if isinstance(row_frame, QFrame):
                row_frame.setStyleSheet(
                    f"QFrame#JarvisActivityRow {{ background-color: {hex_rgba(palette.accent_primary, 12)}; "
                    f"border: 1px solid {palette.border_subtle}; border-radius: 10px; }}"
                )
        self.refresh_status(self._settings)

    def _on_quick_provider_switch(self) -> None:
        if self._settings.ai_provider == "gemini":
            self.model_selected.emit("ollama", self._settings.ollama_model or "llama3.2:3b")
        else:
            self.model_selected.emit("gemini", self._settings.gemini_model or "gemini-3.5-flash")

    def _on_model_combo_changed(self, index: int) -> None:
        if index < 0:
            return
        data = self._model_selector.itemData(index)
        if isinstance(data, str) and "|" in data:
            provider, model_name = data.split("|", 1)
            self.model_selected.emit(provider, model_name)

    def set_brain_busy(self, busy: bool, note: str = "") -> None:
        self._model_selector.setEnabled(not busy)
        self._switch_provider_btn.setEnabled(not busy)
        if busy:
            self._brain_panel.set_badge("THINKING", self._palette.accent_primary)
            if note:
                self._active_model_lbl.setText(note)
        else:
            self.refresh_status(self._settings)

    def refresh_status(self, settings: JarvisSettings) -> None:
        self._settings = settings

        self._model_selector.blockSignals(True)
        self._model_selector.clear()
        local_models = list(dict.fromkeys([settings.ollama_model, *self._hardware.ollama_models, "llama3.2:3b"]))
        for model_name in local_models:
            if model_name:
                self._model_selector.addItem(f"Ollama • {model_name}", f"ollama|{model_name}")
        gem_model = settings.gemini_model or "gemini-3.5-flash-lite"
        for gm in dict.fromkeys([gem_model, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"]):
            if gm:
                self._model_selector.addItem(f"Gemini • {gm}", f"gemini|{gm}")

        target_key = (
            f"{settings.ai_provider}|"
            f"{settings.ollama_model if settings.ai_provider == 'ollama' else gem_model}"
        )
        matched_idx = self._model_selector.findData(target_key)
        if matched_idx >= 0:
            self._model_selector.setCurrentIndex(matched_idx)
        self._model_selector.blockSignals(False)

        gemini_configured = has_gemini_api_key()
        if settings.ai_provider == "gemini" and gemini_configured:
            self._brain_panel.set_badge("GEMINI LIVE", self._palette.status_ok)
            self._brain_status_lbl.setText("Primary: Google Gemini Cloud (Local fallback armed)")
        elif settings.ai_provider == "gemini" and not gemini_configured:
            if self._hardware.ollama_running:
                self._brain_panel.set_badge("FALLBACK ARMED", self._palette.status_warn)
                self._brain_status_lbl.setText(
                    f"Gemini key missing -> Auto-fallback to Ollama ({settings.ollama_model})"
                )
            else:
                self._brain_panel.set_badge("OFFLINE", self._palette.status_crit)
                self._brain_status_lbl.setText("Gemini unconfigured & Ollama offline")
        elif self._hardware.ollama_running:
            self._brain_panel.set_badge("OLLAMA LIVE", self._palette.status_ok)
            self._brain_status_lbl.setText(
                f"Local Engine: Ollama Online ({len(self._hardware.ollama_models)} models)"
            )
        elif self._hardware.ollama_installed:
            self._brain_panel.set_badge("DAEMON STOPPED", self._palette.status_warn)
            self._brain_status_lbl.setText("Local Engine: Ollama installed, service inactive")
        else:
            self._brain_panel.set_badge("NOT FOUND", self._palette.status_crit)
            self._brain_status_lbl.setText("Local Engine: Ollama not detected")

        self._active_model_lbl.setText(
            f"Active: {settings.ai_provider.upper()} • "
            f"{settings.ollama_model if settings.ai_provider == 'ollama' else gem_model}"
        )
        gemini_ready = "Configured (.env)" if gemini_configured else "Not Linked (Local Fallback)"
        self._cloud_status_lbl.setText(f"Gemini Cloud: {gemini_ready}  •  Memory: Session Active")
        if settings.ai_provider == "gemini":
            self._switch_provider_btn.setText(f"SWITCH TO OLLAMA ({settings.ollama_model})")
        else:
            self._switch_provider_btn.setText(f"SWITCH TO GEMINI ({gem_model})")

        # Obsidian Glass dual provider status pills
        gem_border = self._palette.status_ok if gemini_configured else self._palette.status_warn
        gem_state = "LINKED" if gemini_configured else "NO KEY"
        if settings.ai_provider == "gemini" and gemini_configured:
            gem_border = self._palette.accent_primary
        self._gemini_card.setText(f"GEMINI CLOUD\n● {gem_state}")
        self._gemini_card.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 10px; font-weight: 700; "
            f"color: {gem_border}; background: {hex_rgba(gem_border, 20)}; "
            f"border: 1px solid {hex_rgba(gem_border, 125)}; border-radius: 10px; padding: 5px;"
        )

        oll_ok = self._hardware.ollama_running
        oll_border = (
            self._palette.accent_primary
            if settings.ai_provider == "ollama" and oll_ok
            else (self._palette.status_ok if oll_ok else self._palette.status_crit)
        )
        oll_state = settings.ollama_model if oll_ok else "OFFLINE"
        self._ollama_card.setText(f"OLLAMA LOCAL\n● {oll_state}")
        self._ollama_card.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 10px; font-weight: 700; "
            f"color: {oll_border}; background: {hex_rgba(oll_border, 20)}; "
            f"border: 1px solid {hex_rgba(oll_border, 125)}; border-radius: 10px; padding: 5px;"
        )

        # Camera & Vision
        has_ip_cam = bool(settings.camera_source and settings.camera_source.lower() != "auto")
        self._vision_preview.set_sensor_state(bool(self._hardware.cameras) or has_ip_cam, active=False)
        if self._hardware.cameras:
            cam_list = ", ".join(self._hardware.cameras)
            self._cam_status_lbl.setText(f"Camera Detected: {cam_list} (Off — privacy locked)")
            self._cam_toggle_btn.setEnabled(True)
            self._cam_toggle_btn.setText("ENABLE CAMERA")
            self._vision_panel.set_badge("READY", self._palette.accent_primary)
        elif has_ip_cam:
            self._cam_status_lbl.setText(f"IP Camera: {settings.camera_source[:36]} (Off)")
            self._cam_toggle_btn.setEnabled(True)
            self._cam_toggle_btn.setText("ENABLE CAMERA")
            self._vision_panel.set_badge("IP READY", self._palette.accent_primary)
        else:
            self._cam_status_lbl.setText("No USB /dev/video* (Use Vision Lab for IP Cam/Simulator)")
            self._cam_toggle_btn.setEnabled(False)
            self._cam_toggle_btn.setText("NO USB CAMERA")
            self._vision_panel.set_badge("NO DEVICE", self._palette.text_muted)
        self.set_air_mouse_active(settings.air_mouse_enabled)

    def push_activity(self, tag: str, message: str) -> None:
        tag_upper = tag.upper()
        tag_color = self._palette.accent_primary
        if tag_upper == "OK":
            tag_color = self._palette.status_ok
        elif tag_upper == "WARN":
            tag_color = self._palette.status_warn
        elif tag_upper == "ERR":
            tag_color = self._palette.status_crit

        item = QFrame()
        item.setObjectName("JarvisActivityRow")
        item.setStyleSheet(
            f"QFrame#JarvisActivityRow {{ background-color: {hex_rgba(self._palette.accent_primary, 12)}; "
            f"border: 1px solid {self._palette.border_subtle}; border-radius: 10px; }}"
        )
        row = QHBoxLayout(item)
        row.setContentsMargins(8, 5, 8, 5)
        row.setSpacing(8)

        badge = QLabel(tag_upper)
        badge.setFixedWidth(42)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 9px; font-weight: 700; "
            f"color: {tag_color}; background: {hex_rgba(tag_color, 18)}; "
            f"border: 1px solid {hex_rgba(tag_color, 120)}; border-radius: 6px; padding: 2px;"
        )

        text_lbl = QLabel(f"{datetime.now().strftime('%H:%M:%S')}  {message}")
        text_lbl.setWordWrap(True)
        text_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.text_primary};")

        row.addWidget(badge)
        row.addWidget(text_lbl, 1)

        self._feed_layout.insertWidget(0, item)
        while self._feed_layout.count() > 2:
            old = self._feed_layout.takeAt(self._feed_layout.count() - 1)
            if old and old.widget():
                evicted = old.widget()
                evicted.hide()
                evicted.setParent(None)
                evicted.deleteLater()
