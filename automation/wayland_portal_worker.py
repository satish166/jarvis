#!/usr/bin/env python3
"""System python3 (PyGObject/Gio) bridge for GNOME Wayland ScreenCast + RemoteDesktop OS pointer."""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from pathlib import Path

try:
    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
except Exception as exc:  # pragma: no cover - runtime system guard
    print(json.dumps({"event": "error", "message": f"PyGObject Gio unavailable: {exc}"}), flush=True)
    raise SystemExit(1) from exc

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
IFACE_RD = "org.freedesktop.portal.RemoteDesktop"
IFACE_SC = "org.freedesktop.portal.ScreenCast"
IFACE_REQ = "org.freedesktop.portal.Request"


def _emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload), flush=True)


def _load_token(token_path: Path) -> str:
    if not token_path.exists():
        return ""
    try:
        data = json.loads(token_path.read_text(encoding="utf-8"))
        return str(data.get("restore_token", "")).strip()
    except Exception:
        return ""


def _save_token(token_path: Path, token: str) -> None:
    if not token:
        return
    try:
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(json.dumps({"restore_token": token}) + "\n", encoding="utf-8")
        os.chmod(token_path, 0o600)
    except OSError:
        pass


class _WaylandPortalBridge:
    def __init__(self, token_path: Path) -> None:
        self.token_path = token_path
        self.loop = GLib.MainLoop()
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.session_path: str | None = None
        self.stream_id: int | None = None
        self.stream_w: int = 1920
        self.stream_h: int = 1080
        self.last_px: tuple[int, int] | None = None

    def _call_req(self, iface: str, method: str, params: GLib.Variant, callback) -> None:
        res = self.bus.call_sync(
            PORTAL_BUS,
            PORTAL_PATH,
            iface,
            method,
            params,
            GLib.VariantType.new("(o)"),
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )
        req_path = res.unpack()[0]
        sub_id = [0]

        def _on_signal(_conn, _sender, _obj, _if, _sig, parameters):
            if sub_id[0]:
                self.bus.signal_unsubscribe(sub_id[0])
                sub_id[0] = 0
            code, results = parameters.unpack()
            callback(code, results)

        sub_id[0] = self.bus.signal_subscribe(
            PORTAL_BUS, IFACE_REQ, "Response", req_path, None, Gio.DBusSignalFlags.NONE, _on_signal
        )

    def start(self) -> None:
        tok = f"jr_{uuid.uuid4().hex[:8]}"
        stok = f"js_{uuid.uuid4().hex[:8]}"
        opts = {
            "handle_token": GLib.Variant("s", tok),
            "session_handle_token": GLib.Variant("s", stok),
        }
        self._call_req(IFACE_RD, "CreateSession", GLib.Variant("(a{sv})", (opts,)), self._on_created)

    def _on_created(self, code: int, results: dict[str, object]) -> None:
        if code != 0 or not results.get("session_handle"):
            _emit({"event": "error", "message": f"CreateSession denied/failed (code={code})"})
            self.loop.quit()
            return
        self.session_path = str(results["session_handle"])
        sc_opts: dict[str, GLib.Variant] = {
            "handle_token": GLib.Variant("s", f"jr_{uuid.uuid4().hex[:8]}"),
            "types": GLib.Variant("u", 1),       # Monitor
            "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", 1),  # Hidden (use native cursor)
            "persist_mode": GLib.Variant("u", 2),
        }
        restore = _load_token(self.token_path)
        if restore:
            sc_opts["restore_token"] = GLib.Variant("s", restore)
        self._call_req(
            IFACE_SC,
            "SelectSources",
            GLib.Variant("(oa{sv})", (self.session_path, sc_opts)),
            self._on_sources_selected,
        )

    def _on_sources_selected(self, code: int, _results: dict[str, object]) -> None:
        # Even if ScreenCast wasn't accepted, proceed to RemoteDesktop pointer selection
        if code != 0:
            _emit({"event": "info", "message": "ScreenCast skipped; using relative RemoteDesktop pointer."})
        rd_opts: dict[str, GLib.Variant] = {
            "handle_token": GLib.Variant("s", f"jr_{uuid.uuid4().hex[:8]}"),
            "types": GLib.Variant("u", 3),  # Keyboard | Pointer
            "persist_mode": GLib.Variant("u", 2),
        }
        self._call_req(
            IFACE_RD,
            "SelectDevices",
            GLib.Variant("(oa{sv})", (self.session_path, rd_opts)),
            self._on_devices_selected,
        )

    def _on_devices_selected(self, code: int, _results: dict[str, object]) -> None:
        if code != 0:
            _emit({"event": "error", "message": f"SelectDevices failed (code={code})"})
            self.loop.quit()
            return
        start_opts = {"handle_token": GLib.Variant("s", f"jr_{uuid.uuid4().hex[:8]}")}
        self._call_req(
            IFACE_RD,
            "Start",
            GLib.Variant("(osa{sv})", (self.session_path, "", start_opts)),
            self._on_started,
        )

    def _on_started(self, code: int, results: dict[str, object]) -> None:
        if code != 0:
            _emit({"event": "error", "message": f"GNOME authorization cancelled (code={code})"})
            self.loop.quit()
            return
        tok = str(results.get("restore_token") or "").strip()
        if tok:
            _save_token(self.token_path, tok)
        streams = results.get("streams") or []
        if isinstance(streams, list) and streams:
            try:
                node_id, props = streams[0]
                self.stream_id = int(node_id)
                if isinstance(props, dict) and "size" in props:
                    w, h = props["size"]
                    self.stream_w = max(320, int(w))
                    self.stream_h = max(240, int(h))
            except Exception:
                self.stream_id = None
        mode = f"Absolute {self.stream_w}x{self.stream_h}" if self.stream_id is not None else "Relative Pointer"
        _emit({"event": "ready", "message": f"Wayland GNOME RemoteDesktop active ({mode})"})
        threading.Thread(target=self._read_stdin, daemon=True).start()

    def _read_stdin(self) -> None:
        for line in sys.stdin:
            raw = line.strip()
            if not raw:
                continue
            try:
                cmd = json.loads(raw)
            except ValueError:
                continue
            op = cmd.get("op")
            if op == "quit":
                GLib.idle_add(self.loop.quit)
                return
            GLib.idle_add(self._handle_cmd, cmd)

    def _handle_cmd(self, cmd: dict[str, object]) -> bool:
        if not self.session_path:
            return False
        op = cmd.get("op")
        try:
            if op == "move":
                nx = max(0.0, min(1.0, float(cmd.get("nx", 0.5))))
                ny = max(0.0, min(1.0, float(cmd.get("ny", 0.5))))
                px = nx * float(self.stream_w)
                py = ny * float(self.stream_h)
                if self.stream_id is not None:
                    self.bus.call(
                        PORTAL_BUS,
                        PORTAL_PATH,
                        IFACE_RD,
                        "NotifyPointerMotionAbsolute",
                        GLib.Variant("(oa{sv}udd)", (self.session_path, {}, self.stream_id, px, py)),
                        None,
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                        None,
                    )
                else:
                    ix, iy = int(px), int(py)
                    if self.last_px is None:
                        self.last_px = (ix, iy)
                        return False
                    dx, dy = float(ix - self.last_px[0]), float(iy - self.last_px[1])
                    self.last_px = (ix, iy)
                    if abs(dx) >= 0.5 or abs(dy) >= 0.5:
                        self.bus.call(
                            PORTAL_BUS,
                            PORTAL_PATH,
                            IFACE_RD,
                            "NotifyPointerMotion",
                            GLib.Variant("(oa{sv}dd)", (self.session_path, {}, dx, dy)),
                            None,
                            Gio.DBusCallFlags.NONE,
                            -1,
                            None,
                            None,
                        )
            elif op == "btn":
                b = int(cmd.get("b", 272))
                p = 1 if cmd.get("p") else 0
                self.bus.call(
                    PORTAL_BUS,
                    PORTAL_PATH,
                    IFACE_RD,
                    "NotifyPointerButton",
                    GLib.Variant("(oa{sv}iu)", (self.session_path, {}, b, p)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    -1,
                    None,
                    None,
                )
            elif op == "scroll":
                s = int(cmd.get("s", 0))
                if s != 0:
                    self.bus.call(
                        PORTAL_BUS,
                        PORTAL_PATH,
                        IFACE_RD,
                        "NotifyPointerAxisDiscrete",
                        GLib.Variant("(oa{sv}ui)", (self.session_path, {}, 0, s)),
                        None,
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                        None,
                    )
        except Exception:
            pass
        return False


def main() -> int:
    token_file = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / ".config" / "jarvis_portal_token.json"
    bridge = _WaylandPortalBridge(token_file)
    bridge.start()
    bridge.loop.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
