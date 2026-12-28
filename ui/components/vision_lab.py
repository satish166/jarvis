"""Dedicated Iron Man Holographic Vision & Air Mouse Control Lab view."""

from __future__ import annotations

import platform

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config.settings import JarvisSettings
from core.hardware import HardwareProfile
from ui.components.hud_panel import HudPanel
from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette
from vision.air_mouse import AirMouseFrame


class _HolographicOpticalCanvas(QWidget):
    """Large camera & Air Mouse reticle stage with interactive simulation when no webcam is attached."""

    simulated_motion = Signal(float, float, bool)

    def __init__(self, palette: HudPalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette
        self._frame: QPixmap | None = None
        self._air_frame: AirMouseFrame | None = None
        self._simulate_mode = False
        self._mouse_down = False
        self._pose_text = "STANDBY"
        self.setMinimumSize(460, 340)
        self.setMouseTracking(True)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self.update()

    def set_camera_frame(self, pixmap: QPixmap | None) -> None:
        self._frame = pixmap
        self.update()

    def set_pose_text(self, text: str) -> None:
        self._pose_text = text
        self.update()

    def set_air_frame(self, frame: AirMouseFrame | None) -> None:
        self._air_frame = frame
        self.update()

    def set_simulate_mode(self, enabled: bool) -> None:
        self._simulate_mode = enabled
        self.update()

    def _emit_sim(self, event, pressed: bool) -> None:
        if not self._simulate_mode or self._frame is not None:
            return
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        nx = max(0.05, min(0.95, float(event.position().x()) / w))
        ny = max(0.05, min(0.95, float(event.position().y()) / h))
        self.simulated_motion.emit(nx, ny, pressed)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._emit_sim(event, self._mouse_down)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._mouse_down = True
            self._emit_sim(event, True)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._mouse_down = False
            self._emit_sim(event, False)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(2.0, 2.0, float(self.width()) - 4.0, float(self.height()) - 4.0)
        bg = QColor(self._palette.bg_deep)
        bg.setAlpha(220)
        border = QColor(self._palette.accent_primary)
        border.setAlpha(85)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.2))
        painter.drawRoundedRect(rect, 10.0, 10.0)

        if self._frame is not None and not self._frame.isNull():
            scaled = self._frame.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            ox = (self.width() - scaled.width()) // 2
            oy = (self.height() - scaled.height()) // 2
            painter.drawPixmap(ox, oy, scaled)
        else:
            # Stark tactical grid + targeting guide
            grid_c = QColor(self._palette.accent_primary)
            grid_c.setAlpha(24)
            painter.setPen(QPen(grid_c, 1.0))
            step = 36
            for x in range(int(rect.left()) + step, int(rect.right()), step):
                painter.drawLine(x, int(rect.top()), x, int(rect.bottom()))
            for y in range(int(rect.top()) + step, int(rect.bottom()), step):
                painter.drawLine(int(rect.left()), y, int(rect.right()), y)

            cx, cy = rect.center().x(), rect.center().y()
            r = min(rect.width(), rect.height()) * 0.24
            ring_c = QColor(self._palette.accent_primary)
            ring_c.setAlpha(95)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ring_c, 1.2, Qt.PenStyle.DashLine))
            painter.drawEllipse(QPointF(cx, cy), r, r)
            painter.drawEllipse(QPointF(cx, cy), r * 0.55, r * 0.55)

            msg_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 11, QFont.Weight.Bold)
            painter.setFont(msg_font)
            painter.setPen(QColor(self._palette.text_primary))
            title = (
                "SIMULATOR ACTIVE — MOVE CURSOR / CLICK TO TEST STARK AIR-MOUSE"
                if self._simulate_mode
                else "OPTICAL SENSOR STANDBY — CONNECT WEBCAM OR PHONE IP CAM"
            )
            painter.drawText(rect.adjusted(20, 12, -20, -12), Qt.AlignmentFlag.AlignCenter, title)

        # Holographic Air Mouse pointer reticle
        if self._air_frame is not None and self._air_frame.active:
            px = rect.left() + self._air_frame.norm_x * rect.width()
            py = rect.top() + self._air_frame.norm_y * rect.height()
            col = QColor("#00F5A0" if self._air_frame.left_pressed else self._palette.accent_primary)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(col, 2.0))
            rad = 12.0 if self._air_frame.left_pressed else 18.0
            painter.drawEllipse(QPointF(px, py), rad, rad)
            painter.drawLine(QPointF(px - rad - 6, py), QPointF(px - rad + 4, py))
            painter.drawLine(QPointF(px + rad - 4, py), QPointF(px + rad + 6, py))
            painter.drawLine(QPointF(px, py - rad - 6), QPointF(px, py - rad + 4))
            painter.drawLine(QPointF(px, py + rad - 4), QPointF(px, py + rad + 6))

            painter.setBrush(col)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(px, py), 3.5, 3.5)

        # Top HUD badge inside viewport
        hud_font = QFont(MONO_FONT_FAMILY.split(",")[0].strip(), 9, QFont.Weight.Bold)
        painter.setFont(hud_font)
        painter.setPen(QColor(self._palette.accent_primary))
        painter.drawText(
            QRectF(rect.left() + 14, rect.top() + 10, rect.width() - 28, 22),
            Qt.AlignmentFlag.AlignLeft,
            f"OPTICAL FEED • {self._pose_text.upper()}",
        )


