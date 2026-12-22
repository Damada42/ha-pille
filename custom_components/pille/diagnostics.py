"""Diagnostics without names, medication or times of intake."""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.core import HomeAssistant

from . import PilleConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PilleConfigEntry
) -> dict[str, Any]:
    """Return numbers only."""
    manager = entry.runtime_data
    return {
        "options": dict(entry.options),
        "persons": len(manager.persons),
        "persons_with_alarm": sum(
            bool(person.alarm_sensor) for person in manager.persons.values()
        ),
        "medications": len(manager.medications),
        "plans": Counter(plan.timing.value for plan in manager.plans.values()),
        "orphaned_plans": len(manager.orphaned_plans),
        "doses": Counter(dose.status.value for dose in manager.data.doses.values()),
        "movements": len(manager.data.movements),
    }
