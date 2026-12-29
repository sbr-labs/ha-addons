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
    c._last_auto_recycle = 0.0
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


def test_silent_ready_session_is_recycled_when_ps5_on():
    dev, old, proto, c = _stale_setup(is_on=True)
    rx(proto)
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    assert c.session_ready()  # pyremoteplay still claims ready
    assert asyncio.run(c.check_stale_session()) is True
    assert old.stops >= 1
    assert dev.session is not old
    assert c.session_ready()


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


def test_recycle_respects_cooldown_and_pause():
    dev, old, proto, c = _stale_setup(is_on=True)
    c._pause_until = asyncio.run(_loop_time()) + 60
    c._last_stream_rx -= daemon.SESSION_STALE_S + 5
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.session is old
    c._pause_until = 0.0
    c._last_auto_recycle = time.monotonic()
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.session is old


async def _loop_time():
    return asyncio.get_event_loop().time()


def test_no_session_is_never_auto_connected():
    dev = FakeDevice()
    c = make(dev)
    assert asyncio.run(c.check_stale_session()) is False
    assert dev.connect_calls == 0
