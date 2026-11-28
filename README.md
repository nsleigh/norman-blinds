# Norman Blinds

<p align="center">
  <a href="https://github.com/nsleigh/norman-blinds/releases/latest"><img alt="release" src="https://img.shields.io/github/v/release/nsleigh/norman-blinds?label=release&color=3b6fd6"></a>
  <a href="https://github.com/hacs/integration"><img alt="HACS" src="https://img.shields.io/badge/HACS-custom-orange"></a>
  <a href="https://www.home-assistant.io/"><img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-2026.8%2B-7e57c2"></a>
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
- **View, Privacy and Favorite buttons for each room**, the same presets as the Norman app.
- **Diagnostic sensors for each blind**: battery, position, signal strength, temperature, solar, USB power, firmware version and model. Some are disabled by default, and a sensor isn't created if the blind doesn't report that value.
- **A Favorite position option** (**Settings → Devices & services → Norman Blinds → Configure**), which sets the position HA records after the Favorite button. See [Room presets](#room-presets).

New blinds and rooms added to the hub show up in HA without a restart.

## Installation

### HACS (custom repository)

1. In Home Assistant, open **HACS**.
2. Open the three-dot menu (top right) and choose **Custom repositories**.
3. Add `https://github.com/nsleigh/norman-blinds` with type **Integration**.
4. Search for **Norman Blinds** in HACS, download it, then restart Home Assistant.
5. Go to **Settings → Devices & services → Add integration** and search for **Norman Blinds**.

Requires Home Assistant 2026.8.0 or later.

### Manual

Copy `custom_components/norman_blinds` into your Home Assistant `config/custom_components/` directory, restart Home Assistant, then add the integration from **Settings → Devices & services**.

### Setup

The integration asks for:

- **Host**: the hub's IP address or its mDNS name, e.g. `NORMANHUB_9DDD2D.local` (`NORMANHUB_` followed by the last 6 hex digits of its MAC address).
- **Password**: leave it as `123456789`. Every hub seen so far uses it, and it doesn't appear to be changeable.

## Limitations

- **Positions are what the hub last commanded, not a measurement.** The blinds don't report where they are, so a blind moved by hand, or by a command the hub doesn't record, shows the wrong position until it's next moved from HA or the app.
- **Only eight positions.** The hub supports 0, 12, 25, 37, 50, 65, 81 and 100 on its scale, so HA snaps a requested position to the nearest one. See [Blind control](#blind-control).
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

For the full reference — field meanings, the room/group/level data model, error codes and hub quirks — see [API.md](API.md). The examples below are the quick version.

### GatewayLogin

POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/GatewayLogin

```json
{ "password":"123456789","app_version":"2.11.21" }
```

Various versions work, e.g. 2.10.0, 2.11. \
The password doesn't appear to be set anywhere, but has to be 123456789. \
Returns

```json
{
    "initiated": "0",
    "hubName": "home",
    "latitude": "nn.nnn",
    "longitude": "nn.nnn",
    "timezone": "1.000000",
    "hubId": "MBAHUB_FAE224",
    "swVer": "2.0.7.15(1.0.2)",
    "needUpdate": "0",
    "admin": 0,
    "sunset": 1680810481,
    "sunrise": 1680762786,
    "leave": 0,
    "version_control": 0
}
```

### GatewayLogout

POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/GatewayLogout \
Returns

```json
{ "status": "Success" }
```

### AdminLogin

(Needs GatewayLogin first) \
POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/AdminLogin \
Returns

```json
{ "status": "Success" }
```

### AdminLogout

POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/AdminLogout \
Returns

```json
{ "status": "Success" }
```

### RemoteControl

POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/RemoteControl

#### Blind control

```json
{ "type": "window", "id": <blind id>, "action": <position>, "model": 1 }
```

|Position|Description|
|--------|-----------|
|100|Fully closed (up)|
|81||
|65|Favourite (35% open in HA)|
|50||
|37|Open (63% open in HA, the integration's Open)|
|25||
|12||
|0|Nearly fully closed (down)|

Other position values seem to be the same as 0.

#### Room control

```json
{ "type": "level", "Lid": 3, "id": <room id>, "action": <position>, "model": 1 }
```

`Lid` picks the room's group slot: `0` Left, `1` Middle, `2` Right, `3` All (whole room). See [API.md](API.md#move-a-room-position).

#### Room presets

These are the Norman app's room presets, and the integration's View, Privacy and Favorite buttons:

```json
{ "type": "fullopen", "action": 2, "id": <room id> }
```

```json
{ "type": "fullclose", "action": 2, "id": <room id> }
```

```json
{ "type": "Favorite", "action": 2, "id": <room id> }
```

| `type` | App label | Hub records the new positions? |
|--------|-----------|--------------------------------|
| `fullopen` | View | Yes |
| `fullclose` | Privacy | Yes |
| `Favorite` | Favourite | **No**: the blinds move to each motor's stored favourite, but the hub keeps reporting the old positions |

Because the hub doesn't record `Favorite`, the Favorite button sends it, then 20 seconds later sends a room control command (above) to the **Favorite position** option (default `65`). The blinds are already there, so nothing moves; the hub just records the position. Any later command to that room, or to any single blind, cancels the second step.

### getRoomInfo

(Needs GatewayLogin first) \
POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/getRoomInfo \
Returns

```json
{
    "totalRooms": 2,
    "rooms": [
        {
            "groupname": [
                "Left",
                "Middle",
                "Right",
                "All",
                "group5"
            ],
            "Id": 17488,
            "Name": "Study",
            "Color": 11,
            "Style": 13,
            "Sort": 0
        },
        {
            "groupname": [
                "Left",
                "Middle",
                "Right",
                "All",
                "group5"
            ],
            "Id": 6385,
            "Name": "Living Room",
            "Color": 8,
            "Style": 1,
            "Sort": 1
        }
    ]
}
```

### getWindowInfo

(Needs GatewayLogin first) \
POST: http://NORMANHUB_9DDD2D.local/cgi-bin/cgi/getWindowInfo \
Returns one record per blind (one shown here). See [API.md](API.md#getwindowinfo) for what each field means.

```json
{
    "totalWindow": 6,
    "windows": [
        {
            "Id": 15566,
            "Name": "Id 3cce",
            "Level": 0,
            "Sort": 0,
            "RId": 17488,
            "roomId": 17488,
            "scenes": [
                {
                    "Id": 0,
                    "Position": 0,
                    "Angle": 0
                }
            ],
            "groupId": 10,
            "level": [
                0,
                1,
                0,
                1,
                0
            ],
            "levelsort": [
                0,
                1,
                0,
                1,
                0
            ],
            "battery": "100",
            "position": 37,
            "angle": 0,
            "model": 1,
            "Rssi": 65,
            "temp": 21,
            "ver": "0.6.8",
            "solar": 65535,
            "usb": 0,
            "speed": 0,
            "model_detail": 0
        },
        …
    ]
}
```

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

---

**⚠️ Disclaimer**: This is an unofficial integration not affiliated with Norman Blinds (aka Shutters). Use at your own risk.
