"""Tests for the hub API client (login, retries, payloads, Favorite)."""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from aiohttp import ClientConnectionError, ClientResponseError

from custom_components.norman_blinds.api import (
    NormanBlindsApiClient,
    NormanBlindsApiError,
    NormanBlindsAuthError,
    NormanBlindsCommandError,
    NormanBlindsGatewayBusyError,
    NormanBlindsWrongHubError,
    hub_id_from,
    room_lid,
)
from custom_components.norman_blinds.const import (
    LOGIN_ATTEMPTS,
    LOGIN_ENDPOINT,
    REMOTE_CONTROL_ENDPOINT,
    ROOM_INFO_ENDPOINT,
    WINDOW_INFO_ENDPOINT,
)

from .conftest import GATEWAY_INFO, HUB_ID, ROOMS, STUDY_ID, WINDOWS

LOGIN_OK = {"errorCode": 0, **GATEWAY_INFO}


class FakeResponse:
    """The parts of aiohttp.ClientResponse the client uses."""

    def __init__(self, status: int = 200, body: Any = None) -> None:
        self.status = status
        self._body = body
        self.headers: dict[str, str] = {}
        self.cookies: dict[str, str] = {}

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def text(self) -> str:
        return str(self._body)

    async def json(self, content_type: str | None = None) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise ClientResponseError(MagicMock(), (), status=self.status)


class FakeSession:
    """Answers each endpoint from its own queue; the last answer repeats."""

    def __init__(self, responses: dict[str, list[Any]]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeouts: list[Any] = []

    def post(self, url: str, json: dict[str, Any], timeout: Any = None) -> FakeResponse:
        endpoint = "/" + url.split("/", 3)[3]
        self.calls.append((endpoint, json))
        self.timeouts.append(timeout)
        queue = self._responses[endpoint]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, FakeResponse):
            return answer
        return FakeResponse(200, answer)

    def endpoints(self) -> list[str]:
        return [endpoint for endpoint, _ in self.calls]

    def payloads(self, endpoint: str) -> list[dict[str, Any]]:
        return [payload for called, payload in self.calls if called == endpoint]


def make_client(responses: dict[str, list[Any]]) -> tuple[NormanBlindsApiClient, FakeSession]:
    responses.setdefault(LOGIN_ENDPOINT, [LOGIN_OK])
    responses.setdefault(ROOM_INFO_ENDPOINT, [{"totalRooms": 2, "rooms": ROOMS}])
    responses.setdefault(WINDOW_INFO_ENDPOINT, [{"totalWindow": 3, "windows": WINDOWS}])
    responses.setdefault(REMOTE_CONTROL_ENDPOINT, [{"errorCode": 0}])
    session = FakeSession(responses)
    return NormanBlindsApiClient(session, "192.168.1.50", "secret"), session  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def no_login_retry_delay():
    with patch("custom_components.norman_blinds.api.LOGIN_RETRY_DELAY", 0):
        yield


# --- login and session handling -------------------------------------------------


async def test_login_once_and_store_gateway_info() -> None:
    client, session = make_client({})

    await client.async_get_room_info()
    await client.async_get_window_info()

    assert session.endpoints().count(LOGIN_ENDPOINT) == 1
    assert session.payloads(LOGIN_ENDPOINT)[0]["password"] == "secret"
    assert client.gateway_info == GATEWAY_INFO


async def test_debug_log_has_no_session_or_hub_data(caplog: pytest.LogCaptureFixture) -> None:
    login = FakeResponse(200, LOGIN_OK)
    rooms = FakeResponse(200, {"rooms": ROOMS})
    for response in (login, rooms):
        response.headers = {"Set-Cookie": "session=cookie-value"}
    client, _ = make_client(
        # The first answer is malformed, to cover that log line too.
        {LOGIN_ENDPOINT: [login], ROOM_INFO_ENDPOINT: [{"oops": "private-name"}, rooms]}
    )

    with caplog.at_level("DEBUG", logger="custom_components.norman_blinds"):
        await client.async_get_combined_state()

    assert "Login response status: 200, errorCode: 0" in caplog.text
    names = [room["Name"] for room in ROOMS] + [window["Name"] for window in WINDOWS]
    for private in ["cookie-value", "secret", "private-name", HUB_ID, *names]:
        assert private not in caplog.text


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("192.168.1.50", "http://192.168.1.50"),
        ("192.168.1.50/", "http://192.168.1.50"),
        ("https://hub.local", "https://hub.local"),
    ],
)
def test_base_url(host: str, expected: str) -> None:
    assert NormanBlindsApiClient(MagicMock(), host, "x").base_url == expected


