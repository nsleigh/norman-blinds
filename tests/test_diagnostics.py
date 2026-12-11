"""Tests for the diagnostics download."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.norman_blinds.diagnostics import async_get_config_entry_diagnostics

from .conftest import HOST, HUB_ID, PASSWORD


async def test_diagnostics_redact_names_and_identity(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(result)

    assert result["loaded"] is True
    assert result["room_count"] == 2
    assert result["window_count"] == 3
    assert result["entry"]["data"] == {"host": REDACTED, "password": REDACTED}
    assert result["entry"]["keyed_by_host"] is False
    assert result["hub"]["hubId"] == REDACTED
    assert result["hub"]["swVer"] == "1.2.3"
    # Payload shapes are kept, names are not.
    assert result["windows"][0]["position"] == 37
    assert result["windows"][0]["Name"] == REDACTED
    assert result["rooms"][0]["Style"] == 13
    assert result["rooms"][0]["groupname"] == REDACTED
    for secret in (HOST, HUB_ID, "Study", "Living Room", "Bay", "NORMANHUB_ABCDEF"):
        assert secret not in text
    assert PASSWORD not in text


async def test_diagnostics_when_not_loaded(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await async_get_config_entry_diagnostics(hass, config_entry)
    assert result["loaded"] is False
    assert result["entry"]["data"]["host"] == REDACTED
