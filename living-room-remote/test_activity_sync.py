
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_import_dir = tempfile.TemporaryDirectory()
_previous_data = os.environ.get("DATA_DIR")
os.environ["DATA_DIR"] = _import_dir.name
try:
    import server as s
finally:
    if _previous_data is None:
        os.environ.pop("DATA_DIR", None)
    else:
        os.environ["DATA_DIR"] = _previous_data


class ActivitySyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.alive = True
        self.ready = True
        self.clock = 1000.0
        self.activities = [
            {"name": "Sky Q", "entity_id": "uc.main.sky", "state": "OFF"},
            {"name": "Netflix", "entity_id": "uc.main.netflix", "state": "OFF"},
        ]
        self.writes = []
        self.put_status = 200
        self.apply_put = True
        self.list_status = 200
        test = self

        class Clock:
            def time(self):
                return test.clock

            def monotonic(self):
                return test.clock

            def sleep(self, seconds):
                test.clock += seconds

        patches = [
            patch.object(s, "STATE", root / "pending.json"),
            patch.object(s, "CACHE", root / "cache.json"),
            patch.object(s, "REMOTE_ACTIVITY", root / "remote-activity.json"),
            patch.object(s, "REMOTE", "remote.invalid"),
            patch.object(s, "time", Clock()),
            patch.object(s, "remote_alive", side_effect=lambda: (self.alive, {"os": "2.9.13"} if self.alive else {})),
            patch.object(s, "http_json", side_effect=self.http),
            patch.object(s, "cache_remote_icon", return_value=None),
            patch.object(s, "ha_state", return_value=None),
            patch.object(s, "_update_ha_activity_select", return_value=True),
            patch.object(s, "run_saved_start", return_value={"ok": True}),
            patch.object(s, "log", return_value=None),
            patch.dict(s._secrets, {"remote_key": "test"}),
            patch.dict(s._remote_sync, {"last_alive": None, "last_refresh": 0.0}),
            patch.dict(s._activity_sync_runtime, {
                "online_since": None, "next": 0.0, "attempts": 0, "ready": 0,
                "key": None, "unsupported": None, "unsupported_count": 0,
            }),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.poll()

    def set_remote(self, name=None, state="OFF"):
        for item in self.activities:
            item["state"] = "ON" if item["name"] == name else state

    def http(self, method, url, body=None, headers=None, timeout=6):
        path = url.split("remote.invalid", 1)[1]
        if method != "GET":
            self.writes.append((method, path, body))
            if path.endswith("/state") and method == "PUT":
                if self.put_status == 200 and self.apply_put:
                    entity = path[len("/api/entities/"):-len("/state")]
                    for item in self.activities:
                        if item["entity_id"] == entity:
                            item["state"] = body["state"]
                return self.put_status, {}
            if path.endswith("/command"):
                return 200, {}
            raise AssertionError((method, path))
        if path.startswith("/api/activities?"):
            if self.list_status != 200:
                return self.list_status, None
            return 200, [
                {"name": a["name"], "entity_id": a["entity_id"], "attributes": {"state": a["state"]}}
                for a in self.activities
            ]
        if path.startswith("/api/activities/"):
            entity = path.rsplit("/", 1)[1]
            item = next(a for a in self.activities if a["entity_id"] == entity)
            return 200, {
                "attributes": {"state": item["state"]},
                "options": {"sequences": {"on": [
                    {"type": "command", "command": {"entity_id": "tv.main.media_player.tv", "cmd_id": "on"}},
                    {"type": "delay", "delay": 100},
                    {"type": "command", "command": {"entity_id": "sky.main.media_player.sky", "cmd_id": "on"}},
                ]}},
            }
        if path == "/api/intg":
            return 200, [{"integration_id": "tv.main", "state": "ACTIVE" if self.ready else "CONNECTING"}]
        if path.startswith("/api/entities/"):
            return 200, {"attributes": {"state": "ON" if self.ready else "UNAVAILABLE"}}
        raise AssertionError((method, path))

    def poll(self, advance=5):
        self.clock += advance
        s.sync_remote_cache_if_needed(self.alive)
        s.activity_sync_step()

    def shown(self):
        return s.shown_activity(s.read_json(s.CACHE, {}), self.alive)

    def start_offline(self, name="Sky Q"):
        self.alive = False
        self.poll()
        self.assertTrue(s.start_activity(name)["ok"])
        self.assertEqual(self.shown(), name)

    def advance_until_synced(self, count=30):
        for _ in range(count):
            self.poll(10)
            if not s.read_json(s.STATE, {}):
                return

    def test_app_start_offline_then_remote_boots_without_activity(self):
        self.start_offline()
        self.alive = True
        self.ready = False
        for _ in range(8):
            self.poll(10)
            self.assertEqual(self.shown(), "Sky Q")
            self.assertEqual(s.shown_activity_id(s.read_json(s.CACHE, {}), True), "uc.main.sky")
        self.assertEqual(self.writes, [])

        self.ready = True
        self.advance_until_synced()
        self.assertEqual(self.writes, [("PUT", "/api/entities/uc.main.sky/state", {"state": "ON"})])
        self.assertEqual(self.shown(), "Sky Q")
        self.assertEqual(s.read_json(s.STATE, {}), {})

        self.set_remote(None)
        self.poll()
        self.assertIsNone(self.shown())

    def test_remote_online_then_turns_off(self):
        self.set_remote("Sky Q")
        self.poll()
        self.assertEqual(self.shown(), "Sky Q")
        self.set_remote(None)
        self.poll()
        self.assertIsNone(self.shown())
        self.poll(60)
        self.assertIsNone(self.shown())
        self.assertEqual(self.writes, [])

    def test_remote_sleeps_and_wakes_with_same_activity(self):
        self.set_remote("Sky Q")
        self.poll()
        self.alive = False
        self.poll()
        self.assertEqual(self.shown(), "Sky Q")
        self.alive = True
        self.poll()
        self.poll(60)
        self.assertEqual(self.shown(), "Sky Q")
        self.assertEqual(s.read_json(s.STATE, {}), {})
        self.assertEqual(self.writes, [])
        self.set_remote(None)
        self.poll()
        self.assertIsNone(self.shown())

    def test_remote_reboot_keeps_previously_running_activity(self):
        self.set_remote("Sky Q")
        self.poll()
        self.alive = False
        self.poll()
        self.alive = True
        self.set_remote(None)
        self.poll()
        self.assertEqual(self.shown(), "Sky Q")
        self.assertEqual(self.writes, [])
        self.advance_until_synced()
        self.assertEqual(self.activities[0]["state"], "ON")

    def test_retries_until_remote_confirms_activity(self):
        self.start_offline()
        self.alive = True
        self.put_status = 409
        for _ in range(5):
            self.poll(10)
        self.assertGreaterEqual(len(self.writes), 1)
        self.assertEqual(self.shown(), "Sky Q")
        self.put_status = 200
        self.apply_put = False
        before = len(self.writes)
        for _ in range(12):
            self.poll(10)
        self.assertGreater(len(self.writes), before)
        self.assertEqual(s.read_json(s.STATE, {})["activity"], "Sky Q")
        self.apply_put = True
        self.advance_until_synced()
        self.assertEqual(self.activities[0]["state"], "ON")
        self.assertEqual(s.read_json(s.STATE, {}), {})
        self.assertTrue(all(path.endswith("/state") for _, path, _ in self.writes))

    def test_unsupported_state_correction_never_runs_start_sequence(self):
        self.start_offline()
        self.alive = True
        self.put_status = 404
        for _ in range(40):
            self.poll(10)
            self.assertEqual(self.shown(), "Sky Q")
        self.assertEqual(len(self.writes), 3)
        self.assertTrue(all(path.endswith("/state") for _, path, _ in self.writes))
        self.assertEqual(s.read_json(s.STATE, {})["sync"], "blocked")

    def test_remote_starting_another_activity_takes_over(self):
        self.start_offline()
        self.alive = True
        self.set_remote("Netflix")
        self.poll()
        self.poll(60)
        self.assertEqual(self.shown(), "Netflix")
        self.assertEqual(self.writes, [])

    def test_app_power_off_while_remote_offline_is_not_undone(self):
        self.set_remote("Sky Q")
        self.poll()
        self.alive = False
        self.poll()
        with patch.object(s, "power_off_steps", return_value=[("off", lambda: True)]):
            self.assertTrue(s.send_saved_power_off()["ok"])
        self.assertIsNone(self.shown())
        self.alive = True
        self.set_remote(None)
        self.poll()
        self.poll(60)
        self.assertIsNone(self.shown())
        self.assertEqual(self.writes, [])

    def test_failed_refresh_does_not_turn_activity_off(self):
        self.set_remote("Sky Q")
        self.poll()
        self.list_status = 503
        self.poll()
        self.assertEqual(self.shown(), "Sky Q")

    def test_existing_blocked_activity_is_restored(self):
        s.write_json(s.STATE, {"activity": "Sky Q", "sync": "blocked", "saved": 1})
        self.assertEqual(self.shown(), "Sky Q")
        self.poll()
        self.advance_until_synced()
        self.assertEqual(self.activities[0]["state"], "ON")


    def test_older_remote_api_keeps_activity_without_sending_commands(self):
        self.start_offline()
        self.alive = True
        with patch.object(s, "remote_alive", return_value=(True, {"os": "2.9.13", "api": "0.17.6"})):
            for _ in range(12):
                self.poll(10)
                self.assertEqual(self.shown(), "Sky Q")
            self.assertEqual(self.writes, [])
            self.assertEqual(s.read_json(s.STATE, {})["sync"], "blocked")
            self.set_remote("Sky Q")
            self.poll()
            self.assertEqual(s.read_json(s.STATE, {}), {})
            self.set_remote(None)
            self.poll()
            self.assertIsNone(self.shown())


if __name__ == "__main__":
    unittest.main()
