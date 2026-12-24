# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Home Assistant custom integration (`custom_components/norman_blinds`) for Norman Blinds/Shutters hubs, built by reverse-engineering the hub's local HTTP API (there is no official API). It talks directly to the hub over the local network (`local_polling` IoT class) — no cloud dependency.

There is no linter config or build step. It's installed into Home Assistant via the Home Assistant Marketplace (HACS), or manually.

Tests live in `tests/` and run under `pytest-homeassistant` (HA core's own test package, which replaced `pytest-homeassistant-custom-component` from 2026.12), pinned in `requirements_test.txt`. Its version is the Home Assistant version it installs; bump it when moving to a newer HA (HA needs Python 3.14+). CI runs them on every push to main and every PR (`.github/workflows/tests.yml`). Locally:

```bash
uv venv --python 3.14 .venv && uv pip install --python .venv -r requirements_test.txt
.venv/bin/pytest -q
```

`tests/test_api.py` drives `NormanBlindsApiClient` with a fake aiohttp session (login retries, 401 / `{"error": -2}` handling, payloads, Favorite record/cancel). The other tests set the integration up in a test HA with the client's hub calls patched (`mock_api` in `tests/conftest.py`), using payload shapes from API.md. Add a test when you change hub-facing behaviour. The tests can't tell you how the real hub responds; check that against API.md.

## Norman hub API

The hub's undocumented HTTP API is fully documented in API.md: request/response payloads for every endpoint (`GatewayLogin`, `GatewayLogout`, `AdminLogin`/`AdminLogout`, `RemoteControl` window/room/preset commands, `getRoomInfo`, `getWindowInfo` and more), plus positions, room styles, error codes and hub quirks. Read it before touching `api.py` — it's the closest thing to a spec this integration has. README.md only links to it.

Rules that always apply (the hub quirks and architecture behind them are in `.claude/rules/integration.md`, which loads when you work on the integration, its tests or API.md; read it before planning a change to them):
- All hub communication goes through `api.py`'s `_request`, one request at a time; nothing else calls `aiohttp` directly.
- A busy hub (`GatewayLogin` answering HTTP 500 or `errorCode` -15) must never surface as `NormanBlindsAuthError`; only `AUTH_LOGIN_ERROR_CODES` count as a rejected login.
- Never send a saved password to a hub found by zeroconf discovery; any device can announce that name.

## Versioning

Bump `version` in `manifest.json` when making a release-worthy change (see recent commit history for the pattern, e.g. `6a093b2 Bump version to 0.3.0`).

Releases are tagged `vX.Y.Z` on the release commit and published as a GitHub release (`gh release create`) with notes in the "## Changes since vPREV" bullet style; HACS picks up new versions from the release. The `Release zip` workflow (`.github/workflows/release.yml`) builds `norman_blinds.zip` and attaches it when a release is published, and HACS installs from that zip (`zip_release` in `hacs.json`), so a release without the zip can't be installed. The workflow fails if `manifest.json`'s version doesn't match the tag; to fix a release, correct it and re-run the workflow by hand with the tag. From v0.3.5 on, use annotated tags (`git tag -a vX.Y.Z -m "vX.Y.Z"`), not lightweight ones. v0.3.4 and earlier are lightweight and are left as they are.
