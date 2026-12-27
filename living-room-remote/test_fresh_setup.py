#!/usr/bin/env python3
"""Local checks for a blank remote, adding a device, and saving a layout."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class FreshSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = tempfile.TemporaryDirectory()
        os.environ["DATA_DIR"] = cls.data.name
        os.environ["LISTEN_PORT"] = "18793"
        os.environ["REMOTE_HOST"] = ""
        os.environ["HA_URL"] = "http://127.0.0.1:9"
        os.environ["HA_TOKEN"] = ""
        for key in (
            "LIVING_ROOM_SELECT", "LG_PLAYER", "DENON_PLAYER", "SKY_PLAYER",
            "APPLETV_PLAYER", "APPLETV_REMOTE", "PS5_SWITCH", "BLURAY_PLAYER",
            "LG_SCREEN_ON", "LG_SCREEN_OFF", "LG_UC_PLAYER", "UB820_REMOTE",
            "PANASONIC3_REMOTE", "PANASONIC3_CODESET", "LIGHTS",
        ):
            os.environ[key] = ""
        import importlib
        import server
        importlib.reload(server)
        cls.server_mod = server
        server.seed_data_files()
        server._load_ha()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 18793), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.1)

    def setUp(self):
        self.server_mod.save_layout(self.server_mod.layoutlib.blank_layout())

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.data.cleanup()

    def get(self, path):
        with urllib.request.urlopen("http://127.0.0.1:18793" + path, timeout=5) as resp:
            body = resp.read()
            if resp.headers.get_content_type() == "application/json":
                return resp.status, json.loads(body.decode())
            return resp.status, body.decode()

    def post(self, path, payload):
        req = urllib.request.Request(
            "http://127.0.0.1:18793" + path,
            data=json.dumps(payload).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())

    def test_blank_start(self):
        status, page = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("Edit", page)
        self.assertIn("starts blank", page)
        self.assertNotIn("Sky Q", page)
        self.assertNotIn("Denon", page)
        status, setup = self.get("/api/setup")
        self.assertEqual(status, 200)
        layout = setup["layout"]
        self.assertEqual(layout["title"], "Remote")
        self.assertEqual(layout["devices"], [])
        self.assertEqual(layout["lights"], [])
        self.assertEqual(layout["buttons"], [])
        status, remote = self.get("/api/status")
        self.assertEqual(remote["activities"], [])
        self.assertEqual(remote["lights"], [])
        self.assertEqual(remote["layout"]["devices"], [])
        self.assertEqual(remote["title"], "Remote")

    def test_add_device_and_edit_layout(self):
        layout = {
            "title": "Study",
            "devices": [{
                "id": "dev-tv",
                "name": "Study television",
                "entity": "media_player.study_tv",
                "use": "television",
            }],
            "lights": [{"id": "light.desk", "label": "Desk", "wide": True}],
            "buttons": [{
                "id": "btn-info",
                "label": "Info",
                "device": "dev-tv",
                "action": "command",
                "command": "INFO",
                "visible": True,
            }],
            "sections": [
                {"id": "devices", "visible": True},
                {"id": "buttons", "visible": True},
                {"id": "lights", "visible": True},
                {"id": "activity", "visible": False},
            ],
            "activity_buttons": {
                "activity.study": [
                    {"id": "button:BACK", "label": "Return", "visible": True},
                    {"id": "button:HOME", "label": "Home", "visible": False},
                ]
            },
        }
        status, saved = self.post("/api/setup", {"layout": layout})
        self.assertEqual(status, 200)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["layout"]["title"], "Study")
        self.assertEqual(saved["layout"]["devices"][0]["name"], "Study television")
        status, remote = self.get("/api/status")
        self.assertEqual(remote["title"], "Study")
        self.assertEqual(remote["layout"]["devices"][0]["name"], "Study television")
        self.assertEqual(remote["lights"][0]["label"], "Desk")
        self.assertTrue(remote["lights"][0]["wide"])
        self.assertEqual(remote["layout"]["buttons"][0]["label"], "Info")
        hidden = [item for item in remote["layout"]["sections"] if item["id"] == "activity"][0]
        self.assertFalse(hidden["visible"])
        stored = json.loads((Path(self.data.name) / "layout.json").read_text())
        self.assertEqual(stored["devices"][0]["entity"], "media_player.study_tv")

    def test_edit_page_loads(self):
        status, page = self.get("/edit")
        self.assertEqual(status, 200)
        self.assertIn("Add device", page)
        self.assertIn("Save layout", page)


if __name__ == "__main__":
    unittest.main()
