"""Stage 1 tests: generic room config, Remote 3 optional, drivers, and migration proof."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import drivers
import room_config
import server


# Reference copy of the pre-Stage-1 hardcoded routing logic, kept strictly in
# tests to prove 1-for-1 equivalence of the migrated config across all 20
# legacy activities.
def _old_asleep_device(name: str, choice: str = "") -> str:
    label = choice or name or ""
    if name == "PlayStation 5":
        return "playstation"
    if name == "Blu Ray":
        return "bluray"
    if name == "Amazon Stick":
        return "firetv"
    if name in ("Apple TV", "YouTube", "BBC iPlayer") or label.endswith(" 2"):
        return "appletv"
    if name in (
        "Sky Q",
        "Apple AirPlay",
        "HEOS",
        "Netflix",
        "Prime",
        "BBC IPlayer",
        "DAZN",
        "Disney+",
        "YouTube TV",
    ):
        return "sky"
    return ""


def _old_power_off_labels(name: str, choice: str = "") -> list[str]:
    if name == "Screen Cleaning":
        return []
    labels = ["lg-off"]
    if name in ("Sky Q", "Apple AirPlay", "HEOS"):
        labels.append("sky-off")
    if name in ("Apple TV", "Apple AirPlay", "YouTube", "BBC iPlayer") or str(choice or name or "").endswith(" 2"):
        labels.append("apple-off")
    if name in ("Sky Q", "Apple TV", "PlayStation 5"):
        labels.extend(["denon-mute", "denon-dim"])
    else:
        labels.append("denon-off")
    if name == "Blu Ray":
        labels.append("bluray-off")
    return labels


class Stage1GenericTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self._orig_data = server.DATA
        self._orig_cache = server.CACHE
        self._orig_state = server.STATE
        self._orig_remote_act = server.REMOTE_ACTIVITY
        self._orig_remote = server.REMOTE
        self._orig_docks = list(server.DOCKS)
        server.DATA = self.data_dir
        server.CACHE = self.data_dir / "cache.json"
        server.STATE = self.data_dir / "pending.json"
        server.REMOTE_ACTIVITY = self.data_dir / "remote-activity.json"
        server.REMOTE = ""
        server.DOCKS = []
        server._room_config_state.update({"data_dir": None, "mtime": None, "config": None})
        server._alive_cache.update({"at": 0.0, "alive": False, "version": {}})

    def tearDown(self):
        server.DATA = self._orig_data
        server.CACHE = self._orig_cache
        server.STATE = self._orig_state
        server.REMOTE_ACTIVITY = self._orig_remote_act
        server.REMOTE = self._orig_remote
        server.DOCKS = self._orig_docks
        server._room_config_state.update({"data_dir": None, "mtime": None, "config": None})
        self._tmp.cleanup()

    def test_fresh_install_has_no_room_specific_defaults_and_no_remote3(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            cfg = room_config.load_or_migrate(self.data_dir, env={}, persist=True)
        self.assertFalse(cfg["remote3"]["enabled"])
        self.assertEqual(cfg["remote3"]["host"], "")
        self.assertEqual(cfg["devices"], [])
        self.assertEqual(cfg["activities"], [])
        self.assertEqual(cfg["volume_device_id"], "")
        self.assertTrue((self.data_dir / "room-config.json").exists())

        with mock.patch.dict(os.environ, {}, clear=True):
            server.get_room_config(reload=True)
            self.assertFalse(server.remote3_configured())
            self.assertEqual(server.remote_alive(), (False, {}))
            self.assertEqual(server.activity_choices({}), [])

    def test_multiple_devices_per_type_allowed(self):
        raw = {
            "remote3": {"enabled": False, "host": ""},
            "volume_device_id": "avr-2",
            "devices": [
                {"id": "firetv-living", "name": "Living Fire TV", "type": "firetv", "config": {"host": "192.0.2.10"}},
                {"id": "firetv-den", "name": "Den Fire TV", "type": "firetv", "config": {"host": "192.0.2.11"}},
                {"id": "avr-1", "name": "Main AVR", "type": "denon", "config": {"host": "192.0.2.20"}},
                {"id": "avr-2", "name": "Zone 2 AVR", "type": "denon", "config": {"host": "192.0.2.21"}},
                {"id": "dock-a", "name": "Dock A", "type": "dock_ir", "config": {"host": "192.0.2.30"}},
                {"id": "dock-b", "name": "Dock B", "type": "dock_ir", "config": {"host": "192.0.2.31"}},
                {"id": "lamp-1", "name": "Floor Lamp", "type": "ha_entity", "config": {"entity_id": "light.example_lamp_1"}},
                {"id": "lamp-2", "name": "Desk Lamp", "type": "ha_entity", "config": {"entity_id": "light.example_lamp_2"}},
            ],
            "activities": [],
        }
        cfg = room_config.save_room_config(self.data_dir, raw)
        self.assertEqual(len(room_config.get_devices_by_type(cfg, "firetv")), 2)
        self.assertEqual(len(room_config.get_devices_by_type(cfg, "denon")), 2)
        self.assertEqual(len(room_config.get_devices_by_type(cfg, "dock_ir")), 2)
        self.assertEqual(len(room_config.get_devices_by_type(cfg, "ha_entity")), 2)
        self.assertEqual(room_config.resolve_volume_device(cfg)["id"], "avr-2")

    def test_selectable_volume_device_lg_and_ha_and_per_activity_override(self):
        room_config.save_room_config(self.data_dir, {
            "remote3": {"enabled": False, "host": ""},
            "volume_device_id": "tv-main",
            "devices": [
                {"id": "tv-main", "name": "OLED TV", "type": "lg_webos", "config": {"entity_id": "media_player.example_tv"}},
                {"id": "soundbar-1", "name": "Soundbar", "type": "ha_entity", "config": {"entity_id": "media_player.example_soundbar"}},
            ],
            "activities": [
                {"id": "watch-tv", "name": "Watch TV", "device_id": "tv-main", "device_type": "lg_webos"},
                {"id": "music", "name": "Music", "device_id": "soundbar-1", "device_type": "ha_entity", "volume_device_id": "soundbar-1"},
            ],
        })
        server.get_room_config(reload=True)

        with mock.patch("direct_control.lg_request", return_value=True) as lg_req:
            res = server.volume_command("VOLUME_UP", activity_name="Watch TV")
        self.assertTrue(res["ok"])
        self.assertEqual(res["path"], "lg")
        lg_req.assert_called_once_with("ssap://audio/volumeUp")

        with mock.patch.object(server, "ha_service", return_value=True) as ha_svc:
            res2 = server.volume_command("VOLUME_DOWN", activity_name="Music")
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["path"], "ha_entity")
        ha_svc.assert_called_once_with("media_player", "volume_down", "media_player.example_soundbar", None)

    def test_configurable_hdmi_switch_ir_codes(self):
        room_config.save_room_config(self.data_dir, {
            "remote3": {"enabled": False, "host": ""},
            "devices": [
                {
                    "id": "switch-custom",
                    "name": "Custom 4x1 HDMI Switch",
                    "type": "hdmi_switch_ir",
                    "config": {
                        "format": "pronto",
                        "dock": "192.0.2.50",
                        "codes": {
                            "HDMI_1": "0000 006D 0001 0000 0010 0010",
                            "HDMI_4": "0000 006D 0001 0000 0020 0020",
                        },
                        "aliases": {"console": "HDMI_4", "1": "HDMI_1"},
                    },
                }
            ],
        })
        server.get_room_config(reload=True)
        self.assertEqual(server.normalize_avs3_input("console"), "HDMI_4")
        with mock.patch.object(server, "_send_dock_pronto", return_value=(True, "sent", 0)) as send_pronto:
            res = server.send_avs3_ir("console")
        self.assertTrue(res["ok"])
        self.assertEqual(res["device"], "switch-custom")
        self.assertEqual(res["input"], "HDMI_4")
        send_pronto.assert_called_once_with(
            "0000 006D 0001 0000 0020 0020",
            fmt="pronto",
            dock="192.0.2.50",
            all_docks=False,
        )

    def test_configurable_power_off_steps(self):
        room_config.save_room_config(self.data_dir, {
            "remote3": {"enabled": False, "host": ""},
            "devices": [
                {"id": "plug-1", "name": "Amp Plug", "type": "ha_entity", "config": {"entity_id": "switch.example_amp"}},
            ],
            "activities": [
                {
                    "id": "custom-movie",
                    "name": "Movie Night",
                    "device_id": "plug-1",
                    "power_off_steps": [
                        {"label": "amp-off", "device_id": "plug-1", "action": "turn_off"},
                    ],
                },
                {
                    "id": "no-off",
                    "name": "Keep Running",
                    "power_off_steps": [],
                },
            ],
        })
        server.get_room_config(reload=True)
        steps = server.power_off_steps("Movie Night")
        self.assertEqual([lbl for lbl, _ in steps], ["amp-off"])
        with mock.patch.object(server, "ha_service", return_value=True) as ha_svc:
            self.assertTrue(steps[0][1]())
        ha_svc.assert_called_once_with("switch", "turn_off", "switch.example_amp", None)
        self.assertEqual(server.power_off_steps("Keep Running"), [])

    def test_all_five_drivers_implement_uniform_interface(self):
        reg = drivers.default_registry()
        types = {d["type"] for d in reg.list_drivers()}
        self.assertEqual(types, {"denon", "lg_webos", "firetv", "dock_ir", "ha_entity"})

        fake_states = [
            {"entity_id": "media_player.example_denon_avr", "state": "on", "attributes": {"friendly_name": "Denon AVR"}},
            {"entity_id": "media_player.example_lg_oled", "state": "on", "attributes": {"friendly_name": "LG OLED TV"}},
            {"entity_id": "media_player.example_fire_stick", "state": "idle", "attributes": {"friendly_name": "Fire TV Stick"}},
            {"entity_id": "light.example_ceiling", "state": "off", "attributes": {"friendly_name": "Ceiling Light"}},
        ]
        ctx = {
            "ha_states": lambda: fake_states,
            "ha_state": lambda eid: next((s for s in fake_states if s["entity_id"] == eid), None),
            "ha_service": mock.MagicMock(return_value=True),
            "dock_alive": lambda host: host == "192.0.2.40",
            "docks": ["192.0.2.40"],
            "send_dock_pronto": lambda code, fmt="pronto", dock=None, all_docks=False: (True, "sent", 0),
        }

        discovered = reg.discover_all(context=ctx)
        self.assertEqual(len(discovered["denon"]), 1)
        self.assertEqual(len(discovered["lg_webos"]), 1)
        self.assertGreaterEqual(len(discovered["firetv"]), 1)
        self.assertEqual(len(discovered["dock_ir"]), 1)
        self.assertEqual(len(discovered["ha_entity"]), 4)

        # Exercise pair, send_command, status on each driver
        ha_drv = reg.create({"id": "l1", "name": "Ceiling", "type": "ha_entity", "config": {"entity_id": "light.example_ceiling"}}, ctx)
        self.assertTrue(ha_drv.pair()["paired"])
        self.assertTrue(ha_drv.send_command("toggle")["ok"])
        self.assertTrue(ha_drv.status()["online"])

        dock_drv = reg.create({
            "id": "d1",
            "name": "Dock 1",
            "type": "dock_ir",
            "config": {"host": "192.0.2.40", "codes": {"HDMI_1": "0000 006D 0001 0000 0010 0010"}},
        }, ctx)
        self.assertTrue(dock_drv.pair()["paired"])
        self.assertTrue(dock_drv.send_command("HDMI_1")["ok"])
        self.assertTrue(dock_drv.status()["online"])

        denon_drv = reg.create({"id": "avr1", "name": "AVR", "type": "denon", "config": {"entity_id": "media_player.example_denon_avr"}}, ctx)
        self.assertTrue(denon_drv.pair()["paired"])
        with mock.patch("direct_control.denon_audyssey", return_value=True):
            self.assertTrue(denon_drv.send_command("audyssey_on")["ok"])

        lg_drv = reg.create({"id": "tv1", "name": "TV", "type": "lg_webos", "config": {"client_key": "fake-key"}}, ctx)
        self.assertTrue(lg_drv.pair()["paired"])
        with mock.patch("direct_control.lg_screen", return_value=True):
            self.assertTrue(lg_drv.send_command("screen_off")["ok"])

        ft_drv = reg.create({"id": "ft1", "name": "Fire TV", "type": "firetv", "config": {}}, ctx)
        with mock.patch("firetv_direct.pair_start", return_value={"ok": True, "pin_shown": True}):
            self.assertTrue(ft_drv.pair({"action": "start"})["ok"])
        with mock.patch("firetv_direct.send_key", return_value={"ok": True, "path": "firetv_rest"}):
            self.assertTrue(ft_drv.send_command("home")["ok"])

    def test_legacy_migration_matches_all_20_activities_1_for_1(self):
        legacy_env = {
            "REMOTE_HOST": "192.0.2.2",
            "DENON_PLAYER": "media_player.example_avr",
            "LG_PLAYER": "media_player.example_tv",
            "SKY_PLAYER": "media_player.example_sky",
            "APPLETV_PLAYER": "media_player.example_appletv",
            "APPLETV_REMOTE": "remote.example_appletv",
            "PS5_SWITCH": "switch.example_ps5",
            "BLURAY_PLAYER": "media_player.example_bluray",
            "FIRETV_HOST": "192.0.2.3",
            "DOCKS": '["192.0.2.4"]',
            "LIGHTS": "light.example_main|Main Light;scene.example_movie|Movie",
        }
        cfg = room_config.load_or_migrate(self.data_dir, env=legacy_env, persist=True)
        self.assertEqual(cfg["migrated_from"], "legacy-1.0.23")
        self.assertEqual(cfg["volume_device_id"], "avr-main")
        self.assertTrue(cfg["remote3"]["enabled"])

        server.get_room_config(reload=True)

        # Compare all 20 legacy activities (including duplicate " 2" choices)
        seen: dict[str, int] = {}
        for name in room_config.LEGACY_ACTIVITIES:
            seen[name] = seen.get(name, 0) + 1
            choice = name if seen[name] == 1 else f"{name} {seen[name]}"

            old_dev = _old_asleep_device(name, choice)
            new_dev = server.asleep_device(name, choice)
            self.assertEqual(new_dev, old_dev, f"Device routing mismatch for {choice!r}")

            old_off = _old_power_off_labels(name, choice)
            new_off = [lbl for lbl, _ in server.power_off_steps(name, choice=choice)]
            self.assertEqual(new_off, old_off, f"Power-off mismatch for {choice!r}")

        # Verify direct macros & voice routing match legacy behaviour
        with mock.patch.object(server, "send_sky_voice", return_value={"ok": True, "path": "sky-voice"}) as m_voice:
            for act in ("Sky Q", "Apple AirPlay", "HEOS"):
                self.assertTrue(server.send_direct_label(act, "Voice")["ok"])
            self.assertIsNone(server.send_direct_label("Apple TV", "Voice"))
            self.assertEqual(m_voice.call_count, 3)

        with mock.patch.object(server, "send_sky_fix", return_value={"ok": True}) as m_sfix,              mock.patch.object(server, "send_sky_input", return_value={"ok": True}) as m_sin,              mock.patch.object(server, "send_bbc_iplayer_fix", return_value={"ok": True}) as m_bfix,              mock.patch.object(server, "send_playstation_fix", return_value={"ok": True}) as m_pfix,              mock.patch.object(server, "send_recover_hdmi", return_value={"ok": True}) as m_rhdmi,              mock.patch.object(server, "send_playstation_session", return_value={"ok": True}) as m_psess:
            self.assertTrue(server.send_direct_label("Sky Q", "Fix")["ok"])
            self.assertTrue(server.send_direct_label("Sky Q", "Sky Input")["ok"])
            self.assertTrue(server.send_direct_label("BBC IPlayer", "Fix")["ok"])
            self.assertTrue(server.send_direct_label("PlayStation 5", "Fix")["ok"])
            self.assertTrue(server.send_direct_label("PlayStation 5", "Recover HDMI")["ok"])
            self.assertTrue(server.send_direct_label("PlayStation 5", "Connect")["ok"])
            self.assertTrue(server.send_direct_label("PlayStation 5", "Disconnect")["ok"])
            self.assertEqual(m_sfix.call_count, 1)
            self.assertEqual(m_sin.call_count, 1)
            self.assertEqual(m_bfix.call_count, 1)
            self.assertEqual(m_pfix.call_count, 1)
            self.assertEqual(m_rhdmi.call_count, 1)
            self.assertEqual(m_psess.call_count, 2)

        # Verify AVS-3 inputs resolve identically
        self.assertEqual(server.normalize_avs3_input("hdmi 1"), "HDMI_1")
        self.assertEqual(server.normalize_avs3_input("HDMI_2"), "HDMI_2")
        self.assertEqual(server.normalize_avs3_input("3"), "HDMI_3")

    def test_standalone_http_server_without_remote3(self):
        room_config.save_room_config(self.data_dir, {
            "remote3": {"enabled": False, "host": ""},
            "volume_device_id": "tv-1",
            "devices": [
                {"id": "tv-1", "name": "Living Room TV", "type": "lg_webos", "config": {"entity_id": "media_player.example_tv", "client_key": "secret-test-key"}},
                {"id": "lamp-1", "name": "Lamp", "type": "ha_entity", "config": {"entity_id": "light.example_lamp"}},
            ],
            "activities": [
                {
                    "id": "watch-streaming",
                    "name": "Streaming",
                    "device_id": "tv-1",
                    "device_type": "lg_webos",
                    "start_steps": [{"device_id": "lamp-1", "command": "turn_off"}],
                    "power_off_steps": [{"label": "lamp-on", "device_id": "lamp-1", "action": "turn_on"}],
                }
            ],
        })
        server.get_room_config(reload=True)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            def get_json(path):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            def post_json(path, payload):
                data = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            with mock.patch.object(server, "ha_service", return_value=True),                  mock.patch.object(server, "ha_state", return_value={"state": "on"}),                  mock.patch.object(server, "ha_states", return_value=[]):
                st_code, status_data = get_json("/api/status")
                self.assertEqual(st_code, 200)
                self.assertFalse(status_data["remote3_configured"])
                self.assertFalse(status_data["remote_awake"])
                self.assertEqual(status_data["volume_device_id"], "tv-1")
                self.assertEqual(status_data["configured_devices"], 2)
                self.assertEqual([a["name"] for a in status_data["activities"]], ["Streaming"])

                rc_code, rc_data = get_json("/api/room-config")
                self.assertEqual(rc_code, 200)
                # Ensure secret key is redacted in API response
                tv_cfg = next(d for d in rc_data["config"]["devices"] if d["id"] == "tv-1")["config"]
                self.assertEqual(tv_cfg["client_key"], "***")

                drv_code, drv_data = get_json("/api/drivers")
                self.assertEqual(drv_code, 200)
                self.assertEqual(len(drv_data["drivers"]), 5)

                dev_code, dev_data = get_json("/api/devices")
                self.assertEqual(dev_code, 200)
                self.assertEqual(len(dev_data["devices"]), 2)

                act_code, act_res = post_json("/api/activity", {"name": "Streaming"})
                self.assertEqual(act_code, 200)
                self.assertTrue(act_res["ok"])
                pending = json.loads((self.data_dir / "pending.json").read_text(encoding="utf-8"))
                self.assertEqual(pending["activity"], "Streaming")
                self.assertEqual(pending["sync"], "standalone")

                cmd_code, cmd_res = post_json("/api/devices/command", {"device_id": "lamp-1", "command": "toggle"})
                self.assertEqual(cmd_code, 200)
                self.assertTrue(cmd_res["ok"])

                # Verify index.html serves with relative ./api/ paths for HA Ingress sidebar
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as resp:
                    html = resp.read().decode("utf-8")
                    self.assertIn("./api/status", html)
                    self.assertNotIn("'/api/status'", html)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
