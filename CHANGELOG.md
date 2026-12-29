# Changelog

All notable changes to the SBR Labs HA add-ons repo are recorded here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning is [SemVer](https://semver.org/spec/v2.0.0.html).

## PS5 Control [0.5.18] - 2026-12-29

### Fixed
- **Reconnect** always closes the existing Remote Play session and opens a fresh one when the PlayStation is on.
- The background keepalive check closes dead or silently stale sessions and leaves them disconnected, so it does not reconnect over a DualSense or DualShock controller. The next button press or explicit reconnect opens a new session.

### Changed
- Button presses skip the PlayStation status lookup when the Remote Play session is healthy and still receiving data, making controls more responsive.
- Connecting skips the Remote Play network test and uses the default stream settings, reducing typical reconnect time from about 4 seconds to about 1 second.
- Overlapping button presses, including rapid repeated presses, are sent one at a time so one press cannot release another early.

## Living Room Remote [1.1.0] - 2026-12-29

### Added
- **5-step Setup Wizard (`/wizard`):** Guided browser setup for choosing room mode (standalone or with an Unfolded Circle Remote 3), selecting volume/TV/media devices from Home Assistant, configuring activities, and pairing phones.
- **Per-phone QR pairing (`/api/pair/*`):** One-time QR codes and 256-bit per-device bearer tokens so the companion iOS app connects without manual server entry.
- **Configurable room & driver architecture (`room_config.py`, `drivers/`):** Standalone support with no Remote 3 required, plus direct drivers for Denon/HEOS, LG webOS, Amazon Fire TV (with Unfolded Circle integration and Dock IR / AVS-3 switching), and generic Home Assistant entities.
- **APNs Live Activity push relay support (`push-relay/`):** Optional Cloudflare Worker relay (`push_mode: relay`) so installs receive lock-screen Live Activity updates without needing their own Apple Developer account or APNs private key.
- **Home Assistant sidebar Ingress:** Open the remote, editor, and setup wizard directly from the Home Assistant sidebar.

### Fixed
- **Live Activity push-to-start recovery:** Include Apple's required `alert` block and strip null fields on push-to-start payloads so Live Activities automatically restart after overnight expiry.
- **Now-playing source mapping:** Route duplicate Apple TV app activities (`Disney+ 2`, `Netflix 2`, `Prime 2`, `DAZN 2`), LG TV app activities, and `Apple AirPlay` to their actual playback devices instead of falling back to Sky Q.
- **PlayStation hold fallback:** Accept unmapped `PS:long` hold commands directly via the PlayStation controller fallback.

## Living Room Remote [1.0.23] - 2026-12-27
- Denon volume, mute and power are read from the receiver HTTP status first, so half-step volume is shown. If that reading fails or is stuck at 30% muted while the other reading disagrees, the smoothed UPnP reading is used instead.
- Denon volume readings over UPnP are smoothed to prevent repeated Live Activity updates. HTTP status is used only as a fallback after it has been verified as current.
- Denon volume and mute are now read directly over UPnP, even when another client holds the receiver's telnet connection. Failed reads show the volume as unknown.
- Now-playing updates no longer wait for slow receiver or artwork requests. Live TV falls back to another image from the same programme or series, then the Sky channel logo, when the current programme image is unavailable.
- Sky Q recordings now show the recording title, channel, series and episode, synopsis, programme artwork and a time bar, with recording details cached by recording ID.
- Keep a single persistent Apple TV `pyatv` connection with automatic reconnect/backoff and FIFO command ordering, plus skip stale Home Assistant seek data for Sky Q apps.

### Changed
- Sky Q buttons, pages, and channel shortcuts now go directly to the Sky Q box even while Remote 3 is awake, with Home Assistant and Remote 3 kept as fallbacks.
- PlayStation hardware buttons (keeping the 1s PS hold) and power-on/wake now go directly to the PlayStation control service.
- Apple TV keys, App Switcher (double Home), stop, sleep, and media seek now go directly to Apple TV over pyatv, with Home Assistant and Remote 3 as fallbacks.
- LG TV Info now uses direct webOS control first, and `/api/status` device states prefer direct device snapshots.
- Improved two-way activity sync: `/api/now` refreshes Remote 3 activity state on reconnect and periodically while awake, awake Power Off clears non-PlayStation activities on Remote 3, and asleep activity changes show immediately in the app.

- Sky Q app now-playing now sends a non-empty `Sky Q` detail line (with cleared position/duration) so the phone info bar never retains the previous live TV programme when switching into an app.

## Living Room Remote [1.0.22] - 2026-12-27

### Fixed
- Volume up, volume down, and mute commands now go directly to the receiver with immediate display updates even while Remote 3 is awake, instead of waiting on a Remote 3 round-trip and cache refresh.

## Living Room Remote [1.0.21] - 2026-12-27

### Added
- Direct now-playing, timeline, and artwork reads from living-room devices (`direct_now.py` and bundled Sky Q `sky_app_icons/`), including Sky Q live TV and recording programme info/images, Apple TV, PlayStation game cover art, HEOS, Blu-ray, TV, and immediate Denon receiver volume feedback, with Home Assistant fallback.

## Living Room Remote [1.0.20] - 2026-12-27

### Added
- Live Activity push updates while the phone app is closed (`/api/live-activity`, `live_activity.py`, `apns.example.json`).

## Living Room Remote [1.0.19] - 2026-12-27

### Fixed
- PlayStation PS hold now holds the PS button for 1 second before releasing (and still releases if interrupted) instead of acting like a short tap.

## Living Room Remote [1.0.17] - 2026-12-23

### Changed
- Activity controls include the Remote 3 touchscreen pages, including pages that only show media or the activity image.

## Living Room Remote [1.0.16] - 2026-12-23

### Fixed
- The media time slider follows playback while media is playing, and dragging it still seeks.

## Living Room Remote [1.0.15] - 2026-12-23

### Changed
- Every activity shows Screen on and Screen off at the top, matching Sky Q.

## Living Room Remote [1.0.14] - 2026-12-23

### Fixed
- When two activities share a name, the phone follows the one that is on,
  including its buttons and now-playing info.

## Living Room Remote [1.0.13] - 2026-12-23

### Fixed
- TV apps that play through Apple TV show the Apple TV title and artwork when
  the Apple TV player provides them.

## Living Room Remote [1.0.12] - 2026-12-23

### Fixed
- Icon-only activity page buttons keep a label, including Sky channel
  shortcuts that only store the channel in the command.
- The PlayStation Record button is labelled PS, matching the Remote 3 command.
- Mapped long-press commands are available as their own buttons.

## Living Room Remote [1.0.11] - 2026-12-23

### Added
- Mapped Previous, Next, Stop, Play, and Pause buttons stay visible when the
  installed app playback row only draws Record, Rewind, Play/Pause, and Fast
  Forward.
- The phone page shows a media time slider when Home Assistant or the Remote 3
  can seek the current activity.

## Living Room Remote [1.0.6] - 2026-12-23

### Added
- The add-on advertises the Living Room Remote server on the local network so
  the app can find it without a saved address. Home Assistant is advertised as
  the primary server.

## Living Room Remote [1.0.5] - 2026-12-23

### Fixed
- Button commands no longer wait for the sleeping remote to time out on every
  tap. The add-on reuses a recent awake check, so volume and other commands
  answer promptly.

## Living Room Remote [1.0.4] - 2026-12-23

### Changed
- Configuration now lists dock addresses as generic dock entries. Another dock
  can be added when needed. Existing dock addresses stay in the private
  Configuration and are not stored in this repository.

## Living Room Remote [1.0.3] - 2026-12-23

### Added
- The add-on serves activity and button artwork from the Remote 3 when the
  remote can provide it, and from Home Assistant when a media player has a
  picture. The phone and the app load that artwork from this add-on. Home
  Assistant picture tokens stay on the server.

## Living Room Remote [1.0.2] - 2026-12-23

### Fixed
- While the remote is off or asleep, the add-on returns the saved buttons for
  the current activity instead of refusing the controls request.

## Living Room Remote [1.0.1] - 2026-12-23

### Changed
- The add-on Info description now says fallback uses Home Assistant and the
  dock assigned on the Remote 3, not the Sub Dock.

## Living Room Remote [1.0.0] - 2026-12-23

### Added
- New add-on **Living Room Remote**. It is the primary home server for the
  Living Room phone page and the Universal Remote 3 app.
- Serves the same API the page and app already use on port `8793`.
- Talks to the Remote 3 while it is awake. When the remote is asleep or flat,
  it keeps the last activity and saved buttons, and uses Home Assistant and
  the Sub Dock for the same fallback commands as the Mac mini server.
- Reads Home Assistant and Unfolded Circle credentials from the existing
  Home Assistant config. Secrets are not stored in the image and are not logged.
- Address and entity defaults are blank. Home addresses stay in the add-on
  Configuration tab after install.
- A second home server on port `8793` can stay as the backup.

## PS5 Control

## [0.5.17] - 2026-12-28

### Fixed
- A reconnect request no longer drops a Remote Play session that is already working. Previously it closed the live session and opened a new one straight away, and the PS5 refused the new one with "Another Remote Play session is connected to host" until the old slot was released.
- Before opening a new session, any existing session is stopped properly, including one that never finished connecting, and the add-on waits briefly for the PS5 to release it.
- If the PS5 still reports another Remote Play session, connecting is retried with a short backoff instead of failing straight away.
- Disconnect now uses the same lock as reconnect, so the two cannot overlap.

## [0.5.16] - 2026-12-27

### Fixed
- Cover downloads now read the full image instead of stopping after the first chunk, reject truncated or placeholder covers from the daemon cache, and append a short image fingerprint to the cover URL so Remote 3 reloads when artwork changes.

## [0.5.15] - 2026-12-23

### Fixed
- PlayStation status checks no longer block the control service; slow discovery no longer stalls health checks or button presses.
- A Remote Play connect that never finishes now times out instead of holding the session lock.
- Added add-on health watchdog and automatic exit if the event loop stops so Supervisor can restart the service cleanly without disturbing an active PlayStation session.

## [0.5.14] - 2026-12-23

### Fixed
- A Remote Play session that is connected but not ready for buttons is rebuilt before a press is accepted.

## [0.5.13] - 2026-12-21

### Added
- Optional local home-screen image at `/data/home_image.png`. When that
  file exists (and `home_image_url` is blank), `/home_image` serves it
  instead of the bundled gamepad art. Lets a personal PS5 wordmark live
  only on the HAOS box without shipping Sony trademarks in the add-on
  image. Drop the PNG into the add-on's data folder and restart.

## [0.5.12] - 2026-12-21

### Fixed
- **Cover art flashed on then disappeared.** A successful empty Sony
  presence poll immediately wiped the last title, so intermittent blanks
  sent the Remote back to the home image. Empty polls now **hold** the
  last known title for 3 minutes (`PRESENCE_EMPTY_HOLD_S`); only a long
  empty streak clears it. Error/429 cache keep is 5 minutes. Held title
  is cleared when the PS5 goes to rest.

## [0.5.11] - 2026-12-21

### Fixed
- **False "DIFFERENT account" warning** after a correct npsso paste. Remote
  Play credentials store the PSN user id as little-endian base64 (same as
  `pair.py` / Chiaki); the comparison helper was decoding big-endian, so a
  matching account looked like a mismatch. Fixed endianness; log now
  confirms when tokens match pairing. Empty-title hint while the PS5 is on
  now points at Appear Offline / game-activity privacy instead of blaming
  the wrong npsso.

## [0.5.10] - 2026-12-21

### Fixed
- **npsso setup docs** now match the working Sony flow: sign out/in at
  https://store.playstation.com first, then open
  https://ca.account.sony.com/api/v1/ssocookie in the same browser. Documents
  the common `invalid_grant` / "Invalid login" / `error_code` 20 response
  (stale or missing sign-in) and how to recover. Add-on Configuration field
  help text updated to match.

## [0.5.9] - 2026-12-21

### Fixed
- **Cover art stayed on the default home image when PSN tokens belonged to
  a different account than Remote Play pairing.** The daemon now warns on
  startup if those accounts differ, prefers a freshly pasted npsso over
  saved tokens (so a correct paste replaces the wrong account), and logs
  a clear hint when Sony reports no title while the PS5 is on.
- `/state` no longer publishes `http://127.0.0.1:...` image URLs. Loopback
  Host headers are rewritten to the box's LAN IP (or `DAEMON_PUBLIC_HOST`)
  so the Remote 3 can fetch `/cover` and `/home_image` from the LAN.

## [0.5.8] - 2026-12-21

### Fixed
- **Game artwork now follows the title that is running now.** The daemon
  no longer reuses the previous game's PS Store cover when the current
  title has no image yet. Presence parsing accepts the title icon Sony
  often returns, prefers the title for the console's current platform,
  and looks up catalog art for that title id.
- Cover art refreshes while the PS5 is on even when this daemon has no
  Remote Play session, so HDMI play still updates the widget.
- `/state` publishes a daemon-local `/cover?title=...` URL. The Remote 3
  fetches that from the LAN, and the URL changes when the title changes,
  which is what makes the media widget reload the picture.
- A failed presence refresh keeps the last title only for a short window,
  then drops it instead of leaving yesterday's game on screen.

## [0.5.7] - 2026-05-11

### Fixed
- Broadened the `_save_tokens()` fallback catch from four specific
  errnos (EBUSY/EBADF/ETXTBSY/EXDEV) to any `OSError` on the rename
  step. Some bind-mount / overlay / shared-fs setups raise other
  errnos (EPERM, EACCES, EINVAL, EROFS) that v0.5.6 wouldn't have
  caught. Verified by Docker test that real errors (read-only fs,
  permission denied) still surface from the direct-write fallback,
  so nothing is silently swallowed. Real Docker bind-mount EBUSY
  case (the v0.5.5 → 0.5.6 reporter's situation) confirmed
  resolved end-to-end before push this time.

## [0.5.6] - 2026-05-11

### Fixed
- **`EBUSY: Device or resource busy` when saving PSN tokens.** The
  atomic write pattern (write to `.tmp` → rename onto target) fails
  on Docker **single-file bind mounts** because the bind-mount holds
  the inode of the target — `os.replace()` then errors with EBUSY,
  EBADF, ETXTBSY, or EXDEV depending on platform. v0.5.6 detects
  these errnos and falls back to a direct write (open target with
  truncate + write). Loses the crash-mid-write protection, but the
  rare race window is a fair trade for working on every Docker setup.
  Mostly affects standalone `docker compose` users; HA add-on's
  `/data` is a regular HA-managed volume and doesn't hit this.

## [0.5.5] - 2026-05-10

### Fixed
- **`IsADirectoryError` on first start for some users.** When the daemon
  tried to read `/data/psn_tokens.json` and the path was a directory
  (rather than a file), the resulting traceback would block PSN
  presence from initialising. Now the daemon detects this case and
  logs a clear "remove the directory and recreate as an empty file"
  message, then continues running with PSN presence disabled until the
  user follows the instruction. (HA add-on installs aren't typically
  affected — this is mostly a Docker bind-mount gotcha hitting
  standalone `docker compose` users; including the same defensive
  check in the addon for safety.)

## [0.5.4] - 2026-05-10

### Fixed
- **Rate-limit regression introduced in 0.5.3.** Combining the
  instant-fetch-on-button-press with a 2 s fast-poll caused Sony to
  return HTTP 429 ("Too Many Requests") on `basicPresences`, which
  blanked the widget — `app` came back empty even while a game was
  running. v0.5.4 adds two protections so this can't happen again:
  - **Min-fetch interval** (`PSN_MIN_FETCH_INTERVAL_S`, default 5 s).
    Even if 50 button presses fire in a second, Sony only sees one
    presence call every 5 s. Caller gets the cached result during the
    cooldown so the widget stays populated.
  - **Exponential backoff on 429.** When Sony rate-limits, the daemon
    waits 30 s → 1 min → 2 min → 5 min before retrying instead of
    hammering. First successful call resets the backoff. Cached
    presence is served throughout so the widget never goes blank.
- Fast-poll cadence raised back to **8 s** (was 2 s in 0.5.3) to stay
  comfortably under Sony's threshold under normal load.

## [0.5.3] - 2026-05-10

### Changed
- **Cover art now updates within ~1 second of any button press.** The
  presence loop wakes up immediately on every `/button` call (via an
  asyncio event) instead of waiting for the next poll cadence. So as
  soon as you launch a new game from the Remote 3, the new cover art
  flows to the widget on the next event-loop tick (~hundreds of
  milliseconds), not 5–15 seconds later.
- Fast-poll cadence further reduced from 5 s to 2 s for the active
  window after a button press.
- **Sony CDN size hint added (`?w=1920`)** to the cover-art URL. The
  Remote 3 firmware appears to render the 4K source at a smaller
  fixed size; asking Sony for a 1080p image instead tends to produce
  a larger / sharper widget render.
- Cover-art cache schema bumped — covers fetched under the old
  preference order will be re-fetched once after this update.

### Added
- `PSN_COVER_ART_PREFERENCE` env var — comma-separated list of Sony's
  image types in fallback order. Default
  `SIXTEEN_BY_NINE_BANNER,GAMEHUB_COVER_ART,FOUR_BY_THREE_BANNER,MASTER,PORTRAIT_BANNER`.
  Override if your widget is shaped differently from default (e.g.
  set `MASTER` first if you've configured a square widget tile).

## [0.5.2] - 2026-05-10

### Changed
- **Cover art appears faster.** Default presence-poll interval lowered
  from 30 s to 15 s, plus a new activity-aware mode: when a button has
  been pressed within the last 60 s, the daemon polls every 5 s
  instead of every 15 s. So when you're actively switching games,
  the widget catches up much quicker. Knobs:
  `PSN_PRESENCE_POLL_S` (idle), `PSN_PRESENCE_FAST_POLL_S`,
  `PSN_PRESENCE_ACTIVITY_WINDOW_S`.
- **Cover art preference reordered.** `SIXTEEN_BY_NINE_BANNER` is now
  the top choice over `GAMEHUB_COVER_ART` — Sony's banner art is
  explicitly composed for widescreen widget tiles, so it tends to
  fill the Remote 3 media-player widget without letterboxing.
  GAMEHUB_COVER_ART remains the fallback. The cached cover for
  already-fetched titles will refresh the next time the title changes.

## [0.5.1] - 2026-05-10

### Changed
- README now has a dedicated step-by-step **"Get live game cover art
  on the media-player widget"** section walking users through getting
  their npsso from Sony's ssocookie URL, pasting it into the
  Configuration tab, confirming the log lines, and (optionally)
  clearing the field once saved tokens take over. Existing v0.5.0
  users will see this in the addon page docs the next time they look
  at the add-on. Docs only — no code change.

## [0.5.0] - 2026-05-10

### Added
- **Live game cover art on the media-player widget (PSN presence).**
  PS5 firmware 13.x stripped the running-app metadata from the local
  DDP broadcast, so the daemon's `app_name` / `app_id` had been empty
  regardless of what was playing. This release adds an optional PSN
  REST client that fills that gap directly from Sony's "currently
  playing" endpoint — same data source the PlayStation mobile app
  uses. The Remote 3 widget now shows live game cover art (Call of
  Duty, Spider-Man, GT7, etc.) when a PSN-catalogued title is
  running, instead of always showing the fallback home image.
- **One-time setup** via a new `psn_npsso_token` field in the addon
  Configuration tab (password input). Paste your npsso cookie from
  https://ca.account.sony.com/api/v1/ssocookie once; the daemon
  exchanges it for OAuth tokens persisted at `/data/psn_tokens.json`
  and never asks again (refresh tokens auto-roll). Leaving the field
  blank disables presence and the daemon behaves as before.
- **Catalog cover-art fallback.** When Sony's presence response omits
  the cover URL for a title (happens for some games), the daemon
  queries the public PSN catalog endpoint to fetch the
  `GAMEHUB_COVER_ART` (16:9, fills the Remote 3 widget). Per-title
  cache so it's one extra HTTP call per title change, never per poll.
- Three knobs for power users: `PSN_PRESENCE_POLL_S` (default 30s)
  and `PSN_TOKENS_PATH` env vars in addition to the addon UI field.

### Changed
- `/state` now returns real `app` / `app_id` / `image_url` whenever
  presence is enabled and Sony reports a title (works around the
  empty-DDP issue). Falls back to DDP when presence is disabled or
  no PSN token is available.

### Removed
- DRM auto-disconnect watcher (added in v0.4.25). After real-world
  testing, only Sky Go and HBO Max actually require tearing down
  Remote Play to play; auto-disconnecting on a long list of apps
  was solving a non-problem and silently disabling the Remote 3
  during streaming was surprising. The `/disconnect?pause=N` and
  `/reconnect` HTTP endpoints remain — use them in a Remote 3
  activity or HA script for the apps that genuinely need it.

## [0.4.29] - 2026-05-09

### Changed
- **Default home image is now 16:9 (1024×576)** to match the Remote 3
  media-player widget aspect ratio — same dimensions Sky Q programme
  artwork uses. Previous PNG was 800×800 square so it letterboxed or
  cropped on the widget. The bundled gamepad illustration now fills
  the widget edge-to-edge.

### Added
- README pointer for users who'd prefer the official PS5 wordmark on
  the widget — paste a Wikimedia-hosted PNG render URL into the
  Configuration tab, no redistribution involved.

## [0.4.28] - 2026-05-09

### Changed
- README rewritten in plain-English step-by-step form for setting
  a custom media-player picture: "right-click the picture → Copy
  image address → check the link ends in .png/.jpg → paste it into
  the Configuration tab → Save → Restart". Adds a troubleshooting
  block for the most common confusions (link ends in .svg / copied
  the page URL instead of the image / hot-link blocking on Wikipedia
  / Pinterest / Imgur). Docs only.

## [0.4.27] - 2026-05-09

### Changed
- **Clearer instructions for setting your own media-player picture.**
  Added a dedicated step-by-step section to the README ("Use your own
  picture on the media-player widget"), and an in-UI description for
  the `home_image_url` Configuration field that explains exactly what
  format the URL needs to be in (direct PNG/JPG link), how to get one
  ("right-click → Copy image address"), and the common gotchas (SVG
  doesn't render, page URLs aren't image URLs, hot-link blocking).
- **Expanded "Control the PS5 from Home Assistant itself" section**
  with copy-paste `configuration.yaml` for `rest_command` services
  (wakeup / standby / button / launch) AND a REST sensor block for
  power / app / box-art. Plus dashboard-button, automation,
  voice-assist, and Mushroom media-player examples. Makes it obvious
  the add-on works even without a Remote 3. Docs only — no code change.

## [0.4.26] - 2026-05-09

### Changed
- **Default home image is now a PNG**, served from the daemon's own
  `/home_image` endpoint. The UC Remote 3 firmware only renders
  raster art (PNG/JPG); the previous default — an SVG hosted on
  Wikimedia Commons — wasn't displayed on the media-player widget
  even though the URL was set. The bundled PNG looks the same as
  before but actually appears on the Remote.
- `HOME_IMAGE_URL` add-on option still works for users who want a
  custom external URL (PNG/JPG only).

## [0.4.25] - 2026-05-09

### Added
- **Streaming-app compatibility.** When a DRM-protected streaming
  app (Netflix, Disney+, HBO Max / Max, Prime Video, NOW, BBC iPlayer,
  ITVX, Apple TV+, Sky Go / Sky Stream, YouTube, Paramount+, Discovery+,
  Twitch, Spotify, Plex / Jellyfin / Emby, etc.) is opened on the PS5,
  the add-on now automatically tears down the Remote Play session and
  pauses auto-reconnect. Those apps refuse to play while an RP session
  is connected; this restores playback without needing to manually call
  `/disconnect`. When the user closes the app or switches back to a
  game, the pause clears and the next button press re-establishes the
  session as usual.
- New env knobs (defaults work for most users):
  - `DRM_APPS` — comma-separated list to override / extend the DRM
    app match list (case-insensitive substring match).
  - `DRM_PAUSE_S` — how long the pause lasts after a DRM app is seen
    (default `300` s; refreshed every check cycle while the app stays
    in foreground).
  - `DRM_CHECK_S` — how often the watcher polls the foreground app
    (default `5` s).

## [0.4.24] - 2026-05-08

### Changed
- **Wakeup is now instant.** `POST /wakeup` returns as soon as the
  Wake-on-LAN packet is sent, instead of blocking up to 60 seconds
  waiting for the PS5 to finish booting. Cold-boot from rest mode
  takes 25–45 seconds — well past most HTTP timeouts — so callers
  (UC Remote 3 activities, HA scripts, voice intents) sometimes saw
  spurious timeout errors even though the PS5 was actually waking
  up correctly. Now the call completes in ~1 s; the daemon
  pre-warms the Remote Play session in the background so the first
  button press after wake is still instant. Power-state polling on
  the integration side picks up the "on" state within 10 seconds
  of the PS5 finishing boot.

## [0.4.23] - 2026-05-08

### Added
- **Migration cleanup notes** in the README for users coming from the
  older community `ps5-mqtt` add-on: uninstall the old add-on, delete any
  router port-forwards (`1883/tcp` / `8883/tcp`) added for the old setup,
  and optionally uninstall the Mosquitto broker if it isn't being used
  for anything else (e.g. Zigbee2MQTT).
- Top-level README links to the migration notes so they're visible
  before install.

### Changed
- Bumped `ps5-control` add-on to `0.4.23`. Docs-only release — no code
  changes.

## [0.4.22] - 2026-05-08

### Added
- `icon.png` and `logo.png` for the HA add-on store listing so the
  Supervisor renders the tile correctly.

## [0.4.21] - 2026-05-08

### Changed
- Default home / fallback image is the official PS5 wordmark hosted on
  Wikimedia Commons (URL, not bundled). User can override with
  `home_image_url`.

## [0.4.20] - 2026-05-08

### Added
- Bundled default home image at `/app/default-home-image.svg` and
  `home_image_url` add-on option.

## [0.4.17] - 2026-05-07

### Added
- "Open Web UI" button + index route synced with the standalone daemon.

## [0.4.16] - 2026-05-07

### Added
- Built-in PSN OAuth helper so users don't need a separate machine to
  fetch their PSN Account ID — works for private profiles too.
