#!/usr/bin/env python3
"""Primary Home Assistant add-on server for the Living Room phone page and app.

Secrets stay in memory and are never logged. The Mac mini server on port 8793
remains the backup.
"""

from __future__ import annotations

import hashlib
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

import direct_control
import direct_now
import live_activity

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

ROLE_SPECS = [
    {"key": "living_room_select", "name": "LIVING_ROOM_SELECT", "label": "Activity select", "group": "Room", "domains": ["select", "input_select"]},
    {"key": "lg_player", "name": "LG_PLAYER", "label": "Television", "group": "Devices", "domains": ["media_player"]},
    {"key": "denon_player", "name": "DENON_PLAYER", "label": "AVR", "group": "Devices", "domains": ["media_player"]},
    {"key": "sky_player", "name": "SKY_PLAYER", "label": "Sky Q", "group": "Devices", "domains": ["media_player"]},
    {"key": "appletv_player", "name": "APPLETV_PLAYER", "label": "Apple TV player", "group": "Devices", "domains": ["media_player"]},
    {"key": "appletv_remote", "name": "APPLETV_REMOTE", "label": "Apple TV remote", "group": "Devices", "domains": ["remote"]},
    {"key": "ps5_switch", "name": "PS5_SWITCH", "label": "PlayStation", "group": "Devices", "domains": ["switch", "media_player"]},
    {"key": "bluray_player", "name": "BLURAY_PLAYER", "label": "Blu-ray player", "group": "Devices", "domains": ["media_player"]},
    {"key": "lg_screen_on", "name": "LG_SCREEN_ON", "label": "Screen on", "group": "Screen", "domains": ["input_button", "button"]},
    {"key": "lg_screen_off", "name": "LG_SCREEN_OFF", "label": "Screen off", "group": "Screen", "domains": ["input_button", "button"]},
    {"key": "lg_uc_player", "name": "LG_UC_PLAYER", "label": "Remote 3 television", "group": "Remote 3", "domains": ["media_player"]},
    {"key": "ub820_remote", "name": "UB820_REMOTE", "label": "Learned Blu-ray remote", "group": "Remote 3", "domains": ["remote"]},
    {"key": "panasonic3_remote", "name": "PANASONIC3_REMOTE", "label": "Dock Blu-ray remote", "group": "Remote 3", "domains": ["remote"]},
]
SECTION_SPECS = [
    {"id": "activity", "label": "Activity picker"},
    {"id": "nav", "label": "Back and Home"},
    {"id": "dpad", "label": "Direction pad"},
    {"id": "channels", "label": "Channel buttons"},
    {"id": "volume", "label": "Volume"},
    {"id": "extras", "label": "Activity extras"},
    {"id": "pages", "label": "Activity pages"},
    {"id": "room", "label": "Screen, Power, and Wake"},
    {"id": "lights", "label": "Lights"},
    {"id": "more", "label": "More controls"},
]
MORE_SPECS = [
    {"id": "denon_vol_down", "label": "Denon −", "hold": "fb", "fb": "denon_vol_down"},
    {"id": "denon_vol_up", "label": "Denon +", "hold": "fb", "fb": "denon_vol_up"},
    {"id": "denon_mute", "label": "Denon mute", "fb": "denon_mute"},
    {"id": "lg_info", "label": "LG info", "fb": "lg_info"},
    {"id": "sky_up", "label": "Sky up", "hold": "sky", "sky": "up"},
    {"id": "sky_down", "label": "Sky down", "hold": "sky", "sky": "down"},
    {"id": "sky_select", "label": "Sky OK", "sky": "select"},
    {"id": "atv_up", "label": "Apple TV up", "hold": "atv", "atv": "up"},
    {"id": "atv_select", "label": "Apple TV OK", "atv": "select"},
    {"id": "ps5_on", "label": "PlayStation on", "fb": "ps5_on"},
    {"id": "handset_display", "label": "Handset display", "ir": "DISPLAY", "path": "handset"},
    {"id": "handset_info", "label": "Handset info", "ir": "INFO", "path": "handset"},
    {"id": "subdock_display", "label": "Dock remote display", "ir": "DISPLAY", "path": "subdock-remote"},
    {"id": "subdock_info", "label": "Dock remote info", "ir": "INFO", "path": "subdock-remote"},
    {"id": "dock_display", "label": "Dock direct display", "ir": "DISPLAY", "path": "dock"},
    {"id": "dock_info", "label": "Dock direct info", "ir": "INFO", "path": "dock"},
]
_layout = {}

FALLBACK_START = {}


SAFE_IR = {"DISPLAY", "INFO", "CURSOR_UP", "CURSOR_DOWN", "CURSOR_LEFT", "CURSOR_RIGHT", "CURSOR_ENTER"}
DOCK_IR = SAFE_IR | {
    "BACK",
    "RETURN",
    "EJECT",
    "FORWARD",
    "LANGUAGE",
    "MENU_DISC",
    "MENU_HOME",
    "MENU_POP_UP",
    "NETFLIX",
    "PAUSE",
    "PLAY",
    "PREVIOUS",
    "REVERSE",
    "STOP",
    "SUBTITLE",
    "POWER_ON",
}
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
    url = ha_picture_url(entity_id)
    stamp = ARTWORK / (artwork_id + ".pic")
    finger = hashlib.sha256(url.encode()).hexdigest() if url else ""
    if image and image.is_file() and stamp.is_file() and stamp.read_text() == finger and artwork_ready(artwork_id):
        return artwork_id
    if not url:
        return artwork_id if artwork_ready(artwork_id) else ""
    headers = ha_headers() if url.startswith(_secrets.get("ha_url") or "http://supervisor/core") else {}
    status, payload, content_type = http_bytes(url, headers=headers)
    if status == 200 and payload and (content_type.startswith("image/") or payload[:8] == b"\x89PNG\r\n\x1a\n" or payload[:2] == b"\xff\xd8"):
        save_artwork(artwork_id, payload, content_type if content_type.startswith("image/") else "image/jpeg")
        if finger:
            stamp.write_text(finger)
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


def activity_icon_artwork(name):
    cache = read_json(CACHE, {})
    icon = ""
    for item in cache.get("activities") or []:
        if item.get("name") == name:
            icon = item.get("icon") or ""
            break
    return cache_remote_icon(icon) if icon else ""


def activity_choice_label(cache, entity_id="", name=""):
    seen = {}
    for item in cache.get("activities") or []:
        item_name = item.get("name") or ""
        seen[item_name] = seen.get(item_name, 0) + 1
        label = item_name if seen[item_name] == 1 else f"{item_name} {seen[item_name]}"
        if entity_id and item.get("entity_id") == entity_id:
            return label
        if not entity_id and name and item_name == name and seen[item_name] == 1:
            return label
    return name or ""


def current_artwork(cache, alive):
    entity_id = shown_activity_id(cache, alive)
    name = shown_activity(cache, alive) or ""
    icon = ""
    for item in cache.get("activities") or []:
        if entity_id and item.get("entity_id") == entity_id:
            icon = item.get("icon") or ""
            name = item.get("name") or name
            break
        if not entity_id and item.get("name") == name:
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
    loaded = load_fallback_start()
    if loaded:
        log("fallback start loaded for %d activities" % loaded)
    load_layout()


def load_fallback_start():
    fallback_path = DATA / "fallback.json"
    if not fallback_path.is_file():
        return 0
    loaded = read_json(fallback_path, {})
    if not isinstance(loaded, dict):
        return 0
    FALLBACK_START.clear()
    FALLBACK_START.update(loaded)
    return len(FALLBACK_START)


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
    record = ha_record(entity_id)
    if not record:
        return None
    return {"state": record.get("state"), "name": (record.get("attributes") or {}).get("friendly_name")}


def ha_record(entity_id):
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
    return body


def ha_states():
    status, body = http_json(
        "GET",
        f"{_secrets['ha_url']}/api/states",
        headers=ha_headers(),
        timeout=8,
    )
    return body if status == 200 and isinstance(body, list) else []


def _clean_text(value, limit=180):
    return str(value or "").strip()[:limit]


def _role_values():
    return {spec["key"]: globals().get(spec["name"]) or "" for spec in ROLE_SPECS}


def default_layout():
    lights = []
    for entity, label in LIGHTS:
        lights.append({
            "id": entity,
            "label": label,
            "wide": label in {"Christmas Tree", "Boost Radiator"},
        })
    return {
        "roles": _role_values(),
        "codeset": PANASONIC3_CODESET,
        "lights": lights,
        "sections": [{"id": spec["id"], "visible": True} for spec in SECTION_SPECS],
        "more": [{"id": spec["id"], "label": spec["label"], "visible": True} for spec in MORE_SPECS],
    }


