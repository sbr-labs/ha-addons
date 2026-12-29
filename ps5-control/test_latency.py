"""Button hot-path latency tests. No console, account, or network access."""

from __future__ import annotations

import asyncio
import time

import test_reconnect as tr
import daemon


class CountingDevice(tr.FakeDevice):
    def __init__(self):
        super().__init__()
        self.status_calls = 0
        self.presses = []
        self.controller = TapController(self)

    def get_status(self):
        self.status_calls += 1
        time.sleep(0.1)  # mimic the ~100ms DDP status query
        return {}


class TapController(tr.FakeController):
    async def async_button(self, name, action="tap", delay=0.1):
        self.dev.presses.append((name, action, time.perf_counter()))
        if action == "tap":
            await asyncio.sleep(delay)
            self.dev.presses.append((name, "release", time.perf_counter()))


def make(dev):
    c = tr.make(dev)
    c._button_lock = asyncio.Lock()
    c._rapid_last = {}
    c._rapid_tasks = {}
    c._psn_wake = asyncio.Event()
    return c


def test_ready_session_button_skips_status_query():
    dev = CountingDevice()
    tr.open_ready_session(dev)
    c = make(dev)

    async def run():
        t = time.perf_counter()
        assert await c.button("CROSS") is True
        return time.perf_counter() - t

    elapsed = asyncio.run(run())
    assert dev.status_calls == 0
    assert elapsed < 0.1 + daemon.BUTTON_TAP_DELAY
    assert [p[1] for p in dev.presses] == ["tap", "release"]


def test_not_ready_session_still_checks_status():
    dev = CountingDevice()
    c = make(dev)
    assert asyncio.run(c.ensure_session()) is True
    assert dev.status_calls >= 1


def test_stopped_session_is_not_treated_as_ready():
    dev = CountingDevice()
    s = tr.open_ready_session(dev)
    c = make(dev)
    s.is_stopped = True
    asyncio.run(c.ensure_session())
    assert dev.status_calls >= 1


def test_overlapping_taps_do_not_interleave():
    dev = CountingDevice()
    tr.open_ready_session(dev)
    c = make(dev)

    async def run():
        await asyncio.gather(c.button("CROSS"), c.button("CIRCLE"), c.button("CROSS"))

    asyncio.run(run())
    seq = [(p[0], p[1]) for p in dev.presses]
    assert len(seq) == 6
    for i in range(0, 6, 2):
        assert seq[i][1] == "tap" and seq[i + 1] == (seq[i][0], "release")


def test_skip_network_test_starts_real_stream_with_defaults():
    calls = []

    class FakeSession:
        def _start_stream(self, test=True, mtu=None, rtt=None):
            calls.append((test, mtu, rtt))

    import sys, types
    sess_mod = types.ModuleType("pyremoteplay.session")
    sess_mod.Session = FakeSession
    stream_mod = types.ModuleType("pyremoteplay.stream")
    stream_mod.DEFAULT_MTU = 1454
    stream_mod.DEFAULT_RTT = 1
    pkg = sys.modules.get("pyremoteplay")
    saved = (sys.modules.get("pyremoteplay.session"), sys.modules.get("pyremoteplay.stream"),
             getattr(pkg, "session", None), getattr(pkg, "stream", None))
    sys.modules["pyremoteplay.session"] = sess_mod
    sys.modules["pyremoteplay.stream"] = stream_mod
    pkg.session = sess_mod
    pkg.stream = stream_mod
    try:
        assert daemon.skip_network_test() is True
        s = FakeSession()
        s._start_stream()
        s._start_stream(test=False, mtu=1400, rtt=0.01)
    finally:
        for name, mod in (("pyremoteplay.session", saved[0]), ("pyremoteplay.stream", saved[1])):
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod
        if saved[2] is not None:
            pkg.session = saved[2]
        if saved[3] is not None:
            pkg.stream = saved[3]
    assert calls == [(False, 1454, 1), (False, 1400, 0.01)]
