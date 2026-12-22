"""Configuration and dose records, independent of Home Assistant."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
import hashlib
import json
from typing import Any

from . import const as c


class Rhythm(StrEnum):
    """How often a plan repeats."""

    DAILY = "daily"
    WEEKDAYS = "weekdays"
    INTERVAL = "interval"


class Timing(StrEnum):
    """What decides the time of day."""

    FIXED = "fixed"
    ALARM = "alarm"


class DoseStatus(StrEnum):
    """State of a single dose."""

    OPEN = "open"
    TAKEN = "taken"
    SKIPPED = "skipped"
    MISSED = "missed"


class OrderMethod(StrEnum):
    """How a doctor takes orders."""

    MAIL = "mail"
    PHONE = "phone"
    FORM = "form"


class OrderStatus(StrEnum):
    """State of an order."""

    DUE = "due"
    APPROVED = "approved"
    REQUESTED = "requested"
    READY = "ready"
    DONE = "done"
    CANCELLED = "cancelled"


class Problem(StrEnum):
    """What went wrong while sending."""

    NOT_SENT = "not_sent"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Person:
    """Somebody who takes medication."""

    id: str
    name: str
    ha_user: str | None
    notify: tuple[str, ...]
    alarm_sensor: str | None
    show_on_lock_screen: bool

    @classmethod
    def from_config(cls, subentry_id: str, data: Mapping[str, Any]) -> Person:
        """Build from subentry data."""
        return cls(
            id=subentry_id,
            name=data[c.CONF_NAME],
            ha_user=data.get(c.CONF_HA_USER),
            notify=tuple(data.get(c.CONF_NOTIFY, ())),
            alarm_sensor=data.get(c.CONF_ALARM_SENSOR),
            show_on_lock_screen=data.get(c.CONF_SHOW_ON_LOCK_SCREEN, False),
        )


@dataclass(frozen=True, slots=True)
class Medication:
    """A medication with its own stock."""

    id: str
    name: str
    display_name: str
    strength: str
    unit: str
    package_size: Decimal
    prescription: bool
    min_stock: Decimal
    initial_stock: Decimal
    doctor_id: str | None
    buffer_days: int
    packages: int
    automatic: bool

    @property
    def full_name(self) -> str:
        """Return name and strength."""
        return f"{self.name} {self.strength}".strip()

    @classmethod
    def from_config(cls, subentry_id: str, data: Mapping[str, Any]) -> Medication:
        """Build from subentry data."""
        return cls(
            id=subentry_id,
            name=data[c.CONF_NAME],
            display_name=data[c.CONF_DISPLAY_NAME],
            strength=data.get(c.CONF_STRENGTH, ""),
            unit=data[c.CONF_UNIT],
            package_size=Decimal(str(data[c.CONF_PACKAGE_SIZE])),
            # Unknown counts as prescription-only: the stricter rule wins.
            prescription=data.get(c.CONF_PRESCRIPTION, True),
            min_stock=Decimal(str(data.get(c.CONF_MIN_STOCK, 0))),
            initial_stock=Decimal(str(data.get(c.CONF_INITIAL_STOCK, 0))),
            doctor_id=data.get(c.CONF_DOCTOR),
            buffer_days=int(data.get(c.CONF_BUFFER_DAYS, c.DEFAULT_BUFFER_DAYS)),
            packages=int(data.get(c.CONF_PACKAGES, 1)),
            automatic=data.get(c.CONF_AUTOMATIC, False),
        )


@dataclass(frozen=True, slots=True)
class Doctor:
    """Who writes the prescriptions and how to ask for them."""

    id: str
    name: str
    method: OrderMethod
    email: str
    phone: str
    form_url: str
    address: str
    hours: str
    lead_days: int
    vacation_from: date | None
    vacation_to: date | None
    subject: str
    template: str

    @classmethod
    def from_config(cls, subentry_id: str, data: Mapping[str, Any]) -> Doctor:
        """Build from subentry data."""

        def _date(key: str) -> date | None:
            value = data.get(key)
            return date.fromisoformat(value) if value else None

        return cls(
            id=subentry_id,
            name=data[c.CONF_NAME],
            method=OrderMethod(data[c.CONF_METHOD]),
            email=data.get(c.CONF_EMAIL, ""),
            phone=data.get(c.CONF_PHONE, ""),
            form_url=data.get(c.CONF_FORM_URL, ""),
            address=data.get(c.CONF_ADDRESS, ""),
            hours=data.get(c.CONF_HOURS, ""),
            lead_days=int(data.get(c.CONF_LEAD_DAYS, c.DEFAULT_LEAD_DAYS)),
            vacation_from=_date(c.CONF_VACATION_FROM),
            vacation_to=_date(c.CONF_VACATION_TO),
            subject=data.get(c.CONF_SUBJECT, ""),
            template=data.get(c.CONF_TEMPLATE, ""),
        )

    def days_needed(self, today: date) -> int:
        """Return the lead time, longer if a vacation falls into it."""
        if self.vacation_from is None or self.vacation_to is None:
            return self.lead_days
        begin = max(self.vacation_from, today)
        if begin > self.vacation_to or begin > today + timedelta(days=self.lead_days):
            return self.lead_days
        return self.lead_days + (self.vacation_to - begin).days + 1


@dataclass(frozen=True, slots=True)
class Plan:
    """Who takes what, how much and when."""

    id: str
    person_id: str
    medication_id: str
    dose: Decimal
    rhythm: Rhythm
    weekdays: frozenset[int]
    interval_days: int
    start_date: date | None
    end_date: date | None
    timing: Timing
    times: tuple[time, ...]
    alarm_minutes: int
    alarm_from: time
    alarm_to: time
    alarm_latest: time
    escalation: bool
    loud: bool
    fingerprint: str

    @classmethod
    def from_config(cls, subentry_id: str, data: Mapping[str, Any]) -> Plan:
        """Build from subentry data."""

        def _time(key: str, default: str) -> time:
            return time.fromisoformat(data.get(key) or default)

        def _date(key: str) -> date | None:
            value = data.get(key)
            return date.fromisoformat(value) if value else None

        encoded = json.dumps(dict(data), sort_keys=True, default=str)
        return cls(
            id=subentry_id,
            person_id=data[c.CONF_PERSON],
            medication_id=data[c.CONF_MEDICATION],
            dose=Decimal(str(data[c.CONF_DOSE])),
            rhythm=Rhythm(data[c.CONF_RHYTHM]),
            weekdays=frozenset(
                c.WEEKDAYS.index(day) for day in data.get(c.CONF_WEEKDAYS, ())
            ),
            interval_days=int(data.get(c.CONF_INTERVAL_DAYS, 1)),
            start_date=_date(c.CONF_START_DATE),
            end_date=_date(c.CONF_END_DATE),
            timing=Timing(data[c.CONF_TIMING]),
            times=tuple(
                sorted({time.fromisoformat(t) for t in data.get(c.CONF_TIMES, ())})
            ),
            alarm_minutes=int(data.get(c.CONF_ALARM_MINUTES, 0)),
            alarm_from=_time(c.CONF_ALARM_FROM, "04:00"),
            alarm_to=_time(c.CONF_ALARM_TO, "11:00"),
            alarm_latest=_time(c.CONF_ALARM_LATEST, "11:00"),
            escalation=data.get(c.CONF_ESCALATION, False),
            loud=data.get(c.CONF_LOUD, False),
            fingerprint=hashlib.sha256(encoded.encode()).hexdigest()[:16],
        )


@dataclass(slots=True)
class Dose:
    """One dose that became due. Names are kept so the log survives deletions."""

    id: str
    plan_id: str
    person_id: str
    medication_id: str
    medication_name: str
    display_name: str
    unit: str
    amount: Decimal
    day: date
    due: datetime
    status: DoseStatus = DoseStatus.OPEN
    closed_at: datetime | None = None
    booked: Decimal = Decimal(0)
    next_notify: datetime | None = None
    notified: int = 0

    @property
    def is_open(self) -> bool:
        """Return if nobody has reacted yet."""
        return self.status is DoseStatus.OPEN

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON friendly dict."""
        data = asdict(self)
        for key in ("amount", "booked"):
            data[key] = str(data[key])
        for key in ("day", "due", "closed_at", "next_notify"):
            data[key] = data[key].isoformat() if data[key] else None
        data["status"] = self.status.value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Dose:
        """Restore from a dict."""
        values = dict(data)
        for key in ("amount", "booked"):
            values[key] = Decimal(values[key])
        for key in ("due", "closed_at", "next_notify"):
            values[key] = datetime.fromisoformat(values[key]) if values[key] else None
        values["day"] = date.fromisoformat(values["day"])
        values["status"] = DoseStatus(values["status"])
        return cls(**values)