async def test_http_401_relogs_in_and_retries() -> None:
    rooms = {"rooms": ROOMS}
    client, session = make_client({ROOM_INFO_ENDPOINT: [FakeResponse(401), rooms]})

    assert await client.async_get_room_info() == ROOMS
    assert session.endpoints() == [
        LOGIN_ENDPOINT,
        ROOM_INFO_ENDPOINT,
        LOGIN_ENDPOINT,
        ROOM_INFO_ENDPOINT,
    ]


async def test_http_401_twice_is_auth_error() -> None:
    client, _ = make_client({ROOM_INFO_ENDPOINT: [FakeResponse(401)]})

    with pytest.raises(NormanBlindsAuthError):
        await client.async_get_room_info()


async def test_error_minus_2_relogs_in_and_retries() -> None:
    client, session = make_client({ROOM_INFO_ENDPOINT: [{"error": -2}, {"rooms": ROOMS}]})

    assert await client.async_get_room_info() == ROOMS
    assert session.endpoints().count(LOGIN_ENDPOINT) == 2


async def test_error_minus_2_twice_is_api_error_not_auth_error() -> None:
    client, _ = make_client({ROOM_INFO_ENDPOINT: [{"error": -2}]})

    with pytest.raises(NormanBlindsApiError) as err:
        await client.async_get_room_info()
    assert not isinstance(err.value, NormanBlindsAuthError)


async def test_other_gateway_error_is_not_retried() -> None:
    client, session = make_client({ROOM_INFO_ENDPOINT: [{"error": -5}]})

    with pytest.raises(NormanBlindsApiError):
        await client.async_get_room_info()
    assert session.endpoints().count(ROOM_INFO_ENDPOINT) == 1


async def test_malformed_payload_relogs_in_once() -> None:
    client, session = make_client({WINDOW_INFO_ENDPOINT: [{"oops": 1}, {"windows": WINDOWS}]})

    assert await client.async_get_window_info() == WINDOWS
    assert session.endpoints().count(LOGIN_ENDPOINT) == 2

    client, _ = make_client({WINDOW_INFO_ENDPOINT: [{"oops": 1}]})
    with pytest.raises(NormanBlindsApiError):
        await client.async_get_window_info()


# --- transient login failures (the hub's scheduled jobs) ------------------------


@pytest.mark.parametrize(
    "transient",
    [
        FakeResponse(500),
        FakeResponse(503),
        {"errorCode": -15},
        {"errorCode": "-12"},
        {"errorCode": -13},
        ClientConnectionError(),
        asyncio.TimeoutError(),
    ],
    ids=[
        "http500",
        "http503",
        "errorCode-15",
        "errorCode-12-str",
        "errorCode-13",
        "connection",
        "timeout",
    ],
)
async def test_transient_login_failure_is_retried(transient: Any) -> None:
    client, session = make_client({LOGIN_ENDPOINT: [transient, LOGIN_OK]})

    assert await client.async_get_room_info() == ROOMS
    assert session.endpoints().count(LOGIN_ENDPOINT) == 2


@pytest.mark.parametrize(
    ("transient", "expected"),
    [
        (FakeResponse(500), ClientResponseError),
        ({"errorCode": -15}, NormanBlindsGatewayBusyError),
    ],
    ids=["http500", "errorCode-15"],
)
async def test_persistent_transient_login_failure_is_never_auth_error(
    transient: Any, expected: type[Exception]
) -> None:
    client, session = make_client({LOGIN_ENDPOINT: [transient]})

    with pytest.raises(expected) as err:
        await client.async_get_room_info()
    assert not isinstance(err.value, NormanBlindsAuthError)
    assert session.endpoints().count(LOGIN_ENDPOINT) == LOGIN_ATTEMPTS


