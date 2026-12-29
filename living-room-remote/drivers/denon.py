"""Direct Denon / Marantz / HEOS AVR driver."""

from __future__ import annotations

import socket
import urllib.request
from typing import Any

import direct_control
import direct_now
from drivers.base import DeviceDriver


def _denon_http_cmd(host: str, cmd: str, timeout: float = 2.0) -> bool:
    if not host or not cmd:
        return False
    url = f"http://{host}:8080/goform/formiPhoneAppDirect.xml?{cmd}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


class DenonDriver(DeviceDriver):
    driver_type = "denon"
    display_name = "Denon / HEOS AVR"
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
                if not eid.startswith("media_player."):
                    continue
                attrs = rec.get("attributes") or {}
                text = f"{eid} {attrs.get('friendly_name', '')}".lower()
                if any(w in text for w in ("denon", "marantz", "heos", "avr")):
                    found.append({
                        "type": cls.driver_type,
                        "name": str(attrs.get("friendly_name") or eid),
                        "config": {"entity_id": eid},
                        "source": "home_assistant",
                    })
        return found

    def pair(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "ok": True,
            "paired": True,
            "device_id": self.device_id,
            "message": "Denon / HEOS does not require pairing.",
        }

    def _host(self) -> str:
        return str(self.config.get("host") or "").strip()

    def _entity_id(self) -> str:
        return str(self.config.get("entity_id") or "").strip()

    def send_command(self, command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cmd = str(command or "").strip().lower()
        p = params or {}
        host = self._host()
        ha_service = self.context.get("ha_service")
        entity_id = self._entity_id()

        if cmd in ("volume_up", "volume_down", "mute"):
            btn = cmd.upper()
            if host:
                raw = {"VOLUME_UP": "MVUP", "VOLUME_DOWN": "MVDOWN", "MUTE": "MUON"}[btn]
                if btn == "MUTE":
                    # Toggle mute via direct HTTP if caller did not specify state
                    st = self.status()
                    raw = "MUOFF" if st.get("muted") is True else "MUON"
                ok = _denon_http_cmd(host, raw)
                if ok:
                    return {"ok": True, "path": "denon", "device_id": self.device_id}
            else:
                denon_vol_fn = self.context.get("denon_volume")
                if callable(denon_vol_fn):
                    res = denon_vol_fn(btn)
                    if isinstance(res, dict):
                        res.setdefault("device_id", self.device_id)
                        return res
                if direct_now.send_denon_button(btn):
                    return {"ok": True, "path": "denon", "device_id": self.device_id}
            if callable(ha_service) and entity_id:
                if btn == "VOLUME_UP":
                    return {"ok": bool(ha_service("media_player", "volume_up", entity_id)), "path": "denon", "device_id": self.device_id}
                if btn == "VOLUME_DOWN":
                    return {"ok": bool(ha_service("media_player", "volume_down", entity_id)), "path": "denon", "device_id": self.device_id}
                st = self.status()
                muted = st.get("muted")
                if isinstance(muted, bool):
                    return {"ok": bool(ha_service("media_player", "volume_mute", entity_id, {"is_volume_muted": not muted})), "path": "denon", "device_id": self.device_id}
            return {"ok": False, "path": "denon", "device_id": self.device_id, "error": "Receiver did not accept volume command."}

        if cmd in ("audyssey_on", "audyssey_off", "audyssey_toggle", "audyssey"):
            mode = "on" if cmd.endswith("_on") else "off" if cmd.endswith("_off") else "toggle"
            ok = bool(direct_control.denon_audyssey(mode))
            return {"ok": ok, "path": "denon", "device_id": self.device_id}

        if cmd in ("power_on", "on"):
            ok = _denon_http_cmd(host, "PWON") if host else bool(direct_control.denon_power_on())
            return {"ok": ok, "path": "denon", "device_id": self.device_id}

        if cmd in ("power_off", "off", "denon_power_off"):
            ok = _denon_http_cmd(host, "PWSTANDBY") if host else bool(direct_control.denon_power_off())
            return {"ok": ok, "path": "denon", "device_id": self.device_id}

        if cmd in ("denon_mute", "mute_on"):
            ok = _denon_http_cmd(host, "MUON") if host else bool(direct_control.denon_mute())
            return {"ok": ok, "path": "denon", "device_id": self.device_id}

        if cmd in ("denon_dim_off", "dim_off"):
            ok = _denon_http_cmd(host, "DIM OFF") if host else bool(direct_control.denon_dim_off())
            return {"ok": ok, "path": "denon", "device_id": self.device_id}

        if cmd == "input":
            src = str(p.get("input") or p.get("source") or "").strip()
            ok = _denon_http_cmd(host, src) if (host and src.startswith("SI")) else bool(direct_control.denon_input(src))
            return {"ok": ok, "path": "denon", "device_id": self.device_id}

        return {"ok": False, "path": "denon", "device_id": self.device_id, "error": f"Unsupported Denon command: {command}"}

    def status(self) -> dict[str, Any]:
        host = self._host()
        if host:
            try:
                socket.create_connection((host, 8080), timeout=0.6).close()
                online = True
            except Exception:
                online = False
            return {
                "ok": True,
                "online": online,
                "device_id": self.device_id,
                "type": self.driver_type,
                "name": self.device_name,
            }
        snap = None
        try:
            snap = direct_now.denon_snapshot() if hasattr(direct_now, "denon_snapshot") else direct_now.denon_now()
        except Exception:
            snap = None
        if isinstance(snap, dict) and snap:
            return {
                "ok": True,
                "online": True,
                "device_id": self.device_id,
                "type": self.driver_type,
                "name": self.device_name,
                "state": snap.get("state") or "unknown",
                "volume": snap.get("volume"),
                "muted": snap.get("muted"),
            }
        ha_state = self.context.get("ha_state")
        if callable(ha_state) and self._entity_id():
            rec = ha_state(self._entity_id()) or {}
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
