"""Reconnect handling tests. No console, account, or network access."""

from __future__ import annotations

import asyncio
import os
import sys
import types
from pathlib import Path

os.environ["PS5_HOST"] = "ps5.invalid"
os.environ["SESSION_RELEASE_GRACE_S"] = "0.05"
os.environ["SESSION_BUSY_RETRY_DELAYS"] = "0.01,0.01,0.01"

if "pyremoteplay" not in sys.modules:
    rp = types.ModuleType("pyremoteplay")

    class RPDevice:
        def __init__(self, host):
            self.host = host

    rp.RPDevice = RPDevice
    sys.modules["pyremoteplay"] = rp
    prof = types.ModuleType("pyremoteplay.profile")

    class Profiles(dict):
        pass

    prof.Profiles = Profiles
    sys.modules["pyremoteplay.profile"] = prof

sys.path.insert(0, str(Path(__file__).resolve().parent))

import daemon  # noqa: E402

BUSY = "Another Remote Play session is connected to host"


class FakeSession:
    def __init__(self):
        self.error = ""
        self.is_stopped = False
        self.is_ready = False
        self.stops = 0

    def stop(self):
        self.stops += 1
        self.is_stopped = True
        self.is_ready = False


class FakeController:
    def __init__(self, dev):
        self.dev = dev
        self.running = False
        self.ready = False

    def stop(self):
        self.running = False
        self.ready = False

    def start(self):
        self.running = True
        self.ready = True


class FakeDevice:
    """Mimics pyremoteplay: one slot, released lazily, disconnect only stops running sessions."""

    def __init__(self, busy_failures=0):
        self.is_on = True
        self.status = {}
        self.session = None
        self.controller = FakeController(self)
        self.busy_failures = busy_failures
        self.connect_calls = 0
        self.max_concurrent_connects = 0
        self._in_connect = 0
        self.created_while_old_open = 0
        self.live = None  # the session the PS5 considers connected
        self.events = []

    @property
    def connected(self):
        return self.session is not None and self.session.is_ready

    @property
    def ready(self):
        return self.connected

    def get_status(self):
        return {}

    def disconnect(self):
        if self.session is not None and self.connected:
            self.session.stop()
            if self.live is self.session:
                self.live = None
        self.session = None

    def create_session(self, **kw):
        if self.session is not None and not self.session.is_stopped:
            return None
        self.session = FakeSession()
        return self.session

    async def connect(self):
        self._in_connect += 1
        self.max_concurrent_connects = max(self.max_concurrent_connects, self._in_connect)
        try:
            self.connect_calls += 1
            await asyncio.sleep(0.01)
            if self.busy_failures > 0:
                self.busy_failures -= 1
                self.session.error = BUSY
                return False
            if self.live is not None and self.live is not self.session and not self.live.is_stopped:
                self.session.error = BUSY
                return False
            self.session.is_ready = True
            self.live = self.session
            return True
        finally:
            self._in_connect -= 1

    async def async_wait_for_session(self, timeout=20):
        return self.session is not None and self.session.is_ready


def make(dev):
    c = daemon.PS5Controller.__new__(daemon.PS5Controller)
    c.host = "ps5.invalid"
    c.user = "player"
    c.profiles = {}
    c.device = dev
    c._lock = asyncio.Lock()
    c._status_lock = asyncio.Lock()
    c._last_activity = 0.0
    c._idle_task = None
    c._pause_until = 0.0
    c._watched_session = None
    c._last_stream_rx = 0.0
    return c


def open_ready_session(dev):
    s = FakeSession()
    s.is_ready = True
    dev.session = s
    dev.live = s
    dev.controller.start()
    return s


def test_forced_reconnect_replaces_ready_session():
    dev = FakeDevice()
    old = open_ready_session(dev)
    c = make(dev)
    assert asyncio.run(c.ensure_session(force=True)) is True
    assert dev.session is not old
    assert old.stops >= 1
    assert dev.connect_calls == 1
    assert c.session_ready()


def test_unforced_ensure_keeps_ready_session():
    dev = FakeDevice()
    old = open_ready_session(dev)
    c = make(dev)
    assert asyncio.run(c.ensure_session()) is True
    assert dev.session is old
    assert old.stops == 0
    assert dev.connect_calls == 0


def test_reconnect_waits_for_release_after_closing_unready_session():
    dev = FakeDevice()
    old = open_ready_session(dev)
    dev.controller.ready = False  # connected but not ready for buttons
    c = make(dev)
    assert not c.session_ready()
    assert asyncio.run(c.ensure_session()) is True
    assert old.stops >= 1
    assert dev.session is not old
    assert c.session_ready()


def test_half_open_session_is_stopped_before_new_one():
    dev = FakeDevice()
    stale = FakeSession()  # exists but not running, so pyremoteplay disconnect would skip stop
    dev.session = stale
    dev.live = stale
    c = make(dev)
    assert asyncio.run(c.ensure_session()) is True
    assert stale.stops >= 1
    assert c.session_ready()


