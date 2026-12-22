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

_REMINDER = (
    "Ich bin Arzt, kein Wecker. Erledigen und Knopf drücken.",
    "Es ist so weit. Nein, du kannst das nicht mit mir ausdiskutieren.",
    "Meine Krankenstation, meine Regeln. Erledigen, bestätigen, weitermachen.",
)
_REPEAT = (
    "Ich frage noch einmal. Ich habe Zeit, und ich bin stur.",
    "Immer noch nichts. Ignorieren ist keine anerkannte Therapie.",
    "Du liest das, ich weiß es. Der Knopf ist direkt darunter.",
)
MISSED = (
    "Nicht eigenmächtig nachholen. Bei Fragen Arzt oder Apotheke anrufen, "
    "die sind auch netter als ich."
)
LOW = "Ich kann viel, aber Tabletten herbeireden gehört nicht dazu."
EMPTY = "Pharmageddon. Genau davor habe ich gewarnt."
STOCK_MISMATCH = (
    "Laut meinen Büchern war nicht genug da. Zähl nach und korrigiere den Bestand."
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


def reminder(dose: Dose, tz: tzinfo, *, low_stock: bool, person: str | None) -> Text:
    """Return the text for a due dose. `person` is set on shared phones."""
    what = dose.medication_name
    quantity = format_quantity(dose.amount, dose.unit)
    if dose.notified:
        title = f"Offen: {what}, {quantity}, {_clock(dose.due, tz)}"
        message = _pick(_REPEAT, dose)
    else:
        title = f"{what}: {quantity}, {_clock(dose.due, tz)}"
        message = _pick(_REMINDER, dose)
    if low_stock:
        message += " Bestand niedrig."
    return Text(_for(person) + title, message)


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
