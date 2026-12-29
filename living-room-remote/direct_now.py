"""Direct now-playing reads from living-room devices.

No Home Assistant player and no Remote 3 player. Hosts and pairing material
are read from the Home Assistant config already on the box and are never logged.
"""

from __future__ import annotations

import asyncio
import atexit
import base64
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse

if "/data/pydeps" not in sys.path and Path("/data/pydeps").is_dir():
    sys.path.insert(0, "/data/pydeps")

_lock = threading.Lock()
_cache = {}
_SKY_AGENT = "SKYPLUS_skyplus"
_EPG_HEADERS = {
    "X-SkyOTT-Proposition": "SKYQ",
    "X-SkyOTT-Provider": "SKY",
    "X-SkyOTT-Territory": "GB",
}
_HEX_TAIL = re.compile(r"([0-9A-Fa-f]+)$")
_SYSTEM_APPS = {
    "com.bskyb.broadcastmetrics.titan",
    "com.bskyb.epgui",
    "com.bskyb.localstore.titan",
    "com.bskyb.metriccollector.titan",
    "com.bskyb.metricextentedinfo.titan",
    "com.bskyb.metricstore.titan",
    "com.bskyb.metricuploader.titan",
}


def _cached(key, ttl, loader):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = loader()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def forget_cache(key):
    with _lock:
        _cache.pop(key, None)


_APP_LOGO_RULES = (
    ("iplayer", "iplayer"),
    ("primevideo", "prime"),
    ("prime", "prime"),
    ("paramount", "paramount"),
    ("discovery", "discovery"),
    ("disney", "disney"),
    ("netflix", "netflix"),
    ("youtube", "youtube"),
    ("spotify", "spotify"),
    ("itvx", "itvx"),
    ("itvplayer", "itvx"),
    ("itv", "itvx"),
    ("all4", "channel4"),
    ("channel4", "channel4"),
    ("my5", "my5"),
    ("channel5", "my5"),
)

_denon_pending = None
_denon_last = None
_denon_pending_until = 0.0
_denon_confirming = False
_denon_confirm_lock = threading.Lock()


def _entries():
    path = Path("/config/.storage/core.config_entries")
    try:
        data = json.loads(path.read_text())
    except Exception:
        return []
    return (data.get("data") or {}).get("entries") or []


def _entry(domain, title=""):
    fallback = None
    for entry in _entries():
        if entry.get("domain") != domain:
            continue
        if title and str(entry.get("title") or "") == title:
            return entry
        if fallback is None:
            fallback = entry
    return fallback


def _host(domain, title=""):
    entry = _entry(domain, title) or {}
    data = entry.get("data") or {}
    return str(data.get("host") or data.get("address") or "").strip()


def _sky_host():
    fallback = ""
    for entry in _entries():
        if entry.get("domain") != "skyq":
            continue
        data = entry.get("data") or {}
        host = str(data.get("host") or "").strip()
        name = str(data.get("name") or entry.get("title") or "")
        if not host:
            continue
        if name == "Sky Q":
            return host
        if "mini" not in name.lower() and not fallback:
            fallback = host
    return fallback


def _http_json(url, headers=None, timeout=4):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def _sky_json(path):
    host = _sky_host()
    if not host:
        return None
    return _http_json(f"http://{host}:9006/as/{path}")


def _xml_text(root, name):
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == name and node.text:
            return node.text.strip()
    return ""


def _sky_control():
    def load():
        host = _sky_host()
        if not host:
            return ""
        for idx in (2, 5, 1, 3, 0, 4, 6, 7, 8, 9):
            req = urllib.request.Request(
                f"http://{host}:49153/description{idx}.xml",
                headers={"User-Agent": _SKY_AGENT},
            )
            try:
                with urllib.request.urlopen(req, timeout=4) as resp:
                    raw = resp.read()
                root = ET.fromstring(raw)
            except Exception:
                continue
            control = ""
            service_id = ""
            for node in root.iter():
                tag = node.tag.rsplit("}", 1)[-1]
                if tag == "serviceId" and node.text:
                    service_id = node.text.strip()
                if tag == "controlURL" and node.text and service_id == "urn:nds-com:serviceId:SkyPlay":
                    control = node.text.strip()
                    break
            if control:
                if not control.startswith("http"):
                    control = f"http://{host}:49153{control if control.startswith('/') else '/' + control}"
                return control
        return ""
    return _cached("sky_control", 300, load)


def _sky_soap(method):
    control = _sky_control()
    if not control:
        return {}
    payload = (
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{method} xmlns:u="urn:schemas-nds-com:service:SkyPlay:2">'
        f"<InstanceID>0</InstanceID></u:{method}></s:Body></s:Envelope>"
    ).encode()
    req = urllib.request.Request(control, data=payload, method="POST")
    req.add_header("Content-Type", "text/xml; charset=utf-8")
    req.add_header("SOAPACTION", f'"urn:schemas-nds-com:service:SkyPlay:2#{method}"')
    req.add_header("User-Agent", _SKY_AGENT)
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            root = ET.fromstring(resp.read())
    except Exception:
        return {}
    names = ("CurrentURI", "MediaDuration", "CurrentTransportState", "RelTime", "TrackDuration")
    return {name: _xml_text(root, name) for name in names}


def _sky_app_titles():
    def load():
        body = _sky_json("apps") or {}
        items = body.get("apps") if isinstance(body, dict) else body
        titles = {}
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                app_id = str(item.get("appId") or item.get("id") or "").strip()
                title = str(item.get("title") or item.get("label") or "").strip()
                if app_id and title:
                    titles[app_id] = title
        return titles
    return _cached("sky_apps", 300, load)


def _norm_app(value):
    return "".join(char for char in str(value or "").casefold() if char.isalnum())


def _sky_logo_slug(value):
    norm = _norm_app(value)
    if not norm:
        return ""
    for needle, slug in _APP_LOGO_RULES:
        if needle in norm:
            return slug
    return ""


def _sky_logo_bytes(app_id, title=""):
    slug = _sky_logo_slug(app_id) or _sky_logo_slug(title)
    if not slug:
        return b""
    roots = (
        Path(__file__).resolve().parent / "sky_app_icons",
        Path("/data/sky_app_icons"),
        Path("/app/sky_app_icons"),
    )
    for root in roots:
        path = root / f"app_{slug}.png"
        if path.is_file():
            return path.read_bytes()
    return b""


def _sky_foreground():
    def load():
        host = _sky_host()
        if not host:
            return {}
        try:
            import websockets
        except Exception:
            return {}

        async def once():
            url = f"ws://{host}:9006/as/apps/status"
            async with websockets.connect(url, open_timeout=3, close_timeout=1) as ws:
                raw = await asyncio.wait_for(ws.recv(), timeout=3)
            return json.loads(raw)

        try:
            data = asyncio.run(once())
        except Exception:
            return {}
        titles = _sky_app_titles()
        for item in (data.get("apps") or []):
            if not isinstance(item, dict):
                continue
            app_id = str(item.get("appId") or "").strip()
            status = str(item.get("status") or "").upper()
            if status != "VISIBLE" or not app_id or app_id in _SYSTEM_APPS:
                continue
            title = titles.get(app_id) or str(item.get("title") or app_id)
            return {"id": app_id, "title": title}
        return {}
    return _cached("sky_visible", 2, load) or {}


def _sky_services():
    def load():
        body = _sky_json("services") or {}
        items = body.get("services") if isinstance(body, dict) else []
        found = {}
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("sid") is not None:
                    found[str(item.get("sid"))] = str(item.get("t") or "").strip()
        return found
    return _cached("sky_services", 300, load)


def _epg_events(sid, day):
    key = f"epg:{sid}:{day}"

    def load():
        events = []
        urls = (
            f"http://atlantis.epgsky.com/as/schedule/{day}/{sid}",
            f"https://awk.epgsky.com/hawk/linear/schedule/{day}/{sid}",
        )
        for url in urls:
            headers = _EPG_HEADERS if "atlantis" in url else None
            body = _http_json(url, headers=headers, timeout=6)
            if not isinstance(body, dict):
                continue
            schedule = body.get("schedule") or []
            events = (schedule[0].get("events") if schedule else []) or []
            if events:
                break
        return events
    return _cached(key, 120, load)


def _current_event(sid):
    now = time.time()
    today = datetime.now(timezone.utc)
    for offset in (0, -1):
        day = (today + timedelta(days=offset)).strftime("%Y%m%d")
        for event in _epg_events(sid, day):
            try:
                start = float(event.get("st") or 0)
                duration = float(event.get("d") or 0)
            except (TypeError, ValueError):
                continue
            if start > 10_000_000_000:
                start /= 1000.0
                if duration > 100_000:
                    duration /= 1000.0
            if start and duration > 0 and start <= now < start + duration:
                return start, duration, event
    return None