@dataclass(slots=True)
class OrderItem:
    """One medication of an order. Names are kept so that the order stays readable."""

    medication_id: str
    name: str
    display_name: str
    unit: str
    packages: int
    package_size: Decimal
    person_ids: list[str]
    received: Decimal | None = None

    @property
    def amount(self) -> Decimal:
        """Return the ordered amount in units."""
        return self.packages * self.package_size

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON friendly dict."""
        data = asdict(self)
        data["package_size"] = str(self.package_size)
        data["received"] = None if self.received is None else str(self.received)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OrderItem:
        """Restore from a dict."""
        values = dict(data)
        values["package_size"] = Decimal(values["package_size"])
        if values["received"] is not None:
            values["received"] = Decimal(values["received"])
        return cls(**values)


@dataclass(slots=True)
class Order:
    """Prescriptions asked from one doctor, or something to buy without one."""

    id: str
    doctor_id: str | None
    doctor_name: str
    shopping: bool
    automatic: bool
    created_at: datetime
    changed_at: datetime
    items: list[OrderItem]
    status: OrderStatus = OrderStatus.DUE
    # Set before a mail leaves. Still set after a restart means: nobody knows.
    sending: bool = False
    problem: Problem | None = None
    recipient: str = ""
    subject: str = ""
    body: str = ""
    confirmed_by: list[str] = field(default_factory=list)
    unconfirmed: bool = False
    next_notify: datetime | None = None
    notified: bool = False

    @property
    def is_open(self) -> bool:
        """Return if something is still to be done."""
        return self.status not in (OrderStatus.DONE, OrderStatus.CANCELLED)

    @property
    def person_ids(self) -> list[str]:
        """Return everybody whose medication is part of the order."""
        return sorted({pid for item in self.items for pid in item.person_ids})

    def items_of(self, person_id: str) -> list[OrderItem]:
        """Return the items of one person."""
        return [item for item in self.items if person_id in item.person_ids]

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON friendly dict."""
        data = asdict(self)
        for key in ("created_at", "changed_at", "next_notify"):
            data[key] = data[key].isoformat() if data[key] else None
        data["items"] = [item.as_dict() for item in self.items]
        data["status"] = self.status.value
        data["problem"] = self.problem.value if self.problem else None
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Order:
        """Restore from a dict."""
        values = dict(data)
        for key in ("created_at", "changed_at", "next_notify"):
            values[key] = datetime.fromisoformat(values[key]) if values[key] else None
        values["items"] = [OrderItem.from_dict(item) for item in values["items"]]
        values["status"] = OrderStatus(values["status"])
        values["problem"] = Problem(values["problem"]) if values["problem"] else None
        return cls(**values)
