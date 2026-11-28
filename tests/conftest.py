"""Shared fixtures for the Norman Blinds tests."""
from __future__ import annotations

import copy
from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.norman_blinds.const import CONF_HOST, CONF_PASSWORD, DOMAIN

HOST = "192.168.1.50"
PASSWORD = "123456789"

STUDY_ID = 17488
LIVING_ID = 6385

# Shapes taken from API.md (getRoomInfo / getWindowInfo).
ROOMS: list[dict[str, Any]] = [
    {"groupname": ["Left", "Middle", "Right", "All", "group5"], "Id": STUDY_ID, "Name": "Study"},
    {"groupname": ["Left", "Middle", "Right", "All", "group5"], "Id": LIVING_ID, "Name": "Living Room"},
]

WINDOWS: list[dict[str, Any]] = [
    {
        "Id": 15566,
        "Name": "Id 3cce",
        "RId": STUDY_ID,
        "roomId": STUDY_ID,
        "battery": "100",
        "position": 37,
        "model": 1,
        "Rssi": 65,
        "temp": 21,
        "ver": "0.6.8",
        "solar": 65535,
        "usb": 0,
    },
    {
        "Id": 15567,
        "Name": "Id 3ccf",
        "RId": STUDY_ID,
        "roomId": STUDY_ID,
        "battery": "90",
        "position": 100,
        "model": 1,
        "temp": 20,
        "ver": "0.6.8",
        "solar": 120,
        "usb": 0,
    },
    {
        "Id": 20001,
        "Name": "Bay",
        "RId": LIVING_ID,
        "roomId": LIVING_ID,
        "battery": "80",
        "position": 0,
        "model": 1,
        "temp": 19,
        "ver": "0.6.8",
        "solar": 50,
        "usb": 0,
    },
]

HUB_ID = "MBAHUB_FAE224"
GATEWAY_INFO = {"hubName": "NORMANHUB_ABCDEF", "hubId": HUB_ID, "swVer": "1.2.3"}


def combined_state(
    rooms: list[dict[str, Any]] | None = None, windows: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Build what NormanBlindsApiClient.async_get_combined_state returns."""

    rooms = copy.deepcopy(ROOMS if rooms is None else rooms)
    windows = copy.deepcopy(WINDOWS if windows is None else windows)
    index = {room["Id"]: room for room in rooms}
    combined = []
    for window in windows:
        room = index.get(window.get("RId"))
        name = room["Name"] if room else None
        combined.append(
            {"window": window, "room": room, "room_name": name, "suggested_area": name}
        )
    return {"rooms": rooms, "windows": combined}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let HA load custom_components/norman_blinds in every test."""


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """A config entry for one hub, keyed by its hubId (v0.3.14 on)."""

    return MockConfigEntry(
        domain=DOMAIN,
        title=HOST,
        unique_id=HUB_ID,
        data={CONF_HOST: HOST, CONF_PASSWORD: PASSWORD},
    )


@pytest.fixture
def legacy_entry() -> MockConfigEntry:
    """A config entry made before v0.3.14, keyed by host."""

    return MockConfigEntry(
        domain=DOMAIN,
        title=HOST,
        unique_id=HOST,
        data={CONF_HOST: HOST, CONF_PASSWORD: PASSWORD},
    )


@pytest.fixture
def mock_api() -> Generator[MagicMock]:
    """Patch the API client's hub calls; the integration's own logic still runs."""

    base = "custom_components.norman_blinds.api.NormanBlindsApiClient"
    with (
        patch(f"{base}.async_get_combined_state", new_callable=AsyncMock) as get_state,
        patch(f"{base}.async_set_window_position", new_callable=AsyncMock) as set_window,
        patch(f"{base}.async_set_room_position", new_callable=AsyncMock) as set_room,
        patch(f"{base}.async_set_room_preset", new_callable=AsyncMock) as set_preset,
        patch(f"{base}.async_room_favorite", new_callable=AsyncMock) as favorite,
        patch(f"{base}.gateway_info", GATEWAY_INFO),
        # Commands schedule a refresh a few seconds later; don't wait in tests.
        patch("custom_components.norman_blinds.cover.DEFAULT_REFRESH_DELAY", 0),
        patch("custom_components.norman_blinds.button.DEFAULT_REFRESH_DELAY", 0),
        patch("custom_components.norman_blinds.button.FAVORITE_RECORD_DELAY", 0),
    ):
        get_state.side_effect = lambda: combined_state()
        api = MagicMock()
        api.async_get_combined_state = get_state
        api.async_set_window_position = set_window
        api.async_set_room_position = set_room
        api.async_set_room_preset = set_preset
        api.async_room_favorite = favorite
        yield api
