import io
import time
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape

import direct_now as d
import live_activity


def response(volume="46", mute="0", escaped=False):
    state = (
        '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/RCS/"><InstanceID val="0">'
        '<Mute channel="Master" val="1"/><Volume channel="Master" val="0"/>'
        f'<Mute channel="Zone1" val="{mute}"/><Volume channel="Zone1" val="{volume}"/>'
        '<Mute channel="Zone2" val="1"/><Volume channel="Zone2" val="70"/>'
        '</InstanceID></Event>'
    )
    if escaped:
        state = escape(state)
    return io.BytesIO(
        ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
         '<u:GetCurrentStateResponse xmlns:u="urn:schemas-upnp-org:service:RenderingControl:1">'
         f'<CurrentState>{state}</CurrentState>'
         '</u:GetCurrentStateResponse></s:Body></s:Envelope>').encode()
    )


class DenonStateTests(unittest.TestCase):
    def setUp(self):
        d._cache.pop("denon", None)
        d._denon_pending = None
        d._denon_last = None
        d._denon_upnp_seen = False
        d._denon_telnet_retry = 0
        self.volume = "46"
        self.mute = "0"
        self.fail = False
        self.escaped = False
        self.sent = []
        self.http = ("-50.0", "on")
        self.http_fail = False
        self.power = "ON"
        self.clock = 1000.0
        test_self = self

        class Clock:
            def __getattr__(self, name):
                return getattr(time, name)

            def monotonic(self):
                test_self.clock += 0.5
                return test_self.clock

        d._denon_filter.update(state=None, samples=[], reset=False, fast_until=0.0)
        d._denon_http_trust.update(checked=0.0, previous=None, live=False, verified=0.0)
        d._denon_raw_mute = None

        def urlopen(request, timeout=None):
            if ":8080/" in request.full_url:
                if self.http_fail:
                    raise TimeoutError("no response")
                volume, mute = self.http
                return io.BytesIO(
                    f"<item><Power><value>{self.power}</value></Power>"
                    f"<MasterVolume><value>{volume}</value></MasterVolume>"
                    f"<Mute><value>{mute}</value></Mute></item>".encode()
                )
            if self.fail:
                raise TimeoutError("no response")
            return response(self.volume, self.mute, self.escaped)

        test = self

        class Sock:
            def sendall(self, data):
                test.sent.append(data)

            def close(self):
                pass

        patches = [
            patch.object(d, "_host", return_value="192.0.2.10"),
            patch.object(d.urllib.request, "urlopen", side_effect=urlopen),
            patch.object(d, "_denon_lines", return_value={}),
            patch.object(d.socket, "create_connection", side_effect=lambda *a, **k: Sock()),
            patch.object(d, "_DENON_TTL", 0),
            patch.object(d, "time", Clock()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def settle(self, count=5):
        result = None
        for _ in range(count):
            result = d.denon_now()
        return result

    def wait_confirmed(self):
        end = time.time() + 2
        while time.time() < end and (d._denon_confirming or d._denon_pending):
            time.sleep(0.02)

    def test_main_zone_and_external_changes(self):
        changes = []
        with patch.object(d, "_denon_change_callback", side_effect=None):
            d._denon_change_callback = lambda: changes.append(True)
            first = d.denon_for_now()
            self.assertEqual((first["volume"], first["muted"]), (46, False))
            self.mute = "1"
            self.assertTrue(self.settle()["muted"])
            self.mute = "false"
            self.volume = "47"
            self.escaped = True
            last = self.settle()
            self.assertEqual((last["volume"], last["muted"]), (47, False))
            # Mute can settle one or two reads before volume.
            self.assertIn(len(changes), (3, 4))
        d._denon_lines.assert_not_called()

    def test_failure_is_unknown_and_recovers(self):
        self.mute = "1"
        self.assertTrue(d.denon_now()["muted"])
        self.fail = True
        failed = d.denon_for_now()
        self.assertIsNone(failed["volume"])
        self.assertIsNone(failed["muted"])
        self.assertFalse(d.send_denon_button("MUTE"))
        self.assertEqual(self.sent, [])
        self.fail = False
        self.mute = "0"
        self.assertFalse(d.denon_now()["muted"])

    def test_invalid_mute_is_unknown(self):
        self.mute = ""
        self.assertIsNone(d.denon_now()["muted"])

    def test_telnet_fallback_for_older_receiver(self):
        self.fail = True
        d._denon_lines.return_value = {"MV": "MV305", "MU": "MUOFF", "SI": "SISAT/CBL", "PW": "PWON"}
        state = d.denon_now()
        self.assertEqual((state["volume"], state["muted"]), (30.5, False))
        d._denon_lines.return_value = {"MV": "MV30"}
        state = d.denon_now()
        self.assertIsNone(state["volume"])
        self.assertIsNone(state["muted"])

    def test_mute_toggle_uses_actual_state(self):
        self.mute = "1"
        before = d.denon_now()
        self.assertTrue(d.send_denon_button("MUTE"))
        self.assertEqual(self.sent, [b"MUOFF\r"])
        self.mute = "0"
        d.note_volume_command("MUTE", before)
        self.wait_confirmed()
        self.assertFalse(d.denon_now()["muted"])
        self.assertTrue(d.send_denon_button("MUTE"))
        self.assertEqual(self.sent[-1], b"MUON\r")

    def test_side_button_volume_commands(self):
        before = d.denon_now()
        self.assertTrue(d.send_denon_button("VOLUME_UP"))
        self.volume = "47"
        d.note_volume_command("VOLUME_UP", before)
        self.wait_confirmed()
        self.assertEqual(d.denon_now()["volume"], 47)
        before = d.denon_now()
        self.assertTrue(d.send_denon_button("VOLUME_DOWN"))
        self.volume = "46"
        d.note_volume_command("VOLUME_DOWN", before)
        self.wait_confirmed()
        self.assertEqual(d.denon_now()["volume"], 46)
        self.assertEqual(self.sent, [b"MVUP\r", b"MVDOWN\r"])

    def test_stale_http_is_not_shown_when_upnp_disagrees(self):
        state = d.denon_now()
        self.assertEqual((state["volume"], state["muted"]), (46, False))
        self.volume = "47"
        self.clock += 5
        self.settle()
        self.fail = True
        failed = d.denon_now()
        self.assertIsNone(failed["volume"])
        self.assertIsNone(failed["muted"])
        self.assertFalse(d.send_denon_button("MUTE"))

    def test_http_half_steps_are_primary(self):
        self.http = ("-22.5", "off")
        self.volume = "57"
        state = d.denon_now()
        self.assertEqual((state["volume"], state["muted"], state["power"]), (57.5, False, "ON"))
        self.http = ("-22.0", "off")
        self.assertEqual(d.denon_now()["volume"], 58)

    def test_http_frozen_at_30_muted_falls_back_to_upnp(self):
        self.http = ("-50.0", "on")
        self.volume = "46"
        self.mute = "0"
        state = self.settle()
        self.assertEqual((state["volume"], state["muted"]), (46, False))

    def test_http_unreachable_falls_back_to_upnp(self):
        self.http_fail = True
        self.volume = "46"
        state = self.settle()
        self.assertEqual((state["volume"], state["muted"]), (46, False))

    def test_http_30_muted_is_kept_when_upnp_agrees(self):
        self.http = ("-50.0", "on")
        self.volume = "30"
        self.mute = "1"
        state = self.settle()
        self.assertEqual((state["volume"], state["muted"]), (30, True))

    def test_standby_power_is_reported_from_http(self):
        self.power = "STANDBY"
        self.http = ("-22.5", "off")
        state = d.denon_now()
        self.assertEqual(state["power"], "STANDBY")
        self.assertEqual(state["volume"], 57.5)

    def test_http_half_steps_do_not_wake_live_activity_when_steady(self):
        changes = []
        self.http = ("-22.5", "off")
        self.volume = "57"
        with patch.object(d, "_denon_change_callback", new=lambda: changes.append(True)):
            self.assertEqual(d.denon_now()["volume"], 57.5)
            changes.clear()
            for _ in range(12):
                self.assertEqual(d.denon_now()["volume"], 57.5)
            self.assertEqual(changes, [])

    def test_live_http_is_used_when_upnp_fails(self):
        self.http = ("-33.5", "off")
        self.fail = True
        fallback = d.denon_now()
        self.assertEqual((fallback["volume"], fallback["muted"]), (46.5, False))

    def test_upnp_noise_does_not_wake_live_activity(self):
        changes = []
        with patch.object(d, "_denon_change_callback", new=lambda: changes.append(True)):
            self.volume = "47"
            d.denon_now()
            changes.clear()
            noise = [47, 48, 47, 48, 47, 48, 48, 47, 47, 46, 47, 49, 48, 47, 47, 48, 47]
            for value in noise:
                self.volume = str(value)
                self.assertEqual(d.denon_now()["volume"], 47)
            self.assertEqual(changes, [])
            self.volume = "50"
            self.assertEqual(self.settle()["volume"], 50)
            self.assertEqual(changes, [True])

    def test_mute_button_uses_fresh_reading_before_display_settles(self):
        self.assertFalse(d.denon_now()["muted"])
        self.mute = "1"
        self.assertTrue(d.send_denon_button("MUTE"))
        self.assertEqual(self.sent, [b"MUOFF\r"])

    def test_live_activity_wakes_on_change(self):
        live_activity._watch_wake.clear()
        with patch.object(d, "_denon_change_callback", live_activity.wake_watcher):
            d.denon_now()
            self.assertTrue(live_activity._watch_wake.is_set())
        live_activity._watch_wake.clear()
        state = live_activity.content_state_from_now({
            "activity": "Sky Q",
            "now_playing": {"room_on": True, "title": "Example", "volume_label": "Volume 46%"},
        })
        self.assertEqual(state["volume"], "Volume 46%")


if __name__ == "__main__":
    unittest.main()
