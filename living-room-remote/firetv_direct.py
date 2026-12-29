"""Direct local Fire TV control for Living Room Remote.

Primary transport: Amazon Fire TV local REST API (HTTPS :8080, DIAL wake :8009).
Fallback transport: single-connection persistent ADB over TCP (:5555).

Zero background polling. Hosts and pairing tokens are persisted under DATA_DIR
with 0600 permissions and are never logged or returned in API responses.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import ssl
import struct
import threading
import time
from pathlib import Path
from typing import Any, Optional

API_KEY = "0987654321"
USER_AGENT = "okhttp/4.10.0"
DEFAULT_REST_PORT = 8080
DEFAULT_WAKE_PORT = 8009
DEFAULT_ADB_PORT = 5555
DEFAULT_FRIENDLY_NAME = "Living Room Remote"

# Canonical navigation actions supported by Fire TV REST API (/v1/FireTV?action=...)
NAV_ACTIONS = {
    "dpad_up",
    "dpad_down",
    "dpad_left",
    "dpad_right",
    "select",
    "back",
    "home",
    "menu",
    "sleep",
    "power",
    "backspace",
    "epg",
}

# Android KeyEvent codes for persistent ADB fallback
ADB_KEYEVENTS = {
    "dpad_up": 19,
    "dpad_down": 20,
    "dpad_left": 21,
    "dpad_right": 22,
    "select": 23,
    "back": 4,
    "home": 3,
    "menu": 82,
    "play_pause": 85,
    "play": 126,
    "pause": 127,
    "rewind": 89,
    "fast_forward": 90,
    "power": 26,
    "power_on": 224,
    "power_off": 223,
    "sleep": 223,
    "backspace": 67,
    "epg": 172,
}

# Map UI labels / UC button IDs / aliases to canonical Fire TV commands
COMMAND_ALIASES = {
    "up": "dpad_up",
    "dpad_up": "dpad_up",
    "cursor_up": "dpad_up",
    "down": "dpad_down",
    "dpad_down": "dpad_down",
    "cursor_down": "dpad_down",
    "left": "dpad_left",
    "dpad_left": "dpad_left",
    "cursor_left": "dpad_left",
    "right": "dpad_right",
    "dpad_right": "dpad_right",
    "cursor_right": "dpad_right",
    "ok": "select",
    "select": "select",
    "enter": "select",
    "dpad_middle": "select",
    "cursor_enter": "select",
    "back": "back",
    "return": "back",
    "home": "home",
    "menu": "menu",
    "options": "menu",
    "play/pause": "play_pause",
    "play_pause": "play_pause",
    "play": "play_pause",
    "pause": "pause",
    "rewind": "rewind",
    "rew": "rewind",
    "prev": "rewind",
    "previous": "rewind",
    "fast forward": "fast_forward",
    "fast_forward": "fast_forward",
    "ff": "fast_forward",
    "next": "fast_forward",
    "power": "power",
    "power_on": "power_on",
    "wake": "power_on",
    "on": "power_on",
    "power_off": "power_off",
    "sleep": "power_off",
    "off": "power_off",
    "backspace": "backspace",
    "epg": "epg",
    "guide": "epg",
}


class TokenInvalidError(Exception):
    """Raised when the Fire TV rejects the stored X-Client-Token (HTTP 401/403)."""


def normalize_command(command: str) -> str:
    key = str(command or "").strip().replace("\u2212", "-").replace("\u2013", "-").lower()
    return COMMAND_ALIASES.get(key, "")


def _data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR") or "/data")


def _config_path() -> Path:
    return _data_dir() / "firetv.json"


def _adb_key_path() -> Path:
    return _data_dir() / "firetv-adb.pem"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    raw = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def load_config() -> dict[str, Any]:
    path = _config_path()
    data: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    env_host = (os.environ.get("FIRETV_HOST") or "").strip()
    if not data.get("host") and env_host:
        data["host"] = env_host
    data.setdefault("port", int(os.environ.get("FIRETV_PORT") or DEFAULT_REST_PORT))
    data.setdefault("wake_port", int(os.environ.get("FIRETV_WAKE_PORT") or DEFAULT_WAKE_PORT))
    data.setdefault("adb_port", int(os.environ.get("FIRETV_ADB_PORT") or DEFAULT_ADB_PORT))
    data.setdefault("friendly_name", DEFAULT_FRIENDLY_NAME)
    data.setdefault("mode", "auto")
    return data


def save_config(cfg: dict[str, Any]) -> None:
    _atomic_write_json(_config_path(), cfg)


class FireTVRestClient:
    """Persistent HTTPS client for Amazon's local Fire TV remote API."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_REST_PORT,
        token: Optional[str] = None,
        wake_port: int = DEFAULT_WAKE_PORT,
        timeout: float = 5.0,
    ) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.token = token or ""
        self.timeout = float(timeout)
        self._use_https = self.host.lower() not in ("localhost", "127.0.0.1", "0.0.0.0")
        self.wake_port = int(wake_port) if self._use_https else self.port
        self._lock = threading.Lock()
        self._conn: Optional[http.client.HTTPConnection] = None

    def _headers(self, include_token: bool = True) -> dict[str, str]:
        headers = {
            "X-Api-Key": API_KEY,
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "Connection": "keep-alive",
        }
        if include_token and self.token:
            headers["X-Client-Token"] = self.token
        return headers

    def _ensure_conn_unlocked(self) -> http.client.HTTPConnection:
        if self._conn is not None and self._conn.sock is not None:
            return self._conn
        self._close_unlocked()
        if self._use_https:
            ctx = ssl._create_unverified_context()
            self._conn = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=ctx
            )
        else:
            self._conn = http.client.HTTPConnection(
                self.host, self.port, timeout=self.timeout
            )
        return self._conn

    def _close_unlocked(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        include_token: bool = True,
        timeout: Optional[float] = None,
    ) -> tuple[int, bytes]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        headers = self._headers(include_token=include_token)
        if not body:
            headers["Content-Length"] = "0"
        with self._lock:
            last_err: Optional[Exception] = None
            for attempt in range(2):
                try:
                    conn = self._ensure_conn_unlocked()
                    if timeout is not None and conn.sock is not None:
                        conn.sock.settimeout(timeout)
                    conn.request(method, path, body=body if body else None, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    return resp.status, raw
                except (
                    http.client.RemoteDisconnected,
                    http.client.CannotSendRequest,
                    http.client.BadStatusLine,
                    BrokenPipeError,
                    ConnectionResetError,
                ) as exc:
                    last_err = exc
                    self._close_unlocked()
                    if attempt == 1:
                        raise
                except Exception:
                    self._close_unlocked()
                    raise
            assert last_err is not None
            raise last_err

    def wake_up(self, timeout: float = 3.0) -> bool:
        """Send DIAL wake-up POST to start Fire TV remote REST service."""
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = http.client.HTTPConnection(self.host, self.wake_port, timeout=timeout)
            conn.request(
                "POST",
                "/apps/FireTVRemote",
                body=b"",
                headers={
                    "User-Agent": USER_AGENT,
                    "Content-Type": "text/plain; charset=utf-8",
                    "Content-Length": "0",
                },
            )
            resp = conn.getresponse()
            resp.read()
            return resp.status in (200, 201, 204, 404, 405)
        except Exception:
            return False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def request_pin(self, friendly_name: str = DEFAULT_FRIENDLY_NAME, wake: bool = True) -> dict[str, Any]:
        if wake:
            self.wake_up()
        try:
            status, _raw = self._request(
                "POST",
                "/v1/FireTV/pin/display",
                payload={"friendlyName": friendly_name or DEFAULT_FRIENDLY_NAME},
                include_token=False,
                timeout=6.0,
            )
        except Exception:
            return {"ok": False, "error": "Fire TV did not answer the PIN request."}
        if status == 200:
            return {"ok": True, "status": 200}
        return {"ok": False, "status": status, "error": f"Fire TV PIN request returned HTTP {status}."}

    def verify_pin(self, pin: str) -> tuple[bool, Optional[str], str]:
        cleaned = str(pin or "").strip()
        if not cleaned:
            return False, None, "PIN is required."
        try:
            status, raw = self._request(
                "POST",
                "/v1/FireTV/pin/verify",
                payload={"pin": cleaned},
                include_token=False,
                timeout=10.0,
            )
        except Exception:
            return False, None, "Fire TV did not answer PIN verification."
        if status != 200:
            return False, None, f"Fire TV rejected PIN (HTTP {status})."
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return False, None, "Fire TV returned an unreadable pairing response."
        token = str(data.get("description") or "").strip()
        if not token:
            return False, None, "Fire TV did not return a client token."
        self.token = token
        return True, token, ""

    def _build_command_request(self, command: str) -> tuple[str, Optional[dict[str, Any]]]:
        if command in NAV_ACTIONS:
            return f"/v1/FireTV?action={command}", {"keyActionType": "keyDownUp"}
        if command in ("play_pause", "play"):
            return "/v1/media?action=play", None
        if command == "pause":
            return "/v1/media?action=pause", None
        if command == "fast_forward":
            return (
                "/v1/media?action=scan",
                {"direction": "forward", "keyAction": {"keyActionType": "keyDownUp"}},
            )
        if command == "rewind":
            return (
                "/v1/media?action=scan",
                {"direction": "back", "keyAction": {"keyActionType": "keyDownUp"}},
            )
        if command == "power_off":
            return "/v1/FireTV?action=sleep", {"keyActionType": "keyDownUp"}
        raise ValueError(f"Unsupported Fire TV command: {command}")

    def send_command(self, command: str, retry_with_wake: bool = True) -> bool:
        if command == "power_on":
            return self.wake_up()
        if not self.token:
            raise TokenInvalidError("Fire TV is not paired yet.")
        path, payload = self._build_command_request(command)
        for attempt in range(2):
            try:
                status, _raw = self._request("POST", path, payload=payload, include_token=True, timeout=5.0)
                if status in (401, 403):
                    raise TokenInvalidError(f"Fire TV rejected token (HTTP {status}).")
                return status in (200, 500)
            except TokenInvalidError:
                raise
            except Exception:
                if attempt == 0 and retry_with_wake:
                    self.wake_up()
                    time.sleep(0.3)
                    continue
                return False
        return False


# --- Pure-Python Persistent Single-Connection ADB Fallback ---

_ADB_CNXN = 0x4E584E43  # CNXN
_ADB_AUTH = 0x48545541  # AUTH
_ADB_OPEN = 0x4E45504F  # OPEN
_ADB_OKAY = 0x59414B4F  # OKAY
_ADB_CLSE = 0x45534C43  # CLSE
_ADB_WRTE = 0x45545257  # WRTE

_ADB_VERSION = 0x01000000
_ADB_MAXDATA = 4096
_ADB_AUTH_TOKEN = 1
_ADB_AUTH_SIGNATURE = 2
_ADB_AUTH_RSAPUBLICKEY = 3


def _adb_checksum(data: bytes) -> int:
    return sum(data) & 0xFFFFFFFF


def _adb_pack(cmd: int, arg0: int, arg1: int, data: bytes = b"") -> bytes:
    return (
        struct.pack("<6I", cmd, arg0, arg1, len(data), _adb_checksum(data), cmd ^ 0xFFFFFFFF)
        + data
    )


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("ADB connection closed")
        buf.extend(chunk)
    return bytes(buf)


def _adb_recv(sock: socket.socket) -> tuple[int, int, int, bytes]:
    header = _recv_exact(sock, 24)
    cmd, arg0, arg1, length, _chk, _magic = struct.unpack("<6I", header)
    data = _recv_exact(sock, length) if length else b""
    return cmd, arg0, arg1, data


def _load_or_create_adb_key(key_path: Path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    if key_path.exists():
        return serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    os.chmod(key_path, 0o600)
    return private_key


def _encode_adb_public_key(private_key) -> bytes:
    """Encode a 2048-bit RSA public key into Android's ADB public key struct."""
    pub = private_key.public_key().public_numbers()
    n = pub.n
    e = pub.e
    num_words = 64  # 2048 bits / 32
    r32 = 1 << 32
    n0inv = r32 - pow(n % r32, -1, r32)
    r = 1 << 2048
    rr = (r * r) % n
    n_words = [(n >> (32 * i)) & 0xFFFFFFFF for i in range(num_words)]
    rr_words = [(rr >> (32 * i)) & 0xFFFFFFFF for i in range(num_words)]
    raw = struct.pack(
        f"<II{num_words}I{num_words}II",
        num_words,
        n0inv,
        *n_words,
        *rr_words,
        e,
    )
    return base64.b64encode(raw) + b" living-room-remote@haos\x00"


def _sign_adb_token(private_key, token: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, utils

    return private_key.sign(token, padding.PKCS1v15(), utils.Prehashed(hashes.SHA1()))


class FireTVAdbClient:
    """Single-connection persistent ADB TCP fallback client."""

    def __init__(self, host: str, port: int = DEFAULT_ADB_PORT, key_path: Optional[Path] = None) -> None:
        self.host = host.strip()
        self.port = int(port)
        self.key_path = key_path or _adb_key_path()
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._local_id = 1
        self._authorized = False

    @property
    def connected(self) -> bool:
        return self._sock is not None and self._authorized

    def _close_unlocked(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        self._authorized = False

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    def _connect_unlocked(self, allow_pubkey_prompt: bool = False, timeout: float = 5.0) -> bool:
        if self._sock is not None and self._authorized:
            return True
        self._close_unlocked()
        private_key = _load_or_create_adb_key(self.key_path)
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        sock.settimeout(timeout)
        try:
            sock.sendall(_adb_pack(_ADB_CNXN, _ADB_VERSION, _ADB_MAXDATA, b"host::\x00"))
            sent_sig = False
            while True:
                cmd, arg0, _arg1, data = _adb_recv(sock)
                if cmd == _ADB_CNXN:
                    self._sock = sock
                    self._authorized = True
                    return True
                if cmd == _ADB_AUTH and arg0 == _ADB_AUTH_TOKEN:
                    if not sent_sig:
                        sig = _sign_adb_token(private_key, data)
                        sock.sendall(_adb_pack(_ADB_AUTH, _ADB_AUTH_SIGNATURE, 0, sig))
                        sent_sig = True
                    elif allow_pubkey_prompt:
                        pubkey = _encode_adb_public_key(private_key)
                        sock.settimeout(30.0)
                        sock.sendall(_adb_pack(_ADB_AUTH, _ADB_AUTH_RSAPUBLICKEY, 0, pubkey))
                        allow_pubkey_prompt = False
                    else:
                        sock.close()
                        return False
                else:
                    sock.close()
                    return False
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            return False

    def pair(self, timeout: float = 30.0) -> bool:
        with self._lock:
            return self._connect_unlocked(allow_pubkey_prompt=True, timeout=timeout)

    def send_keyevent(self, keycode: int) -> bool:
        with self._lock:
            for attempt in range(2):
                try:
                    if not self._connect_unlocked(allow_pubkey_prompt=False, timeout=4.0):
                        return False
                    assert self._sock is not None
                    self._local_id += 1
                    lid = self._local_id
                    dest = f"shell:input keyevent {int(keycode)}\x00".encode("utf-8")
                    self._sock.settimeout(4.0)
                    self._sock.sendall(_adb_pack(_ADB_OPEN, lid, 0, dest))
                    remote_id = 0
                    while True:
                        cmd, arg0, arg1, _data = _adb_recv(self._sock)
                        if cmd == _ADB_OKAY and arg1 == lid:
                            remote_id = arg0
                        elif cmd == _ADB_WRTE and arg1 == lid:
                            self._sock.sendall(_adb_pack(_ADB_OKAY, lid, arg0, b""))
                        elif cmd == _ADB_CLSE and arg1 == lid:
                            if remote_id:
                                self._sock.sendall(_adb_pack(_ADB_CLSE, lid, remote_id, b""))
                            return True
                except Exception:
                    self._close_unlocked()
                    if attempt == 1:
                        return False
        return False


class FireTVController:
    """Unified Fire TV controller: fast local REST API with persistent ADB fallback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rest: Optional[FireTVRestClient] = None
        self._adb: Optional[FireTVAdbClient] = None
        self._last_transport: str = ""

    def _clients(self) -> tuple[dict[str, Any], Optional[FireTVRestClient], Optional[FireTVAdbClient]]:
        cfg = load_config()
        host = str(cfg.get("host") or "").strip()
        if not host:
            return cfg, None, None
        port = int(cfg.get("port") or DEFAULT_REST_PORT)
        wake_port = int(cfg.get("wake_port") or DEFAULT_WAKE_PORT)
        adb_port = int(cfg.get("adb_port") or DEFAULT_ADB_PORT)
        token = str(cfg.get("token") or "")
        with self._lock:
            if (
                self._rest is None
                or self._rest.host != host
                or self._rest.port != port
                or self._rest.wake_port != wake_port
            ):
                if self._rest is not None:
                    self._rest.close()
                self._rest = FireTVRestClient(host, port=port, token=token, wake_port=wake_port)
            else:
                self._rest.token = token
            if self._adb is None or self._adb.host != host or self._adb.port != adb_port:
                if self._adb is not None:
                    self._adb.close()
                self._adb = FireTVAdbClient(host, port=adb_port)
            return cfg, self._rest, self._adb

    def status(self) -> dict[str, Any]:
        cfg = load_config()
        configured = bool(str(cfg.get("host") or "").strip())
        paired = bool(str(cfg.get("token") or "").strip())
        adb_key = _adb_key_path().exists()
        return {
            "ok": True,
            "configured": configured,
            "paired": paired,
            "mode": str(cfg.get("mode") or "auto"),
            "adb_key_ready": adb_key,
            "adb_connected": bool(self._adb and self._adb.connected),
            "last_transport": self._last_transport or ("rest" if paired else ""),
        }

    def configure_host(self, host: str, port: int = DEFAULT_REST_PORT, mode: str = "auto") -> dict[str, Any]:
        cleaned = str(host or "").strip()
        if not cleaned:
            return {"ok": False, "error": "Fire TV host is required."}
        cfg = load_config()
        cfg["host"] = cleaned
        cfg["port"] = int(port)
        if mode in ("auto", "rest", "adb"):
            cfg["mode"] = mode
        save_config(cfg)
        return self.status()

    def pair_start(
        self,
        host: Optional[str] = None,
        friendly_name: Optional[str] = None,
        wake: bool = True,
    ) -> dict[str, Any]:
        cfg = load_config()
        if host and str(host).strip():
            cfg["host"] = str(host).strip()
        if friendly_name and str(friendly_name).strip():
            cfg["friendly_name"] = str(friendly_name).strip()
        if not cfg.get("host"):
            return {"ok": False, "error": "Fire TV host is not configured."}
        save_config(cfg)
        _cfg, rest, _adb = self._clients()
        assert rest is not None
        res = rest.request_pin(friendly_name=str(cfg.get("friendly_name") or DEFAULT_FRIENDLY_NAME), wake=wake)
        if res.get("ok"):
            return {"ok": True, "step": "pin_displayed", "message": "PIN requested on Fire TV screen."}
        return res

    def pair_confirm(self, pin: str) -> dict[str, Any]:
        cfg, rest, _adb = self._clients()
        if rest is None:
            return {"ok": False, "error": "Fire TV host is not configured."}
        ok, token, err = rest.verify_pin(pin)
        if not ok or not token:
            return {"ok": False, "error": err or "PIN verification failed."}
        cfg["token"] = token
        save_config(cfg)
        self._last_transport = "rest"
        return {"ok": True, "paired": True, "transport": "rest"}

    def adb_pair(self, host: Optional[str] = None) -> dict[str, Any]:
        cfg = load_config()
        if host and str(host).strip():
            cfg["host"] = str(host).strip()
            save_config(cfg)
        _cfg, _rest, adb = self._clients()
        if adb is None:
            return {"ok": False, "error": "Fire TV host is not configured."}
        ok = adb.pair()
        if ok:
            self._last_transport = "adb"
            return {"ok": True, "paired": True, "transport": "adb"}
        return {"ok": False, "error": "ADB pairing did not complete. Check the Allow popup on the TV."}

    def send_key(self, command: str) -> dict[str, Any]:
        canonical = normalize_command(command)
        if not canonical:
            return {"ok": False, "error": f"Unsupported Fire TV command: {command}"}
        cfg, rest, adb = self._clients()
        if rest is None:
            return {"ok": False, "error": "Fire TV is not configured yet.", "path": "firetv"}
        mode = str(cfg.get("mode") or "auto")
        token_error = ""

        # 1. Primary: fast local Fire TV REST API
        if mode in ("auto", "rest") and (cfg.get("token") or canonical == "power_on"):
            try:
                if rest.send_command(canonical):
                    self._last_transport = "rest"
                    return {"ok": True, "path": "firetv-rest", "command": canonical}
            except TokenInvalidError as exc:
                token_error = str(exc)

        # 2. Fallback: single-connection persistent ADB
        if mode in ("auto", "adb") and adb is not None:
            keycode = ADB_KEYEVENTS.get(canonical)
            if keycode is not None and adb.send_keyevent(keycode):
                self._last_transport = "adb"
                return {"ok": True, "path": "firetv-adb", "command": canonical}

        if token_error:
            return {"ok": False, "error": "Fire TV pairing token expired. Re-pair with a new PIN.", "path": "firetv"}
        if not cfg.get("token"):
            return {"ok": False, "error": "Fire TV is not paired yet.", "path": "firetv"}
        return {"ok": False, "error": "Fire TV did not accept that command.", "path": "firetv"}

    def close(self) -> None:
        with self._lock:
            if self._rest is not None:
                self._rest.close()
            if self._adb is not None:
                self._adb.close()


_CONTROLLER = FireTVController()


def get_controller() -> FireTVController:
    return _CONTROLLER


def status() -> dict[str, Any]:
    return _CONTROLLER.status()


def pair_start(host: Optional[str] = None, friendly_name: Optional[str] = None, wake: bool = True) -> dict[str, Any]:
    return _CONTROLLER.pair_start(host=host, friendly_name=friendly_name, wake=wake)


def pair_confirm(pin: str) -> dict[str, Any]:
    return _CONTROLLER.pair_confirm(pin)


def adb_pair(host: Optional[str] = None) -> dict[str, Any]:
    return _CONTROLLER.adb_pair(host=host)


def send_key(command: str) -> dict[str, Any]:
    return _CONTROLLER.send_key(command)
