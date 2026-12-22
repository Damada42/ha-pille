"""Tests for the pure calculations."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest

from custom_components.pille import const as c, schedule
from custom_components.pille.models import Plan

from .conftest import VIENNA, alarm_plan, plan


def make(**data: Any) -> Plan:
    return Plan.from_config("p", plan(**data)["data"])


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 1, day, hour, minute, tzinfo=VIENNA)


def days(p: Plan, until: int = 26) -> list[int]:
    found = schedule.occurrences(p, at(12, 7), at(until, 7), VIENNA)
    return [o.day.day for o in found]


def test_rhythms() -> None:
    assert days(make(), 15) == [12, 13, 14]
    weekdays = make(**{c.CONF_RHYTHM: "weekdays", c.CONF_WEEKDAYS: ["mon", "sat"]})
    assert days(weekdays) == [12, 17, 19, 24]
    interval = make(
        **{
            c.CONF_RHYTHM: "interval",
            c.CONF_INTERVAL_DAYS: 3,
            c.CONF_START_DATE: "2026-01-10",
        }
    )
    assert days(interval) == [13, 16, 19, 22, 25]


def test_start_and_end_are_inclusive() -> None:
    p = make(**{c.CONF_START_DATE: "2026-01-14", c.CONF_END_DATE: "2026-01-16"})
    assert days(p) == [14, 15, 16]


def test_skipped_time_moves_to_the_next_valid_one() -> None:
    utc = schedule.local_to_utc(date(2026, 3, 29), time(2, 30), VIENNA)
    assert utc == datetime(2026, 3, 29, 1, 0, tzinfo=UTC)
    assert utc.astimezone(VIENNA).time() == time(3, 0)


def test_doubled_time_counts_once() -> None:
    p = make(**{c.CONF_TIMES: ["02:30"]})
    start = datetime(2026, 10, 24, 12, tzinfo=VIENNA)
    found = list(schedule.occurrences(p, start, start + timedelta(days=1), VIENNA))
    assert [o.due for o in found] == [datetime(2026, 10, 25, 0, 30, tzinfo=UTC)]


@pytest.mark.parametrize(
    ("stock", "reserved", "now", "expected"),
    [
        ("6", "0", at(12, 7), 6),
        ("6", "0", at(12, 10), 6),
        ("0", "0", at(12, 7), 0),
        ("1", "2", at(12, 7), 0),
        ("1000", "0", at(12, 7), None),
    ],
)
def test_supply(stock: str, reserved: str, now: datetime, expected: int | None) -> None:
    p = make()
    assert (
        schedule.days_of_supply(
            Decimal(stock), [(p, now)], Decimal(reserved), now, VIENNA
        )
        == expected
    )


def test_supply_with_several_plans_and_fractions() -> None:
    now = at(12, 7)
    first = Plan.from_config("a", plan(**{c.CONF_DOSE: 0.5})["data"])
    second = Plan.from_config("b", plan(**{c.CONF_DOSE: 1})["data"])
    plans = [(first, now), (second, now)]
    assert schedule.days_of_supply(Decimal(3), plans, Decimal(0), now, VIENNA) == 2
    assert schedule.days_of_supply(Decimal(3), [], Decimal(0), now, VIENNA) is None


CHAIN = timedelta(minutes=15)


@pytest.mark.parametrize(
    ("rings", "next_alarm", "expected"),
    [
        ([], None, None),
        ([at(12, 6)], None, at(12, 6, 20)),
        ([at(12, 6)], at(13, 6), at(12, 6, 20)),
        # Snoozed: wait for the next ring, then count from it.
        ([at(12, 6)], at(12, 6, 5), None),
        ([at(12, 6), at(12, 6, 5)], None, at(12, 6, 25)),
        # Too far away to belong to the same wake-up.
        ([at(12, 6)], at(12, 6, 40), at(12, 6, 20)),
        # Outside the window or yesterday.
        ([at(12, 3)], None, None),
        ([at(11, 6)], None, None),
        ([at(12, 6), at(12, 14)], None, at(12, 6, 20)),
    ],
)
def test_alarm(
    rings: list[datetime], next_alarm: datetime | None, expected: datetime | None
) -> None:
    p = Plan.from_config("p", alarm_plan()["data"])
    assert (
        schedule.alarm_due(p, rings, next_alarm, CHAIN, at(12, 15), VIENNA) == expected
    )