def test_busy_ps5_is_retried_until_it_connects():
    dev = FakeDevice(busy_failures=2)
    c = make(dev)
    assert asyncio.run(c.ensure_session()) is True
    assert dev.connect_calls == 3
    assert c.session_ready()


def test_busy_ps5_gives_up_after_retries():
    dev = FakeDevice(busy_failures=99)
    c = make(dev)
    assert asyncio.run(c.ensure_session()) is False
    assert dev.connect_calls == 1 + len(daemon.SESSION_BUSY_RETRY_DELAYS)


def test_concurrent_reconnect_and_button_do_not_race():
    dev = FakeDevice()
    c = make(dev)

    async def run():
        return await asyncio.gather(
            c.ensure_session(force=True),
            c.ensure_session(),
            c.ensure_session(force=True),
        )

    assert asyncio.run(run()) == [True, True, True]
    assert dev.max_concurrent_connects == 1
    # Each forced reconnect replaces the session; the plain ensure keeps it.
    assert 2 <= dev.connect_calls <= 3
    assert c.session_ready()


def test_disconnect_takes_lock():
    dev = FakeDevice()
    open_ready_session(dev)
    c = make(dev)

    async def run():
        await c._lock.acquire()
        task = asyncio.create_task(c.disconnect())
        await asyncio.sleep(0.02)
        assert dev.session is not None  # blocked while lock held
        c._lock.release()
        await task
        assert dev.session is None

    asyncio.run(run())



# ---------- HTTP /reconnect and stale-session recycling ----------

import time  # noqa: E402

from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


class FakeProto:
    def __init__(self):
        self.received = 0

    def datagram_received(self, data, addr):
        self.received += 1


class FakeStream:
    def __init__(self):
        self._protocol = FakeProto()


def attach_stream(session):
    session.stream = FakeStream()
    session.disconnect_reason = ""
    return session.stream._protocol


def rx(proto):
    proto.datagram_received(b"packet", None)


def test_post_reconnect_replaces_session_that_claims_ready():
    dev = FakeDevice()
    old = open_ready_session(dev)
    c = make(dev)

    async def run():
        async with TestClient(TestServer(daemon.make_app(c))) as client:
            resp = await client.post("/reconnect")
            assert resp.status == 200
            body = await resp.json()
            assert body["ok"] is True and body["session"] is True

    asyncio.run(run())
    assert old.stops >= 1
    assert dev.session is not old
    assert dev.connect_calls == 1
    assert c.session_ready()


def _stale_setup(is_on=True):
    dev = FakeDevice()
    old = open_ready_session(dev)
    proto = attach_stream(old)
    dev.is_on = is_on
    c = make(dev)
    c._watch_stream()
    return dev, old, proto, c


def test_silent_session_is_not_reconnected_when_ps5_in_rest():
    dev, old, proto, c = _stale_setup(is_on=False)
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.connect_calls == 0
    assert dev.session is None


def test_healthy_idle_session_with_stream_traffic_is_kept():
    dev, old, proto, c = _stale_setup(is_on=True)
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    rx(proto)  # stream still alive even though no buttons were pressed
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.session is old
    assert old.stops == 0
    assert dev.connect_calls == 0


def test_unwatchable_stream_is_never_judged_stale():
    dev = FakeDevice()
    old = open_ready_session(dev)  # no stream attribute at all
    c = make(dev)
    c._last_stream_rx = time.monotonic() - 10_000
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.session is old


def test_background_cleanup_respects_disconnect_pause():
    dev, old, proto, c = _stale_setup(is_on=True)
    c._pause_until = asyncio.run(_loop_time()) + 60
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.session is old
    assert dev.connect_calls == 0
    c._pause_until = 0.0
    assert asyncio.run(c.check_stale_session()) is True
    assert dev.session is None
    assert dev.connect_calls == 0


async def _loop_time():
    return asyncio.get_event_loop().time()


def test_no_session_is_never_auto_connected():
    dev = FakeDevice()
    c = make(dev)
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.connect_calls == 0


# ---------- DualSense takeover and cleanup-only keepalive ----------

import pytest  # noqa: E402
from unittest.mock import AsyncMock  # noqa: E402


def _button_controller(c, dev):
    c._button_lock = asyncio.Lock()
    c._rapid_last = {}
    c._rapid_tasks = {}
    dev.events = []

    async def async_button(name, action="tap", delay=0.1):
        dev.events.append(("button", name, action, dev.session))

    dev.controller.async_button = async_button
    return c


async def _one_keepalive(c):
    """Run the real background loop for one iteration."""
    real_sleep = daemon.asyncio.sleep

    async def sleep(delay, *args, **kwargs):
        if delay == daemon.KEEPALIVE_S:
            raise asyncio.CancelledError()
        await real_sleep(delay, *args, **kwargs)

    async def noop():
        return None

    c.refresh_media_info = noop
    c.ensure_cover = noop
    daemon.asyncio.sleep = sleep
    try:
        with pytest.raises(asyncio.CancelledError):
            await daemon.keepalive_loop(c)
    finally:
        daemon.asyncio.sleep = real_sleep


