"""One calendar per person with the plan and the intake log."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import PilleConfigEntry, schedule
from .entity import PersonEntity
from .models import Dose, DoseStatus, Plan, Timing
from .texts import format_quantity

EVENT_LENGTH = timedelta(minutes=15)
STATUS_TEXT = {
    DoseStatus.OPEN: "offen",
    DoseStatus.TAKEN: "genommen",
    DoseStatus.SKIPPED: "ausgelassen",
    DoseStatus.MISSED: "verpasst",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PilleConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the calendars."""
    manager = entry.runtime_data
    for person in manager.persons.values():
        async_add_entities(
            [DoseCalendar(manager, person)], config_subentry_id=person.id
        )


class DoseCalendar(PersonEntity, CalendarEntity):
    """Past doses with their result, future doses as planned."""

    _attr_translation_key = "doses"

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next dose."""
        now = dt_util.utcnow()
        events = self._events(now - EVENT_LENGTH, now + timedelta(days=8))
        return next((event for event in events if event.end > now), None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the doses in a time range."""
        return self._events(start_date, end_date)

    def _events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        manager = self._manager
        events = [
            self._from_dose(dose)
            for dose in manager.data.doses.values()
            if dose.person_id == self.person_id
            and dose.due < end
            and dose.due + EVENT_LENGTH > start
        ]
        plans = manager.person_plans(self.person_id)
        for plan, after in manager.outstanding(plans, dt_util.utcnow()):
            begin = max(after, start - EVENT_LENGTH)
            # Strictly before the end, as calendars expect.
            last = end - timedelta(microseconds=1)
            events.extend(
                self._from_plan(plan, occurrence)
                for occurrence in schedule.occurrences(plan, begin, last, manager.tz)
            )
        return sorted(events, key=lambda event: event.start)

    def _event(
        self, uid: str, due: datetime, summary: str, description: str
    ) -> CalendarEvent:
        start = due.astimezone(self._manager.tz)
        return CalendarEvent(
            uid=uid,
            start=start,
            end=(due + EVENT_LENGTH).astimezone(self._manager.tz),
            summary=summary,
            description=description,
        )

    def _from_dose(self, dose: Dose) -> CalendarEvent:
        status = STATUS_TEXT[dose.status]
        if dose.closed_at and dose.status is not DoseStatus.MISSED:
            status += f" um {dose.closed_at.astimezone(self._manager.tz):%H:%M} Uhr"
        quantity = format_quantity(dose.amount, dose.unit)
        return self._event(
            dose.id, dose.due, f"{dose.display_name}: {quantity} ({status})", status
        )

    def _from_plan(self, plan: Plan, occurrence: schedule.Occurrence) -> CalendarEvent:
        medication = self._manager.medications[plan.medication_id]
        quantity = format_quantity(plan.dose, medication.unit)
        by_alarm = plan.timing is Timing.ALARM
        return self._event(
            occurrence.dose_id,
            occurrence.due,
            f"{medication.display_name}: {quantity}",
            "nach dem Wecker, spätestens jetzt" if by_alarm else "geplant",
        )
