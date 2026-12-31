"""Left HUD sidebar streamlined into 2 spacious Obsidian Glass cards."""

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
from ui.styles.theme import MONO_FONT_FAMILY, HudPalette, get_palette, hex_rgba


class LeftPanel(QWidget):
    """Displays real-time CPU/RAM/Disk rings, trend graph, GPU, power, network, and host stats."""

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
        layout.setSpacing(12)
        scroll.setWidget(container)

        # Card 1: Core Telemetry (Thin Rings + Sparkline + Segmented Bars)
        self._vitals_panel = HudPanel("SYSTEM TELEMETRY", badge="OPTIMAL", palette=self._palette)
        gauges_row = QHBoxLayout()
        gauges_row.setSpacing(8)
        self._cpu_gauge = RadialGauge("CPU", palette=self._palette, size=80)
        self._ram_gauge = RadialGauge("RAM", palette=self._palette, size=80)
        self._disk_gauge = RadialGauge("DISK", palette=self._palette, size=80)
        gauges_row.addStretch(1)
        gauges_row.addWidget(self._cpu_gauge)
        gauges_row.addWidget(self._ram_gauge)
        gauges_row.addWidget(self._disk_gauge)
        gauges_row.addStretch(1)
        self._vitals_panel.body_layout.addLayout(gauges_row)

        self._sparkline = SparklineWidget(palette=self._palette)
        self._vitals_panel.body_layout.addWidget(self._sparkline)

        self._cpu_bar = SegmentedTelemetryBar("CPU Load", palette=self._palette)
        self._ram_bar = SegmentedTelemetryBar("Memory", palette=self._palette)
        self._disk_bar = SegmentedTelemetryBar("Storage /", palette=self._palette)
        self._vitals_panel.body_layout.addWidget(self._cpu_bar)
        self._vitals_panel.body_layout.addWidget(self._ram_bar)
        self._vitals_panel.body_layout.addWidget(self._disk_bar)
        layout.addWidget(self._vitals_panel)

        # Card 2: Unified Hardware, Power & Network Link
        self._hw_panel = HudPanel("HARDWARE & LINK", badge="ONLINE", palette=self._palette)

        # Compute & Thermals strip
        hw_strip = QFrame()
        hw_strip.setObjectName("HudTelemetryBox")
        hw_col = QVBoxLayout(hw_strip)
        hw_col.setContentsMargins(10, 8, 10, 8)
        hw_col.setSpacing(3)

        self._gpu_name_lbl = QLabel(self._hardware.gpu_name)
        self._gpu_name_lbl.setWordWrap(True)
        self._gpu_name_lbl.setStyleSheet("font-size: 12px; font-weight: 700;")

        self._gpu_mode_lbl = QLabel(f"Compute: {self._hardware.compute_mode}")
        self._gpu_mode_lbl.setObjectName("HudMono")
        self._gpu_mode_lbl.setStyleSheet(f"font-size: 11px; color: {self._palette.accent_primary};")

        self._thermals_lbl = QLabel("Thermals: Probing sensors...")
        self._thermals_lbl.setObjectName("HudSecondary")
        self._thermals_lbl.setStyleSheet("font-size: 11px;")

        hw_col.addWidget(self._gpu_name_lbl)
        hw_col.addWidget(self._gpu_mode_lbl)
        hw_col.addWidget(self._thermals_lbl)
        self._hw_panel.body_layout.addWidget(hw_strip)

        # Battery / Power strip
        pwr_strip = QFrame()
        pwr_strip.setObjectName("HudTelemetryBox")
        pwr_col = QVBoxLayout(pwr_strip)
        pwr_col.setContentsMargins(10, 7, 10, 7)
        pwr_col.setSpacing(3)

        self._battery_title_lbl = QLabel("POWER & BATTERY")
        self._battery_title_lbl.setObjectName("HudSectionTitle")
        self._battery_title_lbl.setStyleSheet("font-size: 10px;")

        self._battery_val_lbl = QLabel(self._hardware.battery_note)
        self._battery_val_lbl.setWordWrap(True)
        self._battery_val_lbl.setStyleSheet("font-size: 11.5px;")

        self._battery_bar = SegmentedTelemetryBar("Battery Charge", palette=self._palette, segments=16)
        self._battery_bar.setVisible(self._hardware.has_battery)

        pwr_col.addWidget(self._battery_title_lbl)
        pwr_col.addWidget(self._battery_val_lbl)
        pwr_col.addWidget(self._battery_bar)
        self._hw_panel.body_layout.addWidget(pwr_strip)

        # Network & Host Telemetry strip
        net_strip = QFrame()
        net_strip.setObjectName("HudTelemetryBox")
        net_col = QVBoxLayout(net_strip)
        net_col.setContentsMargins(10, 8, 10, 8)
        net_col.setSpacing(4)

        net_top = QHBoxLayout()
        net_top.setContentsMargins(0, 0, 0, 0)
        net_hdr = QLabel("NETWORK UPLINK")
        net_hdr.setObjectName("HudSectionTitle")
        net_hdr.setStyleSheet("font-size: 10px;")
        self._net_badge = QLabel("ONLINE")
        self._net_badge.setObjectName("StatusPill")
        net_top.addWidget(net_hdr)
        net_top.addStretch(1)
        net_top.addWidget(self._net_badge)

        self._net_iface_lbl = QLabel("Interface: Scanning...")
        self._net_iface_lbl.setObjectName("HudMono")
        self._net_iface_lbl.setStyleSheet("font-size: 11.5px; font-weight: 700;")

        self._net_traffic_lbl = QLabel("↓ 0.0 KB/s   ↑ 0.0 KB/s")
        self._net_traffic_lbl.setObjectName("HudSecondary")
        self._net_traffic_lbl.setStyleSheet(f"font-family: {MONO_FONT_FAMILY}; font-size: 11px;")

        self._clock_lbl = QLabel("")
        self._clock_lbl.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 19px; font-weight: 700; "
            f"color: {self._palette.text_primary};"
        )

        self._date_uptime_lbl = QLabel("")
        self._date_uptime_lbl.setObjectName("HudSecondary")
        self._date_uptime_lbl.setStyleSheet("font-size: 11px;")

        self._host_meta_lbl = QLabel(
            f"{self._hardware.os_name} • {self._hardware.cpu_cores_physical}C/{self._hardware.cpu_cores_logical}T"
        )
        self._host_meta_lbl.setObjectName("HudMuted")
        self._host_meta_lbl.setStyleSheet("font-size: 10.5px;")

        net_col.addLayout(net_top)
        net_col.addWidget(self._net_iface_lbl)
        net_col.addWidget(self._net_traffic_lbl)
        net_col.addWidget(self._clock_lbl)
        net_col.addWidget(self._date_uptime_lbl)
        net_col.addWidget(self._host_meta_lbl)
        self._hw_panel.body_layout.addWidget(net_strip)
        self._hw_panel.body_layout.addStretch(1)

        # Compatibility alias if any caller inspects _net_panel
        self._net_panel = self._hw_panel
        layout.addWidget(self._hw_panel, 1)

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        for panel in (self._vitals_panel, self._hw_panel):
            panel.set_palette(palette)
        for gauge in (self._cpu_gauge, self._ram_gauge, self._disk_gauge):
            gauge.set_palette(palette)
        for bar in (self._cpu_bar, self._ram_bar, self._disk_bar, self._battery_bar):
            bar.set_palette(palette)
        self._sparkline.set_palette(palette)
        self._gpu_mode_lbl.setStyleSheet(f"font-size: 11px; color: {palette.accent_primary};")
        self._clock_lbl.setStyleSheet(
            f"font-family: {MONO_FONT_FAMILY}; font-size: 19px; font-weight: 700; "
            f"color: {palette.text_primary};"
        )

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
        net_text = "ONLINE" if snap.net_is_up else "OFFLINE"
        self._hw_panel.set_badge(net_text, net_color)
        self._net_badge.setText(net_text)
        self._net_badge.setStyleSheet(
            f"color: {net_color}; background: {hex_rgba(net_color, 20)}; "
            f"border: 1px solid {hex_rgba(net_color, 115)}; border-radius: 9px; "
            f"padding: 1px 8px; font-family: {MONO_FONT_FAMILY}; font-size: 9px; font-weight: 700;"
        )
        self._net_iface_lbl.setText(f"{snap.net_interface}  •  {snap.net_ip}")
        self._net_traffic_lbl.setText(
            f"↓ {snap.net_rx_kbps:6.1f} KB/s   ↑ {snap.net_tx_kbps:6.1f} KB/s"
        )

        now = datetime.now()
        self._clock_lbl.setText(now.strftime("%H:%M:%S"))
        self._date_uptime_lbl.setText(f"{now.strftime('%a, %d %b %Y')}  •  Up {snap.uptime_str}")
