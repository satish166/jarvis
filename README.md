# J.A.R.V.I.S — Advanced Personal AI Desktop Assistant

A cross-platform (Ubuntu Linux & Windows 10/11), privacy-first personal AI desktop assistant inspired by Tony Stark's JARVIS command center, built from scratch in Python 3.12 and PySide6.

> **Status:** All 9 Phases Complete + Multi-Phrase Wake Word (`"Hey Jarvis"` / `"Suno Jarvis"`), Custom Commands Manager, Safe Typed AI OS Tools (Settings Panels, Apps, `$HOME` File/Folder Move & Copy), Tony Stark Hand Air-Mouse Drag-and-Drop (`Wayland Portal + Windows SendInput`), Combat Red HUD Mode, and Global `Ctrl+J` Shortcut.

---

## Key Capabilities

- **Futuristic Command Center HUD (`ui/`):**
  - 4 themes (`cyan`, `electric_blue`, `emerald`, **`combat_red`** — toggle via `⚡ COMBAT` button or `"activate red mode"`).
  - Top view tabs: **`HUD` | `VISION` | `TELEMETRY` | `HARDWARE`**.
  - Animated circular AI Core (`IDLE`, `LISTENING`, `THINKING`, `SPEAKING`, `PAUSED`, `MUTED`), live audio waveform, real-time CPU/RAM/Disk gauges, thermals, sparkline history, dual LLM cards, and command history dock.
- **Resilient AI Brain (`core/ai_manager.py`, `core/safe_tools.py`):**
  - Defaults to **Google Gemini (`gemini-3.5-flash-lite`)** (`~1s` fast responses) with resilient multi-model rerouting (`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite`) and automatic local **Ollama (`llama3.2:3b`)** fallback when offline or quota is exhausted.
  - Typed, safe LangChain tool calling so natural Hinglish/Hindi/English phrasing (*"zara mouse ki settings khol do"*, *"downloads se notes.pdf desktop me move karo"*, *"chrome chalao"*) executes real predefined OS actions without raw shell execution.
- **Voice & Multi-Phrase Wake Word (`voice/`):**
  - Offline **faster-whisper** STT (English, Hindi, Hinglish) + **Piper TTS** (`en_GB-alan-medium` / `hi_IN-rohan-medium`).
  - Hybrid **`"Hey Jarvis"` + `"Suno Jarvis"`** (and customizable wake phrases) via `openWakeWord` ONNX + energy-gated Whisper burst matcher.
- **Custom Commands Manager (`core/custom_commands.py`):**
  - Persistent `data/custom_commands.json` manager accessible via **`COMMANDS`** dock button or **`Settings → Custom Commands`**. Supports Speak/Reply, AI Prompts, Websites, Apps, Folders, and JARVIS HUD actions.
- **Vision Lab & Tony Stark Air Mouse Drag-and-Drop (`vision/`, `automation/mouse_control.py`):**
  - Explicit user-controlled OpenCV + MediaPipe `HandLandmarker` tracking (`Index Point`, `Thumb+Index Pinch = Click / Hold-Drag Folders & Files`, `Thumb+Middle Pinch = Right Click`, `Two Fingers = Scroll`, `Open Palm = Clutch/Pause`, `Swipe = Switch Views`).
  - Supports local webcams, Android **IP Webcam** streams (`http://<phone-ip>:8080/video`), and an interactive **`◈ SIMULATE HAND`** HUD pad.
  - **Linux Wayland:** `ScreenCast + RemoteDesktop` GNOME portal bridge (`GRANT WAYLAND OS POINTER ACCESS`) + X11/XWayland `XTest`.
  - **Windows 10/11:** Native Win32 `user32` `SendInput` absolute drag-and-drop & scroll out of the box.
- **Global `Ctrl+J` Shortcut & Single-Instance IPC (`main.py`, `core/desktop_integration.py`):**
  - Registers GNOME `<Primary>j` on Ubuntu and Win32 `RegisterHotKey(Ctrl+J)` on Windows to raise/focus JARVIS immediately.

---

## Setup & Installation

### Ubuntu Linux (Python 3.12)

```bash
cd /path/to/jarvis
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install --no-deps "openwakeword>=0.6.0"
cp .env.example .env   # Optional: add GEMINI_API_KEY
.venv/bin/python main.py
```