def _programme_image(uuid):
    uuid = str(uuid or "").strip()
    if not uuid:
        return ""
    return f"https://images.metadata.sky.com/pd-image/{quote(uuid, safe='')}/16-9"


def _info_line(event):
    if not isinstance(event, dict):
        return ""
    parts = []
    title = str(event.get("t") or "").strip()
    if title:
        parts.append(title)
    season = event.get("seasonnumber")
    episode = event.get("episodenumber")
    if season and episode:
        parts.append(f"Series {season}, episode {episode}")
    elif episode:
        parts.append(f"Episode {episode}")
    synopsis = str(event.get("sy") or "").strip()
    if synopsis:
        parts.append(synopsis)
    return " · ".join(parts)


_PVR_URI = re.compile(r"pvr(?::/*|/)(P?)([0-9a-f]+)(?:[/?#].*)?$", re.I)
_pvr_lock = threading.RLock()
_pvr_metadata = {}
_pvr_failed = {}
_pvr_clock = None
_pvr_clock_loaded = False
_pvr_clock_saved = 0.0


def _sky_pvr_id(uri):
    # pyskyqremote: file://pvr/<hex id> maps to /as/pvr/details/P<hex id>.
    match = _PVR_URI.search(str(uri or "").strip())
    if not match:
        return ""
    return "P" + match.group(2).upper()


def _pvr_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number or number in (float("inf"), float("-inf")) or number < 0:
        return 0.0
    return number


def _pvr_lookup(pvrid):
    details = _sky_json(f"pvr/details/{quote(pvrid, safe='')}")
    if isinstance(details, dict):
        record = details.get("details")
        if not isinstance(record, dict):
            record = details
        if record.get("t") or record.get("title"):
            return record
    offset = 0
    for _ in range(10):
        listing = _sky_json(f"pvr/?limit=200&offset={offset}")
        items = listing.get("pvrItems") if isinstance(listing, dict) else None
        if not isinstance(items, list) or not items:
            break
        for item in items:
            if isinstance(item, dict) and str(item.get("pvrid") or "").upper() == pvrid:
                if item.get("t") or item.get("title"):
                    return item
        offset += len(items)
        total = listing.get("totalPvrItems")
        if isinstance(total, int) and offset >= total:
            break
    return None


def _sky_recording(pvrid):
    if not pvrid:
        return {}
    with _pvr_lock:
        cached = _pvr_metadata.get(pvrid)
        if cached is not None:
            return cached
        now = time.monotonic()
        failed = _pvr_failed.get(pvrid)
        if failed is not None and now - failed < 10:
            return {}
        record = _pvr_lookup(pvrid)
        if not record:
            if len(_pvr_failed) >= 200:
                _pvr_failed.clear()
            _pvr_failed[pvrid] = time.monotonic()
            return {}
        title = str(record.get("t") or record.get("title") or "").strip()
        channel = str(record.get("cn") or "").strip()
        sid = str(record.get("osid") or "").strip()
        if not channel and sid:
            channel = _sky_services().get(sid) or ""
        season = record.get("seasonnumber")
        episode = record.get("episodenumber")
        episode_parts = []
        if season and episode:
            episode_parts.append(f"Series {season}, episode {episode}")
        elif episode:
            episode_parts.append(f"Episode {episode}")
        subtitle = str(record.get("episodetitle") or record.get("episodeTitle") or record.get("subtitle") or "").strip()
        if subtitle and subtitle != title:
            episode_parts.append(subtitle)
        episode_text = " · ".join(episode_parts)
        synopsis = str(record.get("sy") or "").strip()
        duration = 0.0
        keys = ("schd", "finald") if str(record.get("status") or "").upper() == "RECORDING" else ("finald", "schd")
        for key in keys:
            duration = _pvr_number(record.get(key))
            if duration > 0:
                break
        fallback = ""
        if sid and channel:
            fallback = (
                f"https://imageservice.sky.com/logo/skychb_{quote(sid, safe='')}{_norm_app(channel)}/600/600"
                "?territory=GB&provider=SKY&proposition=SKYQ"
            )
        artwork = _programme_image(record.get("programmeuuid")) or fallback
        detail = " · ".join(part for part in (channel, episode_text, synopsis) if part and part != title)
        metadata = {
            "title": title,
            "detail": detail or "Recording",
            "channel": channel,
            "episode": episode_text,
            "synopsis": synopsis,
            "duration": duration or None,
            "artwork_url": artwork,
            "fallback_artwork_url": fallback if fallback != artwork else "",
            "saved_position": _pvr_number(record.get("lp")),
        }
        _pvr_failed.pop(pvrid, None)
        if len(_pvr_metadata) >= 200:
            _pvr_metadata.pop(next(iter(_pvr_metadata)))
        _pvr_metadata[pvrid] = metadata
        return metadata


def _pvr_clock_path():
    # Only the running add-on persists playback tracking across its restarts.
    if Path(__file__).resolve().parent == Path("/app"):
        directory = Path(os.environ.get("DATA_DIR") or "/data")
        if directory.is_dir():
            return directory / "sky_recording_clock.json"
    return None


def _save_pvr_clock():
    global _pvr_clock_saved
    _pvr_clock_saved = time.time()
    path = _pvr_clock_path()
    if path is None:
        return
    try:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(_pvr_clock))
        os.replace(temporary, path)
    except OSError:
        pass


def _load_pvr_clock():
    global _pvr_clock, _pvr_clock_loaded
    if _pvr_clock_loaded:
        return
    _pvr_clock_loaded = True
    path = _pvr_clock_path()
    if path is None:
        return
    try:
        saved = json.loads(path.read_text())
        if isinstance(saved, dict) and saved.get("id") and time.time() - float(saved.get("at") or 0) < 300:
            _pvr_clock = saved
    except (OSError, ValueError, TypeError):
        pass


def _clear_pvr_clock():
    global _pvr_clock
    with _pvr_lock:
        _load_pvr_clock()
        if _pvr_clock is not None:
            _pvr_clock = None
            _save_pvr_clock()


def _sky_recording_position(pvrid, metadata, state, media):
    global _pvr_clock
    now = time.time()
    duration = metadata.get("duration")
    with _pvr_lock:
        _load_pvr_clock()
        clock = _pvr_clock
        changed = False
        if not clock or clock.get("id") != pvrid:
            start = _pvr_number(metadata.get("saved_position"))
            if duration and start >= duration - 5:
                start = 0.0
            clock = {
                "id": pvrid,
                "position": start,
                "at": now,
                "state": state,
                "started": now,
                "probes": 0,
                "actual": False,
            }
            _pvr_clock = clock
            changed = True
        else:
            if clock.get("state") == "playing":
                clock["position"] = _pvr_number(clock.get("position")) + max(0.0, now - float(clock.get("at") or now))
            clock["at"] = now

        # This firmware reports 00:00:00 for recordings. Check at the start and
        # shortly afterwards, and keep polling only when the box supplies a time.
        probes = int(clock.get("probes") or 0)
        if clock.get("actual") or probes == 0 or (probes == 1 and now - float(clock.get("started") or now) >= 10):
            info = _sky_soap("GetPositionInfo")
            clock["probes"] = min(probes + 1, 2)
            actual = _clock_seconds(info.get("RelTime"))
            if actual is not None:
                clock["position"] = actual
                clock["actual"] = True

        if not duration:
            duration = _clock_seconds(media.get("MediaDuration"))
        if duration:
            clock["position"] = min(_pvr_number(clock.get("position")), duration)
        if clock.get("state") != state:
            changed = True
        clock["state"] = state
        if changed or now - _pvr_clock_saved >= 30:
            _save_pvr_clock()
        return clock["position"], duration, not clock.get("actual")


def _series_name(title):
    text = re.sub(r"^(new|live|premiere)\s*:\s*", "", str(title or "").strip(), flags=re.I)
    return re.split(r"\s*:\s+|\s+-\s+", text, maxsplit=1)[0].strip().casefold()


