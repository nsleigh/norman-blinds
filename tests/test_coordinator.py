"""Tests for the polling coordinator's error handling."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.norman_blinds.api import (
    NormanBlindsApiError,
    NormanBlindsAuthError,
    NormanBlindsGatewayBusyError,
)
from custom_components.norman_blinds.const import MAX_TOLERATED_UPDATE_FAILURES
from custom_components.norman_blinds.coordinator import NormanBlindsDataUpdateCoordinator

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.norman_blinds.api import NormanBlindsWrongHubError
from custom_components.norman_blinds.const import DOMAIN

from .conftest import GATEWAY_INFO, HUB_ID, combined_state


def make_coordinator(hass: HomeAssistant) -> tuple[NormanBlindsDataUpdateCoordinator, MagicMock]:
    api = MagicMock()
    api.async_get_combined_state = AsyncMock(side_effect=lambda: combined_state())
    api.gateway_info = GATEWAY_INFO
    entry = MockConfigEntry(domain=DOMAIN, unique_id=HUB_ID, data={"host": "h"})
    entry.add_to_hass(hass)
    return NormanBlindsDataUpdateCoordinator(hass, entry, api), api


async def test_update_adds_gateway_info(hass: HomeAssistant) -> None:
    coordinator, _ = make_coordinator(hass)

    data = await coordinator._async_update_data()

    assert data["gateway"] == GATEWAY_INFO
    assert len(data["windows"]) == 3


async def test_auth_error_starts_reauth(hass: HomeAssistant) -> None:
    coordinator, api = make_coordinator(hass)
    api.async_get_combined_state.side_effect = NormanBlindsAuthError("bad password")

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


async def test_failure_without_cached_data_is_update_failed(hass: HomeAssistant) -> None:
    coordinator, api = make_coordinator(hass)
    api.async_get_combined_state.side_effect = NormanBlindsGatewayBusyError("busy")

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


@pytest.mark.parametrize(
    "error",
    [NormanBlindsGatewayBusyError("busy"), NormanBlindsApiError("boom"), TimeoutError()],
)
async def test_short_outage_keeps_last_data(hass: HomeAssistant, error: Exception) -> None:
    coordinator, api = make_coordinator(hass)
    coordinator.data = await coordinator._async_update_data()
    cached = coordinator.data
    api.async_get_combined_state.side_effect = error

    for _ in range(MAX_TOLERATED_UPDATE_FAILURES):
        assert await coordinator._async_update_data() is cached

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_success_resets_failure_count(hass: HomeAssistant) -> None:
    coordinator, api = make_coordinator(hass)
    coordinator.data = await coordinator._async_update_data()

    for _ in range(3):
        api.async_get_combined_state.side_effect = NormanBlindsGatewayBusyError("busy")
        for _ in range(MAX_TOLERATED_UPDATE_FAILURES):
            await coordinator._async_update_data()
        api.async_get_combined_state.side_effect = lambda: combined_state()
        coordinator.data = await coordinator._async_update_data()


async def test_wrong_hub_is_not_served_from_cache(hass: HomeAssistant) -> None:
    coordinator, api = make_coordinator(hass)
    coordinator.data = await coordinator._async_update_data()
    api.async_get_combined_state.side_effect = NormanBlindsWrongHubError("other hub")

    with pytest.raises(UpdateFailed, match="Reconfigure"):
        await coordinator._async_update_data()
