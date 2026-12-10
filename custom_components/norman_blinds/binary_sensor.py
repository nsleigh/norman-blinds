"""Responding sensors for Norman Blinds.

One per blind: whether the motor answered its last status request (the hub's
"search", sent by the Refresh battery button and the daily check). A motor
can carry out commands but never be heard by the hub; its readings then just
stay at whatever the hub last stored, so nothing else in HA shows the problem.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import NormanBlindsDataUpdateCoordinator
from .devices import window_device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up a Responding sensor per blind."""

    coordinator: NormanBlindsDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id][
        "coordinator"
    ]

    def _build_entities() -> list[NormanBlindsRespondingSensor]:
        entities = []
        for item in coordinator.data.get("windows", []):
            window = item.get("window") or {}
            if (window.get("Id") or window.get("id")) is None:
                continue
            room_name = item.get("suggested_area") or (item.get("room") or {}).get("Name")
            entities.append(NormanBlindsRespondingSensor(coordinator, window, room_name))
        return entities

    entities = _build_entities()
    async_add_entities(entities)
    seen_ids: set[str] = {entity.unique_id for entity in entities if entity.unique_id}

    def _handle_coordinator_update() -> None:
        to_add = [
            entity
            for entity in _build_entities()
            if entity.unique_id and entity.unique_id not in seen_ids
        ]
        if to_add:
            seen_ids.update(entity.unique_id for entity in to_add if entity.unique_id)
            async_add_entities(to_add)

    entry.async_on_unload(coordinator.async_add_listener(_handle_coordinator_update))


class NormanBlindsRespondingSensor(
    CoordinatorEntity[NormanBlindsDataUpdateCoordinator], BinarySensorEntity, RestoreEntity
):
    """On when the blind answered its last status request, off when it didn't."""

    _attr_has_entity_name = False
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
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
        self._attr_name = f"{device_name} Responding"
        self._attr_unique_id = f"{self._window_id}_responding"
        self._attr_device_info = window_device_info(
            {(DOMAIN, f"window_{self._window_id}")}, device_name, coordinator.hub_device_id
        )

    async def async_added_to_hass(self) -> None:
        """Restore the last result, so a restart doesn't forget a silent blind."""

        await super().async_added_to_hass()
        key = str(self._window_id)
        if key in self.coordinator.responding:
            return
        last = await self.async_get_last_state()
        if last is not None and last.state in (STATE_ON, STATE_OFF):
            # Record it without re-raising the repair issue: HA keeps issues
            # across restarts itself.
            self.coordinator.responding[key] = last.state == STATE_ON

    @property
    def available(self) -> bool:
        """Available while the hub still reports the blind."""

        return bool(self.coordinator.last_update_success) and any(
            ((item.get("window") or {}).get("Id") or (item.get("window") or {}).get("id"))
            == self._window_id
            for item in self.coordinator.data.get("windows", [])
        )

    @property
    def is_on(self) -> bool | None:
        """Return whether the blind answered; None until it's been checked."""

        return self.coordinator.responding.get(str(self._window_id))
