"""Constants for the Norman Blinds integration."""

from datetime import timedelta
import logging

from homeassistant.const import CONF_HOST, CONF_PASSWORD

DOMAIN = "norman_blinds"
LOGGER = logging.getLogger(__package__)

DEFAULT_SCAN_INTERVAL = timedelta(seconds=30)
DEFAULT_REQUEST_TIMEOUT = 10
# A "search" (one blind's status) waits for the motor; the hub gives up after
# about 9 s and replies {"search": "search timeout"}, so allow longer than that.
SEARCH_REQUEST_TIMEOUT = 20
DEFAULT_REFRESH_DELAY = 5  # seconds delay before requesting refresh after a command
LOGIN_ATTEMPTS = 3  # total login attempts on 5xx/connection/timeout errors
LOGIN_RETRY_DELAY = 5  # seconds between login attempts
MAX_TOLERATED_UPDATE_FAILURES = 2  # consecutive failed polls served from cached data
# GatewayLogin errorCodes (with HTTP 200) that mean a genuine auth failure -- a
# wrong password. Disassembling the hub's cmd_agent (2026-12, see API.md) showed a
# password mismatch returns -1; the old assumption that -13 meant "rejected" was
# wrong -- -13 is "missing app_version" (we always send one) and -14/-16 are
# app-version/firmware-version mismatches, none of which a reauth prompt would fix.
# Every other nonzero login errorCode is treated as the hub being transiently busy
# (e.g. a scheduled job: -12, -15) and ridden out with cached data, rather than
# enumerating the transient codes the hub keeps inventing.
AUTH_LOGIN_ERROR_CODES: frozenset[int] = frozenset({-1})

DEFAULT_APP_VERSION = "2.11.21"
DEFAULT_PASSWORD = "123456789"

LOGIN_ENDPOINT = "/cgi-bin/cgi/GatewayLogin"
ROOM_INFO_ENDPOINT = "/cgi-bin/cgi/getRoomInfo"
WINDOW_INFO_ENDPOINT = "/cgi-bin/cgi/getWindowInfo"
REMOTE_CONTROL_ENDPOINT = "/cgi-bin/cgi/RemoteControl"

REMOTE_CONTROL_MODEL = 1
# "level" commands address one of the room's five groupname slots, which are the
# groups 1-5 on the room's Norman Dial remote (Lid = group - 1). A slot that
# contains every blind in the room moves the whole room, and the hub writes the
# commanded position for every blind in it straight away. On the author's hub
# that's slot 3 ("All"), but it depends on how the remote was set up, so the
# slot is worked out from each blind's "level" membership (room_lid()). When no
# slot holds every blind, Lid 9 (the remote's ALL) moves the whole room on any
# hub, but the hub only updates each blind's position when its motor reports
# back, which takes up to a minute or more, and never for a silent motor. With
# no group data at all, slot 3 is used, as before v0.4.2.
ROOM_DEFAULT_LID = 3
ROOM_ALL_LID = 9
ALLOWED_POSITIONS: tuple[int, ...] = (100, 81, 65, 50, 37, 25, 12, 0)
OPEN_POSITION = 37  # hub position that "open" moves to (63% in HA)

# Tilt shutters have their louvres open around the middle of the travel
# (OPEN_POSITION) and closed at both ends; covers in tilt rooms expose tilt
# instead of position. Which rooms are tilt is the CONF_TILT_ROOMS option (room
# ids as strings). Until it's set, rooms whose getRoomInfo "Style" is in
# TILT_ROOM_STYLES are tilt, as in the reference client, but Style isn't
# reliable: on the author's hub a Style 1 room has the same tilt shutters as a
# Style 13 one. Close goes to hub 0 for CLOSE_AT_0_STYLES and to hub 100
# otherwise. See "Room styles" in API.md.
CONF_TILT_ROOMS = "tilt_rooms"
TILT_ROOM_STYLES: frozenset[int] = frozenset({2, 3, 13})
CLOSE_AT_0_STYLES: frozenset[int] = frozenset({2, 3})
SOLAR_NO_READING = 65535  # 0xFFFF: the blind reports no solar reading

# The hub's own "Favorite" command moves every blind to the favourite stored in
# its motor, but doesn't record the new positions, so HA would show the old
# state. The Favorite button sends the hub's Favorite, waits for the blinds to
# stop, then sends a room position command (Lid 3) to this hub-scale position.
# The blinds are already there, so nothing moves; the hub just records it.
# 65 = 35% open, which matches the motors' favourite here.
CONF_FAVORITE_POSITION = "favorite_position"
DEFAULT_FAVORITE_POSITION = 65
FAVORITE_RECORD_DELAY = 20  # seconds between the hub's Favorite and recording it

# Daily check: once a day, ask every blind for its status (the hub's "search",
# which doesn't move it) so battery readings stay current and a motor the hub
# can't hear shows up as not responding. Off by default. Blinds are checked one
# at a time, DAILY_CHECK_SPACING seconds apart, starting at DAILY_CHECK_TIME
# (local), away from the hub's own busy times (02:10, 02:24, :08 past the hour
# from 05:00 to 09:00; see "Hub quirks" in API.md).
CONF_DAILY_CHECK = "daily_check"
DAILY_CHECK_TIME = (3, 30)
DAILY_CHECK_SPACING = 30

# Repair issues
ISSUE_BLIND_NOT_RESPONDING = "blind_not_responding"
ISSUE_HUB_EMPTY = "hub_empty"
README_NOT_REPORTING_URL = (
    "https://github.com/nsleigh/norman-blinds#a-blind-that-moves-but-never-reports"
)
README_LINKING_URL = "https://github.com/nsleigh/norman-blinds#linking-hub-to-blinds"

# Room preset commands
ROOM_PRESETS = {
    "view": "fullopen",      # open
    "privacy": "fullclose",  # closed
    "favorite": "Favorite",  # custom favorite position
}
