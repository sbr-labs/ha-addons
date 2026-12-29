import unittest
from unittest.mock import patch

import direct_now as d


class SkyRecordingTests(unittest.TestCase):
    def setUp(self):
        d._pvr_metadata.clear()
        d._pvr_failed.clear()
        d._pvr_clock = None
        d._pvr_clock_loaded = True
        d._cache.clear()
        self.now = 1000.0
        self.uri = "file://pvr/290048FE"
        self.state = "PLAYING"
        self.rel = "00:00:00"
        self.calls = []
        self.record = {
            "pvrid": "P290048fe",
            "t": "Example Series",
            "cn": "Example Channel",
            "osid": "1234",
            "seasonnumber": 2,
            "episodenumber": 3,
            "sy": "Example synopsis.",
            "programmeuuid": "example-uuid",
            "status": "RECORDED",
            "finald": 1900,
            "schd": 1800,
            "lp": 100,
        }
        self.details_available = True

        def sky_json(path):
            self.calls.append(path)
            if path.startswith("pvr/details/"):
                return {"details": dict(self.record)} if self.details_available else None
            if path.startswith("pvr/?"):
                return {"pvrItems": [dict(self.record)], "totalPvrItems": 1}
            return None

        def soap(method):
            if method == "GetTransportInfo":
                return {"CurrentTransportState": self.state}
            if method == "GetMediaInfo":
                return {"CurrentURI": self.uri, "MediaDuration": "00:00:00"}
            if method == "GetPositionInfo":
                return {"RelTime": self.rel}
            return {}

        patches = [
            patch.object(d, "_sky_json", side_effect=sky_json),
            patch.object(d, "_sky_soap", side_effect=soap),
            patch.object(d, "_sky_foreground", return_value={}),
            patch.object(d, "_pvr_clock_path", return_value=None),
            patch.object(d.time, "time", side_effect=lambda: self.now),
            patch.object(d.time, "monotonic", side_effect=lambda: self.now),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def read(self):
        d.forget_cache("sky_now")
        return d.read_activity("Sky Q")

    def test_uri_formats(self):
        for uri in (
            "file://pvr/290048FE",
            "pvr://P290048fe",
            "xsi://pvr/P290048FE",
            "pvr:P290048FE",
            "file:///pvr/290048FE?x=1",
        ):
            self.assertEqual(d._sky_pvr_id(uri), "P290048FE", uri)
        self.assertEqual(d._sky_pvr_id("file://pvr/"), "")

    def test_metadata_and_cache(self):
        first = self.read()
        self.assertEqual(first["title"], "Example Series")
        self.assertEqual(first["channel"], "Example Channel")
        self.assertEqual(first["episode"], "Series 2, episode 3")
        self.assertEqual(first["detail"], "Example Channel · Series 2, episode 3 · Example synopsis.")
        self.assertEqual(first["duration"], 1900)
        self.assertEqual(first["position"], 100)
        self.assertIn("example-uuid", first["artwork_url"])
        for _ in range(5):
            self.now += 2
            self.read()
        self.assertEqual(self.calls, ["pvr/details/P290048FE"])

    def test_pause_resume_and_switch(self):
        self.read()
        self.now += 20
        self.state = "PAUSED_PLAYBACK"
        self.assertEqual(self.read()["position"], 120)
        self.now += 30
        self.assertEqual(self.read()["position"], 120)
        self.state = "PLAYING"
        self.assertEqual(self.read()["position"], 120)
        self.now += 5000
        self.assertEqual(self.read()["position"], 1900)
        self.uri = ""
        self.state = "STANDBY"
        self.assertEqual(self.read()["state"], "off")
        self.assertIsNone(d._pvr_clock)

    def test_actual_position(self):
        self.rel = "00:10:00"
        result = self.read()
        self.assertEqual(result["position"], 600)
        self.assertFalse(result["position_estimated"])

    def test_listing_fallback_and_channel_logo(self):
        self.details_available = False
        self.record.pop("programmeuuid")
        self.record.pop("seasonnumber")
        self.record.pop("lp")
        result = self.read()
        self.assertEqual(result["title"], "Example Series")
        self.assertEqual(result["episode"], "Episode 3")
        self.assertIn("/logo/skychb_1234examplechannel/", result["artwork_url"])
        self.assertEqual(result["position"], 0)

    def test_failed_lookup_retries_later(self):
        self.record = {}
        self.assertEqual(self.read()["title"], "Recording")
        count = len(self.calls)
        self.read()
        self.assertEqual(len(self.calls), count)
        self.now += 11
        self.record = {"t": "Recovered", "schd": 600}
        self.assertEqual(self.read()["title"], "Recovered")

    def test_live_tv_unchanged(self):
        self.read()
        self.uri = "xsi://81E"
        with patch.object(d, "_sky_services", return_value={"2078": "Live Channel"}), \
             patch.object(d, "_current_event", return_value=(900, 600, {"t": "Live Show", "programmeuuid": "live"})):
            result = self.read()
        self.assertEqual(result["title"], "Live Channel")
        self.assertEqual(result["position"], 100)
        self.assertEqual(result["duration"], 600)
        self.assertNotIn("media_type", result)
        self.assertIsNone(d._pvr_clock)


    def test_live_artwork_alternatives(self):
        event = {"t": "Example Show: Episode Two", "programmeuuid": "current", "seriesuuid": "series"}
        other = {"t": "Example Show", "programmeuuid": "previous"}
        unrelated = {"t": "Different Show", "programmeuuid": "unrelated"}
        day = d.datetime.now(d.timezone.utc).strftime("%Y%m%d")
        d._cache[f"epg:2078:{day}"] = (self.now, [event, other, unrelated])
        primary = d._programme_image("current")
        urls = d._live_artwork_alternatives("2078", "Live Channel", event, primary)
        self.assertEqual(urls[:2], [d._programme_image("series"), d._programme_image("previous")])
        self.assertNotIn(primary, urls)
        self.assertNotIn(d._programme_image("unrelated"), urls)
        self.assertIn("/logo/skychb_2078livechannel/", urls[-1])


if __name__ == "__main__":
    unittest.main()
