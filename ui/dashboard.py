"""Main JARVIS futuristic PySide6 Command Center dashboard window."""

from __future__ import annotations

import io
import logging
import threading
import time
import wave

from PySide6.QtCore import QObject, QPointF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QKeySequence, QPainter, QPen, QPixmap, QRadialGradient, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtGui import QGuiApplication

from automation.media_control import control_media
from automation.system_control import list_top_processes
from config.settings import JarvisSettings, has_gemini_api_key, save_settings
from core.ai_manager import AIManager, AIResponse, AudioTurnResult
from core.assistant import JarvisAssistant
from core.conversation import ConversationMemory, ConversationTurn
from core.desktop_integration import set_autostart_enabled
from core.event_manager import AssistantState
from core.hardware import HardwareProfile, detect_hardware
from mobile.adb_controller import AdbBridge
from mobile.phone_actions import match_confirmation_intent, parse_mobile_command
from mobile.server import JarvisMobileServer, PhoneAgentCoordinator
from monitoring.system_monitor import SystemMonitor, SystemSnapshot
from ui.components.bottom_dock import BottomDock
from ui.components.center_panel import CenterPanel
from ui.components.header_bar import HeaderBar
from ui.components.hud_panel import HudPanel
from ui.components.left_panel import LeftPanel
from ui.components.right_panel import RightPanel
from ui.components.settings_dialog import SettingsDialog
from ui.components.vision_lab import VisionLabWidget
from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, build_stylesheet, get_palette
from vision.gesture_controller import GestureController
from voice.voice_manager import SentenceAccumulator, VoiceManager
from voice.wake_word import WakeWordListener

logger = logging.getLogger("jarvis.ui")


class _AIWorker(QObject):
    """Background worker executing LangChain inference without blocking the Qt UI."""

    token_received = Signal(str)
    response_ready = Signal(object)

    def __init__(
        self,
        ai_manager: AIManager,
        user_text: str,
        history: list[ConversationTurn],
        runtime_context: str,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__()
        self._ai_manager = ai_manager
        self._user_text = user_text
        self._history = history
        self._runtime_context = runtime_context
        self._cancel_event = cancel_event

    def run(self) -> None:
        response = self._ai_manager.generate(
            user_text=self._user_text,
            history=self._history,
            runtime_context=self._runtime_context,
            on_token=self.token_received.emit,
            cancel_event=self._cancel_event,
        )
        self.response_ready.emit(response)


class _DirectAudioWorker(QObject):
    """Send raw PCM WAV audio straight to Gemini (~1s), falling back to Whisper STT only when needed."""

    finished_audio = Signal(object, bytes, int)

    def __init__(
        self,
        ai_manager: AIManager,
        pcm_bytes: bytes,
        sample_rate: int,
        history: list[ConversationTurn],
        runtime_context: str,
        cancel_event: threading.Event,
        screen_image_b64: str = "",
    ) -> None:
        super().__init__()
        self._ai_manager = ai_manager
        self._pcm_bytes = pcm_bytes
        self._sample_rate = sample_rate
        self._history = history
        self._runtime_context = runtime_context
        self._cancel_event = cancel_event
        self._screen_image_b64 = screen_image_b64

    def run(self) -> None:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self._sample_rate)
            wf.writeframes(self._pcm_bytes)
        res = self._ai_manager.generate_from_audio(
            buf.getvalue(),
            mime_type="audio/wav",
            history=self._history,
            runtime_context=self._runtime_context,
            screen_image_b64=self._screen_image_b64,
            cancel_event=self._cancel_event,
        )
        self.finished_audio.emit(res, self._pcm_bytes, self._sample_rate)


