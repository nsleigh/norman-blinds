"""Button platform for Norman Blinds room presets."""
from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_FAVORITE_POSITION,
    DEFAULT_FAVORITE_POSITION,
    DEFAULT_REFRESH_DELAY,
    FAVORITE_RECORD_DELAY,
    DOMAIN,
)
from .coordinator import NormanBlindsDataUpdateCoordinator
from .devices import room_device_info, window_device_info

PRESET_BUTTONS: list[ButtonEntityDescription] = [
    ButtonEntityDescription(key="view", translation_key="view"),
    ButtonEntityDescription(key="privacy", translation_key="privacy"),
    ButtonEntityDescription(key="favorite", translation_key="favorite"),
]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Norman Blinds preset buttons."""

    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: NormanBlindsDataUpdateCoordinator = data["coordinator"]

    entities: list[ButtonEntity] = []

    def _build_entities() -> list[ButtonEntity]:
        local_entities: list[ButtonEntity] = []

        # Prefer explicit room list; fall back to deriving rooms from window payloads.
        rooms = coordinator.data.get("rooms") or []
        if not rooms:
            # Derive unique rooms from windows.
            seen: dict[Any, dict[str, Any]] = {}
            for item in coordinator.data.get("windows", []):
                window = item.get("window") or {}
                rid = (
                    window.get("roomId")
                    or window.get("room_id")
                    or window.get("room")
                    or window.get("RId")
                )
                if rid is None or rid in seen:
                    continue
                seen[rid] = {
                    "Id": rid,
                    "Name": item.get("suggested_area") or window.get("roomName"),
                }
            rooms = list(seen.values())

        for room in rooms:
            room_id = room.get("Id") or room.get("id") or room.get("roomId")
            room_name = room.get("Name") or room.get("name") or room.get("roomName")
            for desc in PRESET_BUTTONS:
                local_entities.append(
                    NormanBlindsRoomPresetButton(
                        coordinator=coordinator,
                        entry=entry,
                        room_id=room_id,
                        room_name=room_name,
                        description=desc,
                    )
                )

        for item in coordinator.data.get("windows", []):
            window = item.get("window") or {}
            window_id = window.get("Id") or window.get("id")
            if window_id is None:
                continue
            room = item.get("room") or {}
            room_name = item.get("suggested_area") or room.get("Name")
            local_entities.append(
                NormanBlindsRefreshBatteryButton(coordinator, window, room_name)
            )
        return local_entities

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


class NormanBlindsRoomPresetButton(
    CoordinatorEntity[NormanBlindsDataUpdateCoordinator], ButtonEntity
):
    """Button to trigger a preset on all blinds in a room."""

    _attr_has_entity_name = False

    def __init__(
        self,
        coordinator: NormanBlindsDataUpdateCoordinator,
        entry: ConfigEntry,
        room_id: Any,
        room_name: str | None,
        description: ButtonEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self.entity_description = description
        self._room_id = room_id
        self._room_name = room_name or "Room"
        # Home Assistant uses a sentinel object for undefined names; prefer translation_key/key when name isn't a real string.
        name = description.name if isinstance(description.name, str) and description.name else None
        label = name or description.translation_key or description.key
        self._attr_name = f"{self._room_name} {label}"
        suffix = description.key
        base_id = self._room_id if self._room_id is not None else self._room_name
        self._attr_unique_id = f"room_{base_id}_preset_{suffix}"
        self._attr_device_info = room_device_info(
            self._room_id, room_name, coordinator.hub_device_id
        )

    @property
    def available(self) -> bool:
        """Combine coordinator availability with presence of the room."""

        rooms = self.coordinator.data.get("rooms") or []
        room_present = any(
            (room.get("Id") or room.get("id") or room.get("roomId")) == self._room_id
            for room in rooms
        )
        if not room_present:
            for item in self.coordinator.data.get("windows", []):
                window = item.get("window") or {}
                rid = (
                    window.get("roomId")
                    or window.get("room_id")
                    or window.get("room")
                    or window.get("RId")
                )
                if rid == self._room_id:
                    room_present = True
                    break
        return room_present and bool(self.coordinator.last_update_success)

    async def async_press(self, **kwargs: Any) -> None:
        """Handle the button press."""

        if self._room_id is None:
            return
        if self.entity_description.key == "favorite":
            # The hub's Favorite, then a recorded position once the blinds stop.
            position = int(
                self._entry.options.get(CONF_FAVORITE_POSITION, DEFAULT_FAVORITE_POSITION)
            )
            await self.coordinator.async_command(
                self.coordinator.api.async_room_favorite(self._room_id, position)
            )
            delay = FAVORITE_RECORD_DELAY + DEFAULT_REFRESH_DELAY
        else:
            await self.coordinator.async_command(
                self.coordinator.api.async_set_room_preset(
                    self._room_id, self.entity_description.key
                )
            )
            delay = DEFAULT_REFRESH_DELAY
        self.coordinator.hass.async_create_task(self._delayed_refresh(delay))

    async def _delayed_refresh(self, delay: float = DEFAULT_REFRESH_DELAY) -> None:
        """Refresh after a delay so the blinds' new positions show up."""

        await asyncio.sleep(delay)
        await self.coordinator.async_request_refresh()


class NormanBlindsRefreshBatteryButton(
    CoordinatorEntity[NormanBlindsDataUpdateCoordinator], ButtonEntity
):
    """Ask one blind for its battery and signal readings (the hub's "search").

    The motor answers within a few seconds and the hub stores its readings, so
    the next poll picks them up. The blind doesn't move. A motor that doesn't
    answer makes the hub time out after about 9 s, which is reported as an
    error.
    """

    _attr_has_entity_name = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: NormanBlindsDataUpdateCoordinator,
        window: dict[str, Any],
        room_name: str | None,
    ) -> None:
        super().__init__(coordinator)
        self._window_id = window.get("Id") or window.get("id")
        window_name = window.get("Name") or f"Blind {self._window_id}"
        # Same names and device as the blind's sensors (sensor.py).
        device_name = f"{room_name} - {window_name}" if room_name else window_name
        self._attr_name = f"{device_name} Refresh battery"
        self._attr_unique_id = f"{self._window_id}_refresh_battery"
        self._attr_device_info = window_device_info(
            {(DOMAIN, f"window_{self._window_id}")}, device_name, coordinator.hub_device_id
        )

    @property
    def available(self) -> bool:
        """Available while the hub still reports the blind."""

        return bool(self.coordinator.last_update_success) and any(
            ((item.get("window") or {}).get("Id") or (item.get("window") or {}).get("id"))
            == self._window_id
            for item in self.coordinator.data.get("windows", [])
        )

    async def async_press(self, **kwargs: Any) -> None:
        """Ask the blind for its status, then poll to pick up the new readings."""

        await self.coordinator.async_command(
            self.coordinator.api.async_search_window(self._window_id)
        )
        await self.coordinator.async_request_refresh()
