"""Tests for JARVIS Mobile PWA Server, Hinglish/English Phone Agent, Confirmation Gates & ADB XML."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import websockets

from config.settings import JarvisSettings
from mobile.adb_controller import parse_uiautomator_xml
from mobile.phone_actions import match_confirmation_intent, parse_mobile_command
from mobile.server import JarvisMobileServer, PhoneAgentCoordinator


def _http_json(url: str, method: str = "GET", body: dict | None = None, token: str = "") -> tuple[int, dict]:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_mobile_multilingual_intent_parsing_and_confirm_flags():
    # WhatsApp Hinglish -> confirmation required
    wa = parse_mobile_command("Rahul ko whatsapp pr msg krdo ki Kal 10 baje milte hain")
    assert wa.handled and wa.plan is not None
    assert wa.plan.action_type == "whatsapp_send"
    assert wa.plan.target == "Rahul"
    assert "Kal 10 baje milte hain" in wa.plan.payload_text
    assert wa.plan.requires_confirmation is True

    # Instagram comment -> confirmation required
    ig_c = parse_mobile_command("Instagram reel pe comment kro Amazing work bro!")
    assert ig_c.handled and ig_c.plan is not None
    assert ig_c.plan.action_type == "instagram_comment"
    assert ig_c.plan.payload_text == "Amazing work bro!"
    assert ig_c.plan.requires_confirmation is True

    # Instagram post -> confirmation required
    ig_p = parse_mobile_command("Instagram pr post krdo Weekend coding vibes")
    assert ig_p.handled and ig_p.plan is not None
    assert ig_p.plan.action_type == "instagram_post"
    assert ig_p.plan.requires_confirmation is True

    # LinkedIn post & profile update -> confirmation required
    li_p = parse_mobile_command("LinkedIn pr post krdo Built JARVIS AI assistant")
    assert li_p.handled and li_p.plan is not None
    assert li_p.plan.action_type == "linkedin_post"
    assert li_p.plan.requires_confirmation is True

    li_prof = parse_mobile_command("LinkedIn profile update krni h headline AI Systems Engineer")
    assert li_prof.handled and li_prof.plan is not None
    assert li_prof.plan.action_type == "linkedin_profile_update"
    assert "AI Systems Engineer" in li_prof.plan.payload_text
    assert li_prof.plan.requires_confirmation is True

    # Navigation / launch -> immediate (no confirm prompt)
    op = parse_mobile_command("WhatsApp kholo")
    assert op.handled and op.execute_now is True and op.plan is not None
    assert op.plan.package_name == "com.whatsapp"
    assert op.plan.requires_confirmation is False

    scr = parse_mobile_command("scroll down")
    assert scr.handled and scr.execute_now is True


def test_hands_free_hinglish_voice_confirmation_and_cancellation():
    # Natural Hinglish & English affirmative confirmations
    for yes_phrase in (
        "yes bhejdo",
        "yes bhej do",
        "haa",
        "haan",
        "haan bhai kar do",
        "ok send it",
        "confirm post karo",
        "theek hai jaane do",
    ):
        assert match_confirmation_intent(yes_phrase) is True, f"Failed affirm: {yes_phrase}"

    # Natural Hinglish & English rejections
    for no_phrase in (
        "naa",
        "na",
        "nahi",
        "naa mat bhejo",
        "nahi rehne do",
        "cancel kar do",
        "don't send",
        "ruk jao",
    ):
        assert match_confirmation_intent(no_phrase) is False, f"Failed reject: {no_phrase}"

    # Unrelated or brand-new mobile command must return None (never mis-confirm)
    assert match_confirmation_intent("Anita ko whatsapp msg krdo Hi") is None
    assert match_confirmation_intent("open youtube") is None


def test_spoken_yes_bhejdo_executes_staged_action_without_button_tap(tmp_path: Path):
    settings = JarvisSettings(ai_provider="ollama", mobile_bridge_enabled=True)
    coordinator = PhoneAgentCoordinator(assistant=None, settings=settings)
    server = JarvisMobileServer(
        coordinator=coordinator,
        host="127.0.0.1",
        http_port=0,
        ws_port=0,
        pairing_path=tmp_path / "pair_voice.json",
    )
    http_port, ws_port = server.start()
    try:
        base_url = f"http://127.0.0.1:{http_port}"
        _, paired = _http_json(f"{base_url}/api/pair", method="POST", body={"pin": server.credentials.pin})
        token = paired["token"]

        async def _voice_flow():
            android_uri = f"ws://127.0.0.1:{ws_port}/ws/android?token={token}"
            async with websockets.connect(android_uri) as aws:
                await aws.send(
                    json.dumps(
                        {
                            "type": "register",
                            "device_id": "voice_dev",
                            "device_name": "OnePlus 12",
                            "android_version": "15",
                            "accessibility_enabled": True,
                        }
                    )
                )
                await asyncio.wait_for(aws.recv(), timeout=3.0)

                loop = asyncio.get_running_loop()
                # Step 1: Speak WhatsApp command -> stages preview + asks voice follow-up
                _, chat1 = await loop.run_in_executor(
                    None,
                    lambda: _http_json(
                        f"{base_url}/api/chat",
                        method="POST",
                        body={"text": "Rahul ko whatsapp pr msg krdo ki Kal milte hain"},
                        token=token,
                    ),
                )
                assert chat1["await_voice_confirm"] is True
                assert len(chat1["pending_actions"]) == 1

                # Step 2: Speak "yes bhejdo" without tapping Confirm button -> dispatches live!
                chat2_fut = loop.run_in_executor(
                    None,
                    lambda: _http_json(
                        f"{base_url}/api/chat",
                        method="POST",
                        body={"text": "yes bhejdo"},
                        token=token,
                    ),
                )
                plan_msg = json.loads(await asyncio.wait_for(aws.recv(), timeout=4.0))
                assert plan_msg["type"] == "execute_plan"
                await aws.send(
                    json.dumps(
                        {
                            "type": "execution_result",
                            "action_id": plan_msg["action_id"],
                            "ok": True,
                            "message": "Sent cleanly",
                        }
                    )
                )
                _, chat2 = await chat2_fut
                assert chat2["executed"] is True
                assert chat2["pending_actions"] == []

                # Step 3: Stage another action, then speak "naa rehne do" -> cancels without executing
                _, chat3 = await loop.run_in_executor(
                    None,
                    lambda: _http_json(
                        f"{base_url}/api/chat",
                        method="POST",
                        body={"text": "Instagram reel pe comment kro Nice!"},
                        token=token,
                    ),
                )
                assert chat3["await_voice_confirm"] is True
                _, chat4 = await loop.run_in_executor(
                    None,
                    lambda: _http_json(
                        f"{base_url}/api/chat",
                        method="POST",
                        body={"text": "naa rehne do"},
                        token=token,
                    ),
                )
                assert chat4["executed"] is False
                assert chat4["pending_actions"] == []
                assert "Cancelled" in chat4["reply"]

        asyncio.run(_voice_flow())
    finally:
        server.stop()


def test_uiautomator_xml_node_parsing():
    sample_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node text="" resource-id="com.whatsapp:id/entry" class="android.widget.EditText"
            content-desc="Message" clickable="true" focusable="true" scrollable="false"
            bounds="[120,1800][860,1920]" />
      <node text="" resource-id="com.whatsapp:id/send" class="android.widget.ImageButton"
            content-desc="Send" clickable="true" focusable="true" scrollable="false"
            bounds="[880,1800][1020,1920]" />
    </hierarchy>"""
    nodes = parse_uiautomator_xml(sample_xml)
    assert len(nodes) == 2
    assert nodes[0].editable is True and nodes[0].matches("Message")
    assert nodes[0].cx == 490 and nodes[0].cy == 1860
    assert nodes[1].clickable is True and nodes[1].matches("Send")
    assert nodes[1].cx == 950 and nodes[1].cy == 1860


