"""Direct now-playing reads from living-room devices.

No Home Assistant player and no Remote 3 player. Hosts and pairing material
are read from the Home Assistant config already on the box and are never logged.
"""

from __future__ import annotations

import asyncio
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
_PVR_ID = re.compile(r"(P\d+)", re.I)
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


def sky_now():
    def load():
        transport = _sky_soap("GetTransportInfo")
        media = _sky_soap("GetMediaInfo")
        raw_state = str(transport.get("CurrentTransportState") or "")
        if raw_state in {"POWERED OFF", "STANDBY"}:
            return {"title": "", "detail": "", "state": "off", "position": None, "duration": None, "artwork_url": "", "source": "sky"}
        state = "playing" if raw_state == "PLAYING" else ("paused" if raw_state == "PAUSED_PLAYBACK" else raw_state.lower())
        uri = str(media.get("CurrentURI") or "")
        lower = uri.lower()
        foreground = _sky_foreground()
        app = str(foreground.get("title") or "")
        app_id = str(foreground.get("id") or "")
        if "pvr" in lower:
            match = _PVR_ID.search(uri)
            pvrid = match.group(1) if match else ""
            details = _sky_json(f"pvr/details/{quote(pvrid, safe='')}") if pvrid else None
            record = (details or {}).get("details") if isinstance(details, dict) else None
            if not isinstance(record, dict):
                record = details if isinstance(details, dict) else {}
            title = str(record.get("t") or record.get("title") or "").strip()
            synopsis = str(record.get("sy") or record.get("d") or "").strip()
            try:
                position = float(record.get("lp") or 0)
                duration = float(record.get("schd") or 0)
            except (TypeError, ValueError):
                position = None
                duration = None
            artwork = _programme_image(record.get("programmeuuid"))
            return {
                "title": title or "Recording",
                "detail": synopsis or "Recording",
                "state": state or "playing",
                "position": position,
                "duration": duration if duration and duration > 0 else None,
                "artwork_url": artwork,
                "source": "sky",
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
            return {
                "title": channel or programme or "Sky Q",
                "detail": detail if detail and detail != channel else programme,
                "state": state or "playing",
                "position": position,
                "duration": duration,
                "artwork_url": artwork,
                "source": "sky",
            }
        if app:
            logo = _sky_logo_bytes(app_id, app)
            return {
                "title": app,
                "detail": "",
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
    return _cached("sky_now", 2, load)


def _denon_lines(commands):
    host = _host("denonavr")
    if not host:
        return {}
    found = {}
    try:
        sock = socket.create_connection((host, 23), timeout=2)
    except Exception:
        return {}
    sock.settimeout(1.2)
    try:
        for command, prefix in commands:
            sock.sendall(command)
            buf = b""
            deadline = time.time() + 1.2
            while time.time() < deadline:
                try:
                    chunk = sock.recv(128)
                except Exception:
                    break
                if not chunk:
                    break
                buf += chunk
                text = buf.decode("latin1", "replace")
                for line in text.replace("\n", "\r").split("\r"):
                    line = line.strip()
                    if line.startswith(prefix):
                        found[prefix] = line
                        break
                if prefix in found:
                    break
    finally:
        sock.close()
    return found


def _denon_load():
    lines = _denon_lines(((b"MV?\r", "MV"), (b"MU?\r", "MU"), (b"SI?\r", "SI"), (b"PW?\r", "PW")))
    volume = None
    raw = lines.get("MV") or ""
    if raw.startswith("MV") and not raw.startswith("MVMAX"):
        digits = raw[2:4]
        if digits.isdigit():
            volume = int(digits)
            if len(raw) > 4 and raw[4].isdigit():
                volume = volume + int(raw[4]) / 10
    muted = (lines.get("MU") or "") == "MUON"
    source = (lines.get("SI") or "")[2:]
    power = lines.get("PW") or ""
    return {"volume": volume, "muted": muted, "source": source, "power": power, "source_name": "denon"}


def _pending_denon():
    with _lock:
        if _denon_pending and time.time() < _denon_pending_until:
            return dict(_denon_pending)
    return None


def _confirm_denon_later():
    global _denon_confirming
    with _denon_confirm_lock:
        if _denon_confirming:
            return
        _denon_confirming = True

    def run():
        global _denon_confirming, _denon_pending
        try:
            reading = _denon_load()
            with _lock:
                _cache["denon"] = (time.time(), _hold_denon(reading))
                pending = _denon_pending
                matched = bool(
                    pending
                    and reading.get("volume") == pending.get("volume")
                    and bool(reading.get("muted")) == bool(pending.get("muted"))
                )
                if matched or time.time() >= _denon_pending_until:
                    _denon_pending = None
        except Exception:
            pass
        finally:
            with _denon_confirm_lock:
                _denon_confirming = False
        if _pending_denon() is not None:
            time.sleep(0.25)
            _confirm_denon_later()

    threading.Thread(target=run, daemon=True).start()


def denon_snapshot():
    pending = _pending_denon()
    if pending is not None:
        return pending
    with _lock:
        hit = _cache.get("denon")
        if hit:
            return dict(hit[1])
    return denon_now()


def _volume_step(volume):
    return 0.5


def note_volume_command(button, before=None):
    global _denon_pending, _denon_pending_until
    current = dict(before or denon_snapshot() or {})
    volume = current.get("volume")
    muted = bool(current.get("muted"))
    step = _volume_step(volume) if volume is not None else 1
    if button == "VOLUME_UP" and volume is not None:
        volume = volume + step
    elif button == "VOLUME_DOWN" and volume is not None:
        volume = max(0, volume - step)
    elif button == "MUTE":
        muted = not muted
    else:
        return current
    current["volume"] = volume
    current["muted"] = muted
    with _lock:
        _denon_pending = current
        _denon_pending_until = time.time() + 2.5
        _cache.pop("denon", None)
    _confirm_denon_later()
    return dict(current)


def _hold_denon(reading):
    global _denon_last
    reading = dict(reading or {})
    if reading.get("volume") is not None:
        _denon_last = dict(reading)
        return reading
    if _denon_last and _denon_last.get("volume") is not None:
        held = dict(_denon_last)
        if "muted" in reading:
            held["muted"] = reading.get("muted")
        return held
    return reading


def denon_now():
    pending = _pending_denon()
    if pending is not None:
        _confirm_denon_later()
        return pending
    return _hold_denon(_cached("denon", 2, lambda: _hold_denon(_denon_load())))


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


def apple_tv_now():
    def load():
        try:
            import pyatv
            from pyatv.const import Protocol
        except Exception:
            return {"title": "", "detail": "", "app": "", "state": "", "power": "", "source": "appletv", "reachable": False}
        entry = _entry("apple_tv", "Apple TV 4K") or {}
        data = entry.get("data") or {}
        host = str(data.get("address") or data.get("host") or "").strip()
        stored = data.get("credentials") or {}
        if not host or not isinstance(stored, dict):
            return {"title": "", "detail": "", "app": "", "state": "", "power": "", "source": "appletv", "reachable": False}

        async def once():
            loop = asyncio.get_running_loop()
            found = await pyatv.scan(loop, hosts=[host], timeout=4)
            if not found:
                return None
            conf = found[0]
            by_value = {proto.value: proto for proto in Protocol}
            for key, value in stored.items():
                proto = by_value.get(int(key))
                if proto and value:
                    conf.set_credentials(proto, value)
            atv = await pyatv.connect(conf, loop)
            try:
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
            finally:
                atv.close()

        try:
            result = asyncio.run(once())
        except Exception:
            result = None
        if not result:
            return {"title": "", "detail": "", "app": "", "state": "", "power": "", "source": "appletv", "reachable": False}
        return result
    return _cached("appletv", 4, load)


def device_for(activity, choice=""):
    label = choice or activity or ""
    if activity == "PlayStation 5":
        return "playstation"
    if activity == "Blu Ray":
        return "bluray"
    if activity in ("Apple TV", "Apple AirPlay", "YouTube", "BBC iPlayer") or label.endswith(" 2"):
        return "appletv"
    if activity in ("Sky Q", "Netflix", "Prime", "BBC IPlayer", "DAZN", "Disney+", "YouTube TV"):
        return "sky"
    if activity == "HEOS":
        return "heos"
    if activity == "Screen Cleaning":
        return "lg"
    return ""


def read_activity(activity, choice=""):
    device = device_for(activity, choice)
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
        lines = _denon_lines(((b"MU?\r", "MU"),))
        command = b"MUOFF\r" if (lines.get("MU") or "") == "MUON" else b"MUON\r"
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


def send_apple_key(command):
    method = _APPLE_REMOTE.get(str(command or ""))
    if not method:
        return False
    try:
        import pyatv
        from pyatv.const import Protocol
    except Exception:
        return False
    entry = _entry("apple_tv", "Apple TV 4K") or {}
    data = entry.get("data") or {}
    host = str(data.get("address") or data.get("host") or "").strip()
    stored = data.get("credentials") or {}
    if not host or not isinstance(stored, dict):
        return False

    async def once():
        loop = asyncio.get_running_loop()
        found = await pyatv.scan(loop, hosts=[host], timeout=4)
        if not found:
            return False
        conf = found[0]
        by_value = {proto.value: proto for proto in Protocol}
        for key, value in stored.items():
            try:
                proto = by_value.get(int(key))
            except (TypeError, ValueError):
                proto = None
            if proto and value:
                conf.set_credentials(proto, value)
        atv = await pyatv.connect(conf, loop)
        try:
            action = getattr(atv.remote_control, method, None)
            if action is None:
                return False
            await action()
            return True
        finally:
            atv.close()

    try:
        return bool(asyncio.run(once()))
    except Exception:
        return False
