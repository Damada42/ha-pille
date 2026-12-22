"""Diagnostics without names, medication or times of intake."""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.core import HomeAssistant

from . import PilleConfigEntry
from .const import OPT_MAIL_SERVICE


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PilleConfigEntry
) -> dict[str, Any]:
    """Return numbers only."""
    manager = entry.runtime_data
    options = dict(entry.options)
    # Named after the mail address.
    options[OPT_MAIL_SERVICE] = bool(options.get(OPT_MAIL_SERVICE))
    return {
        "options": options,
        "persons": len(manager.persons),
        "persons_with_alarm": sum(
            bool(person.alarm_sensor) for person in manager.persons.values()
        ),
        "medications": len(manager.medications),
        "plans": Counter(plan.timing.value for plan in manager.plans.values()),
        "orphaned_plans": len(manager.orphaned_plans),
        "doses": Counter(dose.status.value for dose in manager.data.doses.values()),
        "movements": len(manager.data.movements),
        "doctors": Counter(d.method.value for d in manager.replicator.doctors.values()),
        "orders": Counter(order.status.value for order in manager.data.orders.values()),
        "order_problems": Counter(
            order.problem.value
            for order in manager.data.orders.values()
            if order.problem
        ),
    }
