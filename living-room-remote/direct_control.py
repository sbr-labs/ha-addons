"""Direct living-room control for the Sky Q box, television, and receiver.

Hosts and the television pairing key are read from the Home Assistant config
already on the box. They are never logged.
"""

from __future__ import annotations

import base64
import json
import math
import os
import socket
import struct
import time
import urllib.request
from pathlib import Path

CONFIG = Path(os.environ.get("HA_CONFIG") or "/config")
SKY_COMMANDS = {
    "power": 0,
    "select": 1,
    "backup": 2,
    "dismiss": 2,
    "channelup": 6,
    "channeldown": 7,
    "help": 9,
    "search": 10,
    "home": 11,
    "i": 14,
    "up": 16,
    "down": 17,
    "left": 18,
    "right": 19,
    "red": 32,
    "green": 33,
    "yellow": 34,
    "blue": 35,
    "0": 48,
    "1": 49,
    "2": 50,
    "3": 51,
    "4": 52,
    "5": 53,
    "6": 54,
    "7": 55,
    "8": 56,
    "9": 57,
    "play": 64,
    "pause": 65,
    "stop": 66,
    "record": 67,
    "fastforward": 69,
    "rewind": 71,
    "sky": 241,
}
DENON_INPUTS = {
    "sky": "SIMPLAY",
    "playstation": "SIGAME",
    "tv": "SITV",
    "8k": "SI8K",
    "mac_pro": "SI8K",
}


def _entries():
    path = CONFIG / ".storage" / "core.config_entries"
    try:
        data = json.loads(path.read_text())
    except Exception:
        return []
    return (data.get("data") or {}).get("entries") or []


def _entry(domain):
    for entry in _entries():
        if entry.get("domain") == domain:
            return entry
    return {}


def sky_host():
    fallback = ""
    for entry in _entries():
        if entry.get("domain") != "skyq":
            continue
        data = entry.get("data") or {}
        host = str(data.get("host") or "").strip()
        name = str(data.get("name") or entry.get("title") or "")
        if not host:
            continue
        if name == "Sky Q":
            return host
        if "mini" not in name.lower() and not fallback:
            fallback = host
    return fallback


def denon_host():
    data = (_entry("denonavr").get("data") or {})
    return str(data.get("host") or "").strip()


def lg_config():
    data = (_entry("webostv").get("data") or {})
    return str(data.get("host") or "").strip(), str(data.get("client_secret") or "").strip()


def sky_standby():
    host = sky_host()
    if not host:
        return None
    try:
        with urllib.request.urlopen(f"http://{host}:9006/as/system/information", timeout=3) as resp:
            info = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None
    if not isinstance(info, dict):
        return None
    return bool(info.get("activeStandby"))


def sky_press(command):
    code = SKY_COMMANDS.get(str(command or "").lower())
    host = sky_host()
    if code is None or not host:
        return False
    press = bytearray([4, 1, 0, 0, 0, 0, int(math.floor(224 + (code / 16))), code % 16])
    release = bytearray(press)
    release[1] = 0
    try:
        client = socket.create_connection((host, 49160), timeout=3)
    except Exception:
        return False
    client.settimeout(3)
    try:
        deadline = time.time() + 3
        length = 12
        while time.time() < deadline:
            data = client.recv(1024)
            if len(data) < 24:
                client.sendall(data[:length])
                length = 1
                continue
            client.sendall(press)
            client.sendall(release)
            return True
    except Exception:
        return False
    finally:
        client.close()
    return False


def sky_turn_off():
    standby = sky_standby()
    if standby is True:
        return True
    if standby is None:
        return False
    return sky_press("power")


def sky_turn_on():
    standby = sky_standby()
    if standby is False:
        return True
    if standby is None:
        return False
    return sky_press("home") and sky_press("dismiss")


def denon_query(command):
    host = denon_host()
    command = str(command or "").strip().upper()
    if not host or not command:
        return ""
    try:
        sock = socket.create_connection((host, 23), timeout=2)
    except Exception:
        return ""
    sock.settimeout(1.5)
    try:
        sock.sendall((command + "\r").encode())
        buf = b""
        deadline = time.time() + 1.5
        prefix = command.split(" ", 1)[0][:5]
        while time.time() < deadline:
            try:
                chunk = sock.recv(128)
            except Exception:
                break
            if not chunk:
                break
            buf += chunk
            text = buf.decode("latin1", "replace")
            for line in text.replace("\n", "\r").split("\r"):
                if line.strip().startswith(prefix):
                    return line.strip()
    finally:
        sock.close()
    return ""


