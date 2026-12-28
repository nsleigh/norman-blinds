"""The Norman Blinds integration."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_track_time_change

from .api import NormanBlindsApiClient, async_create_hub_session, hub_id_from
from .const import (
    CONF_DAILY_CHECK,
    CONF_HOST,
    CONF_PASSWORD,
    DAILY_CHECK_TIME,
    DEFAULT_PASSWORD,
    DOMAIN,
)
from .coordinator import NormanBlindsDataUpdateCoordinator
from .devices import HUB_IDENTIFIER, room_id, room_identifier, window_room_id

PLATFORMS: list[Platform] = [
    Platform.COVER,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Norman Blinds from a config entry."""

    hass.data.setdefault(DOMAIN, {})

    # Closed by Home Assistant when the entry unloads.
    session = async_create_hub_session(hass)
    api = NormanBlindsApiClient(
        session,
        entry.data[CONF_HOST],
        entry.data.get(CONF_PASSWORD, DEFAULT_PASSWORD),
    )

    if not is_legacy_entry(entry):
        api.expected_hub_id = entry.unique_id

    coordinator = NormanBlindsDataUpdateCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()

    # Entries made before v0.3.14 are keyed by host. Re-key them by the hub's
    # stable hubId so an address change can be handled by Reconfigure.
    reported = hub_id_from(api.gateway_info)
    if is_legacy_entry(entry) and reported is not None:
        if hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, reported) is None:
            hass.config_entries.async_update_entry(entry, unique_id=reported)
            api.expected_hub_id = reported

    # No entity lives on the hub device, but room and blind devices link to it
    # (via_device_id), so register it here.
    gateway = coordinator.data.get("gateway") or {}
    hub = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={HUB_IDENTIFIER},
        name=gateway.get("hubName") or "Norman Gateway",
        manufacturer="Norman",
        sw_version=gateway.get("swVer"),
    )
    coordinator.hub_device_id = hub.id

    hass.data[DOMAIN][entry.entry_id] = {
        "api": api,
        "coordinator": coordinator,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _async_daily_check(_now: object) -> None:
        # Read the option each time, so turning it on or off needs no reload.
        if entry.options.get(CONF_DAILY_CHECK, False):
            await coordinator.async_daily_check()

    hour, minute = DAILY_CHECK_TIME
    entry.async_on_unload(
        async_track_time_change(hass, _async_daily_check, hour=hour, minute=minute, second=0)
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        data = hass.data[DOMAIN].pop(entry.entry_id, None)
        if data is not None:
            data["api"].async_cancel_pending()
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a device the gateway no longer reports.

    Windows/rooms the hub last reported are still "live" and must not be
    removable through the UI; anything else (e.g. a blind that has been
    physically taken off the gateway) is safe to drop from the registry.
    """

    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if data is None:
        return True

    coordinator: NormanBlindsDataUpdateCoordinator = data["coordinator"]
    known_ids = {HUB_IDENTIFIER}
    for room in coordinator.data.get("rooms") or []:
        known_ids.add(room_identifier(room_id(room), None))
    for item in coordinator.data.get("windows", []):
        window = item.get("window") or {}
        window_id = window.get("Id") or window.get("id")
        if window_id is not None:
            known_ids.add((DOMAIN, f"window_{window_id}"))
        # Buttons build rooms from windows when getRoomInfo lists none.
        if (rid := window_room_id(window)) is not None:
            known_ids.add(room_identifier(rid, None))

    return device_entry.identifiers.isdisjoint(known_ids)


def is_legacy_entry(entry: ConfigEntry) -> bool:
    """Return True for an entry still keyed by host rather than hubId."""

    return entry.unique_id is None or entry.unique_id == entry.data.get(CONF_HOST)
