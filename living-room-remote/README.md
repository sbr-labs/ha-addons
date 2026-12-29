# Living Room Remote add-on

[![Add repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fsbr-labs%2Fha-addons)

Works standalone (no Remote 3 required) or alongside an Unfolded Circle Remote 3, with direct device drivers for Denon/HEOS, LG webOS, Amazon Fire TV, IR via Dock, and generic Home Assistant entities. Opens directly in the Home Assistant sidebar.

Primary home server for the Living Room phone page and the Universal Remote 3 app.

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

## Setup Wizard & Phone Pairing

1. Install and start the add-on, then open **Living Room Remote** in the Home Assistant sidebar (or `http://<home-assistant-lan-ip>:8793/wizard`).
2. Follow the 5-step **Setup Wizard** to pick your devices (works standalone without a Remote 3, or alongside an Unfolded Circle Remote 3).
3. Scan the one-time **QR code** from the companion iOS app to pair your phone with a per-device token.
4. For lock-screen Live Activity updates without your own Apple Developer key, set `push_mode: relay` in the Configuration tab (the default public relay URL is pre-filled, or deploy your own from `push-relay/`).

## Manual Setup & Legacy Configuration

1. Install the add-on and set the Remote 3 address on the Configuration tab.
2. Leave the device fields blank to use the common defaults: LG or webOS television, Denon receiver, Sky Q, Apple TV, PlayStation, and Blu-ray, when those Home Assistant items can be recognised by name.
3. Start the add-on and open the web page.
4. Tap **Edit** to pick any Home Assistant item, change lights and buttons, and save the layout.

The Home Assistant Configuration tab cannot show a live entity picker. **Edit** is where a user chooses their own devices, buttons, and layout. An existing saved layout is kept.

The Configuration tab still holds the Remote 3 address, dock addresses, and the first entity values used to seed the page.

The Universal Remote 3 app finds this add-on on the home network. If discovery fails, tap the gear at the top right and enter the server address. If Home Assistant is unavailable, the app uses the backup server when that server is advertised.

## What it serves

The add-on serves the same API the page and the app already use:

- `GET /` — phone page
- `GET /edit` — page editor
- `GET /api/status`
- `GET /api/now` — current activity, direct now-playing details, artwork, and timeline
- `GET /api/setup` — saved layout and role list
- `GET /api/entities` — Home Assistant items available to pick
- `POST /api/setup` — save the chosen devices, buttons, and layout
- `GET /api/controls?entity_id=`
- `GET /api/artwork?id=` — activity or button artwork, served by this add-on
- `GET /api/power` — power plan only
- `GET /api/live-activity` — whether a Live Activity push token is registered
- `POST /api/activity`, `/api/button`, `/api/control`, `/api/seek`, `/api/fallback`, `/api/screen`, `/api/power`, `/api/ir`, `/api/wake`, `/api/live-activity`

While the remote is awake, commands go to the Remote 3. While it is asleep, the page and the app still send activity buttons. PlayStation buttons go to PlayStation control, Sky Q and the first copies of the TV apps go to Sky Q, Apple TV and the second copies of the TV apps go to Apple TV, volume uses the configured AVR, and Blu Ray uses a configured dock when a learned code is cached. Voice on Sky Q, Apple AirPlay, and HEOS sends search to the Sky Q box, and a long press sends Help. Sky Q FIX, Sky Input, BBC iPlayer FIX, PlayStation Fix, and Recover HDMI talk to the Sky Q box, television, and receiver. Connect and Disconnect go to PlayStation control, and PS hold holds the PS button for 1 second before releasing. Sky Q, Apple AirPlay, and HEOS direction, channel, and playback buttons go to the Sky Q box. Apple TV channel buttons go to the Apple TV remote. Blu Ray channel buttons and the saved Back hold go to the television. Audyssey goes to the receiver. Power Off uses the saved room off steps and leaves the PlayStation on, including while Remote 3 is asleep. Activity start uses the saved start steps already on the add-on when Remote 3 is asleep. Apple TV App Switcher sends Home twice. Amazon Stick is off, and its control ports stay closed while it is off. Stick buttons are not sent, and the stick is not turned on. Volume, Mute, and Audyssey on that activity still go to the receiver.

## Configuration

Required:

- Remote 3 LAN address

Optional, used for fallback while the remote is asleep:

- Dock addresses, with another entry if more than one dock is used
- Remote 3 MAC address for the wake packet
- Home Assistant entity ids for the activity select, TV, AVR, Sky Q, Apple TV, PlayStation, Blu-ray, lights, and screen buttons
- Unfolded Circle entity ids for Screen and Blu-ray IR

After the add-on is running, use **Edit** on the phone page to pick those Home Assistant items from a list and to change the buttons and layout.

Listen port defaults to `8793`.

The add-on uses host networking so the phone and the app can reach it on the Home Assistant LAN address.

## License

MIT — see [LICENSE](../LICENSE).