def _live_artwork_alternatives(sid, channel, event, primary):
    """Find other Sky images for the same programme or series, then the channel logo."""
    urls = []

    def add(url):
        if url and url != primary and url not in urls:
            urls.append(url)

    if isinstance(event, dict) and event:
        add(_programme_image(event.get("seasonuuid")))
        add(_programme_image(event.get("seriesuuid")))
        series = str(event.get("seriesuuid") or "")
        name = _series_name(event.get("t"))
        today = datetime.now(timezone.utc)
        related = []
        for offset in (0, -1):
            day = (today + timedelta(days=offset)).strftime("%Y%m%d")
            with _lock:
                hit = _cache.get(f"epg:{sid}:{day}")
            for other in (hit[1] if hit else []) or []:
                if not isinstance(other, dict) or other is event:
                    continue
                same_series = bool(series and str(other.get("seriesuuid") or "") == series)
                same_name = bool(name and _series_name(other.get("t")) == name)
                if same_series or same_name:
                    url = _programme_image(other.get("programmeuuid"))
                    if url and url not in related:
                        related.append(url)
        for url in related[:3]:
            add(url)
    if sid and channel:
        add(
            f"https://imageservice.sky.com/logo/skychb_{quote(sid, safe='')}{_norm_app(channel)}/600/600"
            "?territory=GB&provider=SKY&proposition=SKYQ"
        )
    return urls


def sky_now():
    def load():
        transport = _sky_soap("GetTransportInfo")
        media = _sky_soap("GetMediaInfo")
        raw_state = str(transport.get("CurrentTransportState") or "")
        if raw_state in {"POWERED OFF", "STANDBY"}:
            _clear_pvr_clock()
            return {"title": "", "detail": "", "state": "off", "position": None, "duration": None, "artwork_url": "", "source": "sky"}
        state = "playing" if raw_state in {"PLAYING", "TRANSITIONING"} else ("paused" if raw_state == "PAUSED_PLAYBACK" else raw_state.lower())
        uri = str(media.get("CurrentURI") or "")
        lower = uri.lower()
        if uri and "pvr" not in lower:
            _clear_pvr_clock()
        foreground = {} if ("pvr" in lower or "xsi" in lower) else _sky_foreground()
        app = str(foreground.get("title") or "")
        app_id = str(foreground.get("id") or "")
        if "pvr" in lower:
            pvrid = _sky_pvr_id(uri)
            record = _sky_recording(pvrid)
            media_state = state or "playing"
            position = None
            duration = record.get("duration")
            estimated = True
            if record:
                position, duration, estimated = _sky_recording_position(pvrid, record, media_state, media)
            return {
                "title": record.get("title") or "Recording",
                "detail": record.get("detail") or "Recording",
                "state": media_state,
                "position": position,
                "duration": duration,
                "artwork_url": record.get("artwork_url") or "",
                "fallback_artwork_url": record.get("fallback_artwork_url") or "",
                "source": "sky",
                "media_type": "recording",
                "channel": record.get("channel") or "",
                "episode": record.get("episode") or "",
                "synopsis": record.get("synopsis") or "",
                "recording_id": pvrid,
                "position_estimated": estimated,
            }
        if "xsi" in lower:
            match = _HEX_TAIL.search(uri)
            sid = ""
            if match:
                try:
                    sid = str(int(match.group(1), 16))
                except ValueError:
                    sid = match.group(1)
            channel = _sky_services().get(sid) or ""
            current = _current_event(sid) if sid else None
            programme = ""
            position = None
            duration = None
            detail = ""
            artwork = ""
            if current:
                start, duration, event = current
                programme = str(event.get("t") or "").strip()
                position = min(max(0.0, time.time() - start), duration)
                detail = _info_line(event)
                artwork = _programme_image(event.get("programmeuuid"))
            alternatives = _live_artwork_alternatives(sid, channel, current[2] if current else {}, artwork)
            return {
                "title": channel or programme or "Sky Q",
                "detail": detail if detail and detail != channel else programme,
                "state": state or "playing",
                "position": position,
                "duration": duration,
                "artwork_url": artwork or (alternatives.pop(0) if alternatives else ""),
                "artwork_alternatives": alternatives,
                "sky_live": True,
                "source": "sky",
            }
        if app:
            logo = _sky_logo_bytes(app_id, app)
            return {
                "title": app,
                "detail": "Sky Q",
                "state": state or "playing",
                "position": None,
                "duration": None,
                "artwork_url": "",
                "artwork_bytes": logo,
                "artwork_type": "image/png" if logo else "",
                "source": "sky",
            }
        return {
            "title": "",
            "detail": "",
            "state": state,
            "position": None,
            "duration": None,
            "artwork_url": "",
            "source": "sky",
        }
    return _cached("sky_now", 0.4, load)


_denon_read_lock = threading.Lock()


def _denon_lines(commands):
    host = _host("denonavr")
    if not host:
        return {}
    if not _denon_read_lock.acquire(timeout=2):
        return {}
    try:
        found = {}
        try:
            sock = socket.create_connection((host, 23), timeout=1)
        except Exception:
            return {}
        try:
            sock.sendall(b"".join(command for command, _prefix in commands))
            buf = b""
            deadline = time.monotonic() + 1.2
            while time.monotonic() < deadline:
                sock.settimeout(max(0.01, deadline - time.monotonic()))
                try:
                    chunk = sock.recv(1024)
                except Exception:
                    break
                if not chunk:
                    break
                buf += chunk
                text = buf.decode("latin1", "replace")
                parts = text.replace("\n", "\r").split("\r")
                for line in parts[:-1]:
                    line = line.strip()
                    for _command, prefix in commands:
                        if prefix == "MV" and line.startswith("MVMAX"):
                            continue
                        if line.startswith(prefix) and prefix not in found:
                            found[prefix] = line
                            break
                if all(prefix in found for _command, prefix in commands):
                    break
            return found
        except Exception:
            return found
        finally:
            sock.close()
    finally:
        _denon_read_lock.release()


_denon_load_lock = threading.Lock()
_denon_generation = 0
_denon_upnp_seen = False
_denon_telnet_retry = 0.0
_denon_change_callback = None
_denon_monitor_started = False
_DENON_TTL = 0.3


def _denon_unknown():
    return {"volume": None, "muted": None, "source": "", "power": "", "source_name": "denon"}


def _denon_upnp(host):
    """Read the main zone over UPnP, which remains available while another client holds telnet."""
    global _denon_upnp_seen
    if not host:
        return None
    service = "urn:schemas-upnp-org:service:RenderingControl:1"
    body = (
        '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:GetCurrentState xmlns:u="{service}"></u:GetCurrentState>'
        '</s:Body></s:Envelope>'
    ).encode()
    try:
        request = urllib.request.Request(
            f"http://{host}:60006/upnp/control/renderer_dvc/RenderingControl",
            data=body,
            headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#GetCurrentState"'},
        )
        with urllib.request.urlopen(request, timeout=0.6) as response:
            root = ET.fromstring(response.read())
        current = next((el for el in root.iter() if el.tag.split("}")[-1] == "CurrentState"), None)
        if current is None:
            return None
        if len(current) == 0 and (current.text or "").strip():
            current = ET.fromstring(current.text)
        instance = next(
            (el for el in current.iter() if el.tag.split("}")[-1] == "InstanceID" and el.get("val") == "0"),
            None,
        )
        if instance is None:
            return None
        # Zone1 is the receiver's main zone. The Master entries here describe the network player.
        values = {}
        for el in instance:
            tag = el.tag.split("}")[-1]
            if tag in ("Volume", "Mute") and el.get("channel") == "Zone1":
                values[tag] = str(el.get("val") or "").strip().lower()
        volume = float(values["Volume"])
        mute = {"0": False, "false": False, "1": True, "true": True}.get(values.get("Mute"))
        if not (0 <= volume <= 100) or mute is None:
            return None
        _denon_upnp_seen = True
        return {
            "volume": int(volume) if volume.is_integer() else volume,
            "muted": mute,
            "source": "",
            "power": "",
            "source_name": "denon",
        }
    except Exception:
        return None


def _denon_http_status(host):
    """Read main-zone HTTP status. This endpoint can remain frozen, so callers must verify it."""
    if not host:
        return None
    try:
        req = urllib.request.Request(f"http://{host}:8080/goform/formMainZone_MainZoneXmlStatusLite.xml")
        with urllib.request.urlopen(req, timeout=0.6) as response:
            root = ET.fromstring(response.read())
        mv_raw = (root.findtext(".//MasterVolume/value") or "").strip()
        mu_raw = (root.findtext(".//Mute/value") or "").strip().lower()
        if mv_raw in ("--", "---"):
            volume = 0.0
        else:
            volume = round(80.0 + float(mv_raw), 1)
        mute = {"on": True, "off": False, "1": True, "0": False}.get(mu_raw)
        if not (0 <= volume <= 98) or mute is None:
            return None
        return {
            "volume": int(volume) if float(volume).is_integer() else volume,
            "muted": mute,
            "source": (root.findtext(".//InputFuncSelect/value") or "").strip(),
            "power": (root.findtext(".//Power/value") or "").strip(),
            "source_name": "denon",
        }
    except Exception:
        return None


_denon_http_trust = {"checked": 0.0, "previous": None, "live": False, "verified": 0.0}
_denon_raw_mute = None


