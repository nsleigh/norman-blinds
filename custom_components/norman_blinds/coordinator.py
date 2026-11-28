"""Coordinator for Norman Blinds."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any, TypeVar

from aiohttp import ClientError

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    NormanBlindsApiClient,
    NormanBlindsApiError,
    NormanBlindsAuthError,
    NormanBlindsCommandError,
    NormanBlindsWrongHubError,
)
from .const import DOMAIN, DEFAULT_SCAN_INTERVAL, LOGGER, MAX_TOLERATED_UPDATE_FAILURES


_T = TypeVar("_T")


class NormanBlindsDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Manage fetching data from the Norman gateway."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, api: NormanBlindsApiClient
    ) -> None:
        self.api = api
        self._consecutive_failures = 0
        # Device registry id of the hub, set at setup; devices link to it.
        self.hub_device_id: str | None = None
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} coordinator",
            update_interval=DEFAULT_SCAN_INTERVAL,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from API endpoint."""

        try:
            data = await self.api.async_get_combined_state()
        except NormanBlindsAuthError as err:
            raise ConfigEntryAuthFailed from err
        except NormanBlindsWrongHubError as err:
            # Not a blip: don't serve cached data for a hub that isn't answering.
            raise UpdateFailed(
                f"{err}. If the hub's address changed, use Reconfigure."
            ) from err
        except Exception as err:  # pylint: disable=broad-except
            # The hub drops sessions and briefly 500s on login at scheduled times; ride
            # out a few short blips with the last known data rather than going unavailable.
            self._consecutive_failures += 1
            if self.data is not None and self._consecutive_failures <= MAX_TOLERATED_UPDATE_FAILURES:
                LOGGER.warning(
                    "Error fetching Norman hub data (failure %s/%s), keeping last known state: %s",
                    self._consecutive_failures,
                    MAX_TOLERATED_UPDATE_FAILURES,
                    err,
                )
                return self.data
            raise UpdateFailed(str(err)) from err

        self._consecutive_failures = 0
        data["gateway"] = self.api.gateway_info
        return data

    async def async_command(self, command: Awaitable[_T]) -> _T:
        """Run a hub command, turning failures into errors HA shows the user."""

        try:
            return await command
        except NormanBlindsCommandError as err:
            raise HomeAssistantError(str(err)) from err
        except (NormanBlindsApiError, ClientError, asyncio.TimeoutError) as err:
            raise HomeAssistantError(f"Couldn't send the command to the Norman hub: {err}") from err
