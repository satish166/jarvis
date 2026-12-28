"""Left HUD panel: system vitals, CPU/RAM/GPU/Battery/Network telemetry, and clock."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from core.hardware import HardwareProfile
from monitoring.system_monitor import SystemSnapshot
from ui.components.hud_panel import HudPanel
from ui.components.radial_gauge import RadialGauge
from ui.components.sparkline_widget import SparklineWidget
from ui.components.telemetry_bar import SegmentedTelemetryBar
from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, get_palette


class LeftPanel(QWidget):
    """Displays real-time system status, gauges, GPU, battery, network, and date/time."""

    def __init__(
        self,
        hardware: HardwareProfile,
        palette: HudPalette | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._hardware = hardware
        self._palette = palette or get_palette("cyan")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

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
        layout.setContentsMargins(0, 0, 2, 0)
        layout.setSpacing(10)
        scroll.setWidget(container)

        # 1. Core System Vitals Panel (Gauges + Segmented Bars)
        self._vitals_panel = HudPanel("SYSTEM TELEMETRY", badge="OPTIMAL", palette=self._palette)
        gauges_row = QHBoxLayout()
        gauges_row.setSpacing(8)
        self._cpu_gauge = RadialGauge("CPU", palette=self._palette, size=82)
        self._ram_gauge = RadialGauge("RAM", palette=self._palette, size=82)
        self._disk_gauge = RadialGauge("DISK", palette=self._palette, size=82)
        gauges_row.addStretch(1)
        gauges_row.addWidget(self._cpu_gauge)
        gauges_row.addWidget(self._ram_gauge)
        gauges_row.addWidget(self._disk_gauge)
        gauges_row.addStretch(1)
        self._vitals_panel.body_layout.addLayout(gauges_row)

        self._cpu_bar = SegmentedTelemetryBar("CPU Load", palette=self._palette)
        self._ram_bar = SegmentedTelemetryBar("Memory", palette=self._palette)
        self._disk_bar = SegmentedTelemetryBar("Storage /", palette=self._palette)
        self._sparkline = SparklineWidget(palette=self._palette)
        self._vitals_panel.body_layout.addWidget(self._cpu_bar)
        self._vitals_panel.body_layout.addWidget(self._ram_bar)
        self._vitals_panel.body_layout.addWidget(self._disk_bar)
        self._vitals_panel.body_layout.addWidget(self._sparkline)
        layout.addWidget(self._vitals_panel)

        # 2. GPU & Power (Battery) Panel
        self._hw_panel = HudPanel("GPU & POWER", badge="AUTO-PROBE", palette=self._palette)
        self._gpu_name_lbl = QLabel(self._hardware.gpu_name)
        self._gpu_name_lbl.setWordWrap(True)
        self._gpu_name_lbl.setStyleSheet("font-size: 12px; font-weight: 600;")

        self._gpu_mode_lbl = QLabel(f"Compute Mode: {self._hardware.compute_mode}")
        self._gpu_mode_lbl.setObjectName("HudMono")
        self._gpu_mode_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.accent_primary};")

        self._thermals_lbl = QLabel("Thermals: Probing sensors...")
        self._thermals_lbl.setObjectName("HudMono")
        self._thermals_lbl.setStyleSheet("font-size: 11px;")

        self._battery_title_lbl = QLabel("BATTERY STATUS")
        self._battery_title_lbl.setObjectName("HudSecondary")
        self._battery_title_lbl.setStyleSheet("font-size: 10px; font-weight: 700; letter-spacing: 1px; margin-top: 4px;")

        self._battery_val_lbl = QLabel(self._hardware.battery_note)
        self._battery_val_lbl.setWordWrap(True)
        self._battery_val_lbl.setObjectName("HudMono")
        self._battery_val_lbl.setStyleSheet("font-size: 11px;")

        self._battery_bar = SegmentedTelemetryBar("Battery Charge", palette=self._palette, segments=16)
        self._battery_bar.setVisible(self._hardware.has_battery)

        self._hw_panel.body_layout.addWidget(self._gpu_name_lbl)
        self._hw_panel.body_layout.addWidget(self._gpu_mode_lbl)
        self._hw_panel.body_layout.addWidget(self._thermals_lbl)
        self._hw_panel.body_layout.addWidget(self._battery_title_lbl)
        self._hw_panel.body_layout.addWidget(self._battery_val_lbl)
        self._hw_panel.body_layout.addWidget(self._battery_bar)
        layout.addWidget(self._hw_panel)

        # 3. Network & Temporal Panel
        self._net_panel = HudPanel("NETWORK & CLOCK", badge="LINK UP", palette=self._palette)
        self._net_iface_lbl = QLabel("Interface: Scanning...")
        self._net_iface_lbl.setObjectName("HudMono")
        self._net_iface_lbl.setStyleSheet("font-size: 11px;")

        self._net_traffic_lbl = QLabel("↓ 0.0 KB/s   ↑ 0.0 KB/s")
        self._net_traffic_lbl.setObjectName("HudMono")
        self._net_traffic_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.accent_primary};")

        self._clock_lbl = QLabel("")
        self._clock_lbl.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 17px; font-weight: 700; "
            f"color: {self._palette.text_primary}; margin-top: 4px;"
        )
        self._date_uptime_lbl = QLabel("")
        self._date_uptime_lbl.setWordWrap(True)
        self._date_uptime_lbl.setObjectName("HudSecondary")
        self._date_uptime_lbl.setStyleSheet("font-size: 11px;")

        self._host_meta_lbl = QLabel(
            f"{self._hardware.os_name} • {self._hardware.cpu_cores_physical}C/{self._hardware.cpu_cores_logical}T"
        )
        self._host_meta_lbl.setWordWrap(True)
        self._host_meta_lbl.setObjectName("HudMuted")

        self._net_panel.body_layout.addWidget(self._net_iface_lbl)
        self._net_panel.body_layout.addWidget(self._net_traffic_lbl)
        self._net_panel.body_layout.addWidget(self._clock_lbl)
        self._net_panel.body_layout.addWidget(self._date_uptime_lbl)
        self._net_panel.body_layout.addWidget(self._host_meta_lbl)
        layout.addWidget(self._net_panel)

        layout.addStretch(1)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        for panel in (self._vitals_panel, self._hw_panel, self._net_panel):
            panel.set_palette(palette)
        for gauge in (self._cpu_gauge, self._ram_gauge, self._disk_gauge):
            gauge.set_palette(palette)
        for bar in (self._cpu_bar, self._ram_bar, self._disk_bar, self._battery_bar):
            bar.set_palette(palette)
        self._sparkline.set_palette(palette)
        self._gpu_mode_lbl.setStyleSheet(f"font-size: 11px; color: {palette.accent_primary};")
        self._net_traffic_lbl.setStyleSheet(f"font-size: 11px; color: {palette.accent_primary};")

    def step_animations(self) -> None:
        self._cpu_gauge.step_animation()
        self._ram_gauge.step_animation()
        self._disk_gauge.step_animation()

    def update_snapshot(self, snap: SystemSnapshot) -> None:
        status_color = self._palette.status_ok
        if snap.status_label == "ELEVATED":
            status_color = self._palette.status_warn
        elif snap.status_label == "HIGH LOAD":
            status_color = self._palette.status_crit

        self._vitals_panel.set_badge(snap.status_label, status_color)

        freq_text = f"{snap.cpu_freq_mhz / 1000.0:.2f} GHz" if snap.cpu_freq_mhz else ""
        self._cpu_gauge.set_value(snap.cpu_percent, freq_text)
        self._ram_gauge.set_value(snap.ram_percent, f"{snap.ram_used_gb:.1f}G")
        self._disk_gauge.set_value(snap.disk_percent, f"{snap.disk_used_gb:.0f}G")

        self._cpu_bar.set_metric(
            snap.cpu_percent,
            f"{snap.cpu_percent:.0f}% • {freq_text or 'N/A'}",
        )
        self._ram_bar.set_metric(
            snap.ram_percent,
            f"{snap.ram_used_gb:.1f} / {snap.ram_total_gb:.1f} GiB",
        )
        self._disk_bar.set_metric(
            snap.disk_percent,
            f"{snap.disk_used_gb:.0f} / {snap.disk_total_gb:.0f} GiB",
        )
        self._sparkline.push_sample(snap.cpu_percent, snap.ram_percent)

        temp_parts: list[str] = []
        if snap.cpu_temp_c is not None:
            temp_parts.append(f"CPU {snap.cpu_temp_c:.0f}°C")
        if snap.gpu_temp_c is not None:
            temp_parts.append(f"GPU {snap.gpu_temp_c:.0f}°C")
        self._thermals_lbl.setText(f"Thermals: {' • '.join(temp_parts)}" if temp_parts else "Thermals: N/A")

        if snap.battery_percent is not None:
            plug = "Charging / AC" if snap.battery_plugged else "On Battery"
            self._battery_bar.setVisible(True)
            self._battery_bar.set_metric(snap.battery_percent, f"{snap.battery_percent:.0f}% • {plug}")
            self._battery_val_lbl.setText(f"{snap.battery_percent:.0f}% ({plug})")
        else:
            self._battery_bar.setVisible(False)
            self._battery_val_lbl.setText(self._hardware.battery_note)

        net_color = self._palette.status_ok if snap.net_is_up else self._palette.status_crit
        self._net_panel.set_badge("ONLINE" if snap.net_is_up else "OFFLINE", net_color)
        self._net_iface_lbl.setText(f"{snap.net_interface}  •  {snap.net_ip}")
        self._net_traffic_lbl.setText(
            f"↓ {snap.net_rx_kbps:6.1f} KB/s   ↑ {snap.net_tx_kbps:6.1f} KB/s"
        )

        now = datetime.now()
        self._clock_lbl.setText(now.strftime("%H:%M:%S"))
        self._date_uptime_lbl.setText(f"{now.strftime('%a, %d %b %Y')}  •  Up {snap.uptime_str}")
