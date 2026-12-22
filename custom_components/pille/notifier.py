"""Push notifications through the Home Assistant companion app."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable, Iterable
import logging
from typing import Any

from homeassistant.core import HomeAssistant

from . import texts
from .const import ACTION_PREFIX
from .models import Person

_LOGGER = logging.getLogger(__name__)

VERB_TAKEN = "TAKEN"
VERB_SNOOZE = "SNOOZE"
VERB_SKIPPED = "SKIPPED"

VERB_ORDER_KNOWN = "ORDER_KNOWN"
VERB_ORDER_REQUESTED = "ORDER_REQUESTED"
VERB_ORDER_READY = "ORDER_READY"
VERB_ORDER_RECEIVED = "ORDER_RECEIVED"

QUIET_SECONDS = 30
PILLE_PAGE = "/config/integrations/integration/pille"


def button(verb: str, target: str, title: str) -> dict[str, str]:
    """Return a button that reports back to PILLE."""
    return {"action": f"{ACTION_PREFIX}:{verb}:{target}", "title": title}


def dose_buttons(dose_id: str) -> list[dict[str, str]]:
    """Return the buttons of a reminder."""
    return [
        button(VERB_TAKEN, dose_id, texts.BUTTON_TAKEN),
        button(VERB_SNOOZE, dose_id, texts.BUTTON_SNOOZE),
        button(VERB_SKIPPED, dose_id, texts.BUTTON_SKIPPED),
    ]


def open_button() -> dict[str, str]:
    """Return the button that opens PILLE in the app."""
    return {"action": "URI", "title": texts.BUTTON_VIEW, "uri": PILLE_PAGE}


def parse_action(action: Any) -> tuple[str, str] | None:
    """Split the action of a pressed button into verb and target."""
    if not isinstance(action, str):
        return None
    prefix, _, rest = action.partition(":")
    verb, _, dose_id = rest.partition(":")
    if prefix != ACTION_PREFIX or not dose_id:
        return None
    return verb, dose_id


class Notifier:
    """Send, replace and clear notifications.

    Messages to one phone keep their order, so a reminder can never overtake the
    message that clears it.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self._hass = hass
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def send(
        self,
        person: Person,
        text: texts.Text,
        tag: str,
        *,
        buttons: list[dict[str, str]] | None = None,
        loud: bool = False,
        quiet: bool = False,
        still_valid: Callable[[], bool] = lambda: True,
    ) -> None:
        """Send a notification to all phones of a person."""
        data: dict[str, Any] = {
            "tag": tag,
            "group": "pille",
            "channel": "alarm_stream" if loud else "PILLE",
            "importance": "high",
            "ttl": 0,
            "priority": "high",
            "visibility": "public" if person.show_on_lock_screen else "private",
        }
        if loud:
            data["push"] = {"sound": {"name": "default", "critical": 1, "volume": 1.0}}
        if quiet:
            # Makes no sound. Android removes it after a while, iOS cannot do that.
            data |= {
                "channel": "PILLE leise",
                "importance": "low",
                "timeout": QUIET_SECONDS,
                "push": {"interruption-level": "passive"},
            }
        if buttons:
            data["actions"] = buttons
        await self._send(
            person.notify,
            {"title": text.title, "message": text.message, "data": data},
            still_valid,
        )

    async def clear(self, person: Person, tag: str) -> None:
        """Remove a notification from all phones of a person."""
        await self._send(
            person.notify,
            {"message": "clear_notification", "data": {"tag": tag}},
            lambda: True,
        )

    async def _send(
        self,
        targets: Iterable[str],
        payload: dict[str, Any],
        still_valid: Callable[[], bool],
    ) -> None:
        await asyncio.gather(
            *(self._send_one(target, payload, still_valid) for target in targets)
        )

    async def _send_one(
        self, target: str, payload: dict[str, Any], still_valid: Callable[[], bool]
    ) -> None:
        async with self._locks[target]:
            if not still_valid():
                return
            try:
                await self._hass.services.async_call(
                    "notify", target, payload, blocking=True
                )
            except Exception as err:  # noqa: BLE001
                # Neither the target nor the error text: both can contain names.
                _LOGGER.warning(
                    "A push notification could not be sent (%s)", type(err).__name__
                )