@pytest.mark.parametrize(
    "rejected",
    [FakeResponse(401), FakeResponse(403), {"errorCode": -1}, {"errorCode": "-1"}],
    ids=["http401", "http403", "errorCode-1", "errorCode-1-str"],
)
async def test_rejected_login_is_auth_error_without_retry(rejected: Any) -> None:
    client, session = make_client({LOGIN_ENDPOINT: [rejected]})

    with pytest.raises(NormanBlindsAuthError):
        await client.async_get_room_info()
    assert session.endpoints() == [LOGIN_ENDPOINT]


async def test_http_4xx_login_is_not_retried() -> None:
    client, session = make_client({LOGIN_ENDPOINT: [FakeResponse(404)]})

    with pytest.raises(ClientResponseError):
        await client.async_get_room_info()
    assert session.endpoints() == [LOGIN_ENDPOINT]


# --- combined state -------------------------------------------------------------


async def test_combined_state_merges_windows_with_rooms() -> None:
    orphan = {"Id": 99, "Name": "Orphan", "RId": 1, "position": 0}
    client, _ = make_client({WINDOW_INFO_ENDPOINT: [{"windows": [*WINDOWS, orphan]}]})

    state = await client.async_get_combined_state()

    assert state["rooms"] == ROOMS
    by_id = {item["window"]["Id"]: item for item in state["windows"]}
    assert by_id[15566]["room"]["Id"] == STUDY_ID
    assert by_id[15566]["suggested_area"] == "Study"
    assert by_id[20001]["suggested_area"] == "Living Room"
    assert by_id[99]["room"] is None
    assert by_id[99]["suggested_area"] is None


async def test_combined_state_matches_room_by_rid_only() -> None:
    window = {"Id": 1, "RId": STUDY_ID, "position": 0}
    client, _ = make_client({WINDOW_INFO_ENDPOINT: [{"windows": [window]}]})

    state = await client.async_get_combined_state()

    assert state["windows"][0]["suggested_area"] == "Study"


# --- commands ---------------------------------------------------------------


async def test_window_position_payload() -> None:
    client, session = make_client({})

    await client.async_set_window_position(15566, 37)

    assert session.payloads(REMOTE_CONTROL_ENDPOINT) == [
        {"type": "window", "id": 15566, "action": 37, "model": 1}
    ]


async def test_room_position_payload_uses_lid_3() -> None:
    client, session = make_client({})

    await client.async_set_room_position(STUDY_ID, 50)

    assert session.payloads(REMOTE_CONTROL_ENDPOINT) == [
        {"type": "level", "Lid": 3, "id": STUDY_ID, "action": 50, "model": 1}
    ]


# This hub: each blind is in Left, Middle or Right, and every blind is in All.
LEFT, MIDDLE, RIGHT = [1, 0, 0, 1, 0], [0, 1, 0, 1, 0], [0, 0, 1, 1, 0]


@pytest.mark.parametrize(
    ("levels", "lid"),
    [
        ([LEFT, MIDDLE, RIGHT], 3),  # slot 3 holds every blind
        ([LEFT], 3),  # a lone blind: slots 0 and 3 both hold it; prefer 3
        ([[1, 1, 0, 0, 0], [1, 0, 1, 0, 0]], 0),  # only slot 0 holds both
        ([[1, 0, 0, 0, 0], [0, 1, 0, 0, 0]], 9),  # no slot holds both: ALL
        ([LEFT, [0, 0, 0, 0, 0]], 9),  # a blind in no group
        ([LEFT, None], 3),  # missing group data: as before v0.4.2
        ([], 3),
    ],
)
def test_room_lid(levels: list[Any], lid: int) -> None:
    windows = [{"Id": n} if level is None else {"Id": n, "level": level} for n, level in enumerate(levels)]
    assert room_lid(windows) == lid


def _windows_with_levels(study_levels: list[list[int]]) -> list[dict[str, Any]]:
    """The fixture blinds, with group data; the Study's from study_levels."""

    windows = [dict(window) for window in WINDOWS]
    study = [window for window in windows if window["RId"] == STUDY_ID]
    for window, level in zip(study, study_levels, strict=True):
        window["level"] = level
    for window in windows:
        window.setdefault("level", LEFT)
    return windows


