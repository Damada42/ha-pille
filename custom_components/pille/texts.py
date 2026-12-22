"""Notification texts in the voice of a grumpy ship's doctor.

The title always states medication, dose and time plainly. Only the message below
grumbles, and it never suggests changing or catching up on a dose.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, tzinfo
from decimal import Decimal
import zlib

from .models import Dose, Medication

BUTTON_TAKEN = "Genommen"
BUTTON_SNOOZE = "Später"
BUTTON_SKIPPED = "Ausgelassen"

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
