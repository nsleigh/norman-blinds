"""Tests for setup, unload and the cover, sensor and button entities."""
from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.components.repairs import RepairsFlowManager, repairs_flow_manager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_CLOSED, STATE_OPEN, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.norman_blinds import async_remove_config_entry_device
from homeassistant.data_entry_flow import FlowResultType

from custom_components.norman_blinds.const import (
    CONF_DAILY_CHECK,
    CONF_FAVORITE_POSITION,
    CONF_TILT_ROOMS,
    DOMAIN,
)

from homeassistant.exceptions import HomeAssistantError

from custom_components.norman_blinds.api import (
    NormanBlindsCommandError,
    NormanBlindsGatewayBusyError,
    NormanBlindsNoAnswerError,
    NormanBlindsWrongHubError,
)

from .conftest import HOST, HUB_ID, LIVING_ID, ROOMS, STUDY_ID, WINDOWS, combined_state

# Entity ids follow the names the integration builds ("<room> - <blind>").
STUDY_BLIND = "cover.study_id_3cce"
STUDY_ROOM = "cover.study"
LIVING_ROOM = "cover.living_room"
BAY_BLIND = "cover.living_room_bay"


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def cover_service(hass: HomeAssistant, service: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(
        "cover", service, {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


# --- setup and unload -------------------------------------------------------


async def test_setup_and_unload(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    api = hass.data[DOMAIN][config_entry.entry_id]["api"]
    api.async_cancel_pending = MagicMock()

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    api.async_cancel_pending.assert_called_once()
    assert config_entry.entry_id not in hass.data[DOMAIN]


async def test_setup_retries_when_hub_unreachable(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_api.async_get_combined_state.side_effect = TimeoutError()
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_entities_created(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    covers = sorted(hass.states.async_entity_ids("cover"))
    assert covers == sorted(
        [STUDY_ROOM, LIVING_ROOM, STUDY_BLIND, "cover.study_id_3ccf", BAY_BLIND]
    )
    # Three presets per room, and a refresh battery button per blind.
    assert len(hass.states.async_entity_ids("button")) == 3 * len(ROOMS) + len(WINDOWS)


async def test_new_blind_added_without_restart(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    new_blind = {"Id": 30000, "Name": "New", "RId": LIVING_ID, "position": 50, "battery": "70"}
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(
        windows=[*WINDOWS, new_blind]
    )

    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("cover.living_room_new") is not None
    assert hass.states.get("sensor.living_room_new_battery") is not None


async def test_room_entities_on_room_device(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """Room covers and buttons get their room's device, not the hub's.

    HA puts the device name in front of entity names; on the hub device they
    read "NORMANHUB_ABCDEF Study".
    """

    await setup_integration(hass, config_entry)
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)

    hub = dev_reg.async_get_device_by_identifier((DOMAIN, "hub"), config_entry.entry_id)
    assert hub.name == "NORMANHUB_ABCDEF"
    assert hub.sw_version == "1.2.3"
    room = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"room_{STUDY_ID}"), config_entry.entry_id
    )
    assert room.name == "Study"
    assert room.via_device_id == hub.id
    blind = dev_reg.async_get_device_by_identifier(
        (DOMAIN, "window_15566"), config_entry.entry_id
    )
    assert blind.via_device_id == hub.id

    for entity_id in (STUDY_ROOM, "button.study_view", "button.study_favorite"):
        assert ent_reg.async_get(entity_id).device_id == room.id

    assert hass.states.get(STUDY_ROOM).attributes["friendly_name"] == "Study"
    assert hass.states.get(LIVING_ROOM).attributes["friendly_name"] == "Living Room"
    assert hass.states.get("button.study_view").attributes["friendly_name"] == "Study View"
    assert (
        hass.states.get(STUDY_BLIND).attributes["friendly_name"] == "Study - Id 3cce"
    )


async def test_existing_room_entities_keep_their_ids(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    """Upgrading moves the entities to the room device without renaming them."""

    config_entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    old = ent_reg.async_get_or_create(
        "cover", DOMAIN, f"room_{STUDY_ID}", config_entry=config_entry,
        suggested_object_id="normanhub_abcdef_study",
    )

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    entry = ent_reg.async_get(old.entity_id)
    room = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, f"room_{STUDY_ID}"), config_entry.entry_id
    )
    assert entry.device_id == room.id
    assert hass.states.get(old.entity_id).attributes["friendly_name"] == "Study"


# --- covers -----------------------------------------------------------------

# The fixtures' Study is a tilt room (Style 13, as on the real hub). The
# position tests run with it as a linear room instead.
LINEAR_ROOMS = [{**room, "Style": 1} for room in ROOMS]


@pytest.fixture
def linear_study(mock_api: MagicMock) -> MagicMock:
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(rooms=LINEAR_ROOMS)
    return mock_api


async def test_blind_state_is_inverted_from_hub(
    hass: HomeAssistant, config_entry: MockConfigEntry, linear_study: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    # Hub 37 (0 = open) -> HA 63% open.
    study = hass.states.get(STUDY_BLIND)
    assert study.state == STATE_OPEN
    assert study.attributes["current_position"] == 63

    closed = hass.states.get("cover.study_id_3ccf")
    assert closed.state == STATE_CLOSED
    assert closed.attributes["current_position"] == 0

    assert hass.states.get(BAY_BLIND).attributes["current_position"] == 100


async def test_room_cover_averages_its_blinds(
    hass: HomeAssistant, config_entry: MockConfigEntry, linear_study: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    # Study: 63% and 0% open -> 31%.
    assert hass.states.get(STUDY_ROOM).attributes["current_position"] == 31
    assert hass.states.get(LIVING_ROOM).attributes["current_position"] == 100


@pytest.mark.parametrize(
    ("ha_position", "hub_position"),
    [
        (100, 0),
        (0, 100),
        (50, 50),
        (63, 37),
        (70, 25),  # hub 30: 25 is nearer than 37
        (44, 50),  # hub 56: 50 is nearer than 65
        (95, 0),  # hub 5: 0 is nearer than 12
    ],
)
async def test_set_position_snaps_to_hub_steps(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    linear_study: MagicMock,
    ha_position: int,
    hub_position: int,
) -> None:
    mock_api = linear_study
    await setup_integration(hass, config_entry)

    await cover_service(hass, "set_cover_position", STUDY_BLIND, position=ha_position)
    mock_api.async_set_window_position.assert_awaited_once_with(15566, hub_position)

    await cover_service(hass, "set_cover_position", STUDY_ROOM, position=ha_position)
    mock_api.async_set_room_position.assert_awaited_once_with(STUDY_ID, hub_position)


@pytest.mark.parametrize(
    ("service", "hub_position", "ha_position"),
    [("open_cover", 37, 63), ("close_cover", 100, 0)],
)
async def test_open_close(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: MagicMock,
    service: str,
    hub_position: int,
    ha_position: int,
) -> None:
    await setup_integration(hass, config_entry)
    # Stop the follow-up poll overwriting the optimistic state.
    mock_api.async_get_combined_state.side_effect = None
    mock_api.async_get_combined_state.return_value = combined_state()

    await cover_service(hass, service, BAY_BLIND)
    mock_api.async_set_window_position.assert_awaited_once_with(20001, hub_position)

    await cover_service(hass, service, LIVING_ROOM)
    mock_api.async_set_room_position.assert_awaited_once_with(LIVING_ID, hub_position)


async def test_tilt_room_exposes_tilt_not_position(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    for entity_id in (STUDY_BLIND, STUDY_ROOM):
        attrs = hass.states.get(entity_id).attributes
        assert "current_position" not in attrs
        assert attrs["open_tilt_position"] == 63
        assert attrs["closed_tilt_positions"] == [0, 100]
        features = attrs["supported_features"]
        assert features & CoverEntityFeature.SET_TILT_POSITION
        assert features & CoverEntityFeature.OPEN
        assert not features & CoverEntityFeature.SET_POSITION

    # Linear rooms are unchanged.
    bay = hass.states.get(BAY_BLIND).attributes
    assert bay["current_position"] == 100
    assert "current_tilt_position" not in bay
    assert "open_tilt_position" not in bay


async def test_tilt_state(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    windows = [dict(w) for w in WINDOWS]
    windows[1]["position"] = 0  # louvres down: the other closed end
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=windows)
    await setup_integration(hass, config_entry)

    # Hub 37 -> tilt 63, open.
    open_blind = hass.states.get(STUDY_BLIND)
    assert open_blind.state == STATE_OPEN
    assert open_blind.attributes["current_tilt_position"] == 63
    # Hub 0 -> tilt 100, which is closed (it was "100% open" as a position).
    down = hass.states.get("cover.study_id_3ccf")
    assert down.state == STATE_CLOSED
    assert down.attributes["current_tilt_position"] == 100


async def test_tilt_room_closed_only_when_every_blind_is(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    # Blinds closed at opposite ends average to tilt 50, but the room is closed.
    windows = [dict(w) for w in WINDOWS]
    windows[0]["position"] = 0
    windows[1]["position"] = 100
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=windows)
    await setup_integration(hass, config_entry)

    room = hass.states.get(STUDY_ROOM)
    assert room.attributes["current_tilt_position"] == 50
    assert room.state == STATE_CLOSED


@pytest.mark.parametrize(
    ("style", "close_at"),
    [(13, 100), (2, 0), (3, 0)],
)
@pytest.mark.parametrize(
    ("service", "data", "hub_position"),
    [
        ("open_cover_tilt", {}, 37),
        ("open_cover", {}, 37),
        ("set_cover_tilt_position", {"tilt_position": 63}, 37),
        ("set_cover_tilt_position", {"tilt_position": 0}, 100),
        ("set_cover_tilt_position", {"tilt_position": 70}, 25),
    ],
)
async def test_tilt_commands(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: MagicMock,
    style: int,
    close_at: int,
    service: str,
    data: dict[str, Any],
    hub_position: int,
) -> None:
    rooms = [{**room, "Style": style} if room["Id"] == STUDY_ID else room for room in ROOMS]
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(rooms=rooms)
    await setup_integration(hass, config_entry)

    await cover_service(hass, service, STUDY_BLIND, **data)
    mock_api.async_set_window_position.assert_awaited_once_with(15566, hub_position)
    await cover_service(hass, service, STUDY_ROOM, **data)
    mock_api.async_set_room_position.assert_awaited_once_with(STUDY_ID, hub_position)

    # Close goes to the style's preferred closed end.
    for close in ("close_cover_tilt", "close_cover"):
        mock_api.async_set_window_position.reset_mock()
        await cover_service(hass, close, STUDY_BLIND)
        mock_api.async_set_window_position.assert_awaited_once_with(15566, close_at)


async def test_tilt_command_updates_state(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    moved = [dict(w) for w in WINDOWS]
    moved[0]["position"] = 100
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=moved)

    await cover_service(hass, "close_cover_tilt", STUDY_BLIND)
    state = hass.states.get(STUDY_BLIND)
    assert state.state == STATE_CLOSED
    assert state.attributes["current_tilt_position"] == 0


async def test_style_change_switches_mode(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    assert "current_tilt_position" in hass.states.get(STUDY_BLIND).attributes

    mock_api.async_get_combined_state.side_effect = lambda: combined_state(rooms=LINEAR_ROOMS)
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    for entity_id in (STUDY_BLIND, STUDY_ROOM):
        attrs = hass.states.get(entity_id).attributes
        assert "current_tilt_position" not in attrs
        assert "current_position" in attrs


# --- tilt rooms option -------------------------------------------------------


def _schema_default(result: dict, key: str):
    for marker in result["data_schema"].schema:
        if marker == key:
            return marker.default()
    raise KeyError(key)


async def _set_options(hass: HomeAssistant, entry: MockConfigEntry, **values) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_FAVORITE_POSITION: "65", **values}
    )
    await hass.async_block_till_done()
    return result


async def test_options_flow_tilt_rooms_default_from_style(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    # The Study is Style 13; the Living Room is Style 1.
    assert _schema_default(result, CONF_TILT_ROOMS) == [str(STUDY_ID)]


async def test_options_flow_tilt_rooms_apply(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    assert "current_position" in hass.states.get("cover.living_room").attributes
    polls = mock_api.async_get_combined_state.await_count

    result = await _set_options(
        hass, config_entry, **{CONF_TILT_ROOMS: [str(STUDY_ID), str(LIVING_ID)]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_TILT_ROOMS] == sorted([str(STUDY_ID), str(LIVING_ID)])

    # Applied straight away, by one reload.
    assert mock_api.async_get_combined_state.await_count == polls + 1
    for entity_id in ("cover.living_room", "cover.living_room_bay"):
        attrs = hass.states.get(entity_id).attributes
        assert "current_position" not in attrs
        assert attrs["open_tilt_position"] == 63
    # The Bay blind is at hub 0: a closed end.
    assert hass.states.get("cover.living_room_bay").state == "closed"

    # A Style 1 room ticked as tilt closes at hub 100.
    await hass.services.async_call(
        "cover", "close_cover_tilt", {"entity_id": "cover.living_room_bay"}, blocking=True
    )
    mock_api.async_set_window_position.assert_awaited_once_with(20001, 100)

    # Unticking every room turns the Study back into a position cover.
    await _set_options(hass, config_entry, **{CONF_TILT_ROOMS: []})
    assert config_entry.options[CONF_TILT_ROOMS] == []
    assert "current_position" in hass.states.get("cover.study").attributes


async def test_unchanged_options_dont_reload(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    options = {CONF_TILT_ROOMS: [str(STUDY_ID)]}
    await _set_options(hass, config_entry, **options)
    polls = mock_api.async_get_combined_state.await_count

    await _set_options(hass, config_entry, **options)
    assert mock_api.async_get_combined_state.await_count == polls


async def test_reconfigure_reloads_without_a_warning(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_api: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """HA warns if an entry with an update listener is reloaded by its flow."""

    await setup_integration(hass, config_entry)
    before = hass.data[DOMAIN][config_entry.entry_id]["api"]

    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.168.1.60", "password": "123456789"}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert hass.data[DOMAIN][config_entry.entry_id]["api"] is not before
    assert "update listener" not in caplog.text


async def test_command_updates_state_then_polls(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    polls = mock_api.async_get_combined_state.await_count
    moved = [dict(w) for w in WINDOWS]
    moved[2]["position"] = 100
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=moved)

    await cover_service(hass, "close_cover", BAY_BLIND)

    assert mock_api.async_get_combined_state.await_count == polls + 1
    assert hass.states.get(BAY_BLIND).state == STATE_CLOSED


async def test_blind_missing_from_poll_goes_unavailable(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=WINDOWS[:2])

    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(BAY_BLIND).state == "unavailable"
    assert hass.states.get(STUDY_BLIND).state == STATE_OPEN


# --- sensors ----------------------------------------------------------------


async def test_sensors(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    assert hass.states.get("sensor.study_id_3cce_battery").state == "100"
    assert hass.states.get("sensor.study_id_3cce_temperature").state == "21"
    # 65535 means the blind has no solar reading.
    assert hass.states.get("sensor.study_id_3cce_solar").state == STATE_UNKNOWN
    assert hass.states.get("sensor.study_id_3ccf_solar").state == "120"


async def test_sensor_skipped_when_field_missing(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    ent_reg = er.async_get(hass)
    unique_ids = {e.unique_id for e in er.async_entries_for_config_entry(ent_reg, config_entry.entry_id)}
    # 15566 reports Rssi, 15567 doesn't.
    assert "15566_Rssi" in unique_ids
    assert "15567_Rssi" not in unique_ids


# --- buttons ----------------------------------------------------------------


async def press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    await hass.async_block_till_done()


@pytest.mark.parametrize("preset", ["view", "privacy"])
async def test_view_privacy_buttons(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock, preset: str
) -> None:
    await setup_integration(hass, config_entry)
    polls = mock_api.async_get_combined_state.await_count

    await press(hass, f"button.study_{preset}")

    mock_api.async_set_room_preset.assert_awaited_once_with(STUDY_ID, preset)
    mock_api.async_room_favorite.assert_not_awaited()
    assert mock_api.async_get_combined_state.await_count == polls + 1


async def test_favorite_button_uses_default_position(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    await press(hass, "button.study_favorite")

    mock_api.async_room_favorite.assert_awaited_once_with(STUDY_ID, 65)
    mock_api.async_set_room_preset.assert_not_awaited()


async def test_favorite_button_uses_option(
    hass: HomeAssistant, mock_api: MagicMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=HUB_ID,
        data={"host": "hub", "password": "x"},
        options={CONF_FAVORITE_POSITION: 50},
    )
    await setup_integration(hass, entry)

    await press(hass, "button.living_room_favorite")

    mock_api.async_room_favorite.assert_awaited_once_with(LIVING_ID, 50)


async def test_buttons_from_windows_when_no_rooms(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_api.async_get_combined_state.side_effect = lambda: {
        **combined_state(),
        "rooms": [],
    }
    await setup_integration(hass, config_entry)

    assert len(hass.states.async_entity_ids("button")) == 3 * len(ROOMS) + len(WINDOWS)
    assert hass.states.get("button.study_view").state != "unavailable"


# --- device removal ---------------------------------------------------------


async def test_only_stale_devices_can_be_removed(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    dev_reg = dr.async_get(hass)

    live = dev_reg.async_get_device_by_identifier((DOMAIN, "window_15566"), config_entry.entry_id)
    hub = dev_reg.async_get_device_by_identifier((DOMAIN, "hub"), config_entry.entry_id)
    room = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"room_{STUDY_ID}"), config_entry.entry_id
    )
    stale = dev_reg.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, "window_99999")}
    )
    stale_room = dev_reg.async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, "room_99999")}
    )

    assert not await async_remove_config_entry_device(hass, config_entry, live)
    assert not await async_remove_config_entry_device(hass, config_entry, hub)
    assert not await async_remove_config_entry_device(hass, config_entry, room)
    assert await async_remove_config_entry_device(hass, config_entry, stale)
    assert await async_remove_config_entry_device(hass, config_entry, stale_room)


# --- hub identity ------------------------------------------------------------


async def test_legacy_entry_is_rekeyed_by_hub_id(
    hass: HomeAssistant, legacy_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, legacy_entry)

    assert legacy_entry.unique_id == HUB_ID
    api = hass.data[DOMAIN][legacy_entry.entry_id]["api"]
    assert api.expected_hub_id == HUB_ID


async def test_legacy_entry_not_rekeyed_onto_another_entry(
    hass: HomeAssistant, legacy_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=HUB_ID, data={"host": "other"}).add_to_hass(hass)

    await setup_integration(hass, legacy_entry)

    assert legacy_entry.unique_id == HOST


async def test_hub_keyed_entry_checks_hub_id(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    assert hass.data[DOMAIN][config_entry.entry_id]["api"].expected_hub_id == HUB_ID


async def test_wrong_hub_at_setup_retries(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_api.async_get_combined_state.side_effect = NormanBlindsWrongHubError("other")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY


# --- rejected commands -------------------------------------------------------


async def test_rejected_cover_command_is_reported(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    before = hass.states.get(STUDY_BLIND).attributes["current_tilt_position"]
    mock_api.async_set_window_position.side_effect = NormanBlindsCommandError(
        "Hub rejected the command (errorCode -5)"
    )

    with pytest.raises(HomeAssistantError, match="errorCode -5"):
        await cover_service(hass, "close_cover", STUDY_BLIND)

    # No optimistic update for a command the hub refused.
    assert hass.states.get(STUDY_BLIND).attributes["current_tilt_position"] == before


async def test_unreachable_hub_on_command_is_reported(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_set_room_position.side_effect = TimeoutError()

    with pytest.raises(HomeAssistantError, match="Couldn't send"):
        await cover_service(hass, "open_cover", STUDY_ROOM)


async def test_rejected_button_press_is_reported(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_room_favorite.side_effect = NormanBlindsCommandError("rejected")

    with pytest.raises(HomeAssistantError, match="rejected"):
        await press(hass, "button.study_favorite")


# --- refresh battery buttons --------------------------------------------------


async def test_refresh_battery_button_per_blind(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    registry = er.async_get(hass)

    for window in WINDOWS:
        entity_id = registry.async_get_entity_id("button", DOMAIN, f"{window['Id']}_refresh_battery")
        assert entity_id is not None
        entry = registry.async_get(entity_id)
        assert entry.entity_category is EntityCategory.DIAGNOSTIC
        # On the blind's own device, next to its sensors.
        device = dr.async_get(hass).async_get(entry.device_id)
        assert (DOMAIN, f"window_{window['Id']}") in device.identifiers

    state = hass.states.get("button.study_id_3cce_refresh_battery")
    assert state.attributes["friendly_name"] == "Study - Id 3cce Refresh battery"


async def test_refresh_battery_asks_the_blind_then_polls(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    polls = mock_api.async_get_combined_state.await_count
    refreshed = [dict(w) for w in WINDOWS]
    refreshed[0]["battery"] = "80"
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=refreshed)

    await press(hass, "button.study_id_3cce_refresh_battery")

    mock_api.async_search_window.assert_awaited_once_with(15566)
    mock_api.async_set_window_position.assert_not_awaited()
    assert mock_api.async_get_combined_state.await_count == polls + 1
    assert hass.states.get("sensor.study_id_3cce_battery").state == "80"


async def test_refresh_battery_reports_a_blind_that_doesnt_answer(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_search_window.side_effect = NormanBlindsNoAnswerError(
        "The blind didn't answer the hub (search timeout)"
    )

    with pytest.raises(HomeAssistantError, match="didn't answer"):
        await press(hass, "button.study_id_3cce_refresh_battery")
    await hass.async_block_till_done()

    assert hass.states.get(STUDY_RESPONDING).state == "off"


async def test_refresh_battery_unavailable_when_blind_gone(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=WINDOWS[1:])
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("button.study_id_3cce_refresh_battery").state == "unavailable"


# --- responding sensors, repairs and the daily check -------------------------

STUDY_RESPONDING = "binary_sensor.study_id_3cce_responding"
NOT_RESPONDING_ISSUE = "blind_not_responding_15566"


def issue(hass: HomeAssistant, issue_id: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)


async def test_responding_sensor_per_blind(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    registry = er.async_get(hass)

    for window in WINDOWS:
        entity_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, f"{window['Id']}_responding"
        )
        assert entity_id is not None
        entry = registry.async_get(entity_id)
        assert entry.entity_category is EntityCategory.DIAGNOSTIC
        device = dr.async_get(hass).async_get(entry.device_id)
        assert (DOMAIN, f"window_{window['Id']}") in device.identifiers

    state = hass.states.get(STUDY_RESPONDING)
    # Not checked yet.
    assert state.state == STATE_UNKNOWN
    assert state.attributes["device_class"] == "connectivity"
    assert state.attributes["friendly_name"] == "Study - Id 3cce Responding"


async def test_silent_blind_raises_a_repair_until_it_answers(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_search_window.side_effect = NormanBlindsNoAnswerError("search timeout")

    with pytest.raises(HomeAssistantError):
        await press(hass, "button.study_id_3cce_refresh_battery")
    await hass.async_block_till_done()

    found = issue(hass, NOT_RESPONDING_ISSUE)
    assert found is not None
    assert found.translation_placeholders == {"name": "Study - Id 3cce"}

    mock_api.async_search_window.side_effect = None
    mock_api.async_search_window.return_value = {"battery": 90}
    await press(hass, "button.study_id_3cce_refresh_battery")

    assert hass.states.get(STUDY_RESPONDING).state == "on"
    assert issue(hass, NOT_RESPONDING_ISSUE) is None


async def fix_flow(hass: HomeAssistant, issue_id: str) -> tuple[RepairsFlowManager, dict]:
    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    result = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"name": "Study - Id 3cce"}
    return manager, result


async def raise_not_responding(hass: HomeAssistant, mock_api: MagicMock) -> None:
    mock_api.async_search_window.side_effect = NormanBlindsNoAnswerError("search timeout")
    with pytest.raises(HomeAssistantError):
        await press(hass, "button.study_id_3cce_refresh_battery")
    assert issue(hass, NOT_RESPONDING_ISSUE).is_fixable


async def test_repair_asks_the_blind_again(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    await raise_not_responding(hass, mock_api)
    manager, result = await fix_flow(hass, NOT_RESPONDING_ISSUE)

    # Still silent: the form stays, with an error.
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "no_answer"}
    assert issue(hass, NOT_RESPONDING_ISSUE) is not None

    # The hub is busy: says nothing about the blind.
    mock_api.async_search_window.side_effect = NormanBlindsGatewayBusyError("busy")
    result = await manager.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "cannot_connect"}

    mock_api.async_search_window.side_effect = None
    mock_api.async_search_window.return_value = {"battery": 90}
    polls = mock_api.async_get_combined_state.await_count
    result = await manager.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_api.async_search_window.await_args.args == (15566,)
    assert mock_api.async_get_combined_state.await_count > polls
    assert hass.states.get(STUDY_RESPONDING).state == "on"
    assert issue(hass, NOT_RESPONDING_ISSUE) is None


async def test_repair_needs_the_integration_running(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    await raise_not_responding(hass, mock_api)
    manager, result = await fix_flow(hass, NOT_RESPONDING_ISSUE)
    assert await hass.config_entries.async_unload(config_entry.entry_id)

    result = await manager.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_loaded"


async def test_busy_hub_says_nothing_about_the_blind(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_search_window.side_effect = NormanBlindsGatewayBusyError("busy")

    with pytest.raises(HomeAssistantError):
        await press(hass, "button.study_id_3cce_refresh_battery")
    await hass.async_block_till_done()

    assert hass.states.get(STUDY_RESPONDING).state == STATE_UNKNOWN
    assert issue(hass, NOT_RESPONDING_ISSUE) is None


async def test_responding_restored_after_restart(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_restore_cache(hass, [State(STUDY_RESPONDING, "off")])
    await setup_integration(hass, config_entry)

    assert hass.states.get(STUDY_RESPONDING).state == "off"


async def test_repair_dropped_when_blind_leaves_the_hub(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    mock_api.async_search_window.side_effect = NormanBlindsNoAnswerError("search timeout")
    with pytest.raises(HomeAssistantError):
        await press(hass, "button.study_id_3cce_refresh_battery")
    assert issue(hass, NOT_RESPONDING_ISSUE) is not None

    mock_api.async_get_combined_state.side_effect = lambda: combined_state(windows=WINDOWS[1:])
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert issue(hass, NOT_RESPONDING_ISSUE) is None


async def test_daily_check_off_by_default(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)

    async_fire_time_changed(
        hass, dt_util.now().replace(hour=3, minute=30, second=0) + timedelta(days=1)
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    mock_api.async_search_window.assert_not_awaited()


async def test_daily_check_asks_every_blind(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=HOST,
        unique_id=HUB_ID,
        data=dict(config_entry.data),
        options={CONF_DAILY_CHECK: True},
    )
    await setup_integration(hass, entry)
    silent = 15567

    async def search(window_id: int) -> dict[str, Any]:
        if window_id == silent:
            raise NormanBlindsNoAnswerError("search timeout")
        return {"battery": 90}

    mock_api.async_search_window.side_effect = search
    polls = mock_api.async_get_combined_state.await_count

    with patch("custom_components.norman_blinds.coordinator.DAILY_CHECK_SPACING", 0):
        async_fire_time_changed(
            hass, dt_util.now().replace(hour=3, minute=30, second=0) + timedelta(days=1)
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert [c.args[0] for c in mock_api.async_search_window.await_args_list] == [
        w["Id"] for w in WINDOWS
    ]
    assert hass.states.get(STUDY_RESPONDING).state == "on"
    assert hass.states.get("binary_sensor.study_id_3ccf_responding").state == "off"
    assert issue(hass, f"blind_not_responding_{silent}") is not None
    assert mock_api.async_get_combined_state.await_count > polls


async def test_empty_hub_raises_a_repair(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    await setup_integration(hass, config_entry)
    coordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]

    mock_api.async_get_combined_state.side_effect = lambda: combined_state(rooms=[], windows=[])
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    found = issue(hass, "hub_empty")
    assert found is not None
    assert found.translation_placeholders == {"host": HOST}

    mock_api.async_get_combined_state.side_effect = lambda: combined_state()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert issue(hass, "hub_empty") is None


async def test_new_empty_hub_is_not_a_repair(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api: MagicMock
) -> None:
    mock_api.async_get_combined_state.side_effect = lambda: combined_state(rooms=[], windows=[])
    await setup_integration(hass, config_entry)

    assert issue(hass, "hub_empty") is None
