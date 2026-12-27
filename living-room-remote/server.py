#!/usr/bin/env python3
"""Primary Home Assistant add-on server for the Living Room phone page and app.

Secrets stay in memory and are never logged. The Mac mini server on port 8793
remains the backup.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import layout as layoutlib

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR") or "/data")
SEED = ROOT / "seed"
CACHE = DATA / "cache.json"
CONTROLS_CACHE = DATA / "controls-cache.json"
IR_CACHE = DATA / "ir-cache.json"
STATE = DATA / "pending.json"
LAYOUT = DATA / "layout.json"
ARTWORK = DATA / "artwork"
ARTWORK_ID = __import__("re").compile(r"^[A-Za-z0-9._-]{1,180}$")
HOST = "0.0.0.0"
PORT = int(os.environ.get("LISTEN_PORT") or "8793")
REMOTE = os.environ.get("REMOTE_HOST") or ""
def configured_docks():
    raw = os.environ.get("DOCKS") or "[]"
    try:
        items = json.loads(raw)
    except Exception:
        items = []
    docks = []
    if isinstance(items, list):
        for item in items:
            host = str(item or "").strip()
            if host and host not in docks:
                docks.append(host)
    for key in ("SUB_DOCK_HOST", "TV_DOCK_HOST"):
        host = (os.environ.get(key) or "").strip()
        if host and host not in docks:
            docks.append(host)
    return docks


DOCKS = configured_docks()
REMOTE_MAC = os.environ.get("REMOTE_MAC") or ""
UB820_REMOTE = os.environ.get("UB820_REMOTE") or ""
PANASONIC3_REMOTE = os.environ.get("PANASONIC3_REMOTE") or ""
PANASONIC3_CODESET = os.environ.get("PANASONIC3_CODESET") or ""
LIVING_ROOM_SELECT = os.environ.get("LIVING_ROOM_SELECT") or ""
LG_PLAYER = os.environ.get("LG_PLAYER") or ""
DENON_PLAYER = os.environ.get("DENON_PLAYER") or ""
SKY_PLAYER = os.environ.get("SKY_PLAYER") or ""
APPLETV_PLAYER = os.environ.get("APPLETV_PLAYER") or ""
APPLETV_REMOTE = os.environ.get("APPLETV_REMOTE") or ""
PS5_SWITCH = os.environ.get("PS5_SWITCH") or ""
BLURAY_PLAYER = os.environ.get("BLURAY_PLAYER") or ""
LG_SCREEN_ON = os.environ.get("LG_SCREEN_ON") or ""
LG_SCREEN_OFF = os.environ.get("LG_SCREEN_OFF") or ""
LG_UC_PLAYER = os.environ.get("LG_UC_PLAYER") or ""

ACTIVITIES = [
    "Apple TV",
    "Apple AirPlay",
    "PlayStation 5",
    "Netflix",
    "Prime",
    "BBC IPlayer",
    "DAZN",
    "Disney+",
    "HEOS",
    "Blu Ray",
    "YouTube",
    "YouTube TV",
    "Screen Cleaning",
    "Amazon Stick",
    "BBC iPlayer",
    "Netflix",
    "Prime",
    "Disney+",
    "DAZN",
    "Sky Q",
]

def _parse_lights(raw):
    items = []
    for part in str(raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "|" in part:
            entity, label = part.split("|", 1)
        else:
            entity, label = part, part
        entity = entity.strip()
        label = label.strip() or entity
        if entity:
            items.append((entity, label))
    return items


LIGHTS = _parse_lights(os.environ.get("LIGHTS") or "")
LIGHT_WIDE = set()
_layout = layoutlib.blank_layout()

FALLBACK_START = {}


SAFE_IR = {"DISPLAY", "INFO", "CURSOR_UP", "CURSOR_DOWN", "CURSOR_LEFT", "CURSOR_RIGHT", "CURSOR_ENTER"}
OFF_COMMANDS = {
    "off",
    "toggle",
    "media_player.turn_off",
    "media_player.toggle",
    "remote.off",
    "remote.toggle",
    "POWER_OFF",
    "POWER_TOGGLE",
}

_lock = threading.Lock()
_secrets = {"ha_url": "", "ha_token": "", "remote_key": "", "dock_passwords": []}


def _config_entries_path():
    for path in (
        Path("/config/.storage/core.config_entries"),
        Path("/homeassistant/.storage/core.config_entries"),
    ):
        if path.is_file():
            return path
    return None


def _load_ha():
    token = os.environ.get("SUPERVISOR_TOKEN") or os.environ.get("HA_TOKEN") or ""
    url = (os.environ.get("HA_URL") or "").rstrip("/")
    if token and not url:
        url = "http://supervisor/core"
    if not url:
        url = "http://supervisor/core"
    _secrets["ha_url"] = url
    _secrets["ha_token"] = token


def _load_remote_secrets():
    path = _config_entries_path()
    if path is None:
        raise FileNotFoundError("Home Assistant config entries are not mounted")
    data = json.loads(path.read_text())
    entry = next(e for e in data["data"]["entries"] if e.get("domain") == "unfoldedcircle")
    passwords = []
    for sub in entry.get("subentries") or []:
        item = sub.get("data") or {}
        password = item.get("password") or ""
        if password and password not in passwords:
            passwords.append(password)
    _secrets["remote_key"] = entry.get("data", {}).get("apiKey") or ""
    _secrets["dock_passwords"] = passwords


def artwork_paths(artwork_id):
    if not artwork_id or not ARTWORK_ID.match(artwork_id):
        return None, None
    return ARTWORK / (artwork_id + ".img"), ARTWORK / (artwork_id + ".type")


def artwork_ready(artwork_id):
    image, _kind = artwork_paths(artwork_id)
    return bool(image and image.is_file() and image.stat().st_size > 0)


def save_artwork(artwork_id, payload, content_type):
    image, kind = artwork_paths(artwork_id)
    if not image or not payload or len(payload) > 2_000_000:
        return False
    ARTWORK.mkdir(parents=True, exist_ok=True)
    image.write_bytes(payload)
    kind.write_text(content_type.split(";")[0].strip() or "application/octet-stream")
    return True


def icon_artwork_id(icon):
    icon = str(icon or "")
    if icon.startswith("custom:"):
        return "custom-" + icon.split(":", 1)[1]
    if icon.startswith("ctv:"):
        return "ctv-" + icon.split(":", 1)[1]
    return ""


def cache_remote_icon(icon):
    artwork_id = icon_artwork_id(icon)
    if not artwork_id or artwork_ready(artwork_id):
        return artwork_id if artwork_ready(artwork_id) else ""
    alive, _version = remote_alive()
    if not alive or not REMOTE:
        return ""
    name = icon.split(":", 1)[1]
    kinds = ("Icon", "TvChannelIcon") if icon.startswith("custom:") else ("TvChannelIcon", "Icon")
    for kind in kinds:
        status, payload, content_type = http_bytes(
            f"http://{REMOTE}/api/resources/{kind}/{quote(name, safe='')}",
            headers=remote_headers(),
        )
        if status == 200 and payload and content_type.startswith("image/"):
            save_artwork(artwork_id, payload, content_type)
            return artwork_id
    return ""


def ha_picture_url(entity_id):
    if not entity_id or not _secrets.get("ha_url"):
        return ""
    status, body = http_json(
        "GET",
        f"{_secrets['ha_url']}/api/states/{entity_id}",
        headers=ha_headers(),
        timeout=5,
    )
    if status != 200 or not isinstance(body, dict):
        return ""
    attrs = body.get("attributes") or {}
    picture = attrs.get("entity_picture_local") or attrs.get("entity_picture") or ""
    if not picture:
        return ""
    if picture.startswith("/"):
        return _secrets["ha_url"] + picture
    if picture.startswith("http://") or picture.startswith("https://"):
        return picture
    return ""


def cache_ha_artwork(artwork_id, entity_id):
    image, _kind = artwork_paths(artwork_id)
    if image and image.is_file() and time.time() - image.stat().st_mtime < 30:
        return artwork_id
    url = ha_picture_url(entity_id)
    if not url:
        return artwork_id if artwork_ready(artwork_id) else ""
    headers = ha_headers() if url.startswith(_secrets.get("ha_url") or "http://supervisor/core") else {}
    status, payload, content_type = http_bytes(url, headers=headers)
    if status == 200 and payload and (content_type.startswith("image/") or payload[:8] == b"\x89PNG\r\n\x1a\n" or payload[:2] == b"\xff\xd8"):
        save_artwork(artwork_id, payload, content_type if content_type.startswith("image/") else "image/jpeg")
        return artwork_id
    return artwork_id if artwork_ready(artwork_id) else ""


def activity_player(name):
    return {
        "Sky Q": SKY_PLAYER,
        "Apple TV": APPLETV_PLAYER,
        "Apple AirPlay": APPLETV_PLAYER,
        "Blu Ray": BLURAY_PLAYER,
    }.get(name) or ""


def activity_artwork(name, icon=""):
    remote_id = cache_remote_icon(icon) if icon else ""
    if remote_id:
        return remote_id
    player = activity_player(name)
    if player:
        cached = cache_ha_artwork("ha-" + player.replace(".", "-"), player)
        if cached:
            return cached
    return ""


def current_artwork(cache, alive):
    name = shown_activity(cache, alive) or ""
    icon = ""
    for item in cache.get("activities") or []:
        if item.get("name") == name:
            icon = item.get("icon") or ""
            break
    return activity_artwork(name, icon)


def read_artwork(artwork_id):
    image, kind = artwork_paths(artwork_id)
    if not image or not image.is_file():
        return None, None
    content_type = "image/png"
    if kind and kind.is_file():
        content_type = kind.read_text().strip() or content_type
    return image.read_bytes(), content_type


def seed_data_files():
    DATA.mkdir(parents=True, exist_ok=True)
    ARTWORK.mkdir(parents=True, exist_ok=True)
    fallback_path = DATA / "fallback.json"
    if fallback_path.is_file():
        loaded = read_json(fallback_path, {})
        if isinstance(loaded, dict):
            FALLBACK_START.clear()
            FALLBACK_START.update(loaded)
    load_layout()


def log(message):
    print(time.strftime("%H:%M:%S"), message, flush=True)


def http_json(method, url, body=None, headers=None, timeout=6):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            parsed = json.loads(raw.decode()) if raw else None
            return resp.status, parsed
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw) if raw else None
        except Exception:
            parsed = None
        return err.code, parsed
    except Exception:
        return 0, None


def http_bytes(url, headers=None, timeout=8):
    req = urllib.request.Request(url, method="GET")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type") or "application/octet-stream"
    except urllib.error.HTTPError as err:
        return err.code, b"", ""
    except Exception:
        return 0, b"", ""


def remote_headers():
    return {"Authorization": "Bearer " + _secrets["remote_key"]}


def ha_headers():
    return {"Authorization": "Bearer " + _secrets["ha_token"]}


_alive_cache = {"at": 0.0, "alive": False, "version": {}}
_dock_cache = {}


def remote_alive():
    if not REMOTE:
        return False, {}
    now = time.time()
    if now - _alive_cache["at"] < 10:
        return _alive_cache["alive"], _alive_cache["version"]
    status, body = http_json("GET", f"http://{REMOTE}/api/pub/version", timeout=0.4)
    alive = status == 200
    version = body if isinstance(body, dict) else {}
    _alive_cache.update({"at": now, "alive": alive, "version": version})
    return alive, version


def dock_alive(host):
    if not host:
        return False
    now = time.time()
    cached = _dock_cache.get(host)
    if cached and now - cached[0] < 10:
        return cached[1]
    try:
        socket.create_connection((host, 80), timeout=0.4).close()
        alive = True
    except Exception:
        alive = False
    _dock_cache[host] = (now, alive)
    return alive


def ha_state(entity_id):
    if not entity_id:
        return None
    status, body = http_json(
        "GET",
        f"{_secrets['ha_url']}/api/states/{entity_id}",
        headers=ha_headers(),
        timeout=5,
    )
    if status != 200 or not isinstance(body, dict):
        return None
    return {"state": body.get("state"), "name": (body.get("attributes") or {}).get("friendly_name")}


def ha_states():
    if not _secrets.get("ha_url") or not _secrets.get("ha_token"):
        return []
    status, body = http_json(
        "GET",
        f"{_secrets['ha_url']}/api/states",
        headers=ha_headers(),
        timeout=8,
    )
    return body if status == 200 and isinstance(body, list) else []


def ha_service(domain, service, entity_id, extra=None):
    if not entity_id:
        return False
    payload = {"entity_id": entity_id}
    if extra:
        payload.update(extra)
    status, _body = http_json(
        "POST",
        f"{_secrets['ha_url']}/api/services/{domain}/{service}",
        payload,
        headers=ha_headers(),
        timeout=8,
    )
    return status in (200, 201)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2))


def refresh_cache():
    alive, version = remote_alive()
    if not alive or not _secrets["remote_key"]:
        return False
    status, activities = http_json("GET", f"http://{REMOTE}/api/activities?limit=100", headers=remote_headers())
    if status != 200 or not isinstance(activities, list):
        return False
    cached = {"version": version.get("os"), "activities": [], "saved": time.time()}
    for activity in activities:
        entity_id = activity.get("entity_id")
        name = activity.get("name")
        if isinstance(name, dict):
            name = name.get("en_US") or name.get("en") or next(iter(name.values()), "")
        icon = activity.get("icon") or ((activity.get("options") or {}).get("icon") if isinstance(activity.get("options"), dict) else "") or ""
        if icon:
            cache_remote_icon(icon)
        item = {
            "name": name,
            "entity_id": entity_id,
            "state": ((activity.get("attributes") or {}).get("state") or activity.get("state")),
            "icon": icon,
        }
        cached["activities"].append(item)
    write_json(CACHE, cached)
    return True


def activity_choices(cache):
    items = []
    seen = {}
    source = cache.get("activities") or []
    for item in source:
        name = item.get("name") or ""
        seen[name] = seen.get(name, 0) + 1
        label = name if seen[name] == 1 else f"{name} {seen[name]}"
        items.append({
            "name": name,
            "label": label,
            "entity_id": item.get("entity_id") or "",
            "icon": item.get("icon") or "",
            "artwork": activity_artwork(name, item.get("icon") or ""),
        })
    return items


def current_activity(cache):
    for item in cache.get("activities") or []:
        if str(item.get("state") or "").upper() in ("ON", "RUNNING"):
            return item.get("name")
    ha = ha_state(LIVING_ROOM_SELECT)
    return None if not ha else ha.get("state")


def find_activity(cache, name):
    for item in cache.get("activities") or []:
        if item.get("name") == name:
            return item
    return None


def wake_remote():
    if not REMOTE_MAC:
        return
    mac = bytes.fromhex(REMOTE_MAC.replace(":", ""))
    packet = b"\xff" * 6 + mac * 16
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        sock.sendto(packet, ("255.255.255.255", 9))
    finally:
        sock.close()


def try_sync():
    pending = read_json(STATE, {})
    name = pending.get("activity")
    if not name:
        return pending
    alive, version = remote_alive()
    if not alive:
        pending["sync"] = "waiting"
        write_json(STATE, pending)
        return pending
    firmware = str((version or {}).get("os") or "")
    pending["firmware"] = firmware
    pending["sync"] = "blocked"
    pending["reason"] = (
        "Firmware " + (firmware or "unknown") + " cannot mark an activity on without running its sequence. "
        "The page did not start the activity again. Button maps, the handset page, and activity state stay unsynced."
    )
    write_json(STATE, pending)
    return pending


def start_activity(name, entity_id=None):
    alive, _version = remote_alive()
    if alive:
        cache = read_json(CACHE, {})
        if not find_activity(cache, name):
            refresh_cache()
            cache = read_json(CACHE, {})
        activity = None
        if entity_id:
            activity = next((item for item in cache.get("activities") or [] if item.get("entity_id") == entity_id), None)
            name = None if not activity else activity.get("name")
        else:
            activity = find_activity(cache, name)
        if not activity:
            return {"ok": False, "error": "Activity was not found on the remote."}
        status, _body = http_json(
            "PUT",
            f"http://{REMOTE}/api/entities/{activity['entity_id']}/command",
            {"cmd_id": "activity.on"},
            headers=remote_headers(),
            timeout=20,
        )
        if status not in (200, 204):
            status, _body = http_json(
                "PUT",
                f"http://{REMOTE}/api/entities/{activity['entity_id']}/command",
                {"cmd_id": "on"},
                headers=remote_headers(),
                timeout=20,
            )
        refresh_cache()
        return {"ok": status in (200, 204), "path": "remote", "status": status}
    if entity_id and not name:
        cache = read_json(CACHE, {})
        match = next((item for item in cache.get("activities") or [] if item.get("entity_id") == entity_id), None)
        name = None if not match else match.get("name")
    write_json(STATE, {"activity": name, "sync": "waiting", "saved": time.time()})
    results = []
    for service, entity, extra in FALLBACK_START.get(name, []):
        domain, action = service.split(".", 1)
        results.append(ha_service(domain, action, entity, extra))
    blocked = []
    if name == "Blu Ray":
        blocked.append("Blu Ray power needs the handset blaster or a dock. This fallback does not send player power.")
    if name == "PlayStation 5":
        blocked.append("PlayStation navigation needs the remote. This fallback only sets the TV and Denon inputs, and it does not turn the PlayStation off.")
    return {"ok": any(results) if results else False, "path": "fallback", "steps_ok": sum(1 for item in results if item), "blocked": blocked}


def command_turns_playstation_off(entity_id, cmd_id, params):
    entity = str(entity_id or "").lower()
    command = str(cmd_id or "")
    param_command = str((params or {}).get("command") or "")
    if "ps5" not in entity and "playstation" not in entity:
        return False
    return command in OFF_COMMANDS or param_command in OFF_COMMANDS or command.endswith(".off")


def denon_volume(button):
    if button == "VOLUME_UP":
        return {"ok": ha_service("media_player", "volume_up", DENON_PLAYER), "path": "denon"}
    if button == "VOLUME_DOWN":
        return {"ok": ha_service("media_player", "volume_down", DENON_PLAYER), "path": "denon"}
    if button == "MUTE":
        muted = False
        status, raw = http_json("GET", f"{_secrets['ha_url']}/api/states/{DENON_PLAYER}", headers=ha_headers())
        if status == 200 and isinstance(raw, dict):
            muted = bool((raw.get("attributes") or {}).get("is_volume_muted"))
        return {"ok": ha_service("media_player", "volume_mute", DENON_PLAYER, {"is_volume_muted": not muted}), "path": "denon"}
    return {"ok": False, "error": "Unknown volume command"}


def send_remote_button(button, press="short_press"):
    alive, _version = remote_alive()
    if not alive:
        if button in ("VOLUME_UP", "VOLUME_DOWN", "MUTE"):
            return denon_volume(button)
        return {"ok": False, "error": "Remote is asleep or off. Use the fallback controls."}
    if button == "POWER":
        return send_power_off()
    press_key = "long_press" if press in ("LONG", "long_press") else "short_press"
    cache = read_json(CACHE, {})
    name = current_activity(cache)
    activity = find_activity(cache, name) if name else None
    if not activity:
        refresh_cache()
        cache = read_json(CACHE, {})
        name = current_activity(cache)
        activity = find_activity(cache, name) if name else None
    if not activity:
        return {"ok": False, "error": "No running activity on the remote."}
    status, mapping = http_json(
        "GET",
        f"http://{REMOTE}/api/activities/{activity['entity_id']}/buttons/{button}",
        headers=remote_headers(),
    )
    action = mapping.get(press_key) if status == 200 and isinstance(mapping, dict) else None
    if not isinstance(action, dict) or not action.get("cmd_id") or not action.get("entity_id"):
        return {"ok": False, "error": button + " is not mapped on " + str(name) + "."}
    if command_turns_playstation_off(action.get("entity_id"), action.get("cmd_id"), action.get("params")):
        return {"ok": False, "error": "This page does not turn the PlayStation off."}
    payload = {"cmd_id": action["cmd_id"]}
    if action.get("params"):
        payload["params"] = action["params"]
    send_status, _body = http_json(
        "PUT",
        f"http://{REMOTE}/api/entities/{action['entity_id']}/command",
        payload,
        headers=remote_headers(),
        timeout=8,
    )
    return {"ok": send_status in (200, 204), "status": send_status, "activity": name, "button": button}



BUTTON_LABELS = {
    "BACK": "Back",
    "HOME": "Home",
    "DPAD_UP": "Up",
    "DPAD_DOWN": "Down",
    "DPAD_LEFT": "Left",
    "DPAD_RIGHT": "Right",
    "DPAD_MIDDLE": "OK",
    "CHANNEL_UP": "Channel +",
    "CHANNEL_DOWN": "Channel −",
    "PLAY": "Play",
    "PREV": "Previous",
    "NEXT": "Next",
    "RECORD": "Record",
    "MENU": "Menu",
    "VOICE": "Voice",
}
REPEAT_BUTTONS = {"DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT", "CHANNEL_UP", "CHANNEL_DOWN", "PREV", "NEXT"}
PLAYBACK_BUTTONS = {"PLAY", "PAUSE", "STOP", "PREV", "NEXT", "RECORD"}


def playback_label(button, command):
    cmd = str((command or {}).get("cmd_id") or "")
    param = str(((command or {}).get("params") or {}).get("command") or "")
    blob = (cmd + " " + param).lower().replace("-", "_")
    if "play_pause" in blob or "playpause" in blob:
        return "Play/Pause"
    if "fast_forward" in blob or "fastforward" in blob or cmd.upper() == "FORWARD" or param.upper() == "FORWARD":
        return "Fast Forward"
    if cmd.upper() == "EJECT" or param.upper() == "EJECT":
        return "Eject"
    if "rewind" in blob or "reverse" in blob:
        return "Rewind"
    if "pause" in blob:
        return "Pause"
    if cmd.endswith("stop") or param.upper() == "STOP":
        return "Stop"
    if "record" in blob:
        return "Record"
    if "previous" in blob:
        return "Previous"
    if cmd.endswith("next") or param.upper() == "NEXT":
        return "Next"
    if cmd.endswith("play") or param.upper() == "PLAY":
        return "Play"
    if button == "STOP":
        return "Stop"
    return BUTTON_LABELS.get(button, button)


def is_playback_command(command):
    label = playback_label("", command)
    return label in {"Play", "Pause", "Play/Pause", "Stop", "Rewind", "Fast Forward", "Previous", "Next", "Record", "Eject"}


def is_screen_stop(item):
    short = (item.get("short_press") or {}).get("cmd_id")
    return short == "TURN_SCREEN_ON"

SKIP_COMMANDS = {"media_player.off", "off", "POWER_OFF", "POWER_TOGGLE"}


def command_label(item):
    text = item.get("text")
    if isinstance(text, dict):
        text = text.get("en") or text.get("en_US") or next(iter(text.values()), "")
    if text:
        return str(text)
    cmd = ((item.get("command") or {}).get("params") or {}).get("command") or (item.get("command") or {}).get("cmd_id") or ""
    names = {"red": "Red", "green": "Green", "yellow": "Yellow", "blue": "Blue"}
    if str(cmd).lower() in names:
        return names[str(cmd).lower()]
    if str(cmd).isdigit():
        return str(cmd)
    icon = str(item.get("icon") or "")
    if icon.startswith("uc:") and icon[3:].isdigit():
        return icon[3:]
    return ""


def read_controls_cache():
    data = read_json(CONTROLS_CACHE, {})
    return data if isinstance(data, dict) else {}


def store_activity_controls(entity_id, payload):
    if not entity_id or not isinstance(payload, dict) or not payload.get("ok"):
        return
    with _lock:
        data = read_controls_cache()
        activities = data.get("activities") if isinstance(data.get("activities"), dict) else {}
        activities[entity_id] = {
            "ok": True,
            "buttons": payload.get("buttons") or [],
            "pages": payload.get("pages") or [],
            "volume": bool(payload.get("volume")),
            "screen": bool(payload.get("screen")),
        }
        write_json(CONTROLS_CACHE, {"saved": time.time(), "activities": activities})


def cached_activity_controls(entity_id):
    item = (read_controls_cache().get("activities") or {}).get(entity_id)
    if not isinstance(item, dict) or not item.get("ok"):
        return None
    return {
        "ok": True,
        "cached": True,
        "buttons": item.get("buttons") or [],
        "pages": item.get("pages") or [],
        "volume": bool(item.get("volume")),
        "screen": bool(item.get("screen")),
    }


def shown_activity(cache, alive):
    if alive:
        for item in cache.get("activities") or []:
            if str(item.get("state") or "").upper() in ("ON", "RUNNING"):
                return item.get("name")
    ha = (ha_state(LIVING_ROOM_SELECT) or {}).get("state")
    if ha and ha not in ("Power Off", "unavailable", "unknown"):
        return ha
    for item in cache.get("activities") or []:
        if str(item.get("state") or "").upper() in ("ON", "RUNNING"):
            return item.get("name")
    return None


def prefetch_activity_controls(cache):
    def run():
        alive, _version = remote_alive()
        if not alive:
            return
        for item in cache.get("activities") or []:
            entity_id = item.get("entity_id")
            if not entity_id:
                continue
            try:
                payload = fetch_activity_controls(entity_id)
            except Exception:
                continue
            if payload.get("ok"):
                store_activity_controls(entity_id, payload)
    threading.Thread(target=run, daemon=True).start()


def resolve_activity_id(entity_id):
    cache = read_json(CACHE, {})
    activities = cache.get("activities") or []
    if entity_id:
        if any(item.get("entity_id") == entity_id for item in activities):
            return entity_id
        match = find_activity(cache, entity_id)
        if match and match.get("entity_id"):
            return match.get("entity_id")
        cached_ids = read_controls_cache().get("activities") or {}
        if entity_id in cached_ids:
            return entity_id
    name = shown_activity(cache, False)
    match = find_activity(cache, name) if name else None
    if match and match.get("entity_id"):
        return match.get("entity_id")
    return entity_id or ""


def activity_controls(entity_id):
    entity_id = resolve_activity_id(entity_id)
    if not entity_id:
        return {"ok": False, "error": "Activity controls did not load."}
    alive, _version = remote_alive()
    if not alive:
        cached = cached_activity_controls(entity_id)
        if cached:
            return layoutlib.apply_activity_buttons(cached, _layout, entity_id)
        return {"ok": False, "error": "Activity controls did not load."}
    payload = fetch_activity_controls(entity_id)
    if payload.get("ok"):
        store_activity_controls(entity_id, payload)
        return layoutlib.apply_activity_buttons(payload, _layout, entity_id)
    cached = cached_activity_controls(entity_id)
    if cached:
        return layoutlib.apply_activity_buttons(cached, _layout, entity_id)
    return payload


def fetch_activity_controls(entity_id):
    if not entity_id:
        return {"ok": False, "error": "Remote is asleep or off."}
    buttons = []
    status, mapping = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/buttons", headers=remote_headers())
    if status != 200 or not isinstance(mapping, list):
        return {"ok": False, "error": "Activity controls did not load."}
    if status == 200 and isinstance(mapping, list):
        for item in mapping:
            button = item.get("button")
            short = item.get("short_press") or {}
            if not button or button in ("VOLUME_UP", "VOLUME_DOWN", "MUTE", "POWER"):
                continue
            if button == "STOP" and is_screen_stop(item):
                continue
            if short.get("cmd_id") and short.get("cmd_id") not in SKIP_COMMANDS:
                label = playback_label(button, short) if button in PLAYBACK_BUTTONS else BUTTON_LABELS.get(button, button)
                buttons.append({
                    "id": "button:" + button,
                    "label": label,
                    "repeat": button in REPEAT_BUTTONS,
                    "group": "playback" if button in PLAYBACK_BUTTONS else "",
                })
            long = item.get("long_press") or {}
            if button in PLAYBACK_BUTTONS and long.get("cmd_id") and long.get("cmd_id") not in SKIP_COMMANDS and long.get("cmd_id") not in ("TURN_SCREEN_OFF", "TURN_SCREEN_ON"):
                long_label = playback_label(button, long)
                short_label = playback_label(button, short) if short.get("cmd_id") else ""
                if is_playback_command(long) and long_label != short_label:
                    buttons.append({
                        "id": "button:" + button + ":long",
                        "label": long_label,
                        "repeat": False,
                        "group": "playback",
                    })
    pages = []
    ustatus, ui = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/ui", headers=remote_headers())
    if ustatus == 200 and isinstance(ui, dict):
        for page in ui.get("pages") or []:
            pname = page.get("name")
            if isinstance(pname, dict):
                pname = pname.get("en") or pname.get("en_US") or next(iter(pname.values()), "")
            if str(pname).lower() == "lights":
                continue
            page_items = page.get("items")
            if not page_items and page.get("page_id"):
                pstatus, detail = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/ui/pages/{quote(str(page.get('page_id')), safe='')}", headers=remote_headers())
                if pstatus == 200 and isinstance(detail, dict):
                    page_items = detail.get("items") or []
            items = []
            for index, item in enumerate(page_items or []):
                command = item.get("command") or {}
                cmd = command.get("cmd_id") or ""
                icon = str(item.get("icon") or "")
                if not cmd or cmd in SKIP_COMMANDS or "power-off" in icon:
                    continue
                label = command_label(item)
                if not label or label.lower() in ("off", "power off", "power"):
                    continue
                if command_turns_playstation_off(command.get("entity_id"), cmd, command.get("params")):
                    continue
                if icon:
                    cache_remote_icon(icon)
                items.append({
                    "id": f"page:{page.get('page_id')}:{index}",
                    "label": label,
                    "repeat": False,
                    "icon": icon,
                    "artwork": icon_artwork_id(icon) if artwork_ready(icon_artwork_id(icon)) else "",
                })
            if items:
                pages.append({"name": pname, "items": items})
    stop = None
    if status == 200 and isinstance(mapping, list):
        stop = next((item for item in mapping if item.get("button") == "STOP"), None)
    screen = bool(stop and ((stop.get("short_press") or {}).get("cmd_id") == "TURN_SCREEN_ON" or (stop.get("long_press") or {}).get("cmd_id") == "TURN_SCREEN_OFF"))
    volume = False
    if status == 200 and isinstance(mapping, list):
        volume = any(item.get("button") in ("VOLUME_UP", "VOLUME_DOWN") and (item.get("short_press") or {}).get("cmd_id") for item in mapping)
    return {"ok": True, "buttons": buttons, "pages": pages, "volume": volume, "screen": screen}


def send_activity_control(entity_id, control_id):
    alive, _version = remote_alive()
    if not alive:
        return {"ok": False, "error": "Remote is asleep or off."}
    command = None
    if control_id.startswith("button:"):
        button = control_id.split(":", 1)[1]
        press = "short_press"
        if button.endswith(":long"):
            button = button[:-5]
            press = "long_press"
        status, mapping = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/buttons/{quote(button, safe='')}", headers=remote_headers())
        command = mapping.get(press) if status == 200 and isinstance(mapping, dict) else None
    elif control_id.startswith("page:"):
        _kind, page_id, index = control_id.split(":", 2)
        status, page = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/ui/pages/{quote(page_id, safe='')}", headers=remote_headers())
        items = page.get("items") if status == 200 and isinstance(page, dict) else None
        if items is None:
            ustatus, ui = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/ui", headers=remote_headers())
            if ustatus == 200 and isinstance(ui, dict):
                match = next((item for item in ui.get("pages") or [] if str(item.get("page_id")) == page_id), None)
                items = (match or {}).get("items") or []
            else:
                items = []
        try:
            command = (items[int(index)] or {}).get("command")
        except Exception:
            command = None
    if not isinstance(command, dict) or not command.get("cmd_id") or not command.get("entity_id"):
        return {"ok": False, "error": "That control is not mapped."}
    if command.get("cmd_id") in SKIP_COMMANDS or command_turns_playstation_off(command.get("entity_id"), command.get("cmd_id"), command.get("params")):
        return {"ok": False, "error": "This page does not turn the PlayStation off."}
    payload = {"cmd_id": command["cmd_id"]}
    if command.get("params"):
        payload["params"] = command["params"]
    send_status, _body = http_json(
        "PUT",
        f"http://{REMOTE}/api/entities/{command['entity_id']}/command",
        payload,
        headers=remote_headers(),
        timeout=8,
    )
    return {"ok": send_status in (200, 204), "status": send_status}


def send_power_off():
    alive, _version = remote_alive()
    if not alive:
        return {"ok": False, "error": "Remote is asleep or off."}
    refresh_cache()
    cache = read_json(CACHE, {})
    name = current_activity(cache)
    activity = find_activity(cache, name) if name else None
    if not activity:
        return {"ok": False, "error": "No running activity to turn off."}
    status, mapping = http_json(
        "GET",
        f"http://{REMOTE}/api/activities/{activity['entity_id']}/buttons/POWER",
        headers=remote_headers(),
    )
    action = mapping.get("short_press") if status == 200 and isinstance(mapping, dict) else None
    if isinstance(action, dict) and action.get("cmd_id") and action.get("entity_id"):
        payload = {"cmd_id": action["cmd_id"]}
        if action.get("params"):
            payload["params"] = action["params"]
        send_status, _body = http_json(
            "PUT",
            f"http://{REMOTE}/api/entities/{action['entity_id']}/command",
            payload,
            headers=remote_headers(),
            timeout=20,
        )
        refresh_cache()
        return {"ok": send_status in (200, 204), "path": "mapped", "activity": name, "status": send_status}
    send_status, _body = http_json(
        "PUT",
        f"http://{REMOTE}/api/entities/{activity['entity_id']}/command",
        {"cmd_id": "activity.off"},
        headers=remote_headers(),
        timeout=30,
    )
    if send_status not in (200, 204):
        send_status, _body = http_json(
            "PUT",
            f"http://{REMOTE}/api/entities/{activity['entity_id']}/command",
            {"cmd_id": "off"},
            headers=remote_headers(),
            timeout=30,
        )
    refresh_cache()
    return {"ok": send_status in (200, 204), "path": "activity.off", "activity": name, "status": send_status}


def power_plan():
    alive, _version = remote_alive()
    if not alive:
        return {"ok": False, "error": "Remote is asleep or off."}
    cache = read_json(CACHE, {})
    name = current_activity(cache)
    activity = find_activity(cache, name) if name else None
    if not activity:
        return {"ok": True, "activity": None, "action": "none"}
    status, mapping = http_json(
        "GET",
        f"http://{REMOTE}/api/activities/{activity['entity_id']}/buttons/POWER",
        headers=remote_headers(),
    )
    action = mapping.get("short_press") if status == 200 and isinstance(mapping, dict) else None
    if isinstance(action, dict) and action.get("cmd_id"):
        return {"ok": True, "activity": name, "action": "mapped", "command": action.get("cmd_id")}
    return {"ok": True, "activity": name, "action": "activity.off"}


def send_screen(turn_on):
    command = "TURN_SCREEN_ON" if turn_on else "TURN_SCREEN_OFF"
    alive, _version = remote_alive()
    if alive and LG_UC_PLAYER:
        status, _body = http_json(
            "PUT",
            f"http://{REMOTE}/api/entities/{LG_UC_PLAYER}/command",
            {"cmd_id": command},
            headers=remote_headers(),
            timeout=8,
        )
        return {"ok": status in (200, 204), "path": "remote", "command": command}
    button = LG_SCREEN_ON if turn_on else LG_SCREEN_OFF
    return {"ok": ha_service("input_button", "press", button), "path": "home_assistant", "command": command}


def send_remote_ir(remote_id, command):
    if command not in SAFE_IR:
        return {"ok": False, "error": "That Blu Ray command is not sent from this page."}
    alive, _version = remote_alive()
    if not alive:
        return {"ok": False, "error": "Remote is asleep or off."}
    status, _body = http_json(
        "PUT",
        f"http://{REMOTE}/api/entities/{remote_id}/command",
        {"cmd_id": "remote.send_cmd", "params": {"command": command}},
        headers=remote_headers(),
        timeout=8,
    )
    return {"ok": status in (200, 204), "status": status, "path": "remote"}


def dock_ir(command):
    if command not in SAFE_IR:
        return {"ok": False, "error": "That Blu Ray command is not sent from this page."}
    hosts = [host for host in DOCKS if dock_alive(host)]
    if not hosts:
        return {"ok": False, "error": "No configured dock answered."}
    cache = read_json(IR_CACHE, {})
    code = (cache.get("learned") or {}).get(command)
    if not code or not code.get("value"):
        return {
            "ok": False,
            "error": "Learned Blu Ray codes are not cached yet. They normally leave the handset blaster.",
        }
    try:
        import asyncio
        import websockets
    except Exception:
        return {"ok": False, "error": "Dock client is unavailable."}

    async def send(host, password):
        uri = f"ws://{host}/ws"
        async with websockets.connect(uri, open_timeout=4, close_timeout=2) as ws:
            hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=4))
            if hello.get("type") != "auth_required":
                return False, "no greeting"
            await ws.send(json.dumps({"type": "auth", "token": password}))
            auth = json.loads(await asyncio.wait_for(ws.recv(), timeout=4))
            if auth.get("code") != 200:
                return False, "auth"
            await ws.send(json.dumps({
                "type": "dock",
                "id": 1,
                "command": "ir_send",
                "code": code.get("value"),
                "format": str(code.get("format") or "pronto").lower(),
                "int_side": True,
                "int_top": True,
            }))
            reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=4))
            return reply.get("code") in (200, 202), str(reply.get("code"))

    ok, detail = False, "error"
    for host in hosts:
        for password in _secrets.get("dock_passwords") or [""]:
            try:
                ok, detail = asyncio.run(send(host, password))
            except Exception:
                ok, detail = False, "error"
            if ok:
                break
        if ok:
            break
    return {
        "ok": ok,
        "note": (
            "A dock sent the cached learned command on its internal blasters."
            if ok
            else "The dock did not send. Learned Blu Ray commands normally leave the handset blaster."
        ),
        "detail": detail if not ok else "sent",
    }


def cache_learned_ir():
    alive, _version = remote_alive()
    if not alive or not _secrets["remote_key"] or not UB820_REMOTE:
        return False
    status, remote = http_json(
        "GET",
        f"http://{REMOTE}/api/remotes/{UB820_REMOTE}",
        headers=remote_headers(),
    )
    codeset_id = ((((remote or {}).get("options") or {}).get("ir") or {}).get("codeset") or {}).get("id")
    if status != 200 or not codeset_id:
        return False
    cstatus, body = http_json(
        "GET",
        f"http://{REMOTE}/api/ir/codes/custom/{codeset_id}",
        headers=remote_headers(),
    )
    if cstatus != 200 or not isinstance(body, dict):
        return False
    learned = {}
    for item in body.get("codes") or []:
        key = item.get("key")
        if key and item.get("value"):
            learned[key] = {"format": item.get("format"), "value": item.get("value")}
    names = []
    nstatus = 0
    if PANASONIC3_CODESET:
        nstatus, names = http_json(
            "GET",
            f"http://{REMOTE}/api/ir/codes/manufacturers/panasonic/{PANASONIC3_CODESET}",
            headers=remote_headers(),
        )
    write_json(IR_CACHE, {
        "learned": learned,
        "learned_emitter": "handset",
        "panasonic3_commands": names if nstatus == 200 and isinstance(names, list) else [],
        "panasonic3_payloads": False,
    })
    os.chmod(IR_CACHE, 0o600)
    return bool(learned)


def _config_role_values():
    return {
        "living_room_select": os.environ.get("LIVING_ROOM_SELECT") or "",
        "lg_player": os.environ.get("LG_PLAYER") or "",
        "denon_player": os.environ.get("DENON_PLAYER") or "",
        "sky_player": os.environ.get("SKY_PLAYER") or "",
        "appletv_player": os.environ.get("APPLETV_PLAYER") or "",
        "appletv_remote": os.environ.get("APPLETV_REMOTE") or "",
        "ps5_switch": os.environ.get("PS5_SWITCH") or "",
        "bluray_player": os.environ.get("BLURAY_PLAYER") or "",
        "lg_screen_on": os.environ.get("LG_SCREEN_ON") or "",
        "lg_screen_off": os.environ.get("LG_SCREEN_OFF") or "",
        "lg_uc_player": os.environ.get("LG_UC_PLAYER") or "",
        "ub820_remote": os.environ.get("UB820_REMOTE") or "",
        "panasonic3_remote": os.environ.get("PANASONIC3_REMOTE") or "",
    }


def apply_layout(raw):
    global LIGHTS, LIGHT_WIDE, PANASONIC3_CODESET, _layout
    global LIVING_ROOM_SELECT, LG_PLAYER, DENON_PLAYER, SKY_PLAYER
    global APPLETV_PLAYER, APPLETV_REMOTE, PS5_SWITCH, BLURAY_PLAYER
    global LG_SCREEN_ON, LG_SCREEN_OFF, LG_UC_PLAYER, UB820_REMOTE, PANASONIC3_REMOTE
    merged = layoutlib.merge_layout(raw)
    for name in (
        "LIVING_ROOM_SELECT", "LG_PLAYER", "DENON_PLAYER", "SKY_PLAYER",
        "APPLETV_PLAYER", "APPLETV_REMOTE", "PS5_SWITCH", "BLURAY_PLAYER",
        "LG_SCREEN_ON", "LG_SCREEN_OFF", "LG_UC_PLAYER", "UB820_REMOTE", "PANASONIC3_REMOTE",
    ):
        globals()[name] = ""
    used_player = False
    for device in merged.get("devices") or []:
        use = device.get("use") or ""
        entity = device.get("entity") or ""
        target = layoutlib.USE_TO_GLOBAL.get(use)
        if use == "player":
            if not used_player:
                SKY_PLAYER = entity
                used_player = True
            elif not APPLETV_PLAYER:
                APPLETV_PLAYER = entity
            elif not BLURAY_PLAYER:
                BLURAY_PLAYER = entity
            continue
        if target:
            globals()[target] = entity
        if use == "remote" and not APPLETV_REMOTE:
            APPLETV_REMOTE = entity
    PANASONIC3_CODESET = merged.get("codeset") or ""
    LIGHTS = [(item["id"], item["label"]) for item in merged.get("lights") or []]
    LIGHT_WIDE = {item["id"] for item in merged.get("lights") or [] if item.get("wide")}
    _layout = merged
    return merged


def load_layout():
    if LAYOUT.is_file():
        return apply_layout(read_json(LAYOUT, {}))
    roles = _config_role_values()
    lights = _parse_lights(os.environ.get("LIGHTS") or "")
    codeset = os.environ.get("PANASONIC3_CODESET") or ""
    seeded = any(roles.values()) or bool(lights) or bool(codeset)
    layout = layoutlib.seed_layout(roles, lights, codeset) if seeded else layoutlib.blank_layout()
    apply_layout(layout)
    layoutlib.write_layout(LAYOUT, _layout)
    return _layout


def save_layout(raw):
    layout = apply_layout(raw)
    layoutlib.write_layout(LAYOUT, layout)
    return layout


def setup_payload():
    layout = _layout or layoutlib.blank_layout()
    cache = read_json(CACHE, {})
    activities = []
    for item in cache.get("activities") or []:
        activities.append({
            "name": item.get("name") or "",
            "entity_id": item.get("entity_id") or "",
        })
    return {
        "ok": True,
        "layout": layout,
        "uses": layoutlib.USE_SPECS,
        "actions": layoutlib.BUTTON_ACTIONS,
        "section_choices": layoutlib.SECTION_SPECS,
        "activities": activities,
    }


def entity_catalog():
    items = []
    for record in ha_states():
        entity_id = layoutlib.clean_entity(record.get("entity_id"))
        if not entity_id:
            continue
        domain = entity_id.split(".", 1)[0]
        name = layoutlib.clean_text((record.get("attributes") or {}).get("friendly_name")) or entity_id
        items.append({"id": entity_id, "name": name, "domain": domain})
    items.sort(key=lambda item: (item["domain"], item["name"].lower(), item["id"]))
    return {"ok": True, "entities": items}


def layout_entities():
    allowed = {item["id"] for item in (_layout.get("lights") or [])}
    for device in _layout.get("devices") or []:
        if device.get("entity"):
            allowed.add(device["entity"])
    return allowed


def device_by_id(device_id):
    for device in _layout.get("devices") or []:
        if device.get("id") == device_id:
            return device
    return None


def send_layout_button(button_id):
    button = next((item for item in _layout.get("buttons") or [] if item.get("id") == button_id), None)
    if not button or button.get("visible") is False:
        return {"ok": False, "error": "Unknown button"}
    device = device_by_id(button.get("device") or "")
    entity = (device or {}).get("entity") or ""
    if not entity or entity not in layout_entities():
        return {"ok": False, "error": "That button has no device."}
    return send_entity_action(entity, button.get("action") or "", button.get("command") or "")


def send_entity_action(entity, action, command=""):
    if entity not in layout_entities():
        return {"ok": False, "error": "Unknown device"}
    domain = entity.split(".", 1)[0]
    if action == "toggle":
        if domain == "scene":
            return {"ok": ha_service("scene", "turn_on", entity)}
        state = ha_state(entity) or {}
        service = "turn_off" if state.get("state") == "on" else "turn_on"
        return {"ok": ha_service(domain, service, entity)}
    if action == "turn_on":
        return {"ok": ha_service(domain, "turn_on", entity)}
    if action == "turn_off":
        return {"ok": ha_service(domain, "turn_off", entity)}
    if action == "volume_up":
        return {"ok": ha_service("media_player", "volume_up", entity)}
    if action == "volume_down":
        return {"ok": ha_service("media_player", "volume_down", entity)}
    if action == "mute":
        muted = False
        status, raw = http_json("GET", f"{_secrets['ha_url']}/api/states/{entity}", headers=ha_headers())
        if status == 200 and isinstance(raw, dict):
            muted = bool((raw.get("attributes") or {}).get("is_volume_muted"))
        return {"ok": ha_service("media_player", "volume_mute", entity, {"is_volume_muted": not muted})}
    if action == "press":
        service = "press" if domain in ("button", "input_button") else "turn_on"
        return {"ok": ha_service(domain, service, entity)}
    if action == "command":
        command = layoutlib.clean_text(command, 80)
        if not command:
            return {"ok": False, "error": "Command is missing"}
        if domain == "remote":
            return {"ok": ha_service("remote", "send_command", entity, {"command": command})}
        if domain == "media_player":
            return {"ok": ha_service("media_player", "play_media", entity, {"media_content_type": "command", "media_content_id": command})}
        return {"ok": False, "error": "That device cannot take a command"}
    return {"ok": False, "error": "Unknown action"}


def status_payload():
    alive, version = remote_alive()
    if alive:
        refresh_cache()
        cache_learned_ir()
        try_sync()
    cache = read_json(CACHE, {})
    ir_cache = read_json(IR_CACHE, {})
    pending = read_json(STATE, {})
    lights = []
    for entity, label in LIGHTS:
        state = ha_state(entity)
        lights.append({
            "id": entity,
            "label": label,
            "wide": entity in LIGHT_WIDE,
            "state": None if not state or entity.startswith("scene.") else state.get("state"),
        })
    dock_states = [dock_alive(host) for host in DOCKS]
    any_dock = any(dock_states)
    learned_ready = bool((ir_cache.get("learned") or {}).get("DISPLAY"))
    if alive:
        prefetch_activity_controls(cache)
    return {
        "remote_awake": alive,
        "firmware": (version or {}).get("os"),
        "activity": shown_activity(cache, alive),
        "artwork": current_artwork(cache, alive),
        "activities": activity_choices(cache),
        "pending": pending,
        "sub_dock": any_dock,
        "tv_dock": any_dock,
        "docks": [{"answered": state} for state in dock_states],
        "learned_ir_cached": learned_ready,
        "panasonic3_commands": ir_cache.get("panasonic3_commands") or [],
        "devices": {
            "lg": ha_state(LG_PLAYER),
            "denon": ha_state(DENON_PLAYER),
            "sky": ha_state(SKY_PLAYER),
            "appletv": ha_state(APPLETV_PLAYER),
            "ps5": ha_state(PS5_SWITCH),
            "bluray": ha_state(BLURAY_PLAYER),
        },
        "lights": lights,
        "layout": layoutlib.public_layout(_layout),
        "title": (_layout or {}).get("title") or "Remote",
        "sync_note": "Firmware 2.9.13 cannot put the remote on an activity without running that activity again. This page will not do that.",
        "blockers": {
            "handset": "Learned Panasonic UB820 commands normally leave the Remote 3 handset blaster.",
            "tv_dock": "Some Blu-ray remotes send from a dock. If that dock is offline, those buttons cannot work.",
            "panasonic3": "One Blu-ray remote is assigned to a dock. The remote lists its command names, but it does not give this page the generic code payloads, so the page cannot replay that remote by itself when the remote is off.",
            "sub_dock": "When the remote is off, a configured dock can send a cached learned Display, Info, or cursor command on its internal blasters. External dock ports are not active.",
        },
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log(fmt % args)

    def _send(self, code, payload, content_type="application/json"):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode() or "{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/api/status", "/api/now"):
            self._send(200, status_payload())
            return
        if path == "/api/power":
            self._send(200, power_plan())
            return
        if path == "/api/artwork":
            query = urlparse(self.path).query
            artwork_id = ""
            for part in query.split("&"):
                if part.startswith("id="):
                    artwork_id = unquote(part.split("=", 1)[1])
            payload, content_type = read_artwork(artwork_id)
            if not payload:
                self._send(404, {"error": "not found"})
                return
            self._send(200, payload, content_type)
            return
        if path == "/api/controls":
            query = urlparse(self.path).query
            entity_id = ""
            for part in query.split("&"):
                if part.startswith("entity_id="):
                    entity_id = unquote(part.split("=", 1)[1])
            self._send(200, activity_controls(entity_id))
            return
        if path == "/api/setup":
            self._send(200, setup_payload())
            return
        if path == "/api/entities":
            self._send(200, entity_catalog())
            return
        if path in ("/", "/index.html"):
            self._send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if path in ("/edit", "/edit.html"):
            self._send(200, (ROOT / "edit.html").read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._body()
        if path == "/api/setup":
            if not isinstance(body, dict):
                self._send(400, {"ok": False, "error": "Layout must be an object"})
                return
            incoming = body.get("layout") if isinstance(body.get("layout"), dict) else body
            self._send(200, {"ok": True, "layout": save_layout(incoming)})
            return
        if path == "/api/activity":
            name = body.get("name")
            entity_id = body.get("entity_id")
            if entity_id:
                name = None
            elif name not in ACTIVITIES and name != "Power Off" and not find_activity(read_json(CACHE, {}), name):
                self._send(400, {"ok": False, "error": "Unknown activity"})
                return
            if name == "Power Off":
                self._send(200, {"ok": False, "error": "Power Off is left to the physical remote so this page does not turn the PlayStation off."})
                return
            self._send(200, start_activity(name, entity_id))
            return
        if path == "/api/button":
            self._send(200, send_remote_button(str(body.get("button") or ""), str(body.get("press") or "short_press")))
            return
        if path == "/api/fallback":
            self._send(200, fallback(body))
            return
        if path == "/api/control":
            self._send(200, send_activity_control(str(body.get("entity_id") or ""), str(body.get("control") or "")))
            return
        if path == "/api/power":
            self._send(200, send_power_off())
            return
        if path == "/api/screen":
            action = str(body.get("action") or "")
            if action not in ("on", "off"):
                self._send(400, {"ok": False, "error": "Screen action must be on or off"})
                return
            self._send(200, send_screen(action == "on"))
            return
        if path == "/api/ir":
            command = str(body.get("command") or "")
            path_name = str(body.get("path") or "auto")
            alive, _version = remote_alive()
            if path_name == "handset" or (path_name == "auto" and alive):
                self._send(200, send_remote_ir(UB820_REMOTE, command))
                return
            if path_name == "subdock-remote":
                if not alive:
                    self._send(200, {"ok": False, "error": "Panasonic 3 through the remote needs the remote awake."})
                    return
                self._send(200, send_remote_ir(PANASONIC3_REMOTE, command))
                return
            self._send(200, dock_ir(command))
            return
        if path == "/api/wake":
            wake_remote()
            self._send(200, {"ok": True})
            return
        self._send(404, {"error": "not found"})


def fallback(body):
    action = body.get("action")
    if action == "denon_vol_up":
        return {"ok": ha_service("media_player", "volume_up", DENON_PLAYER)}
    if action == "denon_vol_down":
        return {"ok": ha_service("media_player", "volume_down", DENON_PLAYER)}
    if action == "denon_mute":
        muted = False
        status, raw = http_json("GET", f"{_secrets['ha_url']}/api/states/{DENON_PLAYER}", headers=ha_headers())
        if status == 200 and isinstance(raw, dict):
            muted = bool((raw.get("attributes") or {}).get("is_volume_muted"))
        return {"ok": ha_service("media_player", "volume_mute", DENON_PLAYER, {"is_volume_muted": not muted})}
    if action == "lg_info":
        return {"ok": ha_service("webostv", "button", LG_PLAYER, {"button": "INFO"})}
    if action == "sky":
        command = body.get("command")
        allowed = {"up", "down", "left", "right", "select", "backup", "play", "pause", "channelup", "channeldown"}
        if command not in allowed:
            return {"ok": False, "error": "Sky command not allowed"}
        return {"ok": ha_service("media_player", "play_media", SKY_PLAYER, {"media_content_type": "skyq", "media_content_id": command})}
    if action == "appletv":
        command = body.get("command")
        allowed = {"up", "down", "left", "right", "select", "menu", "home", "play_pause"}
        if command not in allowed:
            return {"ok": False, "error": "Apple TV command not allowed"}
        return {"ok": ha_service("remote", "send_command", APPLETV_REMOTE, {"command": command})}
    if action == "light":
        entity = body.get("entity")
        if entity not in {item[0] for item in LIGHTS}:
            return {"ok": False, "error": "Unknown light"}
        if entity.startswith("scene."):
            return {"ok": ha_service("scene", "turn_on", entity)}
        state = ha_state(entity) or {}
        service = "turn_off" if state.get("state") == "on" else "turn_on"
        domain = entity.split(".", 1)[0]
        return {"ok": ha_service(domain, service, entity)}
    if action == "ps5_on":
        return {"ok": ha_service("switch", "turn_on", PS5_SWITCH)}
    if action == "layout_button":
        return send_layout_button(str(body.get("id") or ""))
    if action == "device":
        device = device_by_id(str(body.get("id") or ""))
        if not device:
            return {"ok": False, "error": "Unknown device"}
        return send_entity_action(device.get("entity") or "", str(body.get("command") or "toggle"), str(body.get("value") or ""))
    return {"ok": False, "error": "Unknown fallback action"}


def local_ipv4():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("1.1.1.1", 80))
        return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        sock.close()


def advertise_mdns():
    try:
        from zeroconf import ServiceInfo, Zeroconf
    except Exception:
        log("mdns unavailable")
        return None
    role = os.environ.get("MDNS_ROLE") or "primary"
    name = "Living Room Remote" if role == "primary" else "Living Room Remote Backup"
    address = local_ipv4()
    info = ServiceInfo(
        "_livingroom._tcp.local.",
        f"{name}._livingroom._tcp.local.",
        addresses=[socket.inet_aton(address)],
        port=PORT,
        properties={"role": role},
        server=f"{socket.gethostname().split('.')[0]}.local.",
    )
    zeroconf = Zeroconf()
    zeroconf.register_service(info)
    log("mdns advertised")
    return zeroconf


def main():
    seed_data_files()
    _load_ha()
    try:
        _load_remote_secrets()
        remote_ready = bool(_secrets["remote_key"])
        dock_ready = bool(_secrets["dock_passwords"])
        log("remote credentials loaded" if remote_ready else "remote credentials unavailable")
        log("dock credentials loaded" if dock_ready else "dock credentials unavailable")
    except Exception:
        log("remote credentials unavailable")
    log("home assistant token loaded" if _secrets["ha_token"] else "home assistant token unavailable")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    advertise_mdns()
    log(f"listening on {PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
