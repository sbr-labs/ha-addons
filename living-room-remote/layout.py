"""Saved remote layout for a fresh setup.

A new install starts blank. Devices, lights, buttons, and page sections are
added in the editor and stored in the add-on data folder. Public files do not
include home addresses, entity ids, or credentials.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

ENTITY_ID = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")

SECTION_SPECS = [
    {"id": "activity", "label": "Activity picker"},
    {"id": "nav", "label": "Back and Home"},
    {"id": "dpad", "label": "Direction pad"},
    {"id": "channels", "label": "Channel buttons"},
    {"id": "volume", "label": "Volume"},
    {"id": "extras", "label": "Activity extras"},
    {"id": "pages", "label": "Activity pages"},
    {"id": "room", "label": "Screen, Power, and Wake"},
    {"id": "devices", "label": "Devices"},
    {"id": "buttons", "label": "Custom buttons"},
    {"id": "lights", "label": "Lights"},
    {"id": "more", "label": "More controls"},
]

USE_SPECS = [
    {"id": "", "label": "None"},
    {"id": "activity_select", "label": "Activity select"},
    {"id": "television", "label": "Television"},
    {"id": "volume", "label": "Volume / AVR"},
    {"id": "player", "label": "Media player"},
    {"id": "remote", "label": "Remote"},
    {"id": "switch", "label": "Switch"},
    {"id": "screen_on", "label": "Screen on"},
    {"id": "screen_off", "label": "Screen off"},
    {"id": "remote_tv", "label": "Remote 3 television"},
    {"id": "learned_remote", "label": "Learned remote"},
    {"id": "dock_remote", "label": "Dock remote"},
]

BUTTON_ACTIONS = [
    {"id": "toggle", "label": "Toggle"},
    {"id": "turn_on", "label": "Turn on"},
    {"id": "turn_off", "label": "Turn off"},
    {"id": "volume_up", "label": "Volume up"},
    {"id": "volume_down", "label": "Volume down"},
    {"id": "mute", "label": "Mute"},
    {"id": "press", "label": "Press"},
    {"id": "command", "label": "Send command"},
]

SEED_ROLES = [
    ("living_room_select", "LIVING_ROOM_SELECT", "Activity select", "activity_select"),
    ("lg_player", "LG_PLAYER", "Television", "television"),
    ("denon_player", "DENON_PLAYER", "AVR", "volume"),
    ("sky_player", "SKY_PLAYER", "Media player", "player"),
    ("appletv_player", "APPLETV_PLAYER", "Streamer", "player"),
    ("appletv_remote", "APPLETV_REMOTE", "Streamer remote", "remote"),
    ("ps5_switch", "PS5_SWITCH", "Console", "switch"),
    ("bluray_player", "BLURAY_PLAYER", "Disc player", "player"),
    ("lg_screen_on", "LG_SCREEN_ON", "Screen on", "screen_on"),
    ("lg_screen_off", "LG_SCREEN_OFF", "Screen off", "screen_off"),
    ("lg_uc_player", "LG_UC_PLAYER", "Remote 3 television", "remote_tv"),
    ("ub820_remote", "UB820_REMOTE", "Learned remote", "learned_remote"),
    ("panasonic3_remote", "PANASONIC3_REMOTE", "Dock remote", "dock_remote"),
]

USE_TO_GLOBAL = {
    "activity_select": "LIVING_ROOM_SELECT",
    "television": "LG_PLAYER",
    "volume": "DENON_PLAYER",
    "player": "SKY_PLAYER",
    "remote": "APPLETV_REMOTE",
    "switch": "PS5_SWITCH",
    "screen_on": "LG_SCREEN_ON",
    "screen_off": "LG_SCREEN_OFF",
    "remote_tv": "LG_UC_PLAYER",
    "learned_remote": "UB820_REMOTE",
    "dock_remote": "PANASONIC3_REMOTE",
}

ALLOWED_ACTIONS = {item["id"] for item in BUTTON_ACTIONS}
ALLOWED_USES = {item["id"] for item in USE_SPECS}
ALLOWED_SECTIONS = {item["id"] for item in SECTION_SPECS}


def clean_text(value, limit=180):
    return str(value or "").strip()[:limit]


def clean_entity(value):
    entity = clean_text(value, 120).lower()
    return entity if ENTITY_ID.match(entity) else ""


def new_id(prefix):
    return prefix + "-" + format(int(time.time() * 1000), "x") + os.urandom(2).hex()


def blank_layout():
    return {
        "title": "Remote",
        "devices": [],
        "lights": [],
        "buttons": [],
        "activity_buttons": {},
        "sections": [{"id": spec["id"], "label": spec["label"], "visible": True} for spec in SECTION_SPECS],
        "more": [],
        "codeset": "",
        "roles": {},
    }


def seed_layout(role_values, lights, codeset=""):
    layout = blank_layout()
    devices = []
    roles = {}
    for key, _global_name, label, use in SEED_ROLES:
        entity = clean_entity(role_values.get(key) or "")
        if not entity:
            continue
        devices.append({
            "id": "seed-" + key,
            "name": label,
            "entity": entity,
            "kind": entity.split(".", 1)[0],
            "use": use,
        })
        roles[key] = entity
    seeded_lights = []
    for entity, label in lights or []:
        entity = clean_entity(entity)
        if not entity:
            continue
        seeded_lights.append({
            "id": entity,
            "label": clean_text(label) or entity,
            "wide": False,
        })
    layout["devices"] = devices
    layout["lights"] = seeded_lights
    layout["roles"] = roles
    layout["codeset"] = clean_text(codeset, 80)
    if devices or seeded_lights:
        layout["title"] = "Remote"
    return layout


def _merge_sections(raw_sections):
    sections = []
    seen = set()
    labels = {spec["id"]: spec["label"] for spec in SECTION_SPECS}
    incoming = raw_sections if isinstance(raw_sections, list) else []
    for item in incoming:
        if not isinstance(item, dict):
            continue
        section_id = clean_text(item.get("id"), 40)
        if section_id not in ALLOWED_SECTIONS or section_id in seen:
            continue
        seen.add(section_id)
        sections.append({
            "id": section_id,
            "label": clean_text(item.get("label"), 40) or labels[section_id],
            "visible": item.get("visible") is not False,
        })
    for spec in SECTION_SPECS:
        if spec["id"] not in seen:
            sections.append({"id": spec["id"], "label": spec["label"], "visible": True})
    return sections


def _merge_devices(raw_devices):
    devices = []
    seen = set()
    incoming = raw_devices if isinstance(raw_devices, list) else []
    for item in incoming:
        if not isinstance(item, dict):
            continue
        entity = clean_entity(item.get("entity") or item.get("id"))
        if not entity:
            continue
        device_id = clean_text(item.get("id"), 80)
        if not SAFE_ID.match(device_id or ""):
            device_id = new_id("dev")
        if device_id in seen:
            device_id = new_id("dev")
        seen.add(device_id)
        use = clean_text(item.get("use"), 40)
        if use not in ALLOWED_USES:
            use = ""
        devices.append({
            "id": device_id,
            "name": clean_text(item.get("name") or item.get("label"), 60) or entity,
            "entity": entity,
            "kind": entity.split(".", 1)[0],
            "use": use,
        })
    return devices


def _merge_lights(raw_lights):
    lights = []
    seen = set()
    incoming = raw_lights if isinstance(raw_lights, list) else []
    for item in incoming:
        if isinstance(item, str):
            entity = clean_entity(item)
            label = entity
            wide = False
        elif isinstance(item, dict):
            entity = clean_entity(item.get("id") or item.get("entity"))
            label = clean_text(item.get("label")) or entity
            wide = bool(item.get("wide"))
        else:
            continue
        if not entity or entity in seen:
            continue
        seen.add(entity)
        lights.append({"id": entity, "label": label, "wide": wide})
    return lights


def _merge_buttons(raw_buttons, device_ids):
    buttons = []
    seen = set()
    incoming = raw_buttons if isinstance(raw_buttons, list) else []
    for item in incoming:
        if not isinstance(item, dict):
            continue
        action = clean_text(item.get("action"), 40)
        if action not in ALLOWED_ACTIONS:
            continue
        button_id = clean_text(item.get("id"), 80)
        if not SAFE_ID.match(button_id or ""):
            button_id = new_id("btn")
        if button_id in seen:
            button_id = new_id("btn")
        seen.add(button_id)
        device_id = clean_text(item.get("device"), 80)
        if device_id and device_id not in device_ids:
            device_id = ""
        buttons.append({
            "id": button_id,
            "label": clean_text(item.get("label"), 40) or action.replace("_", " ").title(),
            "device": device_id,
            "action": action,
            "command": clean_text(item.get("command"), 80),
            "visible": item.get("visible") is not False,
        })
    return buttons


def _merge_activity_buttons(raw):
    result = {}
    if not isinstance(raw, dict):
        return result
    for activity_id, items in raw.items():
        key = clean_text(activity_id, 120)
        if not key or not isinstance(items, list):
            continue
        cleaned = []
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            button_id = clean_text(item.get("id"), 120)
            if not button_id or button_id in seen:
                continue
            seen.add(button_id)
            cleaned.append({
                "id": button_id,
                "label": clean_text(item.get("label"), 40),
                "visible": item.get("visible") is not False,
            })
        result[key] = cleaned
    return result


def merge_layout(raw, base=None):
    layout = blank_layout()
    if isinstance(base, dict):
        layout.update({
            "title": clean_text(base.get("title"), 40) or "Remote",
            "devices": list(base.get("devices") or []),
            "lights": list(base.get("lights") or []),
            "buttons": list(base.get("buttons") or []),
            "activity_buttons": dict(base.get("activity_buttons") or {}),
            "sections": list(base.get("sections") or layout["sections"]),
            "more": list(base.get("more") or []),
            "codeset": clean_text(base.get("codeset"), 80),
            "roles": dict(base.get("roles") or {}),
        })
    if not isinstance(raw, dict):
        return layout
    if "title" in raw:
        layout["title"] = clean_text(raw.get("title"), 40) or "Remote"
    if "devices" in raw:
        layout["devices"] = _merge_devices(raw.get("devices"))
    if "lights" in raw:
        layout["lights"] = _merge_lights(raw.get("lights"))
    device_ids = {item["id"] for item in layout["devices"]}
    if "buttons" in raw:
        layout["buttons"] = _merge_buttons(raw.get("buttons"), device_ids)
    else:
        layout["buttons"] = _merge_buttons(layout.get("buttons"), device_ids)
    if "activity_buttons" in raw:
        layout["activity_buttons"] = _merge_activity_buttons(raw.get("activity_buttons"))
    if "sections" in raw:
        layout["sections"] = _merge_sections(raw.get("sections"))
    if "codeset" in raw:
        layout["codeset"] = clean_text(raw.get("codeset"), 80)
    roles = {}
    for device in layout["devices"]:
        use = device.get("use") or ""
        if use and use not in roles:
            roles[use] = device.get("entity") or ""
    layout["roles"] = roles
    layout["more"] = [
        {"id": item["id"], "label": item["label"], "visible": item.get("visible") is not False}
        for item in layout["buttons"]
    ]
    return layout


def public_layout(layout):
    layout = layout or blank_layout()
    return {
        "title": layout.get("title") or "Remote",
        "sections": layout.get("sections") or [],
        "devices": [
            {"id": item["id"], "name": item["name"], "kind": item.get("kind") or "", "use": item.get("use") or ""}
            for item in layout.get("devices") or []
        ],
        "buttons": [
            {
                "id": item["id"],
                "label": item["label"],
                "device": item.get("device") or "",
                "action": item.get("action") or "",
                "visible": item.get("visible") is not False,
            }
            for item in layout.get("buttons") or []
            if item.get("visible") is not False
        ],
        "more": layout.get("more") or [],
        "activity_buttons": layout.get("activity_buttons") or {},
    }


def apply_activity_buttons(payload, layout, entity_id):
    if not isinstance(payload, dict) or not payload.get("ok"):
        return payload
    saved = ((layout or {}).get("activity_buttons") or {}).get(entity_id) or []
    if not saved:
        return payload
    by_id = {item.get("id"): dict(item) for item in payload.get("buttons") or [] if item.get("id")}
    ordered = []
    seen = set()
    for item in saved:
        button_id = item.get("id")
        current = by_id.get(button_id)
        if not current or item.get("visible") is False:
            seen.add(button_id)
            continue
        if item.get("label"):
            current["label"] = item["label"]
        ordered.append(current)
        seen.add(button_id)
    for item in payload.get("buttons") or []:
        if item.get("id") not in seen:
            ordered.append(item)
    payload = dict(payload)
    payload["buttons"] = ordered
    pages = []
    page_saved = {item.get("id"): item for item in saved}
    for page in payload.get("pages") or []:
        items = []
        for control in page.get("items") or []:
            rule = page_saved.get(control.get("id"))
            if rule and rule.get("visible") is False:
                continue
            control = dict(control)
            if rule and rule.get("label"):
                control["label"] = rule["label"]
            items.append(control)
        if items:
            pages.append({"name": page.get("name"), "items": items})
    payload["pages"] = pages
    return payload


def write_layout(path, layout):
    path = Path(path)
    path.write_text(json.dumps(layout, indent=2) + "\n")
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    return layout