def test_mobile_server_auth_pairing_confirm_gate_and_android_ws_roundtrip(tmp_path: Path):
    settings = JarvisSettings(ai_provider="ollama", mobile_bridge_enabled=True)
    coordinator = PhoneAgentCoordinator(assistant=None, settings=settings)
    server = JarvisMobileServer(
        coordinator=coordinator,
        host="127.0.0.1",
        http_port=0,
        ws_port=0,
        pairing_path=tmp_path / "pairing.json",
    )
    http_port, ws_port = server.start()
    try:
        base_url = f"http://127.0.0.1:{http_port}"

        # 1. Public health OK; protected endpoint requires auth
        code, health = _http_json(f"{base_url}/api/health")
        assert code == 200 and health["status"] == "ok"
        code_unauth, _ = _http_json(f"{base_url}/api/bootstrap")
        assert code_unauth == 401

        # 2. Pair using 6-digit PIN
        code_pair, paired = _http_json(
            f"{base_url}/api/pair",
            method="POST",
            body={"pin": server.credentials.pin},
        )
        assert code_pair == 200 and paired["ok"] is True
        token = paired["token"]

        # 3. Chat WhatsApp command stages Confirmation Card WITHOUT executing prematurely
        code_chat, chat_res = _http_json(
            f"{base_url}/api/chat",
            method="POST",
            body={"text": "Rahul ko whatsapp pr msg krdo ki Hello from test"},
            token=token,
        )
        assert code_chat == 200
        assert len(chat_res["pending_actions"]) == 1
        pending = chat_res["pending_actions"][0]
        assert pending["action_type"] == "whatsapp_send"
        assert pending["status"] == "pending"

        # 4. Run mock Android Companion Accessibility WebSocket + client WS to verify live confirm execution
        async def _run_roundtrip() -> tuple[dict, dict, dict]:
            client_uri = f"ws://127.0.0.1:{ws_port}/ws/client?token={token}"
            android_uri = f"ws://127.0.0.1:{ws_port}/ws/android?token={token}"

            async with websockets.connect(client_uri) as cws, websockets.connect(android_uri) as aws:
                # Consume initial bridge_status frame on client WS
                _init_frame = json.loads(await asyncio.wait_for(cws.recv(), timeout=3.0))

                # Register mock Android phone with Accessibility ON
                await aws.send(
                    json.dumps(
                        {
                            "type": "register",
                            "device_id": "pixel_test_1",
                            "device_name": "Pixel 8 Pro",
                            "android_version": "15",
                            "accessibility_enabled": True,
                            "battery_percent": 92,
                        }
                    )
                )
                reg_ack = json.loads(await asyncio.wait_for(aws.recv(), timeout=3.0))
                assert reg_ack["type"] == "registered"

                # Trigger HTTP POST /api/confirm with edited payload in worker thread
                loop = asyncio.get_running_loop()
                confirm_fut = loop.run_in_executor(
                    None,
                    lambda: _http_json(
                        f"{base_url}/api/confirm",
                        method="POST",
                        body={
                            "action_id": pending["action_id"],
                            "payload_text": "Edited WhatsApp text!",
                        },
                        token=token,
                    ),
                )

                # Android Accessibility WS receives execute_plan command with edited text
                plan_msg = json.loads(await asyncio.wait_for(aws.recv(), timeout=4.0))
                assert plan_msg["type"] == "execute_plan"
                input_steps = [s for s in plan_msg["plan"]["steps"] if s["op"] == "find_input"]
                assert any(s["params"].get("text") == "Edited WhatsApp text!" for s in input_steps)

                # Simulate Android executing all steps cleanly
                await aws.send(
                    json.dumps(
                        {
                            "type": "execution_result",
                            "action_id": plan_msg["action_id"],
                            "ok": True,
                            "message": "Sent WhatsApp message to Rahul",
                            "nodes": [{"text": "Sent", "clickable": False, "cx": 500, "cy": 900}],
                        }
                    )
                )

                status_code, confirm_res = await confirm_fut
                assert status_code == 200
                assert confirm_res["ok"] is True

                # Test Combat core toggle sync via API -> client WebSocket receives theme_change
                await loop.run_in_executor(
                    None,
                    lambda: _http_json(
                        f"{base_url}/api/theme",
                        method="POST",
                        body={"combat_core": True},
                        token=token,
                    ),
                )
                seen_theme = None
                for _ in range(8):
                    ev = json.loads(await asyncio.wait_for(cws.recv(), timeout=3.0))
                    if ev.get("type") == "theme_change":
                        seen_theme = ev
                        break
                assert seen_theme is not None and seen_theme["combat_core"] is True
                return reg_ack, plan_msg, confirm_res

        _reg, _plan, conf = asyncio.run(_run_roundtrip())
        assert conf["plan"]["status"] == "executed"
    finally:
        server.stop()


