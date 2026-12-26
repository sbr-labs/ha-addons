# Living Room Remote

Primary home server for the Living Room phone page and the Universal Remote 3 app.

## Setup

1. Install **Living Room Remote** from this repository.
2. In the Configuration tab, set the Remote 3 LAN address and any fallback entity ids used in this home.
3. Start the add-on.
4. Open `http://<home-assistant-lan-ip>:8793` on the home Wi-Fi.

The add-on reads Home Assistant and Unfolded Circle credentials from the Home Assistant config already on the box. Do not paste tokens or dock passwords into the add-on options. Do not expect the add-on image to contain home addresses.

## App Settings

Universal Remote 3 finds this add-on on the home network. If discovery fails, open Settings and enter the server address. If Home Assistant is unavailable, the app uses the backup server when that server is advertised.

## Fallback

While the Remote 3 is awake, this add-on sends commands to the remote. While the remote is asleep or flat, the add-on keeps the last activity and saved buttons, and uses Home Assistant and the dock assigned on the Remote 3 for fallback commands.

The phone info bar and Live Activity read programme or media time from this add-on. The add-on uses the Remote 3 activity player while the remote is awake. For Sky Q live TV it can also use the current programme start and length when the player has no duration. The Sky Q box address is read from the Home Assistant Sky Q setup already on the box.