async def test_room_position_uses_the_slot_holding_every_blind() -> None:
    windows = _windows_with_levels([[1, 0, 1, 0, 0], [0, 0, 1, 0, 1]])  # both in slot 2
    client, session = make_client({WINDOW_INFO_ENDPOINT: [{"totalWindow": 3, "windows": windows}]})
    await client.async_get_combined_state()

    await client.async_set_room_position(STUDY_ID, 50)

    assert session.payloads(REMOTE_CONTROL_ENDPOINT)[-1]["Lid"] == 2


async def test_room_position_without_an_all_slot_uses_lid_9() -> None:
    windows = _windows_with_levels([[1, 0, 0, 0, 0], [0, 1, 0, 0, 0]])
    client, session = make_client({WINDOW_INFO_ENDPOINT: [{"totalWindow": 3, "windows": windows}]})
    await client.async_get_combined_state()

    await client.async_set_room_position(STUDY_ID, 50)

    assert session.payloads(REMOTE_CONTROL_ENDPOINT)[-1] == {
        "type": "level", "Lid": 9, "id": STUDY_ID, "action": 50, "model": 1
    }


async def test_favorite_not_recorded_without_an_all_slot() -> None:
    windows = _windows_with_levels([[1, 0, 0, 0, 0], [0, 1, 0, 0, 0]])
    client, session = make_client({WINDOW_INFO_ENDPOINT: [{"totalWindow": 3, "windows": windows}]})
    await client.async_get_combined_state()

    await client.async_room_favorite(STUDY_ID, 65, record_delay=0)
    await _drain()

    # Lid 9 doesn't write positions, so only the hub's Favorite is sent.
    assert session.payloads(REMOTE_CONTROL_ENDPOINT) == [
        {"type": "Favorite", "action": 2, "id": STUDY_ID}
    ]
    assert client._pending_records == {}


@pytest.mark.parametrize("position", [-1, 1, 49, 101])
async def test_unsupported_positions_are_rejected(position: int) -> None:
    client, session = make_client({})

    with pytest.raises(NormanBlindsApiError):
        await client.async_set_window_position(15566, position)
    with pytest.raises(NormanBlindsApiError):
        await client.async_set_room_position(STUDY_ID, position)
    with pytest.raises(NormanBlindsApiError):
        await client.async_room_favorite(STUDY_ID, position)
    assert session.calls == []


@pytest.mark.parametrize(
    ("preset", "command"),
    [("view", "fullopen"), ("privacy", "fullclose"), ("favorite", "Favorite"), ("VIEW", "fullopen")],
)
async def test_room_preset_payload(preset: str, command: str) -> None:
    client, session = make_client({})

    await client.async_set_room_preset(STUDY_ID, preset)

    assert session.payloads(REMOTE_CONTROL_ENDPOINT) == [
        {"type": command, "action": 2, "id": STUDY_ID}
    ]


async def test_unknown_preset_is_rejected() -> None:
    client, session = make_client({})

    with pytest.raises(NormanBlindsApiError):
        await client.async_set_room_preset(STUDY_ID, "party")
    assert session.calls == []


# --- Favorite: the hub's Favorite, then record the position ---------------------


async def _drain() -> None:
    """Let pending record tasks run to completion."""

    for _ in range(5):
        await asyncio.sleep(0)


async def test_favorite_sends_favorite_then_records_position() -> None:
    client, session = make_client({})

    await client.async_room_favorite(STUDY_ID, 65, record_delay=0)
    assert session.payloads(REMOTE_CONTROL_ENDPOINT) == [
        {"type": "Favorite", "action": 2, "id": STUDY_ID}
    ]

    await _drain()
    assert session.payloads(REMOTE_CONTROL_ENDPOINT)[1] == {
        "type": "level",
        "Lid": 3,
        "id": STUDY_ID,
        "action": 65,
        "model": 1,
    }
    assert client._pending_records == {}