def _merge_layout(raw):
    base = default_layout()
    if not isinstance(raw, dict):
        return base
    roles = dict(base["roles"])
    incoming_roles = raw.get("roles") if isinstance(raw.get("roles"), dict) else {}
    for spec in ROLE_SPECS:
        if spec["key"] in incoming_roles:
            roles[spec["key"]] = _clean_text(incoming_roles.get(spec["key"]))
    lights = []
    incoming_lights = raw.get("lights") if isinstance(raw.get("lights"), list) else None
    if incoming_lights is None:
        lights = list(base["lights"])
    else:
        for item in incoming_lights:
            if not isinstance(item, dict):
                continue
            entity = _clean_text(item.get("id"))
            if not entity or "." not in entity:
                continue
            label = _clean_text(item.get("label")) or entity
            lights.append({"id": entity, "label": label, "wide": bool(item.get("wide"))})
    sections = []
    seen_sections = set()
    incoming_sections = raw.get("sections") if isinstance(raw.get("sections"), list) else []
    known_sections = {spec["id"] for spec in SECTION_SPECS}
    for item in incoming_sections:
        if not isinstance(item, dict):
            continue
        section_id = _clean_text(item.get("id"), 40)
        if section_id not in known_sections or section_id in seen_sections:
            continue
        seen_sections.add(section_id)
        sections.append({"id": section_id, "visible": item.get("visible") is not False})
    for spec in SECTION_SPECS:
        if spec["id"] not in seen_sections:
            sections.append({"id": spec["id"], "visible": True})
    more = []
    seen_more = set()
    incoming_more = raw.get("more") if isinstance(raw.get("more"), list) else []
    known_more = {spec["id"]: spec for spec in MORE_SPECS}
    for item in incoming_more:
        if not isinstance(item, dict):
            continue
        button_id = _clean_text(item.get("id"), 40)
        spec = known_more.get(button_id)
        if not spec or button_id in seen_more:
            continue
        seen_more.add(button_id)
        more.append({
            "id": button_id,
            "label": _clean_text(item.get("label"), 40) or spec["label"],
            "visible": item.get("visible") is not False,
        })
    for spec in MORE_SPECS:
        if spec["id"] not in seen_more:
            more.append({"id": spec["id"], "label": spec["label"], "visible": True})
    codeset = _clean_text(raw.get("codeset"), 80) if "codeset" in raw else base["codeset"]
    return {"roles": roles, "codeset": codeset, "lights": lights, "sections": sections, "more": more}


def apply_layout(layout):
    global LIGHTS, LIGHT_WIDE, PANASONIC3_CODESET, _layout
    merged = _merge_layout(layout)
    for spec in ROLE_SPECS:
        globals()[spec["name"]] = merged["roles"].get(spec["key"]) or ""
    PANASONIC3_CODESET = merged.get("codeset") or ""
    LIGHTS = [(item["id"], item["label"]) for item in merged["lights"]]
    LIGHT_WIDE = {item["id"] for item in merged["lights"] if item.get("wide")}
    _layout = merged
    return merged


DISCOVERY = {
    "living_room_select": {"domains": ["select", "input_select"], "words": ["living room", "activity"]},
    "lg_player": {"domains": ["media_player"], "words": ["webos", "lg", "oled"]},
    "denon_player": {"domains": ["media_player"], "words": ["denon"]},
    "sky_player": {"domains": ["media_player"], "words": ["sky q", "sky"]},
    "appletv_player": {"domains": ["media_player"], "words": ["apple tv", "appletv", "atv"]},
    "appletv_remote": {"domains": ["remote"], "words": ["apple tv", "appletv", "atv"]},
    "ps5_switch": {"domains": ["switch", "media_player"], "words": ["playstation", "ps5"]},
    "bluray_player": {"domains": ["media_player"], "words": ["blu-ray", "bluray", "blu ray", "ub820"]},
    "lg_screen_on": {"domains": ["input_button", "button"], "words": ["screen on"]},
    "lg_screen_off": {"domains": ["input_button", "button"], "words": ["screen off"]},
}


def _discovery_score(record, words):
    entity_id = str(record.get("entity_id") or "")
    attrs = record.get("attributes") or {}
    name = str(attrs.get("friendly_name") or entity_id).lower()
    state = str(record.get("state") or "")
    if state in {"unavailable", "unknown"}:
        return 0
    if name.endswith("+") or "music assistant" in name:
        return 0
    score = 0
    for index, word in enumerate(words):
        if word in name or word in entity_id.lower():
            score = max(score, 20 - index)
    return score


def _state_rank(state):
    return {"playing": 5, "paused": 4, "on": 3, "idle": 2, "standby": 1, "off": 1}.get(str(state or ""), 0)


def discover_role(role_key, states):
    rule = DISCOVERY.get(role_key) or {}
    domains = set(rule.get("domains") or [])
    words = rule.get("words") or []
    ranked = []
    for record in states or []:
        entity_id = str(record.get("entity_id") or "")
        domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
        if domains and domain not in domains:
            continue
        score = _discovery_score(record, words)
        if score <= 0:
            continue
        name = str((record.get("attributes") or {}).get("friendly_name") or entity_id)
        state = str(record.get("state") or "")
        activity_bonus = 3 if role_key == "living_room_select" and state in ACTIVITIES else 0
        ranked.append((score + activity_bonus, _state_rank(state), -len(name), entity_id))
    if not ranked:
        return ""
    ranked.sort(reverse=True)
    best = ranked[0]
    ties = [item for item in ranked if item[:3] == best[:3]]
    return best[3] if len(ties) == 1 else ""


def fill_missing_roles():
    layout = dict(_layout or default_layout())
    roles = dict(layout.get("roles") or {})
    missing = [key for key in DISCOVERY if not str(roles.get(key) or "").strip()]
    if not missing:
        return 0
    states = ha_states()
    filled = 0
    for key in missing:
        found = discover_role(key, states)
        if found:
            roles[key] = found
            filled += 1
    if not filled:
        return 0
    layout["roles"] = roles
    save_layout(layout)
    log(f"filled {filled} missing device choices")
    return filled


def load_layout():
    if LAYOUT.is_file():
        return apply_layout(read_json(LAYOUT, {}))
    layout = apply_layout(default_layout())
    LAYOUT.write_text(json.dumps(layout, indent=2) + "\n")
    try:
        os.chmod(LAYOUT, 0o600)
    except Exception:
        pass
    return layout


def save_layout(raw):
    layout = apply_layout(raw)
    LAYOUT.write_text(json.dumps(layout, indent=2) + "\n")
    try:
        os.chmod(LAYOUT, 0o600)
    except Exception:
        pass
    return layout


def public_layout():
    layout = _layout or default_layout()
    return {
        "sections": layout.get("sections") or [],
        "more": layout.get("more") or [],
    }


def setup_payload():
    layout = _layout or default_layout()
    return {
        "ok": True,
        "layout": layout,
        "roles": [{"key": spec["key"], "label": spec["label"], "group": spec["group"], "domains": spec["domains"]} for spec in ROLE_SPECS],
        "section_choices": SECTION_SPECS,
        "more_choices": [{"id": spec["id"], "label": spec["label"]} for spec in MORE_SPECS],
    }


def entity_catalog():
    items = []
    for record in ha_states():
        entity_id = _clean_text(record.get("entity_id"))
        if "." not in entity_id:
            continue
        domain = entity_id.split(".", 1)[0]
        name = _clean_text((record.get("attributes") or {}).get("friendly_name")) or entity_id
        items.append({"id": entity_id, "name": name, "domain": domain})
    items.sort(key=lambda item: (item["domain"], item["name"].lower(), item["id"]))
    return {"ok": True, "entities": items}


def volume_percent(value):
    try:
        level = float(value)
    except (TypeError, ValueError):
        return None
    if level <= 1:
        level *= 100
    level = max(0, min(100, level))
    rounded = round(level, 1)
    return int(rounded) if float(rounded).is_integer() else rounded


def artwork_for_player(entity_id):
    if not entity_id:
        return ""
    artwork_id = "ha-" + entity_id.replace(".", "-")
    cached = cache_ha_artwork(artwork_id, entity_id)
    if not cached or not artwork_ready(cached):
        return ""
    image, kind_path = artwork_paths(cached)
    digest = hashlib.sha256(image.read_bytes()).hexdigest()[:12]
    versioned = f"{cached}-{digest}"
    if not ARTWORK_ID.match(versioned):
        return cached
    versioned_image, _kind = artwork_paths(versioned)
    if not versioned_image or not versioned_image.is_file() or versioned_image.stat().st_mtime < image.stat().st_mtime:
        content_type = kind_path.read_text().strip() if kind_path and kind_path.is_file() else "image/jpeg"
        save_artwork(versioned, image.read_bytes(), content_type or "image/jpeg")
    return versioned


def version_artwork(artwork_id):
    if not artwork_id or not artwork_ready(artwork_id):
        return ""
    image, kind_path = artwork_paths(artwork_id)
    digest = hashlib.sha256(image.read_bytes()).hexdigest()[:12]
    versioned = f"{artwork_id}-{digest}"
    if not ARTWORK_ID.match(versioned):
        return artwork_id
    versioned_image, _kind = artwork_paths(versioned)
    if not versioned_image or not versioned_image.is_file() or versioned_image.stat().st_mtime < image.stat().st_mtime:
        content_type = kind_path.read_text().strip() if kind_path and kind_path.is_file() else "image/jpeg"
        save_artwork(versioned, image.read_bytes(), content_type or "image/jpeg")
    return versioned


def playstation_service_state():
    status, body = http_json("GET", "http://127.0.0.1:8456/state", timeout=2)
    return body if status == 200 and isinstance(body, dict) else {}


def cache_playstation_artwork():
    state = playstation_service_state()
    image_url = str(state.get("image_url") or "")
    parsed = urlparse(image_url)
    path = parsed.path or "/home_image"
    if not path.startswith("/"):
        path = "/home_image"
    query = ("?" + parsed.query) if parsed.query else ""
    status, payload, content_type = http_bytes("http://127.0.0.1:8456" + path + query, timeout=4)
    artwork_id = "ps5-now"
    if status == 200 and payload and (str(content_type).startswith("image/") or payload[:8] == b"\x89PNG\r\n\x1a\n" or payload[:2] == b"\xff\xd8"):
        save_artwork(artwork_id, payload, content_type if str(content_type).startswith("image/") else "image/png")
        return version_artwork(artwork_id)
    if artwork_ready(artwork_id):
        return version_artwork(artwork_id)
    return ""


def playstation_game(states):
    for item in states:
        entity_id = str(item.get("entity_id") or "")
        if not entity_id.startswith("sensor.") or "playstation" not in entity_id or "activity" not in entity_id:
            continue
        attrs = item.get("attributes") or {}
        game = str(attrs.get("activity") or item.get("state") or "").strip()
        if game and game.lower() not in {"none", "off", "standby", "unknown", "unavailable", "idle"}:
            return game, entity_id
    return "", ""


