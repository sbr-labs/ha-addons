# Living Room Remote

Primary home server for the Living Room phone page and the Universal Remote 3 app.

## Setup

1. Install **Living Room Remote** from this repository.
2. In the Configuration tab, set the Remote 3 LAN address and any fallback entity ids used in this home.
3. Start the add-on.
4. Open `http://<home-assistant-lan-ip>:8793` on the home Wi-Fi.
5. Tap **Edit** to choose Home Assistant devices, lights, extra buttons, and the page order, then tap **Save layout**.

The Configuration tab cannot list live Home Assistant entities. The first start copies the current Configuration choices into the saved layout, so an existing setup stays until someone saves a change.

The add-on reads Home Assistant and Unfolded Circle credentials from the Home Assistant config already on the box. Do not paste tokens or dock passwords into the add-on options. Do not expect the add-on image to contain home addresses.

## App Settings

Universal Remote 3 finds this add-on on the home network. If discovery fails, open Settings and enter the server address. If Home Assistant is unavailable, the app uses the backup server when that server is advertised.

## Fallback

While the Remote 3 is awake, this add-on sends commands to the remote. While the remote is asleep or flat, the add-on keeps the last activity and saved buttons, and sends PlayStation, Sky Q, Apple TV, volume, and cached Blu Ray commands through Home Assistant or a configured dock. Voice on Sky Q, Apple AirPlay, and HEOS sends search to the Sky Q box, and a long press sends Help. Sky Q FIX, Sky Input, BBC iPlayer FIX, PlayStation Fix, and Recover HDMI talk to the Sky Q box, television, and receiver. PlayStation Fix also wakes the PlayStation through PlayStation control. Connect and Disconnect go to PlayStation control, and PS hold holds the PS button for 1 second before releasing. Sky Q, Apple AirPlay, and HEOS direction, channel, and playback buttons go to the Sky Q box. Apple TV channel buttons go to the Apple TV remote. Blu Ray channel buttons go to the television. Audyssey goes to the receiver. Power Off uses the saved room off steps and leaves the PlayStation on, including while Remote 3 is asleep. Activity start uses the saved start steps already on the add-on when Remote 3 is asleep. Apple TV App Switcher sends Home twice. Amazon Stick buttons cannot be sent while the stick is off. Volume, Mute, and Audyssey on that activity still go to the receiver.

Mapped media buttons such as Previous, Next, and Stop stay on the phone page. When the current activity can seek, the page shows a media time slider.

## Live Activity Push

The add-on can register an iOS Live Activity push token via `POST /api/live-activity` and push now-playing updates while the app is closed when Apple push credentials are present in private add-on data (see `apns.example.json`).

The phone info bar and Live Activity read programme or media time and artwork directly from the Sky Q box, Apple TV, PlayStation, HEOS, Blu-ray player, television, and receiver (falling back to Home Assistant when needed). Sky Q app artwork uses the bundled app logos, live TV and recordings use the programme image from the box, and receiver volume updates immediately after volume or mute commands.
