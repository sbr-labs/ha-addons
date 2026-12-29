"""Saved room configuration and legacy migration for Living Room Remote.

Replaces hardcoded room-specific routing, Denon-only volume, built-in power-off
steps, HDMI-switch IR codes, and one-device-per-type limits with a single saved
configuration file (DATA_DIR/room-config.json).

Fresh installs get a clean, generic config with Remote 3 optional (disabled by
default). Existing installs with legacy options or /data caches migrate
automatically at runtime without hardcoding personal values in source.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

# Standard public Pronto hex codes for the Orei/AVS-3 3x1 HDMI switch.
DEFAULT_AVS3_IR_PRONTO: dict[str, str] = {
    "HDMI_1": "0000 006D 0022 0002 0156 00AA 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 0015 0016 0015 0016 0015 0016 003F 0016 0015 0016 0015 0016 0015 0016 0015 0016 003F 0016 003F 0016 003F 0016 0015 0016 003F 0016 003F 0016 003F 0016 003F 0016 05F6 0156 0055 0016 0E43",
    "HDMI_2": "0000 006D 0022 0002 0156 00AA 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 0015 0016 0015 0016 003F 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 003F 0016 003F 0016 0015 0016 003F 0016 003F 0016 003F 0016 003F 0016 05F6 0156 0055 0016 0E43",
    "HDMI_3": "0000 006D 0022 0002 0156 00AA 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 0015 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 003F 0016 0015 0016 003F 0016 0015 0016 003F 0016 0015 0016 0015 0016 0015 0016 0015 0016 003F 0016 0015 0016 003F 0016 0015 0016 003F 0016 003F 0016 003F 0016 003F 0016 05F6 0156 0055 0016 0E43",
}

DEFAULT_AVS3_INPUT_ALIASES: dict[str, str] = {
    "hdmi_1": "HDMI_1",
    "hdmi 1": "HDMI_1",
    "hdmi1": "HDMI_1",
    "input1": "HDMI_1",
    "input 1": "HDMI_1",
    "1": "HDMI_1",
    "hdmi_2": "HDMI_2",
    "hdmi 2": "HDMI_2",
    "hdmi2": "HDMI_2",
    "input2": "HDMI_2",
    "input 2": "HDMI_2",
    "2": "HDMI_2",
    "hdmi_3": "HDMI_3",
    "hdmi 3": "HDMI_3",
    "hdmi3": "HDMI_3",
    "input3": "HDMI_3",
    "input 3": "HDMI_3",
    "3": "HDMI_3",
}

LEGACY_ACTIVITIES: list[str] = [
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

LEGACY_ENV_KEYS = (
    "REMOTE_HOST",
    "DENON_PLAYER",
    "LG_PLAYER",
    "SKY_PLAYER",
    "APPLETV_PLAYER",
    "APPLETV_REMOTE",
    "PS5_SWITCH",
    "BLURAY_PLAYER",
    "LIVING_ROOM_SELECT",
    "FIRETV_HOST",
    "DOCKS",
    "LIGHTS",
)

LEGACY_DATA_FILES = (
    "cache.json",
    "layout.json",
    "fallback.json",
    "ir-cache.json",
    "firetv.json",
)

SECRET_CONFIG_KEYS = {"password", "token", "client_key", "pin", "api_key", "secret"}


def _norm(value: Any) -> str:
    return str(value or "").strip().replace("\u2212", "-").replace("\u2013", "-").lower()


def _slug(value: str, fallback: str = "item") -> str:
    out = []
    for ch in str(value or "").strip().lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in (" ", "-", "_", "."):
            if not out or out[-1] != "-":
                out.append("-")
    text = "".join(out).strip("-")
    return text or fallback


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)


def config_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / "room-config.json"


def default_room_config() -> dict[str, Any]:
    """Return a clean, generic configuration for a fresh install.

    Remote 3 is optional and disabled by default; no room-specific devices or
    activities are assumed.
    """
    return {
        "version": SCHEMA_VERSION,
        "migrated_from": "",
        "room_name": "Living Room",
        "remote3": {
            "enabled": False,
            "host": "",
            "mac": "",
        },
        "volume_device_id": "",
        "devices": [],
        "activities": [],
        "default_power_off_steps": [],
        "lights": [],
    }


def _normalize_device(item: Any, seen_ids: set[str]) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    dev_type = str(item.get("type") or "").strip().lower()
    if not dev_type:
        return None
    name = str(item.get("name") or dev_type).strip()[:120]
    base_id = _slug(str(item.get("id") or name or dev_type), fallback=dev_type)
    dev_id = base_id
    idx = 2
    while dev_id in seen_ids:
        dev_id = f"{base_id}-{idx}"
        idx += 1
    seen_ids.add(dev_id)
    raw_cfg = item.get("config")
    cfg = dict(raw_cfg) if isinstance(raw_cfg, dict) else {}
    return {
        "id": dev_id,
        "name": name,
        "type": dev_type,
        "enabled": bool(item.get("enabled", True)),
        "config": cfg,
    }


def _normalize_power_step(step: Any) -> dict[str, Any] | None:
    if isinstance(step, str) and step.strip():
        return {"action": step.strip()}
    if not isinstance(step, dict):
        return None
    action = str(step.get("action") or "").strip()
    if not action:
        return None
    entry: dict[str, Any] = {"action": action}
    if step.get("label"):
        entry["label"] = str(step["label"]).strip()
    if step.get("device_id"):
        entry["device_id"] = str(step["device_id"]).strip()
    if isinstance(step.get("params"), dict) and step["params"]:
        entry["params"] = dict(step["params"])
    return entry


def _normalize_activity(item: Any, seen_ids: set[str]) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()[:120]
    if not name:
        return None
    choice = str(item.get("choice") or name).strip()[:120]
    base_id = _slug(str(item.get("id") or choice or name), fallback="activity")
    act_id = base_id
    idx = 2
    while act_id in seen_ids:
        act_id = f"{base_id}-{idx}"
        idx += 1
    seen_ids.add(act_id)

    raw_off = item.get("power_off_steps")
    off_steps: list[dict[str, Any]] | None
    if isinstance(raw_off, list):
        off_steps = [s for s in (_normalize_power_step(x) for x in raw_off) if s]
    else:
        off_steps = None

    raw_macros = item.get("direct_macros")
    macros: dict[str, str] = {}
    if isinstance(raw_macros, dict):
        for k, v in raw_macros.items():
            nk = _norm(k)
            nv = str(v or "").strip()
            if nk and nv:
                macros[nk] = nv

    raw_start = item.get("start_steps")
    start_steps = list(raw_start) if isinstance(raw_start, list) else []

    out: dict[str, Any] = {
        "id": act_id,
        "name": name,
        "choice": choice,
        "entity_id": str(item.get("entity_id") or "").strip(),
        "device_id": str(item.get("device_id") or "").strip(),
        "device_type": str(item.get("device_type") or "").strip().lower(),
        "volume_device_id": str(item.get("volume_device_id") or "").strip(),
        "player_entity_id": str(item.get("player_entity_id") or "").strip(),
        "icon": str(item.get("icon") or "").strip(),
        "start_steps": start_steps,
        "power_off_steps": off_steps,
        "direct_macros": macros,
        "voice_target": str(item.get("voice_target") or "").strip().lower(),
        "back_hold_target": str(item.get("back_hold_target") or "").strip().lower(),
        "airplay_bridge": bool(item.get("airplay_bridge", False)),
        "keep_on_power_off": bool(item.get("keep_on_power_off", False)),
    }
    return out


def normalize_room_config(raw: Any) -> dict[str, Any]:
    base = default_room_config()
    if not isinstance(raw, dict):
        return base

    base["version"] = SCHEMA_VERSION
    base["migrated_from"] = str(raw.get("migrated_from") or "").strip()
    if raw.get("room_name"):
        base["room_name"] = str(raw["room_name"]).strip()[:120]

    r3 = raw.get("remote3") if isinstance(raw.get("remote3"), dict) else {}
    r3_host = str(r3.get("host") or "").strip()
    r3_mac = str(r3.get("mac") or "").strip()
    r3_enabled = bool(r3.get("enabled", bool(r3_host)))
    base["remote3"] = {
        "enabled": r3_enabled and bool(r3_host),
        "host": r3_host,
        "mac": r3_mac,
    }

    seen_dev_ids: set[str] = set()
    devices: list[dict[str, Any]] = []
    for item in raw.get("devices") or []:
        dev = _normalize_device(item, seen_dev_ids)
        if dev:
            devices.append(dev)
    base["devices"] = devices

    vol_id = str(raw.get("volume_device_id") or "").strip()
    if vol_id and vol_id not in seen_dev_ids:
        vol_id = ""
    base["volume_device_id"] = vol_id

    seen_act_ids: set[str] = set()
    activities: list[dict[str, Any]] = []
    for item in raw.get("activities") or []:
        act = _normalize_activity(item, seen_act_ids)
        if act:
            activities.append(act)
    base["activities"] = activities

    default_off = []
    for step in raw.get("default_power_off_steps") or []:
        ns = _normalize_power_step(step)
        if ns:
            default_off.append(ns)
    base["default_power_off_steps"] = default_off

    lights: list[dict[str, Any]] = []
    for item in raw.get("lights") or []:
        if isinstance(item, dict) and item.get("entity_id"):
            lights.append({
                "entity_id": str(item["entity_id"]).strip(),
                "label": str(item.get("label") or item["entity_id"]).strip(),
                "wide": bool(item.get("wide", False)),
            })
    base["lights"] = lights
    return base


def _parse_docks_env(raw: str) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            items = json.loads(text)
            if isinstance(items, list):
                return [str(x).strip() for x in items if str(x or "").strip()]
        except Exception:
            pass
    return [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]


def _parse_lights_env(raw: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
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
            items.append({"entity_id": entity, "label": label, "wide": False})
    return items


def is_legacy_install(data_dir: Path | str, env: dict[str, str] | None = None) -> bool:
    """Detect whether this box has an existing pre-Stage-1 setup to migrate."""
    env_map = env if env is not None else os.environ
    for key in LEGACY_ENV_KEYS:
        val = str(env_map.get(key) or "").strip()
        if val and val != "[]":
            return True
    base = Path(data_dir)
    for fname in LEGACY_DATA_FILES:
        if (base / fname).exists():
            return True
    return False


def _legacy_device_type(name: str, choice: str) -> str:
    label = choice or name or ""
    if name == "PlayStation 5":
        return "playstation"
    if name == "Blu Ray":
        return "bluray"
    if name == "Amazon Stick":
        return "firetv"
    if name in ("Apple TV", "YouTube", "BBC iPlayer") or label.endswith(" 2"):
        return "appletv"
    if name in (
        "Sky Q",
        "Apple AirPlay",
        "HEOS",
        "Netflix",
        "Prime",
        "BBC IPlayer",
        "DAZN",
        "Disney+",
        "YouTube TV",
    ):
        return "sky"
    return ""


def _legacy_power_off_steps(name: str, choice: str) -> list[dict[str, Any]]:
    if name == "Screen Cleaning":
        return []
    steps: list[dict[str, Any]] = [{"label": "lg-off", "device_id": "tv-main", "action": "lg_power_off"}]
    if name in ("Sky Q", "Apple AirPlay", "HEOS"):
        steps.append({"label": "sky-off", "device_id": "sky-main", "action": "sky_turn_off"})
    if name in ("Apple TV", "Apple AirPlay", "YouTube", "BBC iPlayer") or str(choice or name or "").endswith(" 2"):
        steps.append({"label": "apple-off", "device_id": "appletv-main", "action": "apple_sleep"})
    if name in ("Sky Q", "Apple TV", "PlayStation 5"):
        steps.append({"label": "denon-mute", "device_id": "avr-main", "action": "denon_mute"})
        steps.append({"label": "denon-dim", "device_id": "avr-main", "action": "denon_dim_off"})
    else:
        steps.append({"label": "denon-off", "device_id": "avr-main", "action": "denon_power_off"})
    if name == "Blu Ray":
        steps.append({"label": "bluray-off", "device_id": "bluray-main", "action": "bluray_power_off"})
    return steps


def _legacy_macros(name: str) -> dict[str, str]:
    if name == "Sky Q":
        return {"fix": "sky_fix", "sky input": "sky_input"}
    if name == "BBC IPlayer":
        return {"fix": "bbc_iplayer_fix"}
    if name == "PlayStation 5":
        return {
            "fix": "playstation_fix",
            "recover hdmi": "recover_hdmi",
            "connect": "ps5_reconnect",
            "disconnect": "ps5_disconnect",
        }
    return {}


def build_legacy_room_config(
    data_dir: Path | str | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Generate a room-config.json that reproduces legacy behaviour exactly.

    Reads any live entity IDs, hosts, docks, lights, cached activities, and
    saved start sequences from the local /data directory and environment at
    runtime — no personal values are hardcoded in source.
    """
    env_map = env if env is not None else os.environ
    base = Path(data_dir) if data_dir else None

    remote_host = str(env_map.get("REMOTE_HOST") or "").strip()
    remote_mac = str(env_map.get("REMOTE_MAC") or "").strip()
    docks = _parse_docks_env(env_map.get("DOCKS") or "")

    layout = _read_json(base / "layout.json", {}) if base else {}
    roles = layout.get("roles") if isinstance(layout, dict) and isinstance(layout.get("roles"), dict) else {}

    def role(env_key: str, role_key: str) -> str:
        return str(roles.get(role_key) or env_map.get(env_key) or "").strip()

    denon_entity = role("DENON_PLAYER", "denon_player")
    lg_entity = role("LG_PLAYER", "lg_player")
    sky_entity = role("SKY_PLAYER", "sky_player")
    appletv_entity = role("APPLETV_PLAYER", "appletv_player")
    appletv_remote = role("APPLETV_REMOTE", "appletv_remote")
    ps5_entity = role("PS5_SWITCH", "ps5_switch")
    bluray_entity = role("BLURAY_PLAYER", "bluray_player")
    firetv_host = str(env_map.get("FIRETV_HOST") or "").strip()
    if not firetv_host and base:
        ft_cfg = _read_json(base / "firetv.json", {})
        if isinstance(ft_cfg, dict):
            firetv_host = str(ft_cfg.get("host") or "").strip()

    devices: list[dict[str, Any]] = [
        {
            "id": "avr-main",
            "name": "Denon AVR",
            "type": "denon",
            "enabled": True,
            "config": {"entity_id": denon_entity},
        },
        {
            "id": "tv-main",
            "name": "LG TV",
            "type": "lg_webos",
            "enabled": True,
            "config": {
                "entity_id": lg_entity,
                "screen_on_entity": role("LG_SCREEN_ON", "lg_screen_on"),
                "screen_off_entity": role("LG_SCREEN_OFF", "lg_screen_off"),
                "uc_player_entity": role("LG_UC_PLAYER", "lg_uc_player"),
            },
        },
        {
            "id": "sky-main",
            "name": "Sky Q",
            "type": "sky",
            "enabled": True,
            "config": {"entity_id": sky_entity},
        },
        {
            "id": "appletv-main",
            "name": "Apple TV",
            "type": "appletv",
            "enabled": True,
            "config": {
                "entity_id": appletv_entity,
                "remote_entity_id": appletv_remote,
            },
        },
        {
            "id": "ps5-main",
            "name": "PlayStation 5",
            "type": "ps5",
            "enabled": True,
            "config": {"entity_id": ps5_entity, "service_url": "http://127.0.0.1:8456"},
        },
        {
            "id": "bluray-main",
            "name": "Blu-ray",
            "type": "bluray_ir",
            "enabled": True,
            "config": {
                "entity_id": bluray_entity,
                "ub820_remote": role("UB820_REMOTE", "ub820_remote"),
                "panasonic3_remote": role("PANASONIC3_REMOTE", "panasonic3_remote"),
            },
        },
        {
            "id": "firetv-main",
            "name": "Amazon Stick",
            "type": "firetv",
            "enabled": True,
            "config": {"host": firetv_host},
        },
        {
            "id": "avs3-main",
            "name": "AVS-3 HDMI Switch",
            "type": "hdmi_switch_ir",
            "enabled": True,
            "config": {
                "format": "pronto",
                "codes": dict(DEFAULT_AVS3_IR_PRONTO),
                "aliases": dict(DEFAULT_AVS3_INPUT_ALIASES),
                "dock": "",
            },
        },
    ]

    for idx, dock_host in enumerate(docks, 1):
        devices.append({
            "id": f"dock-{idx}",
            "name": f"IR Dock {idx}",
            "type": "dock_ir",
            "enabled": True,
            "config": {"host": dock_host},
        })

    lights = _parse_lights_env(env_map.get("LIGHTS") or "")
    if isinstance(layout, dict) and isinstance(layout.get("lights"), list) and layout["lights"]:
        lights = [
            {
                "entity_id": str(item.get("id") or "").strip(),
                "label": str(item.get("label") or item.get("id") or "").strip(),
                "wide": bool(item.get("wide", False)),
            }
            for item in layout["lights"]
            if isinstance(item, dict) and item.get("id")
        ]

    for idx, light in enumerate(lights, 1):
        devices.append({
            "id": f"ha-light-{idx}",
            "name": light["label"],
            "type": "ha_entity",
            "enabled": True,
            "config": {"entity_id": light["entity_id"]},
        })

    fallback_raw = _read_json(base / "fallback.json", {}) if base else {}
    fallback_start = fallback_raw if isinstance(fallback_raw, dict) else {}

    cache_raw = _read_json(base / "cache.json", {}) if base else {}
    cached_acts = cache_raw.get("activities") if isinstance(cache_raw, dict) else None
    source_acts = (
        cached_acts
        if isinstance(cached_acts, list) and cached_acts
        else [{"name": name, "entity_id": "", "icon": ""} for name in LEGACY_ACTIVITIES]
    )

    device_id_by_type = {
        "playstation": "ps5-main",
        "bluray": "bluray-main",
        "firetv": "firetv-main",
        "appletv": "appletv-main",
        "sky": "sky-main",
    }
    player_by_type = {
        "playstation": ps5_entity,
        "bluray": bluray_entity,
        "appletv": appletv_entity,
        "sky": sky_entity,
    }

    activities: list[dict[str, Any]] = []
    seen_names: dict[str, int] = {}
    for item in source_acts:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        seen_names[name] = seen_names.get(name, 0) + 1
        choice = name if seen_names[name] == 1 else f"{name} {seen_names[name]}"
        dev_type = _legacy_device_type(name, choice)
        start_steps = fallback_start.get(choice) or fallback_start.get(name) or []
        activities.append({
            "id": _slug(choice),
            "name": name,
            "choice": choice,
            "entity_id": str(item.get("entity_id") or "").strip(),
            "device_id": device_id_by_type.get(dev_type, ""),
            "device_type": dev_type,
            "volume_device_id": "avr-main",
            "player_entity_id": player_by_type.get(dev_type, ""),
            "icon": str(item.get("icon") or "").strip(),
            "start_steps": list(start_steps) if isinstance(start_steps, list) else [],
            "power_off_steps": _legacy_power_off_steps(name, choice),
            "direct_macros": _legacy_macros(name),
            "voice_target": "sky" if name in ("Sky Q", "Apple AirPlay", "HEOS") else "",
            "back_hold_target": "lg" if name in ("Sky Q", "Apple AirPlay", "HEOS") else "",
            "airplay_bridge": name == "Apple AirPlay",
            "keep_on_power_off": name == "PlayStation 5",
        })

    return normalize_room_config({
        "version": SCHEMA_VERSION,
        "migrated_from": "legacy-1.0.23",
        "room_name": "Living Room",
        "remote3": {
            "enabled": bool(remote_host),
            "host": remote_host,
            "mac": remote_mac,
        },
        "volume_device_id": "avr-main",
        "devices": devices,
        "activities": activities,
        "default_power_off_steps": [
            {"label": "lg-off", "device_id": "tv-main", "action": "lg_power_off"},
            {"label": "denon-off", "device_id": "avr-main", "action": "denon_power_off"},
        ],
        "lights": lights,
    })


