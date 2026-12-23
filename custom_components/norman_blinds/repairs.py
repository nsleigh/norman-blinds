"""Repair flows: ask a blind that didn't answer again, from its repair."""
from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import ClientError
import voluptuous as vol

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow, RepairsFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .api import NormanBlindsApiError, NormanBlindsNoAnswerError
from .const import DOMAIN, ISSUE_BLIND_NOT_RESPONDING


class BlindNotRespondingRepairFlow(RepairsFlow):
    """Ask the blind for its status again, like its Refresh battery button."""

    def __init__(self, entry_id: str, window_id: Any) -> None:
        """Start a flow for one blind of one hub."""

        super().__init__()
        self._entry_id = entry_id
        self._window_id = window_id

    async def async_step_init(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Show the confirm step (user_input here is the flow's init data)."""

        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Ask the blind again on submit; done once it answers."""

        errors: dict[str, str] = {}
        if user_input is not None:
            data = self.hass.data.get(DOMAIN, {}).get(self._entry_id)
            if not data:
                return self.async_abort(reason="not_loaded")
            coordinator = data["coordinator"]
            try:
                # Records the result: answering clears the issue, and not
                # answering raises it again.
                await coordinator.async_check_window(self._window_id)
            except NormanBlindsNoAnswerError:
                errors["base"] = "no_answer"
            except (NormanBlindsApiError, ClientError, asyncio.TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                await coordinator.async_request_refresh()
                return self.async_create_entry(data={})

        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders=issue.translation_placeholders if issue else None,
            errors=errors,
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Return the fix flow for a repair issue."""

    if issue_id.startswith(f"{ISSUE_BLIND_NOT_RESPONDING}_") and data:
        return BlindNotRespondingRepairFlow(str(data["entry_id"]), data["window_id"])
    return ConfirmRepairFlow()