@pytest.mark.parametrize(
    "follow_up",
    [
        lambda client: client.async_set_room_position(STUDY_ID, 100),
        lambda client: client.async_set_room_preset(STUDY_ID, "privacy"),
        lambda client: client.async_set_window_position(15566, 0),
    ],
    ids=["room-position", "room-preset", "window-position"],
)
async def test_later_command_cancels_favorite_record(follow_up: Any) -> None:
    client, session = make_client({})

    await client.async_room_favorite(STUDY_ID, 65, record_delay=60)
    task = client._pending_records[str(STUDY_ID)]
    await follow_up(client)
    await _drain()

    assert task.cancelled()
    assert client._pending_records == {}
    actions = [p.get("action") for p in session.payloads(REMOTE_CONTROL_ENDPOINT)]
    assert 65 not in actions


async def test_command_to_another_room_keeps_favorite_record() -> None:
    client, _ = make_client({})

    await client.async_room_favorite(STUDY_ID, 65, record_delay=60)
    await client.async_set_room_position(6385, 100)

    task = client._pending_records[str(STUDY_ID)]
    assert not task.done()
    client.async_cancel_pending()
    await _drain()
    assert task.cancelled()


async def test_second_favorite_replaces_first_record() -> None:
    client, _ = make_client({})

    await client.async_room_favorite(STUDY_ID, 65, record_delay=60)
    first = client._pending_records[str(STUDY_ID)]
    await client.async_room_favorite(STUDY_ID, 50, record_delay=60)
    await _drain()

    assert first.cancelled()
    assert client._pending_records[str(STUDY_ID)] is not first
    client.async_cancel_pending()
    await _drain()


async def test_failed_record_step_is_swallowed() -> None:
    client, _ = make_client({REMOTE_CONTROL_ENDPOINT: [{"errorCode": 0}, {"error": -5}]})

    await client.async_room_favorite(STUDY_ID, 65, record_delay=0)
    await _drain()

    assert client._pending_records == {}


# --- hub identity ------------------------------------------------------------


async def test_wrong_hub_is_refused_before_any_request() -> None:
    client, session = make_client({LOGIN_ENDPOINT: [{"errorCode": 0, "hubId": "OTHER_HUB"}]})
    client.expected_hub_id = HUB_ID

    with pytest.raises(NormanBlindsWrongHubError) as err:
        await client.async_set_window_position(15566, 37)
    assert not isinstance(err.value, NormanBlindsAuthError)
    # Not retried, and nothing but the login reached the hub.
    assert session.endpoints() == [LOGIN_ENDPOINT]
    assert client.gateway_info == {}


async def test_expected_hub_is_accepted() -> None:
    client, _ = make_client({})
    client.expected_hub_id = HUB_ID

    assert await client.async_get_room_info() == ROOMS


async def test_hub_without_hub_id_is_accepted() -> None:
    client, _ = make_client({LOGIN_ENDPOINT: [{"errorCode": 0}]})
    client.expected_hub_id = HUB_ID

    assert await client.async_get_room_info() == ROOMS


@pytest.mark.parametrize(
    ("info", "expected"),
    [({"hubId": "MBAHUB_FAE224"}, "MBAHUB_FAE224"), ({"hubId": " x "}, "x"), ({"hubId": ""}, None), ({}, None)],
)
def test_hub_id_from(info: dict[str, Any], expected: str | None) -> None:
    assert hub_id_from(info) == expected


# --- blind status (search) ---------------------------------------------------

SEARCH_REPLY = {**WINDOWS[0], "battery": "80", "Rssi": 86, "groupId": 0, "scenes": []}


async def test_search_window_returns_the_motor_record() -> None:
    client, session = make_client({REMOTE_CONTROL_ENDPOINT: [SEARCH_REPLY]})

    assert await client.async_search_window(15566) == SEARCH_REPLY

    assert session.payloads(REMOTE_CONTROL_ENDPOINT) == [
        {"type": "search", "id": 15566, "action": 1}
    ]
    # Longer than the hub's own ~9 s wait for the motor.
    assert session.timeouts[-1].total == 20


async def test_search_timeout_is_a_command_error() -> None:
    client, _ = make_client({REMOTE_CONTROL_ENDPOINT: [{"search": "search timeout"}]})

    with pytest.raises(NormanBlindsCommandError, match="didn't answer"):
        await client.async_search_window(43830)


