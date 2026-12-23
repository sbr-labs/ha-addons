# SBR Labs Home Assistant add-ons

Home Assistant add-ons for this house.

## Living Room Remote

Primary home server for the Living Room phone page and the Universal Remote 3 app. Serves the same API the page and app already use, talks to the Remote 3 while it is awake, and uses Home Assistant and the dock assigned on the Remote 3 when the remote is asleep or flat. A second home server on port `8793` can stay as the backup.

See [`living-room-remote/README.md`](living-room-remote/README.md).

Set the Remote 3 address in the add-on Configuration tab. Open the page at `http://<home-assistant-lan-ip>:8793`.

## PS5 Control

Home Assistant add-on that runs the [`ps5-control-uc`](https://github.com/sbr-labs/ps5-control-uc) daemon directly on your HAOS / HA Supervised box. Drives a PlayStation 5 over Sony Remote Play, exposes an HTTP API on port `8456` for the Unfolded Circle Remote 3 (or anything else: HA scripts, voice intents, custom dashboards).

See [`ps5-control/README.md`](ps5-control/README.md) for setup, pairing, and troubleshooting.

> **Coming from `ps5-mqtt`?** See the [migration cleanup notes](ps5-control/README.md#migrating-from-the-older-ps5-mqtt-add-on) — uninstall the old add-on and delete any 1883/8883 port-forwards you added for it. This add-on is LAN-only on `8456`.

## Add this repo to HA

Home Assistant → **Settings → Add-ons → Add-on Store → ⋮ → Repositories**, paste:

```
https://github.com/sbr-labs/ha-addons
```

Click **Add**, refresh.

## License

MIT — see [LICENSE](LICENSE).