def test_mobile_webapp_and_android_companion_assets_exist():
    root = Path(__file__).resolve().parent.parent / "mobile"
    for rel in (
        "webapp/index.html",
        "webapp/styles.css",
        "webapp/app.js",
        "webapp/manifest.webmanifest",
        "webapp/sw.js",
        "webapp/icon.svg",
        "android_companion/settings.gradle.kts",
        "android_companion/build.gradle.kts",
        "android_companion/app/build.gradle.kts",
        "android_companion/app/src/main/AndroidManifest.xml",
        "android_companion/app/src/main/res/xml/jarvis_accessibility_config.xml",
        "android_companion/app/src/main/java/com/jarvis/mobile/JarvisAccessibilityService.kt",
        "android_companion/app/src/main/java/com/jarvis/mobile/JarvisBridgeClient.kt",
        "android_companion/app/src/main/java/com/jarvis/mobile/JarvisBootAndUnlockReceiver.kt",
        "android_companion/app/src/main/java/com/jarvis/mobile/JarvisFloatingLiveService.kt",
        "android_companion/app/src/main/java/com/jarvis/mobile/JarvisLocalEngine.kt",
        "android_companion/app/src/main/java/com/jarvis/mobile/JarvisWakeService.kt",
        "android_companion/app/src/main/java/com/jarvis/mobile/MainActivity.kt",
    ):
        assert (root / rel).is_file(), f"Missing mobile asset: {rel}"


