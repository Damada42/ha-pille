"""The replicator: reorders medication, but only with approval.

A mail leaves in two cases only: somebody approved exactly the text they saw, or the
automatic was switched on for every medication of the order.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
import hashlib
from html import escape
import logging
from typing import TYPE_CHECKING

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.ulid import ulid_now
import voluptuous as vol

from . import const as c, notifier, texts
from .models import (
    Doctor,
    Medication,
    Order,
    OrderItem,
    OrderMethod,
    OrderStatus,
    Problem,
)

if TYPE_CHECKING:
    from .manager import PilleManager

_LOGGER = logging.getLogger(__name__)

# Nobody is bothered about orders at night, and no mail leaves.
DAY_BEGINS = time(8)
DAY_ENDS = time(20)
# Time to correct a mistyped stock before the automatic writes to a doctor.
AUTOMATIC_DELAY = timedelta(minutes=10)
REMIND_EVERY = timedelta(days=1)
ANSWER_AFTER = timedelta(days=5)
CANCEL_PAUSE = timedelta(days=1)
SEND_TIMEOUT = 120


class Channel(StrEnum):
    """What approving an order does."""

    MAIL = "mail"
    DRAFT = "draft"
    COPY = "copy"
    PHONE = "phone"
    FORM = "form"
    NONE = "none"


class Step(StrEnum):
    """What a person can do with an order."""

    APPROVE = "approve"
    CONFIRM = "confirm"
    REQUESTED = "requested"
    READY = "ready"
    RECEIVED = "received"
    CANCEL = "cancel"


@dataclass(frozen=True, slots=True)
class Letter:
    """The text of an order and where it goes."""

    channel: Channel
    recipient: str
    subject: str
    body: str

    @property
    def revision(self) -> str:
        """Identify the text, so that only what was seen can be approved."""
        content = "\0".join((self.channel, self.recipient, self.subject, self.body))
        return hashlib.sha256(content.encode()).hexdigest()[:16]


class Replicator:
    """Everything about orders."""

    def __init__(
        self,
        manager: PilleManager,
        doctors: dict[str, Doctor],
        options: Mapping[str, object],
    ) -> None:
        """Initialize."""
        self._manager = manager
        self.doctors = doctors
        self._mail_service = str(options.get(c.OPT_MAIL_SERVICE) or "")
        self._mail_draft = bool(options.get(c.OPT_MAIL_DRAFT))
        self._sending: set[asyncio.Task[None]] = set()

    @property
    def _orders(self) -> dict[str, Order]:
        return self._manager.data.orders

    def restore(self, now: datetime) -> None:
        """Bring stored orders in line with the configuration after a start."""
        for order in self.open_orders():
            if order.sending:
                order.sending = False
                self._set_problem(order, Problem.UNKNOWN, now)
            order.items = [
                item
                for item in order.items
                if item.medication_id in self._manager.medications
                or item.received is not None
            ]
            if not order.items:
                self._close(order, OrderStatus.CANCELLED, now)
            elif all(item.received is not None for item in order.items):
                self._close(order, OrderStatus.DONE, now)

    async def async_finish_sending(self) -> None:
        """Wait for mails on their way, so that no result gets lost."""
        if self._sending:
            await asyncio.wait(self._sending)

    # Questions

    def open_orders(self, doctor_id: str | None = None) -> list[Order]:
        """Return open orders, oldest first."""
        return sorted(
            (
                order
                for order in self._orders.values()
                if order.is_open and doctor_id in (None, order.doctor_id)
            ),
            key=lambda order: (order.created_at, order.id),
        )

    def is_announced(self, medication_id: str) -> bool:
        """Return if a message says that this medication has to be ordered."""
        return any(
            item.medication_id == medication_id
            for order in self.open_orders()
            if order.status is OrderStatus.DUE and not order.automatic
            for item in order.items
        )

    def letter(self, order: Order) -> Letter:
        """Return the text, as sent or as it would be sent now."""
        doctor = self.doctors.get(order.doctor_id or "")
        if order.shopping or doctor is None:
            channel, recipient, subject, body = Channel.NONE, "", "", ""
        else:
            channel, recipient = self._channel(doctor)
            subject, body = texts.letter(order, self._persons(order), doctor)
        if order.body and not order.problem:
            # Already approved: show what was approved, not what it would be today.
            recipient, subject, body = order.recipient, order.subject, order.body
        return Letter(channel, recipient, subject, body)

    def _channel(self, doctor: Doctor) -> tuple[Channel, str]:
        if doctor.method is OrderMethod.PHONE:
            return Channel.PHONE, doctor.phone
        if doctor.method is OrderMethod.FORM:
            return Channel.FORM, doctor.form_url
        if not self._mail_service:
            return Channel.COPY, doctor.email
        return Channel.DRAFT if self._mail_draft else Channel.MAIL, doctor.email

    def _persons(self, order: Order) -> dict[str, str]:
        return {
            person_id: self._manager.persons[person_id].name
            for person_id in order.person_ids
            if person_id in self._manager.persons
        }

    def person_names(self, order: Order) -> list[str]:
        """Return the names of everybody involved."""
        return list(self._persons(order).values())

    def steps(self, order: Order) -> list[Step]:
        """Return what can be done with an order right now."""
        if order.sending or not order.is_open:
            return []
        if order.shopping:
            return [Step.RECEIVED, Step.CANCEL]
        if order.status is OrderStatus.DUE:
            if self.letter(order).channel is Channel.NONE:
                return [Step.REQUESTED, Step.CANCEL]
            return [Step.APPROVE, Step.CANCEL]
        if order.status is OrderStatus.APPROVED:
            can_retry = self.letter(order).channel is not Channel.NONE
            retry = [Step.APPROVE] if order.problem and can_retry else []
            return [*retry, Step.REQUESTED, Step.CANCEL]
        if order.status is OrderStatus.REQUESTED:
            confirm = [Step.CONFIRM] if self._waiting_for(order) else []
            return [*confirm, Step.READY, Step.RECEIVED, Step.CANCEL]
        return [Step.RECEIVED, Step.CANCEL]

    def _waiting_for(self, order: Order) -> list[str]:
        """Return who still has to confirm an automatic order."""
        if not order.automatic or order.status is not OrderStatus.REQUESTED:
            return []
        return [pid for pid in self._persons(order) if pid not in order.confirmed_by]

    # What people do

    async def async_approve(self, order_id: str, revision: str) -> bool:
        """Approve the text with this revision, and send it if it is a mail."""
        order = self._orders.get(order_id)
        if order is None or Step.APPROVE not in self.steps(order):
            return False
        letter = self.letter(order)
        if letter.revision != revision:
            return False
        now = self._manager.now()
        self._freeze(order, letter, now)
        if letter.channel in (Channel.MAIL, Channel.DRAFT):
            await asyncio.shield(self._start_sending(order, letter))
        else:
            await self._manager.async_changed(now)
        return True

    async def async_step(
        self,
        order_id: str,
        step: Step,
        *,
        person_id: str | None = None,
        amounts: Mapping[str, Decimal] | None = None,
    ) -> bool:
        """Do anything but approving.

        With a person only their items or their confirmation count. `amounts` maps
        medication ids to units, the default is what was ordered.
        """
        order = self._orders.get(order_id)
        if (
            order is None
            or step is Step.APPROVE
            or step not in self.steps(order)
            or (person_id and person_id not in order.person_ids)
        ):
            return False
        now = self._manager.now()
        if step is Step.CONFIRM:
            self._confirm(order, person_id, now)
        elif step is Step.REQUESTED:
            self._clear(order)
            # Whoever says so knows about the order.
            order.confirmed_by = order.person_ids
            self._requested(order, now)
        elif step is Step.READY:
            self._clear(order)
            order.status = OrderStatus.READY
            order.changed_at = order.next_notify = now
        elif step is Step.RECEIVED:
            if not self._receive(order, person_id, amounts or {}, now):
                return False
        elif step is Step.CANCEL:
            for item in order.items:
                self._manager.data.order_pause[item.medication_id] = now + CANCEL_PAUSE
                self._manager.data.automatic_used.add(item.medication_id)
            self._close(order, OrderStatus.CANCELLED, now)
        await self._manager.async_changed(now)
        return True

    async def async_button(self, verb: str, target: str) -> None:
        """Handle a button of a notification."""
        order_id, _, person_id = target.partition("~")
        step = {
            notifier.VERB_ORDER_KNOWN: Step.CONFIRM,
            notifier.VERB_ORDER_REQUESTED: Step.REQUESTED,
            notifier.VERB_ORDER_READY: Step.READY,
            notifier.VERB_ORDER_RECEIVED: Step.RECEIVED,
        }.get(verb)
        if step and person_id:
            await self.async_step(order_id, step, person_id=person_id)

    def _confirm(self, order: Order, person_id: str | None, now: datetime) -> None:
        waiting = [person_id] if person_id else self._waiting_for(order)
        order.confirmed_by = sorted({*order.confirmed_by, *waiting})
        for pid in waiting:
            self._clear(order, pid)
        if not self._waiting_for(order):
            order.unconfirmed = False
            order.next_notify = max(now, order.changed_at + ANSWER_AFTER)

    def _requested(self, order: Order, now: datetime) -> None:
        order.status = OrderStatus.REQUESTED
        order.problem = None
        order.changed_at = now
        order.next_notify = now if self._waiting_for(order) else now + ANSWER_AFTER

    def _receive(
        self,
        order: Order,
        person_id: str | None,
        amounts: Mapping[str, Decimal],
        now: datetime,
    ) -> bool:
        """Book what was picked up, each item exactly once."""
        items = order.items_of(person_id) if person_id else order.items
        items = [item for item in items if item.received is None]
        if not items:
            return False
        for item in items:
            item.received = amounts.get(item.medication_id, item.amount)
            self._manager.book_received(item.medication_id, item.received, now)
        if all(item.received is not None for item in order.items):
            self._close(order, OrderStatus.DONE, now)
        else:
            for pid in order.person_ids:
                if all(item.received is not None for item in order.items_of(pid)):
                    self._clear(order, pid)
        return True

    # Sending

    def _freeze(self, order: Order, letter: Letter, now: datetime) -> None:
        self._clear(order)
        order.status = OrderStatus.APPROVED
        order.problem = None
        order.recipient = letter.recipient
        order.subject = letter.subject
        order.body = letter.body
        order.changed_at = now
        order.next_notify = now + REMIND_EVERY
        self._manager.data.automatic_used.update(
            item.medication_id for item in order.items
        )

    def _start_sending(self, order: Order, letter: Letter) -> asyncio.Task[None]:
        # Set here and not in the task: nothing may start a second one.
        order.sending = True
        task = self._manager.hass.async_create_task(
            self._async_send(order, letter), "pille mail", eager_start=False
        )
        self._sending.add(task)
        task.add_done_callback(self._sending.discard)
        return task

    async def _async_send(self, order: Order, letter: Letter) -> None:
        """Send once. After an unclear result a person decides, never the machine."""
        # On disk first: after a crash the order must not look unsent.
        await self._manager.async_save()
        problem: Problem | None = None
        try:
            async with asyncio.timeout(SEND_TIMEOUT):
                await self._manager.hass.services.async_call(
                    "notify",
                    self._mail_service,
                    {
                        "title": letter.subject,
                        # The Google Mail integration sends HTML.
                        "message": escape(letter.body).replace("\n", "<br>\n"),
                        "target": [letter.recipient],
                        "data": {"send": letter.channel is Channel.MAIL},
                    },
                    blocking=True,
                )
        except Exception as err:  # noqa: BLE001
            problem = Problem.NOT_SENT if _is_unsent(err) else Problem.UNKNOWN
            # Not the error text: it can contain the address.
            _LOGGER.warning("An order could not be sent (%s)", type(err).__name__)
        order.sending = False
        now = self._manager.now()
        if problem:
            self._set_problem(order, problem, now)
        elif letter.channel is Channel.MAIL:
            self._requested(order, now)
        await self._manager.async_changed(now)

    def _set_problem(self, order: Order, problem: Problem, now: datetime) -> None:
        order.problem = problem
        order.changed_at = order.next_notify = now

    # The clock

    def refresh(self, now: datetime) -> bool:
        """Find what has to be ordered, send and remind. Return if data changed."""
        changed = self._find_due(now)
        is_day = DAY_BEGINS <= now.astimezone(self._manager.tz).time() < DAY_ENDS
        for order in self.open_orders():
            if order.sending:
                continue
            if order.status is OrderStatus.DUE and order.automatic:
                if is_day and now >= order.created_at + AUTOMATIC_DELAY:
                    letter = self.letter(order)
                    self._freeze(order, letter, now)
                    self._start_sending(order, letter)
                    changed = True
            elif order.next_notify and order.next_notify <= now:
                escalating = bool(self._waiting_for(order)) and not order.unconfirmed
                if is_day or escalating or order.problem:
                    self._notify(order, now)
                    changed = True
        return changed

    def _find_due(self, now: datetime) -> bool:
        data = self._manager.data
        due = [m for m in self._manager.medications.values() if self._is_due(m, now)]
        due_ids = {medication.id for medication in due}
        used, paused = len(data.automatic_used), len(data.order_pause)
        data.automatic_used &= due_ids
        for medication_id, until in list(data.order_pause.items()):
            if medication_id not in due_ids or until <= now:
                del data.order_pause[medication_id]
        changed = (used, paused) != (len(data.automatic_used), len(data.order_pause))

        ordered = {
            item.medication_id
            for order in self.open_orders()
            if order.status is not OrderStatus.DUE
            for item in order.items
            if item.received is None
        }
        groups: dict[tuple[str | None, bool, bool], list[OrderItem]] = {}
        for medication in due:
            if medication.id in ordered or medication.id in data.order_pause:
                continue
            shopping = not medication.prescription
            doctor = None if shopping else self.doctors.get(medication.doctor_id or "")
            automatic = (
                doctor is not None
                and medication.automatic
                and medication.id not in data.automatic_used
                and self._channel(doctor)[0] is Channel.MAIL
            )
            key = (
                medication.id if shopping else doctor.id if doctor else None,
                shopping,
                automatic,
            )
            groups.setdefault(key, []).append(self._item(medication))

        existing = {
            (
                order.items[0].medication_id if order.shopping else order.doctor_id,
                order.shopping,
                order.automatic,
            ): order
            for order in self.open_orders()
            if order.status is OrderStatus.DUE
        }
        for key, order in existing.items():
            if key not in groups:
                self._clear(order)
                del data.orders[order.id]
                changed = True
        for key, items in groups.items():
            if (order := existing.get(key)) is None:
                target, shopping, automatic = key
                doctor = None if shopping else self.doctors.get(target or "")
                order = Order(
                    id=ulid_now(),
                    doctor_id=doctor.id if doctor else None,
                    doctor_name=doctor.name if doctor else "",
                    shopping=shopping,
                    automatic=automatic,
                    created_at=now,
                    changed_at=now,
                    items=items,
                    next_notify=now,
                )
                data.orders[order.id] = order
                changed = True
            elif order.items != items:
                known = {item.medication_id for item in order.items}
                if {item.medication_id for item in items} - known:
                    order.next_notify = now
                order.items = items
                changed = True
        return changed

    def _is_due(self, medication: Medication, now: datetime) -> bool:
        if not self._manager.is_needed(medication.id):
            return False
        if self._manager.is_low(medication.id) or self._manager.is_empty(medication.id):
            return True
        days = self._manager.supply_days(medication.id)
        if days is None:
            return False
        limit = medication.buffer_days
        if medication.prescription and (
            doctor := self.doctors.get(medication.doctor_id or "")
        ):
            limit += doctor.days_needed(now.astimezone(self._manager.tz).date())
        return days <= limit

    def _item(self, medication: Medication) -> OrderItem:
        return OrderItem(
            medication_id=medication.id,
            name=medication.full_name,
            display_name=medication.display_name,
            unit=medication.unit,
            packages=medication.packages,
            package_size=medication.package_size,
            person_ids=sorted(
                {p.person_id for p in self._manager.medication_plans(medication.id)}
            ),
        )

    # Messages

    def _notify(self, order: Order, now: datetime) -> None:
        """Send what fits the state and plan the next message."""
        recipients = list(self._persons(order))
        order.next_notify = now + REMIND_EVERY
        same_state = _same_state(order)
        must_wait = False
        steps: tuple[tuple[str, str], ...] = ()
        known = (notifier.VERB_ORDER_KNOWN, texts.BUTTON_CONFIRM)
        requested = (notifier.VERB_ORDER_REQUESTED, texts.BUTTON_REQUESTED)
        ready = (notifier.VERB_ORDER_READY, texts.BUTTON_READY)
        received = (notifier.VERB_ORDER_RECEIVED, texts.BUTTON_RECEIVED)
        if order.problem:
            occasion = texts.Occasion(order.problem.value)
        elif order.shopping:
            occasion = texts.Occasion.SHOPPING
            steps = ((notifier.VERB_ORDER_RECEIVED, texts.BUTTON_BOUGHT),)
        elif order.status is OrderStatus.DUE:
            occasion = texts.Occasion.DUE
            if self.letter(order).channel is Channel.NONE:
                occasion = texts.Occasion.DUE_WITHOUT_DOCTOR
                steps = (requested,)
        elif order.status is OrderStatus.APPROVED:
            occasion, steps = texts.Occasion.APPROVED, (requested,)
        elif order.status is OrderStatus.READY:
            occasion, steps = texts.Occasion.READY, (received,)
        elif self._waiting_for(order) and not order.unconfirmed:
            if now >= order.changed_at + self._manager.escalation_limit:
                # Enough. The order stays marked in Home Assistant.
                order.unconfirmed = True
                order.next_notify = order.changed_at + ANSWER_AFTER
                return
            recipients = self._waiting_for(order)
            must_wait = True
            order.next_notify = now + self._manager.escalation_interval
            occasion, steps = texts.Occasion.ORDERED, (known,)
        else:
            occasion, steps = texts.Occasion.NO_ANSWER, (ready, received)
            order.next_notify = now + ANSWER_AFTER

        order.notified = True
        for person_id in recipients:
            items = [i for i in order.items_of(person_id) if i.received is None]
            if not items:
                continue
            target = f"{order.id}~{person_id}"
            known_ids = [
                i.medication_id
                for i in items
                if i.medication_id in self._manager.medications
            ]
            supplies = [self._manager.supply_days(mid) for mid in known_ids]
            self._manager.push(
                person_id,
                texts.order_message(
                    occasion,
                    items,
                    order.doctor_name,
                    person=self._manager.label(person_id),
                    low=any(self._manager.is_low(mid) for mid in known_ids),
                    days=min((d for d in supplies if d is not None), default=None),
                ),
                _tag(order, person_id),
                buttons=[
                    *(notifier.button(verb, target, title) for verb, title in steps),
                    notifier.open_button(),
                ],
                still_valid=lambda pid=person_id: (
                    same_state() and (not must_wait or pid in self._waiting_for(order))
                ),
            )

    def _clear(self, order: Order, person_id: str | None = None) -> None:
        if order.notified:
            for pid in [person_id] if person_id else order.person_ids:
                self._manager.clear_push(pid, _tag(order, pid))

    def _close(self, order: Order, status: OrderStatus, now: datetime) -> None:
        self._clear(order)
        order.status = status
        order.changed_at = now
        order.next_notify = None


def _tag(order: Order, person_id: str) -> str:
    return f"pille_order_{order.id}_{person_id}"


def _same_state(order: Order) -> Callable[[], bool]:
    """Return a check that a message queued now still tells the truth."""
    status, problem = order.status, order.problem
    return lambda: (order.status, order.problem) == (status, problem)


def _is_unsent(err: Exception) -> bool:
    """Return if the mail certainly did not leave.

    Home Assistant refuses with these errors before anything is transmitted, and an
    HTTP status from 400 to 499 means that Google refused.
    """
    if isinstance(err, (HomeAssistantError, vol.Invalid)):
        return True
    status = getattr(err, "status_code", None)
    return isinstance(status, int) and 400 <= status < 500
