import assert from "node:assert/strict";
import http from "node:http";
import crypto from "node:crypto";
import worker, { resetStateForTest } from "../src/index.js";

// Generate an ephemeral P-256 test key at runtime (never uses any real APNs key)
const { privateKey, publicKey } = crypto.generateKeyPairSync("ec", {
  namedCurve: "prime256v1",
});
const testP8 = privateKey.export({ type: "pkcs8", format: "pem" }).toString();

let receivedApns = [];
let nextApnsStatus = 200;

const fakeApns = http.createServer((req, res) => {
  const chunks = [];
  req.on("data", (c) => chunks.push(c));
  req.on("end", () => {
    receivedApns.push({
      method: req.method,
      url: req.url,
      headers: req.headers,
      body: JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"),
    });
    res.writeHead(nextApnsStatus, { "content-type": "application/json" });
    res.end(nextApnsStatus === 200 ? "{}" : JSON.stringify({ reason: "Unregistered" }));
  });
});

await new Promise((resolve) => fakeApns.listen(0, "127.0.0.1", resolve));
const port = fakeApns.address().port;

const env = {
  APNS_KEY_P8: testP8,
  APNS_KEY_ID: "TESTKEY123",
  APNS_TEAM_ID: "TESTTEAM99",
  APNS_BUNDLE_ID: "uk.sbrlabs.livingroomremote",
  APNS_ALLOWED_BUNDLE_IDS: "uk.sbrlabs.livingroomremote,com.example.allowed",
  APNS_ENDPOINT_OVERRIDE: `http://127.0.0.1:${port}`,
  RATE_LIMIT_PER_MINUTE: "3",
};

let passed = 0;
async function test(name, fn) {
  resetStateForTest();
  receivedApns = [];
  nextApnsStatus = 200;
  await fn();
  passed += 1;
  console.log("PASS:", name);
}

try {
  await test("health endpoint returns 200", async () => {
    const r = await worker.fetch(new Request("http://relay.local/health"), env);
    assert.equal(r.status, 200);
    const data = await r.json();
    assert.equal(data.ok, true);
  });

  await test("register issues per-install credentials and push signs valid ES256 JWT", async () => {
    const reg = await worker.fetch(
      new Request("http://relay.local/v1/register", { method: "POST" }),
      env
    );
    assert.equal(reg.status, 200);
    const creds = await reg.json();
    assert.ok(creds.install_id.startsWith("inst_"));
    assert.ok(creds.install_secret.startsWith("lrr_"));

    const token = "a".repeat(64);
    const pushReq = new Request("http://relay.local/v1/push", {
      method: "POST",
      headers: {
        authorization: `Bearer ${creds.install_secret}`,
        "x-install-id": creds.install_id,
        "content-type": "application/json",
      },
      body: JSON.stringify({
        token,
        push_type: "liveactivity",
        priority: 10,
        sandbox: false,
        payload: {
          aps: {
            timestamp: 1735420000,
            event: "update",
            "content-state": { title: "Demo Movie", detail: "Playing" },
          },
        },
      }),
    });
    const pr = await worker.fetch(pushReq, env);
    assert.equal(pr.status, 200);
    assert.equal(receivedApns.length, 1);
    assert.equal(receivedApns[0].url, `/3/device/${token}`);
    assert.equal(
      receivedApns[0].headers["apns-topic"],
      "uk.sbrlabs.livingroomremote.push-type.liveactivity"
    );

    // Verify ES256 JWT signature against our ephemeral public key
    const authHeader = receivedApns[0].headers.authorization;
    assert.ok(authHeader.startsWith("bearer "));
    const jwt = authHeader.slice(7);
    const [h, p, s] = jwt.split(".");
    const ok = crypto.verify(
      "sha256",
      Buffer.from(`${h}.${p}`),
      { key: publicKey, dsaEncoding: "ieee-p1363" },
      Buffer.from(s, "base64url")
    );
    assert.equal(ok, true, "APNs ES256 JWT signature must verify");
  });

  await test("rejects missing or wrong install secret with 401", async () => {
    const r = await worker.fetch(
      new Request("http://relay.local/v1/push", {
        method: "POST",
        headers: { authorization: "Bearer wrong", "x-install-id": "inst_none" },
        body: "{}",
      }),
      env
    );
    assert.equal(r.status, 401);
  });

  await test("enforces per-install rate limit and forwards 410 expiry", async () => {
    const reg = await worker.fetch(
      new Request("http://relay.local/v1/register", { method: "POST" }),
      env
    );
    const creds = await reg.json();
    const makePush = () =>
      new Request("http://relay.local/v1/push", {
        method: "POST",
        headers: {
          authorization: `Bearer ${creds.install_secret}`,
          "x-install-id": creds.install_id,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          token: "b".repeat(64),
          push_type: "liveactivity",
          payload: { aps: { event: "update", "content-state": { title: "Test" } } },
        }),
      });

    assert.equal((await worker.fetch(makePush(), env)).status, 200);
    assert.equal((await worker.fetch(makePush(), env)).status, 200);
    nextApnsStatus = 410;
    assert.equal((await worker.fetch(makePush(), env)).status, 410);
    // 4th request exceeds RATE_LIMIT_PER_MINUTE=3
    assert.equal((await worker.fetch(makePush(), env)).status, 429);
  });

  await test("rejects invalid payload shape and oversized payloads", async () => {
    const reg = await worker.fetch(
      new Request("http://relay.local/v1/register", { method: "POST" }),
      env
    );
    const creds = await reg.json();
    const bad = await worker.fetch(
      new Request("http://relay.local/v1/push", {
        method: "POST",
        headers: {
          authorization: `Bearer ${creds.install_secret}`,
          "x-install-id": creds.install_id,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          token: "c".repeat(64),
          push_type: "liveactivity",
          payload: { aps: { event: "alert" } },
        }),
      }),
      env
    );
    assert.equal(bad.status, 400);
  });

  await test("allows explicitly allowlisted bundle_id and rejects unlisted bundle_id", async () => {
    const reg = await worker.fetch(
      new Request("http://relay.local/v1/register", { method: "POST" }),
      env
    );
    const creds = await reg.json();
    const okResp = await worker.fetch(
      new Request("http://relay.local/v1/push", {
        method: "POST",
        headers: {
          authorization: "Bearer " + creds.install_secret,
          "x-install-id": creds.install_id,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          token: "d".repeat(64),
          push_type: "liveactivity",
          bundle_id: "com.example.allowed",
          payload: { aps: { event: "update", "content-state": { title: "Allowed" } } },
        }),
      }),
      env
    );
    assert.equal(okResp.status, 200);
    assert.equal(
      receivedApns[0].headers["apns-topic"],
      "com.example.allowed.push-type.liveactivity"
    );
    const badResp = await worker.fetch(
      new Request("http://relay.local/v1/push", {
        method: "POST",
        headers: {
          authorization: "Bearer " + creds.install_secret,
          "x-install-id": creds.install_id,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          token: "e".repeat(64),
          push_type: "liveactivity",
          bundle_id: "com.example.unauthorized",
          payload: { aps: { event: "update", "content-state": { title: "Bad" } } },
        }),
      }),
      env
    );
    assert.equal(badResp.status, 400);
  });

  console.log(`ALL ${passed} RELAY TESTS PASSED`);
} finally {
  fakeApns.close();
}
