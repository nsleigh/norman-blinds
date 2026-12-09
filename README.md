# Norman Blinds

<p align="center">
  <a href="https://github.com/nsleigh/norman-blinds/releases/latest"><img alt="release" src="https://img.shields.io/github/v/release/nsleigh/norman-blinds?label=release&color=3b6fd6"></a>
  <a href="https://github.com/hacs/integration"><img alt="HACS" src="https://img.shields.io/badge/HACS-custom-orange"></a>
  <a href="https://www.home-assistant.io/"><img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-2026.12%2B-7e57c2"></a>
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/github/license/nsleigh/norman-blinds?color=4c9a52"></a>
  <a href="https://github.com/nsleigh/norman-blinds/releases"><img alt="downloads" src="https://img.shields.io/github/downloads/nsleigh/norman-blinds/total?label=downloads&color=3b6fd6"></a>
  <a href="https://github.com/nsleigh/norman-blinds/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/nsleigh/norman-blinds?style=flat&label=stars&color=c9a227"></a>
</p>

![Norman Blinds Logo](custom_components/norman_blinds/brand/logo@2x.png)

Reverse engineering the Norman Blinds hub protocol to create a Home Assistant integration. It's for the **Gen 1** Norman hub and talks to it directly over your local network; there's no cloud connection.

If you stumble across this and want help setting it up, raise an issue.

All the HA code for this was generated with AI (Codex and Claude). It works, but might not be best practice.

Also see https://github.com/Herbertmt978/Norman-HA-Integration for an alternative version that supports Gen 1 and Gen 2 hubs.

## What you get

- **A cover for each blind**, which you can open, close or set to a position.
- **A cover for each room**, showing the average position of its blinds and moving them all together.
- **Tilt for tilt shutters.** On tilt shutters the louvres are open in the middle of the travel and closed at both ends, so covers in tilt rooms show the tilt instead of a position: open is 63%, and 0% and 100% are both closed. Open and close still work. Use `cover.set_cover_tilt_position` rather than `cover.set_cover_position` for these covers. Choose the tilt rooms under **Tilt rooms** in **Configure**. Until you do, rooms the hub sets up with a tilt style (room style 2, 3 or 13) are tilt, but the hub's style isn't reliable, so check the list. See [Room styles](API.md#room-styles) in API.md.
- **View, Privacy and Favorite buttons for each room**, the same presets as the Norman app.
- **Diagnostic sensors for each blind**: battery, position, signal strength, temperature, solar, USB power, firmware version and model. Some are disabled by default, and a sensor isn't created if the blind doesn't report that value.
- **A Refresh battery button for each blind**, which asks the blind for new battery and signal readings, like the single-blind battery check in the Norman app. The blind doesn't move. A newly paired blind reports placeholder readings (often 0% or 100% battery) until it's checked. If the blind doesn't answer, the button reports an error after about 10 seconds.
- **Options** (**Settings → Devices & services → Norman Blinds → Configure**): the tilt rooms (above), and the Favorite position, which sets the position HA records after the Favorite button. See [Room presets](API.md#room-presets) in API.md.

New blinds and rooms added to the hub show up in HA without a restart.

## Installation

### HACS (custom repository)

1. In Home Assistant, open **HACS**.
2. Open the three-dot menu (top right) and choose **Custom repositories**.
3. Add `https://github.com/nsleigh/norman-blinds` with type **Integration**.
4. Search for **Norman Blinds** in HACS, download it, then restart Home Assistant.
5. Go to **Settings → Devices & services → Add integration** and search for **Norman Blinds**.

Requires Home Assistant 2026.12.0 or later.

### Manual

Copy `custom_components/norman_blinds` into your Home Assistant `config/custom_components/` directory, restart Home Assistant, then add the integration from **Settings → Devices & services**.

### Setup

The integration asks for:

- **Host**: the hub's IP address or its mDNS name, e.g. `NORMANHUB_9DDD2D.local` (`NORMANHUB_` followed by the last 6 hex digits of its MAC address).
- **Password**: leave it as `123456789`. Every hub seen so far uses it, and it doesn't appear to be changeable.

The integration identifies the hub by its ID, not its address. If the hub's address changes, open the integration and choose **Reconfigure** to enter the new one; HA refuses it if a different hub answers there.

## Limitations

- **Positions are what the hub last commanded, not a measurement.** The blinds don't report where they are, so a blind moved by hand, or by a command the hub doesn't record, shows the wrong position until it's next moved from HA or the app.
- **Only eight positions.** The hub supports 0, 12, 25, 37, 50, 65, 81 and 100 on its scale, so HA snaps a requested position to the nearest one. See [Positions](API.md#positions) in API.md.
- **No stop.** A blind can't be stopped mid-move; no stop command is known for the hub.
- **Polling, not push.** The hub never sends updates, so HA polls it every 30 seconds, and about 5 seconds after each command.

## Linking hub to blinds

Process to reset and detect blinds (this worked when other methods didn't):

1. Press and hold the hub's button for 3 seconds to enter user setting mode.
2. Press it three times: Norman hub factory reset.

### Other hub button functions

After holding the button for 3 seconds to enter user setting mode:

- Press once: search for shutters.
- Press twice: switch from station mode to AP mode.

## API

The hub's local HTTP API isn't officially documented. [API.md](API.md) documents it in full, from reverse engineering and captures of the official app: every endpoint with example requests and responses, field meanings, positions, room styles, error codes and hub quirks.

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

---

**⚠️ Disclaimer**: This is an unofficial integration not affiliated with Norman Blinds (aka Shutters). Use at your own risk.
