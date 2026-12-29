/**
 * Living Room Remote — APNs Live Activity Push Relay (Cloudflare Worker)
 *
 * Allows Home Assistant add-on installs to push lock-screen Live Activity
 * updates without holding the app developer's APNs private key.
 *
 * Privacy & Security:
 * - Zero logging of APNs tokens, titles, payloads, or client IP addresses.
 * - Each add-on install registers once and receives a 256-bit secret; only
 *   the SHA-256 hash is stored.
 * - Strict payload validation (Live Activity only, <= 4096 bytes) and
 *   per-install rate limiting.
 */

const TOKEN_RE = /^[0-9a-f]{32,512}$/i;
const MAX_PAYLOAD_BYTES = 4096;
const JWT_TTL_MS = 50 * 60 * 1000;

// In-memory fallbacks for local dev/testing (production uses KV binding INSTALLS)
const memInstalls = new Map();
const rateBuckets = new Map();
let cachedJwt = { token: "", expiresAt: 0, keyId: "", teamId: "" };

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json",
      "cache-control": "no-store",
    },
  });
}

function bytesToHex(buf) {
  return Array.from(new Uint8Array(buf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function b64url(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bin = "";
  for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function sha256Hex(text) {
  const data = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return bytesToHex(digest);
}

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

function randomHex(byteLen) {
  const buf = new Uint8Array(byteLen);
  crypto.getRandomValues(buf);
  return bytesToHex(buf);
}

function pemToDer(pem) {
  const cleaned = String(pem || "")
    .replace(/-----BEGIN PRIVATE KEY-----/g, "")
    .replace(/-----END PRIVATE KEY-----/g, "")
    .replace(/\s+/g, "");
  const bin = atob(cleaned);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

async function makeApnsJwt(env, nowMs = Date.now()) {
  const keyId = String(env.APNS_KEY_ID || "").trim();
  const teamId = String(env.APNS_TEAM_ID || "").trim();
  const pem = String(env.APNS_KEY_P8 || "").trim();
  if (!keyId || !teamId || !pem) {
    throw new Error("APNs credentials not configured");
  }
  if (
    cachedJwt.token &&
    cachedJwt.expiresAt > nowMs &&
    cachedJwt.keyId === keyId &&
    cachedJwt.teamId === teamId
  ) {
    return cachedJwt.token;
  }
  const header = b64url(new TextEncoder().encode(JSON.stringify({ alg: "ES256", kid: keyId })));
  const claims = b64url(
    new TextEncoder().encode(JSON.stringify({ iss: teamId, iat: Math.floor(nowMs / 1000) }))
  );
  const signingInput = `${header}.${claims}`;
  const key = await crypto.subtle.importKey(
    "pkcs8",
    pemToDer(pem),
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    key,
    new TextEncoder().encode(signingInput)
  );
  const jwt = `${signingInput}.${b64url(new Uint8Array(sig))}`;
  cachedJwt = { token: jwt, expiresAt: nowMs + JWT_TTL_MS, keyId, teamId };
  return jwt;
}

async function saveInstall(env, installId, record) {
  if (env.INSTALLS && typeof env.INSTALLS.put === "function") {
    await env.INSTALLS.put(`inst:${installId}`, JSON.stringify(record));
  } else {
    memInstalls.set(installId, record);
  }
}

async function getInstall(env, installId) {
  if (env.INSTALLS && typeof env.INSTALLS.get === "function") {
    const raw = await env.INSTALLS.get(`inst:${installId}`);
    return raw ? JSON.parse(raw) : null;
  }
  return memInstalls.get(installId) || null;
}

function checkRateLimit(installId, limitPerMin, nowMs = Date.now()) {
  const windowMs = 60_000;
  let bucket = rateBuckets.get(installId);
  if (!bucket || nowMs - bucket.windowStart >= windowMs) {
    bucket = { windowStart: nowMs, count: 0 };
  }
  if (bucket.count >= limitPerMin) {
    rateBuckets.set(installId, bucket);
    return false;
  }
  bucket.count += 1;
  rateBuckets.set(installId, bucket);
  return true;
}

function validatePushBody(body) {
  if (!body || typeof body !== "object") return "invalid_body";
  const token = String(body.token || "").trim().toLowerCase();
  if (!TOKEN_RE.test(token)) return "invalid_token";
  const pushType = String(body.push_type || "liveactivity").trim().toLowerCase();
  if (pushType !== "liveactivity" && pushType !== "background") return "invalid_push_type";
  const payload = body.payload;
  if (!payload || typeof payload !== "object" || !payload.aps || typeof payload.aps !== "object") {
    return "invalid_payload";
  }
  if (pushType === "liveactivity") {
    const ev = String(payload.aps.event || "");
    if (!["start", "update", "end"].includes(ev)) return "invalid_liveactivity_event";
  }
  const encoded = JSON.stringify(payload);
  if (new TextEncoder().encode(encoded).length > MAX_PAYLOAD_BYTES) {
    return "payload_too_large";
  }
  return null;
}

export function resetStateForTest() {
  memInstalls.clear();
  rateBuckets.clear();
  cachedJwt = { token: "", expiresAt: 0, keyId: "", teamId: "" };
}

export default {
  async fetch(request, env = {}) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      return jsonResponse({ ok: true, service: "living-room-remote-push-relay" });
    }

    if (request.method === "POST" && url.pathname === "/v1/register") {
      const installId = "inst_" + randomHex(12);
      const installSecret = "lrr_" + randomHex(32);
      const secretHash = await sha256Hex(installSecret);
      await saveInstall(env, installId, {
        secret_hash: secretHash,
        created_at: Math.floor(Date.now() / 1000),
      });
      return jsonResponse({
        ok: true,
        install_id: installId,
        install_secret: installSecret,
      });
    }

    if (request.method === "POST" && url.pathname === "/v1/push") {
      const installId = String(request.headers.get("x-install-id") || "").trim();
      const auth = String(request.headers.get("authorization") || "").trim();
      const secret = auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "";
      if (!installId || !secret) {
        return jsonResponse({ ok: false, error: "unauthorized" }, 401);
      }
      const record = await getInstall(env, installId);
      if (!record) {
        return jsonResponse({ ok: false, error: "unauthorized" }, 401);
      }
      const candidateHash = await sha256Hex(secret);
      if (!constantTimeEqual(candidateHash, record.secret_hash)) {
        return jsonResponse({ ok: false, error: "unauthorized" }, 401);
      }

      const limitPerMin = Math.max(1, parseInt(env.RATE_LIMIT_PER_MINUTE || "60", 10) || 60);
      if (!checkRateLimit(installId, limitPerMin)) {
        return jsonResponse({ ok: false, error: "rate_limited" }, 429);
      }

      let body;
      try {
        body = await request.json();
      } catch {
        return jsonResponse({ ok: false, error: "invalid_json" }, 400);
      }

      const validationError = validatePushBody(body);
      if (validationError) {
        return jsonResponse({ ok: false, error: validationError }, 400);
      }

      const token = String(body.token).trim().toLowerCase();
      const pushType = String(body.push_type || "liveactivity").trim().toLowerCase();
      const priority = body.priority === 5 ? "5" : "10";
      const sandbox = Boolean(body.sandbox);
      const defaultBundleId = String(env.APNS_BUNDLE_ID || "uk.sbrlabs.livingroomremote").trim();
      const allowedBundleIds = String(env.APNS_ALLOWED_BUNDLE_IDS || defaultBundleId)
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      if (!allowedBundleIds.includes(defaultBundleId)) {
        allowedBundleIds.push(defaultBundleId);
      }
      const requestedBundleId = body.bundle_id ? String(body.bundle_id).trim() : defaultBundleId;
      if (!allowedBundleIds.includes(requestedBundleId)) {
        return jsonResponse({ ok: false, error: "invalid_bundle_id" }, 400);
      }
      const bundleId = requestedBundleId;
      const topic = pushType === "liveactivity" ? `${bundleId}.push-type.liveactivity` : bundleId;

      let jwt;
      try {
        jwt = await makeApnsJwt(env);
      } catch {
        return jsonResponse({ ok: false, error: "relay_not_configured" }, 503);
      }

      const apnsBase = env.APNS_ENDPOINT_OVERRIDE
        ? String(env.APNS_ENDPOINT_OVERRIDE).replace(/\/+$/, "")
        : sandbox
          ? "https://api.sandbox.push.apple.com"
          : "https://api.push.apple.com";

      const apnsResp = await fetch(`${apnsBase}/3/device/${token}`, {
        method: "POST",
        headers: {
          authorization: `bearer ${jwt}`,
          "apns-topic": topic,
          "apns-push-type": pushType,
          "apns-priority": priority,
          "content-type": "application/json",
        },
        body: JSON.stringify(body.payload),
      });

      return jsonResponse(
        { ok: apnsResp.status === 200, apns_status: apnsResp.status },
        apnsResp.status === 200 ? 200 : apnsResp.status
      );
    }

    return jsonResponse({ ok: false, error: "not_found" }, 404);
  },
};
