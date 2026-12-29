"""Config flow for the Norman Blinds integration."""
from __future__ import annotations

from collections.abc import Mapping
from ipaddress import ip_address
from typing import Any

import voluptuous as vol

from homeassistant import config_entries, data_entry_flow
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from aiohttp import ClientError
import asyncio

from .api import (
    NormanBlindsApiClient,
    NormanBlindsApiError,
    NormanBlindsAuthError,
    async_create_hub_session,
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

# Masks the password as it's typed.
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PASSWORD, default=DEFAULT_PASSWORD): PASSWORD_SELECTOR,
    }
)


def _bare_host(host: str) -> str:
    """Return a saved host without any scheme, port, path or trailing dot, in lower case."""

    return host.split("://")[-1].split("/")[0].split(":")[0].rstrip(".").lower()


def _is_ip(host: str) -> bool:
    """Return True if a saved host is an IP address rather than a name."""

    try:
        ip_address(_bare_host(host))
    except ValueError:
        return False
    return True


class NormanBlindsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Norman Blinds."""

    VERSION = 1

    def __init__(self) -> None:
        """Start a flow."""

        # Set by zeroconf discovery: the hub's address and name, and the
        # factory password if the hub accepted it (None if it didn't).
        self._discovered_host: str | None = None
        self._discovered_name: str | None = None
        self._discovered_password: str | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Return the options flow."""

        return NormanBlindsOptionsFlow()

    async def _async_validate(self, host: str, password: str) -> tuple[str | None, str | None]:
        """Log in and fetch state.

        Return (error key or None, the hub's hubId or None if it reports none).
        """

        session = async_create_hub_session(self.hass, auto_cleanup=False)
        client = NormanBlindsApiClient(session, host, password)
        try:
            await client.async_get_combined_state()
        except NormanBlindsAuthError:
            return "invalid_auth", None
        except (NormanBlindsApiError, ClientError, asyncio.TimeoutError):
            return "cannot_connect", None
        except Exception:  # pylint: disable=broad-except
            return "unknown", None
        finally:
            session.detach()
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

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Handle a hub found by its mDNS announcement (NORMANHUB_xxxxxx)."""

        host = discovery_info.host
        name = discovery_info.name.split(".", 1)[0]
        if ":" in host:
            # The hub's API is reached over IPv4.
            return self.async_abort(reason="not_ipv4_address")
        # Already set up at this address: nothing to do, and no login needed.
        self._async_abort_entries_match({CONF_HOST: host})
        # Or set up by the name it announces, which follows the hub by itself.
        announced = _bare_host(discovery_info.hostname)
        for entry in self._async_current_entries(include_ignore=False):
            if _bare_host(entry.data.get(CONF_HOST, "")) == announced:
                return self.async_abort(reason="already_configured")

        # Find out which hub this is. Only the factory password is tried: any
        # device can announce this name, so it must never be sent a saved one.
        # If it's rejected, the confirm step asks for the password.
        error, hub_id = await self._async_validate(host, DEFAULT_PASSWORD)
        if error is None:
            await self.async_set_unique_id(hub_id or host)
            self._async_update_moved_hub(host)
            self._discovered_password = DEFAULT_PASSWORD
        elif error != "invalid_auth":
            return self.async_abort(reason=error)

        self._discovered_host = host
        self._discovered_name = name
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_zeroconf_confirm()

    @callback
    def _async_update_moved_hub(self, host: str, typed_password: str | None = None) -> None:
        """If the discovered hub is already set up, follow it to its new address.

        Aborts the flow when the hub is known (or ignored). A device can claim
        any hubId, so an entry with a changed password only moves when the user
        typed the password for this address; otherwise its saved password would
        be sent there. An entry set up by name keeps the name, unless the user
        typed the password here.
        """

        for entry in self._async_current_entries(include_ignore=True):
            if entry.unique_id != self.unique_id:
                continue
            password = typed_password or entry.data.get(CONF_PASSWORD, DEFAULT_PASSWORD)
            if (
                entry.source != config_entries.SOURCE_IGNORE
                and entry.data.get(CONF_HOST) != host
                and (
                    typed_password is not None
                    or (password == DEFAULT_PASSWORD and _is_ip(entry.data.get(CONF_HOST, "")))
                )
            ):
                old_host = entry.data.get(CONF_HOST)
                self.hass.config_entries.async_update_entry(
                    entry,
                    # The title is the address unless the user renamed it.
                    title=host if entry.title == old_host else entry.title,
                    data={**entry.data, CONF_HOST: host, CONF_PASSWORD: password},
                )
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            raise data_entry_flow.AbortFlow("already_configured")

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm adding a discovered hub, asking for its password if needed."""

        assert self._discovered_host is not None
        host = self._discovered_host
        errors: dict[str, str] = {}

        if user_input is not None:
            password = self._discovered_password or user_input[CONF_PASSWORD]
            error, hub_id = await self._async_validate(host, password)
            if error:
                errors["base"] = error
            else:
                await self.async_set_unique_id(hub_id or host, raise_on_progress=False)
                self._async_update_moved_hub(
                    host, password if self._discovered_password is None else None
                )
                return self.async_create_entry(
                    title=host, data={CONF_HOST: host, CONF_PASSWORD: password}
                )

        schema = (
            vol.Schema({})
            if self._discovered_password is not None
            else vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR})
        )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=schema,
            description_placeholders={"name": self._discovered_name or host, "host": host},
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
                    ): PASSWORD_SELECTOR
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


class NormanBlindsOptionsFlow(OptionsFlowWithReload):
    """Options: the Favorite position and which rooms have tilt shutters.

    Changed options reload the entry, so don't also add an update listener to it.
    """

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
