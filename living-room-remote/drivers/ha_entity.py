"""Generic Home Assistant driver for lights, scenes, switches, and media players."""

from __future__ import annotations

from typing import Any

from drivers.base import DeviceDriver

DISCOVER_DOMAINS = ("light", "scene", "switch", "media_player", "remote", "script", "button", "input_button")


class HomeAssistantDriver(DeviceDriver):
    driver_type = "ha_entity"
    display_name = "Home Assistant Entity"
    supports_pairing = False
    supports_volume = True

    @classmethod
    def discover(cls, context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        ctx = context or {}
        ha_states_fn = ctx.get("ha_states")
        found: list[dict[str, Any]] = []
        if callable(ha_states_fn):
            for rec in ha_states_fn() or []:
                eid = str(rec.get("entity_id") or "")
                domain = eid.split(".", 1)[0] if "." in eid else ""
                if domain not in DISCOVER_DOMAINS:
                    continue
                attrs = rec.get("attributes") or {}
                found.append({
                    "type": cls.driver_type,
                    "name": str(attrs.get("friendly_name") or eid),
                    "domain": domain,
                    "config": {"entity_id": eid},
                    "source": "home_assistant",
                })
        return found

    def pair(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "ok": True,
            "paired": True,
            "device_id": self.device_id,
            "message": "Home Assistant entities use the add-on's Supervisor API token.",
        }

    def send_command(self, command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        ha_service = self.context.get("ha_service")
        ha_state = self.context.get("ha_state")
        entity_id = str((params or {}).get("entity_id") or self.config.get("entity_id") or "").strip()
        if not entity_id or "." not in entity_id:
            return {"ok": False, "path": "ha_entity", "device_id": self.device_id, "error": "Entity ID is not configured."}
        if not callable(ha_service):
            return {"ok": False, "path": "ha_entity", "device_id": self.device_id, "error": "Home Assistant API is unavailable."}

        domain = entity_id.split(".", 1)[0]
        cmd = str(command or "").strip().lower()
        extra = dict((params or {}).get("data") or {})

        if cmd in ("toggle", ""):
            if domain == "scene":
                ok = bool(ha_service("scene", "turn_on", entity_id, extra or None))
                return {"ok": ok, "path": "ha_scene", "device_id": self.device_id, "entity": entity_id}
            if domain in ("button", "input_button"):
                ok = bool(ha_service(domain, "press", entity_id, extra or None))
                return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}
            rec = ha_state(entity_id) if callable(ha_state) else None
            svc = "turn_off" if (rec or {}).get("state") == "on" else "turn_on"
            ok = bool(ha_service(domain, svc, entity_id, extra or None))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        if cmd in ("turn_on", "on", "power_on"):
            ok = bool(ha_service(domain, "turn_on", entity_id, extra or None))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        if cmd in ("turn_off", "off", "power_off"):
            ok = bool(ha_service(domain, "turn_off", entity_id, extra or None))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        if cmd == "press":
            svc = "press" if domain in ("button", "input_button") else "turn_on"
            ok = bool(ha_service(domain, svc, entity_id, extra or None))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        if cmd in ("volume_up", "volume_down"):
            ok = bool(ha_service("media_player", cmd, entity_id, extra or None))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        if cmd == "mute":
            rec = ha_state(entity_id) if callable(ha_state) else None
            cur = (rec or {}).get("attributes", {}).get("is_volume_muted")
            target = (not cur) if isinstance(cur, bool) else True
            ok = bool(ha_service("media_player", "volume_mute", entity_id, {"is_volume_muted": target}))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        if "." in cmd:
            svc_domain, svc_name = cmd.split(".", 1)
            ok = bool(ha_service(svc_domain, svc_name, entity_id, extra or None))
            return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

        ok = bool(ha_service(domain, cmd, entity_id, extra or None))
        return {"ok": ok, "path": "ha_entity", "device_id": self.device_id, "entity": entity_id}

    def status(self) -> dict[str, Any]:
        ha_state = self.context.get("ha_state")
        entity_id = str(self.config.get("entity_id") or "").strip()
        rec = ha_state(entity_id) if (callable(ha_state) and entity_id) else None
        if isinstance(rec, dict) and rec:
            return {
                "ok": True,
                "online": rec.get("state") not in (None, "unavailable", "unknown"),
                "device_id": self.device_id,
                "type": self.driver_type,
                "name": self.device_name,
                "entity_id": entity_id,
                "state": rec.get("state"),
            }
        return {
            "ok": True,
            "online": False,
            "device_id": self.device_id,
            "type": self.driver_type,
            "name": self.device_name,
            "entity_id": entity_id,
            "state": "unavailable",
        }
