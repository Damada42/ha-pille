"""The engine: creates doses, reminds, escalates and keeps the stock."""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Iterable
from datetime import date, datetime, timedelta, tzinfo
from decimal import Decimal
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from . import const as c, schedule, texts
from .models import Doctor, Dose, DoseStatus, Medication, Person, Plan, Timing
from .notifier import (
    VERB_SKIPPED,
    VERB_SNOOZE,
    VERB_TAKEN,
    Notifier,
    dose_buttons,
    parse_action,
)
from .replicator import Replicator
from .store import PilleData, PilleStore, PlanState

_LOGGER = logging.getLogger(__name__)

# Doses older than this are not reconstructed after a long downtime.
MAX_CATCH_UP = timedelta(days=30)
# Missed doses older than this only go to the log.
MAX_MISSED_PUSH = timedelta(hours=24)
# The phone may report the next alarm slightly before Home Assistant's clock.
ALARM_TOLERANCE = timedelta(seconds=30)
RING_MEMORY = timedelta(days=2)

WARNED_LOW = "low"
WARNED_EMPTY = "empty"


class PilleManager:
    """Everything PILLE knows and does for one config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Read the configuration."""
        self.hass = hass
        self._entry = entry
        self._store = PilleStore(hass, entry.entry_id)
        self._notifier = Notifier(hass)
        self._listeners: list[Callable[[], None]] = []
        self._next_alarm: dict[str, datetime] = {}
        self._supply: dict[str, int | None] = {}
        self.data = PilleData()

        self.persons: dict[str, Person] = {}
        self.medications: dict[str, Medication] = {}
        plans: list[Plan] = []
        doctors: dict[str, Doctor] = {}
        for sid, subentry in entry.subentries.items():
            if subentry.subentry_type == c.SUBENTRY_PERSON:
                self.persons[sid] = Person.from_config(sid, subentry.data)
            elif subentry.subentry_type == c.SUBENTRY_MEDICATION:
                self.medications[sid] = Medication.from_config(sid, subentry.data)
            elif subentry.subentry_type == c.SUBENTRY_PLAN:
                plans.append(Plan.from_config(sid, subentry.data))
            elif subentry.subentry_type == c.SUBENTRY_DOCTOR:
                doctors[sid] = Doctor.from_config(sid, subentry.data)
        # Deleting a person or medication leaves its plans behind.
        self.orphaned_plans = [p.id for p in plans if not self._is_complete(p)]
        self.plans = {p.id: p for p in plans if self._is_complete(p)}

        options = c.DEFAULT_OPTIONS | dict(entry.options)
        self._snooze = timedelta(minutes=options[c.OPT_SNOOZE_MINUTES])
        self._repeat = timedelta(minutes=options[c.OPT_REPEAT_MINUTES])
        self._missed_after = timedelta(hours=options[c.OPT_MISSED_AFTER_HOURS])
        self._alarm_chain = timedelta(minutes=options[c.OPT_ALARM_CHAIN_MINUTES])
        self.replicator = Replicator(self, doctors, options)

    def _is_complete(self, plan: Plan) -> bool:
        return plan.person_id in self.persons and plan.medication_id in self.medications

    @property
    def tz(self) -> tzinfo:
        """Return the time zone of the household."""
        return dt_util.get_default_time_zone()

    @staticmethod
    def now() -> datetime:
        """Return the current time in UTC."""
        return dt_util.utcnow()

    @property
    def escalation_interval(self) -> timedelta:
        """Return how long to wait before repeating a message."""
        return self._repeat

    @property
    def escalation_limit(self) -> timedelta:
        """Return when to stop repeating."""
        return self._missed_after

    # Setup

    async def async_setup(self) -> None:
        """Load the data and start once Home Assistant is up."""
        self.data = await self._store.load()
        self._apply_configuration(dt_util.utcnow())
        await self._store.save(self.data)
        self._recalculate()
        self._entry.async_on_unload(
            self.hass.bus.async_listen(
                c.EVENT_NOTIFICATION_ACTION, self._async_button_pressed
            )
        )
        # Notify actions exist only after all integrations are loaded.
        self._entry.async_on_unload(async_at_started(self.hass, self._async_start))

    async def _async_start(self, _hass: HomeAssistant) -> None:
        sensors = {
            person.alarm_sensor: person.id
            for person in self.persons.values()
            if person.alarm_sensor
        }
        now = dt_util.utcnow()
        for sensor in sensors:
            self._remember_alarm(sensor, now)
        if sensors:
            self._entry.async_on_unload(
                async_track_state_change_event(
                    self.hass, list(sensors), self._async_alarm_changed
                )
            )
        self._entry.async_on_unload(
            async_track_time_change(self.hass, self._async_minute, second=0)
        )
        await self.async_tick(now)

    def _apply_configuration(self, now: datetime) -> None:
        """Take over new medications and new or changed plans."""
        for medication in self.medications.values():
            if medication.id not in self.data.stock:
                self.data.stock[medication.id] = Decimal(0)
                self._move_stock(
                    medication.id, medication.initial_stock, "initial", now
                )
        for plan in self.plans.values():
            known = self.data.plans.get(plan.id)
            if known is None or known.fingerprint != plan.fingerprint:
                self.data.plans[plan.id] = PlanState(plan.fingerprint, now)
        for plan_id in set(self.data.plans) - set(self.plans):
            del self.data.plans[plan_id]
        for dose in self.open_doses():
            if dose.plan_id not in self.plans:
                self._close(dose, DoseStatus.MISSED, now)
        self.replicator.restore(now)

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call the listener after every change."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    # Questions

    def open_doses(self, person_id: str | None = None) -> list[Dose]:
        """Return open doses, oldest first."""
        return sorted(
            (
                dose
                for dose in self.data.doses.values()
                if dose.is_open and person_id in (None, dose.person_id)
            ),
            key=lambda dose: dose.due,
        )

    def person_plans(self, person_id: str) -> list[Plan]:
        """Return the plans of a person."""
        return [p for p in self.plans.values() if p.person_id == person_id]

    def medication_plans(self, medication_id: str) -> list[Plan]:
        """Return the plans that use a medication."""
        return [p for p in self.plans.values() if p.medication_id == medication_id]

    def next_due(self, person_id: str) -> datetime | None:
        """Return when the person's next dose is planned."""
        upcoming = self._next(self.person_plans(person_id))
        return upcoming.due if upcoming else None

    def _next(self, plans: Iterable[Plan]) -> schedule.Occurrence | None:
        now = dt_util.utcnow()
        return schedule.next_occurrence(self.outstanding(plans, now), now, self.tz)

    def outstanding(
        self, plans: Iterable[Plan], now: datetime
    ) -> list[tuple[Plan, datetime]]:
        """Pair each plan with the moment after which its doses are still to come.

        An alarm plan that already fired today has nothing left before tomorrow,
        although its latest time may lie ahead.
        """
        today = now.astimezone(self.tz).date()
        pairs = []
        for plan in plans:
            after = now
            if plan.timing is Timing.ALARM and self._recorded(plan.id, today):
                after = max(
                    now, schedule.local_to_utc(today, plan.alarm_latest, self.tz)
                )
            pairs.append((plan, after))
        return pairs

    def stock(self, medication_id: str) -> Decimal:
        """Return the current stock."""
        return self.data.stock[medication_id]

    def supply_days(self, medication_id: str) -> int | None:
        """Return how many days the stock lasts."""
        return self._supply.get(medication_id)

    def is_low(self, medication_id: str) -> bool:
        """Return if the stock is below the minimum."""
        return self.stock(medication_id) < self.medications[medication_id].min_stock

    def is_empty(self, medication_id: str) -> bool:
        """Return if the stock does not cover the next dose."""
        stock = self.stock(medication_id)
        if reserved := self._reserved(medication_id):
            return stock < reserved
        upcoming = self._next(self.medication_plans(medication_id))
        return upcoming is not None and stock < self.plans[upcoming.plan_id].dose

    def is_needed(self, medication_id: str) -> bool:
        """Return if any dose is open or still to come."""
        if self._reserved(medication_id):
            return True
        return self._next(self.medication_plans(medication_id)) is not None

    def _reserved(self, medication_id: str) -> Decimal:
        return sum(
            (d.amount for d in self.open_doses() if d.medication_id == medication_id),
            Decimal(0),
        )

    def _recorded(self, plan_id: str, day: date) -> int:
        return sum(
            1
            for dose in self.data.doses.values()
            if dose.plan_id == plan_id and dose.day == day
        )

    # Reactions of people

    async def async_take(self, dose_id: str) -> bool:
        """Confirm a dose and book it exactly once."""
        dose = self.data.doses.get(dose_id)
        if dose is None or dose.status not in (DoseStatus.OPEN, DoseStatus.MISSED):
            return False
        now = dt_util.utcnow()
        stock = self.data.stock.get(dose.medication_id, Decimal(0))
        dose.booked = min(stock, dose.amount)
        self._move_stock(dose.medication_id, -dose.booked, "taken", now, dose.id)
        self._close(dose, DoseStatus.TAKEN, now)
        if dose.notified:
            # Its own tag, so that clearing the reminder cannot remove it.
            self.push(
                dose.person_id,
                texts.taken(dose, self.tz, person=self.label(dose.person_id)),
                f"{dose.id}_taken",
                quiet=True,
                still_valid=lambda: dose.status is DoseStatus.TAKEN,
            )
        if dose.booked < dose.amount and dose.medication_id in self.medications:
            self.push(
                dose.person_id,
                texts.stock_mismatch(self.medications[dose.medication_id]),
                f"pille_stock_{dose.medication_id}",
            )
        await self.async_changed(now)
        return True

    async def async_skip(self, dose_id: str) -> bool:
        """Record that a dose was left out."""
        dose = self.data.doses.get(dose_id)
        if dose is None or dose.status not in (DoseStatus.OPEN, DoseStatus.MISSED):
            return False
        now = dt_util.utcnow()
        self._close(dose, DoseStatus.SKIPPED, now)
        await self.async_changed(now)
        return True

    async def async_snooze(self, dose_id: str) -> bool:
        """Remind again later."""
        dose = self.data.doses.get(dose_id)
        if dose is None or not dose.is_open:
            return False
        now = dt_util.utcnow()
        dose.next_notify = now + self._snooze
        self._clear(dose)
        await self.async_changed(now)
        return True

    async def async_undo(self, dose_id: str) -> bool:
        """Take back a confirmation or a skip."""
        dose = self.data.doses.get(dose_id)
        if dose is None or dose.status not in (DoseStatus.TAKEN, DoseStatus.SKIPPED):
            return False
        now = dt_util.utcnow()
        self._move_stock(dose.medication_id, dose.booked, "undone", now, dose.id)
        dose.booked = Decimal(0)
        superseded = any(
            other.due > dose.due
            and other.person_id == dose.person_id
            and other.medication_id == dose.medication_id
            for other in self.data.doses.values()
        )
        if superseded or now >= dose.due + self._missed_after:
            dose.status = DoseStatus.MISSED
            dose.closed_at = now
        else:
            dose.status = DoseStatus.OPEN
            dose.closed_at = None
            dose.next_notify = now + self._snooze
        await self.async_changed(now)
        return True

    async def async_set_stock(self, medication_id: str, amount: Decimal) -> None:
        """Correct the stock by hand."""
        now = dt_util.utcnow()
        self._move_stock(
            medication_id, amount - self.stock(medication_id), "corrected", now
        )
        await self.async_changed(now)

    def book_received(self, medication_id: str, amount: Decimal, now: datetime) -> None:
        """Add what was picked up or bought. The caller reports the change."""
        self._move_stock(medication_id, amount, "received", now)

    def last_closed(self, person_id: str) -> Dose | None:
        """Return the dose a person reacted to last."""
        return max(
            (
                dose
                for dose in self.data.doses.values()
                if dose.person_id == person_id
                and dose.status in (DoseStatus.TAKEN, DoseStatus.SKIPPED)
            ),
            key=lambda dose: dose.closed_at,
            default=None,
        )

    async def _async_button_pressed(self, event: Event) -> None:
        if (parsed := parse_action(event.data.get("action"))) is None:
            return
        verb, dose_id = parsed
        if verb == VERB_TAKEN:
            await self.async_take(dose_id)
        elif verb == VERB_SNOOZE:
            await self.async_snooze(dose_id)
        elif verb == VERB_SKIPPED:
            await self.async_skip(dose_id)
        else:
            await self.replicator.async_button(verb, dose_id)

    # Wake-up alarm

    def _remember_alarm(self, sensor: str, now: datetime) -> None:
        """Keep the next alarm if it lies ahead. Old values mean a stuck sensor."""
        self._next_alarm.pop(sensor, None)
        state = self.hass.states.get(sensor)
        alarm = dt_util.parse_datetime(state.state) if state else None
        if alarm and alarm.tzinfo and alarm > now:
            self._next_alarm[sensor] = dt_util.as_utc(alarm)

    def _check_alarm(self, sensor: str, now: datetime, tolerance: timedelta) -> None:
        """Record a ring once the reported alarm time is reached."""
        alarm = self._next_alarm.get(sensor)
        if alarm is None or now < alarm - tolerance:
            return
        del self._next_alarm[sensor]
        for person in self.persons.values():
            if person.alarm_sensor == sensor:
                rings = self.data.rings.setdefault(person.id, [])
                rings[:] = [r for r in rings if r > now - RING_MEMORY] + [alarm]

    async def _async_alarm_changed(self, event: Event[EventStateChangedData]) -> None:
        now = dt_util.utcnow()
        sensor = event.data["entity_id"]
        self._check_alarm(sensor, now, ALARM_TOLERANCE)
        self._remember_alarm(sensor, now)
        await self.async_tick(now)

    # The clock

    async def _async_minute(self, _now: datetime) -> None:
        await self.async_tick(dt_util.utcnow())

    async def async_tick(self, now: datetime) -> None:
        """Do everything that is due now."""
        changed = False
        for sensor in list(self._next_alarm):
            before = self._next_alarm.get(sensor)
            self._check_alarm(sensor, now, timedelta(0))
            changed |= before is not self._next_alarm.get(sensor)

        for occurrence in self._due_occurrences(now):
            changed |= self._create(occurrence, now)
        self.data.last_check = now

        for dose in self.open_doses():
            if now >= dose.due + self._missed_after:
                self._miss(dose, now)
                changed = True
            elif dose.next_notify and dose.next_notify <= now:
                self._remind(dose, now)
                changed = True

        self._recalculate()
        if self.replicator.refresh(now) or changed:
            self._warn_about_stock()
            await self.async_save()
        self._tell_listeners()

    def _due_occurrences(self, now: datetime) -> list[schedule.Occurrence]:
        tz = self.tz
        today = now.astimezone(tz).date()
        due: list[schedule.Occurrence] = []
        for plan in self.plans.values():
            since = self.data.plans[plan.id].since
            after = max(self.data.last_check or since, since, now - MAX_CATCH_UP)
            due.extend(schedule.occurrences(plan, after, now, tz))
            if (
                plan.timing is not Timing.ALARM
                or not schedule.is_plan_day(plan, today)
                or self._recorded(plan.id, today)
            ):
                continue
            person = self.persons[plan.person_id]
            wake_up = schedule.alarm_due(
                plan,
                [r for r in self.data.rings.get(person.id, ()) if r > since],
                self._next_alarm.get(person.alarm_sensor or ""),
                self._alarm_chain,
                now,
                tz,
            )
            if wake_up and wake_up <= now:
                due.append(schedule.Occurrence(now, plan.id, today, 0, "alarm"))
        return sorted(due)

    def _create(self, occurrence: schedule.Occurrence, now: datetime) -> bool:
        """Create a dose, unless the plan already had it that day.

        Counting instead of comparing times means that moving a plan from 08:00 to
        09:00 after the morning dose does not ask for the same dose again.
        """
        if self._recorded(occurrence.plan_id, occurrence.day) > occurrence.index:
            return False
        plan = self.plans[occurrence.plan_id]
        medication = self.medications[plan.medication_id]
        for older in self.open_doses(plan.person_id):
            if older.medication_id == plan.medication_id and older.due < occurrence.due:
                self._miss(older, now)
        dose = Dose(
            id=occurrence.dose_id,
            plan_id=plan.id,
            person_id=plan.person_id,
            medication_id=medication.id,
            medication_name=medication.full_name,
            display_name=medication.display_name,
            unit=medication.unit,
            amount=plan.dose,
            day=occurrence.day,
            due=occurrence.due,
            next_notify=occurrence.due,
        )
        self.data.doses[dose.id] = dose
        return True

    # Changes

    def _close(self, dose: Dose, status: DoseStatus, now: datetime) -> None:
        dose.status = status
        dose.closed_at = now
        dose.next_notify = None
        self._clear(dose)

    def _miss(self, dose: Dose, now: datetime) -> None:
        dose.status = DoseStatus.MISSED
        dose.closed_at = now
        dose.next_notify = None
        if now - dose.due < MAX_MISSED_PUSH:
            # Same tag: this replaces the reminder and its buttons.
            self.push(
                dose.person_id,
                texts.missed(dose, self.tz, person=self.label(dose.person_id)),
                dose.id,
                still_valid=lambda: dose.status is DoseStatus.MISSED,
            )

    def _remind(self, dose: Dose, now: datetime) -> None:
        plan = self.plans[dose.plan_id]
        text = texts.reminder(
            dose,
            self.tz,
            now,
            low_stock=self.is_low(dose.medication_id),
            name=self.persons[dose.person_id].name,
            shared=self.label(dose.person_id) is not None,
        )
        self.push(
            dose.person_id,
            text,
            dose.id,
            buttons=dose_buttons(dose.id),
            loud=plan.escalation and plan.loud and dose.notified > 0,
            still_valid=lambda: dose.is_open,
        )
        dose.notified += 1
        dose.next_notify = now + self._repeat if plan.escalation else None

    def _move_stock(
        self,
        medication_id: str,
        delta: Decimal,
        reason: str,
        now: datetime,
        dose_id: str | None = None,
    ) -> None:
        if medication_id not in self.data.stock:
            return
        self.data.stock[medication_id] += delta
        if delta:
            self.data.movements.append(
                {
                    "at": now.isoformat(),
                    "medication_id": medication_id,
                    "delta": str(delta),
                    "reason": reason,
                    "dose_id": dose_id,
                }
            )

    async def async_changed(self, now: datetime) -> None:
        """Update everything that depends on the data and write it to disk."""
        self._recalculate()
        self.replicator.refresh(now)
        self._warn_about_stock()
        self._tell_listeners()
        await self.async_save()

    async def async_save(self) -> None:
        """Write the data to disk now."""
        await self._store.save(self.data)

    def _recalculate(self) -> None:
        now = dt_util.utcnow()
        self._supply = {
            medication_id: schedule.days_of_supply(
                self.stock(medication_id),
                self.outstanding(self.medication_plans(medication_id), now),
                self._reserved(medication_id),
                now,
                self.tz,
            )
            for medication_id in self.medications
        }

    def _tell_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _warn_about_stock(self) -> None:
        """Send one message when a stock becomes low and one when it is empty."""
        for medication in self.medications.values():
            before = self.data.warned.get(medication.id)
            if self.is_empty(medication.id):
                level = WARNED_EMPTY
                text = texts.empty_stock(medication)
            elif self.is_low(medication.id):
                level = WARNED_LOW
                text = texts.low_stock(medication, self.supply_days(medication.id))
            else:
                self.data.warned.pop(medication.id, None)
                continue
            self.data.warned[medication.id] = level
            if level == before or before == WARNED_EMPTY:
                continue
            if level == WARNED_LOW and self.replicator.is_announced(medication.id):
                # The message about ordering says the same.
                continue
            for person_id in {
                plan.person_id for plan in self.medication_plans(medication.id)
            }:
                self.push(person_id, text, f"pille_stock_{medication.id}")

    # Push

    def label(self, person_id: str) -> str | None:
        """Return the name if the person shares a phone with somebody."""
        if (person := self.persons.get(person_id)) is None:
            return None
        shared = any(
            other.id != person_id and set(other.notify) & set(person.notify)
            for other in self.persons.values()
        )
        return person.name if shared else None

    def push(self, person_id: str, text: texts.Text, tag: str, **kwargs: Any) -> None:
        """Send a message to all phones of a person."""
        if person := self.persons.get(person_id):
            self._background(self._notifier.send(person, text, tag, **kwargs))

    def _clear(self, dose: Dose) -> None:
        if dose.notified:
            self.clear_push(dose.person_id, dose.id)

    def clear_push(self, person_id: str, tag: str) -> None:
        """Remove a message from all phones of a person."""
        if person := self.persons.get(person_id):
            self._background(self._notifier.clear(person, tag))

    def _background(self, coroutine: Coroutine[Any, Any, None]) -> None:
        self.hass.async_create_task(coroutine, "pille push", eager_start=False)