def _end_session(old, dev, kind):
    if kind == "stopped":
        old.is_stopped = True
        old.is_ready = False
        dev.live = None
    elif kind == "not_running":
        old.is_running = False
        dev.live = None
    elif kind == "host_disconnect":
        old.disconnect_reason = "Remote Play disconnected by user"
        dev.live = None
    elif kind == "silent":
        pass


def _grace_recorder(c):
    calls = []
    original = c._close_session

    async def close(grace=True):
        calls.append(grace)
        return await original(grace=grace)

    c._close_session = close
    return calls


@pytest.mark.parametrize("kind", ["stopped", "not_running", "host_disconnect"])
def test_keepalive_cleans_up_after_dualsense_takes_over_without_reconnecting(kind):
    dev, old, proto, c = _stale_setup(is_on=True)
    _end_session(old, dev, kind)
    closes = _grace_recorder(c)
    starter = c._start_session_locked = AsyncMock(side_effect=AssertionError("auto reconnect"))

    async def run():
        await _one_keepalive(c)
        assert dev.session is None
        await _one_keepalive(c)
        assert await c.check_stale_session() is False

    asyncio.run(run())
    assert dev.is_on
    assert dev.session is None
    assert closes == [False]
    starter.assert_not_called()
    assert dev.connect_calls == 0


def test_keepalive_cleans_silent_session_then_button_opens_fresh_session():
    dev, old, proto, c = _stale_setup(is_on=True)
    _button_controller(c, dev)
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    assert c.session_ready()
    closes = _grace_recorder(c)
    start = AsyncMock(wraps=c._start_session_locked)
    c._start_session_locked = start

    async def run():
        await _one_keepalive(c)
        assert old.stops >= 1
        assert dev.session is None
        assert closes == [True]
        assert start.await_count == 0
        assert dev.connect_calls == 0

        await _one_keepalive(c)
        assert dev.session is None
        assert dev.connect_calls == 0

        assert await c.button("CROSS") is True

    asyncio.run(run())
    assert start.await_count == 1
    assert dev.connect_calls == 1
    assert dev.session is not None and dev.session is not old
    assert c.session_ready()
    assert dev.events == [("button", "CROSS", "tap", dev.session)]


@pytest.mark.parametrize("kind", ["stopped", "not_running", "host_disconnect", "silent"])
def test_button_replaces_dead_session_before_keepalive_runs(kind):
    dev, old, proto, c = _stale_setup(is_on=True)
    _button_controller(c, dev)
    _end_session(old, dev, kind)
    if kind == "silent":
        c._last_stream_rx -= daemon.SESSION_STALE_S + 5

    assert asyncio.run(c.button("CROSS")) is True
    assert dev.session is not None and dev.session is not old
    assert dev.connect_calls == 1
    assert dev.events == [("button", "CROSS", "tap", dev.session)]


@pytest.mark.parametrize("kind", ["stopped", "host_disconnect", "silent"])
def test_explicit_reconnect_after_background_disconnect(kind):
    dev, old, proto, c = _stale_setup(is_on=True)
    _end_session(old, dev, kind)
    if kind == "silent":
        c._last_stream_rx -= daemon.SESSION_STALE_S + 5

    async def run():
        await _one_keepalive(c)
        await c.ensure_session(force=True)
        # Reconnecting an existing, ready-looking stale session must replace it.
        current = dev.session
        attach_stream(current)
        c._watch_stream()
        c._last_stream_rx -= daemon.SESSION_STALE_S + 5
        assert await c.ensure_session(force=True) is True
        assert dev.session is not current

    asyncio.run(run())
    assert dev.connect_calls == 2
    assert c.session_ready()


def test_ensure_session_replaces_silent_stale_session_directly():
    dev, old, proto, c = _stale_setup(is_on=True)
    _button_controller(c, dev)
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    assert asyncio.run(c.ensure_session()) is True
    assert dev.session is not old
    assert dev.connect_calls == 1


def test_concurrent_buttons_after_silent_stale_share_one_new_session():
    dev, old, proto, c = _stale_setup(is_on=True)
    _button_controller(c, dev)
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5

    async def run():
        return await asyncio.gather(c.button("CROSS"), c.button("CIRCLE"))

    assert asyncio.run(run()) == [True, True]
    assert dev.connect_calls == 1
    assert len(dev.events) == 2


def test_repeated_background_cleanup_has_no_cooldown():
    dev, old, proto, c = _stale_setup(is_on=True)

    async def run():
        assert await c.check_stale_session() is False
        for _ in range(2):
            current = open_ready_session(dev)
            current.disconnect_reason = "disconnected"
            assert await c.check_stale_session() is True
            assert dev.session is None
        assert dev.connect_calls == 0

    asyncio.run(run())


def test_keepalive_cleans_ended_session_when_ps5_goes_to_rest():
    dev, old, proto, c = _stale_setup(is_on=False)
    _end_session(old, dev, "stopped")
    c.clear_media_info = lambda: None
    c._psn = None
    asyncio.run(_one_keepalive(c))
    assert dev.session is None
    assert dev.connect_calls == 0
