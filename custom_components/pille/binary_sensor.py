"""Binary sensors that warn about the stock."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PilleConfigEntry
from .entity import MedicationEntity, PilleEntity
from .manager import PilleManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PilleConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    manager = entry.runtime_data
    async_add_entities([Pharmageddon(manager, entry.entry_id)])
    for medication in manager.medications.values():
        async_add_entities(
            [LowStock(manager, medication)], config_subentry_id=medication.id
        )


class Pharmageddon(PilleEntity, BinarySensorEntity):
    """On while at least one stock does not cover the next dose."""

    _attr_translation_key = "pharmageddon"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, manager: PilleManager, entry_id: str) -> None:
        """Initialize."""
        super().__init__(manager, entry_id, "PILLE")
        self.entity_id = "binary_sensor.pharmageddon"

    @property
    def _empty(self) -> list[str]:
        return [
            medication.display_name
            for medication in self._manager.medications.values()
            if self._manager.is_empty(medication.id)
        ]

    @property
    def is_on(self) -> bool:
        """Return if something is empty."""
        return bool(self._empty)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """List what is empty by display name."""
        return {"medications": self._empty}


class LowStock(MedicationEntity, BinarySensorEntity):
    """On while the stock is below the minimum."""

    _attr_translation_key = "low_stock"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        """Return if the stock is low."""
        return self._manager.is_low(self.medication_id)
