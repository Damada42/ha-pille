"""Buttons for the next step of an order. Approving is not among them."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import PilleConfigEntry
from .entity import DoctorEntity
from .manager import PilleManager
from .models import Doctor, Order
from .replicator import Step

STEPS = (Step.REQUESTED, Step.READY, Step.RECEIVED)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PilleConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons of all doctors."""
    manager = entry.runtime_data
    for doctor in manager.replicator.doctors.values():
        async_add_entities(
            [StepButton(manager, doctor, step) for step in STEPS],
            config_subentry_id=doctor.id,
        )


class StepButton(DoctorEntity, ButtonEntity):
    """Take the oldest order of a doctor one step further."""

    def __init__(self, manager: PilleManager, doctor: Doctor, step: Step) -> None:
        """Initialize."""
        self._attr_translation_key = f"order_{step}"
        super().__init__(manager, doctor)
        self._step = step

    @property
    def _order(self) -> Order | None:
        replicator = self._manager.replicator
        return next(
            (
                order
                for order in replicator.open_orders(self.doctor_id)
                if self._step in replicator.steps(order)
            ),
            None,
        )

    @property
    def available(self) -> bool:
        """Return if there is an order for this step."""
        return self._order is not None

    async def async_press(self) -> None:
        """Do it."""
        if order := self._order:
            await self._manager.replicator.async_step(order.id, self._step)
