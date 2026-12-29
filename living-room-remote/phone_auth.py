"""Per-phone QR pairing and Bearer token authentication for Living Room Remote.

Security properties:
- Pairing sessions are one-time, short-lived (default 180s), and stored only in memory.
- Issued phone tokens are 256-bit random values; only their SHA-256 hashes are
  written to /data/paired-phones.json (mode 0600).
- Home Assistant Ingress requests (authenticated by HA Supervisor) are trusted
  for admin actions such as creating QR codes or revoking phones.
- Existing pre-Stage-2 installs automatically start in grace mode so already-
  configured phones keep working seamlessly until the owner pairs and enables
  strict auth.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import qr_svg

DEFAULT_PAIR_TTL = 180
_SEEN_THROTTLE_SECONDS = 60
_HA_SUPERVISOR_IPS = {"127.0.0.1", "::1", "172.30.32.2"}

_lock = threading.Lock()
_sessions: dict[str, dict[str, Any]] = {}


def _data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR") or "/data")


def _store_path() -> Path:
    return _data_dir() / "paired-phones.json"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _write_private(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


def _detect_legacy_install() -> bool:
    data = _data_dir()
    if (os.environ.get("REMOTE_HOST") or "").strip():
        return True
    for name in ("live-activity.json", "setup.json", "firetv-config.json"):
        if (data / name).is_file():
            return True
    rc = data / "room-config.json"
    if rc.is_file():
        try:
            raw = json.loads(rc.read_text())
            if raw.get("devices") or raw.get("activities"):
                return True
        except Exception:
            pass
    return False


def _default_store() -> dict[str, Any]:
    legacy = _detect_legacy_install()
    return {
        "version": 1,
        "require_auth": False,
        "grace_mode": legacy,
        "phones": [],
    }


def load_store() -> dict[str, Any]:
    path = _store_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text())
            if isinstance(raw, dict):
                raw.setdefault("version", 1)
                raw.setdefault("require_auth", False)
                raw.setdefault("grace_mode", False)
                raw.setdefault("phones", [])
                return raw
        except Exception:
            pass
    store = _default_store()
    try:
        _write_private(path, store)
    except Exception:
        pass
    return store


def save_store(store: dict[str, Any]) -> None:
    _write_private(_store_path(), store)


def _prune_sessions_unlocked(now: float) -> None:
    expired = [k for k, v in _sessions.items() if v["expires_at"] <= now]
    for k in expired:
        _sessions.pop(k, None)


def _format_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    parts = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3)]
    return "-".join(parts)


def _normalize_code(raw: str) -> str:
    cleaned = "".join(ch for ch in str(raw or "").upper() if ch.isalnum())
    if len(cleaned) == 12:
        return f"{cleaned[:4]}-{cleaned[4:8]}-{cleaned[8:12]}"
    return str(raw or "").strip().upper()


def start_pairing(
    base_url: str,
    room_name: str = "Living Room",
    ttl: int = DEFAULT_PAIR_TTL,
) -> dict[str, Any]:
    ttl = max(30, min(int(ttl or DEFAULT_PAIR_TTL), 600))
    now = time.time()
    code = _format_code()
    session_id = "ps_" + secrets.token_hex(8)
    clean_url = str(base_url or "").strip().rstrip("/")
    clean_name = (str(room_name or "Living Room").strip() or "Living Room")[:48]
    qr_payload = (
        f"ucr3://pair?url={quote(clean_url, safe='')}"
        f"&code={quote(code, safe='')}"
        f"&name={quote(clean_name, safe='')}"
    )
    svg = qr_svg.render_svg(qr_payload)
    expires_at = int(now + ttl)
    with _lock:
        _prune_sessions_unlocked(now)
        _sessions[code] = {
            "session_id": session_id,
            "code": code,
            "created_at": int(now),
            "expires_at": expires_at,
            "base_url": clean_url,
            "room_name": clean_name,
        }
    return {
        "ok": True,
        "session_id": session_id,
        "code": code,
        "ttl": ttl,
        "expires_at": expires_at,
        "qr_payload": qr_payload,
        "qr_svg": svg,
    }


def claim_pairing(code: str, device_name: str = "iPhone") -> dict[str, Any]:
    norm = _normalize_code(code)
    now = time.time()
    with _lock:
        _prune_sessions_unlocked(now)
        session = _sessions.pop(norm, None)
        if not session:
            return {"ok": False, "error": "Pairing code is invalid or expired."}
        token = "ucr3_" + secrets.token_hex(32)
        phone_id = "ph_" + secrets.token_hex(8)
        clean_name = (str(device_name or "iPhone").strip() or "iPhone")[:60]
        store = load_store()
        store["phones"].append({
            "id": phone_id,
            "name": clean_name,
            "token_hash": _hash_token(token),
            "token_prefix": token[:10],
            "created_at": int(now),
            "last_seen_at": int(now),
            "revoked": False,
        })
        # Fresh installs automatically enforce auth once the first phone pairs.
        # Migrated legacy installs stay in grace mode until the owner enables strict auth.
        if not store.get("grace_mode"):
            store["require_auth"] = True
        save_store(store)
        return {
            "ok": True,
            "phone_id": phone_id,
            "name": clean_name,
            "token": token,
            "room_name": session.get("room_name") or "Living Room",
            "require_auth": bool(store.get("require_auth")),
        }


def list_phones() -> list[dict[str, Any]]:
    with _lock:
        store = load_store()
        out = []
        for p in store.get("phones", []):
            out.append({
                "id": p.get("id", ""),
                "name": p.get("name", "Phone"),
                "token_prefix": p.get("token_prefix", ""),
                "created_at": p.get("created_at", 0),
                "last_seen_at": p.get("last_seen_at", 0),
                "revoked": bool(p.get("revoked")),
            })
        return out


def revoke_phone(phone_id: str) -> dict[str, Any]:
    target = str(phone_id or "").strip()
    if not target:
        return {"ok": False, "error": "phone_id is required"}
    with _lock:
        store = load_store()
        found = False
        for p in store.get("phones", []):
            if p.get("id") == target:
                p["revoked"] = True
                found = True
                break
        if not found:
            return {"ok": False, "error": "Phone not found"}
        save_store(store)
        return {"ok": True, "phone_id": target}


def update_settings(require_auth: Any = None, grace_mode: Any = None) -> dict[str, Any]:
    with _lock:
        store = load_store()
        if require_auth is not None:
            store["require_auth"] = bool(require_auth)
            if store["require_auth"]:
                store["grace_mode"] = False
        if grace_mode is not None:
            store["grace_mode"] = bool(grace_mode)
        save_store(store)
        return public_status_unlocked(store)


def public_status_unlocked(store: dict[str, Any]) -> dict[str, Any]:
    active = [p for p in store.get("phones", []) if not p.get("revoked")]
    return {
        "ok": True,
        "require_auth": bool(store.get("require_auth")),
        "grace_mode": bool(store.get("grace_mode")),
        "paired_count": len(active),
    }


def public_status() -> dict[str, Any]:
    with _lock:
        return public_status_unlocked(load_store())


def is_ingress_request(headers: Any, client_ip: str = "") -> bool:
    ingress_path = ""
    if headers is not None:
        ingress_path = str(headers.get("X-Ingress-Path") or "").strip()
    if not ingress_path:
        return False
    return client_ip in _HA_SUPERVISOR_IPS or client_ip.startswith("172.30.32.")


def extract_token(headers: Any) -> str:
    if headers is None:
        return ""
    auth = str(headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return str(headers.get("X-UCR3-Token") or "").strip()


def verify_request(headers: Any, client_ip: str = "") -> tuple[bool, str]:
    if is_ingress_request(headers, client_ip):
        return True, "ingress"
    with _lock:
        store = load_store()
        if not store.get("require_auth"):
            return True, "grace" if store.get("grace_mode") else "open"
        token = extract_token(headers)
        if not token:
            return False, "missing_token"
        candidate_hash = _hash_token(token)
        now = int(time.time())
        for p in store.get("phones", []):
            if p.get("revoked"):
                continue
            stored_hash = str(p.get("token_hash") or "")
            if stored_hash and hmac.compare_digest(candidate_hash, stored_hash):
                if now - int(p.get("last_seen_at") or 0) >= _SEEN_THROTTLE_SECONDS:
                    p["last_seen_at"] = now
                    try:
                        save_store(store)
                    except Exception:
                        pass
                return True, str(p.get("id") or "phone")
        return False, "invalid_token"


def reset_sessions_for_test() -> None:
    with _lock:
        _sessions.clear()
