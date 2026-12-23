# Living Room Remote

Primary home server for the Living Room phone page and the Universal Remote 3 app.

## Setup

1. Install **Living Room Remote** from this repository.
2. In the Configuration tab, set the Remote 3 LAN address and any fallback entity ids used in this home.
3. Start the add-on.
4. Open `http://<home-assistant-lan-ip>:8793` on the home Wi-Fi.

The add-on reads Home Assistant and Unfolded Circle credentials from the Home Assistant config already on the box. Do not paste tokens or dock passwords into the add-on options. Do not expect the add-on image to contain home addresses.

## App Settings

In Universal Remote 3, tap Settings and enter:

```
http://<home-assistant-lan-ip>:8793
```

If Home Assistant is unavailable, use the backup home server address instead.

## Fallback

While the Remote 3 is awake, this add-on sends commands to the remote. While the remote is asleep or flat, the add-on keeps the last activity and saved buttons, and uses Home Assistant and the dock assigned on the Remote 3 for fallback commands.
