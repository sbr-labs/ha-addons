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

The phone info bar and Live Activity read programme or media time from this add-on. Now-playing is read from the Sky Q box, Apple TV, PlayStation, HEOS, Blu-ray player, television, and receiver. The Sky Q box address is read from the Home Assistant Sky Q setup already on the box. The current Sky Q app is read from the box itself. Sky Q app artwork uses the stored app logos. Live television and recordings use the programme image from the box. After a volume or mute command, the add-on shows the expected receiver volume straight away and then confirms it from the receiver.

While the app is closed, elapsed time can keep moving from the last Live Activity snapshot. A channel, programme, pause, or volume change can be pushed from this add-on after the phone registers a Live Activity token. The Apple push key stays in private add-on data. A new artwork picture still needs the app to save that picture on the phone, because the Live Activity cannot download it.
