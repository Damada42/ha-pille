"""Notification texts in the voice of a grumpy ship's doctor.

The title always states medication, dose and time plainly. Only the message below
grumbles, and it never suggests changing or catching up on a dose.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, tzinfo
from decimal import Decimal
from enum import StrEnum
import re
import zlib

from .models import Doctor, Dose, Medication, Order, OrderItem, OrderStatus, Problem

BUTTON_TAKEN = "Genommen"
BUTTON_SNOOZE = "Später"
BUTTON_SKIPPED = "Ausgelassen"
BUTTON_VIEW = "Ansehen"
BUTTON_CONFIRM = "Bestätigen"
BUTTON_REQUESTED = "Angefordert"
BUTTON_READY = "Rezept da"
BUTTON_RECEIVED = "Abgeholt"
BUTTON_BOUGHT = "Gekauft"

_PLURALS = {
    "Tablette": "Tabletten",
    "Kapsel": "Kapseln",
    "Ampulle": "Ampullen",
    "Hub": "Hübe",
    "Messlöffel": "Messlöffel",
    "Beutel": "Beutel",
}

# Only these units are certain to be swallowed.
_SWALLOWED = {"Tablette", "Kapsel"}

_REMINDER_LATE = (
    "Ich bin Arzt und kein Wecker! Erledigen und Knopf drücken.",
    "Es ist so weit. Nein, du kannst das nicht mit mir ausdiskutieren.",
    "Meine Krankenstation, meine Regeln. Erledigen, bestätigen, weitermachen.",
)
_REPEAT = (
    "Verdammt, {name}, ich bin Arzt und keine Warteschleife!",
    "Ich frage noch einmal, {name}. Ich habe Zeit, und ich bin stur.",
    "Immer noch nichts. Ignorieren ist keine anerkannte Therapie.",
    "Du liest das, {name}, ich weiß es. Der Knopf ist direkt darunter.",
)
TAKEN = "Faszinierend. Er hat auf mich gehört."
MISSED = (
    "Nicht eigenmächtig nachholen. Bei Fragen Arzt oder Apotheke anrufen, "
    "die sind auch netter als ich."
)
LOW = "Alarmstufe Gelb. Ich bin Arzt und kein Apotheker, kümmere dich um Nachschub."
EMPTY = "Alarmstufe Rot. Er ist leer, Jim."
STOCK_MISMATCH = (
    "Laut meinem Computerlogbuch war nicht genug da. "
    "Zähl nach und korrigiere den Bestand."
)


@dataclass(frozen=True, slots=True)
class Text:
    """Title and message of a notification."""

    title: str
    message: str


def format_amount(amount: Decimal) -> str:
    """Return a number the German way, without trailing zeros."""
    return f"{amount.normalize():f}".replace(".", ",")


def format_quantity(amount: Decimal, unit: str) -> str:
    """Return an amount with its unit."""
    if amount > 1:
        unit = _PLURALS.get(unit, unit)
    return f"{format_amount(amount)} {unit}"


def plural(unit: str) -> str:
    """Return the plural of a known unit."""
    return _PLURALS.get(unit, unit)


def _pick(variants: tuple[str, ...], dose: Dose) -> str:
    """Pick a line that stays the same for the same message."""
    return variants[zlib.crc32(f"{dose.id}{dose.notified}".encode()) % len(variants)]


def _clock(moment: datetime, tz: tzinfo) -> str:
    return f"{moment.astimezone(tz):%H:%M} Uhr"


def _second_reminder(dose: Dose, name: str) -> str:
    if dose.unit not in _SWALLOWED:
        return f"Verdammt, {name}, das erledigt sich nicht von selbst!"
    if dose.amount > 1:
        units = plural(dose.unit)
        return f"Verdammt, {name}, die {units} schlucken sich nicht von selbst!"
    return f"Verdammt, {name}, die {dose.unit} schluckt sich nicht von selbst!"


def reminder(
    dose: Dose, tz: tzinfo, now: datetime, *, low_stock: bool, name: str, shared: bool
) -> Text:
    """Return the text for a due dose. Shared phones show the name in the title."""
    what = dose.medication_name
    quantity = format_quantity(dose.amount, dose.unit)
    clock = _clock(dose.due, tz)
    if dose.notified:
        title = f"Offen: {what}, {quantity}, {clock}"
    else:
        title = f"{what}: {quantity}, {clock}"
    # The first name is enough to be scolded.
    first_name = name.split()[0]
    if dose.notified == 1:
        message = _second_reminder(dose, first_name)
    elif dose.notified:
        message = _pick(_REPEAT, dose).format(name=first_name)
    elif _clock(now, tz) == clock:
        message = f"Ich bin Arzt und kein Wecker! Aber es ist {clock}."
    else:
        message = _pick(_REMINDER_LATE, dose)
    if low_stock:
        message += " Alarmstufe Gelb: Bestand niedrig."
    return Text(_for(name if shared else None) + title, message)


def taken(dose: Dose, tz: tzinfo, *, person: str | None) -> Text:
    """Return the text after a dose was confirmed."""
    quantity = format_quantity(dose.amount, dose.unit)
    return Text(
        f"{_for(person)}Genommen: {dose.medication_name}, {quantity}, "
        f"{_clock(dose.due, tz)}",
        TAKEN,
    )


def missed(dose: Dose, tz: tzinfo, *, person: str | None) -> Text:
    """Return the text for a missed dose."""
    return Text(
        f"{_for(person)}Verpasst: {dose.medication_name}, {_clock(dose.due, tz)}",
        MISSED,
    )


def low_stock(medication: Medication, days: int | None) -> Text:
    """Return the text for a stock below the minimum."""
    if days is None:
        return Text(f"{medication.full_name}: Bestand niedrig", LOW)
    unit = "Tag" if days == 1 else "Tage"
    return Text(f"{medication.full_name} reicht noch {days} {unit}", LOW)


def empty_stock(medication: Medication) -> Text:
    """Return the text for a stock that does not cover the next dose."""
    return Text(f"{medication.full_name} ist leer", EMPTY)


def stock_mismatch(medication: Medication) -> Text:
    """Return the text after a dose was taken that the stock did not cover."""
    return Text(f"{medication.full_name}: Bestand stimmt nicht", STOCK_MISMATCH)


def _for(person: str | None) -> str:
    return f"{person}: " if person else ""


# The replicator

DEFAULT_SUBJECT = "Rezeptanforderung für {personen}"
DEFAULT_TEMPLATE = """Guten Tag {arzt},

