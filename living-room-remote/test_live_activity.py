import json
import os
import tempfile
import unittest
from pathlib import Path

import live_activity


class LiveActivityPayloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DATA_DIR"] = self.tmp.name
        live_activity._last_push = {}
        live_activity._jwt_cache = {"token": "", "made": 0.0, "stamp": ""}

    def tearDown(self):
        self.tmp.cleanup()

    def test_token_validation_rejects_short_or_logged_shapes(self):
        self.assertEqual(live_activity.normalize_token("abc"), "")
        self.assertEqual(live_activity.normalize_token("not a token"), "")
        token = "ab" * 32
        self.assertEqual(live_activity.normalize_token(token.upper()), token)
        self.assertTrue(live_activity.save_token("update", token, sandbox=True))
        stored = json.loads(Path(self.tmp.name, "live-activity.json").read_text())
        self.assertEqual(stored["update"], token)
        status = live_activity.public_status()
        self.assertNotIn(token, json.dumps(status))
        self.assertTrue(status["registered"])
        self.assertFalse(status["push_ready"])

    def test_content_state_matches_phone_keys_and_apple_dates(self):
        now = {
            "activity": "Sky Q",
            "artwork": "sky-bbc",
            "now_playing": {
                "room_on": True,
                "title": "BBC One ScotHD",
                "detail": "Match of the Day",
                "volume_label": "Volume 52%",
                "artwork": "sky-bbc",
                "position": 120,
                "duration": 3600,
                "media_state": "PLAYING",
            },
        }
        state = live_activity.content_state_from_now(now)
        self.assertEqual(
            set(state),
            {"activity", "channel", "programme", "volume", "artworkName", "position", "duration", "playing", "progressAnchor"},
        )
        self.assertEqual(state["channel"], "BBC One ScotHD")
        self.assertEqual(state["programme"], "Match of the Day")
        self.assertTrue(state["playing"])
        self.assertAlmostEqual(state["progressAnchor"], live_activity.apple_reference_seconds(), delta=2)
        payload = live_activity.update_payload(state, unix_time=1_700_000_000)
        self.assertEqual(payload["aps"]["event"], "update")
        self.assertEqual(payload["aps"]["content-state"]["artworkName"], "sky-bbc")
        self.assertGreater(payload["aps"]["stale-date"], payload["aps"]["timestamp"])

    def test_playing_time_alone_does_not_need_a_push(self):
        first = {
            "activity": "Sky Q",
            "channel": "BBC One ScotHD",
            "programme": "Match of the Day",
            "volume": "Volume 52%",
            "artworkName": "sky-bbc",
            "position": 100.0,
            "duration": 3600.0,
            "playing": True,
            "progressAnchor": 1,
        }
        previous = live_activity.visible_key(first, now=1000)
        later = dict(first)
        later["position"] = 103.0
        self.assertFalse(live_activity.needs_push(previous, later, now=1003))
        paused = dict(later)
        paused["playing"] = False
        self.assertTrue(live_activity.needs_push(previous, paused, now=1004))
        channel = dict(first)
        channel["channel"] = "BBC Two"
        self.assertTrue(live_activity.needs_push(previous, channel, now=1004))

    def test_room_off_state(self):
        state = live_activity.content_state_from_now({"activity": "Power Off", "now_playing": {"room_on": False}})
        self.assertEqual(state["activity"], "Off")
        self.assertEqual(state["channel"], "Everything off")
        self.assertIsNone(state["playing"])


class LiveActivityStartPayloadTest(unittest.TestCase):
    def _idle_state(self):
        return {
            "activity": "Sky Q",
            "channel": "BBC One",
            "programme": "",
            "volume": "46%",
            "artworkName": "",
            "position": None,
            "duration": None,
            "playing": None,
            "progressAnchor": None,
        }

    def test_start_payload_has_alert_and_no_null_content_state(self):
        payload = live_activity.start_payload(self._idle_state(), unix_time=1000)
        aps = payload["aps"]
        self.assertEqual(aps["event"], "start")
        self.assertEqual(aps["alert"], {"title": "Sky Q", "body": "BBC One"})
        self.assertNotIn("sound", aps)
        self.assertNotIn("sound", aps["alert"])
        self.assertEqual(
            aps["content-state"],
            {"activity": "Sky Q", "channel": "BBC One", "programme": "", "volume": "46%", "artworkName": ""},
        )
        self.assertNotIn("null", json.dumps(aps["content-state"]))
        encoded = json.loads(json.dumps(payload))
        self.assertTrue(all(v is not None for v in encoded["aps"]["content-state"].values()))

    def test_start_payload_prefers_programme_and_falls_back(self):
        state = self._idle_state()
        state["programme"] = "Evening News"
        self.assertEqual(live_activity.start_payload(state, unix_time=1000)["aps"]["alert"]["body"], "Evening News")
        state.update({"activity": "", "programme": "", "channel": ""})
        self.assertEqual(
            live_activity.start_payload(state, unix_time=1000)["aps"]["alert"],
            {"title": "Living Room Remote", "body": "Now playing"},
        )

    def test_update_payload_is_unchanged(self):
        state = self._idle_state()
        aps = live_activity.update_payload(state, unix_time=1000)["aps"]
        self.assertEqual(aps["event"], "update")
        self.assertIs(aps["content-state"], state)
        self.assertIsNone(aps["content-state"]["playing"])
        self.assertNotIn("alert", aps)


class PlayStationLongFallbackTest(unittest.TestCase):
    def test_unmapped_ps_long_is_accepted_as_hold(self):
        from unittest import mock
        import server

        with mock.patch.object(server, "resolve_activity_id", side_effect=lambda e: e),              mock.patch.object(server, "activity_name_for_id", return_value="PlayStation 5"),              mock.patch.object(server, "activity_choice_for", return_value=(None, "PlayStation 5")),              mock.patch.object(server, "asleep_device", return_value="playstation"),              mock.patch.object(server, "send_playstation_button", return_value={"ok": True}) as sent:
            result = server.send_playstation_control("activity.ps5", "ps5:PS:long")
            self.assertTrue(result["ok"], result)
            sent.assert_called_once_with("PS", "long_press")
            sent.reset_mock()
            result = server.send_playstation_control("activity.ps5", "ps5:PS")
            self.assertTrue(result["ok"], result)
            sent.assert_called_once_with("PS", "short_press")
            sent.reset_mock()
            result = server.send_playstation_control("activity.ps5", "ps5:NOPE:long")
            self.assertFalse(result["ok"])
            sent.assert_not_called()


if __name__ == "__main__":
    unittest.main()
