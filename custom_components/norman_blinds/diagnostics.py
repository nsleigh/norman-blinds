"""Diagnostics for the Norman Blinds integration.

The download holds the hub's own room and window payloads, so a bug report
shows the field shapes this hub and firmware use. Anything that names the
user's home or identifies the hub is redacted.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .const import DOMAIN

TO_REDACT = {
    CONF_HOST,
    CONF_PASSWORD,
    "hubId",
    "hubName",
    "Name",
    "name",
    "roomName",
    "room_name",
    "suggested_area",
    "groupname",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""

    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    diagnostics: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
            # Whether the entry is keyed by hubId (v0.3.14 on) or still by host.
            "keyed_by_host": entry.unique_id in (None, entry.data.get(CONF_HOST)),
        },
    }
    if not data:
        diagnostics["loaded"] = False
        return diagnostics

    coordinator = data["coordinator"]
    api = data["api"]
    state = coordinator.data or {}
    diagnostics.update(
        {
            "loaded": True,
            "hub": async_redact_data(dict(api.gateway_info), TO_REDACT),
            "last_update_success": coordinator.last_update_success,
            "room_count": len(state.get("rooms") or []),
            "window_count": len(state.get("windows") or []),
            # Which group slot (Lid) moves each room; 9 is the remote's ALL.
            "room_lids": {
                str(room_id): api.room_lid(room_id)
                for room_id in sorted(
                    {
                        str(room.get("Id") or room.get("id") or room.get("roomId"))
                        for room in state.get("rooms") or []
                    }
                )
            },
            "responding": dict(coordinator.responding),
            "rooms": async_redact_data(state.get("rooms") or [], TO_REDACT),
            "windows": async_redact_data(
                [item.get("window") for item in state.get("windows") or []], TO_REDACT
            ),
        }
    )
    return diagnostics
