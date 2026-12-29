"""Direct Unfolded Circle Dock IR blaster driver (and IR HDMI switches)."""

from __future__ import annotations

from typing import Any

from drivers.base import DeviceDriver


class DockIRDriver(DeviceDriver):
    driver_type = "dock_ir"
    display_name = "IR via Dock"
    supports_pairing = True
    supports_volume = False

    @classmethod
    def discover(cls, context: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        ctx = context or {}
        docks = ctx.get("docks") or []
        found: list[dict[str, Any]] = []
        dock_alive_fn = ctx.get("dock_alive")
        for idx, host in enumerate(docks, 1):
            alive = bool(dock_alive_fn(host)) if callable(dock_alive_fn) else False
            found.append({
                "type": cls.driver_type,
                "name": f"IR Dock {idx}",
                "config": {"host": host},
                "online": alive,
                "source": "configured_docks",
            })
        return found

    def pair(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        p = params or {}
        host = str(p.get("host") or self.config.get("host") or "").strip()
        dock_alive_fn = self.context.get("dock_alive")
        if not host:
            return {"ok": False, "paired": False, "device_id": self.device_id, "error": "Dock host is required."}
        reachable = bool(dock_alive_fn(host)) if callable(dock_alive_fn) else True
        return {
            "ok": reachable,
            "paired": reachable,
            "device_id": self.device_id,
            "message": "Dock reachable." if reachable else "Dock did not respond on port 80.",
        }

    def send_command(self, command: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        p = params or {}
        cmd = str(command or "").strip()
        codes = self.config.get("codes") if isinstance(self.config.get("codes"), dict) else {}
        aliases = self.config.get("aliases") if isinstance(self.config.get("aliases"), dict) else {}
        fmt = str(p.get("format") or self.config.get("format") or "pronto").strip().lower()
        dock = p.get("dock") or self.config.get("dock") or self.config.get("host") or None

        # Direct raw code payload
        raw_code = str(p.get("code") or "").strip()
        if not raw_code and cmd:
            norm = cmd.strip().lower()
            mapped = aliases.get(norm) or cmd
            raw_code = str(codes.get(mapped) or codes.get(cmd) or codes.get(cmd.upper()) or "").strip()

        if raw_code:
            send_pronto = self.context.get("send_dock_pronto")
            if callable(send_pronto):
                res = send_pronto(raw_code, fmt=fmt, dock=dock, all_docks=(dock is None))
                if isinstance(res, tuple) and len(res) >= 2:
                    ok, detail = bool(res[0]), str(res[1])
                    dock_idx = res[2] if len(res) > 2 else None
                    return {"ok": ok, "path": "dock-ir", "device_id": self.device_id, "detail": "sent" if ok else detail, "dock_index": dock_idx}
                if isinstance(res, dict):
                    res.setdefault("device_id", self.device_id)
                    return res
            return {"ok": False, "path": "dock_ir", "device_id": self.device_id, "error": "Dock IR sender unavailable."}

        # Named learned IR command via dock_ir cache
        dock_ir_fn = self.context.get("dock_ir")
        if callable(dock_ir_fn) and cmd:
            allow_power = bool(p.get("allow_power", False))
            res = dock_ir_fn(cmd, allow_power=allow_power)
            if isinstance(res, dict):
                res.setdefault("device_id", self.device_id)
                return res
        return {"ok": False, "path": "dock_ir", "device_id": self.device_id, "error": f"Unknown IR command: {command}"}

    def status(self) -> dict[str, Any]:
        host = str(self.config.get("host") or self.config.get("dock") or "").strip()
        dock_alive_fn = self.context.get("dock_alive")
        if host and callable(dock_alive_fn):
            online = bool(dock_alive_fn(host))
        else:
            docks = self.context.get("docks") or []
            online = any(bool(dock_alive_fn(h)) for h in docks) if callable(dock_alive_fn) else False
        codes = self.config.get("codes") if isinstance(self.config.get("codes"), dict) else {}
        return {
            "ok": True,
            "online": online,
            "device_id": self.device_id,
            "type": self.device.get("type") or self.driver_type,
            "name": self.device_name,
            "commands": sorted(codes.keys()),
        }
