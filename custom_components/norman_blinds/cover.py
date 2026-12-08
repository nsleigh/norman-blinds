"""Cover platform for Norman Blinds."""
from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.components.cover import CoverDeviceClass, CoverEntity, CoverEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ALLOWED_POSITIONS,
    CLOSE_AT_0_STYLES,
    DEFAULT_REFRESH_DELAY,
    DOMAIN,
    LOGGER,
    OPEN_POSITION,
)
from .coordinator import NormanBlindsDataUpdateCoordinator
from .devices import room_device_info, tilt_room_ids, window_device_info, window_room_id


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Norman Blinds cover entities from config entry."""

    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: NormanBlindsDataUpdateCoordinator = data["coordinator"]

    entities: list[CoverEntity] = []

    def _build_entities() -> list[CoverEntity]:
        local_entities: list[CoverEntity] = []
        for room in coordinator.data.get("rooms", []):
            local_entities.append(NormanBlindsRoomCover(coordinator, room))
        for item in coordinator.data.get("windows", []):
            window = item.get("window") or {}
            room = item.get("room") or {}
            suggested_area = item.get("suggested_area") or room.get("Name")

            entity = NormanBlindsCover(coordinator, window, room, suggested_area)
            local_entities.append(entity)
        return local_entities

    # Initial batch from current data.
    entities.extend(_build_entities())
    async_add_entities(entities)

    seen_ids: set[str] = {entity.unique_id for entity in entities if entity.unique_id}

    async def _async_add_new_entities() -> None:
        new_entities = _build_entities()
        to_add = [
            entity
            for entity in new_entities
            if entity.unique_id and entity.unique_id not in seen_ids
        ]
        if not to_add:
            return

        seen_ids.update(entity.unique_id for entity in to_add if entity.unique_id)
        async_add_entities(to_add)

    def _handle_coordinator_update() -> None:
        coordinator.hass.async_create_task(_async_add_new_entities())

    coordinator.async_add_listener(_handle_coordinator_update)

    async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
        # The tilt rooms option may have changed: re-apply it to every cover
        # from the data already polled, without a reload.
        coordinator.async_update_listeners()

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))


POSITION_FEATURES = (
    CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.SET_POSITION
)
# Tilt covers keep open/close (to the open louvre angle and the preferred
# closed end) so open_cover, close_cover and voice commands still work.
TILT_FEATURES = (
    CoverEntityFeature.OPEN
    | CoverEntityFeature.CLOSE
    | CoverEntityFeature.OPEN_TILT
    | CoverEntityFeature.CLOSE_TILT
    | CoverEntityFeature.SET_TILT_POSITION
)
# HA tilt (0-100) is 100 minus the hub position, like HA position. The louvres
# are open at OPEN_POSITION and closed at both ends.
TILT_OPEN = 100 - OPEN_POSITION
TILT_CLOSED = [0, 100]


def _room_id(room: dict[str, Any]) -> int | str | None:
    return room.get("Id") or room.get("id") or room.get("roomId")


def _room_style(room: dict[str, Any] | None) -> int | None:
    style = (room or {}).get("Style")
    return style if isinstance(style, int) else None


class _NormanCoverBase(CoordinatorEntity[NormanBlindsDataUpdateCoordinator], CoverEntity):
    """Shared state and commands for blind and room covers.

    Covers in tilt rooms (the tilt_rooms option, see tilt_room_ids) expose tilt
    instead of position; every other room is linear and exposes position.
    """

    _attr_should_poll = False
    _attr_device_class = CoverDeviceClass.SHUTTER
    _attr_has_entity_name = False
    _attr_available = False
    _attr_is_closed: bool | None = None
    _attr_current_cover_position: int | None = None
    _attr_current_cover_tilt_position: int | None = None
    _style: int | None = None
    _is_tilt = False

    def _set_mode(self, room_id: Any, room: dict[str, Any] | None) -> None:
        """Choose position or tilt for the cover's room."""

        if room is not None:
            self._style = _room_style(room)
        tilt_rooms = tilt_room_ids(
            self.coordinator.config_entry.options,
            self.coordinator.data.get("rooms") or [],
        )
        self._is_tilt = room_id is not None and str(room_id) in tilt_rooms
        if self._is_tilt:
            self._attr_supported_features = TILT_FEATURES
            self._attr_open_tilt_position = TILT_OPEN
            self._attr_closed_tilt_positions = TILT_CLOSED
        else:
            self._attr_supported_features = POSITION_FEATURES
            self._attr_open_tilt_position = None
            self._attr_closed_tilt_positions = None

    def _set_open_percent(self, open_percent: int | None, closed: bool | None = None) -> None:
        """Show an HA 0-100 value as position or tilt, depending on the style.

        closed overrides the closed state worked out from the value.
        """

        if open_percent is not None:
            open_percent = max(0, min(100, open_percent))
        if self._is_tilt:
            self._attr_current_cover_position = None
            self._attr_current_cover_tilt_position = open_percent
            if closed is None and open_percent is not None:
                closed = open_percent in TILT_CLOSED
        else:
            self._attr_current_cover_tilt_position = None
            self._attr_current_cover_position = open_percent
            if closed is None and open_percent is not None:
                closed = open_percent == 0
        self._attr_is_closed = closed

    @property
    def available(self) -> bool:
        """Combine coordinator availability with local flag."""

        return bool(self._attr_available) and bool(self.coordinator.last_update_success)

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Set cover position (0-100 open) to the closest supported hub value."""

        position = kwargs.get("position")
        if position is None:
            return
        await self._send_position_command(self._normalize_position(int(position)))

    async def async_set_cover_tilt_position(self, **kwargs: Any) -> None:
        """Set the louvre tilt (0-100, 100 minus the hub position)."""

        position = kwargs.get("tilt_position")
        if position is None:
            return
        await self._send_position_command(self._normalize_position(int(position)))

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open: louvres open (hub 37, 63% in HA)."""

        await self._send_position_command(OPEN_POSITION)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close: hub 100, or for tilt rooms the style's preferred closed end."""

        if self._is_tilt and self._style in CLOSE_AT_0_STYLES:
            await self._send_position_command(0)
        else:
            await self._send_position_command(100)

    async def async_open_cover_tilt(self, **kwargs: Any) -> None:
        """Open the louvres."""

        await self.async_open_cover()

    async def async_close_cover_tilt(self, **kwargs: Any) -> None:
        """Close the louvres at the style's preferred end."""

        await self.async_close_cover()

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Not supported by the local gateway."""

        raise NotImplementedError("Stopping cover is not supported for Norman blinds")

    def _normalize_position(self, requested: int) -> int:
        """Map an HA 0-100 value to the nearest supported hub position."""

        clamped_open = max(0, min(100, requested))
        target_closed = 100 - clamped_open
        nearest = min(ALLOWED_POSITIONS, key=lambda value: abs(value - target_closed))
        if nearest != target_closed:
            LOGGER.debug(
                "Adjusting requested %s%% to supported hub position %s for %s",
                clamped_open,
                nearest,
                self.name,
            )
        return nearest

    async def _async_send(self, target: int) -> bool:
        """Send a hub position command; return False if it couldn't be sent."""

        raise NotImplementedError

    async def _send_position_command(self, target: int) -> None:
        """Send a hub position command, show it optimistically, then poll."""

        if not await self._async_send(target):
            return
        self._set_open_percent(100 - target)
        self.async_write_ha_state()
        self.coordinator.hass.async_create_task(self._delayed_refresh())

    async def _delayed_refresh(self) -> None:
        """Refresh after a small delay to allow the hub to update."""

        await asyncio.sleep(DEFAULT_REFRESH_DELAY)
        await self.coordinator.async_request_refresh()


