"""Sensors for stock and upcoming doses."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PilleConfigEntry
from .entity import MedicationEntity, PersonEntity
from .manager import PilleManager
from .models import Medication
from .texts import format_quantity, plural


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PilleConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    manager = entry.runtime_data
    for medication in manager.medications.values():
        async_add_entities(
            [StockSensor(manager, medication), SupplySensor(manager, medication)],
            config_subentry_id=medication.id,
        )
    for person in manager.persons.values():
        async_add_entities(
            [NextDoseSensor(manager, person), OpenDosesSensor(manager, person)],
            config_subentry_id=person.id,
        )


class StockSensor(MedicationEntity, SensorEntity):
    """How much is left."""

    _attr_translation_key = "stock"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, manager: PilleManager, medication: Medication) -> None:
        """Initialize."""
        super().__init__(manager, medication)
        self._attr_native_unit_of_measurement = plural(medication.unit)

    @property
    def native_value(self) -> float:
        """Return the stock."""
        return float(self._manager.stock(self.medication_id))

    @property
    def icon(self) -> str:
        """Mark a stock below the minimum."""
        low = self._manager.is_low(self.medication_id)
        return "mdi:alert" if low else "mdi:pill-multiple"


class SupplySensor(MedicationEntity, SensorEntity):
    """How long the stock lasts."""

    _attr_translation_key = "supply"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.DAYS

    @property
    def native_value(self) -> int | None:
        """Return the days."""
        return self._manager.supply_days(self.medication_id)


class NextDoseSensor(PersonEntity, SensorEntity):
    """When the next dose is planned."""

    _attr_translation_key = "next_dose"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """Return the time."""
        return self._manager.next_due(self.person_id)


class OpenDosesSensor(PersonEntity, SensorEntity):
    """How many doses wait for a reaction."""

    _attr_translation_key = "open_doses"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        """Return the number."""
        return len(self._manager.open_doses(self.person_id))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """List the open doses by display name."""
        return {
            "doses": [
                {
                    "dose_id": dose.id,
                    "medication": dose.display_name,
                    "amount": format_quantity(dose.amount, dose.unit),
                    "due": dose.due.astimezone(self._manager.tz).isoformat(),
                }
                for dose in self._manager.open_doses(self.person_id)
            ]
        }