ACTIVITY_APP_WORDS = {
    "Netflix": ("netflix",),
    "Prime": ("prime video", "prime"),
    "Disney+": ("disney",),
    "DAZN": ("dazn",),
    "YouTube": ("youtube",),
    "YouTube TV": ("youtube tv", "youtubetv"),
    "BBC IPlayer": ("iplayer",),
    "BBC iPlayer": ("iplayer",),
    "Amazon Stick": ("amazon stick", "fire tv", "firetv"),
    "HEOS": ("heos",),
    "Apple TV": ("apple tv", "appletv"),
    "Apple AirPlay": ("airplay",),
}


def player_is_playing(record):
    return str((record or {}).get("state") or "") in {"playing", "paused"}


def player_has_picture(record):
    attrs = (record or {}).get("attributes") or {}
    return bool(attrs.get("entity_picture") or attrs.get("entity_picture_local"))


def activity_playing_record(activity, states):
    words = ACTIVITY_APP_WORDS.get(activity) or ()
    if not words:
        return None
    matches = []
    for item in states or []:
        entity_id = str(item.get("entity_id") or "")
        if not entity_id.startswith("media_player.") or not player_is_playing(item):
            continue
        attrs = item.get("attributes") or {}
        blob = " ".join([
            str(attrs.get("app_name") or ""),
            str(attrs.get("source") or ""),
            str(attrs.get("media_title") or ""),
            str(attrs.get("friendly_name") or ""),
        ]).lower()
        if any(word in blob for word in words):
            matches.append(item)
    for item in matches:
        if player_has_picture(item):
            return item
    return matches[0] if matches else None


def living_room_music(states):
    for item in states:
        entity_id = str(item.get("entity_id") or "")
        if not entity_id.startswith("media_player.") or str(item.get("state") or "") != "playing":
            continue
        attrs = item.get("attributes") or {}
        if str(attrs.get("media_content_type") or "") != "music":
            continue
        name = str(attrs.get("friendly_name") or "")
        if "living room" not in name.lower():
            continue
        title = str(attrs.get("media_title") or "").strip()
        if not title:
            continue
        artist = str(attrs.get("media_artist") or "").strip()
        return {"title": title, "detail": artist, "entity_id": entity_id}
    return None


def shown_activity_id(cache, alive):
    if alive:
        for item in cache.get("activities") or []:
            if str(item.get("state") or "").upper() in ("ON", "RUNNING"):
                return item.get("entity_id") or ""
    name = shown_activity(cache, alive)
    match = find_activity(cache, name) if name else None
    return (match or {}).get("entity_id") or ""


def apple_tv_app_matches(activity, app_name):
    blob = str(app_name or "").strip().lower()
    if not blob:
        return False
    words = ACTIVITY_APP_WORDS.get(activity) or ()
    if activity == "Prime":
        words = ("prime video", "prime")
    return any(word in blob for word in words)


def activity_plays_on_apple_tv(activity_id):
    if not activity_id:
        return False
    cache = read_json(CACHE, {})
    apple = find_activity(cache, "Apple TV") or {}
    apple_media = remote_activity_media_entity(apple.get("entity_id") or "")
    current_media = remote_activity_media_entity(activity_id)
    return bool(apple_media and current_media and apple_media == current_media)


def apple_tv_playing_payload(activity):
    apple = ha_record(APPLETV_PLAYER) or {}
    attrs = apple.get("attributes") or {}
    if str(apple.get("state") or "") not in {"playing", "paused"}:
        return None
    app_name = str(attrs.get("app_name") or attrs.get("source") or "").strip()
    if activity not in ("Apple TV", "Apple AirPlay") and not apple_tv_app_matches(activity, app_name):
        return None
    title = str(attrs.get("media_title") or attrs.get("media_series_title") or "").strip()
    detail = str(attrs.get("media_artist") or attrs.get("media_series_title") or app_name or "").strip()
    artwork = artwork_for_player(APPLETV_PLAYER) if player_has_picture(apple) else ""
    if not title and not artwork:
        return None
    return {
        "title": title or str(activity or ""),
        "detail": detail if detail != title else "",
        "artwork": artwork,
    }


_DIRECT_ART = {}


def cache_direct_artwork(direct):
    artwork_id = "direct-" + str(direct.get("source") or "media")
    payload = direct.get("artwork_bytes") or b""
    content_type = str(direct.get("artwork_type") or "")
    url = str(direct.get("artwork_url") or "")
    cache_key = url or (hashlib.sha256(payload).hexdigest() if payload else "")
    cached = _DIRECT_ART.get(cache_key) if cache_key else ""
    if cached and artwork_ready(cached):
        return cached
    if not payload and url:
        status, body, fetched_type = http_bytes(url, timeout=6)
        if status == 200 and body:
            payload = body
            content_type = fetched_type or content_type
    if not payload:
        return ""
    if not content_type.startswith("image/"):
        if payload[:8] == bytes.fromhex("89504e470d0a1a0a"):
            content_type = "image/png"
        elif payload[:2] == bytes.fromhex("ffd8"):
            content_type = "image/jpeg"
        else:
            return ""
    finger = hashlib.sha256(payload).hexdigest()[:16]
    artwork_id = f"{artwork_id}-{finger}"
    if not artwork_ready(artwork_id):
        save_artwork(artwork_id, payload, content_type)
    ready = artwork_id if artwork_ready(artwork_id) else ""
    if ready and cache_key:
        _DIRECT_ART[cache_key] = ready
    return ready


def direct_choice_artwork(activity, choice=""):
    if not activity or activity == "Power Off":
        return ""
    return cache_direct_artwork(direct_now.read_activity(activity, choice))


def now_playing_payload(activity, activity_id=""):
    room_on = bool(activity and activity != "Power Off")
    denon_direct = direct_now.denon_now() or {}
    volume = denon_direct.get("volume")
    muted = bool(denon_direct.get("muted"))
    if volume is None:
        denon = ha_record(DENON_PLAYER) or {}
        denon_attrs = denon.get("attributes") or {}
        volume = volume_percent(denon_attrs.get("volume_level"))
        muted = bool(denon_attrs.get("is_volume_muted"))
    volume_label = ""
    if volume is not None and muted:
        volume_label = f"Volume {volume:g}%, muted"
    elif muted:
        volume_label = "Muted"
    elif volume is not None:
        volume_label = f"Volume {volume:g}%"
    if room_on:
        try:
            direct = direct_now.read_activity(activity) or {}
        except Exception:
            direct = {}
        if direct.get("ok") or direct.get("title") or direct.get("artwork_url") or direct.get("artwork_bytes"):
            title = str(direct.get("title") or "").strip() or str(activity or "")
            detail = str(direct.get("detail") or "").strip()
            media_state = str(direct.get("state") or "")
            position = direct.get("position")
            duration = direct.get("duration")
            source = str(direct.get("source") or "")
            if source == "sky" and direct.get("title"):
                kind = "sky"
            elif source == "ps5" and direct.get("title"):
                kind = "game"
            elif source == "heos" and direct.get("title"):
                kind = "music"
            else:
                kind = "activity"
            artwork = cache_direct_artwork(direct) or activity_icon_artwork(activity)
            can_seek = False
            if source != "sky":
                player = activity_player(activity)
                if player:
                    seek_info = ha_seek_info(player)
                    can_seek = bool(seek_info.get("seek"))
                    if duration is None and seek_info.get("duration"):
                        seek_info = live_seek_position(seek_info, activity_id or activity)
                        position = seek_info.get("position")
                        duration = seek_info.get("duration")
                        media_state = media_state or seek_info.get("state") or ""
            return {
                "room_on": room_on,
                "kind": kind,
                "title": title,
                "detail": detail if detail != title else "",
                "volume": volume,
                "muted": muted,
                "volume_label": volume_label,
                "artwork": artwork,
                "seek": can_seek,
                "position": position,
                "duration": duration,
                "media_state": media_state,
            }
    denon = ha_record(DENON_PLAYER) or {}
    denon_attrs = denon.get("attributes") or {}
    volume_label = ""
    if volume is not None and muted:
        volume_label = f"Volume {volume:g}%, muted"
    elif muted:
        volume_label = "Muted"
    elif volume is not None:
        volume_label = f"Volume {volume:g}%"
    title = ""
    detail = ""
    kind = "off"
    artwork = ""
    states = ha_states() if room_on else []
    if room_on and activity == "PlayStation 5":
        game, _game_entity = playstation_game(states)
        service = playstation_service_state()
        app_name = str(service.get("app") or "").strip()
        playing = game or app_name
        if playing and playing.lower() not in {"none", "off", "standby", "unknown", "unavailable", "idle"}:
            kind = "game"
            title = playing
            detail = "PlayStation 5"
            artwork = cache_playstation_artwork()
        else:
            kind = "activity"
            title = "PlayStation 5"
            artwork = activity_icon_artwork(activity)
    elif room_on and activity == "Sky Q":
        sky = ha_record(SKY_PLAYER) or {}
        sky_attrs = sky.get("attributes") or {}
        channel = str(sky_attrs.get("media_channel") or sky_attrs.get("source") or "").strip()
        programme = str(sky_attrs.get("media_series_title") or "").strip()
        media_title = str(sky_attrs.get("media_title") or "").strip()
        playing = str(sky.get("state") or "") in {"playing", "paused"} and bool(channel or programme or media_title)
        if programme and programme != channel:
            detail = programme
        elif media_title and media_title != channel:
            detail = media_title
        if playing:
            kind = "sky"
            title = channel or detail or "Sky Q"
            artwork = artwork_for_player(SKY_PLAYER)
        else:
            kind = "activity"
            title = "Sky Q"
            detail = ""
            artwork = activity_icon_artwork(activity)
    elif room_on and activity in ("Apple TV", "Apple AirPlay"):
        apple = ha_record(APPLETV_PLAYER) or {}
        apple_attrs = apple.get("attributes") or {}
        playing = str(apple.get("state") or "") in {"playing", "paused"}
        title = str(apple_attrs.get("media_title") or apple_attrs.get("app_name") or "").strip()
        detail = str(apple_attrs.get("media_artist") or apple_attrs.get("app_name") or "").strip()
        if playing and (title or player_has_picture(apple)):
            kind = "activity"
            if not title:
                title = str(activity or "")
            artwork = artwork_for_player(APPLETV_PLAYER)
        else:
            kind = "activity"
            title = str(activity or "")
            detail = ""
            artwork = activity_icon_artwork(activity)
    elif room_on and activity == "Blu Ray":
        player = ha_record(BLURAY_PLAYER) or {}
        attrs = player.get("attributes") or {}
        media_title = str(attrs.get("media_title") or "").strip()
        playing = str(player.get("state") or "") in {"playing", "paused"} and bool(media_title or player_has_picture(player))
        if playing:
            kind = "activity"
            title = media_title or "Blu Ray"
            artwork = artwork_for_player(BLURAY_PLAYER)
        else:
            kind = "activity"
            title = "Blu Ray"
            artwork = activity_icon_artwork(activity)
    elif room_on and activity in ("HEOS", "Apple AirPlay"):
        music = living_room_music(states)
        if music:
            kind = "music"
            title = music["title"]
            detail = music["detail"]
            artwork = artwork_for_player(music["entity_id"])
        else:
            kind = "activity"
            title = str(activity or "")
            artwork = activity_icon_artwork(activity)
    elif room_on:
        apple_playing = None
        if activity_id and activity_plays_on_apple_tv(activity_id):
            apple_playing = apple_tv_playing_payload(activity)
        if apple_playing:
            kind = "activity"
            title = apple_playing.get("title") or str(activity or "")
            detail = apple_playing.get("detail") or ""
            artwork = apple_playing.get("artwork") or activity_icon_artwork(activity)
        else:
            record = activity_playing_record(activity, states)
            attrs = (record or {}).get("attributes") or {}
            media_title = str(attrs.get("media_title") or "").strip()
            if record and (media_title or player_has_picture(record)):
                title = media_title or str(attrs.get("app_name") or activity or "").strip()
                detail = str(attrs.get("media_artist") or attrs.get("app_name") or activity or "").strip()
                kind = "activity"
                artwork = artwork_for_player(record.get("entity_id")) if player_has_picture(record) else activity_icon_artwork(activity)
            else:
                kind = "activity"
                title = str(activity or "")
                artwork = activity_icon_artwork(activity)
    if not artwork and room_on:
        artwork = activity_icon_artwork(activity)
    seek = {"seek": False, "position": None, "duration": None, "state": ""}
    if room_on:
        player = activity_player(activity)
        if player:
            seek = ha_seek_info(player)
            seek.pop("player", None)
            seek = live_seek_position(seek, activity_id or activity)
        else:
            match_id = activity_id
            if not match_id:
                match = find_activity(read_json(CACHE, {}), activity) if activity else None
                match_id = (match or {}).get("entity_id") or ""
            seek = seek_payload(activity, match_id)
    return {
        "room_on": room_on,
        "kind": kind,
        "title": title,
        "detail": detail if detail != title else "",
        "volume": volume,
        "muted": muted,
        "volume_label": volume_label,
        "artwork": artwork,
        "seek": bool(seek.get("seek")),
        "position": seek.get("position"),
        "duration": seek.get("duration"),
        "media_state": seek.get("state") or "",
    }