def _denon_check_http(host, upnp):
    now = time.monotonic()
    trust = _denon_http_trust
    if trust["checked"] and now - trust["checked"] < 5.0:
        return
    trust["checked"] = now
    http = _denon_http_status(host)
    if http is None:
        trust["live"] = False
        return
    key = (http["volume"], http["muted"])
    previous = trust["previous"]
    trust["previous"] = key
    # UPnP reports whole numbers and can vary by one step.
    agrees = http["muted"] == upnp["muted"] and abs(http["volume"] - upnp["volume"]) <= 1
    if not agrees:
        trust["live"] = False
    elif previous is not None and previous != key:
        # HTTP has demonstrated that it follows a real change.
        trust["live"] = True
    if trust["live"]:
        trust["verified"] = now


def _denon_http_looks_stuck(http):
    """The HTTP status endpoint has frozen at -50.0 dB (30%) and muted."""
    try:
        return bool(http.get("muted")) and abs(float(http.get("volume")) - 30.0) < 0.05
    except (TypeError, ValueError):
        return False


def _denon_http_disagrees(http, upnp):
    if upnp is None:
        return False
    if bool(upnp.get("muted")) != bool(http.get("muted")):
        return True
    try:
        return abs(float(upnp.get("volume")) - float(http.get("volume"))) >= 3
    except (TypeError, ValueError):
        return False


def _denon_load():
    global _denon_telnet_retry, _denon_raw_mute
    _denon_raw_mute = None
    host = _host("denonavr")
    if not host:
        return _denon_unknown()
    # HTTP status is the primary reading: it reports half steps and the real mute and power.
    http = _denon_http_status(host)
    if http is not None and not _denon_http_looks_stuck(http):
        _denon_raw_mute = http["muted"]
        return dict(http, _transport="http")
    upnp = _denon_upnp(host)
    if http is not None:
        # HTTP says 30% muted. Trust it only when UPnP agrees; otherwise it is the frozen reading.
        if upnp is not None and not _denon_http_disagrees(http, upnp):
            _denon_raw_mute = http["muted"]
            return dict(http, _transport="http")
    if upnp is not None:
        _denon_raw_mute = upnp["muted"]
        return upnp
    if _denon_upnp_seen or time.monotonic() < _denon_telnet_retry:
        return _denon_unknown()

    lines = _denon_lines(((b"MV?\r", "MV"), (b"MU?\r", "MU"), (b"SI?\r", "SI"), (b"PW?\r", "PW")))
    volume = None
    match = re.fullmatch(r"MV(\d{2})(\d)?", (lines.get("MV") or "").strip().upper())
    if match:
        volume = int(match.group(1))
        if match.group(2):
            volume += int(match.group(2)) / 10
    muted = {"MUON": True, "MUOFF": False}.get((lines.get("MU") or "").strip().upper())
    if volume is None or muted is None:
        _denon_telnet_retry = time.monotonic() + 10
        return _denon_unknown()
    _denon_raw_mute = muted
    return {
        "volume": volume,
        "muted": muted,
        "source": (lines.get("SI") or "")[2:],
        "power": lines.get("PW") or "",
        "source_name": "denon",
    }


def _pending_denon():
    with _lock:
        if _denon_pending and time.time() < _denon_pending_until:
            return dict(_denon_pending)
    return None


def _denon_key(value):
    value = value or {}
    return value.get("volume"), value.get("muted")


def _denon_notify(previous, current):
    callback = _denon_change_callback
    if callback and _denon_key(previous) != _denon_key(current):
        try:
            callback()
        except Exception:
            pass


_denon_filter = {"state": None, "samples": [], "reset": False, "fast_until": 0.0}


def _denon_smooth(reading):
    """Suppress isolated UPnP fluctuations while retaining real changes."""
    f = _denon_filter
    now = time.monotonic()
    reading = dict(reading)
    transport = reading.pop("_transport", "upnp")
    if reading.get("volume") is None:
        # Never present a retained value as current when the receiver cannot be read.
        # The first successful read after a failure becomes the new baseline.
        f["samples"] = []
        f["state"] = None
        return reading
    if f["reset"]:
        f["samples"] = []
        f["reset"] = False
    state = f["state"]
    if state is None or transport == "http":
        f["state"] = dict(reading)
        f["samples"] = [(now, reading["volume"], reading["muted"])]
        return reading

    samples = [x for x in f["samples"] if now - x[0] <= 4.0]
    # Confirmation polling can run faster than the monitor; avoid counting a burst as stability.
    if samples and now - samples[-1][0] < 0.25:
        samples[-1] = (samples[-1][0], reading["volume"], reading["muted"])
    else:
        samples.append((now, reading["volume"], reading["muted"]))
    samples = samples[-5:]
    f["samples"] = samples

    result = dict(reading)
    volume = reading["volume"]
    muted = reading["muted"]
    fast = now < f["fast_until"]
    required = 2 if fast else 4
    if volume != state["volume"]:
        recent = samples[-3:] if fast else samples
        count = sum(1 for x in recent if x[1] == volume)
        current = sum(1 for x in recent if x[1] == state["volume"])
        if count < required or count <= current:
            result["volume"] = state["volume"]
    if muted != state["muted"]:
        if len(samples) < 2 or samples[-2][2] != muted:
            result["muted"] = state["muted"]
    f["state"] = dict(result)
    return result


def _denon_refresh(force=False):
    global _denon_last
    if not _denon_load_lock.acquire(timeout=1.0):
        return _denon_unknown()
    try:
        with _lock:
            hit = _cache.get("denon")
            generation = _denon_generation
            previous = dict(_denon_last) if _denon_last else None
        if not force and hit and 0 <= time.time() - hit[0] < _DENON_TTL:
            return dict(hit[1])
        try:
            reading = _denon_load()
        except Exception:
            reading = _denon_unknown()
        with _lock:
            if generation != _denon_generation:
                # A command was sent while this read was in flight.
                if _denon_pending and time.time() < _denon_pending_until:
                    return dict(_denon_pending)
                return _denon_unknown()
            reading = _denon_smooth(reading)
            _cache["denon"] = (time.time(), dict(reading))
            _denon_last = dict(reading)
        _denon_notify(previous, reading)
        return dict(reading)
    finally:
        _denon_load_lock.release()


def _confirm_denon_later():
    global _denon_confirming
    with _denon_confirm_lock:
        if _denon_confirming:
            return
        _denon_confirming = True

    def run():
        global _denon_confirming, _denon_pending
        try:
            while True:
                time.sleep(0.15)
                with _lock:
                    generation = _denon_generation
                reading = _denon_refresh(force=True)
                with _lock:
                    pending = _denon_pending
                    if generation != _denon_generation:
                        continue
                    if (
                        not pending
                        or reading.get("volume") is None
                        or _denon_key(reading) == _denon_key(pending)
                        or time.time() >= _denon_pending_until
                    ):
                        _denon_pending = None
                        break
        except Exception:
            pass
        finally:
            with _denon_confirm_lock:
                _denon_confirming = False
        if _pending_denon() is not None:
            _confirm_denon_later()

    threading.Thread(target=run, name="denon-confirm", daemon=True).start()


def denon_snapshot():
    return denon_now()


def _volume_step(volume):
    return 0.5


def note_volume_command(button, before=None):
    global _denon_pending, _denon_pending_until, _denon_generation
    with _lock:
        if _denon_pending and time.time() < _denon_pending_until:
            current = dict(_denon_pending)
        else:
            current = dict(before or {})
        volume = current.get("volume")
        muted = current.get("muted")
        step = _volume_step(volume)
        if button == "VOLUME_UP":
            if volume is not None:
                volume = min(100, volume + step)
            muted = False if muted is not None else None
        elif button == "VOLUME_DOWN":
            if volume is not None:
                volume = max(0, volume - step)
            muted = False if muted is not None else None
        elif button == "MUTE":
            muted = (not muted) if isinstance(muted, bool) else None
        else:
            return current
        _denon_generation += 1
        _cache.pop("denon", None)
        _denon_filter["reset"] = True
        _denon_filter["fast_until"] = time.monotonic() + 2.0
        if volume is None or muted is None:
            _denon_pending = None
        else:
            current.update(volume=volume, muted=muted)
            _denon_pending = dict(current)
            _denon_pending_until = time.time() + 0.8
    _confirm_denon_later()
    return current


def denon_now():
    pending = _pending_denon()
    if pending is not None:
        _confirm_denon_later()
        return pending
    return _denon_refresh()


def denon_for_now():
    """Return the current Denon volume and mute, or unknown values if the read fails."""
    return denon_now()