> **Note:** On Ubuntu Wayland sessions, PySide6 uses native Wayland (`wayland;xcb`). For full Wayland drag-and-drop across GNOME Files/Settings, click **`GRANT WAYLAND OS POINTER ACCESS`** once inside the **`VISION`** tab (`python3-gi` system package is preinstalled on Ubuntu Desktop).

### Windows 10 / 11 (Python 3.12 PowerShell)

```powershell
cd C:\path\to\jarvis
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install --no-deps "openwakeword>=0.6.0"
copy .env.example .env   # Optional: add GEMINI_API_KEY
.\.venv\Scripts\python.exe main.py
```

### Run Automated Test Suite

```bash
# Linux
QT_QPA_PLATFORM=offscreen .venv/bin/python -X faulthandler -m pytest -v

# Windows PowerShell
$env:QT_QPA_PLATFORM="offscreen"; .\.venv\Scripts\python.exe -X faulthandler -m pytest -v
```

---

## Mobile Companion & Full-Access Android Phone Agent (`mobile/`)

JARVIS now includes a **mobile-first Obsidian Aurora Glass HUD (PWA)** + **Android UI Automation Agent**:

- **Mobile Web App / PWA (`mobile/webapp/`)**: Hosted automatically on LAN (`http://<pc-ip>:8765/?token=...`, clickable `PHONE` button in the bottom dock). Supports Chrome Android **Add to Home Screen**, Web Speech voice input (English/Hinglish/Hindi), spoken replies, hands-free confirmation (`"Yes bhejdo"` / `"Naa"`), isolated **Combat Red AI Core**, app launcher grid, screen node scanner, and **1-Tap Confirmation Preview Cards** before sending WhatsApp messages, Instagram comments/posts, LinkedIn posts/profile edits, or phone calls.
- **Universal Standalone Android APK (`releases/JarvisPhoneAgent.apk` | `mobile/android_companion/`)**: Native Kotlin app (`JarvisLocalEngine`, `JarvisAccessibilityService`, `JarvisWakeService`, `JarvisBootAndUnlockReceiver`, `JarvisBridgeClient`) bundling the Obsidian Glass HUD inside `assets/webapp/`. Contains **zero developer credentials or personal data** and works on **any Android phone** either **100% standalone** (controlling that phone's installed apps directly, with optional per-device Gemini key saved only on that phone) or paired with any Desktop JARVIS server. Enable **`ACC`** (Accessibility) & **`OVERLAY`** (*Display over other apps*) in-app so saying **"Hey Jarvis"** / **"Suno Jarvis"** after unlocking opens JARVIS automatically. *(Direct APK: [JarvisPhoneAgent.apk](https://github.com/satish166/jarvis/raw/main/releases/JarvisPhoneAgent.apk))*
- **ADB Wireless/USB Bridge (`mobile/adb_controller.py`)**: Optional fallback using `android-tools-adb` (`uiautomator dump`, `monkey`, `input tap/text/swipe`) over USB or Wireless Debugging (`<ip>:<port>`).

---

## Full Setup in One Prompt (Windows & Linux)

Copy and paste the prompt below into Antigravity / your AI coding assistant on a fresh **Windows 10/11** or **Ubuntu Linux** machine inside an empty `jarvis/` folder to inspect the host, build/configure the full JARVIS assistant, install dependencies, and verify all tests:

```text
Act as a senior Python systems, AI, and PySide6 UI/UX engineer. Build and configure the complete J.A.R.V.I.S Personal AI Desktop Assistant from scratch in the current workspace, cross-platform for both Windows 10/11 and Ubuntu Linux using Python 3.12 (no external clone/template).

First inspect my OS (Windows vs Linux), Python 3.12, CPU/RAM/GPU/CUDA, audio input/output devices, cameras, and Ollama availability without assuming any hardware. Then implement and verify all modules cleanly:

1. Environment & Dependencies (.venv):
   - Create `.venv` with Python 3.12 and install PySide6, psutil, python-dotenv, pytest, langchain-core, langchain-ollama, langchain-google-genai, faster-whisper, piper-tts, numpy, onnxruntime, scipy, scikit-learn, opencv-python, mediapipe, and install `openwakeword>=0.6.0` with `--no-deps` so Python 3.12 works without tflite-runtime errors.
   - Store secrets strictly in `.env` (`GEMINI_API_KEY`, chmod 600 on Linux, gitignored), never in `.env.example` or logs.

2. Resilient Multilingual AI Brain (`core/ai_manager.py`, `core/safe_tools.py`, `core/conversation.py`):
   - Default Gemini model `gemini-3.5-flash-lite` with fast failover chain (`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite`) and automatic fallback to local Ollama (`llama3.2:3b`, with `num_gpu=0` when CUDA is unavailable). Exclude `504 DEADLINE_EXCEEDED` from quota exhaustion so transient timeouts reroute cleanly instead of misreporting exhausted credits.
   - Understand English, Hindi, and Hinglish and reply in the user's language.
   - Bind typed, safe allowlisted LangChain `@tool` actions (apps, OS Settings panels like mouse/wifi/bluetooth/sound/display via `gnome-control-center` on Linux and `ms-settings:` URIs on Windows, websites/search, safe `$HOME` folder/file create/list/move/copy, volume/media, screenshots, HUD modes, confirmation-gated power actions) so natural requests execute directly without raw shell execution.

3. Voice & Multi-Phrase Wake Word (`voice/`):
   - Real `QtMultimedia` audio I/O + VAD + `faster-whisper` STT + local `piper-tts` voice playback with sentence-by-sentence streaming and barge-in interruption.
   - Hybrid wake-word detector supporting both `"Hey Jarvis"` (`openWakeWord` ONNX) and `"Suno Jarvis"` / `"Jarvis Suno"` / custom user wake phrases (energy-gated `faster-whisper` burst matcher) with trailing command extraction.

4. Custom Commands & Full Automation (`core/custom_commands.py`, `core/command_router.py`, `automation/`):
   - Persistent `data/custom_commands.json` manager (`Settings -> Custom Commands` tab + `COMMANDS` dock button) supporting Speak/Reply, AI Prompt, Website, App, Folder, and JARVIS HUD actions.
   - Cross-platform `app_control.py`, `system_control.py`, `browser_control.py`, `media_control.py` (Ubuntu PipeWire/MPRIS/xdg-open/gnome-control-center + Windows Win32 keybd_event/os.startfile/ms-settings/taskkill).

5. Vision Lab & Tony Stark Hand Air-Mouse (`vision/`, `automation/mouse_control.py`, `ui/components/vision_lab.py`):
   - Explicit user-controlled OpenCV + MediaPipe `HandLandmarker` supporting local webcams (`/dev/video*` or Windows `CAP_DSHOW`), Android IP Webcam URLs, camera rescan, and interactive `SIMULATE HAND` reticle mode.
   - Smooth adaptive EMA cursor, `Thumb+Index Pinch` left click & wide-hysteresis hold-to-drag-drop folders/files across Desktop and File Explorer/Files, `Thumb+Middle Pinch` right click, 2-finger scroll, `Open Palm` clutch/pause, and `Swipe` panel switching.
   - OS pointer drivers: Win32 `user32.mouse_event` on Windows; GNOME Wayland `ScreenCast + RemoteDesktop` bridge + X11 `XTest` fallback on Linux.

6. Futuristic Stark HUD, Combat Red Mode & `Ctrl+J` (`ui/`, `main.py`, `core/desktop_integration.py`):
   - PySide6 Glassmorphism Command Center (`cyan`, `electric_blue`, `emerald`, `combat_red` toggle via `⚡ COMBAT` / `"activate red mode"`), top views (`HUD`, `VISION`, `TELEMETRY`, `HARDWARE`), real-time `psutil` gauges/thermals/processes, Settings modal, single-instance `QLocalServer` IPC, GNOME `<Primary>j` / Windows `RegisterHotKey` `Ctrl+J` global shortcut, and Autostart support.

7. Verification:
   - Run the complete automated `pytest` suite (`QT_QPA_PLATFORM=offscreen`) after all edits and confirm 100% pass with exit code 0, verify no secrets appear in logs, test live Ollama/Gemini (if key provided), and show me how to run JARVIS on my machine.
```