class NormanBlindsRoomCover(_NormanCoverBase):
    """Representation of a grouped room of Norman blinds."""

    def __init__(self, coordinator: NormanBlindsDataUpdateCoordinator, room: dict[str, Any]) -> None:
        """Initialize the room cover entity."""

        super().__init__(coordinator)
        self._room_id: int | str | None = _room_id(room)
        room_name = room.get("Name") or room.get("name") or room.get("roomName")
        if not room_name and self._room_id is not None:
            room_name = f"Room {self._room_id}"
        self._room_name = room_name
        self._attr_name = room_name or "Room"
        self._attr_unique_id = (
            f"room_{self._room_id}" if self._room_id is not None else f"room_{self._attr_name}"
        )
        self._device_info = room_device_info(
            self._room_id, room_name, coordinator.hub_device_id
        )
        self._set_mode(self._room_id, room)
        self._update_from_state()
        self._attr_available = self._room_id is not None

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for the room."""

        return self._device_info

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""

        self._update_from_state()
        self.async_write_ha_state()

    def _update_from_state(self) -> None:
        """Update state based on member windows."""

        rooms = self.coordinator.data.get("rooms") or []
        room = next((r for r in rooms if _room_id(r) == self._room_id), None)
        self._set_mode(self._room_id, room)

        windows = self.coordinator.data.get("windows", [])
        open_positions: list[int] = []
        for item in windows:
            window = item.get("window") or {}
            room_id = (
                window.get("roomId")
                or window.get("room_id")
                or window.get("room")
                or window.get("RId")
            )
            if room_id != self._room_id:
                continue
            position = window.get("position")
            if isinstance(position, (int, float)):
                open_positions.append(max(0, min(100, 100 - int(position))))

        if open_positions:
            avg_open = int(sum(open_positions) / len(open_positions))
            # A tilt room is closed only when every blind is at a closed end:
            # blinds closed at opposite ends average to an open-looking value.
            closed = (
                all(value in TILT_CLOSED for value in open_positions)
                if self._is_tilt
                else None
            )
            self._set_open_percent(avg_open, closed)
            self._attr_available = True
        else:
            # Room exists but no windows found in current payload
            self._attr_available = room is not None
            self._set_open_percent(None)

    async def _async_send(self, target: int) -> bool:
        if self._room_id is None:
            LOGGER.warning("Cannot set position; missing room id for %s", self.name)
            return False
        await self.coordinator.async_command(
            self.coordinator.api.async_set_room_position(self._room_id, target)
        )
        return True


class NormanBlindsCover(_NormanCoverBase):
    """Representation of a Norman blind."""

    def __init__(
        self,
        coordinator: NormanBlindsDataUpdateCoordinator,
        window: dict[str, Any],
        room: dict[str, Any] | None,
        suggested_area: str | None,
    ) -> None:
        """Initialize the cover entity."""

        super().__init__(coordinator)
        self._window_id: int | str | None = window.get("Id") or window.get("id")
        self._room_name: str | None = suggested_area
        self._window_name: str | None = window.get("Name")
        self._attr_unique_id = str(self._window_id) if self._window_id is not None else None
        if self._room_name and self._window_name:
            self._attr_name = f"{self._room_name} - {self._window_name}"
        elif self._window_name:
            self._attr_name = self._window_name
        elif self._room_name and self._window_id is not None:
            self._attr_name = f"{self._room_name} - Blind {self._window_id}"
        elif self._window_id is not None:
            self._attr_name = f"Blind {self._window_id}"
        else:
            self._attr_name = "Blind"
        if suggested_area:
            self._attr_suggested_area = suggested_area
        device_name = self._attr_name if self._room_name else (self._window_name or "Norman Blind")
        self._device_info = window_device_info(
            {(DOMAIN, f"window_{self._window_id}")}
            if self._window_id is not None
            else {(DOMAIN, f"window_{self._attr_name}")},
            device_name,
            coordinator.hub_device_id,
        )

        self._set_mode(window_room_id(window), room)
        self._update_from_window(window)
        self._attr_available = self._window_id is not None

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for the blind."""

        return self._device_info

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""

        windows = self.coordinator.data.get("windows", [])
        for item in windows:
            window = item.get("window") or {}
            if (window.get("Id") or window.get("id")) == self._window_id:
                self._set_mode(window_room_id(window), item.get("room"))
                self._update_from_window(window)
                self._attr_available = True
                break
        else:
            self._attr_available = False

        self.async_write_ha_state()

    def _update_from_window(self, window: dict[str, Any]) -> None:
        """Update internal state from window payload."""

        position = window.get("position")
        if isinstance(position, (int, float)):
            self._set_open_percent(100 - int(position))
        else:
            self._set_open_percent(None)

    async def _async_send(self, target: int) -> bool:
        if self._window_id is None:
            LOGGER.warning("Cannot set position; missing window id for %s", self.name)
            return False
        await self.coordinator.async_command(
            self.coordinator.api.async_set_window_position(self._window_id, target)
        )
        return True
