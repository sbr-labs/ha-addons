"""Stage 2 tests: QR pairing, per-phone Bearer auth, grace mode, wizard routes, and push relay."""

from __future__ import annotations

import http.server
import json
import os
import socketserver
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import live_activity
import phone_auth
import qr_svg
import server


class _FakeRelayHandler(http.server.BaseHTTPRequestHandler):
    registrations = 0
    pushes = []
    next_push_status = 200

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode() or "{}")
        if self.path == "/v1/register":
            _FakeRelayHandler.registrations += 1
            out = json.dumps({
                "ok": True,
                "install_id": "inst_test1234",
                "install_secret": "lrr_secret_test_value",
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        if self.path == "/v1/push":
            _FakeRelayHandler.pushes.append({
                "auth": self.headers.get("Authorization"),
                "install_id": self.headers.get("X-Install-ID"),
                "body": body,
            })
            code = _FakeRelayHandler.next_push_status
            out = json.dumps({"ok": code == 200, "apns_status": code}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(404)
        self.end_headers()


class _MockRemote3Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path == "/api/pub/version":
            out = json.dumps({"device_name": "Test Remote 3", "api": "0.20.0"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(404)
        self.end_headers()


class Stage2PairingAndWizardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_env = {
            k: os.environ.get(k)
            for k in ("DATA_DIR", "REMOTE_HOST", "PUSH_MODE", "PUSH_RELAY_URL")
        }
        os.environ["DATA_DIR"] = self.tmp.name
        os.environ["REMOTE_HOST"] = ""
        os.environ["PUSH_MODE"] = "direct"
        os.environ["PUSH_RELAY_URL"] = ""
        phone_auth.reset_sessions_for_test()
        server._room_config_cache = None

    def tearDown(self):
        for k, v in self.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        phone_auth.reset_sessions_for_test()
        server._room_config_cache = None
        self.tmp.cleanup()

    def test_qr_svg_renders_valid_svg(self):
        svg = qr_svg.render_svg("ucr3://pair?url=http%3A%2F%2F192.0.2.10%3A8793&code=ABCD-EFGH-JKLM")
        self.assertTrue(svg.startswith("<svg "))
        self.assertTrue(svg.endswith("</svg>"))
        self.assertIn("<path d=", svg)
        with self.assertRaises(ValueError):
            qr_svg.render_svg("x" * 500)

    def test_fresh_install_pairing_enforces_auth_and_hashes_tokens(self):
        st0 = phone_auth.public_status()
        self.assertFalse(st0["require_auth"])
        self.assertFalse(st0["grace_mode"])
        self.assertEqual(st0["paired_count"], 0)

        started = phone_auth.start_pairing("http://192.0.2.10:8793", room_name="Living Room", ttl=120)
        self.assertTrue(started["ok"])
        self.assertIn("ucr3://pair?", started["qr_payload"])
        self.assertIn("<svg", started["qr_svg"])

        claimed = phone_auth.claim_pairing(started["code"], device_name="Demo iPhone")
        self.assertTrue(claimed["ok"])
        token = claimed["token"]
        self.assertTrue(token.startswith("ucr3_"))
        self.assertTrue(claimed["require_auth"])

        # One-time code cannot be reused
        again = phone_auth.claim_pairing(started["code"], device_name="Second Phone")
        self.assertFalse(again["ok"])

        # Token plaintext must NOT appear on disk and file mode must be 0600
        store_file = Path(self.tmp.name) / "paired-phones.json"
        self.assertTrue(store_file.is_file())
        self.assertEqual(store_file.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(token, store_file.read_text())

        # Auth checks
        ok_none, _ = phone_auth.verify_request({}, "192.0.2.50")
        self.assertFalse(ok_none)
        ok_good, who = phone_auth.verify_request({"Authorization": f"Bearer {token}"}, "192.0.2.50")
        self.assertTrue(ok_good)
        self.assertEqual(who, claimed["phone_id"])

        # HA Ingress is trusted from supervisor IP
        ok_ing, who_ing = phone_auth.verify_request({"X-Ingress-Path": "/api/hassio_ingress/abc"}, "172.30.32.2")
        self.assertTrue(ok_ing)
        self.assertEqual(who_ing, "ingress")

        # Revoke immediately blocks token
        rev = phone_auth.revoke_phone(claimed["phone_id"])
        self.assertTrue(rev["ok"])
        ok_after, _ = phone_auth.verify_request({"Authorization": f"Bearer {token}"}, "192.0.2.50")
        self.assertFalse(ok_after)

    def test_legacy_install_auto_enters_grace_mode(self):
        # Simulate pre-Stage-2 install with existing live-activity.json
        (Path(self.tmp.name) / "live-activity.json").write_text("{}")
        st = phone_auth.public_status()
        self.assertTrue(st["grace_mode"])
        self.assertFalse(st["require_auth"])

        # Unauthenticated existing phone keeps working even after a new phone pairs
        started = phone_auth.start_pairing("http://192.0.2.10:8793")
        claimed = phone_auth.claim_pairing(started["code"], device_name="New Phone")
        self.assertTrue(claimed["ok"])
        self.assertFalse(claimed["require_auth"])
        ok_legacy, mode = phone_auth.verify_request({}, "192.0.2.55")
        self.assertTrue(ok_legacy)
        self.assertEqual(mode, "grace")

        # Owner can opt into strict auth when ready
        updated = phone_auth.update_settings(require_auth=True)
        self.assertTrue(updated["require_auth"])
        self.assertFalse(updated["grace_mode"])
        ok_legacy_after, _ = phone_auth.verify_request({}, "192.0.2.55")
        self.assertFalse(ok_legacy_after)

    def test_http_end_to_end_wizard_and_pairing(self):
        httpd = socketserver.TCPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        r3 = socketserver.TCPServer(("127.0.0.1", 0), _MockRemote3Handler)
        r3_port = r3.server_address[1]
        t_r3 = threading.Thread(target=r3.serve_forever, daemon=True)
        t_r3.start()

        def req(method, path, body=None, headers=None):
            hdrs = dict(headers or {})
            data = None
            if body is not None:
                data = json.dumps(body).encode()
                hdrs["Content-Type"] = "application/json"
            r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(r, timeout=5) as resp:
                    return resp.status, resp.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.read().decode()

        try:
            # Wizard HTML serves cleanly with relative API paths
            code, html = req("GET", "/wizard")
            self.assertEqual(code, 200)
            self.assertIn("Living Room Remote Setup", html)
            self.assertIn('fetch("./"', html)

            # Test mocked Remote 3 via wizard endpoint
            code, raw = req("POST", "/api/wizard/test-remote", {"host": f"127.0.0.1:{r3_port}"})
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(raw)["ok"])

            # Start QR pairing -> Claim -> Verify 401 without token -> 200 with token -> Revoke -> 401
            code, raw = req("POST", "/api/pair/start", {"room_name": "Test Room"})
            self.assertEqual(code, 200)
            pair_data = json.loads(raw)
            self.assertTrue(pair_data["ok"])

            code, raw = req("POST", "/api/pair/claim", {"code": pair_data["code"], "device_name": "Sim iPhone"})
            self.assertEqual(code, 200)
            claimed = json.loads(raw)
            token = claimed["token"]

            # Now strict auth is active for this fresh install
            code, _ = req("GET", "/api/status")
            self.assertEqual(code, 401)

            # /api/pair/status stays public
            code, raw = req("GET", "/api/pair/status")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(raw)["require_auth"])

            # Authenticated request succeeds
            code, _ = req("GET", "/api/status", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(code, 200)

            # Revoke via Ingress header succeeds and blocks old token
            code, raw = req(
                "POST",
                "/api/pair/revoke",
                {"phone_id": claimed["phone_id"]},
                headers={"X-Ingress-Path": "/api/hassio_ingress/test"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(raw)["ok"])

            code, _ = req("GET", "/api/status", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(code, 401)
        finally:
            httpd.shutdown()
            httpd.server_close()
            r3.shutdown()
            r3.server_close()

    def test_live_activity_relay_mode(self):
        _FakeRelayHandler.registrations = 0
        _FakeRelayHandler.pushes = []
        _FakeRelayHandler.next_push_status = 200

        relay_srv = socketserver.TCPServer(("127.0.0.1", 0), _FakeRelayHandler)
        relay_port = relay_srv.server_address[1]
        t = threading.Thread(target=relay_srv.serve_forever, daemon=True)
        t.start()
        try:
            os.environ["PUSH_MODE"] = "relay"
            os.environ["PUSH_RELAY_URL"] = f"http://127.0.0.1:{relay_port}"

            self.assertTrue(live_activity.push_ready())
            st = live_activity.public_status()
            self.assertEqual(st["push_mode"], "relay")

            token = "a" * 64
            payload = {"aps": {"event": "update", "content-state": {"title": "Test Show"}}}
            status1 = live_activity.send_apns(token, payload, "liveactivity", live_activity.TOPIC, 10, False)
            status2 = live_activity.send_apns(token, payload, "liveactivity", live_activity.TOPIC, 10, False)
            self.assertEqual(status1, 200)
            self.assertEqual(status2, 200)
            # Registered once, reused saved credentials on second push
            self.assertEqual(_FakeRelayHandler.registrations, 1)
            self.assertEqual(len(_FakeRelayHandler.pushes), 2)
            self.assertEqual(_FakeRelayHandler.pushes[0]["install_id"], "inst_test1234")
            self.assertEqual(_FakeRelayHandler.pushes[0]["auth"], "Bearer lrr_secret_test_value")

            creds_file = Path(self.tmp.name) / "push-relay.json"
            self.assertTrue(creds_file.is_file())
            self.assertEqual(creds_file.stat().st_mode & 0o777, 0o600)
        finally:
            relay_srv.shutdown()
            relay_srv.server_close()


if __name__ == "__main__":
    unittest.main()
