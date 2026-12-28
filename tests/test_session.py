"""Tests for the hub's own web session, against a local server that needs the login cookie."""
from __future__ import annotations

from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant.common import MockConfigEntry

from custom_components.norman_blinds import api as api_module
from custom_components.norman_blinds.const import (
    CONF_HOST,
    CONF_PASSWORD,
    DOMAIN,
    LOGIN_ENDPOINT,
    ROOM_INFO_ENDPOINT,
    WINDOW_INFO_ENDPOINT,
)

from .conftest import GATEWAY_INFO, HUB_ID, PASSWORD, ROOMS, WINDOWS


class FakeHub:
    """Issues a Session cookie at login and answers 401 without the latest one."""

    def __init__(self) -> None:
        self.logins = 0
        self.rejected = 0
        self.host = ""

    async def login(self, request: web.Request) -> web.Response:
        self.logins += 1
        response = web.json_response({"errorCode": 0, **GATEWAY_INFO})
        response.set_cookie("Session", str(self.logins))
        return response

    def data(self, body: dict) -> object:
        async def handler(request: web.Request) -> web.Response:
            if "Session" not in request.cookies:
                self.rejected += 1
                return web.Response(status=401)
            return web.json_response(body)

        return handler


@pytest.fixture
async def hub(socket_enabled: None) -> AsyncGenerator[FakeHub]:
    """A fake hub listening on an IP address."""

    fake = FakeHub()
    app = web.Application()
    app.router.add_post(LOGIN_ENDPOINT, fake.login)
    app.router.add_post(ROOM_INFO_ENDPOINT, fake.data({"rooms": ROOMS}))
    app.router.add_post(WINDOW_INFO_ENDPOINT, fake.data({"windows": WINDOWS}))
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    fake.host = f"127.0.0.1:{server.port}"
    yield fake
    await server.close()


async def test_entry_keeps_the_cookie_of_a_hub_at_an_ip(hass: HomeAssistant, hub: FakeHub) -> None:
    """The login cookie is sent back, stays out of the shared session, and goes on unload."""

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=HUB_ID, data={CONF_HOST: hub.host, CONF_PASSWORD: PASSWORD}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (hub.logins, hub.rejected) == (1, 0)
    session = hass.data[DOMAIN][entry.entry_id]["api"]._session
    shared = async_get_clientsession(hass)
    assert session is not shared
    assert [cookie.key for cookie in session.cookie_jar] == ["Session"]
    assert not list(shared.cookie_jar)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert session.closed
    assert not shared.closed


async def test_config_flow_check_uses_a_temporary_session(
    hass: HomeAssistant, hub: FakeHub
) -> None:
    """Checking the password uses its own session and releases it."""

    created = []
    create = api_module.async_create_hub_session

    def record(*args, **kwargs):
        created.append(create(*args, **kwargs))
        return created[-1]

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with (
        patch("custom_components.norman_blinds.config_flow.async_create_hub_session", record),
        patch("custom_components.norman_blinds.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: hub.host, CONF_PASSWORD: PASSWORD}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (hub.logins, hub.rejected) == (1, 0)
    assert len(created) == 1
    assert created[0].closed
    assert not list(async_get_clientsession(hass).cookie_jar)