def start_denon_monitor(callback):
    """Watch for changes made by any remote so the Live Activity updates promptly."""
    global _denon_change_callback, _denon_monitor_started
    with _lock:
        _denon_change_callback = callback
        if _denon_monitor_started:
            return
        _denon_monitor_started = True

    def run():
        while True:
            try:
                if _host("denonavr"):
                    denon_now()
            except Exception:
                pass
            time.sleep(0.5)

    threading.Thread(target=run, name="denon-monitor", daemon=True).start()


def _heos_command(command):
    host = _host("heos")
    if not host:
        return None
    try:
        sock = socket.create_connection((host, 1255), timeout=3)
    except Exception:
        return None
    sock.settimeout(3)
    try:
        sock.sendall((command + "\r\n").encode())
        buf = b""
        while b"\r\n" not in buf:
            chunk = sock.recv(8192)
            if not chunk:
                break
            buf += chunk
    except Exception:
        return None
    finally:
        sock.close()
    try:
        return json.loads(buf.decode("utf-8", "replace").split("\r\n")[0])
    except Exception:
        return None


def heos_now():
    def load():
        players = _heos_command("heos://player/get_players") or {}
        payload = players.get("payload") or []
        if not payload:
            return {"title": "", "detail": "", "state": "", "source": "heos"}
        pid = payload[0].get("pid")
        state_body = _heos_command(f"heos://player/get_play_state?pid={pid}") or {}
        message = str(((state_body.get("heos") or {}).get("message") or ""))
        state = ""
        if "state=" in message:
            state = message.split("state=", 1)[1].split("&", 1)[0]
        media = _heos_command(f"heos://player/get_now_playing_media?pid={pid}") or {}
        item = media.get("payload") or {}
        title = str(item.get("song") or item.get("station") or "").strip()
        detail = str(item.get("artist") or item.get("station") or item.get("album") or "").strip()
        if detail == title:
            detail = str(item.get("station") or "").strip()
            if detail == title:
                detail = ""
        return {
            "title": title,
            "detail": detail,
            "state": state,
            "station": str(item.get("station") or "").strip(),
            "artwork_url": str(item.get("image_url") or "").strip(),
            "source": "heos",
        }
    return _cached("heos", 2, load)


def _ws_frames(sock, payload):
    data = payload.encode()
    mask = os.urandom(4)
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
    if len(data) < 126:
        header = bytes([0x81, 0x80 | len(data)])
    else:
        header = bytes([0x81, 0x80 | 126]) + struct.pack(">H", len(data))
    sock.sendall(header + mask + masked)


