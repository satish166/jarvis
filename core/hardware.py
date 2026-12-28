"""Automatic hardware, audio, camera, display, and local AI capability probe."""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import psutil

logger = logging.getLogger("jarvis.hardware")


@dataclass(frozen=True)
class HardwareProfile:
    """Verified snapshot of available host hardware and runtime capabilities."""

    os_name: str
    kernel: str
    architecture: str
    hostname: str
    cpu_model: str
    cpu_cores_physical: int
    cpu_cores_logical: int
    ram_total_gb: float
    gpu_name: str
    has_cuda: bool
    compute_mode: str
    has_battery: bool
    battery_note: str
    display_session: str
    screen_resolution: str
    cameras: list[str] = field(default_factory=list)
    audio_inputs: list[str] = field(default_factory=list)
    audio_outputs: list[str] = field(default_factory=list)
    ollama_installed: bool = False
    ollama_running: bool = False
    ollama_models: list[str] = field(default_factory=list)


def _run_quick(cmd: list[str], timeout: float = 1.2) -> str:
    """Run a short read-only diagnostic command safely."""
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if completed.returncode == 0:
            return completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _detect_os_name() -> str:
    os_release = Path("/etc/os-release")
    if os_release.exists():
        for line in os_release.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    return f"{platform.system()} {platform.release()}"


def _detect_cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or "Unknown CPU"


def _detect_gpu() -> tuple[str, bool, str]:
    """Detect GPU device and CUDA availability without assuming NVIDIA CUDA exists."""
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        out = _run_quick([nvidia_smi, "--query-gpu=name", "--format=csv,noheader"])
        if out:
            gpu_name = out.splitlines()[0].strip()
            return gpu_name, True, "CUDA / GPU Accelerated"

    if platform.system() == "Windows":
        ps = shutil.which("powershell")
        if ps:
            out = _run_quick(
                [ps, "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController | Select-Object -First 1).Name"],
                timeout=2.0,
            )
            if out:
                if "NVIDIA" in out.upper():
                    return out, False, "CPU Mode (No CUDA Driver)"
                return out, False, "CPU Mode (Integrated / DirectX)"

    lspci_out = _run_quick(["lspci"])
    if lspci_out:
        for line in lspci_out.splitlines():
            if any(tag in line for tag in ("VGA compatible controller", "3D controller", "Display controller")):
                raw_desc = line.split(":", 2)[-1].strip()
                cleaned = re.sub(r"\s*\(rev [^)]+\)$", "", raw_desc)
                if "NVIDIA" in cleaned:
                    return cleaned, False, "CPU Mode (No CUDA Driver)"
                return cleaned, False, "CPU Mode (Integrated / OpenGL)"

    return "Integrated / Software Graphics", False, "CPU Mode"


def _detect_battery() -> tuple[bool, str]:
    power_dir = Path("/sys/class/power_supply")
    if power_dir.exists():
        batteries = [p.name for p in power_dir.iterdir() if p.name.upper().startswith("BAT")]
        if batteries:
            return True, f"Detected ({', '.join(sorted(batteries))})"

    batt = psutil.sensors_battery()
    if batt is not None:
        return True, "Detected"

    return False, "AC Power • Desktop (No Battery)"


def _detect_cameras() -> list[str]:
    if platform.system() != "Windows":
        return sorted(str(p) for p in Path("/dev").glob("video*"))
    found: list[str] = []
    try:
        import cv2

        for idx in range(3):
            cap = cv2.VideoCapture(idx, getattr(cv2, "CAP_DSHOW", 0))
            if cap and cap.isOpened():
                found.append(f"Camera {idx}")
            if cap:
                cap.release()
    except Exception:
        pass
    return found


