import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import direct_now as d
import server as s


APPLE_TV_TWOS = ("Disney+ 2", "Netflix 2", "Prime 2", "DAZN 2")
LG_FIRST = ("Netflix", "Prime", "BBC IPlayer", "DAZN", "Disney+")


class NowPlayingMappingTests(unittest.TestCase):
    def test_apple_tv_duplicates_with_label(self):
        for label in APPLE_TV_TWOS:
            base = label[:-2]
            self.assertEqual(d.device_for(base, label), "appletv", label)
            self.assertEqual(d.device_for(label), "appletv", label)

    def test_lg_built_in_first_copies(self):
        for name in LG_FIRST:
            self.assertEqual(d.device_for(name), "lg", name)
            self.assertEqual(d.device_for(name, name), "lg", name)

    def test_apple_airplay_reads_sky(self):
        self.assertEqual(d.device_for("Apple AirPlay"), "sky")

    def test_other_activities_unchanged(self):
        expected = {
            "Apple TV": "appletv",
            "YouTube": "appletv",
            "BBC iPlayer": "appletv",
            "Sky Q": "sky",
            "YouTube TV": "sky",
            "PlayStation 5": "playstation",
            "HEOS": "heos",
            "Blu Ray": "bluray",
            "Screen Cleaning": "lg",
            "Amazon Stick": "",
        }
        for name, device in expected.items():
            self.assertEqual(d.device_for(name), device, name)

    def test_stage2_hint_used_for_generic_configs(self):
        self.assertEqual(d.device_for("Netflix", "Netflix", "appletv"), "appletv")
        self.assertEqual(d.device_for("Movies", "", "lg_webos"), "lg")
        self.assertEqual(d.device_for("Movies", "", "sky"), "sky")
        self.assertEqual(d.device_for("Disney+", "Disney+ 2", "lg_webos"), "appletv")
        self.assertEqual(d.device_for("HEOS", "", "sky"), "heos")
        self.assertEqual(d.device_for("Amazon Stick", "", "firetv"), "")

    def test_lg_app_activity_falls_back_to_own_name_on_hdmi(self):
        hdmi = {"app": "com.webos.app.hdmi2", "input": "AVR", "power": "Active", "artwork_url": "http://example.invalid/HDMI_2.png", "source": "lg"}
        with patch.object(d, "lg_now", return_value=hdmi):
            info = d.read_activity("Disney+")
            self.assertEqual(info["source"], "lg")
            self.assertEqual(info["title"], "Disney+")
            self.assertEqual(info["artwork_url"], "")
            clean = d.read_activity("Screen Cleaning")
            self.assertEqual(clean["title"], "AVR")
            self.assertTrue(clean["artwork_url"])

    def test_lg_app_activity_shows_current_builtin_app(self):
        app = {"app": "netflix", "input": "netflix", "power": "Active", "artwork_url": "", "source": "lg"}
        with patch.object(d, "lg_now", return_value=app):
            info = d.read_activity("Netflix")
            self.assertEqual(info["source"], "lg")
            self.assertEqual(info["title"], "Netflix")


class NowPlayingPayloadChoiceTests(unittest.TestCase):
    ACTIVITIES = [
        "Apple TV", "Apple AirPlay", "PlayStation 5", "Netflix", "Prime", "BBC IPlayer",
        "DAZN", "Disney+", "HEOS", "Blu Ray", "YouTube", "YouTube TV", "Screen Cleaning",
        "Amazon Stick", "BBC iPlayer", "Netflix", "Prime", "Disney+", "DAZN", "Sky Q",
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        acts = []
        seen = {}
        for i, name in enumerate(self.ACTIVITIES):
            seen[name] = seen.get(name, 0) + 1
            acts.append({"name": name, "entity_id": "uc.main.act%d" % i, "state": "off", "icon": ""})
        self.ids = {}
        seen = {}
        for i, name in enumerate(self.ACTIVITIES):
            seen[name] = seen.get(name, 0) + 1
            label = name if seen[name] == 1 else "%s %d" % (name, seen[name])
            self.ids[label] = "uc.main.act%d" % i
        (root / "cache.json").write_text(json.dumps({"activities": acts}))
        self.patches = [
            patch.object(s, "CACHE", root / "cache.json"),
            patch.object(s, "DATA", root),
            patch.object(d, "denon_for_now", return_value={"volume": 50, "muted": False}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def source_for(self, label):
        seen = {}

        def fake_read(activity, choice="", *args):
            seen["device"] = d.device_for(activity, choice, *(args or ()))
            seen["choice"] = choice
            return {"ok": True, "title": "x", "source": seen["device"]}

        with patch.object(s.direct_now, "read_activity", side_effect=fake_read), \
                patch.object(s, "cache_direct_artwork", return_value=""), \
                patch.object(s, "activity_icon_artwork", return_value=""):
            s.now_playing_payload(label.split(" 2")[0] if label.endswith(" 2") else label, self.ids[label])
        return seen

    def test_payload_routes_every_activity(self):
        expect = {
            "Disney+ 2": "appletv", "Netflix 2": "appletv", "Prime 2": "appletv", "DAZN 2": "appletv",
            "Netflix": "lg", "Prime": "lg", "BBC IPlayer": "lg", "DAZN": "lg", "Disney+": "lg",
            "Apple AirPlay": "sky", "Apple TV": "appletv", "YouTube": "appletv", "BBC iPlayer": "appletv",
            "Sky Q": "sky", "YouTube TV": "sky", "PlayStation 5": "playstation", "HEOS": "heos",
            "Blu Ray": "bluray", "Screen Cleaning": "lg", "Amazon Stick": "",
        }
        for label, device in expect.items():
            got = self.source_for(label)
            self.assertEqual(got["device"], device, "%s (choice=%r)" % (label, got.get("choice")))
        self.assertEqual(self.source_for("Disney+ 2")["choice"], "Disney+ 2")


if __name__ == "__main__":
    unittest.main()