def test_compiled_android_apk_served_cleanly_over_authenticated_http(tmp_path: Path):
    apk = (
        Path(__file__).resolve().parent.parent
        / "mobile"
        / "android_companion"
        / "app"
        / "build"
        / "outputs"
        / "apk"
        / "debug"
        / "app-debug.apk"
    )
    assert apk.is_file(), "Compiled debug APK missing"

    settings = JarvisSettings(ai_provider="ollama", mobile_bridge_enabled=True)
    coordinator = PhoneAgentCoordinator(assistant=None, settings=settings)
    server = JarvisMobileServer(
        coordinator=coordinator,
        host="127.0.0.1",
        http_port=0,
        ws_port=0,
        pairing_path=tmp_path / "pair_apk.json",
    )
    http_port, _ = server.start()
    try:
        unauth_code, _ = _http_json(f"http://127.0.0.1:{http_port}/download/jarvis-phone-agent.apk")
        assert unauth_code == 401

        code_boot, boot = _http_json(
            f"http://127.0.0.1:{http_port}/api/bootstrap",
            token=server.credentials.token,
        )
        assert code_boot == 200 and boot["apk_ready"] is True

        dl_url = f"http://127.0.0.1:{http_port}/download/jarvis-phone-agent.apk?token={server.credentials.token}"
        with urllib.request.urlopen(dl_url, timeout=5.0) as resp:
            assert resp.status == 200
            head = resp.read(4)
            assert head == b"PK\x03\x04"

        tts_url = f"http://127.0.0.1:{http_port}/api/tts?text=Good+morning+sir.&token={server.credentials.token}"
        with urllib.request.urlopen(tts_url, timeout=15.0) as resp:
            assert resp.status == 200
            wav_data = resp.read()
            assert wav_data[:4] == b"RIFF" and len(wav_data) > 4000
    finally:
        server.stop()


