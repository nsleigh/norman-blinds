# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Home Assistant custom integration (`custom_components/norman_blinds`) for Norman Blinds/Shutters hubs, built by reverse-engineering the hub's local HTTP API (there is no official API). It talks directly to the hub over the local network (`local_polling` IoT class) — no cloud dependency.

There is no linter config or build step. It's installed into Home Assistant via HACS (or manually).

Tests live in `tests/` and run under `pytest-homeassistant` (HA core's own test package, which replaced `pytest-homeassistant-custom-component` from 2026.12), pinned in `requirements_test.txt`. Its version is the Home Assistant version it installs; bump it when moving to a newer HA (HA needs Python 3.14+). CI runs them on every push to main and every PR (`.github/workflows/tests.yml`). Locally:

```bash
uv venv --python 3.14 .venv && uv pip install --python .venv -r requirements_test.txt
.venv/bin/pytest -q
```

`tests/test_api.py` drives `NormanBlindsApiClient` with a fake aiohttp session (login retries, 401 / `{"error": -2}` handling, payloads, Favorite record/cancel). The other tests set the integration up in a test HA with the client's hub calls patched (`mock_api` in `tests/conftest.py`), using payload shapes from API.md. Add a test when you change hub-facing behaviour. The tests can't tell you how the real hub responds; check that against API.md.

## Norman hub API

The hub's undocumented HTTP API is fully documented in API.md: request/response payloads for every endpoint (`GatewayLogin`, `GatewayLogout`, `AdminLogin`/`AdminLogout`, `RemoteControl` window/room/preset commands, `getRoomInfo`, `getWindowInfo` and more), plus positions, room styles, error codes and hub quirks. Read it before touching `api.py` — it's the closest thing to a spec this integration has. README.md only links to it.

Key quirks of the hub API that shape the code:
- Auth is cookie-session based via `GatewayLogin` with a fixed password (`123456789` unless changed) — not a real credential.
- The hub sometimes returns HTTP 401 on session expiry, but other times returns HTTP 200 with `{"error": -2}` in the body instead. `api.py`'s `_request` handles both by forcing re-login and retrying once.
- `RemoteControl` is fire-and-forget: no `errorCode` (or `0`) means accepted, any other `errorCode` means the hub rejected the command. `_request` raises `NormanBlindsCommandError` (after one re-login for `-13`), and entities run commands through `coordinator.async_command()`, which turns API errors into `HomeAssistantError` so the user sees the failure.
- During its scheduled jobs the hub may answer `GatewayLogin` with HTTP 500, or with HTTP 200 and `{"errorCode": -15}`. Both are transient: login retries them and they must never surface as `NormanBlindsAuthError`, which would stop polling and force a reauth. Only the errorCodes in `AUTH_LOGIN_ERROR_CODES` (const.py, currently `-13`) count as a rejected login; every other nonzero code is treated as the hub being busy.
- Blind/room position values are inverted and quantized: the wire protocol's `position`/`action` is 0 (open) to 100 (closed) in fixed steps (`ALLOWED_POSITIONS` in const.py: 100, 81, 65, 50, 37, 25, 12, 0). Home Assistant's `CoverEntity` convention is the opposite (0 = closed, 100 = open), so the entity layer converts and snaps to the nearest allowed step (`_normalize_position` in cover.py).
- Tilt shutters have louvres open at hub 37 and closed at both ends. Covers in tilt rooms expose tilt instead of position (HA tilt = 100 − hub position, `open_tilt_position` 63, `closed_tilt_positions` [0, 100], attributes new in HA 2026.12) and keep open/close. Which rooms are tilt is the `tilt_rooms` option (room ids as strings, `tilt_room_ids()` in devices.py). Until it's set, rooms whose `getRoomInfo` `Style` is in `TILT_ROOM_STYLES` (2, 3, 13) are tilt, but Style is unreliable: the author's Study (13) and Living Room (1) have the same tilt shutters. Close goes to hub 0 for `CLOSE_AT_0_STYLES` (2, 3), hub 100 otherwise. Covers re-check the mode on every poll and when options change (an update listener in cover.py, no reload).
- Room-level "preset" commands (`view`/`privacy`/`favorite`) map to distinct wire command types (`fullopen`/`fullclose`/`Favorite`) — see `ROOM_PRESETS` in const.py — and are separate from plain position commands (`type: "level"` for rooms, `type: "window"` for individual blinds).

## Architecture

Standard HA integration layering — `__init__.py` wires these together at `async_setup_entry`:

- **`api.py`** — `NormanBlindsApiClient`: thin async HTTP client, owns login/session/retry logic. All hub communication goes through here; nothing else should call `aiohttp` directly. `async_get_combined_state()` fetches rooms + windows and merges each window with its owning room (matched by room ID across several possible key names — the hub's field naming isn't fully consistent between endpoints) plus a `suggested_area` for HA's area assignment.
- **`coordinator.py`** — `NormanBlindsDataUpdateCoordinator` (HA `DataUpdateCoordinator`), polls `async_get_combined_state()` every `DEFAULT_SCAN_INTERVAL` (30s) and translates API exceptions into HA's `ConfigEntryAuthFailed`/`UpdateFailed`.
- **`cover.py`** — two entity classes on a shared base (`_NormanCoverBase`: position/tilt mode, commands, snapping): `NormanBlindsCover` (one per physical blind/window) and `NormanBlindsRoomCover` (one per room, aggregating/averaging its member blinds' positions and issuing room-level commands). Both do optimistic local state update immediately after sending a command, then schedule `_delayed_refresh()` (sleeps `DEFAULT_REFRESH_DELAY` before polling) since the hub doesn't push state changes.
- **`sensor.py`** — diagnostic sensors per window (battery, RSSI, temperature, position, solar, USB power, firmware version, model), generated from `WINDOW_SENSORS` descriptions; skips creating a sensor if the underlying field is absent from that window's payload.
- **`button.py`** — one button per room per preset (`view`/`privacy`/`favorite`). View and Privacy send the hub's `fullopen`/`fullclose`; Favorite sends the hub's `Favorite` (which reaches every motor), then after `FAVORITE_RECORD_DELAY` sends a room position command (`Lid` 3) to the `favorite_position` option so the hub records it, because the hub's own `Favorite` doesn't update its stored positions. The pending record step lives in `api.py` and is cancelled by any later command to that room (or any window command) and on unload; derives rooms from `getRoomInfo` when available, otherwise reconstructs a room list from window payloads (hub responses aren't always internally consistent about which rooms exist).
- **`config_flow.py`** — single-step config flow (host + password) that validates by calling `async_get_combined_state()` before creating the entry, plus a reauth step (password only) that HA starts when the coordinator raises `ConfigEntryAuthFailed`, and a reconfigure step (host + password). A reload of the entry aborts any open reauth flow.

**Hub identity**: the config entry's `unique_id` is the hub's `hubId` from `GatewayLogin` (`hub_id_from()` in api.py), so the hub keeps its identity if its address changes. Entries made before v0.3.14 are keyed by host ("legacy", `is_legacy_entry()` in `__init__.py`) and are re-keyed to the `hubId` on their first successful setup. For hub-keyed entries the client's `expected_hub_id` is set, and a login from a different hub raises `NormanBlindsWrongHubError` before any data is read or command sent; the coordinator reports it as `UpdateFailed` without serving cached data. Reauth and reconfigure abort with `wrong_hub` if a different hub answers; a hub that reports no `hubId` falls back to being keyed by host.

**Entity lifecycle pattern** (repeated in cover.py, sensor.py, button.py): each platform's `async_setup_entry` builds entities from the coordinator's current data, then registers a coordinator listener that rebuilds the entity list on every update and adds only entities whose `unique_id` hasn't been seen yet — this is how newly-detected blinds/rooms get added to HA without a restart.

**Device identity** (helpers in `devices.py`): all entities for a given window share device identifier `(DOMAIN, f"window_{window_id}")`. Each room has its own device `(DOMAIN, f"room_{room_id}")`, which holds the room cover and preset buttons. The hub is `(DOMAIN, "hub")`, registered in `async_setup_entry`; no entity lives on it. Window and room devices link to it with `via_device_id` (the hub's registry id, kept on the coordinator as `hub_device_id`), not the deprecated `via_device` identifier tuple, and are described with `DeviceInfo` rather than plain dicts. `via_device_id` needs HA 2026.8+ and the tilt attributes 2026.12+, hence the minimum in `hacs.json`. Room entities must not sit on the hub device: since 2026.x HA puts the device name in front of every entity's name and entity id (even with `has_entity_name = False`, unless the entity name already starts with the device name), so they'd read "NORMANHUB_ABCDEF Study". Room devices also get no `suggested_area`, or HA would prefix the area to entity ids too (`cover.study_study`). `__init__.py`'s `async_remove_config_entry_device` only allows removing devices the hub no longer reports (windows and rooms in its last-known data) — this stops users from deleting still-live devices from the UI while allowing cleanup of blinds or rooms removed from the gateway.

## Versioning

Bump `version` in `manifest.json` when making a release-worthy change (see recent commit history for the pattern, e.g. `6a093b2 Bump version to 0.3.0`).

Releases are tagged `vX.Y.Z` on the release commit and published as a GitHub release (`gh release create`) with notes in the "## Changes since vPREV" bullet style; HACS picks up new versions from the release. The `Release zip` workflow (`.github/workflows/release.yml`) builds `norman_blinds.zip` and attaches it when a release is published, and HACS installs from that zip (`zip_release` in `hacs.json`), so a release without the zip can't be installed. The workflow fails if `manifest.json`'s version doesn't match the tag; to fix a release, correct it and re-run the workflow by hand with the tag. From v0.3.5 on, use annotated tags (`git tag -a vX.Y.Z -m "vX.Y.Z"`), not lightweight ones. v0.3.4 and earlier are lightweight and are left as they are.
