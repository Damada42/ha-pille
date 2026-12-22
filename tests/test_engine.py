"""Tests for reminders, stock and escalation, seen from the outside."""

from datetime import timedelta
import logging
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.pille import const as c

from .conftest import (
    ALARM,
    ANNA,
    BERT,
    SKIPPED,
    SNOOZE,
    TAKEN,
    TESTOMED,
    Clock,
    Setup,
    alarm_plan,
    medication,
    person,
    plan,
    press,
    titles,
)

STOCK = "sensor.medikament_1_stock"
OPEN = "sensor.anna_muster_open_doses"
REMINDER = "Testomed 10 mg: 1 Tablette, 08:00 Uhr"
REPEAT = "Offen: Testomed 10 mg, 1 Tablette, 08:00 Uhr"
MISSED = "Verpasst: Testomed 10 mg, 08:00 Uhr"
CLEAR = "clear_notification"
CONFIRMED = "Genommen: Testomed 10 mg, 1 Tablette, 08:00 Uhr"


def value(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, [s.entity_id for s in hass.states.async_all()]
    return state.state


async def test_taken_is_booked_exactly_once(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan())
    await clock(7, 59)
    assert titles(pushes) == []
    await clock(8)
    assert titles(pushes) == [REMINDER]
    assert value(hass, OPEN) == "1"
    assert value(hass, STOCK) == "10.0"
    reminder = pushes[0]

    await press(hass, reminder, TAKEN)
    await press(hass, reminder, TAKEN)
    await press(hass, reminder, SKIPPED)
    await press(hass, reminder, SNOOZE)
    assert value(hass, STOCK) == "9.0"
    assert value(hass, OPEN) == "0"
    assert titles(pushes) == [REMINDER, CLEAR, CONFIRMED]
    assert pushes[1].data["data"]["tag"] == reminder.data["data"]["tag"]

    await clock(20)
    assert len(pushes) == 3


async def test_skip_and_snooze_keep_the_stock(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan())
    await clock(8)
    await press(hass, pushes[0], SNOOZE)
    assert value(hass, OPEN) == "1"
    await clock(8, 14)
    assert titles(pushes) == [REMINDER, CLEAR]
    await clock(8, 15)
    assert titles(pushes) == [REMINDER, CLEAR, REPEAT]
    await press(hass, pushes[2], SKIPPED)
    assert value(hass, OPEN) == "0"
    assert value(hass, STOCK) == "10.0"


async def test_without_escalation_there_is_one_reminder_then_missed(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan())
    await clock(11, 59)
    assert titles(pushes) == [REMINDER]
    await clock(12)
    assert titles(pushes) == [REMINDER, MISSED]
    assert "actions" not in pushes[1].data["data"]
    assert "Nicht eigenmächtig nachholen" in pushes[1].data["message"]
    assert value(hass, STOCK) == "10.0"

    # Taken after all: the log and the stock should tell the truth, once.
    await press(hass, pushes[0], TAKEN)
    await press(hass, pushes[0], TAKEN)
    assert value(hass, STOCK) == "9.0"


async def test_escalation_repeats_until_missed(
    setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(
        person(), medication(), plan(**{c.CONF_ESCALATION: True, c.CONF_LOUD: True})
    )
    await clock(23)
    assert titles(pushes) == [REMINDER] + [REPEAT] * 23 + [MISSED]
    assert pushes[0].data["data"]["channel"] == "PILLE"
    assert pushes[1].data["data"]["channel"] == "alarm_stream"
    assert len({push.data["data"]["tag"] for push in pushes}) == 1


async def test_next_dose_closes_the_previous_one(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan(**{c.CONF_TIMES: ["08:00", "10:00"]}))
    await clock(10)
    assert titles(pushes) == [
        REMINDER,
        MISSED,
        "Testomed 10 mg: 1 Tablette, 10:00 Uhr",
    ]
    assert value(hass, OPEN) == "1"


async def test_two_persons_share_one_stock(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(
        person(),
        person(BERT, "Bert Beispiel"),
        medication(),
        plan(),
        plan("plan_b", **{c.CONF_PERSON: BERT, c.CONF_TIMES: ["09:00"]}),
    )
    assert value(hass, "sensor.medikament_1_supply") == "5"
    await clock(9)
    assert [push.service for push in pushes] == [
        f"mobile_app_{ANNA}",
        f"mobile_app_{BERT}",
    ]
    for push in list(pushes):
        await press(hass, push, TAKEN)
    assert value(hass, STOCK) == "8.0"


async def test_shared_phone_names_the_person(
    setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(
        person(),
        person(BERT, "Bert Beispiel", **{c.CONF_NOTIFY: [f"mobile_app_{ANNA}"]}),
        medication(),
        plan(),
    )
    await clock(8)
    assert titles(pushes) == [f"Anna Muster: {REMINDER}"]


async def test_low_then_empty(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(**{c.CONF_INITIAL_STOCK: 3}), plan())
    low = "binary_sensor.medikament_1_yellow_alert"
    assert value(hass, low) == "off"
    assert value(hass, "binary_sensor.pharmageddon") == "off"

    await clock(8)
    await press(hass, pushes[0], TAKEN)
    assert value(hass, low) == "on"
    assert hass.states.get(STOCK).attributes["icon"] == "mdi:alert"
    shopping = [p for p in pushes if p.data.get("title", "").startswith("Einkaufen")]
    assert len(shopping) == 1
    assert shopping[0].data["title"] == "Einkaufen: Testomed 10 mg, 1 Packung"
    assert shopping[0].data["message"].startswith("Alarmstufe Gelb.")
    assert shopping[0].data["message"].endswith("Der Vorrat reicht noch 2 Tage.")

    pushes.clear()
    await clock(8, days=1)
    assert pushes[0].data["message"].endswith("Alarmstufe Gelb: Bestand niedrig.")
    await press(hass, pushes[0], TAKEN)
    # One tablet left for the next dose: low, but not empty.
    assert value(hass, "binary_sensor.pharmageddon") == "off"
    shopping_again = "Einkaufen: Testomed 10 mg, 1 Packung"
    assert titles(pushes) == [REMINDER, shopping_again, CLEAR, CONFIRMED]

    pushes.clear()
    await clock(8, days=1)
    await press(hass, pushes[0], TAKEN)
    state = hass.states.get("binary_sensor.pharmageddon")
    assert state.state == "on"
    assert state.attributes["medications"] == ["Medikament 1"]
    assert "Testomed 10 mg ist leer" in titles(pushes)

    # Taken although nothing was left: logged, stock stays at zero.
    pushes.clear()
    await clock(8, days=1)
    await press(hass, pushes[0], TAKEN)
    assert value(hass, STOCK) == "0.0"
    assert "Testomed 10 mg: Bestand stimmt nicht" in titles(pushes)


async def test_open_dose_survives_a_restart(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    entry = await setup(person(), medication(), plan(**{c.CONF_ESCALATION: True}))
    await clock(8, 5)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await clock(8, 30)
    assert titles(pushes) == [REMINDER]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert titles(pushes) == [REMINDER, REPEAT]
    await press(hass, pushes[0], TAKEN)
    assert value(hass, STOCK) == "9.0"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert value(hass, STOCK) == "9.0"


@pytest.mark.parametrize(("hour", "expected"), [(11, [REMINDER]), (13, [MISSED])])
async def test_home_assistant_was_down_at_the_time(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    clock: Clock,
    hour: int,
    expected: list[str],
) -> None:
    entry = await setup(person(), medication(), plan())
    assert await hass.config_entries.async_unload(entry.entry_id)
    await clock(hour)
    assert pushes[:] == []
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert titles(pushes) == expected


async def test_new_plan_does_not_look_back(
    setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await clock(9)
    await setup(person(), medication(), plan())
    await clock(20)
    assert titles(pushes) == []


async def test_moving_the_time_does_not_ask_twice(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    entry = await setup(person(), medication(), plan())
    await clock(8)
    await press(hass, pushes[0], TAKEN)
    pushes.clear()
    old = entry.subentries["plan_a"]
    hass.config_entries.async_update_subentry(
        entry, old, data=dict(old.data) | {c.CONF_TIMES: ["09:00"]}
    )
    await hass.async_block_till_done()
    await clock(20)
    assert titles(pushes) == []
    await clock(9, days=1)
    assert titles(pushes) == ["Testomed 10 mg: 1 Tablette, 09:00 Uhr"]


async def test_deleted_person_raises_an_issue(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    clock: Clock,
    issue_registry: Any,
) -> None:
    entry = await setup(person(), medication(), plan())
    await clock(8)
    hass.config_entries.async_remove_subentry(entry, ANNA)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(c.DOMAIN, "orphaned_plans")
    await clock(20)
    assert titles(pushes) == [REMINDER]


async def set_alarm(hass: HomeAssistant, value: str) -> None:
    hass.states.async_set(ALARM, value)
    await hass.async_block_till_done()


async def alarm_setup(hass: HomeAssistant, setup: Setup, alarm: str) -> None:
    hass.states.async_set(ALARM, alarm)
    await setup(person(**{c.CONF_ALARM_SENSOR: ALARM}), medication(), alarm_plan())


async def test_reminder_follows_the_last_ring(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    # 07:30 in Vienna, snoozed once.
    await alarm_setup(hass, setup, "2026-01-12T06:30:00+00:00")
    await clock(7, 30)
    await set_alarm(hass, "2026-01-12T06:40:00+00:00")
    await clock(7, 40)
    await set_alarm(hass, "2026-01-13T06:30:00+00:00")
    await clock(7, 59)
    assert titles(pushes) == []
    await clock(8)
    assert titles(pushes) == [REMINDER]
    await press(hass, pushes[0], TAKEN)
    # Nine tablets left, today's latest time no longer needs one.
    assert value(hass, "sensor.medikament_1_supply") == "10"
    # Neither the latest time nor another alarm ask again today.
    await set_alarm(hass, "2026-01-12T08:00:00+00:00")
    await clock(20)
    assert titles(pushes) == [REMINDER, CLEAR, CONFIRMED]


async def test_alarm_switched_off_or_stuck_uses_the_latest_time(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await alarm_setup(hass, setup, "2026-01-12T06:30:00+00:00")
    await clock(7, 20)
    await set_alarm(hass, "unavailable")
    await clock(9, 59)
    assert titles(pushes) == []
    await clock(10)
    assert titles(pushes) == ["Testomed 10 mg: 1 Tablette, 10:00 Uhr"]
    await press(hass, pushes[0], TAKEN)

    pushes.clear()
    await set_alarm(hass, "2026-01-05T06:30:00+00:00")
    await clock(9, 59, days=1)
    assert titles(pushes) == []
    await clock(10)
    assert len(pushes) == 1


async def test_nothing_private_in_the_log(
    hass: HomeAssistant,
    setup: Setup,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The push fails here because no notify action exists."""
    caplog.set_level(logging.DEBUG, logger="custom_components.pille")
    await setup(person(), medication(), plan(**{c.CONF_ESCALATION: True}))
    await clock(8, 20)
    ours = [r.getMessage() for r in caplog.records if "pille" in r.name]
    assert any("could not be sent" in message for message in ours)
    # The debug log of Home Assistant itself shows every action call.
    visible = [
        r.getMessage()
        for r in caplog.records
        if r.name.startswith("custom_components.pille") or r.levelno > logging.DEBUG
    ]
    for secret in ("Testomed", "Muster", "mobile_app_person", "Tablette"):
        assert secret not in "\n".join(visible)


async def test_catching_up_is_limited(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup(person(), medication(), plan())
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.tick(timedelta(days=60))
    async_fire_time_changed(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    doses = entry.runtime_data.data.doses.values()
    assert len(doses) == 30
    assert {dose.status for dose in doses} == {"missed"}
    assert titles(pushes) == [MISSED]
    assert entry.runtime_data.stock(TESTOMED) == 10


async def test_the_doctor_speaks(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan(**{c.CONF_ESCALATION: True}))
    await clock(8, 10)
    assert [call.data["message"] for call in pushes] == [
        "Ich bin Arzt und kein Wecker! Aber es ist 08:00 Uhr.",
        "Verdammt, Anna, die Tablette schluckt sich nicht von selbst!",
    ]
    await press(hass, pushes[1], TAKEN)
    confirmation = pushes[-1].data
    assert confirmation["message"] == "Faszinierend. Er hat auf mich gehört."
    # Quiet, gone after a while, and not removed together with the reminder.
    assert confirmation["data"]["importance"] == "low"
    assert confirmation["data"]["timeout"] == 30
    assert confirmation["data"]["tag"] != pushes[-2].data["data"]["tag"]


@pytest.mark.parametrize(
    ("unit", "amount", "message"),
    [
        ("Kapsel", 2, "Verdammt, Anna, die Kapseln schlucken sich nicht von selbst!"),
        ("Hub", 1, "Verdammt, Anna, das erledigt sich nicht von selbst!"),
    ],
)
async def test_only_what_is_swallowed_gets_swallowed(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    clock: Clock,
    unit: str,
    amount: int,
    message: str,
) -> None:
    await setup(
        person(),
        medication(**{c.CONF_UNIT: unit}),
        plan(**{c.CONF_ESCALATION: True, c.CONF_DOSE: amount}),
    )
    await clock(8, 10)
    assert pushes[1].data["message"] == message


async def test_a_late_reminder_does_not_claim_a_wrong_time(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    entry = await setup(person(), medication(), plan())
    assert await hass.config_entries.async_unload(entry.entry_id)
    await clock(9)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert titles(pushes) == [REMINDER]
    assert "es ist" not in pushes[0].data["message"].replace("Es ist so weit", "")
