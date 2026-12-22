"""Tests for the setup flows, the calendar and the actions."""

from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError, Unauthorized
import pytest
from pytest_homeassistant_custom_component.common import MockUser

from custom_components.pille import const as c
from custom_components.pille.diagnostics import async_get_config_entry_diagnostics

from .conftest import (
    ALARM,
    ANNA,
    BERT,
    PLACEBOL,
    TAKEN,
    TESTOMED,
    VIENNA,
    Clock,
    Setup,
    medication,
    person,
    plan,
    press,
)

OPEN = "sensor.anna_muster_open_doses"
STOCK = "sensor.medikament_1_stock"


async def add(
    hass: HomeAssistant, entry: Any, kind: str, *steps: dict[str, Any]
) -> dict[str, Any]:
    """Run an add flow and return the last result."""
    flows = hass.config_entries.subentries
    result = await flows.async_init(
        (entry.entry_id, kind), context={"source": SOURCE_USER}
    )
    for step in steps:
        assert result["type"] is FlowResultType.FORM, result
        result = await flows.async_configure(result["flow_id"], step)
    await hass.async_block_till_done()
    return result


async def change(
    hass: HomeAssistant, entry: Any, sid: str, *steps: dict[str, Any]
) -> dict[str, Any]:
    """Run a change flow and return the last result."""
    result = await entry.start_subentry_reconfigure_flow(hass, sid)
    for step in steps:
        assert result["type"] is FlowResultType.FORM, result
        result = await hass.config_entries.subentries.async_configure(
            result["flow_id"], step
        )
    await hass.async_block_till_done()
    return result


BASICS = {
    c.CONF_PERSON: ANNA,
    c.CONF_MEDICATION: TESTOMED,
    c.CONF_DOSE: 1,
    c.CONF_RHYTHM: "daily",
    c.CONF_TIMING: "fixed",
    c.CONF_ESCALATION: False,
    c.CONF_LOUD: False,
}


