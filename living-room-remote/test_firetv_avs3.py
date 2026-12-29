"""Offline unit tests for Fire TV direct control, UC integration, and AVS-3 dock IR."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import firetv_direct
import server
import uc_firetv_integration


class _MockFireTVHandler(BaseHTTPRequestHandler):
    requests_log = []
    valid_token = "tok-firetv-secret-123"
    pin_expected = "4321"
    fail_rest = False
    status_override = None

    def log_message(self, _fmt, *_args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b""
        body = json.loads(raw.decode("utf-8")) if raw else None
        self.__class__.requests_log.append({
            "path": self.path,
            "headers": dict(self.headers),
            "body": body,
        })
        if self.__class__.fail_rest:
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/apps/FireTVRemote":
            self.send_response(201)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/v1/FireTV/pin/display":
            ok = self.headers.get("X-Api-Key") == firetv_direct.API_KEY
            self.send_response(200 if ok else 403)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/v1/FireTV/pin/verify":
            if isinstance(body, dict) and body.get("pin") == self.__class__.pin_expected:
                payload = json.dumps({"description": self.__class__.valid_token}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            else:
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()
            return
        if self.headers.get("X-Client-Token") != self.__class__.valid_token:
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        code = self.__class__.status_override or 200
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()


class _MockAdbServer:
    """Minimal loopback ADB TCP server verifying auth + persistent multi-command reuse."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen(4)
        self.connections = 0
        self.commands = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connections += 1
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket):
        conn.settimeout(2.0)
        try:
            cmd, _a0, _a1, _data = firetv_direct._adb_recv(conn)
            if cmd != firetv_direct._ADB_CNXN:
                return
            # Challenge with 20-byte token
            conn.sendall(firetv_direct._adb_pack(firetv_direct._ADB_AUTH, firetv_direct._ADB_AUTH_TOKEN, 0, b"01234567890123456789"))
            cmd, arg0, _a1, data = firetv_direct._adb_recv(conn)
            if cmd != firetv_direct._ADB_AUTH or arg0 != firetv_direct._ADB_AUTH_SIGNATURE or len(data) != 256:
                return
            conn.sendall(firetv_direct._adb_pack(firetv_direct._ADB_CNXN, firetv_direct._ADB_VERSION, firetv_direct._ADB_MAXDATA, b"device::\x00"))
            while not self._stop.is_set():
                try:
                    cmd, lid, _a1, payload = firetv_direct._adb_recv(conn)
                except Exception:
                    break
                if cmd == firetv_direct._ADB_OPEN:
                    self.commands.append(payload.rstrip(b"\x00").decode("utf-8"))
                    rid = lid + 100
                    conn.sendall(firetv_direct._adb_pack(firetv_direct._ADB_OKAY, rid, lid, b""))
                    conn.sendall(firetv_direct._adb_pack(firetv_direct._ADB_CLSE, rid, lid, b""))
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def close(self):
        self._stop.set()
        try:
            self.sock.close()
        except Exception:
            pass


