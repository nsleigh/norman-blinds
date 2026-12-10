"""Tests for the config, reauth and options flows."""
from __future__ import annotations

from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.norman_blinds.api import NormanBlindsApiError, NormanBlindsAuthError
from custom_components.norman_blinds.const import (
    CONF_DAILY_CHECK,
    CONF_FAVORITE_POSITION,
    CONF_TILT_ROOMS,
    CONF_HOST,
    CONF_PASSWORD,
    DEFAULT_PASSWORD,
    DOMAIN,
)

from .conftest import GATEWAY_INFO, HOST, HUB_ID, PASSWORD, combined_state

VALIDATE = "custom_components.norman_blinds.config_flow.NormanBlindsApiClient.async_get_combined_state"
GATEWAY = "custom_components.norman_blinds.config_flow.NormanBlindsApiClient.gateway_info"
NEW_HOST = "192.168.1.77"


@pytest.fixture(autouse=True)
def hub_reports():
    """The hub that answers validation; tests can change which hub it is."""

    with patch(GATEWAY, new_callable=PropertyMock) as gateway:
        gateway.return_value = GATEWAY_INFO
        yield gateway


@pytest.fixture(autouse=True)
def no_setup():
    """Don't set the integration up when a flow creates or reloads an entry."""

    with (
        patch("custom_components.norman_blinds.async_setup_entry", return_value=True),
        patch("custom_components.norman_blinds.async_unload_entry", return_value=True),
    ):
        yield


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: DEFAULT_PASSWORD}
        )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == HOST
    assert result["data"] == {CONF_HOST: HOST, CONF_PASSWORD: DEFAULT_PASSWORD}
    # Keyed by the hub, not its address.
    assert result["result"].unique_id == HUB_ID


async def test_user_flow_falls_back_to_host_without_hub_id(
    hass: HomeAssistant, hub_reports: PropertyMock
) -> None:
    hub_reports.return_value = {}
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: DEFAULT_PASSWORD}
        )

    assert result["result"].unique_id == HOST


async def test_user_flow_aborts_for_legacy_entry_with_same_host(
    hass: HomeAssistant, legacy_entry: MockConfigEntry
) -> None:
    legacy_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: DEFAULT_PASSWORD}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (NormanBlindsAuthError(), "invalid_auth"),
        (NormanBlindsApiError(), "cannot_connect"),
        (ClientError(), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (ValueError(), "unknown"),
    ],
)
async def test_user_flow_errors(hass: HomeAssistant, error: Exception, key: str) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(VALIDATE, AsyncMock(side_effect=error)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "x"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}

    # The form can be submitted again once the problem is fixed.
    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "x"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_aborts_for_configured_host(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: DEFAULT_PASSWORD}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_password(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    with patch(VALIDATE, AsyncMock(side_effect=NormanBlindsAuthError())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "wrong"}
        )
    assert result["errors"] == {"base": "invalid_auth"}

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new-password"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data == {CONF_HOST: HOST, CONF_PASSWORD: "new-password"}


async def test_options_flow_sets_favorite_position(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_FAVORITE_POSITION: "50"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {CONF_FAVORITE_POSITION: 50, CONF_DAILY_CHECK: False}


async def test_options_flow_keeps_tilt_rooms_when_not_loaded(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={CONF_FAVORITE_POSITION: 65, CONF_TILT_ROOMS: ["1"]}
    )

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    # No rooms known, so the room list isn't offered...
    assert all(marker != CONF_TILT_ROOMS for marker in result["data_schema"].schema)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_FAVORITE_POSITION: "50"}
    )
    # ...and the saved choice is kept.
    assert config_entry.options == {
        CONF_FAVORITE_POSITION: 50,
        CONF_DAILY_CHECK: False,
        CONF_TILT_ROOMS: ["1"],
    }


async def test_options_flow_turns_on_daily_check(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_FAVORITE_POSITION: "65", CONF_DAILY_CHECK: True}
    )
    assert config_entry.options[CONF_DAILY_CHECK] is True


async def test_reauth_refuses_a_different_hub(
    hass: HomeAssistant, config_entry: MockConfigEntry, hub_reports: PropertyMock
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    hub_reports.return_value = {**GATEWAY_INFO, "hubId": "OTHER_HUB"}

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_PASSWORD: "new-password"}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_hub"
    assert config_entry.data[CONF_PASSWORD] == PASSWORD


async def test_reconfigure_changes_host(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: NEW_HOST, CONF_PASSWORD: PASSWORD}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_HOST] == NEW_HOST
    assert config_entry.title == NEW_HOST
    assert config_entry.unique_id == HUB_ID


async def test_reconfigure_refuses_a_different_hub(
    hass: HomeAssistant, config_entry: MockConfigEntry, hub_reports: PropertyMock
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    hub_reports.return_value = {**GATEWAY_INFO, "hubId": "OTHER_HUB"}

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: NEW_HOST, CONF_PASSWORD: PASSWORD}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_hub"
    assert config_entry.data[CONF_HOST] == HOST


async def test_reconfigure_shows_connection_errors(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)

    with patch(VALIDATE, AsyncMock(side_effect=TimeoutError())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: NEW_HOST, CONF_PASSWORD: PASSWORD}
        )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_reconfigure_rekeys_a_legacy_entry(
    hass: HomeAssistant, legacy_entry: MockConfigEntry
) -> None:
    legacy_entry.add_to_hass(hass)
    result = await legacy_entry.start_reconfigure_flow(hass)

    with patch(VALIDATE, AsyncMock(return_value=combined_state())):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: NEW_HOST, CONF_PASSWORD: PASSWORD}
        )

    assert result["reason"] == "reconfigure_successful"
    assert legacy_entry.unique_id == HUB_ID
    assert legacy_entry.data[CONF_HOST] == NEW_HOST
