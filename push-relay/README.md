# Living Room Remote — APNs Push Relay (Cloudflare Worker)

Allows other users of the Living Room Remote Home Assistant add-on to receive lock-screen Live Activity updates without needing their own Apple Developer account or APNs private key.

## Privacy & Security
- Does not log APNs tokens, media titles, payloads, or IP addresses.
- Per-install registration (`POST /v1/register`) issues a random 256-bit secret; only the SHA-256 hash is stored in KV.
- Enforces per-install rate limits (60 pushes/min default) and APNs Live Activity payload validation.

## Local Test
```bash
node test/relay.test.mjs
```

## Deploying (when ready)
1. Create a Cloudflare KV namespace and set its ID in `wrangler.toml`.
2. Add your Apple APNs secrets via Wrangler (never commit them):
   ```bash
   wrangler secret put APNS_KEY_P8
   wrangler secret put APNS_KEY_ID
   wrangler secret put APNS_TEAM_ID
   ```
3. Deploy: `wrangler deploy`.