def _detect_audio_devices() -> tuple[list[str], list[str]]:
    inputs = ["System Default"]
    outputs = ["System Default"]

    if platform.system() != "Windows":
        arecord_out = _run_quick(["arecord", "-l"])
        for line in arecord_out.splitlines():
            if line.startswith("card "):
                inputs.append(line.strip())

        aplay_out = _run_quick(["aplay", "-l"])
        for line in aplay_out.splitlines():
            if line.startswith("card "):
                outputs.append(line.strip())

    if len(inputs) == 1 or len(outputs) == 1:
        try:
            from PySide6.QtMultimedia import QMediaDevices

            for dev in QMediaDevices.audioInputs():
                if dev.description() not in inputs:
                    inputs.append(dev.description())
            for dev in QMediaDevices.audioOutputs():
                if dev.description() not in outputs:
                    outputs.append(dev.description())
        except Exception:
            pass

    return inputs, outputs


def _detect_ollama(base_url: str) -> tuple[bool, bool, list[str]]:
    installed = shutil.which("ollama") is not None
    models: list[str] = []
    running = False

    tags_url = f"{base_url.rstrip('/')}/api/tags"
    req = urllib.request.Request(tags_url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            if resp.status == 200:
                running = True
                data = json.loads(resp.read().decode("utf-8"))
                models = [item.get("name", "") for item in data.get("models", []) if item.get("name")]
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        pass

    if not running and installed:
        cli_out = _run_quick(["ollama", "list"], timeout=1.5)
        if cli_out:
            running = True
            for line in cli_out.splitlines()[1:]:
                parts = line.split()
                if parts:
                    models.append(parts[0])

    return installed, running, models


def detect_hardware(ollama_base_url: str = "http://localhost:11434") -> HardwareProfile:
    """Inspect host OS, CPU, RAM, GPU, battery, display, audio, camera, and Ollama."""
    gpu_name, has_cuda, compute_mode = _detect_gpu()
    has_battery, battery_note = _detect_battery()
    audio_inputs, audio_outputs = _detect_audio_devices()
    ollama_installed, ollama_running, ollama_models = _detect_ollama(ollama_base_url)

    if platform.system() == "Windows":
        display_session = "WINDOWS DESKTOP"
    else:
        session_type = os.environ.get("XDG_SESSION_TYPE", "unknown").upper()
        display_session = f"{session_type}"
        if os.environ.get("WAYLAND_DISPLAY"):
            display_session = f"{session_type} ({os.environ['WAYLAND_DISPLAY']})"

    resolution = "Auto"
    if platform.system() == "Windows":
        try:
            import ctypes

            u32 = ctypes.windll.user32  # type: ignore[attr-defined]
            resolution = f"{u32.GetSystemMetrics(0)}x{u32.GetSystemMetrics(1)}"
        except Exception:
            pass
    else:
        xrandr_out = _run_quick(["xrandr", "--current"], timeout=0.8)
        for line in xrandr_out.splitlines():
            match = re.search(r"(\d{3,4}x\d{3,4})\s+\d+\.\d+\*", line)
            if match:
                resolution = match.group(1)
                break

    profile = HardwareProfile(
        os_name=_detect_os_name(),
        kernel=platform.release(),
        architecture=platform.machine(),
        hostname=socket.gethostname(),
        cpu_model=_detect_cpu_model(),
        cpu_cores_physical=psutil.cpu_count(logical=False) or 1,
        cpu_cores_logical=psutil.cpu_count(logical=True) or 1,
        ram_total_gb=round(psutil.virtual_memory().total / (1024**3), 1),
        gpu_name=gpu_name,
        has_cuda=has_cuda,
        compute_mode=compute_mode,
        has_battery=has_battery,
        battery_note=battery_note,
        display_session=display_session,
        screen_resolution=resolution,
        cameras=_detect_cameras(),
        audio_inputs=audio_inputs,
        audio_outputs=audio_outputs,
        ollama_installed=ollama_installed,
        ollama_running=ollama_running,
        ollama_models=ollama_models,
    )
    logger.info(
        "Hardware profile detected: CPU=%s (%dc/%dt), RAM=%.1fGB, GPU=%s [%s], "
        "Cameras=%d, OllamaRunning=%s (%d models)",
        profile.cpu_model,
        profile.cpu_cores_physical,
        profile.cpu_cores_logical,
        profile.ram_total_gb,
        profile.gpu_name,
        profile.compute_mode,
        len(profile.cameras),
        profile.ollama_running,
        len(profile.ollama_models),
    )
    return profile