def test_capcut_routing_and_video_studio_end_to_end(tmp_path: Path):
    import av
    import cv2
    import numpy as np

    r_open = parse_mobile_command("CapCut kholo")
    assert r_open.handled and r_open.plan is not None and r_open.plan.package_name == "com.lemon.lvoverseas"
    r_split = parse_mobile_command("CapCut split")
    assert r_split.handled and r_split.plan is not None and r_split.plan.steps[0].params["queries"] == ["Split"]
    r_cap = parse_mobile_command("CapCut auto captions")
    assert r_cap.handled and r_cap.plan is not None and r_cap.plan.steps[0].params["queries"] == ["Auto captions"]

    def _make_mp4(path: Path, width: int, height: int, frames: int, swap_at: int | None = None) -> None:
        with av.open(str(path), mode="w") as container:
            stream = container.add_stream("mpeg4", rate=24)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "yuv420p"
            for idx in range(frames):
                img = np.zeros((height, width, 3), dtype=np.uint8)
                if swap_at is not None and idx >= swap_at:
                    img[:, :] = (30, 140, 235)
                    cv2.circle(img, (width // 2, height // 2), 60, (255, 255, 255), -1)
                else:
                    img[:, :] = (190, 60, 25)
                    cv2.rectangle(img, (20, 20), (width - 20, height - 20), (40, 220, 180), 4)
                vf = av.VideoFrame.from_ndarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), format="rgb24")
                for pkt in stream.encode(vf):
                    container.mux(pkt)
            for pkt in stream.encode():
                container.mux(pkt)

    ref_clip = tmp_path / "ref_portrait.mp4"
    tgt_clip = tmp_path / "raw_landscape.mp4"
    _make_mp4(ref_clip, 360, 640, frames=36, swap_at=18)
    _make_mp4(tgt_clip, 640, 360, frames=36, swap_at=None)

    settings = JarvisSettings(ai_provider="ollama", mobile_bridge_enabled=True)
    coordinator = PhoneAgentCoordinator(assistant=None, settings=settings)
    server = JarvisMobileServer(
        coordinator=coordinator,
        host="127.0.0.1",
        http_port=0,
        ws_port=0,
        pairing_path=tmp_path / "pair_studio.json",
    )
    http_port, _ = server.start()
    try:
        base_url = f"http://127.0.0.1:{http_port}"
        tok = server.credentials.token

        # Unauthorized video upload blocked
        unauth_req = urllib.request.Request(
            f"{base_url}/api/video/upload?role=ref&filename=ref.mp4",
            data=ref_clip.read_bytes(),
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(unauth_req, timeout=5.0)
        assert exc_info.value.code == 401

        # Upload Reference + Target
        for role, p in (("ref", ref_clip), ("target", tgt_clip)):
            req = urllib.request.Request(
                f"{base_url}/api/video/upload?role={role}&filename={p.name}",
                data=p.read_bytes(),
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "video/mp4"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                up = json.loads(resp.read().decode("utf-8"))
                assert up["ok"] is True
                if role == "ref":
                    assert len(up["blueprint"]["segment_durations_s"]) >= 2

        code, rendered = _http_json(
            f"{base_url}/api/video/match_edit",
            method="POST",
            body={"use_reference_audio": False},
            token=tok,
        )
        assert code == 200 and rendered["ok"] is True
        assert rendered["render"]["width"] == 720 and rendered["render"]["height"] == 1280
        dl_url = f"{base_url}{rendered['download_url']}&token={tok}"
        with urllib.request.urlopen(dl_url, timeout=15.0) as resp:
            assert resp.status == 200
            mp4_bytes = resp.read()
            assert b"ftyp" in mp4_bytes[:32]
    finally:
        server.stop()


def test_hinglish_live_voice_continuity_app_open_typing_and_no_apps_tab():
    # Hinglish + wake-prefixed open commands must work reliably
    r_wa = parse_mobile_command("Hey Jarvis WhatsApp open kar do")
    assert r_wa.handled and r_wa.plan is not None
    assert r_wa.plan.action_type == "open_app" and r_wa.plan.package_name == "com.whatsapp"

    r_cc = parse_mobile_command("Jarvis CapCut kholo")
    assert r_cc.handled and r_cc.plan is not None
    assert r_cc.plan.package_name == "com.lemon.lvoverseas"

    # Step-by-step live typing, sending & timeline swipes over active app
    r_type = parse_mobile_command("Kal milte hain type karo")
    assert r_type.handled and r_type.plan is not None
    assert r_type.plan.steps[0].op == "find_input"
    assert r_type.plan.steps[0].params.get("fallback_any_editable") is True
    assert r_type.plan.steps[0].params["text"] == "Kal milte hain"

    r_type2 = parse_mobile_command("type Good morning everyone")
    assert r_type2.handled and r_type2.plan is not None
    assert r_type2.plan.steps[0].params["text"] == "Good morning everyone"

    r_send = parse_mobile_command("Send karo")
    assert r_send.handled and r_send.plan is not None
    assert r_send.plan.steps[0].params["queries"] == ["Send"]

    r_left = parse_mobile_command("Scroll left")
    assert r_left.handled and r_left.plan is not None
    assert r_left.plan.steps[0].params["direction"] == "left"

    # WhatsApp live chat opening in front of user (non-confirming)
    wa_chat = parse_mobile_command("WhatsApp par Rahul ki chat kholo")
    assert wa_chat.handled and wa_chat.plan is not None
    assert wa_chat.plan.action_type == "whatsapp_open_chat"
    assert wa_chat.plan.target == "Rahul"
    assert wa_chat.plan.requires_confirmation is False
    assert any("Ask Meta AI or Search" in (s.params.get("queries") or []) for s in wa_chat.plan.steps)

    wa_chat2 = parse_mobile_command("Open Mom's chat on WhatsApp")
    assert wa_chat2.handled and wa_chat2.plan is not None
    assert wa_chat2.plan.action_type == "whatsapp_open_chat"
    assert wa_chat2.plan.target == "Mom"

    # Verify APPS tab removed & prominent Gemini-Live dock + Screen Share + Single-then-Plus Studio controls
    html = (Path(__file__).resolve().parent.parent / "mobile" / "webapp" / "index.html").read_text(encoding="utf-8")
    assert 'id="tab-apps"' not in html
    assert 'data-tab="apps"' not in html
    assert 'id="live-dock-btn"' in html
    assert 'id="bubble-btn"' in html
    assert 'id="screen-share-btn"' in html
    assert 'id="target-video-input" type="file" accept="video/*" class="hidden-file"' in html
    assert 'id="target-add-input" type="file" accept="video/*" class="hidden-file"' in html
    assert 'id="queued-clips-list"' in html


def test_multi_clip_ranking_crop_export_and_screen_share_analyze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import av
    import cv2
    import numpy as np
    from mobile.video_studio import render_matched_edit_multi

    # Exercise deterministic local screen-tree & CapCut choreographer paths without live external HTTP dependency
    monkeypatch.setattr("mobile.server.has_gemini_api_key", lambda: False)

    def _make_varied_clip(path: Path, sharp: bool, motion: bool, frames: int = 24) -> None:
        with av.open(str(path), mode="w") as container:
            stream = container.add_stream("mpeg4", rate=24)
            stream.cctx.width = 480
            stream.cctx.height = 360
            stream.cctx.pix_fmt = "yuv420p"
            for idx in range(frames):
                img = np.full((360, 480, 3), 120, dtype=np.uint8)
                cx = 120 + (idx * 10 if motion else 0)
                if sharp:
                    cv2.rectangle(img, (cx % 320, 60), ((cx % 320) + 120, 280), (40, 230, 190), -1)
                    cv2.putText(img, f"F{idx}", (40, 310), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (255, 255, 255), 3)
                else:
                    img[:] = (35, 35, 40)
                vf = av.VideoFrame.from_ndarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), format="rgb24")
                for pkt in stream.encode(vf):
                    container.mux(pkt)
            for pkt in stream.encode():
                container.mux(pkt)

    clips = [
        tmp_path / "c1_dark_flat.mp4",
        tmp_path / "c2_sharp_action.mp4",
        tmp_path / "c3_sharp_static.mp4",
        tmp_path / "c4_sharp_motion2.mp4",
        tmp_path / "c5_flat2.mp4",
    ]
    _make_varied_clip(clips[0], sharp=False, motion=False)
    _make_varied_clip(clips[1], sharp=True, motion=True)
    _make_varied_clip(clips[2], sharp=True, motion=False)
    _make_varied_clip(clips[3], sharp=True, motion=True)
    _make_varied_clip(clips[4], sharp=False, motion=False)

    out_montage = tmp_path / "multi_edit.mp4"
    res = render_matched_edit_multi(clips, None, out_montage, export_best_clips=True)
    assert res["ok"] is True
    assert res["clips_evaluated"] == 5
    assert len(res["rankings"]) == 5
    assert out_montage.is_file()
    # Dynamic sharp clips must outrank dark static clips!
    assert res["rankings"][0]["score"] > res["rankings"][-1]["score"]
    assert res["rankings"][0]["file"] in ("c2_sharp_action.mp4", "c4_sharp_motion2.mp4")
    # Every ranked clip gets its own individual cropped MP4 for manual editing
    assert (tmp_path / res["rankings"][0]["cropped_file"]).is_file()

    # Screen Share /api/screen/analyze endpoint check
    settings = JarvisSettings(ai_provider="ollama", mobile_bridge_enabled=True)
    coordinator = PhoneAgentCoordinator(assistant=None, settings=settings)
    server = JarvisMobileServer(
        coordinator=coordinator,
        host="127.0.0.1",
        http_port=0,
        ws_port=0,
        pairing_path=tmp_path / "pair_share.json",
    )
    http_port, _ = server.start()
    try:
        base_url = f"http://127.0.0.1:{http_port}"
        unauth_c, _ = _http_json(f"{base_url}/api/screen/analyze", method="POST", body={"question": "next?"})
        assert unauth_c == 401

        code, share_res = _http_json(
            f"{base_url}/api/screen/analyze",
            method="POST",
            body={
                "question": "Aage kya karu?",
                "active_app": "com.lemon.lvoverseas",
                "nodes": [{"label": "Split"}, {"label": "Auto captions"}, {"label": "Export"}],
            },
            token=server.credentials.token,
        )
        assert code == 200 and share_res["ok"] is True
        assert "Split" in share_res["suggestion"]
        assert share_res["next_command"] == "tap Split"

        # Autonomous live agent /api/agent/next_step for CapCut step-by-step live editing
        unauth_ag, _ = _http_json(f"{base_url}/api/agent/next_step", method="POST", body={"goal": "edit"})
        assert unauth_ag == 401

        c_ag0, ag0 = _http_json(
            f"{base_url}/api/agent/next_step",
            method="POST",
            body={"goal": "Mere samne CapCut khol ke video edit karo", "step_index": 0, "active_app": "com.jarvis.mobile", "nodes": []},
            token=server.credentials.token,
        )
        assert c_ag0 == 200 and ag0["op"] == "launch_app" and ag0["app"] == "CapCut"

        c_ag1, ag1 = _http_json(
            f"{base_url}/api/agent/next_step",
            method="POST",
            body={"goal": "Edit in CapCut", "step_index": 1, "active_app": "com.lemon.lvoverseas", "nodes": [{"label": "New project"}]},
            token=server.credentials.token,
        )
        assert c_ag1 == 200 and ag1["op"] == "tap_label" and ag1["target"] == "New project"

        # CapCut splash screen must wait instead of exiting prematurely
        c_spl, ag_spl = _http_json(
            f"{base_url}/api/agent/next_step",
            method="POST",
            body={"goal": "CapCut open karke samne edit karo", "step_index": 0, "active_app": "com.lemon.lvoverseas", "nodes": []},
            token=server.credentials.token,
        )
        assert c_spl == 200 and ag_spl["op"] == "wait_ms" and ag_spl["ms"] >= 1000

        # CapCut landing on Templates tab must switch to Edit tab cleanly
        c_tab, ag_tab = _http_json(
            f"{base_url}/api/agent/next_step",
            method="POST",
            body={"goal": "CapCut open karke samne edit karo", "step_index": 1, "active_app": "com.lemon.lvoverseas", "nodes": [{"label": "Templates"}, {"label": "Edit"}, {"label": "AI"}]},
            token=server.credentials.token,
        )
        assert c_tab == 200 and ag_tab["op"] == "tap_label" and ag_tab["target"] == "Edit"
    finally:
        server.stop()

    # Camera pic click & screenshot mobile commands
    r_cam = parse_mobile_command("Camera open karke pic click karo")
    assert r_cam.handled and r_cam.plan is not None and r_cam.plan.action_type == "click_photo"
    assert [s.op for s in r_cam.plan.steps] == ["deep_link", "wait_ms", "tap_shutter"]

    r_ss = parse_mobile_command("Screenshot lo")
    assert r_ss.handled and r_ss.plan is not None and r_ss.plan.steps[0].params["name"] == "screenshot"

    html = (Path(__file__).resolve().parent.parent / "mobile" / "webapp" / "index.html").read_text(encoding="utf-8")
    assert 'id="cc-live-edit-btn"' in html
    assert 'id="pwa-install-btn"' in html
    assert '<a id="apk-download-btn"' not in html
    # Relative asset URLs required so file:///android_asset/webapp/index.html loads CSS & JS cleanly on real devices
    assert 'href="styles.css"' in html and 'src="app.js"' in html
    assert 'href="/styles.css"' not in html and 'src="/app.js"' not in html

    # Word-boundary package matching prevents casual words ("exit", "water", "night", "kaise open") hijacking chat
    from mobile.phone_actions import resolve_app_package
    assert resolve_app_package("exit")[1] == "exit"
    assert resolve_app_package("water")[1] == "water"
    assert resolve_app_package("night")[1] == "night"
    assert not parse_mobile_command("kaise").handled
    assert not parse_mobile_command("kaise ho").handled
    assert not parse_mobile_command("kaise open").handled

    app_js = (Path(__file__).resolve().parent.parent / "mobile" / "webapp" / "app.js").read_text(encoding="utf-8")
    assert "window.__jarvisBargeIn" in app_js
    assert "startDirectVoiceEngine" in app_js
    assert "/api/voice_chat" in app_js
    assert "captureActiveScreenIfAny" in app_js

    # Extended CapCut timeline editing commands work in Hinglish & English
    for phrase, expected_target in (
        ("pehla video select karo", None),
        ("text add karo", "Text"),
        ("effect lagao", "Effects"),
        ("speed badhao", "Speed"),
        ("overlay lagao", "Overlay"),
        ("crop karo", "Edit"),
    ):
        r = parse_mobile_command(phrase)
        assert r.handled and r.plan is not None
        if expected_target:
            assert r.plan.target == expected_target