class _HardwareMatrixView(QWidget):
    """Dedicated Hardware & Phase Readiness Matrix view accessible from the top nav bar."""

    def __init__(self, hardware: HardwareProfile, palette: HudPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)

        self._cards: list[HudPanel] = []
        sections = [
            (
                "HOST & COMPUTE",
                "VERIFIED",
                f"OS: {hardware.os_name}\n"
                f"Kernel: {hardware.kernel} ({hardware.architecture})\n"
                f"Host: {hardware.hostname}\n"
                f"CPU: {hardware.cpu_model}\n"
                f"Cores: {hardware.cpu_cores_physical} Physical / {hardware.cpu_cores_logical} Logical\n"
                f"Memory: {hardware.ram_total_gb:.1f} GiB RAM",
            ),
            (
                "GRAPHICS & DISPLAY",
                "CPU MODE" if not hardware.has_cuda else "CUDA",
                f"GPU: {hardware.gpu_name}\n"
                f"Compute Mode: {hardware.compute_mode}\n"
                f"CUDA Available: {'Yes' if hardware.has_cuda else 'No'}\n"
                f"Display Session: {hardware.display_session}\n"
                f"Primary Resolution: {hardware.screen_resolution}\n"
                f"Battery: {hardware.battery_note}",
            ),
            (
                "LOCAL & CLOUD AI",
                "ONLINE" if hardware.ollama_running else "CHECK",
                f"Ollama Installed: {'Yes' if hardware.ollama_installed else 'No'}\n"
                f"Ollama Service: {'Running' if hardware.ollama_running else 'Stopped / Unreachable'}\n"
                f"Detected Models: {', '.join(hardware.ollama_models) if hardware.ollama_models else 'None'}\n"
                f"AI Integration Phase: Phase 2 (LangChain + Ollama + Gemini fallback)",
            ),
            (
                "AUDIO & VISION I/O",
                "PROBED",
                f"Capture Devices: {len(hardware.audio_inputs)} ({hardware.audio_inputs[0] if hardware.audio_inputs else 'None'})\n"
                f"Playback Devices: {len(hardware.audio_outputs)} ({hardware.audio_outputs[0] if hardware.audio_outputs else 'None'})\n"
                f"Cameras (/dev/video*): {', '.join(hardware.cameras) if hardware.cameras else 'None detected'}\n"
                f"Voice Pipeline: Phase 3 & 4  •  Vision Gestures: Phase 5",
            ),
        ]

        for idx, (title, badge, body_text) in enumerate(sections):
            card = HudPanel(title, badge=badge, palette=self._palette)
            lbl = QLabel(body_text)
            lbl.setWordWrap(True)
            lbl.setObjectName("HudMono")
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lbl.setStyleSheet("font-size: 12px; line-height: 1.55;")
            card.body_layout.addWidget(lbl)
            card.body_layout.addStretch(1)
            grid.addWidget(card, idx // 2, idx % 2)
            self._cards.append(card)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        for card in self._cards:
            card.set_palette(palette)


class _HudCanvas(QWidget):
    """Root background painter providing cached Obsidian deep-space aura and constellation dots."""

    def __init__(self, palette: HudPalette, show_grid: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._show_grid = show_grid
        self._combat_core = False
        self._bg_cache: QPixmap | None = None
        self._cached_key: tuple[int, int, str, bool, bool] | None = None

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._bg_cache = None
        self.update()

    def set_show_grid(self, show: bool) -> None:
        self._show_grid = show
        self._bg_cache = None
        self.update()

    def set_combat_core(self, enabled: bool) -> None:
        if self._combat_core != enabled:
            self._combat_core = enabled
            self._bg_cache = None
            self.update()

    def _ensure_cache(self) -> QPixmap:
        w, h = self.width(), self.height()
        key = (w, h, self._palette.name, self._show_grid, self._combat_core)
        if self._bg_cache is not None and self._cached_key == key:
            return self._bg_cache

        pixmap = QPixmap(max(1, w), max(1, h))
        pixmap.fill(QColor(self._palette.bg_deep))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Deep obsidian radial atmosphere
        grad = QRadialGradient(QPointF(w * 0.5, h * 0.42), max(float(w), float(h)) * 0.72)
        grad.setColorAt(0.0, QColor(self._palette.bg_mid))
        grad.setColorAt(0.65, QColor(self._palette.bg_deep))
        grad.setColorAt(1.0, QColor(self._palette.bg_deep))
        painter.fillRect(pixmap.rect(), grad)

        # Soft top aurora sheen under floating glass header
        aurora = QRadialGradient(QPointF(w * 0.5, -h * 0.08), max(float(w), float(h)) * 0.55)
        a0 = QColor(self._palette.accent_secondary)
        a0.setAlpha(26)
        a1 = QColor(self._palette.accent_primary)
        a1.setAlpha(10)
        aurora.setColorAt(0.0, a0)
        aurora.setColorAt(0.45, a1)
        aurora.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(pixmap.rect(), aurora)

        # Focused subtle core halo strictly behind the center JARVIS orb
        core_r = max(140.0, min(float(w), float(h)) * 0.27)
        core_halo = QRadialGradient(QPointF(w * 0.5, h * 0.34), core_r)
        hc = QColor("#FF2A4D" if self._combat_core else self._palette.accent_primary)
        hc.setAlpha(36 if self._combat_core else 22)
        core_halo.setColorAt(0.0, hc)
        core_halo.setColorAt(0.55, QColor(hc.red(), hc.green(), hc.blue(), 10))
        core_halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(pixmap.rect(), core_halo)

        # Ultra-minimal constellation dot field (replaces legacy wireframe grid)
        if self._show_grid:
            dot_c = QColor(self._palette.accent_primary)
            step = 34
            painter.setPen(Qt.PenStyle.NoPen)
            for x in range(step // 2, w, step):
                for y in range(step // 2, h, step):
                    nx = (x - w * 0.5) / max(1.0, w * 0.5)
                    ny = (y - h * 0.45) / max(1.0, h * 0.55)
                    falloff = max(0.0, 1.0 - (nx * nx + ny * ny) * 0.72)
                    alpha = int(26 * falloff)
                    if alpha > 2:
                        dot_c.setAlpha(alpha)
                        painter.setBrush(dot_c)
                        painter.drawEllipse(QPointF(float(x), float(y)), 1.0, 1.0)

        painter.end()
        self._bg_cache = pixmap
        self._cached_key = key
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        cache = self._ensure_cache()
        painter = QPainter(self)
        rect = event.rect()
        painter.drawPixmap(rect, cache, rect)


class JarvisDashboard(QMainWindow):
    """Futuristic Tony Stark inspired JARVIS desktop command center."""

    def __init__(
        self,
        settings: JarvisSettings,
        hardware: HardwareProfile,
        monitor: SystemMonitor | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._hardware = hardware
        self._monitor = monitor or SystemMonitor()
        self._assistant = JarvisAssistant(settings, hardware, monitor=self._monitor)
        self._ai_manager = self._assistant.ai_manager
        self._memory = self._assistant.memory
        self._voice_manager = VoiceManager(settings, parent=self)
        self._wake_listener = WakeWordListener(
            settings.microphone_device,
            stt_engine=self._voice_manager.stt_engine,
            wake_phrases=settings.wake_phrases,
            parent=self,
        )
        self._gesture_ctrl = GestureController(sensitivity=settings.gesture_sensitivity, parent=self)
        self._gesture_ctrl.set_camera_source(settings.camera_source)
        self._mobile_adb = AdbBridge(settings.adb_target)
        self._mobile_coordinator = PhoneAgentCoordinator(
            self._assistant,
            settings,
            adb=self._mobile_adb,
            tts_engine=self._voice_manager._tts,
        )
        self._mobile_server: JarvisMobileServer | None = None
        if settings.mobile_bridge_enabled:
            try:
                self._mobile_server = JarvisMobileServer(
                    self._mobile_coordinator,
                    http_port=settings.mobile_bridge_port,
                )
                self._mobile_server.start()
            except Exception as exc:
                logger.warning("Mobile bridge failed to start: %s", exc)
                self._mobile_server = None
        self._sentence_acc = SentenceAccumulator()
        self._ai_thread: QThread | None = None
        self._ai_worker: _AIWorker | None = None
        self._ai_cancel_event: threading.Event | None = None
        self._pre_combat_accent = settings.hud_accent if settings.hud_accent != "combat_red" else "cyan"
        self._palette = get_palette(self._pre_combat_accent if settings.hud_accent == "combat_red" else settings.hud_accent)
        self._paused = False
        self._desktop_screen_share = False
        self._command_history: list[str] = []
        self._mic_muted = False
        self._last_tick = time.monotonic()
        self._last_snapshot: SystemSnapshot | None = None

        self.setWindowTitle("J.A.R.V.I.S — Personal AI Command Center")
        self.setMinimumSize(1180, 720)
        self.resize(1520, 900)

        self._canvas = _HudCanvas(self._palette, show_grid=settings.grid_overlay)
        self.setCentralWidget(self._canvas)

        root = QVBoxLayout(self._canvas)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(12)

        # Top HUD Bar
        self._header = HeaderBar(palette=self._palette)
        self._header.view_changed.connect(self._on_view_changed)
        self._header.combat_toggled.connect(self._toggle_combat_mode)
        self._header.fullscreen_requested.connect(self.toggle_fullscreen)
        self._header.settings_requested.connect(self.open_settings)
        self._header.set_combat_state(settings.hud_accent == "combat_red")
        root.addWidget(self._header)

        # View Stack (Command Center | System Monitor | Hardware Matrix)
        self._view_stack = QStackedWidget()
        root.addWidget(self._view_stack, 1)

        # Page 0: Primary 3-column Command Center HUD
        command_page = QWidget()
        cmd_layout = QHBoxLayout(command_page)
        cmd_layout.setContentsMargins(0, 0, 0, 0)
        cmd_layout.setSpacing(14)

        self._left_panel = LeftPanel(self._hardware, palette=self._palette)
        self._left_panel.setMinimumWidth(282)
        self._left_panel.setMaximumWidth(360)

        self._center_panel = CenterPanel(palette=self._palette)
        self._center_panel.command_submitted.connect(self._handle_command)
        self._center_panel.stop_requested.connect(self._stop_generation)
        self._center_panel.voice_talk_requested.connect(self._on_voice_pill_clicked)
        self._center_panel.speak_requested.connect(self._on_replay_speech)
        self._center_panel.state_selected.connect(self._on_state_selected)
        self._center_panel.mic_toggled.connect(self._on_mic_toggled)

        self._right_panel = RightPanel(self._hardware, self._settings, palette=self._palette)
        self._right_panel.setMinimumWidth(282)
        self._right_panel.setMaximumWidth(360)
        self._right_panel.camera_toggle_requested.connect(lambda c: self._on_camera_toggle(c))
        self._right_panel.air_mouse_toggle_requested.connect(self._on_air_mouse_toggle)
        self._right_panel.open_vision_requested.connect(lambda: self._on_view_changed("vision"))
        self._right_panel.rescan_cameras_requested.connect(self._on_rescan_cameras)
        self._right_panel.model_selected.connect(self._on_dashboard_model_selected)

        cmd_layout.addWidget(self._left_panel, 21)
        cmd_layout.addWidget(self._center_panel, 56)
        cmd_layout.addWidget(self._right_panel, 23)
        self._view_stack.addWidget(command_page)

        # Page 1: Vision & Stark Air Mouse Lab
        self._vision_lab = VisionLabWidget(self._hardware, self._settings, palette=self._palette)
        self._vision_lab.camera_toggle_requested.connect(self._on_camera_toggle)
        self._vision_lab.air_mouse_toggle_requested.connect(self._on_air_mouse_toggle)
        self._vision_lab.rescan_cameras_requested.connect(self._on_rescan_cameras)
        self._vision_lab.portal_auth_requested.connect(self._on_portal_auth_requested)
        self._vision_lab.simulated_hand_moved.connect(self._gesture_ctrl.process_simulated_hand)
        self._view_stack.addWidget(self._vision_lab)

        # Page 2: Expanded System Monitor view (reuses a dedicated snapshot panel)
        sys_page = QWidget()
        sys_layout = QVBoxLayout(sys_page)
        sys_layout.setContentsMargins(0, 0, 0, 0)
        self._expanded_sys_panel = HudPanel(
            "EXTENDED SYSTEM TELEMETRY & RUNNING PROCESSES",
            badge="PHASE 7 LIVE",
            palette=self._palette,
        )
        self._expanded_sys_label = QLabel("Collecting real-time metrics...")
        self._expanded_sys_label.setWordWrap(True)
        self._expanded_sys_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._expanded_sys_label.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 13px; line-height: 1.6;"
        )
        self._expanded_sys_panel.body_layout.addWidget(self._expanded_sys_label)
        self._expanded_sys_panel.body_layout.addStretch(1)
        sys_layout.addWidget(self._expanded_sys_panel)
        self._view_stack.addWidget(sys_page)

        # Page 2: Hardware Matrix
        self._hw_matrix = _HardwareMatrixView(self._hardware, palette=self._palette)
        self._view_stack.addWidget(self._hw_matrix)

        # Bottom Command Dock
        self._bottom_dock = BottomDock(self._settings, palette=self._palette)
        self._bottom_dock.history_clicked.connect(lambda cmd: self._center_panel.set_input_text(cmd, focus=True))
        self._bottom_dock.voice_pill_clicked.connect(self._on_voice_pill_clicked)
        self._bottom_dock.quick_action_triggered.connect(self._on_quick_action)
        root.addWidget(self._bottom_dock)

        # Keyboard shortcuts: F11 fullscreen, Ctrl+M mute, Ctrl+L focus input, Escape stop
        self._f11_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F11), self)
        self._f11_shortcut.activated.connect(self.toggle_fullscreen)
        self._mute_shortcut = QShortcut(QKeySequence("Ctrl+M"), self)
        self._mute_shortcut.activated.connect(lambda: self._on_quick_action("mute"))
        self._focus_shortcut = QShortcut(QKeySequence("Ctrl+L"), self)
        self._focus_shortcut.activated.connect(lambda: self._center_panel._input.setFocus())
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.activated.connect(self._stop_generation)

        # Apply QSS stylesheet & initial settings (honoring isolated Combat Core if saved)
        self._apply_theme(get_palette(self._settings.hud_accent))
        self._center_panel.set_animations_enabled(self._settings.animations_enabled)
        self._wire_voice_manager()
        self._wire_wake_and_vision()

        # Timers: 1s telemetry/clock + ~30fps UI animation loop
        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(1000)
        self._telemetry_timer.timeout.connect(self._refresh_telemetry)
        self._telemetry_timer.start()

        self._anim_timer = QTimer(self)
        self._configure_animation_timer()
        self._anim_timer.timeout.connect(self._step_animation)
        self._anim_timer.start()

        # Initial data & welcome banner
        self._sync_core_telemetry()
        self._refresh_telemetry()
        self._seed_initial_feed()

        if self._settings.launch_fullscreen:
            self.showFullScreen()
            self._header.set_fullscreen_state(True)

    def _configure_animation_timer(self) -> None:
        fps = max(15, min(60, self._settings.animation_fps))
        self._anim_timer.setInterval(max(16, int(1000 / fps)))

    def _apply_theme(self, palette: HudPalette) -> None:
        is_combat_core = palette.name == "combat_red"
        ui_palette = (
            get_palette(self._pre_combat_accent or "cyan")
            if is_combat_core
            else palette
        )
        self._palette = ui_palette
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(ui_palette))
        self._canvas.set_combat_core(is_combat_core)
        self._canvas.set_palette(ui_palette)
        self._header.set_palette(ui_palette)
        self._header.set_combat_state(is_combat_core)
        self._left_panel.set_palette(ui_palette)
        self._center_panel.set_palette(ui_palette)
        if is_combat_core:
            self._center_panel.set_core_palette(palette)
        if hasattr(self, "_mobile_coordinator"):
            self._mobile_coordinator.set_combat_core(is_combat_core)
        self._right_panel.set_palette(ui_palette)
        self._bottom_dock.set_palette(ui_palette)
        self._vision_lab.set_palette(ui_palette)
        self._expanded_sys_panel.set_palette(ui_palette)
        self._hw_matrix.set_palette(ui_palette)

    def _wire_voice_manager(self) -> None:
        vm = self._voice_manager
        vm.input_level_changed.connect(self._center_panel.set_waveform_level)
        vm.output_level_changed.connect(self._center_panel.set_waveform_level)
        vm.listening_changed.connect(self._on_voice_listening_changed)
        vm.transcribing_changed.connect(self._on_voice_transcribing_changed)
        vm.speaking_changed.connect(self._on_voice_speaking_changed)
        vm.transcript_ready.connect(self._on_voice_transcript)
        vm.audio_captured.connect(self._on_voice_audio_captured)
        vm.barge_in_detected.connect(self._on_voice_barge_in)
        vm.devices_changed.connect(lambda _i, _o: self._sync_voice_status_ui())
        vm.status_message.connect(lambda msg: self._right_panel.push_activity("INFO", msg))
        vm.error_occurred.connect(self._on_voice_error)
        self._sync_direct_audio_mode()
        self._sync_voice_status_ui()

    def _sync_direct_audio_mode(self) -> None:
        use_direct = self._settings.ai_provider == "gemini" and has_gemini_api_key()
        self._voice_manager.set_direct_audio_mode(use_direct)

    def _sync_voice_status_ui(self) -> None:
        has_mic = self._voice_manager.has_real_microphone()
        if self._mic_muted:
            self._center_panel.set_voice_status("MIC: MUTED (AUDIO CAPTURE DISABLED)", "◉ TALK", self._palette.status_crit)
        elif self._voice_manager.is_speaking():
            self._center_panel.set_voice_status(
                f"SPEAKING ({self._settings.voice_name}) • CLICK TO INTERRUPT",
                "■ INTERRUPT",
                self._palette.status_ok,
            )
        elif self._voice_manager.is_transcribing():
            self._center_panel.set_voice_status("TRANSCRIBING SPEECH...", "◉ TALK", self._palette.accent_primary)
        elif self._voice_manager.is_listening():
            self._center_panel.set_voice_status("LISTENING • SPEAK NATURALLY...", "■ STOP", self._palette.accent_primary)
        elif not has_mic:
            self._center_panel.set_voice_status(
                "VOICE READY • NO MIC DETECTED (TYPE OR PLUG IN MIC)",
                "◉ TALK",
                self._palette.text_secondary,
            )
        else:
            self._center_panel.set_voice_status(
                f"VOICE READY ({self._settings.stt_model}) • CLICK TALK TO SPEAK",
                "◉ TALK",
                self._palette.text_secondary,
            )
        self._bottom_dock.refresh_voice_status(
            self._settings,
            mic_muted=self._mic_muted,
            listening=self._voice_manager.is_listening(),
            speaking=self._voice_manager.is_speaking(),
            has_mic=has_mic,
        )

    def _wire_wake_and_vision(self) -> None:
        self._wake_listener.wake_phrase_detected.connect(self._on_wake_phrase_triggered)
        self._wake_listener.error_occurred.connect(lambda msg: self._right_panel.push_activity("WARN", msg))

        self._gesture_ctrl.frame_ready.connect(self._on_camera_frame_ready)
        self._gesture_ctrl.pose_changed.connect(self._on_pose_changed)
        self._gesture_ctrl.camera_state_changed.connect(self._on_camera_state_changed)
        self._gesture_ctrl.gesture_triggered.connect(self._on_gesture_triggered)
        self._gesture_ctrl.air_mouse_updated.connect(self._vision_lab.update_air_frame)
        self._gesture_ctrl.air_mouse_state_changed.connect(self._on_air_mouse_state_changed)
        self._gesture_ctrl.error_occurred.connect(lambda msg: self._right_panel.push_activity("WARN", msg))
        caps = self._gesture_ctrl.mouse_driver.capabilities()
        self._vision_lab.set_air_mouse_active(self._settings.air_mouse_enabled, caps.detail)
        if self._settings.air_mouse_enabled:
            self._gesture_ctrl.set_air_mouse_enabled(True)
        self._sync_wake_word_listener()

    def _on_camera_frame_ready(self, pixmap: QPixmap) -> None:
        self._right_panel.set_camera_frame(pixmap)
        self._vision_lab.set_camera_frame(pixmap)

    def _on_pose_changed(self, pose_text: str) -> None:
        self._right_panel.set_gesture_pose(pose_text)
        self._vision_lab.set_pose(pose_text)

    def _on_camera_state_changed(self, active: bool) -> None:
        self._right_panel.set_camera_active(active)
        self._vision_lab.set_camera_active(active)

    def _on_air_mouse_state_changed(self, active: bool, detail: str) -> None:
        self._right_panel.set_air_mouse_active(active)
        self._vision_lab.set_air_mouse_active(active, detail)

    def _sync_wake_word_listener(self) -> None:
        speaking_barge_in = (
            self._voice_manager.is_speaking()
            and not self._voice_manager.is_barge_in_monitoring()
            and not self._mic_muted
            and not self._paused
            and self._voice_manager.has_real_microphone()
        )
        should_listen_wake = speaking_barge_in or (
            self._settings.wake_word_enabled
            and not self._mic_muted
            and not self._paused
            and self._voice_manager.has_real_microphone()
            and not self._voice_manager.is_listening()
            and not self._voice_manager.is_transcribing()
            and not self._voice_manager.is_speaking()
            and not self._voice_manager.is_voice_session_active()
        )
        self._wake_listener.set_barge_in_mode(speaking_barge_in)
        if should_listen_wake and not self._wake_listener.is_active():
            self._wake_listener.set_microphone_device(self._settings.microphone_device)
            self._wake_listener.set_wake_phrases(self._settings.wake_phrases)
            self._wake_listener.start()
        elif not should_listen_wake and self._wake_listener.is_active():
            self._wake_listener.stop()

    def _on_wake_phrase_triggered(self, wake_word: str, score: float, trailing_cmd: str) -> None:
        was_busy = self._voice_manager.is_speaking() or (
            self._ai_thread is not None and self._ai_thread.isRunning()
        )
        if was_busy:
            self._stop_generation()
            self._right_panel.push_activity("WARN", f"Voice barge-in '{wake_word}' interrupted response")
        else:
            self._right_panel.push_activity("OK", f"Wake phrase '{wake_word}' detected ({score:.2f})")

        self._voice_manager.set_voice_session_active(self._settings.continuous_voice)
        clean_tail = trailing_cmd.strip(" ,.!?:;-")
        if clean_tail and clean_tail.lower() not in ("ruko", "stop", "ruk", "chup", "band karo", "bas karo"):
            self.bring_to_front_and_listen(start_mic=False)
            self._handle_command(clean_tail)
        else:
            self.bring_to_front_and_listen(start_mic=True)

    def _on_gesture_triggered(self, gesture_id: str, desc: str) -> None:
        self._right_panel.push_activity("OK", f"Gesture: {desc}")
        if gesture_id == "open_palm":
            self._paused = not self._paused
            if self._paused:
                self._voice_manager.interrupt_speech()
                self._voice_manager.stop_listening()
                self._center_panel.set_state(AssistantState.PAUSED)
                self._center_panel.add_message("JARVIS", "Assistant paused via Open Palm gesture.")
            else:
                self._center_panel.set_state(AssistantState.IDLE)
                self._center_panel.add_message("JARVIS", "Assistant resumed.")
            self._sync_wake_word_listener()
        elif gesture_id == "thumbs_up":
            if self._assistant.router.has_pending_confirmation:
                res = self._assistant.router.resolve_confirmation(True)
                self._center_panel.add_message("JARVIS", res.reply)
        elif gesture_id == "thumbs_down":
            if self._assistant.router.has_pending_confirmation:
                res = self._assistant.router.resolve_confirmation(False)
                self._center_panel.add_message("JARVIS", res.reply)
            else:
                self._stop_generation()
        elif gesture_id == "index_point":
            self._center_panel._input.setFocus()
        elif gesture_id == "two_fingers":
            _ok, msg = control_media("play_pause")
            self._right_panel.push_activity("INFO", msg)
        elif gesture_id in ("swipe_left", "swipe_right"):
            order = ("command", "vision", "system", "hardware")
            cur = self._view_stack.currentIndex()
            nxt = (cur + (1 if gesture_id == "swipe_right" else -1)) % len(order)
            self._on_view_changed(order[nxt])

    def _toggle_combat_mode(self) -> None:
        if self._settings.hud_accent == "combat_red":
            target = self._pre_combat_accent or "cyan"
            msg = "Combat protocol disengaged. Center AI Core restored."
        else:
            self._pre_combat_accent = self._settings.hud_accent
            target = "combat_red"
            msg = "Combat core engaged. Center JARVIS circle switched to Crimson."
        self._set_accent_theme(target)
        self._center_panel.add_message("JARVIS", msg)

    def _set_accent_theme(self, accent: str) -> None:
        if accent != "combat_red":
            self._pre_combat_accent = accent
        self._settings.hud_accent = accent
        save_settings(self._settings)
        palette = get_palette(accent)
        self._apply_theme(palette)
        self._header.set_combat_state(accent == "combat_red")
        rgb_hex = self._palette.accent_primary.lstrip("#")
        self._gesture_ctrl.set_accent_rgb(
            (int(rgb_hex[0:2], 16), int(rgb_hex[2:4], 16), int(rgb_hex[4:6], 16))
        )
        self._right_panel.refresh_status(self._settings)
        self._refresh_telemetry()
        self._sync_voice_status_ui()

    def bring_to_front_and_listen(self, start_mic: bool = True) -> None:
        """Raise/focus JARVIS window (e.g. via global Ctrl+J) and arm voice if ready."""
        if self._settings.launch_fullscreen:
            self.showFullScreen()
        else:
            self.showNormal()
        self.raise_()
        self.activateWindow()
        self._center_panel._input.setFocus()
        if start_mic and not self._mic_muted and not self._paused and self._voice_manager.has_real_microphone():
            self._voice_manager.set_voice_session_active(self._settings.continuous_voice)
            if not self._voice_manager.is_listening() and not self._voice_manager.is_speaking():
                self._wake_listener.stop()
                self._voice_manager.start_listening()
        elif self._settings.continuous_voice and not self._mic_muted and not self._paused:
            self._voice_manager.set_voice_session_active(True)

    def _on_voice_listening_changed(self, listening: bool) -> None:
        if listening:
            self._wake_listener.stop()
            self._center_panel.set_state(AssistantState.LISTENING)
        elif not self._voice_manager.is_speaking() and not self._voice_manager.is_transcribing():
            self._center_panel.set_state(AssistantState.MUTED if self._mic_muted else AssistantState.IDLE)
            self._sync_wake_word_listener()
        self._sync_voice_status_ui()

    def _on_voice_transcribing_changed(self, transcribing: bool) -> None:
        if transcribing:
            self._center_panel.set_state(AssistantState.THINKING)
        self._sync_voice_status_ui()

    def _on_voice_speaking_changed(self, speaking: bool) -> None:
        if speaking:
            self._center_panel.set_state(AssistantState.SPEAKING)
        elif not self._voice_manager.is_listening():
            self._center_panel.set_state(AssistantState.MUTED if self._mic_muted else AssistantState.IDLE)
        self._sync_wake_word_listener()
        self._sync_voice_status_ui()

    def _on_voice_transcript(self, text: str, lang: str) -> None:
        self._right_panel.push_activity("OK", f"Voice STT [{lang or 'auto'}]: {text[:48]}")
        self._handle_command(text)

    def _on_voice_barge_in(self) -> None:
        if self._ai_cancel_event is not None:
            self._ai_cancel_event.set()
        self._right_panel.push_activity("WARN", "Interrupted by your speech — listening now")

    def _on_voice_audio_captured(self, pcm_bytes: bytes, sample_rate: int) -> None:
        if self._ai_thread is not None and self._ai_thread.isRunning():
            self._stop_generation()

        history = self._memory.get_window_turns()
        runtime_ctx = self._build_runtime_context()
        screen_b64 = ""
        if self._desktop_screen_share:
            from automation.system_control import capture_screen_jpeg_b64

            screen_b64 = capture_screen_jpeg_b64()
        self._ai_cancel_event = threading.Event()
        self._center_panel.set_busy(True)
        self._center_panel.set_state(AssistantState.THINKING)
        self._right_panel.set_brain_busy(True, "Direct Voice AI...")

        thread = QThread(self)
        worker = _DirectAudioWorker(
            self._ai_manager,
            pcm_bytes,
            sample_rate,
            history,
            runtime_ctx,
            self._ai_cancel_event,
            screen_image_b64=screen_b64,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished_audio.connect(self._on_direct_audio_ready)
        worker.finished_audio.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_ai_thread_refs)
        self._ai_thread = thread
        self._ai_worker = worker
        thread.start()

    def _on_direct_audio_ready(self, result: AudioTurnResult, pcm_bytes: bytes, sample_rate: int) -> None:
        self._voice_manager.finish_direct_audio()
        self._center_panel.set_busy(False)
        self._right_panel.set_brain_busy(False)

        if result.fallback_needed:
            # Offline or Ollama active: smoothly run Whisper STT -> normal command/AI flow
            self._right_panel.push_activity("INFO", "Direct audio fallback -> local STT/Ollama")
            stt_res = self._voice_manager.stt_engine.transcribe_pcm16(pcm_bytes, sample_rate=sample_rate)
            if stt_res.text:
                self._handle_command(stt_res.text)
            else:
                self._voice_manager.resume_continuous_listening()
            return

        transcript = (result.transcript or "[Voice]").strip()
        if result.intent == "command" and transcript and transcript != "[Voice]":
            self._handle_command(transcript)
            return

        self._center_panel.add_message("USER", transcript, is_user=True)
        if not self._command_history or self._command_history[-1] != transcript:
            self._command_history.append(transcript)
            self._bottom_dock.set_history(self._command_history)
        self._memory.add_user_message(transcript)

        reply = result.reply.strip() or "Haan bolo, sun raha hoon!"
        self._memory.add_assistant_message(reply, provider=result.provider, model=result.model)
        badge = f"{result.provider.upper()}/{result.model} (VOICE)"
        self._center_panel.add_message("JARVIS", reply, meta_suffix=badge)
        self._sync_core_telemetry()
        self._right_panel.push_activity("OK", f"Direct Voice {result.model} • {result.latency_ms}ms")
        if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
            self._voice_manager.enqueue_speech(reply)
        elif not self._voice_manager.is_speaking():
            self._voice_manager.resume_continuous_listening()

    def _on_voice_error(self, msg: str) -> None:
        self._right_panel.push_activity("WARN", msg)
        self._center_panel.set_voice_status(msg.upper(), "◉ TALK", self._palette.status_warn)

    def _seed_initial_feed(self) -> None:
        self._right_panel.push_activity("OK", "Phase 3 Voice & Phase 2 AI Brain initialized")
        self._right_panel.push_activity(
            "INFO",
            f"Hardware: {self._hardware.cpu_cores_logical}T CPU, "
            f"{self._hardware.ram_total_gb:.0f}G RAM, {self._hardware.compute_mode}",
        )
        if self._voice_manager.has_real_microphone():
            self._right_panel.push_activity("OK", f"Microphone ready ({self._settings.microphone_device})")
        else:
            self._right_panel.push_activity("WARN", "No microphone attached (hot-plug auto-detected)")

        self._center_panel.add_message(
            "JARVIS",
            "Good day, sir. All J.A.R.V.I.S. subsystems are online.\n"
            f"AI Brain: {self._settings.ai_provider.upper()} (auto-fallback to Ollama {self._settings.ollama_model}).\n"
            f"Voice: faster-whisper ({self._settings.stt_model}) + Piper ({self._settings.voice_name}) | Global Shortcut: Ctrl+J.\n"
            "Try: 'open chrome', 'increase volume', 'take a screenshot', 'activate red mode', or ask anything in English/Hindi/Hinglish.",
            is_user=False,
        )

    def _sync_core_telemetry(self) -> None:
        provider = self._settings.ai_provider.upper()
        model = self._settings.gemini_model if provider == "GEMINI" else self._settings.ollama_model
        self._center_panel.set_core_telemetry(
            f"BRAIN: {provider}",
            model.upper(),
            len(self._memory.turns) // 2,
        )

    def _on_replay_speech(self, text: str) -> None:
        if not text.strip():
            return
        if self._voice_manager.is_speaking():
            self._voice_manager.interrupt_speech()
            return
        self._voice_manager.enqueue_speech(text)

    def _step_animation(self) -> None:
        if self.isMinimized():
            return
        now = time.monotonic()
        dt = min(0.1, max(0.008, now - self._last_tick))
        self._last_tick = now
        if self._settings.animations_enabled:
            self._center_panel.tick(dt)
            self._left_panel.step_animations()
            self._right_panel.tick_vision(dt)

    def _refresh_telemetry(self) -> None:
        self._header.update_clock()
        snap = self._monitor.sample()
        self._last_snapshot = snap
        ai_busy = self._ai_thread is not None and self._ai_thread.isRunning()
        header_status = "AI ACTIVE" if (ai_busy and snap.status_label == "HIGH LOAD") else snap.status_label
        self._header.update_system_status(header_status)
        self._left_panel.update_snapshot(snap)

        batt_line = (
            f"{snap.battery_percent:.0f}% ({'AC Plugged' if snap.battery_plugged else 'Discharging'})"
            if snap.battery_percent is not None
            else self._hardware.battery_note
        )
        procs_lines = ""
        if self._view_stack.currentIndex() == 1:
            procs = list_top_processes(8)
            formatted = "\n".join(
                f"  {p['pid']:<7} {str(p['name'])[:26]:<28} CPU {p['cpu']:5.1f}%  RAM {p['mem']:5.1f}%"
                for p in procs
            )
            procs_lines = f"\nTOP RUNNING PROCESSES:\n{formatted}"

        temp_line = (
            f"CPU {snap.cpu_temp_c:.0f}°C" if snap.cpu_temp_c is not None else "N/A"
        ) + (f" | GPU {snap.gpu_temp_c:.0f}°C" if snap.gpu_temp_c is not None else "")
        self._expanded_sys_label.setText(
            f"SYSTEM HEALTH     : {snap.status_label}{' [THERMAL ALERT]' if snap.thermal_alert else ''}\n"
            f"UPTIME            : {snap.uptime_str}\n"
            f"CPU UTILIZATION   : {snap.cpu_percent:.1f}%  ({snap.cpu_freq_mhz:.0f} MHz) | Thermals: {temp_line}\n"
            f"MEMORY USAGE      : {snap.ram_used_gb:.1f} / {snap.ram_total_gb:.1f} GiB ({snap.ram_percent:.1f}%)\n"
            f"ROOT STORAGE (/)  : {snap.disk_used_gb:.1f} / {snap.disk_total_gb:.1f} GiB ({snap.disk_percent:.1f}%)\n"
            f"GRAPHICS / MODE   : {self._hardware.gpu_name} [{self._hardware.compute_mode}]\n"
            f"POWER / BATTERY   : {batt_line}\n"
            f"NETWORK           : {snap.net_interface} ({snap.net_ip}) — "
            f"↓ {snap.net_rx_kbps:.1f} KB/s | ↑ {snap.net_tx_kbps:.1f} KB/s\n"
            f"DISPLAY           : {self._hardware.display_session} ({self._hardware.screen_resolution})"
            f"{procs_lines}"
        )

    def _on_view_changed(self, view_key: str) -> None:
        mapping = {"command": 0, "vision": 1, "system": 2, "hardware": 3}
        idx = mapping.get(view_key, 0)
        self._view_stack.setCurrentIndex(idx)
        self._header.set_active_view(view_key)
        self._right_panel.push_activity("INFO", f"Switched view -> {view_key.upper()}")

    def _on_state_selected(self, state: AssistantState) -> None:
        if self._mic_muted and state == AssistantState.LISTENING:
            self._center_panel.set_mic_muted(False)
            self._mic_muted = False
            self._bottom_dock.refresh_voice_status(self._settings, mic_muted=False)
        self._center_panel.set_state(state)
        self._right_panel.push_activity("INFO", f"AI Core state -> {state.value}")

    def _on_mic_toggled(self, muted: bool) -> None:
        self._mic_muted = muted
        self._voice_manager.set_muted(muted)
        self._sync_wake_word_listener()
        self._sync_voice_status_ui()
        self._right_panel.push_activity("WARN" if muted else "OK", "Microphone muted" if muted else "Microphone unmuted")

    def _on_camera_toggle(self, enabled: bool, source: str | None = None) -> None:
        if source is not None:
            cleaned_src = source.strip() or "auto"
            self._settings.camera_source = cleaned_src
            self._gesture_ctrl.set_camera_source(cleaned_src)
            save_settings(self._settings)
        if not enabled:
            self._gesture_ctrl.disable()
            self._right_panel.push_activity("INFO", "Camera disabled (privacy locked)")
            return
        src = (self._settings.camera_source or "auto").strip()
        is_net = src.startswith(("http://", "https://", "rtsp://"))
        if not self._hardware.cameras and not is_net:
            self._hardware = detect_hardware(self._settings.ollama_base_url)
            self._right_panel.refresh_status(self._settings)
            self._vision_lab.refresh_hardware(self._hardware, self._settings)
        if not self._hardware.cameras and not is_net:
            self._on_camera_state_changed(False)
            self._on_view_changed("vision")
            self._right_panel.push_activity(
                "WARN",
                "No USB camera (/dev/video*) found — open Vision Lab to connect Phone IP Cam or Simulator",
            )
            return
        ok, msg = self._gesture_ctrl.enable(src)
        self._right_panel.push_activity("OK" if ok else "WARN", msg)

    def _on_rescan_cameras(self) -> None:
        self._hardware = detect_hardware(self._settings.ollama_base_url)
        self._right_panel.refresh_status(self._settings)
        self._vision_lab.refresh_hardware(self._hardware, self._settings)
        self._right_panel.push_activity(
            "OK" if self._hardware.cameras else "INFO",
            f"Camera scan: {', '.join(self._hardware.cameras) or 'no /dev/video* found'}",
        )

    def _on_air_mouse_toggle(self, enabled: bool) -> None:
        self._settings.air_mouse_enabled = bool(enabled)
        save_settings(self._settings)
        _ok, msg = self._gesture_ctrl.set_air_mouse_enabled(bool(enabled))
        self._right_panel.push_activity("OK" if enabled else "INFO", msg)

    def _on_portal_auth_requested(self) -> None:
        ok, msg = self._gesture_ctrl.mouse_driver.authorize_wayland_portal()
        self._right_panel.push_activity("OK" if ok else "WARN", msg)
        self._vision_lab.set_air_mouse_active(self._gesture_ctrl.is_air_mouse_enabled(), msg)

    def _on_voice_pill_clicked(self) -> None:
        was_speaking = self._voice_manager.is_speaking()
        if (self._ai_thread is not None and self._ai_thread.isRunning()) or was_speaking:
            self._stop_generation()
            if was_speaking and not self._mic_muted and self._voice_manager.has_real_microphone():
                self._wake_listener.stop()
                self._voice_manager.set_voice_session_active(self._settings.continuous_voice)
                self._voice_manager.start_listening()
            self._sync_wake_word_listener()
            self._sync_voice_status_ui()
            return
        self._wake_listener.stop()
        self._voice_manager.toggle_voice_session()
        self._sync_wake_word_listener()
        self._sync_voice_status_ui()

    def _on_quick_action(self, action_id: str) -> None:
        if action_id == "scan":
            self._hardware = detect_hardware(self._settings.ollama_base_url)
            self._right_panel.refresh_status(self._settings)
            self._vision_lab.refresh_hardware(self._hardware, self._settings)
            self._refresh_telemetry()
            self._right_panel.push_activity("OK", "Hardware & Ollama capability scan refreshed")
            self._center_panel.add_message(
                "JARVIS",
                f"Hardware re-scan complete: {self._hardware.cpu_cores_logical} threads, "
                f"{self._hardware.ram_total_gb:.1f} GiB RAM, "
                f"Ollama running={self._hardware.ollama_running} "
                f"({', '.join(self._hardware.ollama_models) or 'none'}).",
            )
        elif action_id == "mobile":
            self._show_mobile_companion_dialog()
        elif action_id == "commands":
            self.open_settings(initial_tab=4)
        elif action_id == "mute":
            self._mic_muted = not self._mic_muted
            self._center_panel.set_mic_muted(self._mic_muted)
            self._on_mic_toggled(self._mic_muted)
        elif action_id == "clear":
            self._center_panel.clear_messages()
            self._memory.clear(start_new_session=True)
            self._sync_core_telemetry()
            self._right_panel.push_activity("INFO", "Conversation stream & session memory reset")
        elif action_id == "fullscreen":
            self.toggle_fullscreen()
        elif action_id == "settings":
            self.open_settings()

    def _show_mobile_companion_dialog(self) -> None:
        """Display Mobile PWA pairing URL, PIN, and Wireless ADB bridge controls."""
        dlg = QDialog(self)
        dlg.setWindowTitle("J.A.R.V.I.S Mobile Companion & Android Bridge")
        dlg.resize(520, 360)
        dlg.setStyleSheet(build_stylesheet(self._palette))
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        hdr = QLabel("PHONE FULL-ACCESS COMPANION BRIDGE")
        hdr.setObjectName("HudSectionTitle")
        lay.addWidget(hdr)

        if self._mobile_server is not None and self._mobile_server.is_running:
            url = self._mobile_server.lan_url()
            apk_url = url.replace("/?token=", "/download/jarvis-phone-agent.apk?token=")
            https_line = ""
            if getattr(self._mobile_server, "https_port", 0):
                https_url = url.replace("http://", "https://").replace(
                    f":{self._mobile_server.http_port}/", f":{self._mobile_server.https_port}/"
                )
                https_line = f"   HTTPS (For Mic Direct-Voice & Chrome Screen Share): {https_url}\n"
            pin = self._mobile_server.credentials.pin
            ws_port = self._mobile_server.ws_port
            status = self._mobile_coordinator.bridge_status()
            info = QLabel(
                f"1. Open this URL in Chrome on your phone (same Wi-Fi):\n"
                f"   {url}\n"
                f"{https_line}"
                f"   Direct APK Install URL: {apk_url}\n\n"
                f"2. Or enter Server IP + 6-digit Pairing PIN: {pin}\n"
                f"   Android Companion WebSocket Port: {ws_port}\n\n"
                f"3. Active Bridge Mode: {str(status.get('mode', 'standby')).upper()}\n"
                f"   APK Devices: {len(status.get('android_devices', []))}  |  ADB Devices: {len(status.get('adb_devices', []))}"
            )
            info.setWordWrap(True)
            info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(info)

            copy_btn = QPushButton("COPY MOBILE URL TO CLIPBOARD")
            copy_btn.setObjectName("PrimaryHudButton")
            copy_btn.clicked.connect(
                lambda: QGuiApplication.clipboard() and QGuiApplication.clipboard().setText(url)
            )
            lay.addWidget(copy_btn)
        else:
            lay.addWidget(QLabel("Mobile Bridge server is disabled or failed to bind."))

        adb_row = QHBoxLayout()
        adb_inp = QLineEdit(self._settings.adb_target)
        adb_inp.setPlaceholderText("Wireless ADB IP:Port (e.g. <phone-ip>:41235)")
        adb_btn = QPushButton("CONNECT ADB")
        adb_res = QLabel("")
        adb_res.setObjectName("HudSecondary")
        adb_res.setWordWrap(True)

        def _connect_adb() -> None:
            ep = adb_inp.text().strip()
            self._settings.adb_target = ep
            save_settings(self._settings)
            ok, msg = self._mobile_adb.connect_wireless(ep)
            adb_res.setText(msg)
            self._right_panel.push_activity("OK" if ok else "WARN", msg)

        adb_btn.clicked.connect(_connect_adb)
        adb_row.addWidget(adb_inp, 1)
        adb_row.addWidget(adb_btn)
        lay.addLayout(adb_row)
        lay.addWidget(adb_res)

        note = QLabel(
            "For full WhatsApp, Instagram & LinkedIn UI automation without PC USB: build "
            "mobile/android_companion in Android Studio & enable Settings -> Accessibility -> JARVIS Phone Agent."
        )
        note.setWordWrap(True)
        note.setObjectName("HudMuted")
        lay.addWidget(note)

        close_btn = QPushButton("CLOSE")
        close_btn.clicked.connect(dlg.accept)
        lay.addWidget(close_btn)
        dlg.exec()

    def _on_dashboard_model_selected(self, provider: str, model_name: str) -> None:
        self._settings.ai_provider = provider
        if provider == "ollama":
            self._settings.ollama_model = model_name
        else:
            self._settings.gemini_model = model_name
        self._ai_manager.update_settings(self._settings)
        self._sync_direct_audio_mode()
        save_settings(self._settings)
        self._right_panel.refresh_status(self._settings)
        self._sync_core_telemetry()
        self._right_panel.push_activity("OK", f"Active model -> {provider.upper()} ({model_name})")

    def _build_runtime_context(self) -> str:
        snap = self._last_snapshot or self._monitor.sample()
        batt = (
            f"{snap.battery_percent:.0f}% ({'AC Plugged' if snap.battery_plugged else 'On Battery'})"
            if snap.battery_percent is not None
            else self._hardware.battery_note
        )
        return (
            f"OS={self._hardware.os_name}; CPU={self._hardware.cpu_model} "
            f"({snap.cpu_percent:.1f}% load, {snap.cpu_freq_mhz:.0f} MHz); "
            f"RAM={snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GiB ({snap.ram_percent:.1f}%); "
            f"Disk={snap.disk_used_gb:.0f}/{snap.disk_total_gb:.0f} GiB ({snap.disk_percent:.1f}%); "
            f"GPU={self._hardware.gpu_name} [{self._hardware.compute_mode}]; "
            f"Power={batt}; Network={snap.net_interface} ({snap.net_ip}); "
            f"Uptime={snap.uptime_str}; ActiveAI={self._settings.ai_provider}/{self._settings.ollama_model}"
        )

    def _stop_generation(self) -> None:
        if self._ai_cancel_event is not None:
            self._ai_cancel_event.set()
        self._voice_manager.interrupt_speech()
        self._right_panel.push_activity("WARN", "Stopped active AI / voice response")

    def _on_stream_token(self, token: str) -> None:
        self._center_panel.append_stream_token(token)
        if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
            for sentence in self._sentence_acc.push(token):
                self._voice_manager.enqueue_speech(sentence)

    def _dispatch_ai_query(self, text: str) -> None:
        if self._ai_thread is not None and self._ai_thread.isRunning():
            self._right_panel.push_activity("WARN", "AI Brain is still responding; please wait or click STOP")
            return

        if self._voice_manager.is_speaking():
            self._voice_manager.interrupt_speech()

        self._memory.add_user_message(text)
        history = self._memory.get_window_turns(exclude_last=True)
        runtime_ctx = self._build_runtime_context()

        self._sentence_acc = SentenceAccumulator()
        self._ai_cancel_event = threading.Event()
        self._center_panel.set_busy(True)
        self._center_panel.set_state(AssistantState.THINKING)
        self._center_panel.begin_assistant_stream("JARVIS")
        self._right_panel.set_brain_busy(True, "Generating response...")

        thread = QThread(self)
        worker = _AIWorker(self._ai_manager, text, history, runtime_ctx, self._ai_cancel_event)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.token_received.connect(self._on_stream_token)
        worker.response_ready.connect(self._on_ai_response_ready)
        worker.response_ready.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_ai_thread_refs)

        self._ai_thread = thread
        self._ai_worker = worker
        thread.start()

    def _clear_ai_thread_refs(self) -> None:
        self._ai_thread = None
        self._ai_worker = None
        self._ai_cancel_event = None

    def _on_ai_response_ready(self, response: AIResponse) -> None:
        self._center_panel.set_busy(False)
        self._right_panel.set_brain_busy(False)
        if not self._voice_manager.is_speaking():
            self._center_panel.set_state(AssistantState.MUTED if self._mic_muted else AssistantState.IDLE)

        if response.provider == "offline":
            self._memory.pop_last_turn_if_user()
            self._center_panel.finish_assistant_stream(response.text, meta_suffix="OFFLINE")
            self._right_panel.push_activity("ERR", f"AI unavailable: {response.error or 'check Ollama'}")
            return

        self._memory.add_assistant_message(
            response.text,
            provider=response.provider,
            model=response.model,
            fallback_used=response.fallback_used,
        )
        badge = f"{response.provider.upper()}/{response.model}"
        if response.quota_exhausted:
            badge += " (QUOTA FALLBACK)"
            self._right_panel.push_activity(
                "WARN",
                f"Gemini credits/quota exhausted — answered via Ollama ({response.model}). "
                "Use SWITCH TO OLLAMA if needed.",
            )
        elif response.fallback_used:
            badge += " (FALLBACK)"
            self._right_panel.push_activity(
                "WARN",
                f"{response.fallback_reason}; answered via {response.provider}/{response.model}",
            )
        else:
            self._right_panel.push_activity(
                "OK",
                f"{response.provider.upper()} ({response.model}) • {response.latency_ms}ms",
            )
        self._center_panel.finish_assistant_stream(response.text, meta_suffix=badge)
        self._sync_core_telemetry()

        for ui_act, payload in response.ui_actions:
            if ui_act == "set_theme":
                self._set_accent_theme(str(payload.get("accent") or "cyan"))
            elif ui_act == "open_vision":
                self._on_view_changed("vision")
                if payload.get("enable_camera"):
                    self._on_camera_toggle(True)
            elif ui_act == "set_air_mouse":
                self._on_air_mouse_toggle(bool(payload.get("enabled", True)))
                self._on_view_changed("vision")
            elif ui_act == "open_custom_commands":
                self.open_settings(initial_tab=4)

        if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
            trailing = self._sentence_acc.flush()
            if trailing:
                self._voice_manager.enqueue_speech(trailing)
        if not self._voice_manager.is_speaking():
            self._voice_manager.resume_continuous_listening()

    def _handle_command(self, text: str) -> None:
        self._center_panel.add_message("USER", text, is_user=True)
        if not self._command_history or self._command_history[-1] != text:
            self._command_history.append(text)
            self._bottom_dock.set_history(self._command_history)
        self._right_panel.push_activity("CMD", text)

        lower = text.strip().lower()
        if lower in ("help", "/help", "?"):
            self._center_panel.add_message(
                "JARVIS",
                "HUD & AI Commands:\n"
                "• Ask anything naturally in English, Hindi, or Hinglish\n"
                "• /help (or help) — Show command reference\n"
                "• /status (or status) — Live CPU, RAM, disk, and network status\n"
                "• /hardware (or hardware) — Verified host hardware & Ollama probe\n"
                "• /state <idle|listening|thinking|speaking> — Preview AI Core state\n"
                "• /view <command|system|hardware> — Switch HUD views\n"
                "• /fullscreen — Toggle fullscreen mode\n"
                "• /settings — Open configuration dialog\n"
                "• /clear (or clear) — Clear chat & start fresh session memory",
            )
        elif lower in ("status", "/status"):
            snap = self._last_snapshot or self._monitor.sample()
            self._center_panel.add_message(
                "JARVIS",
                f"System Status: {snap.status_label} | CPU: {snap.cpu_percent:.1f}% | "
                f"RAM: {snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GiB ({snap.ram_percent:.1f}%) | "
                f"Net: {snap.net_interface} ({snap.net_ip})",
            )
        elif lower in ("hardware", "/hardware"):
            self._center_panel.add_message(
                "JARVIS",
                f"OS: {self._hardware.os_name} | CPU: {self._hardware.cpu_model} | "
                f"GPU: {self._hardware.gpu_name} ({self._hardware.compute_mode}) | "
                f"Ollama models: {', '.join(self._hardware.ollama_models) or 'None'}",
            )
        elif lower in ("clear", "/clear"):
            self._center_panel.clear_messages()
            self._memory.clear(start_new_session=True)
            self._right_panel.push_activity("INFO", "Session memory reset")
        elif lower in ("fullscreen", "/fullscreen"):
            self.toggle_fullscreen()
        elif lower in ("settings", "/settings"):
            self.open_settings()
        elif lower.startswith(("state ", "/state ")):
            target = lower.split(" ", 1)[1].strip().upper()
            try:
                st = AssistantState(target)
                self._on_state_selected(st)
                self._center_panel.add_message("JARVIS", f"AI Core state transitioned to {st.value}.")
            except ValueError:
                self._center_panel.add_message(
                    "JARVIS",
                    f"Unknown state '{target}'. Valid states: IDLE, LISTENING, THINKING, SPEAKING.",
                )
        elif lower.startswith(("view ", "/view ")):
            target = lower.split(" ", 1)[1].strip().lower()
            if target in ("command", "vision", "system", "hardware"):
                self._on_view_changed(target)
                self._center_panel.add_message("JARVIS", f"Switched HUD view to {target.upper()}.")
            else:
                self._center_panel.add_message("JARVIS", "Valid views: command, vision, system, hardware.")
        else:
            if any(k in lower for k in ("screen share band", "stop screen share", "screen share off")):
                self._desktop_screen_share = False
                msg = "Desktop Screen Share OFF kar diya hai."
                self._center_panel.add_message("JARVIS", msg, meta_suffix="SCREEN")
                if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
                    self._voice_manager.enqueue_speech(msg)
                return
            if any(k in lower for k in ("screen share", "screen dekho", "mere screen", "screen pe kya", "screen par kya", "analyze screen")):
                from automation.system_control import capture_screen_jpeg_b64

                self._desktop_screen_share = True
                scr_b64 = capture_screen_jpeg_b64()
                if self._mobile_server is not None:
                    res = self._mobile_server.analyze_screen_share(
                        question=text,
                        image_b64=scr_b64,
                        active_app="Ubuntu Desktop",
                        nodes=[],
                    )
                    reply = str(res.get("suggestion") or "Desktop screen share ON hai!")
                else:
                    reply = "Desktop Screen Share ON hai! Ab aap screen ke baare me kuch bhi pooch sakte ho."
                self._memory.add_user_message(text)
                self._memory.add_assistant_message(reply, provider="gemini-vision", model="screen")
                self._center_panel.add_message("JARVIS", reply, meta_suffix="SCREEN SHARE")
                if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
                    self._voice_manager.enqueue_speech(reply)
                elif not self._voice_manager.is_speaking():
                    self._voice_manager.resume_continuous_listening()
                return

            decision = self._assistant.route_command(text, snapshot=self._last_snapshot)
            if decision.handled:
                if decision.ui_action == "ai_prompt":
                    prompt = str(decision.ui_payload.get("prompt") or text)
                    self._right_panel.push_activity("OK", f"Custom AI prompt: {decision.ui_payload.get('trigger', '')}")
                    self._dispatch_ai_query(prompt)
                    return
                if decision.ui_action == "run_hud_text":
                    self._handle_command(str(decision.ui_payload.get("text") or ""))
                    return
                if decision.ui_action == "set_theme":
                    accent = str(decision.ui_payload.get("accent") or "cyan")
                    self._set_accent_theme(accent)
                elif decision.ui_action == "open_vision":
                    self._on_view_changed("vision")
                    if decision.ui_payload.get("enable_camera"):
                        self._on_camera_toggle(True)
                elif decision.ui_action == "set_air_mouse":
                    self._on_air_mouse_toggle(bool(decision.ui_payload.get("enabled", True)))
                    self._on_view_changed("vision")
                elif decision.ui_action == "open_custom_commands":
                    self.open_settings(initial_tab=4)
                self._memory.add_user_message(text)
                self._memory.add_assistant_message(decision.reply, provider="automation", model="allowlist")
                self._center_panel.add_message("JARVIS", decision.reply, meta_suffix="SYSTEM/ACTION")
                self._sync_core_telemetry()
                self._right_panel.push_activity("OK", decision.reply.splitlines()[0][:55])
                if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
                    self._voice_manager.enqueue_speech(decision.reply)
                if not self._voice_manager.is_speaking():
                    self._voice_manager.resume_continuous_listening()
            else:
                # Allow spoken hands-free confirmation or mobile WhatsApp/Insta/LinkedIn commands from Desktop mic too
                pending_mob = bool(self._mobile_coordinator.bridge_status().get("pending_actions"))
                mob_confirm = match_confirmation_intent(text) if pending_mob else None
                mob_route = parse_mobile_command(text) if mob_confirm is None else None
                if mob_confirm is not None or (mob_route is not None and mob_route.handled):
                    mob_res = self._mobile_coordinator.process_command(text)
                    mob_reply = str(mob_res.get("reply") or "")
                    self._memory.add_user_message(text)
                    self._memory.add_assistant_message(mob_reply, provider="mobile", model="phone_agent")
                    self._center_panel.add_message("JARVIS", mob_reply, meta_suffix="PHONE AGENT")
                    self._sync_core_telemetry()
                    self._right_panel.push_activity("OK", mob_reply.splitlines()[0][:55])
                    if self._settings.auto_speak_responses and self._voice_manager.has_real_speaker():
                        self._voice_manager.enqueue_speech(mob_reply)
                    if not self._voice_manager.is_speaking():
                        self._voice_manager.resume_continuous_listening()
                else:
                    self._dispatch_ai_query(text)

    def _shutdown_subsystems(self) -> None:
        if getattr(self, "_subsystems_stopped", False):
            return
        self._subsystems_stopped = True
        self._telemetry_timer.stop()
        self._anim_timer.stop()
        if self._ai_cancel_event is not None:
            self._ai_cancel_event.set()
        if self._ai_thread is not None and self._ai_thread.isRunning():
            self._ai_thread.quit()
            self._ai_thread.wait(1500)
        self._wake_listener.stop()
        self._gesture_ctrl.shutdown()
        self._voice_manager.shutdown()
        if self._mobile_server is not None:
            self._mobile_server.stop()

    def close(self) -> bool:
        self._shutdown_subsystems()
        return super().close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._shutdown_subsystems()
        super().closeEvent(event)

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
            self._header.set_fullscreen_state(False)
            self._right_panel.push_activity("INFO", "Exited fullscreen mode")
        else:
            self.showFullScreen()
            self._header.set_fullscreen_state(True)
            self._right_panel.push_activity("INFO", "Entered fullscreen command center")

    def open_settings(self, initial_tab: int = 0) -> None:
        dialog = SettingsDialog(
            self._settings,
            self._hardware,
            palette=self._palette,
            custom_store=self._assistant.router.custom_store,
            initial_tab=initial_tab,
            parent=self,
        )
        if dialog.exec():
            updated = dialog.updated_settings()
            self._settings = updated
            save_settings(updated)
            self._assistant.update_settings(updated)
            self._assistant.router.reload_custom_commands()
            self._voice_manager.update_settings(updated)
            self._sync_direct_audio_mode()
            self._wake_listener.set_wake_phrases(updated.wake_phrases)
            self._gesture_ctrl.set_sensitivity(updated.gesture_sensitivity)
            self._gesture_ctrl.set_camera_source(updated.camera_source)
            self._gesture_ctrl.set_air_mouse_enabled(updated.air_mouse_enabled)
            set_autostart_enabled(updated.autostart_enabled)
            self._set_accent_theme(updated.hud_accent)
            self._canvas.set_show_grid(updated.grid_overlay)
            self._center_panel.set_animations_enabled(updated.animations_enabled)
            self._configure_animation_timer()
            self._right_panel.refresh_status(updated)
            self._vision_lab.refresh_hardware(self._hardware, updated)
            self._refresh_telemetry()
            self._sync_core_telemetry()
            self._sync_wake_word_listener()
            self._sync_voice_status_ui()
            self._right_panel.push_activity("OK", "Configuration & custom commands saved")
            logger.info("Settings updated (accent=%s, model=%s)", updated.hud_accent, updated.ollama_model)
        else:
            self._assistant.router.reload_custom_commands()
