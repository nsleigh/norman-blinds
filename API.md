# Norman Gen 1 hub — local HTTP API

This is a reverse-engineered reference for the local API of the Norman Gen 1 hub (the hub driven by the iOS **Norman remote control** app). Norman doesn't publish an official API.

Each fact is tagged with where it comes from:

| Tag | Source |
|-----|--------|
| **[observed]** | Seen on this repo's hub (`NORMANHUB_9DDD2D`, 2 rooms, 6 blinds), or used by this integration in production. |
| **[ref]** | Taken from the gen1 client in [Herbertmt978/Norman-HA-Integration](https://github.com/Herbertmt978/Norman-HA-Integration), which talks to the same hub. |
| **[inferred]** | Worked out from the data here, but not yet confirmed by a test. |
| **[app]** | Seen in a capture of the official iOS app's traffic to this hub (2026-11-04 and 2026-12-09, via an HTTP proxy). |
| **[firmware]** | Read from the hub's own software — the `cmd_agent` binary (not stripped) and the `/etc/shutter` scripts, copied off the hub over its serial console. See [HUB-INTERNALS.md](HUB-INTERNALS.md). |
| **[manual]** | From Norman's printed documentation, kept in [docs/](docs/): the *Norman Remote Control APP User Guide* ([norman-app-user-guide.pdf](docs/norman-app-user-guide.pdf), NMAPP2021V1EN, 2021), the Norman Hub user manual ([norman-hub-user-manual.pdf](docs/norman-hub-user-manual.pdf)), and S:CRAFT's *PowerMotion User Manual* ([scraft-powermotion-dial-user-manual.pdf](docs/scraft-powermotion-dial-user-manual.pdf), 2019) for the MS4 motor and Norman Dial remote. |

The Gen 2 **ShadeAuto** hub (`com.norman.SmartShutter`) uses a different protocol on port 10123. This document doesn't cover it.

For what serves this API inside the hub — the Linux board, Cherokee, the `cmd_agent` daemon and the `/etc/shutter` state files, from a root shell on the serial console — see [HUB-INTERNALS.md](HUB-INTERNALS.md).

---

## Contents

- [The hub](#the-hub)
- [Protocol basics](#protocol-basics)
- [Session lifecycle](#session-lifecycle)
- [Endpoints](#endpoints)
  - [GatewayLogin](#gatewaylogin)
  - [GatewayLogout](#gatewaylogout)
  - [AdminLogin / AdminLogout](#adminlogin--adminlogout)
  - [getRoomInfo](#getroominfo)
  - [setRoomInfo](#setroominfo)
  - [getWindowInfo](#getwindowinfo)
  - [setWindowInfo](#setwindowinfo)
  - [getSceneInfo](#getsceneinfo)
  - [getScheduleInfo](#getscheduleinfo)
  - [UploadGPS](#uploadgps)
  - [RemoteControl](#remotecontrol)
  - [Other endpoints in the firmware](#other-endpoints-in-the-firmware)
- [Data model: rooms, groups, levels](#data-model-rooms-groups-levels)
- [Positions](#positions)
- [Room styles](#room-styles)
- [Error codes and failure modes](#error-codes-and-failure-modes)
- [Hub behaviour and quirks](#hub-behaviour-and-quirks)
- [Open questions](#open-questions)

---

## The hub

| | |
|---|---|
| Hardware | Linux 4.1.15, armv7l, kernel built 26 Jun 2017 (from the SNMP `sysDescr`). **[observed]** |
| Web server | Cherokee 1.2.98. The web root only serves the default Cherokee test page. **[observed]** |
| API base | `http://<hub>/cgi-bin/cgi/<Endpoint>` on port 80. **[observed]** |
| Discovery | mDNS `_http._tcp.local`, instance `NORMANHUB_<last 6 MAC hex digits>`, port 80. **[observed]** |
| Other open ports | TCP 53 (doesn't answer DNS), 111 (rpcbind, nothing registered), 199 (SMUX), and UDP 161 (SNMP, `public` community, `system` view only). None of these is part of the API. **[observed]** |
| Radio | The hub talks to the motors and remotes on a proprietary 2.4 GHz radio. The manual says each room needs a repeater, plus one by the stairs to reach another floor. **[manual]** |
| Network | Ethernet (recommended) or 2.4 GHz Wi-Fi. With neither set up, the hub runs its own access point: `MBAHUB_<last 6 MAC digits>` with password `qwertyuiop` in the hub manual, `NORMANHUB_…` with `norman1974` in the app guide. The app's **Hub Info → Home AP Settings** joins it to home Wi-Fi. **[manual]** |
| Power | 5 V 1 A over micro-USB, under 1.5 W. **[manual]** |
| Official app | iOS **Norman remote control**, bundle `com.norman.SmartShutterControlPlus`, v2.11.21, last updated 2023-01-03. There was never an Android build. It sends `User-Agent: SmartShutterControl/103 CFNetwork/… Darwin/…`. **[observed] [app]** |

The integration only needs TCP 80.

---

## Protocol basics

- **Method:** every endpoint is `POST`. **[observed]**
- **Body:** JSON, `Content-Type: application/json`. Endpoints that take no parameters get `{}`. **[observed]**
- **Response:** JSON, but don't rely on the `Content-Type` header. Parse the body regardless (`response.json(content_type=None)`). **[observed]**
- **Auth:** a session cookie named `Session`, issued by `GatewayLogin` and sent back on every later request. **[observed] [ref]**
- **User-Agent:** the reference client sends `SmartShutterControl/103 …`, which mirrors the app's bundle name. The hub works without it. **[ref]**
- **Identifiers:** room and window IDs are integers. The hub accepts them as numbers or strings in `RemoteControl`. **[observed]**

---

## Session lifecycle

```
GatewayLogin  ──►  getRoomInfo / getWindowInfo / RemoteControl …  ──►  (AdminLogout) GatewayLogout
```

There are two ways to manage the session:

- **This integration** keeps one session open. It logs in again only when the hub reports that the session has expired. **[observed]**
- **The reference client** wraps every operation as login → request(s) → logout, behind a lock, so that no two requests ever overlap at the hub. It logs out with `AdminLogout` followed by `GatewayLogout`. **[ref]**

- **The official app** logs in once when it opens and uses that session for everything. It never calls `AdminLogin` and never logs out with `GatewayLogout`. In the 2026-12-09 capture it sent `AdminLogout` on its own when the app was closed; the 2026-11-04 capture had no logout at all. **[app]**

The session cookie is `Session=<number>`. Later responses echo it back in a lowercase `session: Session=…` header rather than `Set-Cookie`. **[app]**

The official app and an integration can hold separate sessions at the same time. **[ref]**

The hub can drop sessions without warning. This happens at fixed times; see [Hub behaviour](#hub-behaviour-and-quirks).

---

## Endpoints

### GatewayLogin

Creates a session.

```http
POST /cgi-bin/cgi/GatewayLogin
Content-Type: application/json

{ "password": "123456789", "app_version": "2.11.21" }
```

| Field | Notes |
|-------|-------|
| `password` | `123456789` on every hub seen so far. It doesn't appear to be configurable. **[observed]** |
| `app_version` | The hub accepts several values (for example `2.10.0`, `2.11`, `2.11.21`). `2.11.21` matches the current app. It is effectively required: a login that omits `app_version` is rejected with `errorCode: -13`, even with the correct password (reproduced 2026-12-10). **[observed]** |

**Success** (`200`, with no `errorCode` or `errorCode: 0`):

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

| Field | Meaning |
|-------|---------|
| `hubName`, `hubId`, `swVer` | Hub identity and firmware version. The integration uses these for the HA device. **[observed]** |
| `latitude`, `longitude`, `timezone` | Location settings from the app. These drive the hub's own sunrise/sunset schedules. **[inferred]** |
| `sunrise`, `sunset` | Unix timestamps for today. **[observed]** |
| `needUpdate` | `"1"` when a hub firmware update is available. **[inferred]** |
| `initiated` | A string flag, `"0"` or `"1"` (whether the hub has been set up). **[firmware]** |
| `admin` | Whether a client holds the app's **Edit Mode** (`AdminLogin`). `cmd_agent` builds this field from an in-memory variable it sets in the `AdminLogin`/`AdminLogout` path, so it reflects live session state, not stored config. **[firmware]** |
| `leave` | A separate "leave home" / away-mode flag, built the same way from its own in-memory variable. **[firmware]** |
| `version_control` | Always `0`: `cmd_agent` builds it with a hard-coded literal `0`, wired to nothing. **[firmware]** |

**Failure:**

| Response | Meaning | How to handle it |
|----------|---------|------------------|
| HTTP `401` or `403` | Credentials rejected. | Treat as an auth failure. **[observed]** |
| HTTP `500` | The hub is busy with a scheduled job, or its CGI service is stuck. | Retry. The reference client sends a logout first to clear the dead session. **[observed] [ref]** |
| `200` + `errorCode: -1` | Wrong password. | Auth failure. **[observed]** |
| `200` + `errorCode: -15` | The hub's radio/MCU firmware isn't ready (seen during scheduled jobs). | Retry. It clears by itself. **[observed]** |
| `200` + `errorCode: -12` | The hub is stuck. Seen on 2026-10-18; a reload didn't clear it. | Power-cycle the hub. **[observed]** |
| `200` + `errorCode: -13` / `-14` / `-16` | `app_version` missing (`-13`), too old (`-14`), or app+MCU mismatch (`-16`) — see [Error codes](#error-codes-and-failure-modes). Not a password error. | Send a current `app_version`. **[observed]** |

### GatewayLogout

Ends the session.

```http
POST /cgi-bin/cgi/GatewayLogout
{}
```

```json
{ "status": "Success" }
```

### AdminLogin / AdminLogout

These need a gateway session first. `AdminLogin` raises the session's privileges: it's the app's **Edit Mode**, which only one user can be in at a time **[manual]**. The app sends it just before changing the hub's setup, for example before [deleting a shutter](#setwindowinfo) **[app]**. Nothing the integration does requires it, although `getRoomInfo` was once noted as possibly needing it. The reference client never calls `AdminLogin`, but it does call `AdminLogout` before `GatewayLogout`. The official app also sends `AdminLogout` without having called `AdminLogin` (see [Session lifecycle](#session-lifecycle)). **[observed] [ref] [app]**

```http
POST /cgi-bin/cgi/AdminLogin      {}
POST /cgi-bin/cgi/AdminLogout     {}
```

```json
{ "status": "Success" }
```

### getRoomInfo

Lists the rooms and each room's group names. Needs a session.

```http
POST /cgi-bin/cgi/getRoomInfo
{}
```

```json
{
    "totalRooms": 2,
    "rooms": [
        {
            "groupname": ["Left", "Middle", "Right", "All", "group5"],
            "Id": 17488,
            "Name": "Study",
            "Color": 12,
            "Style": 13,
            "Sort": 0
        },
        {
            "groupname": ["Left", "Middle", "Right", "All", "group5"],
            "Id": 6385,
            "Name": "Living Room",
            "Color": 20,
            "Style": 1,
            "Sort": 1
        }
    ]
}
```

| Field | Meaning |
|-------|---------|
| `Id` | Room ID. It's the target for room commands. |
| `Name` | Room name, set in the app. |
| `groupname` | Five group slots, indexed 0–4. Slots 0–2 are named by the user, slot 3 is "All", and slot 4 is spare. See [Data model](#data-model-rooms-groups-levels). **[observed]** |
| `Style` | The room's covering type. It changes how positions map to open and closed; see [Room styles](#room-styles). **[ref]** |
| `Color`, `Sort` | The room's colour and display order in the app. |

### getWindowInfo

Lists every blind and its current state. Needs a session. In the real response, records may contain extra keys and some values may be strings (for example `battery`).

```http
POST /cgi-bin/cgi/getWindowInfo
{}
```

A single record (`Middle 3cce`, Study, 2026-12-09):

```json
{
    "Id": 15566,
    "Name": "Middle 3cce",
    "Level": 0,
    "Sort": 2,
    "RId": 17488,
    "roomId": 17488,
    "scenes": [{ "Id": 0, "Position": 0, "Angle": 0 }],
    "groupId": 10,
    "level": [0, 1, 0, 1, 0],
    "levelsort": [0, 1, 0, 3, 0],
    "battery": "81",
    "position": 37,
    "angle": 0,
    "model": 1,
    "Rssi": 81,
    "temp": 16,
    "ver": "0.6.13",
    "solar": 582,
    "usb": 0,
    "speed": 0,
    "model_detail": 0
}
```

The wrapper is `{ "totalWindow": 6, "windows": [ … ] }`.

| Field | Meaning |
|-------|---------|
| `Id` | Window (blind) ID. It's the target for `type: "window"` commands. |
| `Name` | Name set in the app. The default is `Id <last 4 hex digits of the motor ID>`; the blinds here are renamed, for example `Middle 3cce`. |
| `RId`, `roomId` | The ID of the blind's room. Both carry the same value. |
| `Level` | A single number (`0` for every blind here). The reference client sends it as `Lid` in `level` commands, but on this hub `Lid` turned out to be a `groupname` slot, so `Lid: 0` moves only the Left group. Its meaning is unknown; it may number the panel tier on stacked shutters. **[observed] [ref]** |
| `level` | A 5-element array: which of the room's `groupname` slots this blind belongs to. Confirmed by test: `Lid` 0, 1 and 2 each moved exactly the blinds with that slot set. **[observed]** |
| `levelsort` | A 5-element array: the blind's position within each group it belongs to. **[inferred]** |
| `groupId` | `level` packed into a bitmask: bit *n* is set when `level[n] == 1`. **[inferred]** |
| `position` | Current position, `0`–`100`, on the hub's scale. See [Positions](#positions). |
| `angle` | Louver angle. Always `0` on these blinds. |
| `battery` | Battery percentage, sent as a string. A newly paired motor can report a placeholder; see [Hub behaviour and quirks](#hub-behaviour-and-quirks). |
| `Rssi` | Signal strength. Some blinds don't report this field. **[observed]** |
| `temp` | Motor temperature, °C. |
| `solar` | Solar charge reading. `65535` (`0xFFFF`) means no reading. **[observed]** |
| `usb` | USB charge reading (`0` when not charging). |
| `ver` | Motor firmware version. |
| `model`, `model_detail` | Motor model. `model` is sent back in position commands. |
| `scenes` | Per-blind scene positions (`Position`, `Angle`). |
| `speed`, `Sort` | Motor speed, and display order in the app. |

#### Rooms on this hub

| Blind | Room | `Level` | `level` | `groupId` | `levelsort` | Group |
|-------|------|---------|---------|-----------|-------------|-------|
| `b8b7` (47287) | Living Room | 0 | `[1,0,0,1,0]` | 9 | `[1,0,0,1,0]` | Left + All |
| `6db8` (28088) | Living Room | 0 | `[0,1,0,1,0]` | 10 | `[0,1,0,2,0]` | Middle + All |
| `bc0f` (48143) | Living Room | 0 | `[0,0,1,1,0]` | 12 | `[0,0,1,3,0]` | Right + All |
| `83ee` (33774) | Study | 0 | `[1,0,0,1,0]` | 9 | `[1,0,0,1,0]` | Left + All |
| `3cce` (15566) | Study | 0 | `[0,1,0,1,0]` | 10 | `[0,1,0,2,0]` | Middle + All |
| `2b81` (11137) | Study | 0 | `[0,0,1,1,0]` | 12 | `[0,0,1,3,0]` | Right + All |

As of 2026-12-10, after a factory reset of the hub. Study Right is a new motor, `2b81` (11137); its old record `ab36` (43830) was deleted on 2026-12-09 (see [setWindowInfo](#setwindowinfo)). The Living Room's Middle blind used to be `3182` (12674). After the reset the All slot's `levelsort` runs Left 1, Middle 2, Right 3 in both rooms.

#### One blind's position

The app reads a single blind's position when its shutter screen opens: **[app]**

```http
POST /cgi-bin/cgi/getWindowInfo
{ "action": "single_position", "Id": 43830 }
```

```json
{ "totalWindow": 1, "windows": [ { "Id": 43830, "position": 37 } ] }
```

For an `Id` the hub doesn't have, `windows` is empty and `totalWindow` is `0`. This is the stored position, as in the full list, not a reading from the motor.

### setWindowInfo

**Changes the hub's blind records.** Needs a session, and the app sends [`AdminLogin`](#adminlogin--adminlogout) first. Three actions have been captured: `set` (rename), `del` (delete) and `total` (group order).

**Rename a blind.** Captured from renaming a shutter in the app, 2026-12-10. Only the fields being changed are sent: **[app]**

```http
POST /cgi-bin/cgi/setWindowInfo
{ "action": "set", "windows": [ { "Id": 33774, "Name": "Left 83eex" } ] }
```

```json
{ "action": "set", "status": "Success" }
```

The app reads `getWindowInfo` again afterwards. **Send one blind per request:** a request listing six blinds answered `Success` but only renamed the first (2026-12-10). Whether other fields can be set the same way is untested. **[observed]**

**Delete a blind.** Captured from the app's **Delete Shutter** (shutter → Settings → Advanced Settings), 2026-12-09: **[app]**

```http
POST /cgi-bin/cgi/setWindowInfo
{ "action": "del", "Id": 43830 }
```

```json
{ "action": "del", "status": "Success" }
```

The app then immediately rewrites every remaining blind's `levelsort`, renumbering the group order without the deleted blind:

```http
POST /cgi-bin/cgi/setWindowInfo
{ "action": "total", "windows": [ { "Id": 33774, "levelsort": [1,0,0,1,0] }, { "Id": 15566, "levelsort": [0,1,0,2,0] }, … ] }
```

```json
{ "action": "total", "status": "Success" }
```

`total` carries every remaining blind in every room. Only the deleted blind's room actually changed; the others were resent with the same values.

**Reorder a group.** The app also sends `total` on its own, for just one room's blinds, when a group's order is changed (2026-12-10, the Living Room). That's how the Living Room's All order became Left 1, Middle 2, Right 3. **[app]**

**[observed]** After the delete, `getWindowInfo` listed 5 blinds and the hub no longer knew `43830`. Deleting only removes the hub's record of the blind. The motor stays paired to its remote's groups, so room and group commands still go to it. On 2026-12-09 `ab36` was deleted because a new motor had been fitted in that shutter and its record never answered status requests. None of these brought the motor back:
- three manual searches (one after a hub reboot)
- operating the blind with the remote during a search
- putting the motor in pairing mode
- joining the Study remote to the hub again, including the ☆ (Favorite) "update data to all shutters" step from the newer manuals, with the hub moved next to the shutter

The rooms and blinds stayed exactly as they were. See open question 8.

### setRoomInfo

**Changes a room's name, colour, type or group names.** Needs a session, and the app sends [`AdminLogin`](#adminlogin--adminlogout) first. The app always sends the whole room record, with the changed field edited. Captured 2026-12-10 from renaming the Study, changing its colour, and renaming the Study's and Living Room's groups: **[app]**

```http
POST /cgi-bin/cgi/setRoomInfo
{
  "action": "set",
  "Id": 17488,
  "Color": 12,
  "Style": 13,
  "Name": "Studyx",
  "groupname": [ "Left", "Middle", "Right", "All", "group5" ],
  "Sort": 0
}
```

```json
{ "action": "set", "status": "Success" }
```

- The fields are the same as a `getRoomInfo` room: `Name`, `Color`, `Style` (the room type), `groupname` (the five group slots' names, see [Where rooms and groups come from](#where-rooms-and-groups-come-from)) and `Sort` (the room's display order).
- Send every field, as the app does. Whether missing fields are kept or cleared is untested.
- A change to `Style` hasn't been captured, but it's a field in the same record, so presumably it's set the same way. **[inferred]**

### getSceneInfo

Lists scenes. Needs a session. The official app calls it twice at startup, with `Type` `2` and then `1`. **[app]**

```http
POST /cgi-bin/cgi/getSceneInfo
{ "Type": 2 }
```

```json
{ "totalScences": 0, "Scenes": [] }
```

```http
POST /cgi-bin/cgi/getSceneInfo
{ "Type": 1 }
```

```json
{ "totalMScences": 0, "MScenes": [] }
```

The keys are spelled `Scences` by the hub. What distinguishes `Type: 1` (`MScenes`) from `Type: 2` (`Scenes`) is unknown, and this hub has none of either, so the record format is unknown too.

### getScheduleInfo

Lists the hub's schedules. Needs a session. **[app]**

```http
POST /cgi-bin/cgi/getScheduleInfo
{}
```

```json
{ "totalschedule": 0, "schedule": [] }
```

This hub has no schedules, so the record format is unknown.

### UploadGPS

**Writes** the hub's location. Needs a session. The official app sends this every time it opens, with the phone's location. The hub uses it for the `latitude`, `longitude`, `timezone`, `sunrise` and `sunset` values in the `GatewayLogin` response. **[app] [inferred]**

```http
POST /cgi-bin/cgi/UploadGPS
{ "latitude": nn.nnn, "longitude": nn.nnn, "timezone": 0.0 }
```

```json
{ "action": "set", "status": "Success" }
```

This request sends numbers, while `GatewayLogin` returns the same values as strings.

### RemoteControl

Moves blinds. Needs a session. The response is fire-and-forget: a `200` with no `errorCode` (or `errorCode: 0`) means the hub accepted the command, not that the blind has finished moving. A nonzero `errorCode` means the hub rejected the command. **[observed] [ref]**

```http
POST /cgi-bin/cgi/RemoteControl
```

#### Move one blind

```json
{ "type": "window", "id": 15566, "action": 37, "model": 1 }
```

| Field | Value |
|-------|-------|
| `type` | `"window"` |
| `id` | The window `Id`. |
| `action` | Target position, on the hub's scale. See [Positions](#positions). |
| `model` | The window's `model` value (`1`). |

**[observed]** This integration uses this command for each blind's own cover entity. The reference client doesn't use it.

#### Move a room (position)

```json
{ "type": "level", "Lid": 3, "id": 17488, "action": 50, "model": 1 }
```

| Field | Value |
|-------|-------|
| `type` | `"level"` |
| `Lid` | The `groupname` slot to move: `0` Left, `1` Middle, `2` Right, `3` All. **[observed]** |
| `id` | The room `Id`. |
| `action` | Target position, on the hub's scale. |
| `model` | The blinds' `model` value (`1`). |

Tested on the Living Room on 2026-11-04. The Study never moved, so `id` scopes the command to the room. **[observed]**

| `Lid` | Moved | Hub's stored `position` |
|-------|-------|-------------------------|
| `0` | Left only | Updated |
| `1` | Middle only | Updated |
| `2` | Right only | Updated |
| `3` | Whole room (All) | Updated |
| `9` | Whole room: every motor in the room, whatever its groups | Only as each motor reports back (see below) |

**`Lid: 9` is the room's ALL** (retested on the Study on 2026-12-09). It moved all three Study blinds, closing them and then opening them, including Study Right (`ab36`), which doesn't answer status requests. It doesn't depend on which groups the motors are in, so it works on any hub. But the hub doesn't write the commanded position. Each motor's stored `position` changes only when that motor reports back after moving, which can take more than a minute. A motor that doesn't report keeps its old value: **[observed]**

| After `Lid: 9` to `37` | Left `83ee` | Middle `3cce` | Right `ab36` |
|---|---|---|---|
| Stored before | `100` | `100` | `100` |
| 33 s | `37` | `100` | `100` |
| 94 s | `37` | `37` | `100` (actually open) |

The 2026-11-04 test, which concluded that `Lid: 9` doesn't record positions at all, probably read them before the motors had reported.

**`Lid: 3`** moves remote group 4, which is every blind on this hub (see [Where rooms and groups come from](#where-rooms-and-groups-come-from)). The hub writes the commanded position for every blind in the group straight away, whether or not the motor reports. After `Lid: 3` to `37` on 2026-12-09, all three Study blinds, `ab36` included, read `37` within 3 s. **[observed]**

From v0.4.2 this integration picks the `Lid` for each room from the blinds' `level` data. If a group slot contains every blind in the room, it sends that slot (slot 3 if it qualifies, as on this hub), which gives immediate, complete positions. Otherwise it sends `Lid: 9`, which moves every blind on any hub, but whose positions arrive late or, for a silent motor, never. It then also skips the Favorite button's record step, which would only resend the move. With no `level` data it sends `Lid: 3`, as v0.3.8–v0.4.1 always did. Up to v0.3.7 it always sent `Lid: 9`. `Lid: <window Level>` (the reference client's approach) is `0` here, which moves only the Left group.

#### Room presets

```json
{ "type": "fullopen",  "action": 2, "id": 17488 }
{ "type": "fullclose", "action": 2, "id": 17488 }
{ "type": "Favorite",  "action": 2, "id": 17488 }
```

| `type` | App label | This integration's button |
|--------|-----------|---------------------------|
| `fullopen` | View | `button.<room>_view` |
| `fullclose` | Privacy | `button.<room>_privacy` |
| `Favorite` | Favourite (capital F) | `button.<room>_favorite`. From v0.3.11 it sends `Favorite`, then 20 s later a `level` command with `Lid: 3` to the **Favorite position** option (default `65`), because the hub doesn't record `Favorite`. The blinds are already there, so the second step only records the position. Any later command to the room cancels it. |

The hub replies `{"Favorite": "ok"}` (keyed by the command type) rather than `{"remote": "ok"}`. **[observed]**

`action` **must be `2`**. With `action: 1`, every room moved, whatever `id` was sent. The official app and the reference client also send `action: 2` for `fullopen` and `fullclose`. **[observed] [app] [ref]**

The official app sends `Favorite` **without** an `action` field: `{"type": "Favorite", "id": <room id>}`. With `action: 2` it works the same. The app never reads or sends the favourite position itself, so it isn't exposed by the API; it's presumably stored in the motors or the hub. **[app] [observed]**

#### Battery check and blind search

The app's battery checks ask the motors to report their status. The hub then stores the motors' new readings (`battery`, `Rssi`, `temp`, `solar`), which `getWindowInfo` returns. **[app] [observed]**

```json
{ "type": "check_battery", "action": 1 }
{ "type": "check_battery", "action": 2, "id": 17488 }
{ "type": "search", "action": 1, "id": 43830 }
```

| Request | App action | Response |
|---------|------------|----------|
| `check_battery`, `action: 1` | Check all | `{"check_battery": "ok"}` |
| `check_battery`, `action: 2`, `id` = room `Id` | Check one room | `{"check_battery": "ok"}` |
| `search`, `action: 1`, `id` = window `Id` | Check one blind | The motor's status record (below), or `{"search": "search timeout"}` after about 9 s when the motor doesn't answer |

`action` follows the room presets: `1` means every room and `2` means the room in `id`. `check_battery` is fire-and-forget, like the other commands, so `ok` doesn't mean every motor answered. **[app]**

`search` waits for the one motor's reply, which took about 3 s. The reply is a single record in the `getWindowInfo` format, with the motor's live readings (Study Middle `3cce`, 2026-12-09, abridged): **[observed]**

```json
{ "Id": 15566, "Name": "Middle 3cce", "RId": 17488, "groupId": 0, "scenes": [ ],
  "level": [0, 1, 0, 1, 0], "battery": "80", "position": 50, "Rssi": 86,
  "temp": 20, "ver": "0.6.13", "solar": 0, "usb": 0 }
```

In the reply, `groupId` is `0` and `scenes` is empty. The hub copies the readings into its stored record (`getWindowInfo` then reported `battery` `"80"`, `Rssi` `86`, `temp` `20`, `solar` `0`) but keeps its own `groupId` (`10`) and `scenes`. **[observed]**

**[observed]** `check_battery` moves the blinds; `search` doesn't. After `check_battery` on 2026-12-09, every blind in the checked rooms had closed and the hub reported them all at `100`, including two Living Room blinds that had been at `65`. A `search` for Study Middle left it where it was (`50`, confirmed by looking). So `search` is the safe way to refresh one blind's readings.

**[manual]** The app guide says the same: during a check "the window covering will raise or tilt down automatically". When it connects, the app warns about motors below 20% battery or with a weak signal.

**[observed]** A check is the only known way to replace a newly paired motor's placeholder readings; see [Hub behaviour and quirks](#hub-behaviour-and-quirks). This integration sends `search` from each blind's **Refresh battery** button (from v0.4.1). It never sends `check_battery`, because that moves the blinds.

#### The full `type` vocabulary

`RemoteControl` reads the fields `type`, `id`, `action`, `Lid`, `value`, `Gid`, `model`,
`speed`, `mode`, `motor` and dispatches on `type`. The complete set of `type` values, from
disassembling `cmd_agent` (see [HUB-INTERNALS.md](HUB-INTERNALS.md)), is below. Only the
first group is used by this integration or seen from the app; the rest are installer,
scene, pairing and firmware commands — several **move motors or change device setup**, so
don't send them blind. Meanings beyond the documented ones are inferred from the names.

| `type` | Group | Meaning |
|--------|-------|---------|
| `window` | position | move one blind (documented above) |
| `level` | position | move a room group (documented above) |
| `fullopen` / `fullclose` / `Favorite` | preset | room presets (documented above) |
| `check_battery` / `search` / `check` | status | ask motors to report; `check`/`check_battery` move blinds, `search` doesn't |
| `jog` / `set_horizontal` / `start_horizontal` / `set_bottom` / `set_backlash` / `Calibration` | **motor setup** | installer calibration — jog the motor, set the top/bottom limits, backlash and tilt reference. These drive the motor; the app exposes them only in setup. **[inferred]** |
| `scene` / `Mscene` | scene | run a scene / multi-scene **[inferred]** |
| `sceneFavorite` / `groupFavorite` / `windowFavorite` | favourite | set/recall a favourite at scene, group or window scope **[inferred]** |
| `house` / `remote` | scope | whole-house and remote-scoped commands **[inferred]** |
| `function_set` / `mcs_window` | misc | device function set; MCS-type window command **[inferred]** |
| `get_firmware_info` / `install_testing_firmware` / `install_formal_firmware` / `deployment_mode` | firmware | query device firmware versions, and trigger an OTA install of the testing or formal build. **Do not send casually.** **[inferred]** |
| `sent_NID` / `reset_AP_mode` / `reset_gateway` | network | send the mesh network ID (pairing), reset the hub's Wi-Fi AP mode, reset the gateway **[inferred]** |

The `get_firmware_info` reply is keyed by device type: `shutter`, `hub_fw`, `remote`,
`repeater`, `gatewaysw`, `MR32B3`, `MCS1`, `DMCS`, each with a `_test` counterpart (the
staging/testing channel). These match the firmware trees under `/etc/shutter/` on the hub.
**[observed]**

### Other endpoints in the firmware

The whole set of `/cgi-bin/cgi/` paths the hub program (`/usr/bin/cmd_agent`, see
[HUB-INTERNALS.md](HUB-INTERNALS.md)) dispatches on — recovered from its disassembly — is
below. The app and this integration use only the ones documented above; the rest handle
scenes, schedules, Wi-Fi, location and firmware. Request fields are the JSON keys each
handler reads; most sub-commands are selected by an `action` (or `Type`) field. The path
list and the fields are **[firmware]** (read from the binary); meanings are inferred from
the handler names and keys unless marked otherwise.

| Path | Sub-commands | Request fields | Purpose |
|------|--------------|----------------|---------|
| `getSceneInfo` | — | `Type` | List scenes and multi-scenes. |
| `setSceneInfo` | `action`: `set` / `total` / `del` | `action`, `Type`, `SceneId`, … | Create/rename, reorder (`total`), delete a scene. |
| `getScheduleInfo` | — | — | List schedules. |
| `setScheduleInfo` | `action`: `set` / `total` / `del` / `reset` | `action`, … | Create, reorder, delete, reset schedules. |
| `UploadGPS` | — | latitude/longitude (written to `/etc/shutter/GPS.txt`) | Set the location that drives the hub's sunrise/sunset schedules. |
| `Extrafunction` | — | `function`, `id` | A per-device "extra function" selected by `function` on window `id`. |
| `FWversion` | `action`, `type` | `action`, `type` | Query firmware versions. |
| `FirmwareUrl` | — | `url` (must contain `http`) | Set the OTA firmware URL. |
| `FirmwareFile` | — | — | Stage/receive a firmware file. |
| `getUID` / `getUIdInfo` | `get` / `all` / `test` | `action`, `Id`, `number` | Device UID lookup (factory/diagnostic). |
| `WIFISetting` | `action`: `ssid` / `password` / `cipher` / `hidessid` / `WIFISCAN` / `WIFILIST` / `GOCLOUD` / `GOCHECK` | `action`, `ssid`, `password`, `cipher`, `hidessid` | Configure the hub's station Wi-Fi, scan/list APs (reply carries `ssid`, `cipher`, `APlist`), connect to the cloud (`GOCLOUD`) or run a cloud/firmware check (`GOCHECK`). |

**`GOCHECK` is a `WIFISetting` action, not an endpoint** — `/GOCHECK` as a path doesn't
exist (an earlier probe of it 500'd for that reason).

**Scene / schedule record shapes** (field names from the handlers; this hub has none
defined, so no live example). A scene carries `SceneId`, `UserId`, `Name`, `Color`,
`Style`, `RoomId`, `Sort`, `flag` and a `Windows` array of `{ Id, Position, Angle, realId,
Type }`; `getSceneInfo` returns `Scenes` (total `totalScences`) and the multi-scene variant
`MScenes` (`MSceneId`, `MUserId`, `MName`, `MColor`, `MStyle`, `MRoomId`, `MSort`;
`totalMScences`). A schedule carries `ScheduleId`, `SceneId`, `TimeType`, `Hour`, `Minute`,
`Repeat`, `RoomId`, `IsMutilscene`, `Switch`; `getScheduleInfo` returns `schedule` (total
`totalschedule`). **[observed]**

**Runtime note (firmware `2.0.7.15`, 2026-12-10):** `getUID`, `getUIdInfo`, `GOCHECK`,
`getSceneInfo`, `getScheduleInfo` and `FWversion` all return **HTTP 500** (a Cherokee error
page, not JSON) when called with a session, while `getRoomInfo`/`getWindowInfo` on the same
session return JSON. The CGI Cherokee runs is `/usr/bin/cgi`, which relays to the
`cmd_agent` daemon over a socket; these handlers appear to need specific parameters or
non-empty data (the hub's scene/schedule files are empty `{}`) and otherwise fail. Treat
them as present-but-fragile, not as the documented, app-used endpoints. **[observed]**

No hub endpoint is password-gated
beyond [`GatewayLogin`](#gatewaylogin); [`AdminLogin`](#adminlogin--adminlogout) ("Edit
Mode") takes an empty body. Any "engineering mode" in the app is therefore an app-side gate,
not a separate hub credential: disassembly of `cmd_agent` (not stripped) shows no
engineering/service function or password — the string `engineer` appears nowhere in the
hub's code or config, and the only password check in the binary is `GatewayLogin` against
`/var/www/cgi-bin/.pw`. **[firmware]**

---

## Data model: rooms, groups, levels

```
Hub
 └─ Room (getRoomInfo.Id, Style, groupname[0..4])
     └─ Blind (getWindowInfo.Id, RId → room)
          ├─ level[0..4]     membership in groupname slots
          ├─ groupId         same membership as a bitmask
          ├─ levelsort[0..4] order within each group
          └─ Level           0 here; meaning unknown (not the Lid to send)
```

Confirmed by the `Lid` tests on the Living Room (2026-11-04): **[observed]**

- Each room has five group slots: `Left`, `Middle`, `Right`, `All`, `group5`.
- Every blind is in exactly one of Left, Middle or Right, and also in **All** (slot 3).
- The slot numbers are what `Lid` selects in `level` commands (`0` Left … `3` All).

### Where rooms and groups come from

**[manual]** A room is a Norman Dial remote that has joined the hub. Each remote has five groups (buttons 1–5) and an ALL button, and each motor is paired to one or more of the groups on its remote. When a remote joins the hub, its groups and its favourite position are copied to the hub and the room appears in the app. The app can rename rooms and groups but can't change which motors are in a group: that's done on the remote. After a change on the remote, the hub only picks it up from a manual search (see the README's [Linking hub to blinds](README.md#linking-hub-to-blinds)), which takes 3–5 minutes.

**[inferred]** So the five `groupname` slots are the remote's groups 1–5, `level[n]` is "paired to remote group n+1", and `Lid` selects remote group `Lid`+1. On this hub the installer named group 4 "All" and paired every motor to it, which is why `Lid: 3` moves the whole room here. On a hub set up differently, `Lid: 3` would move whichever motors are in group 4, possibly none. The remote's own ALL button isn't a slot: it's `Lid: 9`, which moves every motor in the room whatever its groups (confirmed 2026-12-09, see [Move a room](#move-a-room-position)).

This also explains Study Right (`ab36`) ignoring `Lid: 3` until it was re-added: its motor wasn't paired to remote group 4, whatever the hub's stored `level` said.

**[observed]** After a factory reset (2026-12-10) the hub reported no rooms or blinds. Joining only the Study remote (Reset, hub button, ☆) and running a manual search brought back **both** rooms and all six blinds, with their old room and blind IDs and the right `level` memberships, but with default names (`group1`…`group5`, `Id xxxx`), `Style` and `Color`. **[inferred]** So the search builds rooms from what the motors report (their remote and groups), not from the remotes: the motors carry their pairing data, as the PowerMotion manual's "backup remote data from motor" shows. A remote's join seems to be what lets the hub talk on the motors' network at all; names and room types live only in the hub and have to be set again with [setRoomInfo](#setroominfo) and [setWindowInfo](#setwindowinfo).

Inferred from the 6 blinds on this hub, not tested: **[inferred]**

- `groupId` encodes the same membership as a bitmask: `9` = `0b01001` (Left + All), `10` = `0b01010` (Middle + All), `12` = `0b01100` (Right + All).
- `levelsort` gives each blind's order within a group. In its own group (Left, Middle or Right) every blind is `1`. In All (slot 3) the order is Middle `1`, Left `2`, Right `3` in both rooms, which isn't left-to-right. It may be the order the blinds were paired in.
- `Level` is `0` everywhere here. On hubs with stacked shutters it probably numbers the panel tier, but that's unconfirmed.

---

## Positions

The wire `position` / `action` is on the hub's own scale, `0`–`100`. Only these values are reliable, and other values behave like `0`:

| Value | On this hub (Living Room, checked 2026-11-04) |
|-------|-------------------------------|
| `100` | Fully closed (up) |
| `81` | |
| `65` | Favourite. The hub's own `Favorite` moves the blinds here (35% open in HA). |
| `50` | |
| `37` | Open. This integration's "open" target (63% open in HA). |
| `25` | |
| `12` | |
| `0` | Nearly fully closed (down) |

**[observed]** Both ends of the travel are closed and the louvers are open around the middle. That's the behaviour of tilt shutters (see [Room styles](#room-styles)). This integration inverts and snaps values for HA (`ALLOWED_POSITIONS`, `_normalize_position`), and sends `37` for "open".

---

## Room styles

The reference client uses `getRoomInfo.Style` to decide how positions map to open and closed: **[ref]**

| `Style` | Behaviour |
|---------|-----------|
| `2`, `3`, `13` | **Tilt-open.** The middle of the travel (`37`) is visually open, and both ends (`0` and `100`) are closed. |
| `13` | Also **reversed close**: the preferred close is `100` rather than `0`. |
| anything else (e.g. `1`) | Linear: `100` is open and `0` is closed. |

On this hub, the Study is `Style 13` and the Living Room is `Style 1`.

**[observed]** `Style` doesn't reliably describe the covering: the Study (`13`) and the Living Room (`1`) have the same tilt shutters, and both behave as tilt-open (see [Positions](#positions)).

This integration shows covers in tilt rooms as tilt in HA rather than position: tilt is `100 - position`, open is tilt `63` (`37`), and tilt `0` and `100` are both closed. Which rooms are tilt is an option, which defaults to the tilt-open styles above. Close sends `0` for Styles 2 and 3, and `100` otherwise.

---

## Error codes and failure modes

| Signal | Where | Meaning | How to handle it |
|--------|-------|---------|------------------|
| HTTP `401` | any request | Session expired. | Log in again, then retry once. **[observed]** |
| HTTP `401`/`403` | `GatewayLogin` | Credentials rejected. | Auth failure. **[observed]** |
| HTTP `500` | `GatewayLogin` | Busy (scheduled job) or stuck CGI. | Retry up to 3 times, 5 s apart. If it persists, the hub needs a restart. **[observed] [ref]** |
| `{"error": -2}` with HTTP `200` | data endpoints | Session expired, reported without a 401. | Force a new login and retry once. **[observed]** |
| `{"errorCode": -2}` with HTTP `200` | `getRoomInfo` | Sent without a session cookie (tested 2026-12-28). | Log in, and send the cookie back. **[observed]** |
| `errorCode: -1` | `GatewayLogin` | Wrong password (doesn't match `/var/www/cgi-bin/.pw`). | Auth failure. **[observed]** |
| `errorCode: -12` | `GatewayLogin` | Stuck. A reload doesn't clear it. | Power-cycle the hub. **[observed]** |
| `errorCode: -13` | `GatewayLogin` | `app_version` missing or unparseable — the hub logs `Invalid APP version!`. **Not** a password/session error. | Send a valid `app_version`. **[observed]** |
| `errorCode: -14` | `GatewayLogin` | `app_version` present but below the minimum the hub accepts (`1.0.0`, `0.9`, even `2.0.0` are rejected; `2.11.21` is accepted) — `APP version not match!`. | Send a current `app_version`. **[observed]** |
| `errorCode: -15` | `GatewayLogin` | The hub's radio/MCU firmware isn't ready — `MCU firmware not match!`. This is the code seen during the hub's scheduled jobs, when the radio is busy. | Transient: retry. **[observed]** |
| `errorCode: -16` | `GatewayLogin` | Both `app_version` and MCU firmware fail the check — `APP & MCU firmware not match!`. | Send a current `app_version`; if it persists, the hub firmware is mid-update. **[observed]** |
| other nonzero `errorCode` | `RemoteControl` | Command rejected. | Report the failure. **[ref]** |

The `GatewayLogin` codes `-13`, `-14`, `-15`, `-16` are a **version/firmware-compatibility family**, decoded by disassembling `cmd_agent` (not stripped; see [HUB-INTERNALS.md](HUB-INTERNALS.md)) and confirmed with live logins on 2026-12-10. In the handler, the password is checked separately (a mismatch returns `-1`), then a status byte is built: bit 0 = app-version mismatch, bit 1 = MCU-firmware mismatch, giving `-14` / `-15` / `-16`; a missing `app_version` field short-circuits to `-13`. The hub strings quoted above are its own. **[firmware] [observed]**

Note that the error field has two different names. Data endpoints report expired sessions as **`error`**, while login and control use **`errorCode`**. **[observed]**

Up to v0.3.7, this integration treated only `-15` as transient on login and every other code as an auth failure. v0.3.8 changes that: only `-13` is an auth failure, and every other nonzero login code is treated as transient. In light of the decode above this is imperfect but harmless in practice: the integration always sends a current `app_version`, so it never provokes `-13`/`-14`/`-16`, and `-15` (radio busy) is correctly treated as transient. A genuinely wrong password returns `-1`, which the current logic would retry rather than surface as a reauth — but the password is fixed (`123456789`), so this doesn't arise in normal use.

---

## Hub behaviour and quirks

- **Scheduled session drops.** The hub drops sessions and refuses logins (HTTP 500, or `-15`) at **02:10 and 02:24 every night**, and at **:08 past the hour from 05:00 to 09:00**. Each drop lasts about 30–40 s. The hub doesn't reboot during these windows: its uptime keeps counting, and it stays on the network. Don't schedule commands at these times. **[observed]**
- **The CGI can lock up.** Cherokee can still be running a failed CGI request after it has sent the response headers. Read the whole response body before starting the next request, so that requests never overlap. **[ref]**
- **Rapid commands.** The reference client spaces multi-command room moves 1 s apart, for reliability across firmware variants. **[ref]**
- **The scheduled drops aren't schedules.** This hub has no schedules and no scenes (`getScheduleInfo` and `getSceneInfo` return empty lists), so the 02:10, 02:24 and morning :08 login failures come from the firmware itself. **[app]**
- **No push.** The hub never pushes state changes. After sending a command, wait about 5 s and then poll `getWindowInfo`. **[observed]**
- **Positions are mostly the last command, not a measurement.** `getWindowInfo.position` is usually whatever the hub last commanded, for the commands it records. After some commands (`Lid: 9`), motors report their new position back, but slowly, and a motor that can't reach the hub never does. Moving a blind any other way, such as by hand, leaves the reported position wrong. **[observed]**

  | Command | Hub records the new position? |
  |---------|-------------------------------|
  | `level` with `Lid` 0–3 | Yes **[observed]** |
  | `level` with `Lid: 9` | Only when each motor reports back, after up to a minute or more; never for a motor that doesn't report **[observed]** |
  | `fullopen` (View) | Yes **[observed]**: `cover.study` changed to open 19 s after View was pressed |
  | `fullclose` (Privacy) | Yes **[observed]**: Living Room stored 50 → 100 |
  | `Favorite` | **No** **[observed]**: blinds moved to favourite, stored positions stayed at 100 |
  | `window` | Unclear: see open question 6 |

- **Resyncing wrong positions.** If the reported positions don't match the blinds, send the room's real position as a `level` command with `Lid: 3` (for example `100` if the blinds are closed). The blinds don't move if they're already there, and the hub records the position. **[observed]**
- **A motor can be missing from a group.** The hub's group data and a motor's actual group membership can disagree. On this hub, Study Right (`ab36`) was listed in the Study's All group (`level[3] == 1`) but ignored `Lid: 3` twice, while it moved for `Lid: 2` (Right) and for the hub's `Favorite`. Re-adding the blind to the room in the Norman app fixed it: on 2026-12-09 a single `Lid: 3` command closed all three Study blinds. **[observed]**
- **Motors protect themselves from heat.** Above 60 °C an MS4 motor opens its louvres by itself to cool down, so a blind can move without a command. The `temp` field is the motor temperature. **[manual]**
- **Stale readings.** `solar` is `65535` when there's no reading. Some blinds don't report `Rssi` at all. **[observed]**
- **A newly paired motor reports placeholder readings until it answers a battery check.** On 2026-12-09, the two blinds that had just been added or re-added in the app were the only ones with `Rssi` exactly `100`. One reported `battery` `"100"` (Study Right `ab36`) and the other `"0"` (Living Room Middle `6db8`). The app showed `0%` for both. `6db8` was working and moved several times that morning without its reading changing, so moving a blind doesn't refresh it. A [battery check](#battery-check-and-blind-search) does: afterwards `6db8` reported `battery` `"89"`, then `"90"`, with `Rssi` around `62`, and the other blinds' readings changed slightly. `ab36` still reported `100` and `100` after two checks of all blinds and a check of the Study, and a `search` for it returned `search timeout`. So `ab36` carries out commands but doesn't answer status requests, and its readings stay at the placeholders. A `battery` of `"0"` on a blind that still moves is probably a placeholder, but this integration shows the value as it is, since a flat battery also reads `0`. **[observed] [app]**

---

## Open questions

1. **Resolved (2026-11-04):** `Lid` in `type: "level"` is the `groupname` slot (`0` Left, `1` Middle, `2` Right, `3` All). See [Move a room](#move-a-room-position).
2. **Per-group entities.** Because `Lid` 0–2 move a single group, Left, Middle and Right could each become their own entity, without needing `type: "window"`.
3. **What does `errorCode: -12` mean exactly?** Mostly answered for the login family by disassembling `cmd_agent` (see [Error codes](#error-codes-and-failure-modes) and [HUB-INTERNALS.md](HUB-INTERNALS.md)): `-1` is a wrong password, and `-13`/`-14`/`-15`/`-16` are an app-version / MCU-firmware compatibility family. `-12` is still unconfirmed — it's a generic error path in the handler and was seen once (2026-10-18) as a stuck login that a reload didn't clear.
4. **Endpoints that aren't documented yet.** The 2026-11-04 capture found `getSceneInfo`, `getScheduleInfo` and `UploadGPS`, and showed the drops aren't caused by schedules. Still not captured: creating a schedule or scene (the record formats), and the hub settings and firmware screens.
5. **Resolved (2026-12-11):** the meaning of `initiated`, `admin`, `leave` and `version_control` in the login response, from disassembling the handler in `cmd_agent` (see the [login field table](#gatewaylogin) and [HUB-INTERNALS.md](HUB-INTERNALS.md)). `admin` is whether a client holds the app's **Edit Mode** (`AdminLogin`); `leave` is a separate "leave home" / away flag; `initiated` is a `"0"`/`"1"` setup flag; and `version_control` is always `0` (a hard-coded literal, wired to nothing). The app's **Operation Mode** (any number of users) vs **Edit Mode** (one at a time, needed to edit scenes and schedules) maps onto `admin`. **[firmware]**
6. **Does `type: "window"` record positions?** `fullclose` does and `Favorite` doesn't (tested 2026-11-04). On 2026-12-09 a `window` command to `100` for a blind already at `100` (stored `37`) was followed by a stored `100`, but it was sent just after a `Lid: 9` close, and another blind's stored position changed at the same time. So that may have been a motor reporting back. Retest on a blind whose stored position is stale, with no other command in the previous two minutes.
7. **Where is the favourite position stored?** Not in anything the API returns. The hub doesn't record it after a `Favorite` command, nothing in `getRoomInfo` or `getWindowInfo` holds it (`scenes[].Position` is `0` everywhere), and the official app never reads it either. The manuals answer most of this: the favourite is set on the remote ("Setup My Favourite") for each group, and is copied to the hub when the remote joins. So it lives in the remote and the motors, and isn't exposed by the API. An integration has to be told the position (this one has a **Favorite position** option). **[app] [observed] [manual]**
8. **Resolved (2026-12-10): why didn't the Study Right motor answer the hub?** A new motor fitted in that shutter moved for the remote and for room commands, but the hub never heard from it: its record (`ab36`) kept the pairing placeholders, `search` timed out, and after the record was deleted no search found it. Searches on this hub often ran for 20 minutes or more, and once overnight, without finishing. A motor backup to the Study remote worked, so the motor could transmit, and the fault was on the hub's side. A factory reset (button held 20 s), then joining the Study remote with ☆ and a manual search, found it at once as `2b81` (11137) with real readings (battery 99, `Rssi` 63). Joins with **Up** instead of ☆ never completed after the reset. **[inferred]** The hub's earlier setup probably came from a join that never completed, so it could command the motors it already knew but not hear new ones. **[observed] [inferred]**
