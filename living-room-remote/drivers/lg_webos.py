"""Direct LG webOS television driver."""

from __future__ import annotations

from typing import Any

import direct_control
import direct_now
from drivers.base import DeviceDriver


class LGWebOSDriver(DeviceDriver):
    driver_type = "lg_webos"
    display_name = "LG webOS TV"
    supports_pairing = True
    supports_volume = True

    @classmethod
    def discover(cls, context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        ctx = context or {}
        ha_states_fn = ctx.get("ha_states")
        found: list[dict[str, Any]] = []
        if callable(ha_states_fn):
            for rec in ha_states_fn() or []:
                eid = str(rec.get("entity_id") or "")
                if not eid.startswith("media_player."):
                    continue
                attrs = rec.get("attributes") or {}
                text = f"{eid} {attrs.get('friendly_name', '')}".lower()
                if any(w in text for w in ("lg", "webos", "oled")):
                    found.append({
                        "type": cls.driver_type,
                        "name": str(attrs.get("friendly_name") or eid),
                        "config": {"entity_id": eid},
                        "source": "home_assistant",
                    })
        return found

    def pair(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        p = params or {}
        key = str(p.get("client_key") or self.config.get("client_key") or "").strip()
        if key:
            return {
                "ok": True,
                "paired": True,
                "device_id": self.device_id,
                "message": "LG webOS client key configured.",
            }
        host, existing_key = direct_control.lg_config()
        if host and existing_key:
            return {
                "ok": True,
                "paired": True,
                "device_id": self.device_id,
                "message": "LG webOS paired via Home Assistant integration.",
            }
        return {
            "ok": False,
            "paired": False,
            "device_id": self.device_id,
            "message": "Add the LG webOS TV in Home Assistant or supply a client_key to pair.",
        }

    def send_command(self, command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cmd = str(command or "").strip().lower()
        p = params or {}
        ha_service = self.context.get("ha_service")
        entity_id = str(self.config.get("entity_id") or "").strip()

        if cmd in ("power_on", "on"):
            ok = bool(direct_control.lg_power_on())
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd in ("power_off", "off", "lg_power_off"):
            ok = bool(direct_control.lg_power_off())
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "screen_on":
            ok = bool(direct_control.lg_screen(True))
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "screen_off":
            ok = bool(direct_control.lg_screen(False))
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "channel_up":
            ok = bool(direct_control.lg_channel(True))
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "channel_down":
            ok = bool(direct_control.lg_channel(False))
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "input":
            inp = str(p.get("input_id") or p.get("input") or "").strip()
            ok = bool(direct_control.lg_input(inp)) if inp else False
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "launch":
            app_id = str(p.get("app_id") or "").strip()
            ok = bool(direct_control.lg_launch(app_id)) if app_id else False
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "button":
            btn = str(p.get("name") or p.get("button") or "").strip()
            ok = bool(direct_control.lg_button(btn)) if btn else False
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "volume_up":
            ok = bool(direct_control.lg_request("ssap://audio/volumeUp"))
            if not ok and callable(ha_service) and entity_id:
                ok = bool(ha_service("media_player", "volume_up", entity_id))
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "volume_down":
            ok = bool(direct_control.lg_request("ssap://audio/volumeDown"))
            if not ok and callable(ha_service) and entity_id:
                ok = bool(ha_service("media_player", "volume_down", entity_id))
            return {"ok": ok, "path": "lg", "device_id": self.device_id}
        if cmd == "mute":
            # Toggle mute via SSAP audio status or HA fallback
            muted = None
            audio = direct_control.lg_call("ssap://audio/getStatus") or {}
            if isinstance(audio, dict) and isinstance(audio.get("mute"), bool):
                muted = audio["mute"]
            if muted is not None:
                ok = bool(direct_control.lg_request("ssap://audio/setMute", {"mute": not muted}))
                return {"ok": ok, "path": "lg", "device_id": self.device_id}
            if callable(ha_service) and entity_id:
                ha_state = self.context.get("ha_state")
                rec = ha_state(entity_id) if callable(ha_state) else None
                cur = (rec or {}).get("attributes", {}).get("is_volume_muted")
                if isinstance(cur, bool):
                    return {"ok": bool(ha_service("media_player", "volume_mute", entity_id, {"is_volume_muted": not cur})), "path": "lg", "device_id": self.device_id}
            return {"ok": False, "path": "lg", "device_id": self.device_id, "error": "TV mute state is unknown."}

        return {"ok": False, "path": "lg", "device_id": self.device_id, "error": f"Unsupported LG webOS command: {command}"}

    def status(self) -> dict[str, Any]:
        snap = None
        try:
            snap = direct_now.lg_now()
        except Exception:
            snap = None
        if isinstance(snap, dict) and snap:
            return {
                "ok": True,
                "online": True,
                "device_id": self.device_id,
                "type": self.driver_type,
                "name": self.device_name,
                "state": snap.get("state") or "on",
                "source": snap.get("source") or "",
            }
        ha_state = self.context.get("ha_state")
        entity_id = str(self.config.get("entity_id") or "").strip()
        if callable(ha_state) and entity_id:
            rec = ha_state(entity_id) or {}
            if rec:
                return {
                    "ok": True,
                    "online": rec.get("state") not in (None, "unavailable", "unknown"),
                    "device_id": self.device_id,
                    "type": self.driver_type,
                    "name": self.device_name,
                    "state": rec.get("state"),
                }
        return {
            "ok": True,
            "online": False,
            "device_id": self.device_id,
            "type": self.driver_type,
            "name": self.device_name,
            "state": "unavailable",
        }
