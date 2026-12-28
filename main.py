"""Entry point for the JARVIS Personal AI Desktop Assistant with single-instance IPC."""

from __future__ import annotations

import os
import platform
import sys

IPC_SERVER_NAME = "jarvis_command_center_ipc"


def _configure_qt_platform() -> None:
    """Prefer Wayland on Linux GNOME sessions; leave Windows native platform untouched."""
    if platform.system() == "Windows" or os.environ.get("QT_QPA_PLATFORM"):
        return
    if os.environ.get("WAYLAND_DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"


def _install_windows_ctrl_j_hotkey(app, dashboard) -> object | None:
    """Register system-wide Ctrl+J (WM_HOTKEY) natively on Windows."""
    if platform.system() != "Windows":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        from PySide6.QtCore import QAbstractNativeEventFilter

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        MOD_CONTROL = 0x0002
        VK_J = 0x4A
        WM_HOTKEY = 0x0312
        HOTKEY_ID = 0x4A01
        if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL, VK_J):
            return None

        class _WinHotkeyFilter(QAbstractNativeEventFilter):
            def nativeEventFilter(self, eventType, message):
                if bytes(eventType) == b"windows_generic_MSG":
                    msg = wintypes.MSG.from_address(int(message))
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        dashboard.bring_to_front_and_listen(start_mic=True)
                        return True, 0
                return False, 0

        flt = _WinHotkeyFilter()
        app.installNativeEventFilter(flt)
        app.aboutToQuit.connect(lambda: user32.UnregisterHotKey(None, HOTKEY_ID))
        return flt
    except Exception:
        return None


def _try_signal_running_instance(command: str = "SHOW") -> bool:
    """If JARVIS is already running, send an IPC command to raise/focus it and return True."""
    from PySide6.QtNetwork import QLocalSocket

    socket = QLocalSocket()
    socket.connectToServer(IPC_SERVER_NAME)
    if not socket.waitForConnected(250):
        return False
    socket.write(command.encode("utf-8"))
    socket.flush()
    socket.waitForBytesWritten(250)
    socket.disconnectFromServer()
    return True


def main() -> int:
    """Initialize config, logging, desktop integration, IPC, and launch JARVIS HUD."""
    _configure_qt_platform()
    toggle_mode = "--toggle" in sys.argv or "--show" in sys.argv

    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName("JARVIS")
    app.setOrganizationName("PersonalAI")

    if _try_signal_running_instance("SHOW"):
        return 0

    from config.settings import load_settings, setup_logging
    from core.desktop_integration import (
        install_application_launcher,
        register_gnome_global_shortcut,
        set_autostart_enabled,
    )
    from core.hardware import detect_hardware
    from ui.dashboard import JarvisDashboard

    settings = load_settings()
    logger = setup_logging()
    logger.info("Starting JARVIS Command Center (All Phases Integrated)...")

    install_application_launcher()
    set_autostart_enabled(settings.autostart_enabled)
    ok_sc, msg_sc = register_gnome_global_shortcut("<Primary>j")
    if ok_sc:
        logger.info(msg_sc)

    hardware = detect_hardware(settings.ollama_base_url)
    dashboard = JarvisDashboard(settings=settings, hardware=hardware)

    # Single-instance IPC server so Ctrl+J raises & activates JARVIS instantly
    QLocalServer.removeServer(IPC_SERVER_NAME)
    ipc_server = QLocalServer(app)

    def _on_ipc_connection() -> None:
        conn = ipc_server.nextPendingConnection()
        if conn is None:
            return
        if conn.waitForReadyRead(200):
            _msg = bytes(conn.readAll().data()).decode("utf-8", errors="ignore").strip()
        conn.close()
        dashboard.bring_to_front_and_listen(start_mic=True)

    if ipc_server.listen(IPC_SERVER_NAME):
        ipc_server.newConnection.connect(_on_ipc_connection)

    _win_hotkey_ref = _install_windows_ctrl_j_hotkey(app, dashboard)

    if not settings.launch_fullscreen:
        dashboard.show()
    if toggle_mode:
        dashboard.bring_to_front_and_listen(start_mic=True)

    exit_code = app.exec()
    ipc_server.close()
    logger.info("JARVIS Command Center exited cleanly (code=%d).", exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
