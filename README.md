<p align="center">
  <img alt="Norman Blinds Logo" src="custom_components/norman_blinds/brand/logo@2x.png" width="50%">
</p>

# Norman Blinds

A Home Assistant integration for the **Gen 1** Norman Blinds hub. It talks to the hub directly over your local network; there's no cloud connection. The hub has no official API, so this is built on a reverse-engineered one, documented in [API.md](API.md).

<p align="center">
  <a href="https://github.com/nsleigh/norman-blinds/releases/latest"><img alt="release" src="https://img.shields.io/github/v/release/nsleigh/norman-blinds?label=release&color=3b6fd6"></a>
  <a href="https://www.home-assistant.io/integrations/marketplace/"><img alt="Home Assistant Marketplace" src="https://img.shields.io/badge/Marketplace-default-orange"></a>
  <a href="https://github.com/nsleigh/norman-blinds/actions/workflows/tests.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/nsleigh/norman-blinds/tests.yml?branch=main&label=Tests&logo=github"></a>
  <a href="https://github.com/nsleigh/norman-blinds/actions/workflows/validate.yml"><img alt="Validate" src="https://img.shields.io/github/actions/workflow/status/nsleigh/norman-blinds/validate.yml?branch=main&label=Validate&logo=github"></a>
  <a href="https://www.home-assistant.io/"><img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-2026.12%2B-7e57c2"></a>
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/github/license/nsleigh/norman-blinds?color=4c9a52"></a>
  <a href="https://github.com/nsleigh/norman-blinds/releases"><img alt="downloads" src="https://img.shields.io/github/downloads/nsleigh/norman-blinds/total?label=downloads&color=3b6fd6"></a>
  <a href="https://github.com/nsleigh/norman-blinds/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/nsleigh/norman-blinds?style=flat&label=stars&color=c9a227"></a>
</p>

