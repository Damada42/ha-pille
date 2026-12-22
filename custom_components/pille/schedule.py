"""When doses are due and how long the stock lasts. Pure calculations."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
import heapq

from .models import Plan, Rhythm, Timing

SUPPLY_HORIZON_DAYS = 400


@dataclass(frozen=True, slots=True, order=True)
class Occurrence:
    """A planned dose. `index` is its position within the day of the plan."""

    due: datetime
    plan_id: str
    day: date
    index: int
    key: str

    @property
    def dose_id(self) -> str:
        """Return the stable id of the dose."""
        return f"{self.plan_id}_{self.day:%Y%m%d}_{self.key}"


def local_to_utc(day: date, at: time, tz: tzinfo) -> datetime:
    """Convert wall time to UTC.

    A time skipped by daylight saving moves to the next valid minute, a time that
    exists twice counts once, the first time.
    """
    wall = datetime.combine(day, at)
    while True:
        utc = wall.replace(tzinfo=tz).astimezone(UTC)
        if utc.astimezone(tz).replace(tzinfo=None) == wall:
            return utc
        wall += timedelta(minutes=1)


def is_plan_day(plan: Plan, day: date) -> bool:
    """Return if the plan has doses on this day."""
    if plan.start_date and day < plan.start_date:
        return False
    if plan.end_date and day > plan.end_date:
        return False
    if plan.rhythm is Rhythm.WEEKDAYS:
        return day.weekday() in plan.weekdays
    if plan.rhythm is Rhythm.INTERVAL:
        assert plan.start_date is not None
        return (day - plan.start_date).days % plan.interval_days == 0
    return True


def day_occurrences(plan: Plan, day: date, tz: tzinfo) -> list[Occurrence]:
    """Return the doses of one day. Alarm plans use their latest time."""
    if not is_plan_day(plan, day):
        return []
    if plan.timing is Timing.ALARM:
        return [
            Occurrence(
                local_to_utc(day, plan.alarm_latest, tz), plan.id, day, 0, "alarm"
            )
        ]
    return [
        Occurrence(local_to_utc(day, at, tz), plan.id, day, index, f"{at:%H%M}")
        for index, at in enumerate(plan.times)
    ]


def occurrences(
    plan: Plan, after: datetime, until: datetime, tz: tzinfo
) -> Iterator[Occurrence]:
    """Yield doses with after < due <= until, in order."""
    day = after.astimezone(tz).date()
    last = until.astimezone(tz).date()
    while day <= last:
        for occurrence in day_occurrences(plan, day, tz):
            if after < occurrence.due <= until:
                yield occurrence
        day += timedelta(days=1)


def days_of_supply(
    stock: Decimal,
    plans: Iterable[tuple[Plan, datetime]],
    reserved: Decimal,
    now: datetime,
    tz: tzinfo,
) -> int | None:
    """Return the whole days until the stock no longer covers a dose.

    Each plan comes with the moment after which its doses count. `reserved` is the
    amount of doses that are open right now. None means that nothing is planned or
    that the stock outlasts the horizon.
    """
    plans = list(plans)
    if not plans:
        return None
    remaining = stock - reserved
    if remaining < 0:
        return 0
    amounts = {plan.id: plan.dose for plan, _ in plans}
    until = now + timedelta(days=SUPPLY_HORIZON_DAYS)
    for occurrence in heapq.merge(
        *(occurrences(plan, after, until, tz) for plan, after in plans)
    ):
        remaining -= amounts[occurrence.plan_id]
        if remaining < 0:
            # At 08:00 sharp, two tablets last two days and not three.
            return (occurrence.due - now - timedelta(microseconds=1)).days
    return None


def next_occurrence(
    plans: Iterable[tuple[Plan, datetime]], now: datetime, tz: tzinfo
) -> Occurrence | None:
    """Return the next planned dose of all plans, see days_of_supply."""
    until = now + timedelta(days=SUPPLY_HORIZON_DAYS)
    return min(
        (
            first
            for plan, after in plans
            if (first := next(occurrences(plan, after, until, tz), None))
        ),
        default=None,
    )


def alarm_due(
    plan: Plan,
    rings: Iterable[datetime],
    next_alarm: datetime | None,
    chain: timedelta,
    now: datetime,
    tz: tzinfo,
) -> datetime | None:
    """Return when the reminder after today's wake-up alarm is due.

    The last ring counts. While another alarm follows within `chain`, for example
    after snoozing, the answer is None and the caller asks again later.
    """
    today = now.astimezone(tz).date()

    def in_window(moment: datetime) -> bool:
        local = moment.astimezone(tz)
        return (
            local.date() == today
            and plan.alarm_from <= local.time().replace(tzinfo=None) <= plan.alarm_to
        )

    last = max((ring for ring in rings if in_window(ring)), default=None)
    if last is None:
        return None
    if next_alarm and in_window(next_alarm) and last < next_alarm <= last + chain:
        return None
    # One minute grace, so that the phone can report a snoozed alarm.
    return last + timedelta(minutes=max(plan.alarm_minutes, 1))
