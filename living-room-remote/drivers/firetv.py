"""Direct Amazon Fire TV driver wrapping firetv_direct.py."""

from __future__ import annotations

from typing import Any

import firetv_direct
from drivers.base import DeviceDriver


class FireTVDriver(DeviceDriver):
    driver_type = "firetv"
    display_name = "Amazon Fire TV"
    supports_pairing = True
    supports_volume = False

    @classmethod
    def discover(cls, context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        ctx = context or {}
        found: list[dict[str, Any]] = []
        ha_states_fn = ctx.get("ha_states")
        if callable(ha_states_fn):
            for rec in ha_states_fn() or []:
                eid = str(rec.get("entity_id") or "")
                if not eid.startswith("media_player."):
                    continue
                attrs = rec.get("attributes") or {}
                text = f"{eid} {attrs.get('friendly_name', '')}".lower()
                if any(w in text for w in ("fire", "aftv", "amazon")):
                    found.append({
                        "type": cls.driver_type,
                        "name": str(attrs.get("friendly_name") or eid),
                        "config": {"entity_id": eid},
                        "source": "home_assistant",
                    })
        st = firetv_direct.status()
        if st.get("host"):
            found.append({
                "type": cls.driver_type,
                "name": "Configured Fire TV",
                "config": {"host": st["host"]},
                "source": "saved_config",
            })
        return found

    def _uses_custom_host(self) -> bool:
        dev_host = str(self.config.get("host") or "").strip()
        if not dev_host:
            return False
        default_host = str(firetv_direct.load_config().get("host") or "").strip()
        return bool(default_host and dev_host != default_host)

    def pair(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        p = params or {}
        action = str(p.get("action") or "start").strip().lower()
        host = str(p.get("host") or self.config.get("host") or "").strip() or None
        if action in ("confirm", "verify"):
            pin = str(p.get("pin") or "").strip()
            if not pin:
                return {"ok": False, "paired": False, "device_id": self.device_id, "error": "PIN is required."}
            res = firetv_direct.pair_confirm(pin)
            res["device_id"] = self.device_id
            return res
        if action == "adb":
            res = firetv_direct.adb_pair(host=host)
            res["device_id"] = self.device_id
            return res
        friendly = str(p.get("friendly_name") or self.device_name or "Living Room Remote")
        wake = bool(p.get("wake", True))
        res = firetv_direct.pair_start(host=host, friendly_name=friendly, wake=wake)
        res["device_id"] = self.device_id
        return res

    def send_command(self, command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cmd = str(command or "").strip()
        if not cmd:
            return {"ok": False, "path": "firetv", "device_id": self.device_id, "error": "Missing command."}
        if self._uses_custom_host():
            # Multi-Fire-TV support: talk directly to this device's own host
            host = str(self.config.get("host") or "").strip()
            port = int(self.config.get("port") or firetv_direct.DEFAULT_REST_PORT)
            token = str(self.config.get("token") or "")
            client = firetv_direct.FireTVRestClient(host, port=port, token=token)
            try:
                ok = client.send_command(cmd)
            finally:
                client.close()
            return {"ok": bool(ok), "path": "firetv_rest", "device_id": self.device_id, "command": cmd}
        res = firetv_direct.send_key(cmd)
        if isinstance(res, dict):
            res.setdefault("device_id", self.device_id)
            return res
        return {"ok": bool(res), "path": "firetv", "device_id": self.device_id}

    def status(self) -> dict[str, Any]:
        if self._uses_custom_host():
            return {
                "ok": True,
                "online": bool(self.config.get("host")),
                "device_id": self.device_id,
                "type": self.driver_type,
                "name": self.device_name,
                "paired": bool(self.config.get("token")),
            }
        st = firetv_direct.status()
        return {
            "ok": True,
            "online": bool(st.get("host")),
            "device_id": self.device_id,
            "type": self.driver_type,
            "name": self.device_name,
            "paired": bool(st.get("paired")),
            "transport": st.get("mode") or "auto",
            "adb_connected": bool(st.get("adb_connected")),
        }
