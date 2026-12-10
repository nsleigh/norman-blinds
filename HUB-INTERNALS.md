# Norman Gen 1 hub — internals

Notes on the hub's hardware and software, gathered from a **root shell over the hub's
serial console** (2026-12-10, on this repo's hub `NORMANHUB_9DDD2D`). This is background
for anyone extending the integration: it explains what serves the local HTTP API that
[API.md](API.md) documents, and where the hub keeps its state. [API.md](API.md) remains
the spec for the API itself.

Everything here was read-only; nothing on the hub was changed. The on-device program
(`cmd_agent`) is a stripped binary, so this confirms endpoint names, wiring and the
on-disk data shapes, **not** the exact decision logic. Behaviour still has to be checked
against the real hub, exactly as [CLAUDE.md](CLAUDE.md) and [API.md](API.md) warn.

> **Warning.** The serial console gives unauthenticated root. Opening the case and
> connecting to the jack is entirely at your own risk: it can void the warranty and
> damage the hub. The credentials below are the manufacturer's defaults, recorded as
> findings — they are not secrets this integration relies on.

---

## Serial console

The hub exposes its Linux console on the **3.5 mm "RS232" jack** listed in the hub manual
(`docs/norman-hub-user-manual.pdf`, which gives no pinout). Pinout as measured on this hub:

| 3.5 mm contact | Signal | Idle voltage | DB9 (PC side) |
|---|---|---|---|
| Sleeve | Ground | 0 V | pin 5 |
| Ring | Hub **TX** | −5.62 V | pin 2 (RX) |
| Tip | Hub **RX** (5 kΩ to sleeve) | 0 V | pin 3 (TX) |

- **True RS232 levels** (not 3.3/5 V TTL), so a plain USB-RS232 adapter works directly.
- **115200 8N1.** `screen /dev/<your-serial-dev> 115200` for a live terminal.
- **Login: `root`, no password** → full root shell.
- Userland is **BusyBox v1.24.1**: `head` has no `-c`/`-n<num>` short forms (use `head -n N`,
  `cut -c1-N`).

Boot chain: **U-Boot 2016.03** → `zImage` from `mmc1` → **Linux 4.1.15** ("Freescale i.MX
Release Distro 4.1.15-2.0.1", `armv7l`), getty on `ttymxc1`. The U-Boot autoboot countdown
is 3 s. Hardware is an **NXP i.MX6UL** (board string "MX6UL 14x14 EVK"), 512 MiB RAM.

---

## How the local HTTP API is served

```
HTTP :80  ──  Cherokee  ──  /cgi-bin/cgi  ──▶  /usr/bin/cmd_agent  (CGI + radio daemon)
                 │                                   │
          /var/www/cherokee                     UART2 ──▶ nRF52832 radio ──▶ blinds/remotes
          (static files)                             │
                                               /etc/shutter/*.txt  (state)
```

- **Web server:** Cherokee on port 80, config `/etc/cherokee/cherokee.conf`. Static root is
  `/var/www/cherokee`. One rule maps the URL directory **`/cgi-bin/cgi`** to a CGI binary in
  `/usr/bin` (`script_alias /usr/bin/cgi`). (`/var/www/cgi-bin/` holds only `.pw`, below —
  the API endpoints are not shell CGI scripts.)
- **The brain:** `/usr/bin/cmd_agent` (ARM binary, built Jul 2022). Its strings contain
  `/GatewayLogin`, `/RemoteControl`, `/getRoomInfo`, `/getWindowInfo`,
  `GatewayLoginPasswordCheck`, `errorCode`, `Content-Type: application/json` — i.e. every
  endpoint in [API.md](API.md). The same process drives the radio over a second UART
  (`/usr/bin/uart2.sh`).
- **Startup:** `/etc/init.d/hub_init.sh` (`start` launches `cmd_agent`, `uart2.sh`, a
  watchdog and Wi-Fi; `stop`/`restart` do `killall cmd_agent`).

### Where the state lives

`cmd_agent` keeps its data as flat JSON files under **`/etc/shutter/`**:

| File | Content |
|---|---|
| `window_json.txt` | the `getWindowInfo` payload (per-blind position, battery, RSSI, groups) |
| `room_json.txt` | the `getRoomInfo` payload (rooms, `Style`, `groupname`) |
| `json_scene_write.txt`, `json_Mscene_write.txt` | scenes / multi-scenes |
| `json_schdule_write.txt` | schedules |
| `GPS.txt` | location (for sunrise/sunset scheduling) |

So the data the integration polls over HTTP is served straight from these files.

### Credentials (manufacturer defaults)

- **API login password:** `/var/www/cgi-bin/.pw`, seeded by `hub_init.sh` with
  **`123456789`** — the default in [CLAUDE.md](CLAUDE.md)/[API.md](API.md).
- **Fallback AP:** when not joined to a home network the hub runs its own Wi-Fi AP,
  SSID `NORMANHUB_xxxxxx`, WPA2 passphrase **`norman1974`** (the hub manual's older
  `qwertyuiop` is rewritten to this by `hub_init.sh`).

### Radios and firmware

The blinds, remotes, repeaters and the hub's own radio are **Nordic nRF52832** devices.
The hub does over-the-air firmware updates to them; images live under
`/etc/shutter/{shutter,Remote,Gateway,Repeater,MR32B3}/nrf52832_xxaa.bin`
(`MR32B3` is a newer device type). The local HTTP API never exposes this.

### Cloud side (not used by this integration)

`cmd_agent` also talks to **Nien Made** (Norman's parent company) servers, which the
local API doesn't surface:

- `smart-home.nienmade.com.tw` / `smart-home.nienmade.com.cn`
- OTA firmware: `ota.iccapp.info/api/get_firmware`, `.../mba/v1/files/lastest`

This integration is local-only and never contacts these.

---

## Live data from this hub (2026-12-10)

Dumped from `/etc/shutter/*.txt`. Confirms two things the code depends on.

### Group slots — confirms `room_lid()`

`room_json.txt` gives each room `groupname = ["Left", "Middle", "Right", "All", "group5"]`,
and each window's `level` array (5 slots) marks which of those groups the blind belongs to.
For every blind in both rooms, only **slot index 3 ("All")** is set:

| Window | Room | `level` | `levelsort` |
|---|---|---|---|
| 28088 Middle | Living Room | `[0,1,0,1,0]` | `[0,1,0,2,0]` |
| 47287 Left | Living Room | `[1,0,0,1,0]` | `[1,0,0,1,0]` |
| 48143 Right | Living Room | `[0,0,1,1,0]` | `[0,0,1,3,0]` |
| 15566 Middle | Study | `[0,1,0,1,0]` | `[0,1,0,2,0]` |
| 33774 Left | Study | `[1,0,0,1,0]` | `[1,0,0,1,0]` |
| 11137 Right | Study | `[0,0,1,1,0]` | `[0,0,1,3,0]` |

So `room_lid()` returns `ROOM_DEFAULT_LID = 3` ("All") for both rooms — correct. `levelsort`
confirms slot 3 is the ordered all-group (its values run `1/2/3` across Left/Middle/Right,
while each single-blind slot is just `1`); the hub writes the commanded position to all
three blinds through it. There is no off-by-one: slot index 3 is the "All" group and the Lid
to send is 3.

### Tilt `Style` is unreliable — confirms the `tilt_rooms` option

`room_json.txt`:

```json
{ "totalRooms": 2, "rooms": [
  { "Id": 6385,  "Name": "Living Room", "Style": 1,  "groupname": ["Left","Middle","Right","All","group5"] },
  { "Id": 17488, "Name": "Study",       "Style": 13, "groupname": ["Left","Middle","Right","All","group5"] } ] }
```

Living Room is **Style 1**, Study is **Style 13**, but both rooms have the *same* tilt
shutters. `TILT_ROOM_STYLES = {2, 3, 13}` would flag Study as tilt and **miss Living Room**.
This is the hub's own data proving why `Style` can't drive tilt detection, and why the
manual `tilt_rooms` option exists (see [CLAUDE.md](CLAUDE.md)). Every blind also reports
`angle: 0`; tilt state is carried in `position`, which the entity layer converts
(HA tilt = 100 − hub position).
