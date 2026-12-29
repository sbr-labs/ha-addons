"""Unfolded Circle Remote 3 external integration WebSocket server for Fire TV.

Exposes the add-on's single shared Fire TV controller as a native Remote 3
integration over WebSocket + mDNS (_uc-integration._tcp.local.), so one PIN
pairing covers both the iPhone app and the Remote 3 handset.

Zero background polling.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
from typing import Any, Callable, Optional

import firetv_direct

DRIVER_ID = "living_room_firetv"
DRIVER_VERSION = "1.0.0"
ENTITY_ID = "firetv_living_room"
DEFAULT_PORT = 9095

SIMPLE_COMMANDS = [
    "DPAD_UP",
    "DPAD_DOWN",
    "DPAD_LEFT",
    "DPAD_RIGHT",
    "SELECT",
    "BACK",
    "HOME",
    "MENU",
    "PLAY_PAUSE",
    "PLAY",
    "PAUSE",
    "REWIND",
    "FAST_FORWARD",
    "POWER",
    "POWER_ON",
    "POWER_OFF",
    "SLEEP",
]

BUTTON_MAPPING = [
    {"button": "DPAD_UP", "short_press": {"cmd_id": "DPAD_UP"}},
    {"button": "DPAD_DOWN", "short_press": {"cmd_id": "DPAD_DOWN"}},
    {"button": "DPAD_LEFT", "short_press": {"cmd_id": "DPAD_LEFT"}},
    {"button": "DPAD_RIGHT", "short_press": {"cmd_id": "DPAD_RIGHT"}},
    {"button": "DPAD_MIDDLE", "short_press": {"cmd_id": "SELECT"}},
    {"button": "BACK", "short_press": {"cmd_id": "BACK"}},
    {"button": "HOME", "short_press": {"cmd_id": "HOME"}},
    {"button": "MENU", "short_press": {"cmd_id": "MENU"}},
    {"button": "PLAY", "short_press": {"cmd_id": "PLAY_PAUSE"}},
    {"button": "PREV", "short_press": {"cmd_id": "REWIND"}},
    {"button": "NEXT", "short_press": {"cmd_id": "FAST_FORWARD"}},
    {"button": "POWER", "short_press": {"cmd_id": "POWER"}},
]

UI_PAGES = [
    {
        "page_id": "firetv_main",
        "name": "Fire TV",
        "grid": {"width": 4, "height": 5},
        "items": [
            {"type": "icon", "icon": "uc:up-arrow", "location": {"x": 1, "y": 0}, "command": {"cmd_id": "DPAD_UP"}},
            {"type": "icon", "icon": "uc:left-arrow", "location": {"x": 0, "y": 1}, "command": {"cmd_id": "DPAD_LEFT"}},
            {"type": "text", "text": "OK", "location": {"x": 1, "y": 1}, "command": {"cmd_id": "SELECT"}},
            {"type": "icon", "icon": "uc:right-arrow", "location": {"x": 2, "y": 1}, "command": {"cmd_id": "DPAD_RIGHT"}},
            {"type": "icon", "icon": "uc:down-arrow", "location": {"x": 1, "y": 2}, "command": {"cmd_id": "DPAD_DOWN"}},
            {"type": "text", "text": "Home", "location": {"x": 3, "y": 0}, "command": {"cmd_id": "HOME"}},
            {"type": "text", "text": "Back", "location": {"x": 3, "y": 1}, "command": {"cmd_id": "BACK"}},
            {"type": "text", "text": "Menu", "location": {"x": 3, "y": 2}, "command": {"cmd_id": "MENU"}},
            {"type": "icon", "icon": "uc:bw", "location": {"x": 0, "y": 3}, "command": {"cmd_id": "REWIND"}},
            {"type": "icon", "icon": "uc:play", "location": {"x": 1, "y": 3}, "command": {"cmd_id": "PLAY_PAUSE"}},
            {"type": "icon", "icon": "uc:fw", "location": {"x": 2, "y": 3}, "command": {"cmd_id": "FAST_FORWARD"}},
            {"type": "text", "text": "Wake", "location": {"x": 0, "y": 4}, "command": {"cmd_id": "POWER_ON"}},
            {"type": "text", "text": "Sleep", "location": {"x": 1, "y": 4}, "command": {"cmd_id": "POWER_OFF"}},
        ],
    }
]


def driver_metadata(port: int = DEFAULT_PORT) -> dict[str, Any]:
    return {
        "driver_id": DRIVER_ID,
        "name": {"en": "Living Room Fire TV"},
        "driver_url": f"ws://0.0.0.0:{port}",
        "version": DRIVER_VERSION,
        "min_core_api": "0.20.0",
        "icon": "uc:tv",
        "description": {"en": "Fast local Amazon Fire TV control shared with Living Room Remote."},
        "developer": {"name": "sbr-labs"},
        "home_page": "https://github.com/sbr-labs/ha-addons",
        "device_discovery": False,
        "setup_data_schema": {
            "title": {"en": "Living Room Fire TV"},
            "settings": [
                {
                    "id": "info",
                    "label": {"en": "Shared Fire TV Controller"},
                    "field": {
                        "label": {
                            "value": {
                                "en": "Uses the Living Room Remote add-on Fire TV pairing. Click Next to finish setup."
                            }
                        }
                    },
                }
            ],
        },
    }


def available_entities() -> list[dict[str, Any]]:
    return [
        {
            "entity_id": ENTITY_ID,
            "entity_type": "remote",
            "name": {"en": "Amazon Fire Stick"},
            "features": ["on_off", "toggle", "send_cmd"],
            "attributes": {"state": "ON"},
            "options": {
                "simple_commands": list(SIMPLE_COMMANDS),
                "button_mapping": list(BUTTON_MAPPING),
                "user_interface": {"pages": list(UI_PAGES)},
            },
        }
    ]


def entity_states() -> list[dict[str, Any]]:
    return [
        {
            "entity_id": ENTITY_ID,
            "entity_type": "remote",
            "attributes": {"state": "ON"},
        }
    ]


class UCFireTVServer:
    """Lightweight Unfolded Circle Integration API WebSocket server."""

    def __init__(
        self,
        port: Optional[int] = None,
        command_runner: Optional[Callable[[str], dict[str, Any]]] = None,
        log_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.port = int(port if port is not None else (os.environ.get("UC_FIRETV_PORT") or DEFAULT_PORT))
        self._run_command = command_runner or firetv_direct.send_key
        self._log = log_fn or (lambda _msg: None)
        self._clients: set[Any] = set()
        self._subscribed: set[str] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._zc: Any = None

    def _resp(self, req_id: int, msg: str, msg_data: Any = None, code: int = 200) -> dict[str, Any]:
        return {
            "kind": "resp",
            "req_id": req_id,
            "code": int(code),
            "msg": msg,
            "msg_data": msg_data if msg_data is not None else {},
        }

    def _event(self, msg: str, msg_data: dict[str, Any], cat: str = "DEVICE") -> dict[str, Any]:
        return {
            "kind": "event",
            "msg": msg,
            "msg_data": msg_data,
            "cat": cat,
        }

    async def handle_message(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Process one incoming UC JSON message and return outgoing messages."""
        kind = data.get("kind")
        msg = str(data.get("msg") or "")
        req_id = data.get("id")
        msg_data = data.get("msg_data") if isinstance(data.get("msg_data"), dict) else {}

        if kind == "event":
            if msg in ("connect", "exit_standby"):
                return [self._event("device_state", {"state": "CONNECTED"}, "DEVICE")]
            return []

        if kind != "req" or req_id is None:
            return []

        if msg == "get_driver_version":
            return [
                self._resp(
                    req_id,
                    "driver_version",
                    {"name": "Living Room Fire TV", "version": {"api": "0.20.0", "driver": DRIVER_VERSION}},
                )
            ]

        if msg == "get_driver_metadata":
            return [self._resp(req_id, "driver_metadata", driver_metadata(self.port))]

        if msg == "get_device_state":
            return [self._resp(req_id, "device_state", {"state": "CONNECTED"})]

        if msg == "get_available_entities":
            return [self._resp(req_id, "available_entities", {"available_entities": available_entities()})]

        if msg == "get_entity_states":
            return [self._resp(req_id, "entity_states", entity_states())]

        if msg == "subscribe_events":
            for eid in msg_data.get("entity_ids") or []:
                self._subscribed.add(str(eid))
            return [self._resp(req_id, "result", {})]

        if msg == "unsubscribe_events":
            for eid in msg_data.get("entity_ids") or []:
                self._subscribed.discard(str(eid))
            return [self._resp(req_id, "result", {})]

        if msg in ("setup_driver", "set_driver_user_data"):
            return [
                self._resp(req_id, "result", {}),
                self._event("driver_setup_change", {"event_type": "STOP", "state": "OK"}, "DEVICE"),
            ]

        if msg == "entity_command":
            entity_id = str(msg_data.get("entity_id") or "")
            cmd_id = str(msg_data.get("cmd_id") or "")
            params = msg_data.get("params") if isinstance(msg_data.get("params"), dict) else {}
            if entity_id != ENTITY_ID:
                return [self._resp(req_id, "result", {}, code=404)]
            target_cmd = self._resolve_entity_command(cmd_id, params)
            if not target_cmd:
                return [self._resp(req_id, "result", {}, code=400)]
            loop = asyncio.get_running_loop()
            res = await loop.run_in_executor(None, self._run_command, target_cmd)
            ok = isinstance(res, dict) and bool(res.get("ok"))
            return [self._resp(req_id, "result", {}, code=200 if ok else 503)]

        return [self._resp(req_id, "result", {}, code=501)]

    @staticmethod
    def _resolve_entity_command(cmd_id: str, params: dict[str, Any]) -> str:
        lower = cmd_id.strip().lower()
        if lower in ("on", "remote.on"):
            return "power_on"
        if lower in ("off", "remote.off"):
            return "power_off"
        if lower in ("toggle", "remote.toggle"):
            return "power"
        if lower in ("send_cmd", "remote.send_cmd"):
            return firetv_direct.normalize_command(str(params.get("command") or ""))
        return firetv_direct.normalize_command(cmd_id)

    async def _ws_handler(self, websocket) -> None:
        self._clients.add(websocket)
        try:
            await websocket.send(json.dumps(self._resp(0, "authentication", {}, code=200)))
            async for raw in websocket:
                if not isinstance(raw, str):
                    continue
                try:
                    data = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                replies = await self.handle_message(data)
                for reply in replies:
                    await websocket.send(json.dumps(reply))
        except Exception:
            pass
        finally:
            self._clients.discard(websocket)

    def _register_mdns(self, address: str) -> None:
        try:
            from zeroconf import ServiceInfo, Zeroconf

            info = ServiceInfo(
                "_uc-integration._tcp.local.",
                f"{DRIVER_ID}._uc-integration._tcp.local.",
                addresses=[socket.inet_aton(address)],
                port=self.port,
                properties={
                    "name": "Living Room Fire TV",
                    "ver": DRIVER_VERSION,
                    "developer": "sbr-labs",
                },
                server=f"{socket.gethostname().split('.')[0]}.local.",
            )
            zc = Zeroconf()
            zc.register_service(info)
            self._zc = zc
            self._log(f"uc firetv mdns advertised on port {self.port}")
        except Exception:
            self._log("uc firetv mdns unavailable")

    def start(self, local_ip: Optional[str] = None, advertise_mdns: bool = True) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        if advertise_mdns and local_ip:
            self._register_mdns(local_ip)

        def runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            self._stop_event = asyncio.Event()

            async def serve() -> None:
                import websockets

                async with websockets.serve(self._ws_handler, "0.0.0.0", self.port):
                    self._log(f"uc firetv integration listening on {self.port}")
                    assert self._stop_event is not None
                    await self._stop_event.wait()

            try:
                loop.run_until_complete(serve())
            except Exception:
                self._log("uc firetv integration stopped with error")
            finally:
                loop.close()

        self._thread = threading.Thread(target=runner, name="uc-firetv-ws", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if self._loop and self._stop_event:
            try:
                self._loop.call_soon_threadsafe(self._stop_event.set)
            except Exception:
                pass
        if self._zc is not None:
            try:
                self._zc.close()
            except Exception:
                pass
            self._zc = None


_SERVER: Optional[UCFireTVServer] = None


def start_server(local_ip: Optional[str] = None, log_fn: Optional[Callable[[str], None]] = None) -> UCFireTVServer:
    global _SERVER
    if _SERVER is None:
        _SERVER = UCFireTVServer(log_fn=log_fn)
    _SERVER.start(local_ip=local_ip, advertise_mdns=True)
    return _SERVER


def stop_server() -> None:
    if _SERVER is not None:
        _SERVER.stop()