class FireTVAndAVS3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data_dir = os.environ.get("DATA_DIR")
        os.environ["DATA_DIR"] = self.tmp.name
        firetv_direct.get_controller().close()
        _MockFireTVHandler.requests_log = []
        _MockFireTVHandler.fail_rest = False
        _MockFireTVHandler.status_override = None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockFireTVHandler)
        self.http_port = self.httpd.server_address[1]
        self.http_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.http_thread.start()

    def tearDown(self):
        firetv_direct.get_controller().close()
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.old_data_dir is None:
            os.environ.pop("DATA_DIR", None)
        else:
            os.environ["DATA_DIR"] = self.old_data_dir
        self.tmp.cleanup()

    def test_rest_pairing_token_persistence_and_commands(self):
        ctrl = firetv_direct.get_controller()
        cfg = firetv_direct.load_config()
        cfg["host"] = "127.0.0.1"
        cfg["port"] = self.http_port
        cfg["wake_port"] = self.http_port
        firetv_direct.save_config(cfg)

        st0 = ctrl.status()
        self.assertTrue(st0["configured"])
        self.assertFalse(st0["paired"])
        self.assertNotIn("127.0.0.1", json.dumps(st0))

        start_res = ctrl.pair_start(friendly_name="Living Room Remote", wake=True)
        self.assertTrue(start_res["ok"])
        paths = [r["path"] for r in _MockFireTVHandler.requests_log]
        self.assertEqual(paths, ["/apps/FireTVRemote", "/v1/FireTV/pin/display"])

        bad_pin = ctrl.pair_confirm("0000")
        self.assertFalse(bad_pin["ok"])

        good_pin = ctrl.pair_confirm("4321")
        self.assertTrue(good_pin["ok"])
        self.assertTrue(good_pin["paired"])
        self.assertNotIn(_MockFireTVHandler.valid_token, json.dumps(good_pin))

        cfg_file = Path(self.tmp.name) / "firetv.json"
        self.assertEqual(cfg_file.stat().st_mode & 0o777, 0o600)
        saved = json.loads(cfg_file.read_text())
        self.assertEqual(saved["token"], _MockFireTVHandler.valid_token)

        _MockFireTVHandler.requests_log.clear()
        for label, expected_path, expected_body in [
            ("Up", "/v1/FireTV?action=dpad_up", {"keyActionType": "keyDownUp"}),
            ("OK", "/v1/FireTV?action=select", {"keyActionType": "keyDownUp"}),
            ("Back", "/v1/FireTV?action=back", {"keyActionType": "keyDownUp"}),
            ("Home", "/v1/FireTV?action=home", {"keyActionType": "keyDownUp"}),
            ("Menu", "/v1/FireTV?action=menu", {"keyActionType": "keyDownUp"}),
            ("Play/Pause", "/v1/media?action=play", None),
            ("Rewind", "/v1/media?action=scan", {"direction": "back", "keyAction": {"keyActionType": "keyDownUp"}}),
            ("Fast Forward", "/v1/media?action=scan", {"direction": "forward", "keyAction": {"keyActionType": "keyDownUp"}}),
            ("Sleep", "/v1/FireTV?action=sleep", {"keyActionType": "keyDownUp"}),
        ]:
            res = ctrl.send_key(label)
            self.assertTrue(res["ok"], f"Failed for {label}: {res}")
            self.assertEqual(res["path"], "firetv-rest")
            last = _MockFireTVHandler.requests_log[-1]
            self.assertEqual(last["path"], expected_path)
            self.assertEqual(last["body"], expected_body)
            self.assertEqual(last["headers"].get("X-Client-Token"), _MockFireTVHandler.valid_token)

        # Older Fire TV devices can return HTTP 500 on valid nav commands
        _MockFireTVHandler.status_override = 500
        self.assertTrue(ctrl.send_key("Down")["ok"])

    def test_persistent_adb_fallback_reuses_single_connection(self):
        adb_srv = _MockAdbServer()
        try:
            ctrl = firetv_direct.get_controller()
            firetv_direct.save_config({
                "host": "127.0.0.1",
                "port": self.http_port,
                "wake_port": self.http_port,
                "adb_port": adb_srv.port,
                "token": _MockFireTVHandler.valid_token,
                "mode": "auto",
            })
            _MockFireTVHandler.fail_rest = True

            r1 = ctrl.send_key("Up")
            r2 = ctrl.send_key("Select")
            r3 = ctrl.send_key("Home")
            self.assertTrue(r1["ok"] and r2["ok"] and r3["ok"])
            self.assertEqual(r1["path"], "firetv-adb")
            self.assertEqual(r2["path"], "firetv-adb")
            self.assertEqual(adb_srv.connections, 1)
            self.assertEqual(adb_srv.commands, [
                "shell:input keyevent 19",
                "shell:input keyevent 23",
                "shell:input keyevent 3",
            ])
            key_file = Path(self.tmp.name) / "firetv-adb.pem"
            self.assertTrue(key_file.exists())
            self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)
        finally:
            adb_srv.close()

    def test_uc_firetv_websocket_integration(self):
        import websockets

        seen = []

        def fake_runner(cmd):
            seen.append(cmd)
            return {"ok": True, "path": "firetv-rest", "command": cmd}

        async def run_ws_flow():
            uc_srv = uc_firetv_integration.UCFireTVServer(port=0, command_runner=fake_runner)
            async with websockets.serve(uc_srv._ws_handler, "127.0.0.1", 0) as ws_server:
                port = ws_server.sockets[0].getsockname()[1]
                async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                    auth = json.loads(await ws.recv())
                    self.assertEqual(auth["msg"], "authentication")
                    self.assertEqual(auth["code"], 200)

                    await ws.send(json.dumps({"kind": "req", "id": 1, "msg": "get_driver_metadata"}))
                    meta = json.loads(await ws.recv())
                    self.assertEqual(meta["msg"], "driver_metadata")
                    self.assertEqual(meta["msg_data"]["driver_id"], uc_firetv_integration.DRIVER_ID)

                    await ws.send(json.dumps({"kind": "req", "id": 2, "msg": "setup_driver", "msg_data": {"setup_data": {}}}))
                    ack = json.loads(await ws.recv())
                    done = json.loads(await ws.recv())
                    self.assertEqual(ack["code"], 200)
                    self.assertEqual(done["msg"], "driver_setup_change")
                    self.assertEqual(done["msg_data"]["state"], "OK")

                    await ws.send(json.dumps({"kind": "req", "id": 3, "msg": "get_available_entities"}))
                    ents = json.loads(await ws.recv())
                    available = ents["msg_data"]["available_entities"]
                    self.assertEqual(len(available), 1)
                    self.assertEqual(available[0]["entity_id"], uc_firetv_integration.ENTITY_ID)
                    self.assertGreaterEqual(len(available[0]["options"]["button_mapping"]), 12)

                    await ws.send(json.dumps({
                        "kind": "req",
                        "id": 4,
                        "msg": "entity_command",
                        "msg_data": {
                            "entity_id": uc_firetv_integration.ENTITY_ID,
                            "cmd_id": "remote.send_cmd",
                            "params": {"command": "DPAD_UP"},
                        },
                    }))
                    cmd_resp = json.loads(await ws.recv())
                    self.assertEqual(cmd_resp["code"], 200)

                    await ws.send(json.dumps({
                        "kind": "req",
                        "id": 5,
                        "msg": "entity_command",
                        "msg_data": {"entity_id": uc_firetv_integration.ENTITY_ID, "cmd_id": "remote.on"},
                    }))
                    on_resp = json.loads(await ws.recv())
                    self.assertEqual(on_resp["code"], 200)

                    await ws.send(json.dumps({
                        "kind": "req",
                        "id": 6,
                        "msg": "entity_command",
                        "msg_data": {"entity_id": "unknown", "cmd_id": "remote.on"},
                    }))
                    bad_resp = json.loads(await ws.recv())
                    self.assertEqual(bad_resp["code"], 404)

        asyncio.run(run_ws_flow())
        self.assertEqual(seen, ["dpad_up", "power_on"])

    def test_amazon_stick_direct_routing_when_asleep_and_denon_volume(self):
        self.assertEqual(server.asleep_device("Amazon Stick"), "firetv")
        sent = []
        with mock.patch.object(server, "send_firetv_command", side_effect=lambda c: (sent.append(c), {"ok": True, "path": "firetv-rest", "command": c})[1]), \
             mock.patch.object(server, "denon_volume", return_value={"ok": True, "path": "denon"}) as mock_vol:
            for label, expected in [
                ("Up", "dpad_up"),
                ("OK", "select"),
                ("Back", "back"),
                ("Home", "home"),
                ("Menu", "menu"),
                ("Play/Pause", "play_pause"),
                ("Rewind", "rewind"),
                ("Fast Forward", "fast_forward"),
            ]:
                r_direct = server.try_direct_label("act-fire", "Amazon Stick", label)
                self.assertTrue(r_direct["ok"])
                r_asleep = server.send_asleep_label("act-fire", "Amazon Stick", label)
                self.assertTrue(r_asleep["ok"])
                self.assertEqual(sent[-1], expected)

            vol_res = server.send_asleep_label("act-fire", "Amazon Stick", "Volume +")
            self.assertEqual(vol_res["path"], "denon")
            mock_vol.assert_called_once_with("VOLUME_UP")

    def test_avs3_pronto_codes_and_dock_dispatch(self):
        import websockets

        for key in ("HDMI_1", "HDMI_2", "HDMI_3"):
            pronto = server.AVS3_IR_PRONTO[key]
            self.assertTrue(pronto.startswith("0000 006D 0096 0000 "))
            self.assertEqual(len(pronto.split()), 304)
        self.assertEqual(server.normalize_avs3_input("HDMI 1"), "HDMI_1")
        self.assertEqual(server.normalize_avs3_input("input2"), "HDMI_2")
        self.assertEqual(server.normalize_avs3_input("3"), "HDMI_3")
        self.assertEqual(server.normalize_avs3_input("HDMI 9"), "")

        received_ir = []

        async def dock_handler(ws):
            await ws.send(json.dumps({"type": "auth_required"}))
            auth = json.loads(await ws.recv())
            if auth.get("token") != "dock-secret":
                await ws.send(json.dumps({"type": "authentication", "code": 401}))
                return
            await ws.send(json.dumps({"type": "authentication", "code": 200}))
            req = json.loads(await ws.recv())
            received_ir.append(req)
            await ws.send(json.dumps({"type": "dock", "id": req.get("id"), "code": 200}))

        dock_port_holder = []
        stop_ev = threading.Event()

        def run_dock():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            async def _serve():
                async with websockets.serve(dock_handler, "127.0.0.1", 0) as ws_srv:
                    dock_port_holder.append(ws_srv.sockets[0].getsockname()[1])
                    while not stop_ev.is_set():
                        await asyncio.sleep(0.05)

            loop.run_until_complete(_serve())
            loop.close()

        t = threading.Thread(target=run_dock, daemon=True)
        t.start()
        while not dock_port_holder:
            pass
        dock_host = f"127.0.0.1:{dock_port_holder[0]}"
        try:
            with mock.patch.object(server, "DOCKS", [dock_host]), \
                 mock.patch.object(server, "dock_alive", return_value=True), \
                 mock.patch.dict(server._secrets, {"dock_passwords": ["dock-secret"]}):
                res = server.send_avs3_ir("HDMI 2", dock="0")
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["input"], "HDMI_2")
                self.assertEqual(res["dock_index"], 0)
                self.assertEqual(len(received_ir), 1)
                self.assertEqual(received_ir[0]["command"], "ir_send")
                self.assertEqual(received_ir[0]["format"], "pronto")
                self.assertEqual(received_ir[0]["code"], server.AVS3_IR_PRONTO["HDMI_2"])
                self.assertTrue(received_ir[0]["int_side"])
                self.assertTrue(received_ir[0]["int_top"])

                bad = server.send_avs3_ir("HDMI 9")
                self.assertFalse(bad["ok"])
        finally:
            stop_ev.set()
            t.join(timeout=2.0)



    def test_amazon_stick_saved_start_switches_denon_avs3_and_wakes_firetv(self):
        fake_steps = [
            ["media_player.turn_on", "media_player.lg_tv", {}],
            ["media_player.turn_on", "media_player.denon", {}],
        ]
        with mock.patch.object(server, "start_steps_for", return_value=fake_steps),              mock.patch.object(server, "ha_service", return_value=True) as mock_ha,              mock.patch.object(server.direct_control, "denon_input", return_value=True) as mock_denon_in,              mock.patch.object(server, "send_avs3_ir", return_value={"ok": True, "input": "HDMI_3"}) as mock_avs3,              mock.patch.object(server.firetv_direct, "status", return_value={"configured": True, "paired": True, "adb_key_ready": False}),              mock.patch.object(server.firetv_direct, "send_key", return_value={"ok": True, "path": "firetv-rest"}) as mock_wake:
            res = server.run_saved_start("Amazon Stick")
            self.assertTrue(res["ok"])
            self.assertEqual(res["steps_ok"], 5)
            self.assertEqual(res["blocked"], [])
            mock_denon_in.assert_called_once_with("8k")
            mock_avs3.assert_called_once_with("HDMI_3")
            mock_wake.assert_called_once_with("power_on")
            self.assertEqual(mock_ha.call_count, 2)


if __name__ == "__main__":
    unittest.main()
