# Living Room Remote add-on

Home server for the phone page and the Universal Remote 3 app. A new install starts blank.

The page and the app talk to this add-on. They do not call the Remote 3. This add-on talks to the Remote 3 while it is awake. When the remote is asleep or flat, it still shows the last activity and the saved buttons, and it can send some fallback commands through Home Assistant or the dock assigned on the Remote 3.

A second home server on port `8793` can stay as the backup.

## Add this repo to HA

Home Assistant → **Settings → Add-ons → Add-on Store → ⋮ → Repositories**, paste:

```
https://github.com/sbr-labs/ha-addons
```

Click **Add**, refresh. **Living Room Remote** appears in the store. Install it, fill in the Configuration tab, then **Start**.

This add-on reads the Unfolded Circle integration credentials already stored by Home Assistant. Do not paste API keys, tokens, or dock passwords into the Configuration tab.

## Addresses

Set the Remote 3 address and each dock address in the add-on Configuration tab. Add another dock entry if this home has more than one. The add-on does not ship home addresses.

On the home Wi-Fi, open `http://<home-assistant-lan-ip>:8793`.

## Fresh setup

1. Install the add-on. Device fields can stay blank.
2. Set the Remote 3 address if this home has one.
3. Start the add-on and open the phone page.
4. Tap **Edit**. Add any Home Assistant device, then edit lights, buttons, activity buttons, and the page order.
5. Tap **Save layout**. The phone page and the app use that saved layout.

The Configuration tab cannot list live Home Assistant items. **Edit** is where a person adds devices and changes the layout. If Configuration already has entity ids, the first start copies those choices into the saved layout so an existing setup stays until someone saves a change.

The Universal Remote 3 app finds this add-on on the home network. If discovery fails, tap the gear at the top right and enter the server address. If Home Assistant is unavailable, the app uses the backup server when that server is advertised.

## What it serves

The add-on serves the same API the page and the app already use:

- `GET /` — phone page
- `GET /edit` — add devices and edit the layout and buttons
- `GET /api/status`
- `GET /api/setup` — saved layout
- `GET /api/entities` — Home Assistant items available to pick
- `POST /api/setup` — save devices, buttons, and layout
- `GET /api/controls?entity_id=`
- `GET /api/artwork?id=` — activity or button artwork, served by this add-on
- `GET /api/power` — power plan only
- `POST /api/activity`, `/api/button`, `/api/control`, `/api/fallback`, `/api/screen`, `/api/power`, `/api/ir`, `/api/wake`

While the remote is awake, commands go to the Remote 3. While it is asleep, activity buttons stay visible and disabled, volume can use the configured AVR through Home Assistant, lights use the configured Home Assistant entities, Screen uses the configured screen buttons, and cached learned Blu Ray Display, Info, or cursor commands can go through a configured dock.

## Configuration

Optional:

- Remote 3 LAN address, if this home has a Remote 3

Optional, used for fallback while the remote is asleep:

- Dock addresses, with another entry if more than one dock is used
- Remote 3 MAC address for the wake packet
- Home Assistant entity ids for the activity select, TV, AVR, Sky Q, Apple TV, PlayStation, Blu-ray, lights, and screen buttons
- Unfolded Circle entity ids for Screen and Blu-ray IR

Listen port defaults to `8793`.

The add-on uses host networking so the phone and the app can reach it on the Home Assistant LAN address.

## License

MIT — see [LICENSE](../LICENSE).
