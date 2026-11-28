"""Tests for the config, reauth and options flows."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.norman_blinds.api import NormanBlindsApiError, NormanBlindsAuthError
from custom_components.norman_blinds.const import (
    CONF_FAVORITE_POSITION,
    CONF_HOST,
    CONF_PASSWORD,
    DEFAULT_PASSWORD,
    DOMAIN,
)

from .conftest import HOST, combined_state

VALIDATE = "custom_components.norman_blinds.config_flow.NormanBlindsApiClient.async_get_combined_state"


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
    assert result["result"].unique_id == HOST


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
    assert config_entry.options == {CONF_FAVORITE_POSITION: 50}
