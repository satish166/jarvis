# JARVIS – Development Plan & Architecture

## 1. Verified Host System Baseline

Inspected on host before implementation:
- **OS**: AnduinOS 1.1.10 (Ubuntu 24.04 `noble` base, kernel `7.0.0-44-generic` x86_64)
- **Python**: Python 3.12.3 (`/usr/bin/python3.12`), `venv` & `uv` available
- **CPU**: Intel Core i5-9400F @ 2.90 GHz (6 cores / 6 threads)
- **RAM**: 15 GiB system memory (~4.9 GiB currently available) + 2.0 GiB swap
- **GPU**: NVIDIA GK208B [GeForce GT 710] (`nvidia-smi` / CUDA unavailable -> CPU-first inference & lightweight QPainter UI rendering)
- **Display**: Wayland (`wayland-0` / XWayland `:0`), `1920x1080` primary (`HDMI-1`); `libwayland-client`, `libxkbcommon`, `libGL` present (`libxcb-cursor0` absent, so `QT_QPA_PLATFORM=wayland;xcb` preferred)
- **Audio**: PipeWire 1.0.5 + WirePlumber + ALSA (`HDA Intel PCH` ALC887-VD + `HDA NVidia` HDMI); currently dummy sink / no plugged physical mic active
- **Camera**: No `/dev/video*` attached currently -> Vision module must guard gracefully when camera is absent
- **Battery**: None (`/sys/class/power_supply` empty — desktop AC power)
- **Ollama**: Installed at `/usr/local/bin/ollama` with `llama3.2:3b`, `llama3.2:1b`, `llama2:latest`

---

## 2. Architecture Overview

Modular package design under `/home/toxsl/Desktop/jarvis`:
- `config/`: Configuration loading (`AppConfig`), secure `.env` secret handling, structured logging
- `core/`: Assistant orchestrator, hardware auto-detection, AI manager, conversation memory, command router, event bus
- `voice/`: Wake word (`openWakeWord`), STT (`faster-whisper` / `Vosk`), TTS (`Piper`), audio device manager
- `vision/`: Safe camera lifecycle (`OpenCV`), hand tracking (`MediaPipe`), debounced gesture controller
- `automation/`: Allowlisted Linux desktop actions (`app_control`, `system_control`, `browser_control`, `media_control`) with confirmation gates
- `monitoring/`: Real-time CPU, RAM, disk, GPU/DRM, battery, network, and process telemetry (`psutil`)
- `ui/`: PySide6 futuristic Tony Stark HUD (`dashboard.py`, custom QPainter `components/`, and `styles/theme.py`)
- `data/`: Local logs, persisted session conversations, and gitignored local settings

---

## 3. Phased Implementation Plan

### Phase 1 — Project Setup & Futuristic PySide6 Dashboard (Current Phase)
- Set up Python 3.12 virtual environment, `requirements.txt`, `.env.example`, `.gitignore`, and modular directory structure.
- Implement `config/settings.py` (paths, rotating file + console logging, non-secret `data/config.json` persistence, secure `.env` key writer).
- Implement `core/hardware.py` to probe real CPU, RAM, GPU, battery, display, audio devices, camera nodes, and Ollama daemon/models at startup.
- Build futuristic Iron Man / JARVIS PySide6 Command Center UI (`ui/`):
  - **Top HUD Bar**: JARVIS arc emblem, system health badge, live digital clock/date, navigation tabs, fullscreen (`F11`) & settings controls.
  - **Left Panel**: System status, CPU & RAM circular gauges + segmented bars, GPU status, Battery status (graceful AC desktop state), Network throughput, Time & Date.
  - **Center Panel**: Large animated `AICoreWidget` (`IDLE` / `LISTENING` / `THINKING` / `SPEAKING` states, concentric radar reticle, 3D particle sphere), `WaveformWidget`, mic status & mute control, holographic conversation response feed, command input bar.
  - **Right Panel**: AI Brain & active model status, recent command feed, camera & hand gesture readiness, automation safety status.
  - **Bottom Dock**: Command history chips, quick actions, voice activation / Talk-to-JARVIS dock.
  - **Settings Modal**: All configurable controls (wake word, audio devices, model selection, masked Gemini key, voice/speed, camera/gesture sensitivity, UI animation/fullscreen prefs).
- Verify clean launch on Wayland + automated smoke tests (`pytest`).

### Phase 2 — Ollama AI Integration & Conversation Memory
- Implement `core/ai_manager.py` via LangChain + Ollama (`llama3.2:3b` primary) and optional Google Gemini cloud fallback/override.
- Implement `core/conversation.py` for multi-turn session history, persistence under `data/conversations/`, and English/Hindi/Hinglish language-matching system prompts.
- Connect streaming/async worker responses to Center Panel & Right Panel without blocking UI thread.

### Phase 3 — Microphone, Speech Recognition & Voice Responses
- Implement `voice/speech_to_text.py` (CPU-friendly `faster-whisper` tiny/base or `Vosk` multilingual EN+HI), `voice/text_to_speech.py` (`Piper` / local TTS), and `voice/voice_manager.py`.
- Wire live microphone audio levels to `WaveformWidget`, continuous conversation turn-taking, mute/unmute, and barge-in interruption while speaking.

### Phase 4 — "Hey Jarvis" Wake Word Detection
- Implement `voice/wake_word.py` using `openWakeWord` in a low-CPU ring-buffered audio worker.
- Support wake-word toggle, sensitivity threshold, and immediate transition from `IDLE` to `LISTENING`.

### Phase 5 — OpenCV + MediaPipe Hand Gesture Recognition
- Implement `vision/camera.py`, `vision/hand_tracking.py`, and `vision/gesture_controller.py`.
- Explicit camera enable/disable with zero background capture when disabled, live landmark overlay preview, cooldown debouncing, and mapped gestures (open palm, thumbs up/down, index point, two fingers, swipe).

### Phase 6 — Linux Desktop Automation
- Implement allowlisted, non-arbitrary desktop controls (`automation/`), browser search/open, PipeWire/ALSA volume control, screenshots, folder launch, media MPRIS control, and confirmation dialogs for sensitive operations.

### Phase 7 — Extended Real-Time System Monitoring
- Expand `monitoring/system_monitor.py` with top-processes inspection, per-core telemetry, thermal sensors, network latency/connectivity checks, and alert thresholds.

### Phase 8 — Full JARVIS Integration
- Wire `core/assistant.py`, `core/command_router.py`, and `core/event_manager.py` across Voice, Vision, AI Brain, Monitoring, and Automation into a unified event-driven assistant loop.

### Phase 9 — Testing, Optimization & Startup Integration
- End-to-end integration tests, CPU/RAM profiling on i5-9400F, Wayland/Ubuntu `.desktop` autostart integration, and complete user documentation.