class VisionLabWidget(QWidget):
    """Dedicated Vision, Hand Tracking & Tony Stark Air Mouse Control Lab view."""

    camera_toggle_requested = Signal(bool, str)
    air_mouse_toggle_requested = Signal(bool)
    rescan_cameras_requested = Signal()
    portal_auth_requested = Signal()
    simulated_hand_moved = Signal(float, float, bool)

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
        self._palette = palette or get_palette(settings.hud_accent)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        # Left: Optical Feed & Holographic Hand Viewport
        self._feed_panel = HudPanel("HOLOGRAPHIC OPTICAL FEED & AIR-MOUSE TRACKER", badge="PHASE 5", palette=self._palette)
        self._canvas = _HolographicOpticalCanvas(self._palette)
        self._canvas.simulated_motion.connect(self.simulated_hand_moved.emit)
        self._feed_panel.body_layout.addWidget(self._canvas, 1)

        src_row = QHBoxLayout()
        src_row.setSpacing(8)
        self._src_edit = QLineEdit(settings.camera_source)
        self._src_edit.setPlaceholderText("auto (/dev/video*) or http://<phone-ip>:8080/video")
        self._rescan_btn = QPushButton("↻ RESCAN CAMERAS")
        self._rescan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rescan_btn.clicked.connect(self.rescan_cameras_requested.emit)
        self._sim_btn = QPushButton("◈ SIMULATE HAND")
        self._sim_btn.setCheckable(True)
        self._sim_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sim_btn.setToolTip("Test Tony Stark Air Mouse reticle & pinch right on screen without a webcam")
        self._sim_btn.clicked.connect(self._on_sim_toggled)
        src_row.addWidget(QLabel("Source:"))
        src_row.addWidget(self._src_edit, 1)
        src_row.addWidget(self._rescan_btn)
        src_row.addWidget(self._sim_btn)
        self._feed_panel.body_layout.addLayout(src_row)
        root.addWidget(self._feed_panel, 2)

        # Right: Controls & Gesture Matrix
        self._ctrl_panel = HudPanel("STARK MOTION & POINTER MATRIX", badge="AIR MOUSE", palette=self._palette)
        self._device_lbl = QLabel()
        self._device_lbl.setWordWrap(True)
        self._device_lbl.setStyleSheet("font-size: 12px; font-weight: 600;")

        self._cam_btn = QPushButton("ENABLE CAMERA")
        self._cam_btn.setObjectName("PrimaryHudButton")
        self._cam_btn.setCheckable(True)
        self._cam_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cam_btn.clicked.connect(lambda c: self.camera_toggle_requested.emit(c, self._src_edit.text().strip() or "auto"))

        self._air_btn = QPushButton("✦ ENGAGE AIR MOUSE (HAND CURSOR)")
        self._air_btn.setObjectName("PrimaryHudButton")
        self._air_btn.setCheckable(True)
        self._air_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._air_btn.clicked.connect(self.air_mouse_toggle_requested.emit)

        self._portal_btn = QPushButton("GRANT WAYLAND OS POINTER ACCESS")
        self._portal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._portal_btn.setToolTip(
            "Authorize GNOME ScreenCast+RemoteDesktop once so your hand can drag/drop files across Desktop & Folders"
        )
        self._portal_btn.clicked.connect(self.portal_auth_requested.emit)
        if platform.system() == "Windows":
            self._portal_btn.hide()

        self._telemetry_frame = QFrame()
        self._telemetry_frame.setObjectName("HudTelemetryBox")
        tel_col = QVBoxLayout(self._telemetry_frame)
        tel_col.setContentsMargins(10, 8, 10, 8)
        tel_col.setSpacing(4)
        self._pose_lbl = QLabel("POSE: Standby")
        self._pointer_lbl = QLabel("POINTER: (0.50, 0.50) • IDLE")
        self._backend_lbl = QLabel("OS POINTER: Detecting...")
        for lbl in (self._pose_lbl, self._pointer_lbl, self._backend_lbl):
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"font-family: {MONO_FONT_FAMILY}; font-size: 11px;")
            tel_col.addWidget(lbl)

        guide = QLabel(
            "TONY STARK AIR-MOUSE & FILE DRAG-DROP GUIDE:\n"
            "• Index Finger Point   → Move OS / HUD Cursor\n"
            "• Thumb + Index Pinch  → Click / HOLD to Grab & Move Folders/Files\n"
            "• Open Pinched Fingers → Drop File/Folder at Target Location\n"
            "• Thumb + Middle Pinch → Right Click Context Menu\n"
            "• Two Fingers Up/Down  → Smooth Page Scroll\n"
            "• Open Palm            → Clutch Freeze Cursor / Pause Assistant\n"
            "• Hand Swipe L / R     → Switch HUD Views\n\n"
            "LINUX WAYLAND: Drag-Drop across Desktop/Files ke liye ek baar\n"
            "'GRANT WAYLAND OS POINTER ACCESS' par click karke Share allow karein.\n"
            "NO WEBCAM? Phone 'IP Webcam' ('http://<ip>:8080/video') ya SIMULATE HAND."
        )
        guide.setWordWrap(True)
        guide.setObjectName("HudSecondary")
        guide.setStyleSheet(f"font-family: {MONO_FONT_FAMILY}; font-size: 10.5px; line-height: 1.45;")

        self._ctrl_panel.body_layout.addWidget(self._device_lbl)
        self._ctrl_panel.body_layout.addWidget(self._cam_btn)
        self._ctrl_panel.body_layout.addWidget(self._air_btn)
        self._ctrl_panel.body_layout.addWidget(self._portal_btn)
        self._ctrl_panel.body_layout.addWidget(self._telemetry_frame)
        self._ctrl_panel.body_layout.addWidget(guide, 1)
        root.addWidget(self._ctrl_panel, 1)

        self.set_palette(self._palette)
        self.refresh_hardware(hardware, settings)

    def _on_sim_toggled(self, checked: bool) -> None:
        self._canvas.set_simulate_mode(checked)
        self._sim_btn.setText("■ STOP SIMULATOR" if checked else "◈ SIMULATE HAND")
        if checked:
            self._canvas.set_pose_text("SIMULATOR LIVE")
        else:
            self._canvas.set_pose_text("STANDBY")

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._feed_panel.set_palette(palette)
        self._ctrl_panel.set_palette(palette)
        self._canvas.set_palette(palette)
        self._telemetry_frame.setStyleSheet(
            f"QFrame#HudTelemetryBox {{ background-color: {palette.bg_panel_alt}; "
            f"border: 1px solid {palette.border_subtle}; border-radius: 7px; }}"
        )

    def refresh_hardware(self, hardware: HardwareProfile, settings: JarvisSettings) -> None:
        self._hardware = hardware
        self._settings = settings
        if hardware.cameras:
            self._device_lbl.setText(f"Detected Cameras: {', '.join(hardware.cameras)}")
            self._feed_panel.set_badge("DEVICE READY", self._palette.status_ok)
        else:
            self._device_lbl.setText("No USB /dev/video* webcam connected (IP Webcam / Simulator ready)")
            self._feed_panel.set_badge("STANDBY", self._palette.status_warn)

    def set_camera_active(self, active: bool) -> None:
        self._cam_btn.blockSignals(True)
        self._cam_btn.setChecked(active)
        self._cam_btn.blockSignals(False)
        self._cam_btn.setText("DISABLE CAMERA" if active else "ENABLE CAMERA")
        if not active:
            self._canvas.set_camera_frame(None)
            self._canvas.set_pose_text("CAMERA OFF")

    def set_air_mouse_active(self, active: bool, detail: str = "") -> None:
        self._air_btn.blockSignals(True)
        self._air_btn.setChecked(active)
        self._air_btn.blockSignals(False)
        self._air_btn.setText("■ DISENGAGE AIR MOUSE" if active else "✦ ENGAGE AIR MOUSE (HAND CURSOR)")
        self._ctrl_panel.set_badge("ACTIVE" if active else "STANDBY", self._palette.status_ok if active else self._palette.text_muted)
        if detail:
            self._backend_lbl.setText(f"OS POINTER: {detail}")

    def set_camera_frame(self, pixmap: QPixmap | None) -> None:
        self._canvas.set_camera_frame(pixmap)

    def set_pose(self, pose_text: str) -> None:
        self._pose_lbl.setText(f"POSE: {pose_text}")
        self._canvas.set_pose_text(pose_text)

    def update_air_frame(self, frame: AirMouseFrame) -> None:
        self._canvas.set_air_frame(frame)
        self._pointer_lbl.setText(
            f"POINTER: ({frame.norm_x:.2f}, {frame.norm_y:.2f}) • {frame.event.upper()} "
            f"[pinch={frame.pinch_ratio:.2f}]"
        )
