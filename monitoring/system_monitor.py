"""Lightweight real-time system telemetry collector using psutil."""

from __future__ import annotations

import socket
import time
from collections import deque
from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class SystemSnapshot:
    """Point-in-time telemetry snapshot for the HUD system monitor."""

    status_label: str
    cpu_percent: float
    cpu_freq_mhz: float
    cpu_temp_c: float | None
    gpu_temp_c: float | None
    ram_percent: float
    ram_used_gb: float
    ram_total_gb: float
    disk_percent: float
    disk_used_gb: float
    disk_total_gb: float
    battery_percent: float | None
    battery_plugged: bool | None
    net_interface: str
    net_ip: str
    net_is_up: bool
    net_rx_kbps: float
    net_tx_kbps: float
    uptime_str: str
    thermal_alert: bool = False


def _format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours:02d}h {minutes:02d}m"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _read_temperatures() -> tuple[float | None, float | None]:
    """Read CPU package and GPU temperatures safely when hardware sensors exist."""
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None, None
    if not temps:
        return None, None

    cpu_temp: float | None = None
    for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
        entries = temps.get(key)
        if entries:
            cpu_temp = float(entries[0].current)
            break

    gpu_temp: float | None = None
    for key in ("nouveau", "amdgpu", "radeon", "nvidia"):
        entries = temps.get(key)
        if entries:
            gpu_temp = float(entries[0].current)
            break

    return cpu_temp, gpu_temp


class SystemMonitor:
    """Samples CPU, RAM, thermals, disk, battery, and network counters efficiently."""

    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)
        self._last_net_io = psutil.net_io_counters()
        self._last_sample_time = time.monotonic()
        self._cpu_window: deque[float] = deque(maxlen=3)

    def _active_network_interface(self) -> tuple[str, str, bool]:
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()

        candidates: list[tuple[str, str]] = []
        for iface, st in stats.items():
            if iface == "lo" or iface.startswith("docker") or iface.startswith("veth"):
                continue
            if not st.isup:
                continue
            ipv4 = ""
            for addr in addrs.get(iface, []):
                if addr.family == socket.AF_INET:
                    ipv4 = addr.address
                    break
            candidates.append((iface, ipv4))

        if candidates:
            for iface, ipv4 in candidates:
                if ipv4:
                    return iface, ipv4, True
            return candidates[0][0], "No IPv4", True

        return "Offline", "0.0.0.0", False

    def sample(self) -> SystemSnapshot:
        """Collect a non-blocking system metrics snapshot."""
        now = time.monotonic()
        elapsed = max(0.2, now - self._last_sample_time)

        cpu_pct = float(psutil.cpu_percent(interval=None))
        self._cpu_window.append(cpu_pct)
        avg_cpu = sum(self._cpu_window) / len(self._cpu_window)

        freq = psutil.cpu_freq()
        cpu_mhz = float(freq.current) if freq else 0.0
        cpu_temp_c, gpu_temp_c = _read_temperatures()

        mem = psutil.virtual_memory()
        ram_pct = float(mem.percent)
        ram_used = mem.used / (1024**3)
        ram_total = mem.total / (1024**3)

        disk = psutil.disk_usage("/")
        disk_pct = float(disk.percent)
        disk_used = disk.used / (1024**3)
        disk_total = disk.total / (1024**3)

        batt = psutil.sensors_battery()
        batt_pct = float(batt.percent) if batt is not None else None
        batt_plugged = bool(batt.power_plugged) if batt is not None else None

        net_io = psutil.net_io_counters()
        rx_kbps = max(0.0, (net_io.bytes_recv - self._last_net_io.bytes_recv) / elapsed / 1024.0)
        tx_kbps = max(0.0, (net_io.bytes_sent - self._last_net_io.bytes_sent) / elapsed / 1024.0)
        self._last_net_io = net_io
        self._last_sample_time = now

        net_iface, net_ip, net_up = self._active_network_interface()

        # Use sustained 3-sample average for CPU load warnings so brief bursts don't flicker
        thermal_alert = cpu_temp_c is not None and cpu_temp_c >= 82.0
        if thermal_alert or (avg_cpu >= 88 and cpu_pct >= 85) or ram_pct >= 92:
            status = "HIGH LOAD"
        elif avg_cpu >= 65 or ram_pct >= 82:
            status = "ELEVATED"
        else:
            status = "OPTIMAL"

        uptime_str = _format_uptime(time.time() - psutil.boot_time())

        return SystemSnapshot(
            status_label=status,
            cpu_percent=cpu_pct,
            cpu_freq_mhz=cpu_mhz,
            cpu_temp_c=cpu_temp_c,
            gpu_temp_c=gpu_temp_c,
            ram_percent=ram_pct,
            ram_used_gb=round(ram_used, 1),
            ram_total_gb=round(ram_total, 1),
            disk_percent=disk_pct,
            disk_used_gb=round(disk_used, 1),
            disk_total_gb=round(disk_total, 1),
            battery_percent=batt_pct,
            battery_plugged=batt_plugged,
            net_interface=net_iface,
            net_ip=net_ip,
            net_is_up=net_up,
            net_rx_kbps=rx_kbps,
            net_tx_kbps=tx_kbps,
            uptime_str=uptime_str,
            thermal_alert=thermal_alert,
        )