def _seconds(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number < 0:
        return None
    return number


def activity_name_for_id(entity_id):
    cache = read_json(CACHE, {})
    for item in cache.get("activities") or []:
        if item.get("entity_id") == entity_id or item.get("name") == entity_id:
            return item.get("name") or ""
    return ""


def ha_seek_info(entity_id):
    record = ha_record(entity_id) if entity_id else None
    if not record:
        return {"seek": False, "position": None, "duration": None, "state": ""}
    attrs = record.get("attributes") or {}
    try:
        features = int(attrs.get("supported_features") or 0)
    except (TypeError, ValueError):
        features = 0
    position = _seconds(attrs.get("media_position"))
    duration = _seconds(attrs.get("media_duration"))
    can_seek = bool(features & MEDIA_SEEK) and position is not None and duration is not None and duration > 0
    return {
        "seek": can_seek,
        "position": position,
        "duration": duration,
        "state": str(record.get("state") or ""),
        "player": entity_id,
    }


def remote_activity_media_entity(activity_id):
    if not activity_id or not REMOTE:
        return ""
    for button in ("PLAY", "PREV", "NEXT", "STOP", "PAUSE"):
        status, mapping = http_json(
            "GET",
            f"http://{REMOTE}/api/activities/{quote(activity_id, safe='')}/buttons/{quote(button, safe='')}",
            headers=remote_headers(),
        )
        entity_id = ((mapping or {}).get("short_press") or {}).get("entity_id") or ""
        if status == 200 and entity_id:
            return entity_id
    return ""


def remote_seek_info(entity_id):
    if not entity_id or not REMOTE:
        return {"seek": False, "position": None, "duration": None, "state": ""}
    status, record = http_json(
        "GET",
        f"http://{REMOTE}/api/entities/{quote(entity_id, safe='')}",
        headers=remote_headers(),
    )
    if status != 200 or not isinstance(record, dict):
        return {"seek": False, "position": None, "duration": None, "state": ""}
    features = record.get("features") or []
    attrs = record.get("attributes") or {}
    position = _seconds(attrs.get("media_position"))
    duration = _seconds(attrs.get("media_duration"))
    can_seek = "seek" in features and position is not None and duration is not None and duration > 0
    return {
        "seek": can_seek,
        "position": position,
        "duration": duration,
        "state": str(attrs.get("state") or ""),
        "remote_entity": entity_id,
    }


def seek_payload(activity_name, activity_id=""):
    player = activity_player(activity_name)
    info = ha_seek_info(player) if player else {"seek": False, "position": None, "duration": None, "state": ""}
    alive, _version = remote_alive()
    remote_entity = remote_activity_media_entity(activity_id) if alive and activity_id else ""
    remote = remote_seek_info(remote_entity) if remote_entity else None
    if remote and remote.get("seek"):
        if not info.get("seek"):
            info = remote
        else:
            if info.get("position") is None:
                info["position"] = remote.get("position")
            if not info.get("duration"):
                info["duration"] = remote.get("duration")
            info["remote_entity"] = remote_entity
    elif remote_entity:
        info["remote_entity"] = remote_entity
    info["seek"] = bool(info.get("seek"))
    info.pop("player", None)
    info.pop("remote_entity", None)
    return live_seek_position(info, activity_id or activity_name)


_seek_clock = {}
_seek_clock_lock = threading.Lock()


def live_seek_position(info, key):
    """Advance a stale playback position while the media is playing.

    Players often report media_position only every few seconds. The slider needs
    a time that keeps moving between those reports.
    """
    if not isinstance(info, dict) or info.get("position") is None:
        return info
    raw = _seconds(info.get("position"))
    if raw is None:
        return info
    state = str(info.get("state") or "").upper()
    playing = state in {"PLAYING", "PLAY"}
    now = time.monotonic()
    clock_key = str(key or "current")
    with _seek_clock_lock:
        previous = _seek_clock.get(clock_key)
        if previous is None or previous.get("raw") != raw or previous.get("state") != state:
            _seek_clock[clock_key] = {"raw": raw, "seen": now, "state": state}
            live = raw
        elif playing:
            live = raw + max(0.0, now - float(previous.get("seen") or now))
        else:
            live = raw
    duration = _seconds(info.get("duration"))
    if duration is not None:
        live = min(live, duration)
    updated = dict(info)
    updated["position"] = live
    return updated


def send_seek(position, activity_id="", activity_name=""):
    target = _seconds(position)
    if target is None:
        return {"ok": False, "error": "Seek position must be a number of seconds."}
    cache = read_json(CACHE, {})
    alive, _version = remote_alive()
    if activity_id:
        activity_id = resolve_activity_id(activity_id)
        activity_name = activity_name or activity_name_for_id(activity_id)
    if not activity_name:
        activity_name = shown_activity(cache, alive) or ""
    if activity_name and not activity_id:
        match = find_activity(cache, activity_name)
        activity_id = (match or {}).get("entity_id") or ""
    info = seek_payload(activity_name, activity_id)
    if not info.get("seek"):
        return {"ok": False, "error": "This activity cannot seek."}
    duration = info.get("duration")
    if duration is not None and target > duration:
        target = duration
    if alive and activity_id:
        remote_entity = remote_activity_media_entity(activity_id)
        if remote_entity:
            for cmd_id in ("media_player.seek", "seek"):
                send_status, _body = http_json(
                    "PUT",
                    f"http://{REMOTE}/api/entities/{quote(remote_entity, safe='')}/command",
                    {"cmd_id": cmd_id, "params": {"media_position": target}},
                    headers=remote_headers(),
                    timeout=8,
                )
                if send_status in (200, 204):
                    return {"ok": True, "position": target}
    player = activity_player(activity_name)
    if not player:
        choice, base_name = activity_choice_for(activity_id, activity_name)
        if asleep_device(base_name, choice) == "appletv":
            player = APPLETV_PLAYER
        elif asleep_device(base_name, choice) == "sky":
            player = SKY_PLAYER
    if player and ha_service("media_player", "media_seek", player, {"seek_position": target}):
        return {"ok": True, "position": target}
    return {"ok": False, "error": "Seek failed."}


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
    source = cache.get("activities") or [{"name": name, "entity_id": ""} for name in ACTIVITIES]
    for item in source:
        name = item.get("name") or ""
        seen[name] = seen.get(name, 0) + 1
        label = name if seen[name] == 1 else f"{name} {seen[name]}"
        items.append({
            "name": label,
            "label": label,
            "entity_id": item.get("entity_id") or "",
            "icon": item.get("icon") or "",
            "artwork": activity_artwork(name, item.get("icon") or ""),
        })
    items.sort(key=lambda item: 0 if item.get("name") == "Sky Q" else 1)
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


def start_steps_for(name, choice=""):
    if not FALLBACK_START:
        load_fallback_start()
    for key in (choice, name):
        if key and key in FALLBACK_START:
            return FALLBACK_START.get(key) or []
    label = str(choice or name or "")
    if label.endswith(" 2") and label[:-2] in FALLBACK_START:
        return FALLBACK_START.get(label[:-2]) or []
    return []


def run_saved_start(name, choice=""):
    steps = start_steps_for(name, choice)
    results = []
    for step in steps:
        if not isinstance(step, (list, tuple)) or len(step) < 2:
            results.append(False)
            continue
        service, entity = step[0], step[1]
        extra = step[2] if len(step) > 2 and isinstance(step[2], dict) else {}
        domain, action = str(service).split(".", 1)
        results.append(ha_service(domain, action, entity, extra))
    blocked = []
    if name == "Blu Ray":
        blocked.append("Blu Ray power needs the handset blaster or a dock. This fallback does not send player power.")
    if name == "PlayStation 5":
        blocked.append("PlayStation start uses the saved steps. This page does not turn the PlayStation off.")
    if name == "Amazon Stick":
        blocked.append("Amazon Stick is off. The saved start steps can set the television and receiver. Stick buttons still cannot be sent while the stick is off.")
    return {
        "ok": any(results) if results else False,
        "path": "saved-start",
        "steps_ok": sum(1 for item in results if item),
        "blocked": blocked,
        "error": None if results else "The saved start steps for that activity are not loaded.",
    }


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
    choice, base_name = activity_choice_for(entity_id, name)
    write_json(STATE, {"activity": choice or name, "sync": "waiting", "saved": time.time()})
    return run_saved_start(base_name or name, choice)


def command_turns_playstation_off(entity_id, cmd_id, params):
    entity = str(entity_id or "").lower()
    command = str(cmd_id or "")
    param_command = str((params or {}).get("command") or "")
    if "ps5" not in entity and "playstation" not in entity:
        return False
    return command in OFF_COMMANDS or param_command in OFF_COMMANDS or command.endswith(".off")


def forget_denon_volume():
    forget = getattr(direct_now, "forget_cache", None)
    if forget:
        forget("denon")


def show_volume_after_command(button, before):
    note = getattr(direct_now, "note_volume_command", None)
    if note:
        note(button, before)
        return
    forget_denon_volume()


def current_denon_volume():
    snapshot = getattr(direct_now, "denon_snapshot", None)
    if snapshot:
        return snapshot()
    return direct_now.denon_now()


def denon_volume(button):
    if button not in ("VOLUME_UP", "VOLUME_DOWN", "MUTE"):
        return {"ok": False, "error": "Unknown volume command"}
    before = current_denon_volume()
    ok = bool(direct_now.send_denon_button(button))
    if ok:
        show_volume_after_command(button, before)
        return {"ok": True, "path": "denon"}
    if button == "VOLUME_UP":
        return {"ok": ha_service("media_player", "volume_up", DENON_PLAYER), "path": "denon"}
    if button == "VOLUME_DOWN":
        return {"ok": ha_service("media_player", "volume_down", DENON_PLAYER), "path": "denon"}
    muted = False
    status, raw = http_json("GET", f"{_secrets['ha_url']}/api/states/{DENON_PLAYER}", headers=ha_headers())
    if status == 200 and isinstance(raw, dict):
        muted = bool((raw.get("attributes") or {}).get("is_volume_muted"))
    return {"ok": ha_service("media_player", "volume_mute", DENON_PLAYER, {"is_volume_muted": not muted}), "path": "denon"}


def send_remote_button(button, press="short_press"):
    alive, _version = remote_alive()
    if not alive:
        if button in ("VOLUME_UP", "VOLUME_DOWN", "MUTE"):
            return denon_volume(button)
        if button == "POWER":
            return send_saved_power_off()
        label = BUTTON_LABELS.get(button)
        if not label:
            return {"ok": False, "error": "That button needs the remote awake."}
        cache = read_json(CACHE, {})
        name = shown_activity(cache, False) or current_activity(cache) or ""
        activity = find_activity(cache, name) if name else None
        return send_asleep_label((activity or {}).get("entity_id") or "", name, label, "button:" + button)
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
# The installed app only draws these four labels in its playback row.
# Other mapped media labels stay visible by leaving the playback group.
APP_PLAYBACK_ROW = {"Record", "Rewind", "Play/Pause", "Fast Forward"}
MEDIA_LABELS = APP_PLAYBACK_ROW | {"Previous", "Next", "Stop", "Play", "Pause", "Eject"}
MEDIA_SEEK = 2


def playback_group(label):
    return "playback" if label in APP_PLAYBACK_ROW else ""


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


def sky_channel_map():
    data = read_json(DATA / "sky-channel-map.json", {})
    return data if isinstance(data, dict) else {}


def sky_channel_entry(channel="", command=""):
    mapping = sky_channel_map()
    for key in (channel, command):
        item = mapping.get(str(key or "").strip())
        if isinstance(item, dict):
            return item
    wanted = str(channel or "").strip().lower()
    if wanted:
        for key, item in mapping.items():
            if str(key).strip().lower() == wanted and isinstance(item, dict) and item.get("icon"):
                return item
    return {}


def sky_channel_artwork(channel):
    icon = str(sky_channel_entry(channel=channel).get("icon") or "")
    if not icon:
        return ""
    artwork_id = cache_remote_icon(icon)
    return artwork_id if artwork_id and artwork_ready(artwork_id) else ""


LONG_PRESS_LABELS = {
    "APP_SWITCHER": "App Switcher",
    "SWIPE_UP": "Swipe Up",
    "SWIPE_DOWN": "Swipe Down",
    "SWIPE_LEFT": "Swipe Left",
    "SWIPE_RIGHT": "Swipe Right",
    "AUDYSSEY_LFC": "Audyssey On",
    "AUDYSSEY_LFC_OFF": "Audyssey Off",
    "AUDYSSEY_LFC_TOGGLE": "Audyssey",
    "PS": "PS",
    "BACK": "Back",
    "I": "Info",
    "DISPLAY": "Display",
    "MENU_POP_UP": "Popup",
    "help": "Help",
    "media_player.info": "Info",
}


def long_press_label(button, command, short_label):
    cmd = str((command or {}).get("cmd_id") or "")
    param = str(((command or {}).get("params") or {}).get("command") or "")
    for key in (cmd, param):
        if key in LONG_PRESS_LABELS:
            return LONG_PRESS_LABELS[key]
    play = playback_label(button, command)
    if play and play != short_label and play != BUTTON_LABELS.get(button, button):
        return play
    if is_playback_command(command):
        return play
    base = short_label or BUTTON_LABELS.get(button, button)
    return (base + " hold") if base else ""


def command_label(item):
    text = item.get("text")
    if isinstance(text, dict):
        text = text.get("en") or text.get("en_US") or next(iter(text.values()), "")
    if text:
        return str(text)
    command = item.get("command") or {}
    params = command.get("params") or {}
    source = str(params.get("source") or params.get("channel") or "").strip()
    if source:
        return source
    cmd = params.get("command") or command.get("cmd_id") or ""
    mapped = str(sky_channel_entry(command=cmd).get("name") or "")
    if mapped:
        return mapped
    names = {"red": "Red", "green": "Green", "yellow": "Yellow", "blue": "Blue"}
    if str(cmd).lower() in names:
        return names[str(cmd).lower()]
    if str(cmd).isdigit():
        return str(cmd)
    known = {
        "media_player.play_pause": "Play/Pause",
        "media_player.previous": "Previous",
        "media_player.next": "Next",
        "media_player.play": "Play",
        "media_player.pause": "Pause",
        "media_player.stop": "Stop",
        "media_player.fast_forward": "Fast Forward",
        "media_player.rewind": "Rewind",
    }
    if str(cmd) in known:
        return known[str(cmd)]
    icon = str(item.get("icon") or "")
    mapped_icon = str(sky_channel_entry(channel=icon).get("name") or "")
    if mapped_icon:
        return mapped_icon
    if icon.startswith("uc:") and icon[3:].isdigit():
        return icon[3:]
    if icon == "uc:map-pin":
        return "Pin"
    if cmd:
        return "Shortcut"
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
            return attach_seek(entity_id, cached)
        return {"ok": False, "error": "Activity controls did not load."}
    payload = fetch_activity_controls(entity_id)
    if payload.get("ok"):
        store_activity_controls(entity_id, payload)
        return payload
    cached = cached_activity_controls(entity_id)
    if cached:
        return attach_seek(entity_id, cached)
    return payload


def attach_seek(entity_id, payload):
    name = activity_name_for_id(entity_id)
    seek = seek_payload(name, entity_id)
    updated = dict(payload)
    updated["seek"] = bool(seek.get("seek"))
    updated["position"] = seek.get("position")
    updated["duration"] = seek.get("duration")
    updated["media_state"] = seek.get("state") or ""
    return updated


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
                if str(short.get("cmd_id") or "") == "PS" or str(((short.get("params") or {}).get("command") or "")) == "PS":
                    label = "PS"
                buttons.append({
                    "id": "button:" + button,
                    "label": label,
                    "repeat": button in REPEAT_BUTTONS,
                    "group": playback_group(label) if button in PLAYBACK_BUTTONS else "",
                })
            long = item.get("long_press") or {}
            long_cmd = str(long.get("cmd_id") or "")
            if long_cmd and long_cmd not in SKIP_COMMANDS and long_cmd not in ("TURN_SCREEN_OFF", "TURN_SCREEN_ON"):
                short_label = ""
                if short.get("cmd_id"):
                    short_label = playback_label(button, short) if button in PLAYBACK_BUTTONS else BUTTON_LABELS.get(button, button)
                    if str(short.get("cmd_id") or "") == "PS":
                        short_label = "PS"
                long_label = long_press_label(button, long, short_label)
                same_command = short.get("cmd_id") == long.get("cmd_id") and (short.get("params") or {}) == (long.get("params") or {})
                if long_label and long_label != short_label and not same_command and not command_turns_playstation_off(long.get("entity_id"), long_cmd, long.get("params")):
                    if any(existing.get("label") == long_label for existing in buttons):
                        long_label = long_label + " hold"
                    buttons.append({
                        "id": "button:" + button + ":long",
                        "label": long_label,
                        "repeat": False,
                        "group": playback_group(long_label) if is_playback_command(long) else "",
                    })
    seen_labels = set()
    for item in buttons:
        label = item.get("label") or ""
        if label in seen_labels:
            item["label"] = label + " hold"
        seen_labels.add(item.get("label") or "")
    pages = []
    ustatus, ui = http_json("GET", f"http://{REMOTE}/api/activities/{quote(entity_id, safe='')}/ui", headers=remote_headers())
    if ustatus == 200 and isinstance(ui, dict):
        for page in ui.get("pages") or []:
            pname = page.get("name")
            if isinstance(pname, dict):
                pname = pname.get("en") or pname.get("en_US") or next(iter(pname.values()), "")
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
                kind = str(item.get("type") or "text")
                item_id = f"page:{page.get('page_id')}:{index}"
                if kind == "media_player":
                    items.append({
                        "id": item_id,
                        "label": "Now playing",
                        "repeat": False,
                        "kind": "media",
                        "icon": "",
                        "artwork": "",
                    })
                    continue
                if kind == "sensor":
                    label = command_label(item) or "Sensor"
                    items.append({
                        "id": item_id,
                        "label": label,
                        "repeat": False,
                        "kind": "sensor",
                        "icon": icon,
                        "artwork": "",
                    })
                    continue
                if kind == "icon" and not cmd and icon:
                    cache_remote_icon(icon)
                    items.append({
                        "id": item_id,
                        "label": "Activity",
                        "repeat": False,
                        "kind": "image",
                        "icon": icon,
                        "artwork": icon_artwork_id(icon) if artwork_ready(icon_artwork_id(icon)) else "",
                    })
                    continue
                if not cmd or cmd in SKIP_COMMANDS or "power-off" in icon:
                    continue
                label = command_label(item)
                if not label or label.lower() in ("off", "power off", "power", "screen on", "screen off"):
                    continue
                if command_turns_playstation_off(command.get("entity_id"), cmd, command.get("params")):
                    continue
                if icon:
                    cache_remote_icon(icon)
                items.append({
                    "id": item_id,
                    "label": label,
                    "repeat": False,
                    "kind": "button",
                    "icon": icon,
                    "artwork": icon_artwork_id(icon) if artwork_ready(icon_artwork_id(icon)) else "",
                })
            if items:
                page_name = str(pname or "Controls")
                if any(existing.get("name") == page_name for existing in pages):
                    suffix = 2
                    candidate = f"{page_name} {suffix}"
                    while any(existing.get("name") == candidate for existing in pages):
                        suffix += 1
                        candidate = f"{page_name} {suffix}"
                    page_name = candidate
                pages.append({"name": page_name, "items": items})
    stop = None
    if status == 200 and isinstance(mapping, list):
        stop = next((item for item in mapping if item.get("button") == "STOP"), None)
    screen = True
    volume = False
    if status == 200 and isinstance(mapping, list):
        volume = any(item.get("button") in ("VOLUME_UP", "VOLUME_DOWN") and (item.get("short_press") or {}).get("cmd_id") for item in mapping)
    name = activity_name_for_id(entity_id)
    seek = seek_payload(name, entity_id)
    return {
        "ok": True,
        "buttons": buttons,
        "pages": pages,
        "volume": volume,
        "screen": screen,
        "seek": bool(seek.get("seek")),
        "position": seek.get("position"),
        "duration": seek.get("duration"),
        "media_state": seek.get("state") or "",
    }


def activity_choice_for(entity_id, name=""):
    cache = read_json(CACHE, {})
    seen = {}
    for item in cache.get("activities") or []:
        item_name = item.get("name") or ""
        seen[item_name] = seen.get(item_name, 0) + 1
        label = item_name if seen[item_name] == 1 else f"{item_name} {seen[item_name]}"
        if entity_id and item.get("entity_id") == entity_id:
            return label, item_name
        if not entity_id and name and item_name == name:
            return label, item_name
    return name or "", name or ""


def asleep_device(name, choice=""):
    label = choice or name or ""
    if name == "PlayStation 5":
        return "playstation"
    if name == "Blu Ray":
        return "bluray"
    if name in ("Apple TV", "YouTube", "BBC iPlayer") or label.endswith(" 2"):
        return "appletv"
    if name in ("Sky Q", "Apple AirPlay", "HEOS", "Netflix", "Prime", "BBC IPlayer", "DAZN", "Disney+", "YouTube TV"):
        return "sky"
    return ""


def normalize_label(label):
    return str(label or "").strip().replace("−", "-").replace("–", "-").lower()


def cached_control_label(entity_id, control_id):
    cached = cached_activity_controls(entity_id) or {}
    for item in cached.get("buttons") or []:
        if item.get("id") == control_id:
            return item.get("label") or ""
    for page in cached.get("pages") or []:
        for item in page.get("items") or []:
            if item.get("id") == control_id:
                return item.get("label") or ""
    if str(control_id).startswith("button:"):
        button = control_id.split(":", 1)[1]
        if button.endswith(":long"):
            button = button[:-5]
        return BUTTON_LABELS.get(button) or ""
    return ""


def cached_page_name(entity_id, control_id):
    if not str(control_id).startswith("page:"):
        return ""
    cached = cached_activity_controls(entity_id) or {}
    for page in cached.get("pages") or []:
        for item in page.get("items") or []:
            if item.get("id") == control_id:
                return page.get("name") or ""
    return ""


SKY_LABELS = {
    "back": "backup",
    "home": "home",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "ok": "select",
    "menu": "sky",
    "info": "i",
    "play": "play",
    "pause": "pause",
    "play/pause": "play_pause",
    "rewind": "rewind",
    "fast forward": "fastforward",
    "stop": "stop",
    "record": "record",
    "channel +": "channelup",
    "channel -": "channeldown",
}
SKY_COMMANDS = {
    "up", "down", "left", "right", "select", "backup", "home", "sky", "i",
    "play", "pause", "rewind", "fastforward", "stop", "record",
    "channelup", "channeldown", "red", "green", "yellow", "blue",
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "search", "help",
}
PS5_CONTROL = "http://127.0.0.1:8456"
SKY_VOICE_ACTIVITIES = {"Sky Q", "Apple AirPlay", "HEOS"}
APPLE_LABELS = {
    "back": "menu",
    "home": "home",
    "menu": "menu",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "ok": "select",
    "play": "play",
    "pause": "pause",
    "play/pause": "play_pause",
    "previous": "previous",
    "next": "next",
    "rewind": "skip_backward",
    "fast forward": "skip_forward",
}
APPLE_COMMANDS = {
    "up", "down", "left", "right", "select", "menu", "home",
    "play", "pause", "play_pause", "next", "previous",
    "skip_forward", "skip_backward", "top_menu",
    "channel_up", "channel_down",
}
PS5_LABELS = {
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "ok": "CROSS",
    "back": "CIRCLE",
    "home": "PS",
    "record": "PS",
    "ps": "PS",
    "ps hold": "PS",
    "menu": "OPTIONS",
    "cross": "CROSS",
    "circle": "CIRCLE",
    "square": "SQUARE",
    "triangle": "TRIANGLE",
    "l1": "L1",
    "r1": "R1",
    "share": "SHARE",
}
BLURAY_IR = {
    "back": "RETURN",
    "home": "MENU_HOME",
    "up": "CURSOR_UP",
    "down": "CURSOR_DOWN",
    "left": "CURSOR_LEFT",
    "right": "CURSOR_RIGHT",
    "ok": "CURSOR_ENTER",
    "play": "PLAY",
    "pause": "PAUSE",
    "stop": "STOP",
    "previous": "PREVIOUS",
    "prev": "PREVIOUS",
    "rewind": "REVERSE",
    "rew": "REVERSE",
    "fast forward": "FORWARD",
    "ff": "FORWARD",
    "eject": "EJECT",
    "menu": "MENU_DISC",
    "disc": "MENU_DISC",
    "popup": "MENU_POP_UP",
    "info": "INFO",
    "display": "DISPLAY",
    "netflix": "NETFLIX",
    "audio": "LANGUAGE",
    "sub": "SUBTITLE",
    "on": "POWER_ON",
}


def send_sky_command(command):
    if command not in SKY_COMMANDS:
        return {"ok": False, "error": "Sky command not allowed"}
    if direct_control.sky_press(command):
        return {"ok": True, "path": "sky-box"}
    return {"ok": False, "error": "The Sky Q box did not take that command.", "path": "sky-box"}


def send_apple_command(command):
    if command not in APPLE_COMMANDS:
        return {"ok": False, "error": "Apple TV command not allowed"}
    if not APPLETV_REMOTE:
        return {"ok": False, "error": "Apple TV is not configured for Home Assistant fallback."}
    return {"ok": ha_service("remote", "send_command", APPLETV_REMOTE, {"command": command}), "path": "appletv"}


def send_apple_app_switcher():
    if not APPLETV_REMOTE:
        return {"ok": False, "error": "Apple TV is not configured for Home Assistant fallback."}
    ok = ha_service(
        "remote",
        "send_command",
        APPLETV_REMOTE,
        {"command": "home", "num_repeats": 2, "delay_secs": 0.2},
    )
    return {"ok": ok, "path": "appletv"}


def send_playstation_button(button, press="short_press"):
    action = "press" if press in ("LONG", "long_press") else "tap"
    status, body = http_json(
        "POST",
        PS5_CONTROL + "/button",
        {"button": button, "action": action},
        timeout=16,
    )
    ok = status == 200 and isinstance(body, dict) and body.get("ok") is True
    if ok and action == "press":
        try:
            if button == "PS":
                time.sleep(1.0)
        finally:
            http_json("POST", PS5_CONTROL + "/button", {"button": button, "action": "release"}, timeout=8)
    if ok:
        return {"ok": True, "path": "playstation"}
    return {"ok": False, "error": "PlayStation control did not take that button.", "path": "playstation"}


def heos_player():
    for item in ha_states() or []:
        entity_id = str(item.get("entity_id") or "")
        name = str((item.get("attributes") or {}).get("friendly_name") or "")
        if entity_id.startswith("media_player.") and "heos" in (entity_id + " " + name).lower():
            return entity_id
    return ""


def finish_steps(steps, path):
    for step in steps:
        if step == "wait":
            time.sleep(0.2)
            continue
        if step == "wait-hdmi":
            time.sleep(3)
            continue
        if not step():
            return {"ok": False, "error": "The device did not finish that input change.", "path": path}
    return {"ok": True, "path": path}


def send_sky_voice(press):
    command = "help" if press == "long_press" else "search"
    if direct_control.sky_press(command):
        return {"ok": True, "path": "sky-box"}
    return {"ok": False, "error": "The Sky Q box did not take that Voice command.", "path": "sky-box"}


def send_sky_fix():
    return finish_steps([
        direct_control.sky_turn_off,
        "wait",
        lambda: direct_control.denon_input("sky"),
        "wait",
        lambda: direct_control.lg_input("HDMI_2"),
        "wait",
        direct_control.denon_hdmi_auto,
        "wait",
        direct_control.sky_turn_on,
    ], "sky-fix")


def send_sky_input():
    return finish_steps([
        lambda: direct_control.lg_input("HDMI_2"),
        "wait",
        lambda: direct_control.denon_input("sky"),
    ], "sky-input")


def send_bbc_iplayer_fix():
    return finish_steps([
        direct_control.lg_power_on,
        direct_control.denon_power_on,
        lambda: direct_control.lg_launch("bbc.iplayer.3.0"),
        lambda: direct_control.denon_input("tv"),
        direct_control.denon_hdmi_auto,
    ], "bbc-fix")


def send_playstation_fix():
    return finish_steps([
        direct_control.lg_power_on,
        "wait",
        direct_control.denon_power_on,
        "wait",
        lambda: direct_control.lg_input("HDMI_3"),
        "wait",
        lambda: direct_control.denon_input("playstation"),
        "wait",
        direct_control.denon_hdmi_auto,
        "wait",
        lambda: send_playstation_session("/wakeup").get("ok") is True,
    ], "playstation-fix")


def send_recover_hdmi():
    return finish_steps([
        lambda: direct_control.denon_input("tv"),
        "wait-hdmi",
        lambda: direct_control.denon_input("playstation"),
        lambda: direct_control.lg_input("HDMI_3"),
    ], "recover-hdmi")


def send_playstation_session(path):
    status, body = http_json("POST", PS5_CONTROL + path, {}, timeout=16)
    ok = status == 200 and isinstance(body, dict) and body.get("ok") is True
    if ok:
        return {"ok": True, "path": "playstation"}
    return {"ok": False, "error": "PlayStation control did not take that session command.", "path": "playstation"}


def send_direct_label(name, label, control_id=""):
    key = normalize_label(label)
    press = "long_press" if str(control_id).endswith(":long") or key.endswith(" hold") else "short_press"
    activity = name or ""
    if key == "voice" and activity in SKY_VOICE_ACTIVITIES:
        return send_sky_voice(press)
    if key == "fix" and activity in ("Sky Q",):
        return send_sky_fix()
    if key == "sky input" and activity == "Sky Q":
        return send_sky_input()
    if key == "fix" and activity == "BBC IPlayer":
        return send_bbc_iplayer_fix()
    if activity == "PlayStation 5" and key == "fix":
        return send_playstation_fix()
    if activity == "PlayStation 5" and key == "recover hdmi":
        return send_recover_hdmi()
    if activity == "PlayStation 5" and key == "connect":
        return send_playstation_session("/reconnect")
    if activity == "PlayStation 5" and key == "disconnect":
        return send_playstation_session("/disconnect")
    return None


def send_direct_control(entity_id, control_id):
    entity_id = resolve_activity_id(entity_id)
    name = activity_name_for_id(entity_id)
    label = cached_control_label(entity_id, control_id)
    if not label and str(control_id).startswith("button:"):
        button = control_id.split(":", 1)[1]
        if button.endswith(":long"):
            button = button[:-5]
        label = BUTTON_LABELS.get(button) or ""
    return send_direct_label(name, label, control_id)


def send_asleep_label(entity_id, name, label, control_id=""):
    choice, base_name = activity_choice_for(entity_id, name)
    device = asleep_device(base_name or name, choice)
    key = normalize_label(label)
    page = cached_page_name(entity_id, control_id)
    press = "long_press" if str(control_id).endswith(":long") or key.endswith(" hold") else "short_press"
    if not label:
        return {"ok": False, "error": "That control is not in the saved buttons."}
    direct = send_direct_label(base_name or name, label, control_id)
    if direct is not None:
        return direct
    if key in ("audyssey on", "audyssey off", "audyssey"):
        mode = "on" if key.endswith(" on") else "off" if key.endswith(" off") else "toggle"
        if direct_control.denon_audyssey(mode):
            return {"ok": True, "path": "denon"}
        return {"ok": False, "error": "The receiver did not take that Audyssey command.", "path": "denon"}
    if key in ("volume +", "vol +", "volume up"):
        return denon_volume("VOLUME_UP")
    if key in ("volume -", "vol -", "volume down"):
        return denon_volume("VOLUME_DOWN")
    if key == "mute":
        return denon_volume("MUTE")
    if key in ("screen on", "screen off"):
        if direct_control.lg_screen(key == "screen on"):
            return {"ok": True, "path": "lg"}
        return {"ok": False, "error": "The television did not take that screen command.", "path": "lg"}
    if key == "back hold" and (base_name or name) in ("Sky Q", "Apple AirPlay", "HEOS"):
        if direct_control.lg_button("BACK"):
            return {"ok": True, "path": "lg"}
        return {"ok": False, "error": "The television did not take Back.", "path": "lg"}
    if (base_name or name) == "Apple AirPlay" and page == "Apple TV" and key in ("play/pause", "previous", "next"):
        command = {"play/pause": "play_pause", "previous": "previous", "next": "next"}[key]
        return send_apple_command(command)
    if (base_name or name) == "Apple AirPlay" and key == "play/pause":
        return send_apple_command("play_pause")
    if (base_name or name) == "Apple AirPlay" and key == "play":
        return send_sky_command("play")
    if (base_name or name) == "Apple AirPlay" and key == "previous":
        return send_sky_command("rewind")
    if (base_name or name) == "Apple AirPlay" and key == "next":
        return send_sky_command("fastforward")
    if key in ("off", "power", "power off"):
        return {"ok": False, "error": "This page does not turn devices off while the remote is asleep."}
    if device == "playstation":
        if key == "on":
            return {"ok": ha_service("switch", "turn_on", PS5_SWITCH), "path": "playstation"}
        button = PS5_LABELS.get(key)
        if not button:
            return {"ok": False, "error": label + " needs the remote awake. PlayStation control has no matching button."}
        return send_playstation_button(button, press)
    if device == "sky":
        command = SKY_LABELS.get(key)
        if command == "play_pause":
            state = str((ha_state(SKY_PLAYER) or {}).get("state") or "")
            command = "pause" if state == "playing" else "play"
        if command:
            return send_sky_command(command)
        if key.isdigit() and len(key) == 1:
            return send_sky_command(key)
        if key in ("red", "green", "yellow", "blue"):
            return send_sky_command(key)
        if "channel" in page.lower() or sky_channel_entry(label):
            if SKY_PLAYER and ha_service("media_player", "select_source", SKY_PLAYER, {"source": label}):
                return {"ok": True, "path": "sky"}
        if key == "voice":
            return {"ok": False, "error": "Voice needs the remote awake."}
        return {"ok": False, "error": label + " needs the remote awake."}
    if device == "appletv":
        if key == "stop":
            if not APPLETV_PLAYER:
                return {"ok": False, "error": "Apple TV is not configured for Home Assistant fallback."}
            return {"ok": ha_service("media_player", "media_stop", APPLETV_PLAYER), "path": "appletv"}
        command = APPLE_LABELS.get(key)
        if command:
            return send_apple_command(command)
        if key == "app switcher":
            return send_apple_app_switcher()
        if key.startswith("swipe"):
            return {"ok": False, "error": "Apple TV swipe has no remote command. The Apple TV library can send a swipe, and this add-on does not open that session."}
        if key in ("channel +", "channel -"):
            return send_apple_command("channel_up" if key == "channel +" else "channel_down")
        if key.startswith("channel"):
            return {"ok": False, "error": "Channel buttons need the remote awake on Apple TV."}
        if key == "voice":
            return {"ok": False, "error": "Voice needs the remote awake."}
        return {"ok": False, "error": label + " needs the remote awake."}
    if device == "bluray":
        command = BLURAY_IR.get(key)
        if command:
            return dock_ir(command)
        if key in ("channel +", "channel -"):
            if direct_control.lg_channel(key == "channel +"):
                return {"ok": True, "path": "lg"}
            return {"ok": False, "error": "The television did not take that channel button.", "path": "lg"}
        if key.startswith("channel"):
            return {"ok": False, "error": "Channel buttons need the remote awake on Blu Ray."}
        return {"ok": False, "error": label + " needs the remote awake."}
    if key == "info":
        if direct_control.lg_button("INFO"):
            return {"ok": True, "path": "lg"}
        return {"ok": False, "error": "The television did not take Info.", "path": "lg"}
    if name == "Amazon Stick" or base_name == "Amazon Stick":
        return {"ok": False, "error": "Amazon Stick is off, and its control ports are closed while it is off. Stick buttons were not sent, and the stick was not turned on. Volume, Mute, and Audyssey still go to the receiver."}
    return {"ok": False, "error": label + " needs the remote awake."}


def send_asleep_control(entity_id, control_id):
    entity_id = resolve_activity_id(entity_id)
    name = activity_name_for_id(entity_id)
    label = cached_control_label(entity_id, control_id)
    return send_asleep_label(entity_id, name, label, control_id)


PS5_DIRECT_BUTTONS = {
    "CROSS", "CIRCLE", "SQUARE", "TRIANGLE",
    "L1", "R1", "L2", "R2", "SHARE", "OPTIONS", "PS",
    "UP", "DOWN", "LEFT", "RIGHT", "L3", "R3", "TOUCHPAD",
}


def send_playstation_control(entity_id, control_id):
    button = str(control_id).split(":", 1)[-1].upper()
    if button not in PS5_DIRECT_BUTTONS:
        return {"ok": False, "error": "That PlayStation button is not allowed."}
    entity_id = resolve_activity_id(entity_id)
    name = activity_name_for_id(entity_id)
    choice, base_name = activity_choice_for(entity_id, name)
    if asleep_device(base_name or name, choice) != "playstation":
        return {"ok": False, "error": "PlayStation buttons are only sent for the PlayStation activity."}
    press = "long_press" if button == "PS" and str(control_id).endswith(":long") else "short_press"
    return send_playstation_button(button, press)


def send_activity_control(entity_id, control_id):
    if str(control_id).startswith("ps5:"):
        return send_playstation_control(entity_id, control_id)
    direct = send_direct_control(entity_id, control_id)
    if direct is not None:
        return direct
    alive, _version = remote_alive()
    if not alive:
        return send_asleep_control(entity_id, control_id)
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


def power_off_steps(name):
    steps = []
    if name == "Screen Cleaning":
        return steps
    steps.append(("lg-off", direct_control.lg_power_off))
    if name in ("Sky Q", "Apple AirPlay", "HEOS"):
        steps.append(("sky-off", direct_control.sky_turn_off))
    if name in ("Apple TV", "Apple AirPlay", "YouTube", "BBC iPlayer") or str(name or "").endswith(" 2"):
        steps.append(("apple-off", lambda: ha_service("media_player", "turn_off", APPLETV_PLAYER)))
    if name in ("Sky Q", "Apple TV", "PlayStation 5"):
        steps.append(("denon-mute", direct_control.denon_mute))
        steps.append(("denon-dim", direct_control.denon_dim_off))
    else:
        steps.append(("denon-off", direct_control.denon_power_off))
    if name == "Blu Ray":
        steps.append(("bluray-off", lambda: dock_ir("POWER_OFF", allow_power=True).get("ok") is True))
    return steps


def send_saved_power_off():
    cache = read_json(CACHE, {})
    alive, _version = remote_alive()
    name = shown_activity(cache, alive) or current_activity(cache) or ""
    if not name or name == "Power Off":
        return {"ok": False, "error": "No running activity to turn off."}
    steps = power_off_steps(name)
    if not steps:
        return {"ok": False, "error": "Screen Cleaning has no saved off sequence."}
    failed = []
    for label, step in steps:
        if label != "lg-off":
            time.sleep(0.2)
        if not step():
            failed.append(label)
    write_json(STATE, {"activity": "Power Off", "sync": "waiting", "saved": time.time()})
    return {
        "ok": not failed,
        "path": "saved-off",
        "activity": name,
        "failed": failed,
        "playstation": "left on",
    }


def send_power_off():
    return send_saved_power_off()


def power_plan():
    alive, _version = remote_alive()
    cache = read_json(CACHE, {})
    name = shown_activity(cache, alive) or current_activity(cache)
    if not name:
        return {"ok": True, "activity": None, "action": "none"}
    return {"ok": True, "activity": name, "action": "saved-off", "playstation": "left on"}


def send_screen(turn_on):
    command = "TURN_SCREEN_ON" if turn_on else "TURN_SCREEN_OFF"
    if direct_control.lg_screen(turn_on):
        return {"ok": True, "path": "lg", "command": command}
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
    domain = button.split(".", 1)[0] if "." in button else "input_button"
    service = "press" if domain in ("input_button", "button") else "turn_on"
    return {"ok": ha_service(domain, service, button), "path": "home_assistant", "command": command}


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


def dock_ir(command, allow_power=False):
    allowed = DOCK_IR | ({"POWER_OFF"} if allow_power else set())
    if command not in allowed:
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
    playing = now_playing_payload(shown_activity(cache, alive), shown_activity_id(cache, alive))
    return {
        "remote_awake": alive,
        "firmware": (version or {}).get("os"),
        "activity": activity_choice_label(cache, shown_activity_id(cache, alive), shown_activity(cache, alive) or ""),
        "activity_id": shown_activity_id(cache, alive),
        "artwork": playing.get("artwork") or current_artwork(cache, alive),
        "now_playing": playing,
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
        "layout": public_layout(),
        "sync_note": "Firmware 2.9.13 cannot put the remote on an activity without running that activity again. This page will not do that.",
        "blockers": {
            "handset": "Learned Panasonic UB820 commands normally leave the Remote 3 handset blaster.",
            "tv_dock": "Some Blu-ray remotes send from a dock. If that dock is offline, those buttons cannot work.",
            "panasonic3": "One Blu-ray remote is assigned to a dock. The remote lists its command names, but it does not give this page the generic code payloads, so the page cannot replay that remote by itself when the remote is off.",
            "sub_dock": "When the remote is off, a configured dock can send a cached learned Blu Ray command on its internal blasters. External dock ports are not active. Power off and power toggle stay blocked.",
        },
    }


def now_payload():
    cache = read_json(CACHE, {})
    alive, _version = remote_alive()
    activity = shown_activity(cache, alive)
    activity_id = shown_activity_id(cache, alive)
    playing = now_playing_payload(activity, activity_id)
    return {
        "ok": True,
        "remote_awake": alive,
        "activity": activity_choice_label(cache, activity_id, activity or ""),
        "activity_id": activity_id,
        "artwork": playing.get("artwork") or current_artwork(cache, alive),
        "now_playing": playing,
        "activities": [],
        "lights": [
            {"id": entity, "label": label, "wide": entity in LIGHT_WIDE, "state": None}
            for entity, label in LIGHTS
        ],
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
        if path == "/api/status":
            self._send(200, status_payload())
            return
        if path == "/api/now":
            self._send(200, now_payload())
            return
        if path == "/api/live-activity":
            self._send(200, live_activity.public_status())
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
            self._send(200, {"ok": True, "layout": save_layout(body.get("layout") if isinstance(body.get("layout"), dict) else body)})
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
                self._send(200, send_power_off())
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
        if path == "/api/seek":
            self._send(200, send_seek(body.get("position"), str(body.get("entity_id") or ""), str(body.get("name") or "")))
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
        if path == "/api/live-activity":
            result = live_activity.register_from_body(body)
            if result.get("ok") and result.get("registered") and result.get("push_ready"):
                try:
                    live_activity.publish_now(now_payload(), force=True)
                except Exception:
                    log("live activity push failed")
            self._send(200 if result.get("ok") else 400, result)
            return
        self._send(404, {"error": "not found"})


def fallback(body):
    action = body.get("action")
    if action == "denon_vol_up":
        return denon_volume("VOLUME_UP")
    if action == "denon_vol_down":
        return denon_volume("VOLUME_DOWN")
    if action == "denon_mute":
        return denon_volume("MUTE")
    if action == "lg_info":
        return {"ok": ha_service("webostv", "button", LG_PLAYER, {"button": "INFO"})}
    if action == "sky":
        command = body.get("command")
        if command not in SKY_COMMANDS:
            return {"ok": False, "error": "Sky command not allowed"}
        if direct_now.send_sky_key(command):
            return {"ok": True, "path": "sky"}
        return {"ok": ha_service("media_player", "play_media", SKY_PLAYER, {"media_content_type": "skyq", "media_content_id": command})}
    if action == "appletv":
        command = body.get("command")
        if command not in APPLE_COMMANDS:
            return {"ok": False, "error": "Apple TV command not allowed"}
        if direct_now.send_apple_key(command):
            return {"ok": True, "path": "appletv"}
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
        fill_missing_roles()
    except Exception:
        log("device discovery unavailable")
    try:
        _load_remote_secrets()
        remote_ready = bool(_secrets["remote_key"])
        dock_ready = bool(_secrets["dock_passwords"])
        log("remote credentials loaded" if remote_ready else "remote credentials unavailable")
        log("dock credentials loaded" if dock_ready else "dock credentials unavailable")
    except Exception:
        log("remote credentials unavailable")
    log("home assistant token loaded" if _secrets["ha_token"] else "home assistant token unavailable")
    log("live activity push ready" if live_activity.push_ready() else "live activity push credentials unavailable")
    live_activity.start_watcher(now_payload)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    advertise_mdns()
    log(f"listening on {PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