def _ws_recv(sock):
    header = sock.recv(2)
    if len(header) < 2:
        return ""
    length = header[1] & 127
    if length == 126:
        length = struct.unpack(">H", sock.recv(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", sock.recv(8))[0]
    data = b""
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            break
        data += chunk
    return data.decode("utf-8", "replace")


def lg_now():
    def load():
        entry = _entry("webostv") or {}
        data = entry.get("data") or {}
        host = str(data.get("host") or "").strip()
        secret = str(data.get("client_secret") or "").strip()
        if not host or not secret:
            return {"app": "", "input": "", "power": "", "artwork_url": "", "source": "lg"}
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET / HTTP/1.1\r\nHost: {host}:3000\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
        try:
            sock = socket.create_connection((host, 3000), timeout=4)
        except Exception:
            return {"app": "", "input": "", "power": "", "artwork_url": "", "source": "lg"}
        sock.settimeout(4)
        try:
            sock.sendall(request)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                buf += chunk
            _ws_frames(sock, json.dumps({"type": "register", "id": "reg", "payload": {"client-key": secret}}))
            _ws_recv(sock)
            _ws_frames(sock, json.dumps({"type": "request", "id": "app", "uri": "ssap://com.webos.applicationManager/getForegroundAppInfo"}))
            app_body = json.loads(_ws_recv(sock) or "{}")
            app_id = str(((app_body.get("payload") or {}).get("appId") or ""))
            _ws_frames(sock, json.dumps({"type": "request", "id": "pwr", "uri": "ssap://com.webos.service.tvpower/power/getPowerState"}))
            power_body = json.loads(_ws_recv(sock) or "{}")
            power = str(((power_body.get("payload") or {}).get("state") or ""))
            label = app_id
            artwork = ""
            if app_id.startswith("com.webos.app.hdmi"):
                _ws_frames(sock, json.dumps({"type": "request", "id": "in", "uri": "ssap://tv/getExternalInputList"}))
                inputs = json.loads(_ws_recv(sock) or "{}")
                for item in ((inputs.get("payload") or {}).get("devices") or []):
                    if item.get("appId") == app_id:
                        label = str(item.get("label") or app_id)
                        artwork = str(item.get("icon") or "")
                        break
        except Exception:
            return {"app": "", "input": "", "power": "", "artwork_url": "", "source": "lg"}
        finally:
            sock.close()
        return {"app": app_id, "input": label, "power": power, "artwork_url": artwork, "source": "lg"}
    return _cached("lg", 3, load)


def _bluray_control():
    def load():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(2.5)
        try:
            sock.sendto(
                b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n',
                ("239.255.255.250", 1900),
            )
            locations = []
            try:
                while True:
                    data, _addr = sock.recvfrom(4096)
                    text = data.decode("latin1", "replace")
                    if "Panasonic" not in text and "panasonic" not in text.lower():
                        continue
                    for line in text.split("\r\n"):
                        if line.lower().startswith("location:"):
                            locations.append(line.split(":", 1)[1].strip())
            except Exception:
                pass
        finally:
            sock.close()
        for location in locations:
            try:
                with urllib.request.urlopen(location, timeout=4) as resp:
                    root = ET.fromstring(resp.read())
            except Exception:
                continue
            service = ""
            control = ""
            for node in root.iter():
                tag = node.tag.rsplit("}", 1)[-1]
                if tag == "serviceType" and node.text:
                    service = node.text.strip()
                if tag == "controlURL" and node.text and "AVTransport" in service:
                    control = urljoin(location, node.text.strip())
                    break
            if control:
                return control
        return ""
    return _cached("bluray_control", 300, load)


def _bluray_soap(action, inner):
    control = _bluray_control()
    if not control:
        return None
    payload = (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f"<s:Body>{inner}</s:Body></s:Envelope>"
    ).encode()
    req = urllib.request.Request(control, data=payload, method="POST")
    req.add_header("Content-Type", "text/xml; charset=utf-8")
    req.add_header("SOAPACTION", f'"urn:schemas-upnp-org:service:AVTransport:1#{action}"')
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            return ET.fromstring(resp.read())
    except Exception:
        return None


def _clock_seconds(value):
    parts = str(value or "").split(":")
    if len(parts) != 3:
        return None
    try:
        hours, minutes, seconds = (float(part) for part in parts)
    except ValueError:
        return None
    total = hours * 3600 + minutes * 60 + seconds
    return total if total > 0 else None


def bluray_now():
    def load():
        transport = _bluray_soap(
            "GetTransportInfo",
            '<u:GetTransportInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID></u:GetTransportInfo>',
        )
        state = _xml_text(transport, "CurrentTransportState") if transport is not None else ""
        media = _bluray_soap(
            "GetMediaInfo",
            '<u:GetMediaInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID></u:GetMediaInfo>',
        )
        title = ""
        artwork = ""
        if media is not None:
            meta = _xml_text(media, "CurrentURIMetaData")
            if "<dc:title>" in meta:
                title = meta.split("<dc:title>", 1)[1].split("</dc:title>", 1)[0].strip()
            for tag in ("upnp:albumArtURI", "albumArtURI"):
                marker = f"<{tag}>"
                if marker in meta:
                    artwork = meta.split(marker, 1)[1].split("<", 1)[0].strip()
                    break
        position = None
        duration = None
        info = _bluray_soap(
            "GetPositionInfo",
            '<u:GetPositionInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1"><InstanceID>0</InstanceID></u:GetPositionInfo>',
        )
        if info is not None:
            position = _clock_seconds(_xml_text(info, "RelTime"))
            duration = _clock_seconds(_xml_text(info, "TrackDuration"))
        mapped = {
            "PLAYING": "playing",
            "PAUSED_PLAYBACK": "paused",
            "STOPPED": "idle",
            "NO_MEDIA_PRESENT": "idle",
        }.get(state, state.lower())
        return {
            "title": title,
            "detail": "",
            "state": mapped,
            "position": position,
            "duration": duration if duration and duration > 0 else None,
            "artwork_url": artwork,
            "source": "bluray",
            "reachable": transport is not None,
        }
    return _cached("bluray", 2, load)


def _playstation_image_ok(payload):
    if not payload or len(payload) < 8000:
        return False
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if payload.startswith(b"\xff\xd8"):
        return payload.endswith(b"\xff\xd9")
    return False


def _playstation_fetch(url, timeout=6):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = resp.read()
            content_type = str(resp.headers.get("Content-Type") or "")
    except Exception:
        return b"", ""
    if not _playstation_image_ok(payload):
        return b"", ""
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        content_type = "image/png"
    elif payload.startswith(b"\xff\xd8"):
        content_type = "image/jpeg"
    return payload, content_type


def _playstation_catalog_banner(title_id):
    title_id = str(title_id or "").strip()
    if not re.fullmatch(r"[A-Z0-9_]{4,32}", title_id):
        return b"", ""
    url = (
        "https://m.np.playstation.com/api/catalog/v2/titles/"
        + quote(title_id, safe="")
        + "/concepts?age=99&country=GB&language=en-GB"
    )
    try:
        with urllib.request.urlopen(url, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return b"", ""
    item = payload[0] if isinstance(payload, list) and payload else payload
    images = ((item or {}).get("media") or {}).get("images") or []
    chosen = ""
    for preferred in ("SIXTEEN_BY_NINE_BANNER", "GAMEHUB_COVER_ART", "MASTER"):
        for image in images:
            if image.get("type") == preferred and image.get("url"):
                chosen = str(image.get("url") or "")
                break
        if chosen:
            break
    if not chosen:
        return b"", ""
    parsed = urlparse(chosen)
    if parsed.scheme not in ("https", "http") or (parsed.hostname or "") != "image.api.playstation.com":
        return b"", ""
    if not parsed.query and parsed.hostname == "image.api.playstation.com":
        chosen = chosen + "?w=1920"
    return _playstation_fetch(chosen, timeout=8)


def playstation_now():
    def load():
        try:
            with urllib.request.urlopen("http://127.0.0.1:8456/state", timeout=2) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception:
            return {"title": "", "detail": "", "state": "", "power": "", "source": "playstation"}
        app = str(body.get("app") or body.get("title") or "").strip()
        power = str(body.get("power") or body.get("status") or "").strip()
        image = str(body.get("image_url") or "")
        artwork_bytes, artwork_type = b"", ""
        artwork = ""
        parsed = urlparse(image)
        if app and parsed.path == "/cover":
            query = ("?" + parsed.query) if parsed.query else ""
            artwork_bytes, artwork_type = _playstation_fetch("http://127.0.0.1:8456/cover" + query, timeout=4)
        if app and not artwork_bytes:
            artwork_bytes, artwork_type = _playstation_catalog_banner(body.get("app_id") or body.get("title_id") or "")
        if not artwork_bytes and image:
            artwork = "http://127.0.0.1:8456/home_image"
        return {
            "title": app,
            "detail": "",
            "state": power,
            "power": power,
            "artwork_url": artwork,
            "artwork_bytes": artwork_bytes,
            "artwork_type": artwork_type,
            "source": "playstation",
        }
    return _cached("ps5", 2, load)



_ATV_CONF_CACHE = {"key": None, "conf": None, "at": 0.0}
_ATV_CONF_TTL = 300.0
_ATV_BACKOFF_STEPS = (1.0, 2.0, 4.0, 8.0, 15.0, 30.0)


def _apple_tv_entry():
    entry = _entry("apple_tv", "Apple TV 4K") or {}
    data = entry.get("data") or {}
    host = str(data.get("address") or data.get("host") or "").strip()
    stored = data.get("credentials") or {}
    if not host or not isinstance(stored, dict):
        return "", {}
    return host, stored


def _apple_tv_cred_key(host, stored):
    return (host, tuple(sorted((str(k), str(v)) for k, v in stored.items())))


def _apply_apple_tv_credentials(conf, stored, Protocol):
    by_value = {proto.value: proto for proto in Protocol}
    for k, value in stored.items():
        try:
            proto = by_value.get(int(k))
        except (TypeError, ValueError):
            proto = None
        if proto and value:
            conf.set_credentials(proto, value)


async def _apple_tv_conf(loop, host, stored, force_scan=False):
    import pyatv
    from pyatv.const import Protocol

    key = _apple_tv_cred_key(host, stored)
    now = time.monotonic()
    if (
        not force_scan
        and _ATV_CONF_CACHE["key"] == key
        and _ATV_CONF_CACHE["conf"] is not None
        and (now - _ATV_CONF_CACHE["at"]) < _ATV_CONF_TTL
    ):
        return _ATV_CONF_CACHE["conf"]
    found = await pyatv.scan(loop, hosts=[host], timeout=4)
    if not found and force_scan:
        # Fallback mDNS scan in case the Apple TV IP changed before HA updated.
        all_found = await pyatv.scan(loop, timeout=3)
        for item in all_found or []:
            if "apple" in str(getattr(item, "name", "") or "").lower():
                found = [item]
                break
        if not found and all_found:
            found = [all_found[0]]
    if not found:
        return None
    conf = found[0]
    _apply_apple_tv_credentials(conf, stored, Protocol)
    _ATV_CONF_CACHE["key"] = key
    _ATV_CONF_CACHE["conf"] = conf
    _ATV_CONF_CACHE["at"] = now
    return conf


def _invalidate_apple_tv_conf():
    _ATV_CONF_CACHE["conf"] = None
    _ATV_CONF_CACHE["at"] = 0.0


class _ATVDeviceListener:
    def __init__(self, manager, atv):
        self._manager = manager
        self._atv = atv

    def connection_lost(self, exception):
        print(f"[apple-tv] connection lost: {exception}", flush=True)
        self._manager._schedule_disconnect(self._atv, invalidate_conf=True)

    def connection_closed(self):
        print("[apple-tv] connection closed", flush=True)
        self._manager._schedule_disconnect(self._atv, invalidate_conf=False)


class _AppleTVManager:
    """Owns a single long-lived pyatv connection on one background asyncio thread."""

    def __init__(self, max_pending=6, backoff_steps=_ATV_BACKOFF_STEPS):
        self._state_lock = threading.Lock()
        self._loop = None
        self._thread = None
        self._stopping = False
        self._atv = None
        self._atv_key = None
        self._op_lock = None
        self._disconnected_event = None
        self._reconnect_task = None
        self._pending = 0
        self._max_pending = max_pending
        self._backoff_steps = tuple(backoff_steps)

    def start(self):
        with self._state_lock:
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                return True
            self._stopping = False
            ready = threading.Event()

            def runner():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self._op_lock = asyncio.Lock()
                self._disconnected_event = asyncio.Event()
                self._disconnected_event.set()
                self._reconnect_task = loop.create_task(self._reconnect_loop())
                ready.set()
                try:
                    loop.run_forever()
                finally:
                    try:
                        pending = asyncio.all_tasks(loop)
                        for task in pending:
                            task.cancel()
                        if pending:
                            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    except Exception:
                        pass
                    loop.close()

            self._thread = threading.Thread(target=runner, name="apple-tv-loop", daemon=True)
            self._thread.start()
        ready.wait(timeout=2.0)
        return self._loop is not None

    def close(self):
        with self._state_lock:
            self._stopping = True
            loop = self._loop
            thread = self._thread
        if loop is not None and loop.is_running():
            async def _shutdown():
                if self._reconnect_task is not None:
                    self._reconnect_task.cancel()
                    try:
                        await self._reconnect_task
                    except BaseException:
                        pass
                    self._reconnect_task = None
                self._close_active_atv()
                loop.call_soon(loop.stop)

            try:
                fut = asyncio.run_coroutine_threadsafe(_shutdown(), loop)
                fut.result(timeout=3.0)
            except Exception:
                try:
                    loop.call_soon_threadsafe(loop.stop)
                except Exception:
                    pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        with self._state_lock:
            self._loop = None
            self._thread = None
            self._atv = None
            self._atv_key = None
            self._pending = 0

    def _close_active_atv(self, target=None):
        atv = self._atv
        if atv is None:
            return
        if target is not None and atv is not target:
            return
        self._atv = None
        self._atv_key = None
        try:
            atv.listener = None
        except Exception:
            pass
        try:
            atv.close()
        except Exception:
            pass

    def _schedule_disconnect(self, atv, invalidate_conf=False):
        loop = self._loop
        if loop is None or not loop.is_running():
            return

        def _do():
            if invalidate_conf:
                _invalidate_apple_tv_conf()
            self._close_active_atv(target=atv)
            if self._disconnected_event is not None and not self._stopping:
                self._disconnected_event.set()

        try:
            loop.call_soon_threadsafe(_do)
        except Exception:
            pass

    async def _connect_once(self, host, stored, force_scan=False):
        import pyatv

        loop = asyncio.get_running_loop()
        conf = await _apple_tv_conf(loop, host, stored, force_scan=force_scan)
        if not conf:
            return None
        try:
            return await pyatv.connect(conf, loop)
        except Exception:
            if force_scan:
                raise
            _invalidate_apple_tv_conf()
            conf = await _apple_tv_conf(loop, host, stored, force_scan=True)
            if not conf:
                return None
            return await pyatv.connect(conf, loop)

    async def _reconnect_loop(self):
        attempt = 0
        while not self._stopping:
            if self._atv is not None:
                self._disconnected_event.clear()
                await self._disconnected_event.wait()
                continue
            host, stored = _apple_tv_entry()
            if not host or not stored:
                delay = self._backoff_steps[min(attempt, len(self._backoff_steps) - 1)]
                attempt += 1
                await asyncio.sleep(delay)
                continue
            key = _apple_tv_cred_key(host, stored)
            try:
                atv = await asyncio.wait_for(
                    self._connect_once(host, stored, force_scan=(attempt > 0)),
                    timeout=6.0,
                )
            except Exception as exc:
                print(f"[apple-tv] reconnect failed (attempt {attempt + 1}): {exc}", flush=True)
                _invalidate_apple_tv_conf()
                atv = None
            if self._stopping:
                if atv is not None:
                    try:
                        atv.close()
                    except Exception:
                        pass
                return
            if atv is not None:
                try:
                    atv.listener = _ATVDeviceListener(self, atv)
                except Exception:
                    pass
                self._atv = atv
                self._atv_key = key
                self._disconnected_event.clear()
                attempt = 0
                print("[apple-tv] persistent connection established", flush=True)
                continue
            delay = self._backoff_steps[min(attempt, len(self._backoff_steps) - 1)]
            attempt += 1
            await asyncio.sleep(delay)

    def run(self, callback, timeout=2.5, one_shot_timeout=3.5, is_command=True, default=False):
        try:
            import pyatv  # noqa: F401
        except Exception:
            return default
        host, stored = _apple_tv_entry()
        if not host or not stored:
            return default
        if not self.start():
            return default
        loop = self._loop
        if loop is None or not loop.is_running():
            return default

        if is_command:
            with self._state_lock:
                if self._pending >= self._max_pending:
                    # Shed excess held-key flood cleanly without triggering HA fallback.
                    return True
                self._pending += 1

        key = _apple_tv_cred_key(host, stored)

        async def _execute():
            # 1. Try the persistent connection first (serialised in FIFO order).
            async with self._op_lock:
                if self._atv is not None and self._atv_key != key:
                    _invalidate_apple_tv_conf()
                    self._close_active_atv()
                    if self._disconnected_event is not None:
                        self._disconnected_event.set()
                atv = self._atv
                if atv is not None:
                    try:
                        return await asyncio.wait_for(callback(atv), timeout=timeout)
                    except Exception as exc:
                        print(f"[apple-tv] persistent call failed, falling back: {exc}", flush=True)
                        _invalidate_apple_tv_conf()
                        self._close_active_atv(target=atv)
                        if self._disconnected_event is not None and not self._stopping:
                            self._disconnected_event.set()

            # 2. Persistent connection is down or failed: run a short one-shot connect
            # without blocking on the background reconnect backoff.
            one_shot = None
            try:
                one_shot = await asyncio.wait_for(
                    self._connect_once(host, stored, force_scan=False),
                    timeout=one_shot_timeout,
                )
                if one_shot is None:
                    return default
                return await asyncio.wait_for(callback(one_shot), timeout=timeout)
            except Exception:
                _invalidate_apple_tv_conf()
                return default
            finally:
                if one_shot is not None:
                    try:
                        one_shot.close()
                    except Exception:
                        pass
                if self._disconnected_event is not None and not self._stopping and self._atv is None:
                    self._disconnected_event.set()

        try:
            fut = asyncio.run_coroutine_threadsafe(_execute(), loop)
            return fut.result(timeout=timeout + one_shot_timeout + 1.0)
        except Exception:
            return default
        finally:
            if is_command:
                with self._state_lock:
                    self._pending = max(0, self._pending - 1)


_ATV_MANAGER = _AppleTVManager()
atexit.register(_ATV_MANAGER.close)


def start_apple_tv_client():
    return _ATV_MANAGER.start()


def close_apple_tv_client():
    _ATV_MANAGER.close()


def apple_tv_now():
    def load():
        empty = {"title": "", "detail": "", "app": "", "state": "", "power": "", "source": "appletv", "reachable": False}

        async def read_now(atv):
            playing = await atv.metadata.playing()
            app_name = ""
            try:
                app = atv.metadata.app
                app_name = str(getattr(app, "name", "") or "")
            except Exception:
                app_name = ""
            power = ""
            try:
                power = str(atv.power.power_state).split(".")[-1]
            except Exception:
                power = ""
            state = str(playing.device_state).split(".")[-1].lower()
            artwork_bytes = b""
            artwork_type = ""
            try:
                art = atv.metadata.artwork(width=512, height=512)
                if hasattr(art, "__await__"):
                    art = await art
                if art and getattr(art, "bytes", None):
                    artwork_bytes = art.bytes
                    artwork_type = str(getattr(art, "mimetype", "") or "image/jpeg")
            except Exception:
                artwork_bytes = b""
            detail_bits = [str(playing.artist or "").strip(), str(playing.album or "").strip(), app_name.strip()]
            detail = " · ".join(bit for bit in detail_bits if bit)
            return {
                "title": str(playing.title or "").strip(),
                "detail": detail,
                "app": app_name.strip(),
                "state": state,
                "power": power,
                "position": playing.position,
                "duration": playing.total_time,
                "artwork_bytes": artwork_bytes,
                "artwork_type": artwork_type,
                "source": "appletv",
                "reachable": True,
            }

        result = _ATV_MANAGER.run(read_now, timeout=3.5, one_shot_timeout=4.0, is_command=False, default=None)
        return result or empty
    return _cached("appletv", 3, load)


# LG TV built-in app activities (the first copy of each duplicated name).
LG_APP_ACTIVITIES = ("Netflix", "Prime", "BBC IPlayer", "DAZN", "Disney+")

_LG_APP_NAMES = (
    ("netflix", "Netflix"),
    ("amazon", "Prime Video"),
    ("disney", "Disney+"),
    ("dazn", "DAZN"),
    ("iplayer", "BBC iPlayer"),
    ("youtube", "YouTube"),
    ("appletv", "Apple TV"),
    ("spotify", "Spotify"),
)


def lg_app_name(app_id):
    blob = str(app_id or "").lower()
    for word, name in _LG_APP_NAMES:
        if word in blob:
            return name
    return ""


_NOW_DEVICE_HINTS = {
    "appletv": "appletv",
    "apple_tv": "appletv",
    "sky": "sky",
    "lg": "lg",
    "lg_webos": "lg",
    "playstation": "playstation",
    "ps5": "playstation",
    "bluray": "bluray",
    "bluray_ir": "bluray",
    "heos": "heos",
    "firetv": "firetv",
}


def device_for(activity, choice="", device_hint=""):
    label = choice or activity or ""
    if activity == "PlayStation 5":
        return "playstation"
    if activity == "Blu Ray":
        return "bluray"
    if activity == "HEOS":
        return "heos"
    # Second copies of duplicated names ("Disney+ 2") are the Apple TV apps.
    if label.endswith(" 2"):
        return "appletv"
    hint = _NOW_DEVICE_HINTS.get(str(device_hint or "").strip().lower(), "")
    # A configured device decides the source, except where the configured
    # device is the controller rather than the picture source.
    if hint and hint != "firetv" and activity not in ("HEOS", "PlayStation 5", "Blu Ray"):
        return hint
    if activity in ("Apple TV", "YouTube", "BBC iPlayer"):
        return "appletv"
    if activity in ("Sky Q", "Apple AirPlay", "YouTube TV"):
        return "sky"
    if activity in LG_APP_ACTIVITIES:
        return "lg"
    if activity == "Screen Cleaning":
        return "lg"
    return ""


def read_activity(activity, choice="", device_hint=""):
    device = device_for(activity, choice, device_hint)
    if device == "sky":
        info = sky_now()
        title = info.get("title") or ""
        return {
            "ok": bool(title or info.get("state")),
            "title": title,
            "detail": info.get("detail") or "",
            "state": info.get("state") or "",
            "position": info.get("position"),
            "duration": info.get("duration"),
            "artwork_url": info.get("artwork_url") or "",
            "artwork_bytes": info.get("artwork_bytes") or b"",
            "artwork_type": info.get("artwork_type") or "",
            "source": "sky",
            **{key: info[key] for key in (
                "media_type", "channel", "episode", "synopsis", "recording_id",
                "position_estimated", "fallback_artwork_url", "artwork_alternatives", "sky_live"
            ) if key in info},
        }
    if device == "appletv":
        info = apple_tv_now()
        title = info.get("title") or info.get("app") or ""
        detail = info.get("detail") or ""
        if info.get("app") and info.get("app") != title:
            detail = detail or info.get("app")
        if str(info.get("power") or "").lower() == "off" and not info.get("title"):
            title = info.get("app") or ""
            detail = "Off" if not title else detail
        return {
            "ok": bool(info.get("reachable")),
            "title": title,
            "detail": detail,
            "state": info.get("state") or "",
            "position": info.get("position"),
            "duration": info.get("duration"),
            "artwork_bytes": info.get("artwork_bytes") or b"",
            "artwork_type": info.get("artwork_type") or "",
            "source": "appletv",
        }
    if device == "playstation":
        info = playstation_now()
        return {
            "ok": bool(info.get("power") or info.get("title")),
            "title": info.get("title") or "",
            "detail": "",
            "state": info.get("state") or "",
            "position": None,
            "duration": None,
            "artwork_url": info.get("artwork_url") or "",
            "artwork_bytes": info.get("artwork_bytes") or b"",
            "artwork_type": info.get("artwork_type") or "",
            "source": "playstation",
        }
    if device == "heos":
        info = heos_now()
        playing = str(info.get("state") or "") in {"play", "pause"}
        title = info.get("title") or info.get("station") or ""
        station = info.get("station") or ""
        return {
            "ok": True,
            "title": title if playing else (station or ""),
            "detail": (info.get("detail") or "") if playing else str(info.get("state") or ""),
            "state": info.get("state") or "",
            "position": None,
            "duration": None,
            "artwork_url": info.get("artwork_url") or "",
            "source": "heos",
        }
    if device == "bluray":
        info = bluray_now()
        return {
            "ok": bool(info.get("reachable")),
            "title": info.get("title") or "",
            "detail": "",
            "state": info.get("state") or "",
            "position": info.get("position"),
            "duration": info.get("duration"),
            "artwork_url": info.get("artwork_url") or "",
            "source": "bluray",
        }
    if device == "lg":
        info = lg_now()
        label = choice or activity or ""
        if activity in LG_APP_ACTIVITIES and not label.endswith(" 2"):
            # Built-in TV app activity: show the TV's current built-in app.
            # When the TV is on an HDMI input (or the app is unknown), show the
            # activity's own name with no artwork so its own icon is used.
            app_id = str(info.get("app") or "")
            app_name = "" if app_id.startswith("com.webos.app.hdmi") else lg_app_name(app_id)
            return {
                "ok": True,
                "title": app_name or (activity or ""),
                "detail": "",
                "state": str(info.get("power") or "").lower(),
                "position": None,
                "duration": None,
                "artwork_url": "",
                "source": "lg",
            }
        return {
            "ok": bool(info.get("power") or info.get("input")),
            "title": info.get("input") or "",
            "detail": info.get("power") or "",
            "state": str(info.get("power") or "").lower(),
            "position": None,
            "duration": None,
            "artwork_url": info.get("artwork_url") or "",
            "source": "lg",
        }
    return {"ok": False, "title": "", "detail": "", "state": "", "position": None, "duration": None, "artwork_url": "", "source": ""}

_SKY_REMOTE_PORT = 49160
_SKY_KEYS = {
    "select": 1,
    "backup": 2,
    "dismiss": 2,
    "channelup": 6,
    "channeldown": 7,
    "search": 10,
    "home": 11,
    "i": 14,
    "up": 16,
    "down": 17,
    "left": 18,
    "right": 19,
    "red": 32,
    "green": 33,
    "yellow": 34,
    "blue": 35,
    "0": 48,
    "1": 49,
    "2": 50,
    "3": 51,
    "4": 52,
    "5": 53,
    "6": 54,
    "7": 55,
    "8": 56,
    "9": 57,
    "play": 64,
    "pause": 65,
    "stop": 66,
    "record": 67,
    "fastforward": 69,
    "rewind": 71,
    "sky": 241,
}
_APPLE_REMOTE = {
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "select": "select",
    "menu": "menu",
    "home": "home",
    "play": "play",
    "pause": "pause",
    "play_pause": "play_pause",
    "next": "next",
    "previous": "previous",
    "skip_forward": "skip_forward",
    "skip_backward": "skip_backward",
    "stop": "stop",
    "top_menu": "top_menu",
    "channel_up": "channel_up",
    "channel_down": "channel_down",
}


def send_sky_key(command):
    host = _sky_host()
    code = _SKY_KEYS.get(str(command or ""))
    if not host or code is None:
        return False
    payload = bytearray([4, 1, 0, 0, 0, 0, 224 + (code // 16), code % 16])
    client = None
    try:
        client = socket.create_connection((host, _SKY_REMOTE_PORT), timeout=3)
    except Exception:
        return False
    client.settimeout(3)
    try:
        length = 12
        deadline = time.time() + 4
        while time.time() < deadline:
            data = client.recv(1024)
            if not data:
                return False
            if len(data) < 24:
                client.sendall(data[:length])
                length = 1
                continue
            client.sendall(payload)
            payload[1] = 0
            client.sendall(payload)
            return True
        return False
    except Exception:
        return False
    finally:
        if client:
            client.close()


def sky_playing():
    state = str((_sky_soap("GetTransportInfo") or {}).get("CurrentTransportState") or "")
    return state == "PLAYING"


def _sky_fold(value):
    text = str(value or "").lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"[^a-z0-9]+", "", text)


def sky_channel_number(name):
    wanted_raw = str(name or "").strip()
    if wanted_raw.isdigit():
        return wanted_raw
    wanted = wanted_raw.lower()
    folded = _sky_fold(wanted_raw)
    if not wanted:
        return ""
    body = _sky_json("services") or {}
    folded_hits = []
    prefix_hits = []
    for item in body.get("services") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("t") or "").strip()
        number = str(item.get("c") or "").strip()
        if not number.isdigit():
            continue
        if title.lower() == wanted:
            return number
        title_fold = _sky_fold(title)
        if folded and title_fold == folded:
            folded_hits.append(number)
        elif folded and len(folded) >= 6 and title_fold.startswith(folded):
            prefix_hits.append(number)
    if len(folded_hits) == 1:
        return folded_hits[0]
    if len(set(prefix_hits)) == 1:
        return prefix_hits[0]
    return ""


def send_sky_channel(name):
    number = sky_channel_number(name)
    if not number:
        return False
    for index, digit in enumerate(number):
        if index:
            time.sleep(0.35)
        if not send_sky_key(digit):
            return False
    return True


def send_denon_button(button):
    host = _host("denonavr")
    if not host:
        return False
    if button == "VOLUME_UP":
        command = b"MVUP\r"
    elif button == "VOLUME_DOWN":
        command = b"MVDOWN\r"
    elif button == "MUTE":
        refreshed = _denon_refresh(force=True)
        # Toggle from the receiver's current mute state, not the smoothed display.
        muted = refreshed.get("muted")
        if muted is not None and isinstance(_denon_raw_mute, bool):
            muted = _denon_raw_mute
        if not isinstance(muted, bool):
            return False
        command = b"MUOFF\r" if muted else b"MUON\r"
    else:
        return False
    try:
        sock = socket.create_connection((host, 23), timeout=2)
    except Exception:
        return False
    try:
        sock.sendall(command)
        return True
    except Exception:
        return False
    finally:
        sock.close()


def _run_apple_tv(callback, timeout=2.5):
    return bool(_ATV_MANAGER.run(callback, timeout=timeout, one_shot_timeout=3.5, is_command=True, default=False))


def send_apple_key(command):
    method = _APPLE_REMOTE.get(str(command or ""))
    if not method:
        return False

    async def act(atv):
        action = getattr(atv.remote_control, method, None)
        if action is None:
            return False
        await action()
        return True

    return _run_apple_tv(act)


def send_apple_app_switcher():
    async def act(atv):
        home = getattr(atv.remote_control, "home", None)
        if home is None:
            return False
        await home()
        await asyncio.sleep(0.2)
        await home()
        return True

    return _run_apple_tv(act)


def send_apple_sleep():
    async def act(atv):
        power = getattr(atv, "power", None)
        turn_off = getattr(power, "turn_off", None) if power is not None else None
        if turn_off is None:
            return False
        await turn_off()
        return True

    return _run_apple_tv(act)


def send_apple_seek(position):
    try:
        target = max(0, int(round(float(position))))
    except (TypeError, ValueError):
        return False

    async def act(atv):
        setter = getattr(atv.remote_control, "set_position", None)
        if setter is None:
            return False
        await setter(target)
        return True

    return _run_apple_tv(act)
