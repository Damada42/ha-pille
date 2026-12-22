"""Shared base of all PILLE entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .manager import PilleManager
from .models import Doctor, Medication, Person


class PilleEntity(Entity):
    """An entity that follows the engine."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: PilleManager, owner_id: str, name: str) -> None:
        """Attach the entity to the device of its person or medication."""
        self._manager = manager
        self._attr_unique_id = f"{owner_id}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, owner_id)},
            name=name,
            manufacturer="PILLE",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Follow changes."""
        self.async_on_remove(
            self._manager.async_add_listener(self.async_write_ha_state)
        )


class PersonEntity(PilleEntity):
    """An entity of a person."""

    def __init__(self, manager: PilleManager, person: Person) -> None:
        """Initialize."""
        super().__init__(manager, person.id, person.name)
        self.person_id = person.id


class MedicationEntity(PilleEntity):
    """An entity of a medication. It only ever shows the display name."""

    def __init__(self, manager: PilleManager, medication: Medication) -> None:
        """Initialize."""
        super().__init__(manager, medication.id, medication.display_name)
        self.medication_id = medication.id
        self._medication = medication


class DoctorEntity(PilleEntity):
    """An entity of a doctor."""

    def __init__(self, manager: PilleManager, doctor: Doctor) -> None:
        """Initialize."""
        super().__init__(manager, doctor.id, doctor.name)
        self.doctor_id = doctor.id