@pytest.mark.parametrize("reply", [{"errorCode": 0}, "OK"])
async def test_search_unexpected_reply_is_an_error(reply: Any) -> None:
    client, _ = make_client({REMOTE_CONTROL_ENDPOINT: [reply]})

    with pytest.raises(NormanBlindsApiError):
        await client.async_search_window(15566)


async def test_search_keeps_its_timeout_after_relogin() -> None:
    client, session = make_client(
        {REMOTE_CONTROL_ENDPOINT: [FakeResponse(401), SEARCH_REPLY]}
    )

    await client.async_search_window(15566)

    remote = [
        timeout
        for (endpoint, _), timeout in zip(session.calls, session.timeouts)
        if endpoint == REMOTE_CONTROL_ENDPOINT
    ]
    assert [timeout.total for timeout in remote] == [20, 20]


async def test_search_doesnt_cancel_a_favorite_record() -> None:
    client, _ = make_client({})
    client._cancel_pending_record = MagicMock()  # type: ignore[method-assign]
    client._session._responses[REMOTE_CONTROL_ENDPOINT] = [SEARCH_REPLY]

    await client.async_search_window(15566)

    client._cancel_pending_record.assert_not_called()


# --- rejected commands -------------------------------------------------------


@pytest.mark.parametrize("reply", [{}, {"errorCode": 0}, {"errorCode": "0"}, "OK"])
async def test_accepted_command(reply: Any) -> None:
    client, _ = make_client({REMOTE_CONTROL_ENDPOINT: [reply]})

    await client.async_set_window_position(15566, 37)


@pytest.mark.parametrize("code", [-1, -5, "-7"])
async def test_rejected_command_raises(code: Any) -> None:
    client, session = make_client({REMOTE_CONTROL_ENDPOINT: [{"errorCode": code}]})

    with pytest.raises(NormanBlindsCommandError):
        await client.async_set_room_position(STUDY_ID, 50)
    assert session.endpoints().count(REMOTE_CONTROL_ENDPOINT) == 1


async def test_rejected_session_on_command_relogs_in_once() -> None:
    client, session = make_client(
        {REMOTE_CONTROL_ENDPOINT: [{"errorCode": -13}, {"errorCode": 0}]}
    )

    await client.async_set_room_preset(STUDY_ID, "view")
    assert session.endpoints().count(LOGIN_ENDPOINT) == 2
    assert session.endpoints().count(REMOTE_CONTROL_ENDPOINT) == 2

    client, _ = make_client({REMOTE_CONTROL_ENDPOINT: [{"errorCode": -13}]})
    with pytest.raises(NormanBlindsCommandError):
        await client.async_set_room_preset(STUDY_ID, "view")


async def test_rejected_favorite_schedules_no_record() -> None:
    client, _ = make_client({REMOTE_CONTROL_ENDPOINT: [{"errorCode": -5}]})

    with pytest.raises(NormanBlindsCommandError):
        await client.async_room_favorite(STUDY_ID, 65, record_delay=0)
    assert client._pending_records == {}


# --- one request at a time -------------------------------------------------------


async def test_requests_never_overlap() -> None:
    """Concurrent callers (poll, command, search) reach the hub one at a time."""

    client, session = make_client({})
    active = 0
    most = 0
    real_post = session.post

    class Tracked(FakeResponse):
        async def __aenter__(self) -> FakeResponse:
            nonlocal active, most
            active += 1
            most = max(most, active)
            await asyncio.sleep(0.01)
            return self

        async def __aexit__(self, *args: Any) -> None:
            nonlocal active
            active -= 1

    def post(url: str, json: dict[str, Any], timeout: Any = None) -> FakeResponse:
        answer = real_post(url, json, timeout)
        tracked = Tracked(answer.status, answer._body)  # noqa: SLF001
        return tracked

    session.post = post  # type: ignore[method-assign]
    await client._login()  # noqa: SLF001
    await asyncio.gather(
        client.async_get_combined_state(),
        client.async_set_window_position(15566, 37),
        client.async_get_window_info(),
    )
    assert most == 1