async def test_complete_setup_through_the_ui(
    hass: HomeAssistant, pushes: list[ServiceCall], clock: Clock
) -> None:
    result = await hass.config_entries.flow.async_init(
        c.DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    await hass.async_block_till_done()

    result = await add(hass, entry, c.SUBENTRY_PLAN)
    assert result["reason"] == "person_and_medication_first"

    result = await add(
        hass,
        entry,
        c.SUBENTRY_PERSON,
        {
            c.CONF_NAME: " Anna Muster ",
            c.CONF_NOTIFY: [f"mobile_app_{ANNA}"],
            c.CONF_SHOW_ON_LOCK_SCREEN: False,
        },
    )
    assert result["title"] == "Anna Muster"
    result = await add(
        hass,
        entry,
        c.SUBENTRY_MEDICATION,
        {
            c.CONF_NAME: "Testomed",
            c.CONF_PRESCRIPTION: True,
            c.CONF_UNIT: "Tablette",
            c.CONF_PACKAGE_SIZE: 30,
            c.CONF_MIN_STOCK: 5,
            c.CONF_INITIAL_STOCK: 12.5,
        },
        {c.CONF_PACKAGES: 1, c.CONF_BUFFER_DAYS: 0, c.CONF_AUTOMATIC: False},
    )
    # Without a display name nothing in Home Assistant reveals the medication.
    assert result["title"] == "Medikament 1"
    ids = {s.subentry_type: sid for sid, s in entry.subentries.items()}
    basics = BASICS | {
        c.CONF_PERSON: ids[c.SUBENTRY_PERSON],
        c.CONF_MEDICATION: ids[c.SUBENTRY_MEDICATION],
    }
    result = await add(
        hass, entry, c.SUBENTRY_PLAN, basics, {c.CONF_TIMES: ["20:00", "08:00"]}
    )
    assert result["title"] == "Anna Muster: Medikament 1"
    assert result["data"][c.CONF_TIMES] == ["08:00", "20:00"]

    assert hass.states.get(STOCK).state == "12.5"
    await clock(8)
    assert pushes[0].data["title"] == "Testomed: 1 Tablette, 08:00 Uhr"
    states = " ".join(str(state.as_dict()) for state in hass.states.async_all())
    assert "Testomed" not in states


async def test_prescription_belongs_to_one_person(
    hass: HomeAssistant, setup: Setup
) -> None:
    entry = await setup(
        person(),
        person(BERT, "Bert Beispiel"),
        medication(**{c.CONF_PRESCRIPTION: True}),
        medication(PLACEBOL, **{c.CONF_DISPLAY_NAME: "Medikament 2"}),
        plan(),
    )
    bert = BASICS | {c.CONF_PERSON: BERT}
    result = await add(hass, entry, c.SUBENTRY_PLAN, bert)
    assert result["errors"] == {c.CONF_MEDICATION: "prescription_shared"}

    for who in (ANNA, BERT):
        shared = BASICS | {c.CONF_PERSON: who, c.CONF_MEDICATION: PLACEBOL}
        result = await add(
            hass, entry, c.SUBENTRY_PLAN, shared, {c.CONF_TIMES: ["08:00"]}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY

    # Declaring the shared medication prescription-only afterwards fails too.
    values = {
        c.CONF_NAME: "Placebol",
        c.CONF_PRESCRIPTION: True,
        c.CONF_UNIT: "Kapsel",
        c.CONF_PACKAGE_SIZE: 10,
        c.CONF_MIN_STOCK: 0,
    }
    result = await change(hass, entry, PLACEBOL, values)
    assert result["errors"] == {c.CONF_PRESCRIPTION: "prescription_shared"}


async def test_changing_a_medication_keeps_the_stock(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    entry = await setup(person(), medication(), plan())
    await clock(8)
    await press(hass, pushes[0], TAKEN)
    values = {
        c.CONF_NAME: "Testomed Neu",
        c.CONF_PRESCRIPTION: True,
        c.CONF_UNIT: "Tablette",
        c.CONF_PACKAGE_SIZE: 50,
        c.CONF_MIN_STOCK: 9.5,
    }
    reorder = {c.CONF_PACKAGES: 1, c.CONF_BUFFER_DAYS: 0, c.CONF_AUTOMATIC: False}
    result = await change(hass, entry, TESTOMED, values, reorder)
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries[TESTOMED].title == "Medikament 1"
    assert hass.states.get(STOCK).state == "9.0"
    assert hass.states.get("binary_sensor.medikament_1_yellow_alert").state == "on"


@pytest.mark.parametrize(
    ("basics", "details", "errors"),
    [
        ({}, {c.CONF_TIMES: ["8 Uhr"]}, {c.CONF_TIMES: "invalid_time"}),
        ({}, {c.CONF_TIMES: []}, {c.CONF_TIMES: "time_required"}),
        (
            {},
            {
                c.CONF_TIMES: ["08:00"],
                c.CONF_START_DATE: "2026-02-02",
                c.CONF_END_DATE: "2026-02-01",
            },
            {c.CONF_END_DATE: "end_before_start"},
        ),
        (
            {c.CONF_RHYTHM: "weekdays"},
            {c.CONF_TIMES: ["08:00"], c.CONF_WEEKDAYS: []},
            {c.CONF_WEEKDAYS: "weekday_required"},
        ),
        (
            {c.CONF_TIMING: "alarm"},
            {
                c.CONF_ALARM_MINUTES: 5,
                c.CONF_ALARM_FROM: "06:00:00",
                c.CONF_ALARM_TO: "05:00:00",
                c.CONF_ALARM_LATEST: "09:00:00",
            },
            {c.CONF_ALARM_TO: "window_empty"},
        ),
        (
            {c.CONF_TIMING: "alarm"},
            {
                c.CONF_ALARM_MINUTES: 5,
                c.CONF_ALARM_FROM: "06:00:00",
                c.CONF_ALARM_TO: "09:00:00",
                c.CONF_ALARM_LATEST: "05:00:00",
            },
            {c.CONF_ALARM_LATEST: "latest_before_window"},
        ),
    ],
)
async def test_mistakes_in_days_and_times(
    hass: HomeAssistant,
    setup: Setup,
    basics: dict[str, Any],
    details: dict[str, Any],
    errors: dict[str, str],
) -> None:
    entry = await setup(person(**{c.CONF_ALARM_SENSOR: ALARM}), medication())
    result = await add(hass, entry, c.SUBENTRY_PLAN, BASICS | basics, details)
    assert result["errors"] == errors


async def test_alarm_needs_a_sensor(hass: HomeAssistant, setup: Setup) -> None:
    entry = await setup(person(), medication())
    basics = BASICS | {c.CONF_TIMING: "alarm"}
    result = await add(hass, entry, c.SUBENTRY_PLAN, basics)
    assert result["errors"] == {c.CONF_TIMING: "no_alarm_sensor"}


async def test_options_apply(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    entry = await setup(person(), medication(), plan(**{c.CONF_ESCALATION: True}))
    result = await hass.config_entries.options.async_init(entry.entry_id)
    options = c.DEFAULT_OPTIONS | {
        c.OPT_REPEAT_MINUTES: 30,
        c.OPT_MISSED_AFTER_HOURS: 1,
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], options | {c.OPT_MAIL_DRAFT: False}
    )
    await hass.async_block_till_done()
    await clock(12)
    assert len(pushes) == 3


async def call(
    hass: HomeAssistant, service: str, context: Context | None = None, **data: Any
) -> Any:
    return await hass.services.async_call(
        c.DOMAIN,
        service,
        data,
        blocking=True,
        context=context,
        return_response=service == "get_log",
    )


async def test_actions(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan(**{c.CONF_TIMES: ["08:00", "12:00"]}))
    with pytest.raises(ServiceValidationError):
        await call(hass, "confirm_dose", person=OPEN)
    with pytest.raises(ServiceValidationError):
        await call(hass, "confirm_dose", person=STOCK)

    await clock(8)
    await call(hass, "confirm_dose", person=OPEN)
    assert hass.states.get(STOCK).state == "9.0"
    await call(hass, "undo_dose", person=OPEN)
    assert hass.states.get(STOCK).state == "10.0"
    assert hass.states.get(OPEN).state == "1"
    await call(hass, "skip_dose", person=OPEN)
    assert hass.states.get(STOCK).state == "10.0"

    dose_id = pushes[0].data["data"]["tag"]
    with pytest.raises(ServiceValidationError):
        await call(hass, "confirm_dose", dose_id=dose_id)
    await call(hass, "undo_dose", dose_id=dose_id)
    await clock(12)
    await call(hass, "confirm_dose", dose_id=dose_id)
    # The noon dose is open now, so the morning dose cannot be reopened.
    await call(hass, "undo_dose", dose_id=dose_id)
    assert hass.states.get(OPEN).state == "1"
    assert hass.states.get(STOCK).state == "10.0"

    await call(hass, "set_stock", medication=STOCK, amount=0.5)
    assert hass.states.get(STOCK).state == "0.5"
    assert hass.states.get("binary_sensor.pharmageddon").state == "on"


async def test_only_admin_and_owner_may_read_the_log(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    users = {
        name: MockUser(id=name, name=name).add_to_hass(hass)
        for name in ("owner", "stranger")
    }
    admin = MockUser(id="boss", is_owner=True).add_to_hass(hass)
    await setup(person(**{c.CONF_HA_USER: "owner"}), medication(), plan())
    await clock(8)
    await press(hass, pushes[0], TAKEN)

    for user in (admin, users["owner"]):
        log = await call(hass, "get_log", Context(user_id=user.id), person=OPEN)
        assert [(d["medication"], d["status"]) for d in log["doses"]] == [
            ("Testomed 10 mg", "taken")
        ]
    with pytest.raises(Unauthorized):
        await call(hass, "get_log", Context(user_id=users["stranger"].id), person=OPEN)


async def test_calendar_shows_log_and_plan(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), medication(), plan())
    await clock(8)
    await press(hass, pushes[0], TAKEN)
    start = datetime(2026, 1, 12, tzinfo=VIENNA)
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": "calendar.anna_muster_computer_s_log",
            "start_date_time": start,
            "end_date_time": start + timedelta(days=2),
        },
        blocking=True,
        return_response=True,
    )
    events = result["calendar.anna_muster_computer_s_log"]["events"]
    assert [event["summary"] for event in events] == [
        "Medikament 1: 1 Tablette (genommen um 08:00 Uhr)",
        "Medikament 1: 1 Tablette",
    ]


async def test_diagnostics_are_anonymous(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    entry = await setup(person(), medication(), plan())
    await clock(8)
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    for secret in ("Testomed", "Medikament", "Muster", ANNA):
        assert secret not in text


async def test_removing_pille_deletes_the_data(
    hass: HomeAssistant, setup: Setup, hass_storage: dict[str, Any]
) -> None:
    entry = await setup(person(), medication(), plan())
    assert "pille.pille_entry" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert "pille.pille_entry" not in hass_storage
