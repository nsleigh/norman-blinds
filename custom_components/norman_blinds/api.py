"""API client for the Norman Blinds gateway."""
from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import (
    ClientConnectionError,
    ClientResponseError,
    ClientSession,
    ClientTimeout,
    CookieJar,
)

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import (
    ALLOWED_POSITIONS,
    DEFAULT_APP_VERSION,
    FAVORITE_RECORD_DELAY,
    DEFAULT_REQUEST_TIMEOUT,
    SEARCH_REQUEST_TIMEOUT,
    LOGGER,
    LOGIN_ATTEMPTS,
    LOGIN_ENDPOINT,
    LOGIN_RETRY_DELAY,
    REMOTE_CONTROL_ENDPOINT,
    REMOTE_CONTROL_MODEL,
    ROOM_PRESETS,
    ROOM_ALL_LID,
    ROOM_DEFAULT_LID,
    ROOM_INFO_ENDPOINT,
    AUTH_LOGIN_ERROR_CODES,
    WINDOW_INFO_ENDPOINT,
)


class NormanBlindsApiError(Exception):
    """Base class for Norman Blinds errors."""


class NormanBlindsAuthError(NormanBlindsApiError):
    """Raised when authentication fails."""


class NormanBlindsGatewayBusyError(NormanBlindsApiError):
    """Raised when the gateway temporarily refuses login (e.g. during a scheduled job)."""


class NormanBlindsWrongHubError(NormanBlindsApiError):
    """Raised when a different hub (by hubId) answers at the configured address."""


class NormanBlindsCommandError(NormanBlindsApiError):
    """Raised when the gateway rejects a RemoteControl command (nonzero errorCode)."""


class NormanBlindsNoAnswerError(NormanBlindsCommandError):
    """Raised when the hub asked a blind for its status and the motor didn't answer."""


@callback
def async_create_hub_session(hass: HomeAssistant, *, auto_cleanup: bool = True) -> ClientSession:
    """Return a web session for one client, so its login cookie is shared with nothing else.

    unsafe=True keeps cookies from a hub addressed by IP, which aiohttp otherwise drops.
    With auto_cleanup=False the caller must detach() the session when done.
    """

    return async_create_clientsession(
        hass, auto_cleanup=auto_cleanup, cookie_jar=CookieJar(unsafe=True)
    )


