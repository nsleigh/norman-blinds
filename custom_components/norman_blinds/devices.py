"""Device registry helpers shared by the platforms."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_TILT_ROOMS, DOMAIN, TILT_ROOM_STYLES

HUB_IDENTIFIER = (DOMAIN, "hub")


def room_identifier(room_id: Any, room_name: str | None) -> tuple[str, str]:
    """Return the device identifier for a room."""

    return (DOMAIN, f"room_{room_id if room_id is not None else room_name}")


def window_device_info(
    identifiers: set[tuple[str, str]], name: str, hub_device_id: str | None
) -> DeviceInfo:
    """Return device info for a blind, linked to the hub."""

    return DeviceInfo(
        identifiers=identifiers,
        name=name,
        manufacturer="Norman",
        via_device_id=hub_device_id,
    )


def room_device_info(
    room_id: Any, room_name: str | None, hub_device_id: str | None
) -> DeviceInfo:
    """Return device info for a room, linked to the hub.

    Room covers and preset buttons live on their room's device rather than the
    hub's: Home Assistant puts the device name in front of every entity's name
    and entity id, so on the hub they'd read "<hub name> Study".

    No suggested_area: HA would create an area named after the room and put
    that in front of the entity ids too ("cover.study_study").
    """

    name = room_name or (f"Room {room_id}" if room_id is not None else "Room")
    return DeviceInfo(
        identifiers={room_identifier(room_id, room_name)},
        name=name,
        manufacturer="Norman",
        model="Room",
        via_device_id=hub_device_id,
    )


def window_room_id(window: dict[str, Any]) -> Any:
    """Return the room id a window payload points at (field names vary)."""

    return (
        window.get("roomId")
        or window.get("room_id")
        or window.get("room")
        or window.get("RId")
    )


def room_id(room: dict[str, Any]) -> Any:
    """Return a room payload's id (field names vary)."""

    return room.get("Id") or room.get("id") or room.get("roomId")


def tilt_room_ids(options: Mapping[str, Any], rooms: list[dict[str, Any]]) -> set[str]:
    """Return the ids (as strings) of the rooms whose covers expose tilt.

    The tilt_rooms option decides once it's set; until then, rooms whose
    getRoomInfo Style is a tilt style.
    """

    if (chosen := options.get(CONF_TILT_ROOMS)) is not None:
        return {str(value) for value in chosen}
    return {
        str(room_id(room))
        for room in rooms
        if room.get("Style") in TILT_ROOM_STYLES and room_id(room) is not None
    }