def load_or_migrate(
    data_dir: Path | str,
    env: dict[str, str] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Load room-config.json, migrating legacy installs or creating clean defaults."""
    path = config_path(data_dir)
    if path.exists():
        raw = _read_json(path, None)
        if isinstance(raw, dict):
            return normalize_room_config(raw)

    if is_legacy_install(data_dir, env=env):
        cfg = build_legacy_room_config(data_dir=data_dir, env=env)
    else:
        cfg = default_room_config()

    if persist:
        try:
            _write_json(path, cfg)
        except Exception:
            pass
    return cfg


def save_room_config(data_dir: Path | str, raw: dict[str, Any]) -> dict[str, Any]:
    cfg = normalize_room_config(raw)
    _write_json(config_path(data_dir), cfg)
    return cfg


def public_room_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a copy safe for HTTP responses (redacts secret keys)."""
    clean = normalize_room_config(cfg)
    for dev in clean["devices"]:
        dev_cfg = dev.get("config") or {}
        dev["config"] = {
            k: ("***" if k.lower() in SECRET_CONFIG_KEYS and v else v)
            for k, v in dev_cfg.items()
        }
    return clean


# ---------------------------------------------------------------------------
# Lookup helpers used by server.py and drivers
# ---------------------------------------------------------------------------

def get_device(cfg: dict[str, Any], device_id: str) -> dict[str, Any] | None:
    if not device_id:
        return None
    for dev in cfg.get("devices") or []:
        if dev.get("id") == device_id and dev.get("enabled", True):
            return dev
    return None


def get_devices_by_type(cfg: dict[str, Any], device_type: str) -> list[dict[str, Any]]:
    wanted = str(device_type or "").strip().lower()
    return [
        dev for dev in (cfg.get("devices") or [])
        if dev.get("enabled", True) and str(dev.get("type") or "").lower() == wanted
    ]


def find_activity_config(
    cfg: dict[str, Any],
    name: str = "",
    choice: str = "",
    entity_id: str = "",
) -> dict[str, Any] | None:
    acts = cfg.get("activities") or []
    if entity_id:
        for act in acts:
            if act.get("entity_id") == entity_id:
                return act
    if choice:
        for act in acts:
            if act.get("choice") == choice:
                return act
        # Also match by id
        for act in acts:
            if act.get("id") == choice:
                return act
    if name:
        for act in acts:
            if act.get("choice") == name:
                return act
        for act in acts:
            if act.get("name") == name:
                return act
        for act in acts:
            if act.get("id") == name:
                return act
    return None


def resolve_activity_device_type(
    cfg: dict[str, Any],
    name: str = "",
    choice: str = "",
    entity_id: str = "",
) -> str:
    act = find_activity_config(cfg, name=name, choice=choice, entity_id=entity_id)
    if act:
        if act.get("device_type"):
            return str(act["device_type"])
        dev = get_device(cfg, act.get("device_id") or "")
        if dev:
            dtype = str(dev.get("type") or "")
            if dtype == "ps5":
                return "playstation"
            if dtype == "bluray_ir":
                return "bluray"
            return dtype
        return ""
    return ""


def resolve_activity_device(
    cfg: dict[str, Any],
    name: str = "",
    choice: str = "",
    entity_id: str = "",
) -> dict[str, Any] | None:
    act = find_activity_config(cfg, name=name, choice=choice, entity_id=entity_id)
    if not act:
        return None
    dev = get_device(cfg, act.get("device_id") or "")
    if dev:
        return dev
    dtype = act.get("device_type") or ""
    if dtype:
        type_map = {"playstation": "ps5", "bluray": "bluray_ir"}
        matches = get_devices_by_type(cfg, type_map.get(dtype, dtype))
        return matches[0] if matches else None
    return None


def resolve_volume_device(
    cfg: dict[str, Any],
    name: str = "",
    choice: str = "",
    entity_id: str = "",
) -> dict[str, Any] | None:
    act = find_activity_config(cfg, name=name, choice=choice, entity_id=entity_id)
    if act and act.get("volume_device_id"):
        dev = get_device(cfg, act["volume_device_id"])
        if dev:
            return dev
    if cfg.get("volume_device_id"):
        dev = get_device(cfg, cfg["volume_device_id"])
        if dev:
            return dev
    denons = get_devices_by_type(cfg, "denon")
    if denons:
        return denons[0]
    return None


def resolve_hdmi_switch(cfg: dict[str, Any], switch_id: str = "") -> dict[str, Any] | None:
    if switch_id:
        dev = get_device(cfg, switch_id)
        if dev:
            return dev
    switches = get_devices_by_type(cfg, "hdmi_switch_ir")
    return switches[0] if switches else None


def resolve_power_off_steps(
    cfg: dict[str, Any],
    name: str = "",
    choice: str = "",
    entity_id: str = "",
) -> list[dict[str, Any]]:
    act = find_activity_config(cfg, name=name, choice=choice, entity_id=entity_id)
    if act and act.get("power_off_steps") is not None:
        return list(act["power_off_steps"])
    return list(cfg.get("default_power_off_steps") or [])