bitte stellen Sie für folgende Medikamente ein Rezept aus:

{medikamente}

Vielen Dank und freundliche Grüße
{personen}"""
PLACEHOLDERS = frozenset({"arzt", "personen", "medikamente"})
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


class Occasion(StrEnum):
    """Why a message about an order is sent."""

    DUE = "due"
    DUE_WITHOUT_DOCTOR = "due_without_doctor"
    SHOPPING = "shopping"
    APPROVED = "approved"
    ORDERED = "ordered"
    NO_ANSWER = "no_answer"
    READY = "ready"
    NOT_SENT = "not_sent"
    UNKNOWN = "unknown"


_ORDER = {
    Occasion.DUE: (
        "Zu bestellen",
        "Nachschub ist bereit zum Beamen. Ohne deine Freigabe geht nichts hinaus.",
    ),
    Occasion.DUE_WITHOUT_DOCTOR: (
        "Zu bestellen",
        "Der Vorrat geht zur Neige, und ich kenne keinen Arzt dazu. Außer mir.",
    ),
    Occasion.SHOPPING: (
        "Einkaufen",
        "Der Replikator streikt. Du musst selbst in die Apotheke.",
    ),
    Occasion.APPROVED: (
        "Noch anzufordern",
        "Freigegeben ist nicht angefordert. Den Rest musst du selbst erledigen.",
    ),
    Occasion.ORDERED: (
        "Bestellt",
        "Die Mail ist raus. Bestätigen, sonst frage ich weiter. Du kennst mich.",
    ),
    Occasion.NO_ANSWER: (
        "Noch kein Rezept",
        "Seit Tagen Funkstille. Frag nach, ich sende nicht noch einmal.",
    ),
    Occasion.READY: (
        "Abholen",
        "Das Rezept ist da. Ich bin Arzt und kein Botenjunge, geh es holen.",
    ),
    Occasion.NOT_SENT: (
        "Nicht gesendet",
        "Ich bin Arzt und kein Kommunikationsoffizier! Die Mail ging nicht hinaus. "
        "Sieh in PILLE nach.",
    ),
    Occasion.UNKNOWN: (
        "Versand unklar",
        "Sieh im Gesendet-Ordner nach, bevor du noch einmal sendest.",
    ),
}


_STILL_TO_ORDER = (Occasion.DUE, Occasion.DUE_WITHOUT_DOCTOR, Occasion.SHOPPING)


def fill(template: str, values: Mapping[str, str]) -> str:
    """Replace the placeholders and leave everything else alone."""
    return _PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), template)


def unknown_placeholders(template: str) -> set[str]:
    """Return placeholders that nobody would fill."""
    return set(_PLACEHOLDER.findall(template)) - PLACEHOLDERS


def packages(count: int) -> str:
    """Return a number of packages."""
    return "1 Packung" if count == 1 else f"{count} Packungen"


def letter(order: Order, persons: Mapping[str, str], doctor: Doctor) -> tuple[str, str]:
    """Return subject and body for a doctor. Polite, without any grumbling."""
    lines = []
    for item in order.items:
        size = format_quantity(item.package_size, item.unit)
        names = ", ".join(persons[p] for p in item.person_ids if p in persons)
        lines.append(f"- {item.name}, {packages(item.packages)} zu {size}, für {names}")
    values = {
        "arzt": doctor.name,
        "personen": ", ".join(persons.values()),
        "medikamente": "\n".join(lines),
    }
    subject = fill(doctor.subject or DEFAULT_SUBJECT, values)
    return " ".join(subject.split()), fill(doctor.template or DEFAULT_TEMPLATE, values)


def item_list(items: Iterable[OrderItem], *, display: bool = False) -> str:
    """Return the medications of an order in one line."""
    return "; ".join(
        f"{item.display_name if display else item.name}, {packages(item.packages)}"
        for item in items
    )


def order_message(
    occasion: Occasion,
    items: list[OrderItem],
    doctor: str,
    *,
    person: str | None,
    low: bool,
    days: int | None,
) -> Text:
    """Return the text for one person about their part of an order."""
    what, message = _ORDER[occasion]
    where = f" bei {doctor}" if doctor else ""
    if occasion in _STILL_TO_ORDER:
        if low:
            message = f"Alarmstufe Gelb. {message}"
        if days is not None:
            unit = "Tag" if days == 1 else "Tage"
            message += f" Der Vorrat reicht noch {days} {unit}."
    return Text(f"{_for(person)}{what}: {item_list(items)}{where}", message)


_STATUS = {
    OrderStatus.DUE: "Zu bestellen",
    OrderStatus.APPROVED: "Freigegeben, noch nicht angefordert",
    OrderStatus.REQUESTED: "Angefordert",
    OrderStatus.READY: "Rezept da, abholen",
    OrderStatus.DONE: "Erledigt",
    OrderStatus.CANCELLED: "Abgebrochen",
}
_PROBLEM = {
    Problem.NOT_SENT: "Nicht gesendet",
    Problem.UNKNOWN: "Versand unklar, im Gesendet-Ordner nachsehen",
}


def _order_state(order: Order) -> str:
    if order.sending:
        return "Wird gesendet"
    if order.problem:
        return _PROBLEM[order.problem]
    if order.shopping:
        return "Einkaufen"
    if order.unconfirmed:
        return f"{_STATUS[order.status]}, unbestätigt"
    return _STATUS[order.status]


def order_title(order: Order) -> str:
    """Return one line that tells orders apart."""
    where = f" bei {order.doctor_name}" if order.doctor_name else ""
    return f"{_order_state(order)}: {item_list(order.items)}{where}"


def order_details(
    order: Order,
    channel: str,
    recipient: str,
    subject: str,
    body: str,
    doctor: Doctor | None,
) -> str:
    """Return the full view of an order as Markdown."""
    parts = [f"**{order_title(order)}**"]
    if order.automatic:
        parts.append("Automatische Bestellung")
    if channel in ("mail", "draft", "copy"):
        parts.append(f"An: {recipient}")
    elif channel == "phone":
        parts.append(f"Telefon: {recipient}")
    elif channel == "form":
        parts.append(f"Formular: [{recipient}](<{recipient}>)")
    if doctor and doctor.hours:
        parts.append(f"Ordinationszeiten: {doctor.hours}")
    if doctor and doctor.vacation_from and doctor.vacation_to:
        parts.append(
            f"Urlaub: {doctor.vacation_from:%d.%m.%Y} bis {doctor.vacation_to:%d.%m.%Y}"
        )
    if body:
        # A code block shows the text unchanged and can be copied. The fence has to
        # be longer than any in the text.
        longest = max((len(run) for run in re.findall("`+", body)), default=0)
        fence = "`" * max(3, longest + 1)
        parts += [f"Betreff: {subject}", f"{fence}\n{body}\n{fence}"]
    return "\n\n".join(parts)
