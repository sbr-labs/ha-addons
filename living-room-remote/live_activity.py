"""Push now-playing changes to a Universal Remote 3 Live Activity.

The phone registers tokens on the home network. Apple push credentials stay in
private add-on data and are never logged. Time can keep moving on the phone
from the last snapshot. A channel, programme, pause, or artwork name change
needs this push while the app is closed.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

TOKEN_RE = re.compile(r"^[0-9a-f]{32,512}$")
APPLE_EPOCH = 978307200
BUNDLE_ID = "local.homelab.livingroomremote"
TOPIC = BUNDLE_ID + ".push-type.liveactivity"
WATCH_SECONDS = 3
JWT_TTL = 50 * 60

_lock = threading.Lock()
_watch_started = False
_jwt_cache = {"token": "", "made": 0.0, "stamp": ""}
_last_push = {}
_logged_missing_push = False


def _data_dir():
    return Path(os.environ.get("DATA_DIR") or "/data")


def tokens_path():
    return _data_dir() / "live-activity.json"


def _config_candidates():
    data = _data_dir()
    return [
        data / "apns.json",
        Path("/config/living-room-remote-apns.json"),
        Path("/config/living-room-remote/apns.json"),
    ]


def log(message):
    print(time.strftime("%H:%M:%S"), message, flush=True)


def _read_json(path, fallback):
    try:
        return json.loads(Path(path).read_text())
    except Exception:
        return fallback


def _write_private(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload))
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


def normalize_token(raw):
    token = str(raw or "").strip().lower().replace(" ", "")
    if token.startswith("<") and token.endswith(">"):
        token = token[1:-1].replace(" ", "")
    if not TOKEN_RE.match(token):
        return ""
    return token


def load_tokens():
    stored = _read_json(tokens_path(), {})
    if not isinstance(stored, dict):
        stored = {}
    return {
        "update": normalize_token(stored.get("update")),
        "device": normalize_token(stored.get("device")),
        "sandbox": bool(stored.get("sandbox")),
    }


def save_token(kind, token, sandbox=None):
    kind = str(kind or "").strip().lower()
    if kind not in ("update", "device"):
        return False
    token = normalize_token(token)
    if not token:
        return False
    with _lock:
        stored = load_tokens()
        stored[kind] = token
        if sandbox is not None:
            stored["sandbox"] = bool(sandbox)
        stored["updated_at"] = int(time.time())
        _write_private(tokens_path(), stored)
    return True


def clear_token(kind):
    kind = str(kind or "").strip().lower()
    if kind not in ("update", "device"):
        return
    with _lock:
        stored = load_tokens()
        stored[kind] = ""
        _write_private(tokens_path(), stored)


def public_status():
    stored = load_tokens()
    return {
        "ok": True,
        "registered": bool(stored.get("update")),
        "artwork_wake": bool(stored.get("device")),
        "push_ready": push_ready(),
    }


def load_push_config():
    for path in _config_candidates():
        if not path.is_file():
            continue
        raw = _read_json(path, {})
        if not isinstance(raw, dict):
            continue
        key_id = str(raw.get("key_id") or "").strip()
        team_id = str(raw.get("team_id") or "").strip()
        bundle_id = str(raw.get("bundle_id") or BUNDLE_ID).strip() or BUNDLE_ID
        key_pem = str(raw.get("key") or "").strip()
        key_file = str(raw.get("key_file") or "").strip()
        if not key_pem and key_file:
            key_path = Path(key_file)
            if not key_path.is_absolute():
                key_path = path.parent / key_file
            try:
                key_pem = key_path.read_text().strip()
            except Exception:
                key_pem = ""
        if key_id and team_id and "BEGIN PRIVATE KEY" in key_pem:
            return {
                "key_id": key_id,
                "team_id": team_id,
                "bundle_id": bundle_id,
                "key": key_pem,
                "sandbox": bool(raw.get("sandbox")),
            }
    return None


def push_ready():
    return load_push_config() is not None


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(config):
    stamp = config["key_id"] + ":" + config["team_id"]
    now = time.time()
    if _jwt_cache["token"] and _jwt_cache["stamp"] == stamp and now - _jwt_cache["made"] < JWT_TTL:
        return _jwt_cache["token"]
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    except Exception:
        log("live activity push crypto unavailable")
        return ""
    header = _b64url(json.dumps({"alg": "ES256", "kid": config["key_id"]}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps({"iss": config["team_id"], "iat": int(now)}, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    try:
        key = serialization.load_pem_private_key(config["key"].encode(), password=None)
        der = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r_val, s_val = decode_dss_signature(der)
        signature = r_val.to_bytes(32, "big") + s_val.to_bytes(32, "big")
    except Exception:
        log("live activity push key unreadable")
        return ""
    token = f"{header}.{payload}.{_b64url(signature)}"
    _jwt_cache.update({"token": token, "made": now, "stamp": stamp})
    return token


def apple_reference_seconds(unix_time=None):
    return float(unix_time if unix_time is not None else time.time()) - APPLE_EPOCH


def content_state_from_now(now):
    now = now or {}
    playing = now.get("now_playing") or {}
    activity = str(now.get("activity") or "")
    room_on = playing.get("room_on") is True or (bool(activity) and activity != "Power Off")
    if not room_on:
        return {
            "activity": "Off",
            "channel": "Everything off",
            "programme": "",
            "volume": "",
            "artworkName": "",
            "position": None,
            "duration": None,
            "playing": None,
            "progressAnchor": None,
        }
    duration = playing.get("duration")
    position = playing.get("position")
    try:
        duration = float(duration) if duration is not None else 0.0
    except (TypeError, ValueError):
        duration = 0.0
    try:
        position = float(position) if position is not None else None
    except (TypeError, ValueError):
        position = None
    media_state = str(playing.get("media_state") or "").upper()
    has_timeline = duration > 0 and position is not None and media_state in {"PLAYING", "PLAY", "PAUSED", "PAUSE"}
    media_playing = media_state in {"PLAYING", "PLAY"}
    artwork = str(playing.get("artwork") or now.get("artwork") or "")
    return {
        "activity": activity or "On",
        "channel": str(playing.get("title") or ""),
        "programme": str(playing.get("detail") or ""),
        "volume": str(playing.get("volume_label") or ""),
        "artworkName": artwork,
        "position": position if has_timeline else None,
        "duration": duration if has_timeline else None,
        "playing": media_playing if has_timeline else None,
        "progressAnchor": apple_reference_seconds() if has_timeline else None,
    }


def stale_after(state):
    duration = state.get("duration") or 0
    position = state.get("position") or 0
    if state.get("playing") is True and duration:
        return max(30, float(duration) - float(position) + 30)
    return 90


def update_payload(state, unix_time=None):
    now = int(unix_time if unix_time is not None else time.time())
    return {
        "aps": {
            "timestamp": now,
            "event": "update",
            "content-state": state,
            "stale-date": now + int(stale_after(state)),
        }
    }


def visible_key(state, now=None):
    now = now if now is not None else time.time()
    playing = state.get("playing") is True
    position = state.get("position")
    live_position = None
    if position is not None and not playing:
        live_position = round(float(position), 1)
    return {
        "activity": state.get("activity"),
        "channel": state.get("channel"),
        "programme": state.get("programme"),
        "volume": state.get("volume"),
        "artworkName": state.get("artworkName"),
        "playing": state.get("playing"),
        "duration": None if state.get("duration") is None else round(float(state.get("duration")), 1),
        "paused_position": live_position,
        "seen_at": now,
        "seen_position": None if position is None else float(position),
    }


def needs_push(previous, state, now=None):
    now = now if now is not None else time.time()
    current = visible_key(state, now)
    if not previous:
        return True
    for field in ("activity", "channel", "programme", "volume", "artworkName", "playing", "duration", "paused_position"):
        if previous.get(field) != current.get(field):
            return True
    if state.get("playing") is True and previous.get("seen_position") is not None and state.get("position") is not None:
        expected = float(previous["seen_position"]) + max(0.0, now - float(previous.get("seen_at") or now))
        if abs(float(state["position"]) - expected) > 2.5:
            return True
    return False


def _host(sandbox):
    return "api.sandbox.push.apple.com" if sandbox else "api.push.apple.com"


def _curl_post(url, headers, body):
    curl = shutil.which("curl")
    if not curl:
        return 0, "curl unavailable"
    header_args = []
    for key, value in headers.items():
        header_args.extend(["-H", f"{key}: {value}"])
    with tempfile.NamedTemporaryFile("w", delete=False) as handle:
        handle.write(body)
        payload_path = handle.name
    os.chmod(payload_path, 0o600)
    try:
        result = subprocess.run(
            [curl, "--http2", "-sS", "-o", "-", "-w", "\n%{http_code}", "-X", "POST", *header_args, "--data-binary", f"@{payload_path}", url],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        return 0, "push request failed"
    finally:
        try:
            os.unlink(payload_path)
        except Exception:
            pass
    output = (result.stdout or "").rsplit("\n", 1)
    status = 0
    text = ""
    if len(output) == 2 and output[1].isdigit():
        text, status = output[0], int(output[1])
    elif result.stdout and result.stdout.strip().isdigit():
        status = int(result.stdout.strip())
    return status, text


def send_apns(token, payload, push_type, topic, priority, sandbox):
    config = load_push_config()
    if not config:
        return 0
    jwt = make_jwt(config)
    if not jwt:
        return 0
    token = normalize_token(token)
    if not token:
        return 0
    url = f"https://{_host(sandbox)}/3/device/{token}"
    headers = {
        "authorization": f"bearer {jwt}",
        "apns-topic": topic,
        "apns-push-type": push_type,
        "apns-priority": str(priority),
        "content-type": "application/json",
    }
    status, _body = _curl_post(url, headers, json.dumps(payload, separators=(",", ":")))
    if status == 410:
        log("live activity push token expired")
    elif status and status != 200:
        log(f"live activity push failed ({status})")
    return status


def push_state(state, artwork_changed=False):
    stored = load_tokens()
    config = load_push_config()
    if not config or not stored.get("update"):
        return False
    sandbox = bool(stored.get("sandbox") or config.get("sandbox"))
    topic = config.get("bundle_id") or BUNDLE_ID
    if artwork_changed and stored.get("device"):
        send_apns(
            stored["device"],
            {"aps": {"content-available": 1}, "live_activity_artwork": state.get("artworkName") or ""},
            "background",
            topic,
            5,
            sandbox,
        )
    status = send_apns(
        stored["update"],
        update_payload(state),
        "liveactivity",
        topic + ".push-type.liveactivity",
        10,
        sandbox,
    )
    if status == 410:
        clear_token("update")
        return False
    return status == 200


def publish_now(now, force=False):
    global _last_push
    state = content_state_from_now(now)
    previous = _last_push
    artwork_changed = bool(previous) and previous.get("artworkName") != state.get("artworkName")
    if not force and not needs_push(previous, state):
        if state.get("playing") is True and state.get("position") is not None:
            _last_push = visible_key(state)
        return False
    sent = push_state(state, artwork_changed=artwork_changed)
    _last_push = visible_key(state)
    return sent


def watch_loop(snapshot_fn):
    global _logged_missing_push
    while True:
        try:
            if not push_ready():
                if not _logged_missing_push:
                    log("live activity push credentials unavailable")
                    _logged_missing_push = True
            elif load_tokens().get("update"):
                publish_now(snapshot_fn())
        except Exception:
            log("live activity watch failed")
        time.sleep(WATCH_SECONDS)


def start_watcher(snapshot_fn):
    global _watch_started
    with _lock:
        if _watch_started:
            return
        _watch_started = True
    thread = threading.Thread(target=watch_loop, args=(snapshot_fn,), name="live-activity", daemon=True)
    thread.start()
    log("live activity watch started")


def register_from_body(body):
    body = body or {}
    kind = str(body.get("kind") or "update")
    sandbox = body.get("sandbox")
    if sandbox is not None:
        sandbox = bool(sandbox)
    if not save_token(kind, body.get("token"), sandbox=sandbox):
        return {"ok": False, "error": "invalid token"}
    return public_status()