def denon_send(command):
    command = str(command or "").strip().upper()
    if not command:
        return False
    return bool(denon_query(command))


def denon_audyssey(mode):
    if mode == "on":
        return denon_send("PSLFC ON")
    if mode == "off":
        return denon_send("PSLFC OFF")
    if mode != "toggle":
        return False
    current = denon_query("PSLFC ?")
    if current.endswith(" ON"):
        return denon_send("PSLFC OFF")
    if current.endswith(" OFF"):
        return denon_send("PSLFC ON")
    return False


def denon_power_on():
    return denon_send("PWON")


def denon_power_off():
    return denon_send("PWSTANDBY")


def denon_mute():
    return denon_send("MUON")


def denon_dim_off():
    return denon_send("DIM OFF")


def denon_input(name):
    command = DENON_INPUTS.get(name)
    return bool(command) and denon_send(command)


def denon_hdmi_auto():
    return denon_send("VSMONIAUTO")


def _ws_frames(sock, payload):
    data = payload.encode()
    mask = os.urandom(4)
    masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(data))
    if len(data) < 126:
        header = bytes([0x81, 0x80 | len(data)])
    else:
        header = bytes([0x81, 0x80 | 126]) + struct.pack(">H", len(data))
    sock.sendall(header + mask + masked)


def _ws_recv(sock):
    header = sock.recv(2)
    if len(header) < 2:
        return ""
    length = header[1] & 127
    if length == 126:
        length = struct.unpack(">H", sock.recv(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", sock.recv(8))[0]
    data = b""
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            break
        data += chunk
    return data.decode("utf-8", "replace")


def _lg_open():
    host, secret = lg_config()
    if not host or not secret:
        return None
    key = base64.b64encode(os.urandom(16)).decode()
    request = (
        f"GET / HTTP/1.1\r\nHost: {host}:3000\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    ).encode()
    try:
        sock = socket.create_connection((host, 3000), timeout=4)
    except Exception:
        return None
    sock.settimeout(4)
    try:
        sock.sendall(request)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(1024)
            if not chunk:
                sock.close()
                return None
            buf += chunk
        _ws_frames(sock, json.dumps({"type": "register", "id": "reg", "payload": {"client-key": secret}}))
        registered = json.loads(_ws_recv(sock) or "{}")
        if registered.get("type") != "registered":
            sock.close()
            return None
        return sock
    except Exception:
        sock.close()
        return None


def lg_call(uri, payload=None):
    sock = _lg_open()
    if sock is None:
        return None
    try:
        message = {"type": "request", "id": "cmd", "uri": uri}
        if payload is not None:
            message["payload"] = payload
        _ws_frames(sock, json.dumps(message))
        reply = json.loads(_ws_recv(sock) or "{}")
        if reply.get("type") != "response" or (reply.get("payload") or {}).get("errorCode"):
            return None
        return reply.get("payload") or {}
    except Exception:
        return None
    finally:
        sock.close()


def lg_request(uri, payload=None):
    return lg_call(uri, payload) is not None


def lg_power_on():
    return lg_request("ssap://system/turnOn")


def lg_power_off():
    return lg_request("ssap://system/turnOff")


def lg_input(input_id):
    return lg_request("ssap://tv/switchInput", {"inputId": input_id})


def lg_launch(app_id):
    return lg_request("ssap://system.launcher/launch", {"id": app_id})


def lg_channel(up):
    uri = "ssap://tv/channelUp" if up else "ssap://tv/channelDown"
    return lg_request(uri)


def lg_screen(turn_on):
    uri = (
        "ssap://com.webos.service.tvpower/power/turnOnScreen"
        if turn_on
        else "ssap://com.webos.service.tvpower/power/turnOffScreen"
    )
    return lg_request(uri, {"standbyMode": "active"})


def lg_button(name):
    name = str(name or "").strip().upper()
    if not name:
        return False
    payload = lg_call("ssap://com.webos.service.networkinput/getPointerInputSocket")
    path = str((payload or {}).get("socketPath") or "")
    if not path:
        return False
    parsed = path.split("://", 1)[-1]
    hostport, _, resource = parsed.partition("/")
    host, _, port = hostport.partition(":")
    if not host:
        return False
    try:
        sock = socket.create_connection((host, int(port or "3000")), timeout=4)
    except Exception:
        return False
    sock.settimeout(4)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET /{resource} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode()
        sock.sendall(request)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(1024)
            if not chunk:
                return False
            buf += chunk
        _ws_frames(sock, f"type:button\nname:{name}\n\n")
        return True
    except Exception:
        return False
    finally:
        sock.close()