For help with setup, or to report a problem, please [open an issue](https://github.com/nsleigh/norman-blinds/issues). For problems, include the [diagnostics download](#troubleshooting) if you can.

All the HA code for this was generated with AI (Claude and initially Codex). It works, but might not be best practice.

Also see https://github.com/Herbertmt978/Norman-HA-Integration for an alternative version that supports Gen 1 and Gen 2 hubs.

## What you get

- **A cover for each blind**, which you can open, close or set to a position.
- **A cover for each room**, showing the average position of its blinds and moving them all together.
- **Tilt for tilt shutters.** On tilt shutters the louvres are open in the middle of the travel and closed at both ends, so covers in tilt rooms show the tilt instead of a position: open is 63%, and 0% and 100% are both closed. Open and close still work. Use `cover.set_cover_tilt_position` rather than `cover.set_cover_position` for these covers. Choose the tilt rooms under **Tilt rooms** in **Configure**. Until you do, rooms the hub sets up with a tilt style (room style 2, 3 or 13) are tilt, but the hub's style isn't reliable, so check the list. See [Room styles](API.md#room-styles) in API.md.
- **View, Privacy and Favorite buttons for each room**, the same presets as the Norman app.
- **Diagnostic sensors for each blind**: battery, position, signal strength, temperature, solar, USB power, firmware version and model. Some are disabled by default, and a sensor isn't created if the blind doesn't report that value.
- **A Refresh battery button for each blind**, which asks the blind for new battery and signal readings, like the single-blind battery check in the Norman app. The blind doesn't move. A newly paired blind reports placeholder readings (often 0% or 100% battery) until it's checked. If the blind doesn't answer, the button reports an error after about 10 seconds.
- **A Responding sensor for each blind** (diagnostic, connectivity): on when the blind answered its last check, off when it didn't, unknown until it's been checked. A blind that doesn't answer also gets a **repair** under **Settings → Repairs**. A single missed check is common, so the repair's **Submit** button asks the blind again, like Refresh battery, and the repair goes away once it answers. If it still doesn't, the repair lists what to try next. A motor can carry on moving while the hub can't hear it, and its battery and signal then just stay at what the hub last stored, so this is the only sign.
- **An optional daily check**: at 03:30 each day, the integration asks every blind for its readings, one at a time, 30 seconds apart. The blinds don't move. This keeps battery levels current and catches a blind the hub can't hear within a day. Turn it on under **Daily blind check** in **Configure**.
- **A repair when the hub suddenly reports nothing.** If a hub that had blinds reports no rooms or blinds (which is what a factory reset looks like), a repair explains how to join a remote and search again. The rooms and blinds come back with their old IDs, and the repair goes away.
- **Discovery.** HA finds the hub on your network and offers to add it, and follows it if its address changes; a hub added by name keeps the name (see [Setup](#setup)).
- **Diagnostics** to attach to a bug report (see [Troubleshooting](#troubleshooting)).
- **Options** (**Settings → Devices & services → Norman Blinds → Configure**): the tilt rooms (above), the daily blind check (above), and the Favorite position, which sets the position HA records after the Favorite button. See [Room presets](API.md#room-presets) in API.md.

New blinds and rooms added to the hub show up in HA without a restart.

## Installation

Requires Home Assistant 2026.12.0 or later.

<!-- ha-marketplace:exclude-start -->
### Home Assistant Marketplace (formerly HACS)

Norman Blinds is in the Home Assistant Marketplace, so there's no repository to add:

1. In Home Assistant, go to **Settings → Marketplace** and search for **Norman Blinds**, or use this button:

   [![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=nsleigh&repository=norman-blinds&category=integration)

2. Open it and select **Install**, then restart Home Assistant.
3. Add the integration (below).

### Manual

Copy `custom_components/norman_blinds` into your Home Assistant `config/custom_components/` directory, restart Home Assistant, then add the integration from **Settings → Devices & services**.
<!-- ha-marketplace:exclude-end -->

### Setup

HA should find the hub by itself: it announces itself on the network as `NORMANHUB_` followed by the last 6 hex digits of its MAC address, and HA shows it under **Settings → Devices & services → Discovered**. Choose **Add**. If the hub doesn't accept the factory password, HA asks for it.

HA only hears the announcement if it's on the same network (subnet or VLAN) as the hub, or your router forwards mDNS between them. Otherwise, add the integration by hand:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=norman_blinds)

or go to **Settings → Devices & services → Add integration** and search for **Norman Blinds**. It asks for:

- **Host**: the hub's IP address or its mDNS name, e.g. `NORMANHUB_9DDD2D.local` (`NORMANHUB_` followed by the last 6 hex digits of its MAC address).
- **Password**: leave it as `123456789`. Every hub seen so far uses it, and it doesn't appear to be changeable.

The integration identifies the hub by its ID, not its address. If the hub's address changes and HA can hear its announcement, HA updates the address by itself. Otherwise, open the integration and choose **Reconfigure** to enter the new one; HA refuses it if a different hub answers there.

## Limitations

- **Positions are what the hub last commanded, not a measurement.** The blinds don't report where they are, so a blind moved by hand, or by a command the hub doesn't record, shows the wrong position until it's next moved from HA or the app.
- **Only eight positions.** The hub supports 0, 12, 25, 37, 50, 65, 81 and 100 on its scale, so HA snaps a requested position to the nearest one. See [Positions](API.md#positions) in API.md.
- **No stop.** A blind can't be stopped mid-move; no stop command is known for the hub.
- **Polling, not push.** The hub never sends updates, so HA polls it every 30 seconds, and about 5 seconds after each command.

## Troubleshooting

- **The hub keeps failing with HTTP 500, or stops answering.** The hub's web server can get stuck even though the hub still answers on port 80. Power-cycle the hub, wait for its light to go steady white, then reload the integration. The integration sends the hub one request at a time to avoid this.
- **A command was accepted but a blind didn't move.** The hub can't confirm that a motor received a command. Check the blind's battery and **Responding** sensor, and its range to the hub. Norman USB repeaters extend the range; the [hub manual](docs/norman-hub-user-manual.pdf) recommends one in each room if the signal has to cross floors. The hub talks to the blinds on Norman's own 2.4 GHz radio, not Bluetooth, so ESPHome Bluetooth proxies can't help.
- **Reporting a problem.** Download the diagnostics (**Settings → Devices & services → Norman Blinds → ⋮ → Download diagnostics**) and attach them to the issue. They include the hub's room and blind data, with the address, password, hub ID and every room, group and blind name removed.

## Linking hub to blinds

A Norman hub doesn't hold its own room or group setup. Each room is a Norman Dial remote, and each blind is paired to one or more of the remote's groups (buttons 1–5). The hub learns rooms and groups from a manual search after a remote has joined; on this repo's hub the motors themselves seem to report them. The app can rename rooms and groups but can't change which blinds are in them. To change that, use the remote, then run a manual search so the hub picks it up.

These steps come from Norman's [app user guide](docs/norman-app-user-guide.pdf), the [Norman Hub manual](docs/norman-hub-user-manual.pdf) and S:CRAFT's [PowerMotion manual](docs/scraft-powermotion-dial-user-manual.pdf), kept in [docs/](docs/). See [Where rooms and groups come from](API.md#where-rooms-and-groups-come-from) in API.md for how this maps onto the API.

### Hub button

| Action | Result |
|--------|--------|
| Press once | Join a remote to the hub (see below). |
| Hold 3 s (light goes blue), then within 5 s press and hold for about 1 s | **Manual search** for blinds. The manuals say "press once", but on this repo's hub a quick click isn't enough: the second press has to last about a second. The light flashes blue and white, then goes steady white when it's done, after 3–5 minutes according to the manual. On this repo's hub it has run for 20 minutes or more. Repeat it if the app doesn't show every blind. |
| Hold 3 s, then press twice | Switch the hub to its own Wi-Fi access point (AP mode), to join it to a new home network from the app (**Hub Info → Home AP Settings**). |
| Hold for 20 s | **Factory reset the hub.** This wipes every room and blind (the remotes and motors keep their setup). The light flashes red, then goes white, and the hub reports no rooms or blinds until a remote joins (below). Your hub's own manual says hold 3 s, then press three times, but on this repo's hub (firmware 2.0.7.15) that only restarted it or started a search. |

On this repo's hub, a factory reset followed by a proper join (below) is what finally found a replacement motor that months of searches had missed. Try a manual search first. A reset keeps the hub's address and ID, and the rooms and blinds came back with the IDs they had before, so Home Assistant carried on unchanged.

### Joining a remote (a room) to the hub

1. Hold the remote close to the hub. Press the remote's **Reset** hole (on the back) with a paper clip for 1 second. Its white light flashes.
2. Press the hub's button once. The remote's blue lights flash.
3. Press the remote's **☆ (Favorite)** button once to accept. This is what the app guide shows. Other manuals say **Up**, but on this repo's hub a join with Up never completed: the remote's light flashed and stopped, and the hub stayed empty.
4. Run a manual search on the hub (above). The app guide recommends having the hub in an open area while it searches.

After a factory reset, joining **one** remote this way and searching was enough: the search found the blinds of both rooms, with the room IDs and group memberships they had before. Group names came back as `group1`…`group5` and blind names as `Id xxxx`, so rename them in the app afterwards (or through the API, see [setRoomInfo](API.md#setroominfo)).

### Re-adding a blind

A blind is added to, or removed from, a room's groups with that room's remote. On this repo's hub every blind is in its own group (1 Left, 2 Middle or 3 Right) and also in group 4, named "All", which the integration's room covers use.

1. Press the button on the blind's motor once. Its LED blinks and the louvres go horizontal. It waits 60 seconds for the remote.
2. On the room's remote, hold **SET** for 3 seconds. The middle buttons blink.
3. Press each group the blind should be in. Each press toggles that group: the louvres move up and down **once** when the blind is now paired to it, and **twice** when it's now unpaired. If you see twice, press the group again.
4. Hold **SET** for 3 seconds to leave setup mode (or leave the remote for 20 seconds).
5. Run a manual search on the hub and wait for the steady white light.
6. In HA, press the blind's **Refresh battery** button. A real battery level, and a signal that isn't exactly 100, mean the hub can hear the motor. A blind that comes back with a new ID appears as a new device. You can then delete the old one from its device page.

### A blind that moves but never reports

A motor can carry out commands but never be heard by the hub. In that case **Refresh battery** (or the repair's **Submit**) keeps failing with "didn't answer", its **Responding** sensor goes off and a repair appears, its battery and signal stay at the placeholder values a newly paired motor gets (often 0% or 100% battery, signal exactly 100), and the app shows its battery as "?". In order:

1. Reboot the motor: hold its button for 3 seconds to switch it off, then 3 seconds to switch it on. It recalibrates for about 45 seconds.
2. Check that it's paired to the right groups on the remote (above), then run a manual search.
3. Factory-reset the hub (hold its button 20 s), join one remote with ☆ and search (above). On this repo's hub, a newly fitted motor behaved exactly like this for months, and searches never finished. A motor backup to the remote (PowerMotion manual) showed the motor could transmit, and after the reset and a ☆ join the hub found it straight away with real readings (see open question 8 in [API.md](API.md#open-questions)). The hub manual recommends a repeater in every room if range really is the problem.

If you remove a blind's record in the app (shutter → Settings → Advanced Settings → **Delete Shutter**), the motor stays paired to the remote, so it still moves with its room. In HA, its entities go unavailable, and you can delete its device from the device page.

## API

The hub's local HTTP API isn't officially documented. [API.md](API.md) documents it in full, from reverse engineering and captures of the official app: every endpoint with example requests and responses, field meanings, positions, room styles, error codes and hub quirks.

[HUB-INTERNALS.md](HUB-INTERNALS.md) goes a level deeper: notes from a root shell on the hub's serial console — the Linux board, the Cherokee→`cmd_agent` path that serves the API, and the `/etc/shutter` state files behind it.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

---

**⚠️ Disclaimer**: This is an unofficial integration not affiliated with Norman Blinds (aka Shutters). Use at your own risk.
