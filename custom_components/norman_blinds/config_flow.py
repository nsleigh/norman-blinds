"""Config flow for the Norman Blinds integration."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from aiohttp import ClientError
import asyncio

from .api import (
    NormanBlindsApiClient,
    NormanBlindsApiError,
    NormanBlindsAuthError,
    hub_id_from,
)
from .const import (
    ALLOWED_POSITIONS,
    CONF_DAILY_CHECK,
    CONF_FAVORITE_POSITION,
    CONF_TILT_ROOMS,
    DEFAULT_FAVORITE_POSITION,
    DEFAULT_PASSWORD,
    DOMAIN,
)
from .devices import room_id, tilt_room_ids, window_room_id

DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): str,
    }
)


class NormanBlindsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Norman Blinds."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""

        return NormanBlindsOptionsFlow()

    async def _async_validate(self, host: str, password: str) -> tuple[str | None, str | None]:
        """Log in and fetch state.

        Return (error key or None, the hub's hubId or None if it reports none).
        """

        client = NormanBlindsApiClient(async_get_clientsession(self.hass), host, password)
        try:
            await client.async_get_combined_state()
        except NormanBlindsAuthError:
            return "invalid_auth", None
        except (NormanBlindsApiError, ClientError, asyncio.TimeoutError):
            return "cannot_connect", None
        except Exception:  # pylint: disable=broad-except
            return "unknown", None
        return None, hub_id_from(client.gateway_info)

    @staticmethod
    def _is_legacy(entry: ConfigEntry) -> bool:
        """Return True for an entry still keyed by host rather than hubId."""

        return entry.unique_id is None or entry.unique_id == entry.data.get(CONF_HOST)

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Handle the initial step."""

        errors: dict[str, str] = {}

        if user_input is not None:
            # Entries made before v0.3.14 are keyed by host.
            self._async_abort_entries_match({CONF_HOST: user_input[CONF_HOST]})
            error, hub_id = await self._async_validate(
                user_input[CONF_HOST], user_input.get(CONF_PASSWORD, DEFAULT_PASSWORD)
            )
            if error:
                errors["base"] = error
            else:
                # Key the entry by the hub itself, so a new address is still the
                # same hub. Fall back to the host for a hub that reports no hubId.
                await self.async_set_unique_id(hub_id or user_input[CONF_HOST])
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=user_input[CONF_HOST],
                    data=user_input,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauth after the hub rejected the login."""

        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again and check it against the hub."""

        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            error, hub_id = await self._async_validate(
                entry.data[CONF_HOST], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            else:
                if hub_id is not None and not self._is_legacy(entry):
                    await self.async_set_unique_id(hub_id)
                    self._abort_if_unique_id_mismatch(reason="wrong_hub")
                return self.async_update_reload_and_abort(entry, data_updates=user_input)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_PASSWORD,
                        default=entry.data.get(CONF_PASSWORD, DEFAULT_PASSWORD),
                    ): str
                }
            ),
            description_placeholders={"host": entry.data[CONF_HOST]},
            errors=errors,
        )


    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the hub's address or password; it must still be the same hub."""

        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            error, hub_id = await self._async_validate(
                user_input[CONF_HOST], user_input[CONF_PASSWORD]
            )
            if error:
                errors["base"] = error
            elif self._is_legacy(entry):
                # Keyed by host so far: adopt the hubId, unless another entry
                # already has this hub.
                if hub_id is not None:
                    await self.async_set_unique_id(hub_id)
                    self._abort_if_unique_id_configured()
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=hub_id if hub_id is not None else user_input[CONF_HOST],
                    title=user_input[CONF_HOST],
                    data_updates=user_input,
                )
            else:
                await self.async_set_unique_id(hub_id)
                self._abort_if_unique_id_mismatch(reason="wrong_hub")
                return self.async_update_reload_and_abort(
                    entry, title=user_input[CONF_HOST], data_updates=user_input
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                DATA_SCHEMA,
                user_input
                or {
                    CONF_HOST: entry.data[CONF_HOST],
                    CONF_PASSWORD: entry.data.get(CONF_PASSWORD, DEFAULT_PASSWORD),
                },
            ),
            errors=errors,
        )


class NormanBlindsOptionsFlow(OptionsFlow):
    """Options: the Favorite position and which rooms have tilt shutters."""

    def _known_rooms(self) -> list[dict[str, Any]]:
        """Return the rooms from the last poll (empty if the entry isn't loaded)."""

        data = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        if not data or not data["coordinator"].data:
            return []
        state = data["coordinator"].data
        rooms = [room for room in state.get("rooms") or [] if room_id(room) is not None]
        if rooms:
            return rooms
        # No getRoomInfo: derive the rooms from the blinds, as the buttons do.
        seen: dict[Any, dict[str, Any]] = {}
        for item in state.get("windows", []):
            rid = window_room_id(item.get("window") or {})
            if rid is not None and rid not in seen:
                seen[rid] = {"Id": rid, "Name": item.get("suggested_area")}
        return list(seen.values())

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the favourite position and the tilt rooms."""

        options = self.config_entry.options
        rooms = self._known_rooms()

        if user_input is not None:
            data: dict[str, Any] = {
                CONF_FAVORITE_POSITION: int(user_input[CONF_FAVORITE_POSITION]),
                CONF_DAILY_CHECK: bool(user_input.get(CONF_DAILY_CHECK, False)),
            }
            if rooms:
                data[CONF_TILT_ROOMS] = sorted(user_input.get(CONF_TILT_ROOMS, []))
            elif CONF_TILT_ROOMS in options:
                data[CONF_TILT_ROOMS] = options[CONF_TILT_ROOMS]
            return self.async_create_entry(data=data)

        current = options.get(CONF_FAVORITE_POSITION, DEFAULT_FAVORITE_POSITION)
        # Offer the hub's supported positions, labelled in HA's % open.
        positions = [
            SelectOptionDict(value=str(pos), label=f"{100 - pos}% open")
            for pos in sorted(ALLOWED_POSITIONS, reverse=True)
        ]
        schema: dict[Any, Any] = {
            vol.Required(CONF_FAVORITE_POSITION, default=str(current)): SelectSelector(
                SelectSelectorConfig(options=positions, mode=SelectSelectorMode.DROPDOWN)
            ),
            vol.Required(
                CONF_DAILY_CHECK, default=bool(options.get(CONF_DAILY_CHECK, False))
            ): BooleanSelector(),
        }
        if rooms:
            # Only offer rooms the hub reports; the hub may return the same
            # room more than once, so key by id.
            room_options = {
                str(room_id(room)): SelectOptionDict(
                    value=str(room_id(room)),
                    label=room.get("Name") or room.get("name") or f"Room {room_id(room)}",
                )
                for room in rooms
            }
            chosen = tilt_room_ids(options, rooms) & room_options.keys()
            schema[vol.Optional(CONF_TILT_ROOMS, default=sorted(chosen))] = SelectSelector(
                SelectSelectorConfig(
                    options=list(room_options.values()),
                    multiple=True,
                    mode=SelectSelectorMode.LIST,
                )
            )
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))