def test_mobile_direct_voice_chat_tls_https_and_remote_screen_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify /api/voice_chat direct audio, HTTPS/WSS TLS cert mirror, and WS remote screen capture."""
    import base64
    import io
    import ssl
    import wave

    from config.settings import JarvisSettings
    from core.ai_manager import AudioTurnResult
    from core.assistant import JarvisAssistant
    from core.hardware import HardwareProfile

    monkeypatch.setenv("GEMINI_API_KEY", "test-key-mobile")
    settings = JarvisSettings(ai_provider="gemini", mobile_bridge_enabled=True)
    hw = HardwareProfile(
        os_name="Ubuntu",
        kernel="7.0",
        architecture="x86_64",
        hostname="box",
        cpu_model="i5",
        cpu_cores_physical=4,
        cpu_cores_logical=4,
        ram_total_gb=16.0,
        gpu_name="None",
        has_cuda=False,
        compute_mode="CPU Mode",
        has_battery=False,
        battery_note="AC",
        display_session="WAYLAND",
        screen_resolution="1920x1080",
        cameras=[],
        audio_inputs=[],
        audio_outputs=[],
        ollama_installed=False,
        ollama_running=False,
        ollama_models=[],
    )
    asst = JarvisAssistant(settings, hw)
    coord = PhoneAgentCoordinator(asst, settings)

    monkeypatch.setattr(
        asst.ai_manager,
        "generate_from_audio",
        lambda audio_bytes, mime_type="audio/wav", **kwargs: AudioTurnResult(
            transcript="CapCut open karo",
            intent="command",
            reply="",
            provider="gemini",
            model="gemini-3.1-flash-lite",
            latency_ms=42,
        )
        if b"CMD_CAPCUT" in audio_bytes
        else AudioTurnResult(
            transcript="kaise ho yaar",
            intent="chat",
            reply="Sab badhiya bhai! Tu suna?",
            provider="gemini",
            model="gemini-3.1-flash-lite",
            latency_ms=38,
        ),
    )

    server = JarvisMobileServer(coord, host="127.0.0.1", http_port=8965, pairing_path=tmp_path / "pair_tls.json", enable_tls=True)
    http_port, ws_port = server.start()
    try:
        assert server.https_port > 0 and server.wss_port > 0
        tls_ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(f"https://127.0.0.1:{server.https_port}/api/health", timeout=5.0, context=tls_ctx) as r:
            assert r.status == 200 and json.loads(r.read().decode())["status"] == "ok"

        tok = server.credentials.token
        # Direct chat audio -> instant reply without STT roundtrip
        code, v_chat = _http_json(
            f"http://127.0.0.1:{http_port}/api/voice_chat",
            method="POST",
            body={"audio_b64": base64.b64encode(b"CHAT_HELLO").decode(), "mime_type": "audio/webm"},
            token=tok,
        )
        assert code == 200 and v_chat["transcript"] == "kaise ho yaar" and "Sab badhiya" in v_chat["reply"]

        # Direct command audio -> automatically launches CapCut mobile plan!
        code2, v_cmd = _http_json(
            f"http://127.0.0.1:{http_port}/api/voice_chat",
            method="POST",
            body={"audio_b64": base64.b64encode(b"CMD_CAPCUT").decode(), "mime_type": "audio/webm"},
            token=tok,
        )
        assert code2 == 200 and v_cmd["transcript"] == "CapCut open karo" and "Capcut" in v_cmd["reply"] or "CapCut" in v_cmd["reply"]
    finally:
        server.stop()

    # Verify new Android native Direct-Audio AEC & MediaProjection Screen Share services and CapCut goal tool
    android_root = Path(__file__).resolve().parent.parent / "mobile" / "android_companion" / "app" / "src" / "main"
    assert (android_root / "java" / "com" / "jarvis" / "mobile" / "JarvisAudioVoiceEngine.kt").is_file()
    assert (android_root / "java" / "com" / "jarvis" / "mobile" / "JarvisScreenProjectionService.kt").is_file()
    manifest_txt = (android_root / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert "FOREGROUND_SERVICE_MEDIA_PROJECTION" in manifest_txt
    assert "JarvisScreenProjectionService" in manifest_txt

    from mobile.phone_actions import MobileActionPlan, build_mobile_tools
    sink: list[MobileActionPlan] = []
    tools = {t.name: t for t in build_mobile_tools(sink)}
    assert "phone_run_goal_tool" in tools
    tools["phone_run_goal_tool"].invoke({"goal": "CapCut me text add karo"})
    assert sink and sink[0].action_type == "run_goal"

    from automation.system_control import capture_screen_jpeg_b64
    res_b64 = capture_screen_jpeg_b64(max_edge=480)
    assert isinstance(res_b64, str)
