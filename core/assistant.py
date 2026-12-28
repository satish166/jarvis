"""Unified JARVIS Assistant coordinator connecting router, AI brain, memory, and monitor."""

from __future__ import annotations

from config.settings import JarvisSettings
from core.ai_manager import AIManager
from core.command_router import CommandRouter, RouteDecision
from core.conversation import ConversationMemory
from core.event_manager import AssistantState, EventManager
from core.hardware import HardwareProfile
from monitoring.system_monitor import SystemMonitor, SystemSnapshot


class JarvisAssistant:
    """Unified orchestration layer uniting command routing, AI brain, memory, and telemetry."""

    def __init__(
        self,
        settings: JarvisSettings,
        hardware: HardwareProfile,
        monitor: SystemMonitor | None = None,
    ) -> None:
        self.settings = settings
        self.hardware = hardware
        self.state = AssistantState.IDLE
        self.events = EventManager()
        self.monitor = monitor or SystemMonitor()
        self.memory = ConversationMemory()
        self.router = CommandRouter()
        self.ai_manager = AIManager(
            settings,
            has_cuda=hardware.has_cuda,
            confirmation_setter=self.router.set_pending_confirmation,
        )

    def update_settings(self, settings: JarvisSettings) -> None:
        self.settings = settings
        self.ai_manager.update_settings(settings)

    def set_state(self, state: AssistantState) -> None:
        self.state = state
        self.events.emit("state_changed", state)

    def build_runtime_context(self, snapshot: SystemSnapshot | None = None) -> str:
        snap = snapshot or self.monitor.sample()
        batt = (
            f"{snap.battery_percent:.0f}% ({'AC Plugged' if snap.battery_plugged else 'On Battery'})"
            if snap.battery_percent is not None
            else self.hardware.battery_note
        )
        temp_str = f", CPUTemp={snap.cpu_temp_c:.0f}C" if snap.cpu_temp_c is not None else ""
        return (
            f"OS={self.hardware.os_name}; CPU={self.hardware.cpu_model} "
            f"({snap.cpu_percent:.1f}% load, {snap.cpu_freq_mhz:.0f} MHz{temp_str}); "
            f"RAM={snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GiB ({snap.ram_percent:.1f}%); "
            f"Disk={snap.disk_used_gb:.0f}/{snap.disk_total_gb:.0f} GiB ({snap.disk_percent:.1f}%); "
            f"GPU={self.hardware.gpu_name} [{self.hardware.compute_mode}]; "
            f"Power={batt}; Network={snap.net_interface} ({snap.net_ip}); "
            f"Uptime={snap.uptime_str}; ActiveAI={self.settings.ai_provider}/{self.settings.ollama_model}"
        )

    def route_command(self, text: str, snapshot: SystemSnapshot | None = None) -> RouteDecision:
        return self.router.route(text, snapshot=snapshot, battery_note=self.hardware.battery_note)
