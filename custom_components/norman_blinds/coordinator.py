"""Coordinator for Norman Blinds."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any, TypeVar

from aiohttp import ClientError

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    NormanBlindsApiClient,
    NormanBlindsApiError,
    NormanBlindsAuthError,
    NormanBlindsCommandError,
    NormanBlindsNoAnswerError,
    NormanBlindsWrongHubError,
)
from .const import (
    CONF_HOST,
    DAILY_CHECK_SPACING,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    ISSUE_BLIND_NOT_RESPONDING,
    ISSUE_HUB_EMPTY,
    LOGGER,
    MAX_TOLERATED_UPDATE_FAILURES,
    README_LINKING_URL,
    README_NOT_REPORTING_URL,
)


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
        # Whether each blind answered its last status request ("search"), keyed
        # by str(window id). Missing means not checked yet. The Responding
        # sensors restore it after a restart.
        self.responding: dict[str, bool] = {}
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
        self._update_hub_empty_issue(data)
        self._prune_responding(data)
        return data

    def _update_hub_empty_issue(self, data: dict[str, Any]) -> None:
        """Raise a repair issue when a hub that had blinds suddenly reports none.

        That's what a factory reset (or a lost setup) looks like: every entity
        just goes unavailable, so say what to do.
        """

        if data.get("windows") or data.get("rooms"):
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_HUB_EMPTY)
            return
        had_blinds = bool(self.data and self.data.get("windows")) or any(
            identifier[0] == DOMAIN and identifier[1].startswith("window_")
            for device in dr.async_entries_for_config_entry(
                dr.async_get(self.hass), self.config_entry.entry_id
            )
            for identifier in device.identifiers
        )
        if had_blinds:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_HUB_EMPTY,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_HUB_EMPTY,
                translation_placeholders={"host": self.config_entry.data.get(CONF_HOST, "")},
                learn_more_url=README_LINKING_URL,
            )

    def _prune_responding(self, data: dict[str, Any]) -> None:
        """Forget blinds the hub no longer reports, and their repair issues."""

        present = {str(window_id) for window_id, _ in _windows(data)}
        for window_id in list(self.responding):
            if window_id not in present:
                del self.responding[window_id]
                ir.async_delete_issue(
                    self.hass, DOMAIN, f"{ISSUE_BLIND_NOT_RESPONDING}_{window_id}"
                )

    def window_name(self, window_id: Any) -> str:
        """Return a blind's display name ("<room> - <blind>"), as its entities use."""

        for item in (self.data or {}).get("windows", []):
            window = item.get("window") or {}
            if str(window.get("Id") or window.get("id")) == str(window_id):
                name = window.get("Name") or f"Blind {window_id}"
                room = item.get("suggested_area") or (item.get("room") or {}).get("Name")
                return f"{room} - {name}" if room else name
        return f"Blind {window_id}"

    def set_responding(self, window_id: Any, responding: bool) -> None:
        """Record whether a blind answered, and raise or clear its repair issue."""

        key = str(window_id)
        issue_id = f"{ISSUE_BLIND_NOT_RESPONDING}_{key}"
        self.responding[key] = responding
        if responding:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        else:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                # The fix flow (repairs.py) asks the blind again.
                is_fixable=True,
                data={"entry_id": self.config_entry.entry_id, "window_id": window_id},
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_BLIND_NOT_RESPONDING,
                translation_placeholders={"name": self.window_name(window_id)},
                learn_more_url=README_NOT_REPORTING_URL,
            )
        self.async_update_listeners()

    async def async_check_window(self, window_id: Any) -> dict[str, Any]:
        """Ask one blind for its status and record whether it answered.

        Only the hub's "search timeout" counts as not responding; a busy or
        unreachable hub says nothing about the blind and is just raised.
        """

        try:
            reply = await self.api.async_search_window(window_id)
        except NormanBlindsNoAnswerError:
            self.set_responding(window_id, False)
            raise
        self.set_responding(window_id, True)
        return reply

    async def async_daily_check(self) -> None:
        """Check every blind in turn, then poll to pick up the new readings."""

        if not self.last_update_success or not self.data:
            LOGGER.debug("Skipping the daily blind check: the hub isn't answering")
            return
        window_ids = [window_id for window_id, _ in _windows(self.data)]
        for index, window_id in enumerate(window_ids):
            if index:
                await asyncio.sleep(DAILY_CHECK_SPACING)
            try:
                await self.async_check_window(window_id)
            except NormanBlindsNoAnswerError:
                LOGGER.warning("%s didn't answer the hub", self.window_name(window_id))
            except (NormanBlindsApiError, ClientError, asyncio.TimeoutError) as err:
                LOGGER.debug("Couldn't check %s: %s", self.window_name(window_id), err)
        await self.async_request_refresh()

    async def async_command(self, command: Awaitable[_T]) -> _T:
        """Run a hub command, turning failures into errors HA shows the user."""

        try:
            return await command
        except NormanBlindsCommandError as err:
            raise HomeAssistantError(str(err)) from err
        except (NormanBlindsApiError, ClientError, asyncio.TimeoutError) as err:
            raise HomeAssistantError(f"Couldn't send the command to the Norman hub: {err}") from err


def _windows(data: dict[str, Any]) -> list[tuple[Any, dict[str, Any]]]:
    """Return (window id, window) for every blind in the combined state."""

    result = []
    for item in data.get("windows", []):
        window = item.get("window") or {}
        window_id = window.get("Id") or window.get("id")
        if window_id is not None:
            result.append((window_id, window))
    return result