class NormanBlindsApiClient:
    """Thin async client for the local Norman gateway."""

    def __init__(self, session: ClientSession, host: str, password: str) -> None:
        self._session = session
        self._host = host.rstrip("/")
        self._password = password
        self._login_lock = asyncio.Lock()
        # One hub request at a time: the hub's web server handles requests
        # one by one and has been seen to wedge (HTTP 500 until power-cycled).
        # Taken before the login lock, never inside it.
        self._request_lock = asyncio.Lock()
        self._logged_in = False
        self._app_version = DEFAULT_APP_VERSION
        self._gateway_info: dict[str, Any] = {}
        self._timeout = ClientTimeout(total=DEFAULT_REQUEST_TIMEOUT)
        # The hubId this client must be talking to; None skips the check.
        self.expected_hub_id: str | None = None
        # Delayed "record the favourite position" steps, keyed by room id.
        self._pending_records: dict[str, asyncio.Task[None]] = {}
        # The Lid that moves each whole room (see room_lid), keyed by room id,
        # from the last combined state.
        self._room_lids: dict[str, int] = {}

    @property
    def base_url(self) -> str:
        """Return the base URL for the gateway, defaulting to http."""

        if self._host.startswith("http://") or self._host.startswith("https://"):
            return self._host
        return f"http://{self._host}"

    def _build_url(self, endpoint: str) -> str:
        """Return a full URL for the provided endpoint."""

        if endpoint.startswith("http://") or endpoint.startswith("https://"):
            return endpoint
        if endpoint.startswith("/"):
            return f"{self.base_url}{endpoint}"
        return f"{self.base_url}/{endpoint}"

    async def _login(self, *, force: bool = False) -> None:
        """Authenticate and persist cookies for subsequent requests."""

        async with self._login_lock:
            if self._logged_in and not force:
                return

            # A forced login means the current session is known to be dead; don't
            # reuse it if this login fails.
            self._logged_in = False

            for attempt in range(1, LOGIN_ATTEMPTS + 1):
                try:
                    await self._post_login()
                    return
                except ClientResponseError as err:
                    if err.status < 500 or attempt == LOGIN_ATTEMPTS:
                        raise
                    LOGGER.debug(
                        "Login attempt %s/%s failed with HTTP %s, retrying in %ss",
                        attempt,
                        LOGIN_ATTEMPTS,
                        err.status,
                        LOGIN_RETRY_DELAY,
                    )
                except (
                    ClientConnectionError,
                    asyncio.TimeoutError,
                    NormanBlindsGatewayBusyError,
                ) as err:
                    if attempt == LOGIN_ATTEMPTS:
                        raise
                    LOGGER.debug(
                        "Login attempt %s/%s failed (%r), retrying in %ss",
                        attempt,
                        LOGIN_ATTEMPTS,
                        err,
                        LOGIN_RETRY_DELAY,
                    )
                await asyncio.sleep(LOGIN_RETRY_DELAY)

    async def _post_login(self) -> None:
        """Send a single login request. Caller must hold the login lock."""

        url = self._build_url(LOGIN_ENDPOINT)
        payload: dict[str, Any] = {"password": self._password, "app_version": self._app_version}
        masked_payload = {**payload, "password": "***"}
        LOGGER.debug("Posting login payload to %s: %s", url, masked_payload)

        async with self._session.post(url, json=payload, timeout=self._timeout) as response:
            if response.status in (401, 403):
                raise NormanBlindsAuthError("Invalid credentials for Norman gateway")
            response.raise_for_status()
            login_data: Any | None = None
            try:
                login_data = await response.json(content_type=None)
            except Exception:  # pylint: disable=broad-except
                login_data = None

            # Never log the headers (they carry the session cookie) or the body.
            LOGGER.debug(
                "Login response status: %s, errorCode: %s",
                response.status,
                login_data.get("errorCode") if isinstance(login_data, dict) else None,
            )

            if isinstance(login_data, dict):
                error_code = login_data.get("errorCode", 0)
                if error_code not in (None, 0, "0"):
                    try:
                        is_auth_failure = int(error_code) in AUTH_LOGIN_ERROR_CODES
                    except (TypeError, ValueError):
                        is_auth_failure = False
                    if is_auth_failure:
                        raise NormanBlindsAuthError(
                            f"Login rejected, errorCode: {error_code}"
                        )
                    # Any other nonzero code: assume the hub is transiently busy
                    # (scheduled job, overloaded CGI) and let the caller ride it out.
                    raise NormanBlindsGatewayBusyError(
                        f"Gateway busy, login errorCode: {error_code}"
                    )
                gateway_info = {
                    "hubName": login_data.get("hubName"),
                    "hubId": login_data.get("hubId"),
                    "swVer": login_data.get("swVer"),
                }
                reported = hub_id_from(gateway_info)
                if (
                    self.expected_hub_id is not None
                    and reported is not None
                    and reported != self.expected_hub_id
                ):
                    # Don't use the session: no data is read and no command is sent
                    # to a hub other than the configured one.
                    raise NormanBlindsWrongHubError(
                        f"A different Norman hub ({reported}) answered at {self._host}; "
                        f"expected {self.expected_hub_id}"
                    )
                self._gateway_info = gateway_info

            self._logged_in = True
            LOGGER.debug(
                "Login succeeded with app_version %s, session cookie jar keys: %s",
                self._app_version,
                list(response.cookies.keys()),
            )

    async def _ensure_login(self) -> None:
        """Log in if we do not already have cookies."""

        if not self._logged_in:
            await self._login()

    async def _relogin(self) -> None:
        """Force a fresh login, between other hub requests."""

        async with self._request_lock:
            await self._login(force=True)

    async def _request(
        self,
        endpoint: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: ClientTimeout | None = None,
    ) -> Any:
        """POST to the gateway, one request at a time."""

        async with self._request_lock:
            return await self._request_locked(endpoint, payload, timeout=timeout)

    async def _request_locked(
        self,
        endpoint: str,
        payload: dict[str, Any] | None = None,
        *,
        allow_reauth: bool = True,
        allow_retry: bool = True,
        timeout: ClientTimeout | None = None,
    ) -> Any:
        """POST to the gateway, refreshing authentication on 401.

        Caller must hold the request lock.
        """

        await self._ensure_login()
        url = self._build_url(endpoint)
        LOGGER.debug(
            "Posting to %s with payload %s",
            url,
            payload or {},
        )

        async with self._session.post(
            url, json=payload or {}, timeout=timeout or self._timeout
        ) as response:
            body_text = await response.text()
            # Never log the headers (they carry the session cookie) or the body.
            LOGGER.debug("Response status for %s: %s", endpoint, response.status)
            if response.status == 401:
                LOGGER.info("Session expired, retrying login")
                if not allow_reauth:
                    raise NormanBlindsAuthError("Authentication failed after retry")
                await self._login(force=True)
                return await self._request_locked(
                    endpoint, payload, allow_reauth=False, allow_retry=allow_retry, timeout=timeout
                )

            response.raise_for_status()
            try:
                data = await response.json(content_type=None)
            except Exception as err:  # pylint: disable=broad-except
                LOGGER.debug(
                    "Failed to parse JSON for %s, returning raw text. Error: %s",
                    endpoint,
                    err,
                )
                data = body_text

            if isinstance(data, dict):
                LOGGER.debug(
                    "Response from %s: error: %s, errorCode: %s",
                    endpoint,
                    data.get("error"),
                    data.get("errorCode"),
                )

            # Some gateway endpoints return {"error": -2} when auth expires without an HTTP 401.
            if isinstance(data, dict) and "error" in data:
                error_code = data.get("error")
                LOGGER.warning("Gateway returned error code %s for %s", error_code, endpoint)
                if str(error_code) == "-2" and allow_retry:
                    LOGGER.info("Retrying %s after forced login due to gateway error code -2", endpoint)
                    await self._login(force=True)
                    return await self._request_locked(
                        endpoint,
                        payload,
                        allow_reauth=False,
                        allow_retry=False,
                        timeout=timeout,
                    )
                raise NormanBlindsApiError(f"Gateway returned error code {error_code} for {endpoint}")

            # RemoteControl is fire-and-forget: no errorCode (or 0) means accepted,
            # anything else means the hub rejected the command.
            if endpoint == REMOTE_CONTROL_ENDPOINT and isinstance(data, dict):
                error_code = data.get("errorCode")
                if error_code not in (None, 0, "0"):
                    if str(error_code) == "-13" and allow_retry:
                        # Session rejected: log in again and retry once.
                        LOGGER.info("Retrying %s after forced login due to errorCode -13", endpoint)
                        await self._login(force=True)
                        return await self._request_locked(
                            endpoint,
                            payload,
                            allow_reauth=False,
                            allow_retry=False,
                            timeout=timeout,
                        )
                    LOGGER.warning(
                        "Gateway rejected command %s with errorCode %s", payload, error_code
                    )
                    raise NormanBlindsCommandError(
                        f"Hub rejected the command (errorCode {error_code})"
                    )
            return data

    async def async_get_room_info(self, *, allow_retry: bool = True) -> list[dict[str, Any]]:
        """Return rooms from the gateway."""

        payload = await self._request(ROOM_INFO_ENDPOINT)
        if isinstance(payload, dict):
            rooms = payload.get("rooms")
        else:
            rooms = payload

        if not isinstance(rooms, list):
            LOGGER.debug("Unexpected room payload type: %s", type(rooms).__name__)
            if allow_retry:
                LOGGER.info("Retrying room fetch after forcing login due to malformed payload")
                await self._relogin()
                return await self.async_get_room_info(allow_retry=False)
            raise NormanBlindsApiError("Malformed room data from gateway")
        return rooms

    async def async_get_window_info(self, *, allow_retry: bool = True) -> list[dict[str, Any]]:
        """Return windows from the gateway."""

        payload = await self._request(WINDOW_INFO_ENDPOINT)
        if isinstance(payload, dict):
            windows = payload.get("windows")
        else:
            windows = payload

        if not isinstance(windows, list):
            LOGGER.debug("Unexpected window payload type: %s", type(windows).__name__)
            if allow_retry:
                LOGGER.info("Retrying window fetch after forcing login due to malformed payload")
                await self._relogin()
                return await self.async_get_window_info(allow_retry=False)
            raise NormanBlindsApiError("Malformed window data from gateway")
        return windows

    async def async_get_combined_state(self) -> dict[str, Any]:
        """Return windows merged with their rooms and suggested areas."""

        rooms = await self.async_get_room_info()
        windows = await self.async_get_window_info()

        room_index = {
            room.get("roomId") or room.get("id") or room.get("Id"): room for room in rooms
        }
        combined: list[dict[str, Any]] = []

        for window in windows:
            room_id = (
                window.get("roomId")
                or window.get("room_id")
                or window.get("room")
                or window.get("RId")
            )
            room = room_index.get(room_id)
            suggested_area = (
                room.get("roomName") or room.get("name") or room.get("Name") if room else None
            )

            combined.append(
                {
                    "window": window,
                    "room": room,
                    "room_name": suggested_area,
                    "suggested_area": suggested_area,
                }
            )

        members: dict[str, list[dict[str, Any]]] = {}
        for item in combined:
            window = item["window"]
            room_id = (
                window.get("roomId")
                or window.get("room_id")
                or window.get("room")
                or window.get("RId")
            )
            if room_id is not None:
                members.setdefault(str(room_id), []).append(window)
        self._room_lids = {room_id: room_lid(windows) for room_id, windows in members.items()}

        return {"rooms": rooms, "windows": combined}

    def room_lid(self, room_id: int | str) -> int:
        """Return the Lid that moves the whole room (see room_lid())."""

        return self._room_lids.get(str(room_id), ROOM_DEFAULT_LID)

    def _cancel_pending_record(self, room_id: int | str | None = None) -> None:
        """Cancel a pending favourite record step (for one room, or all)."""

        keys = list(self._pending_records) if room_id is None else [str(room_id)]
        for key in keys:
            task = self._pending_records.pop(key, None)
            if task is not None and not task.done():
                task.cancel()

    def async_cancel_pending(self) -> None:
        """Cancel every pending favourite record step (e.g. on unload)."""

        self._cancel_pending_record()

    async def async_search_window(self, window_id: int | str) -> dict[str, Any]:
        """Ask one blind for its status (the app's single-blind battery check).

        The motor replies with a getWindowInfo-style record and the hub stores
        its readings (battery, Rssi, temp, solar). The blind doesn't move, so
        this doesn't cancel a pending favourite record step.
        """

        payload: dict[str, Any] = {"type": "search", "id": window_id, "action": 1}
        data = await self._request(
            REMOTE_CONTROL_ENDPOINT,
            payload,
            timeout=ClientTimeout(total=SEARCH_REQUEST_TIMEOUT),
        )
        if isinstance(data, dict) and "search" in data:
            raise NormanBlindsNoAnswerError(
                f"The blind didn't answer the hub ({data['search']})"
            )
        if not isinstance(data, dict) or "battery" not in data:
            raise NormanBlindsApiError(f"Unexpected reply to a blind status request: {data}")
        return data

    async def async_set_window_position(self, window_id: int | str, position: int) -> Any:
        """Send a position command to a specific blind."""

        # The window's room isn't known here, so cancel all pending records:
        # a delayed record step must never move a blind the user just moved.
        self._cancel_pending_record()

        if position not in ALLOWED_POSITIONS:
            raise NormanBlindsApiError(
                f"Invalid position {position}; supported values: {ALLOWED_POSITIONS}"
            )

        payload: dict[str, Any] = {
            "type": "window",
            "id": window_id,
            "action": position,
            "model": REMOTE_CONTROL_MODEL,
        }
        return await self._request(REMOTE_CONTROL_ENDPOINT, payload)

    async def async_set_room_position(self, room_id: int | str, position: int) -> Any:
        """Send a position command to all blinds in a room.

        ``Lid`` is the room's group slot that holds every blind, or the
        remote's ALL (9) when there isn't one; see room_lid().
        """

        self._cancel_pending_record(room_id)
        return await self._send_room_position(room_id, position)

    async def _send_room_position(self, room_id: int | str, position: int) -> Any:
        """Send the room position command without touching pending records."""

        if position not in ALLOWED_POSITIONS:
            raise NormanBlindsApiError(
                f"Invalid position {position}; supported values: {ALLOWED_POSITIONS}"
            )

        payload: dict[str, Any] = {
            "type": "level",
            "Lid": self.room_lid(room_id),
            "id": room_id,
            "action": position,
            "model": REMOTE_CONTROL_MODEL,
        }
        return await self._request(REMOTE_CONTROL_ENDPOINT, payload)

    async def async_set_room_preset(self, room_id: int | str, preset: str) -> Any:
        """Send a preset command (view/privacy/favorite) to a room."""

        command = ROOM_PRESETS.get(preset.lower())
        if command is None:
            raise NormanBlindsApiError(f"Unknown preset '{preset}'. Allowed: {list(ROOM_PRESETS)}")

        self._cancel_pending_record(room_id)

        payload: dict[str, Any] = {
            "type": command,
            "action": 2,
            "id": room_id,
        }
        return await self._request(REMOTE_CONTROL_ENDPOINT, payload)

    async def async_room_favorite(
        self,
        room_id: int | str,
        record_position: int,
        record_delay: float = FAVORITE_RECORD_DELAY,
    ) -> Any:
        """Send the hub's Favorite, then record the position once the blinds stop.

        The hub's Favorite reaches every motor (it doesn't depend on the room's
        group membership) but doesn't update the hub's stored positions. After
        ``record_delay`` seconds a room position command to ``record_position``
        makes the hub record it. Any later command to this room, or any
        single-blind command, cancels the record step.
        """

        if record_position not in ALLOWED_POSITIONS:
            raise NormanBlindsApiError(
                f"Invalid position {record_position}; supported values: {ALLOWED_POSITIONS}"
            )

        result = await self.async_set_room_preset(room_id, "favorite")
        key = str(room_id)

        if self.room_lid(room_id) == ROOM_ALL_LID:
            # No group slot holds every blind, and Lid 9 doesn't write
            # positions, so a record step would only resend the move.
            LOGGER.debug(
                "Not recording the favourite for room %s: no group holds every blind",
                room_id,
            )
            return result

        async def _record() -> None:
            try:
                await asyncio.sleep(record_delay)
                await self._send_room_position(room_id, record_position)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # pylint: disable=broad-except
                LOGGER.warning(
                    "Couldn't record the favourite position for room %s: %s", room_id, err
                )
            finally:
                if self._pending_records.get(key) is task:
                    self._pending_records.pop(key, None)

        task = asyncio.get_running_loop().create_task(_record())
        self._pending_records[key] = task
        return result

    @property
    def gateway_info(self) -> dict[str, Any]:
        """Return cached gateway info from login."""

        return self._gateway_info


def room_lid(windows: list[dict[str, Any]]) -> int:
    """Return the Lid that moves every blind in a room.

    A blind's "level" lists the room's group slots it's in. A slot holding
    every blind moves the whole room and makes the hub write the position for
    all of them: prefer slot 3 ("All" on most hubs), then the lowest. With no
    such slot, Lid 9 (the remote's ALL) moves every blind, but positions only
    update as motors report back. Without any group data, slot 3, as before.
    """

    levels = [window.get("level") for window in windows]
    if not levels or not all(isinstance(level, list) and level for level in levels):
        return ROOM_DEFAULT_LID
    slots = range(min(len(level) for level in levels))
    shared = [slot for slot in slots if all(level[slot] == 1 for level in levels)]
    if not shared:
        return ROOM_ALL_LID
    return ROOM_DEFAULT_LID if ROOM_DEFAULT_LID in shared else shared[0]


def hub_id_from(gateway_info: dict[str, Any]) -> str | None:
    """Return the hub's stable id (GatewayLogin's hubId), or None if it has none."""

    value = gateway_info.get("hubId")
    if value is None:
        return None
    text = str(value).strip()
    return text or None
