"""Tests for reordering. No test sends anything, all addresses are invented."""

import logging
from typing import Any

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockUser,
    async_mock_service,
)

from custom_components.pille import const as c

from .conftest import (
    ANNA,
    BERT,
    DOCTOR,
    PLACEBOL,
    TESTOMED,
    Clock,
    Setup,
    doctor,
    medication,
    person,
    plan,
    press,
    titles,
)

STATUS = "sensor.dr_muster_order_status"
STOCK = "sensor.medikament_1_stock"
OPEN_ORDERS = "sensor.pille_replicator"
DUE = "Zu bestellen: Testomed 10 mg, 1 Packung bei Dr. Muster"
ORDERED = "Bestellt: Testomed 10 mg, 1 Packung bei Dr. Muster"
NO_ANSWER = "Noch kein Rezept: Testomed 10 mg, 1 Packung bei Dr. Muster"
MAIL_OPTION = {c.OPT_MAIL_SERVICE: "gmail"}


def rx(sid: str = TESTOMED, **data: Any) -> dict[str, Any]:
    """Return a prescription-only medication that is due at once."""
    return medication(
        sid,
        **{
            c.CONF_PRESCRIPTION: True,
            c.CONF_DOCTOR: DOCTOR,
            c.CONF_BUFFER_DAYS: 7,
        }
        | data,
    )


def evening(sid: str = "plan_a", **data: Any) -> dict[str, Any]:
    """Return a plan that stays out of the way."""
    return plan(sid, **{c.CONF_TIMES: ["23:00"]} | data)


@pytest.fixture
def mails(hass: HomeAssistant) -> list[ServiceCall]:
    """Record all mails."""
    return async_mock_service(hass, "notify", "gmail")


async def orders(hass: HomeAssistant, context: Context | None = None) -> list[Any]:
    result = await hass.services.async_call(
        c.DOMAIN,
        "get_orders",
        {},
        blocking=True,
        return_response=True,
        context=context,
    )
    return result["orders"]


async def step(
    hass: HomeAssistant, name: str, context: Context | None = None, **data: Any
) -> None:
    order = (await orders(hass))[0]
    if name == "approve":
        data.setdefault("revision", order["revision"])
    await hass.services.async_call(
        c.DOMAIN,
        "update_order",
        {"order_id": order["order_id"], "step": name} | data,
        blocking=True,
        context=context,
    )
    await hass.async_block_till_done()


def state(hass: HomeAssistant, entity_id: str) -> str:
    found = hass.states.get(entity_id)
    assert found, [s.entity_id for s in hass.states.async_all()]
    return found.state


def order_titles(pushes: list[ServiceCall]) -> list[str]:
    """Return titles about orders."""
    return [title for title in titles(pushes) if "Packung" in title]


async def test_nothing_leaves_without_approval(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
) -> None:
    await setup(person(), doctor(), rx(), evening(), **MAIL_OPTION)
    assert state(hass, STATUS) == "due"
    # Before 08:00 nobody is bothered.
    await clock(7, 59)
    assert order_titles(pushes) == []
    await clock(8)
    assert order_titles(pushes) == [DUE]
    assert "Beamen" in pushes[0].data["message"]
    assert [b["action"] for b in pushes[0].data["data"]["actions"]] == ["URI"]
    await clock(9, days=2, step=30)
    assert order_titles(pushes) == [DUE] * 3
    assert mails == []


async def test_from_approval_to_pickup(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
) -> None:
    await setup(person(), doctor(), rx(), evening(), **MAIL_OPTION)
    order = (await orders(hass))[0]
    assert order["channel"] == "mail"
    assert (
        "- Testomed 10 mg, 1 Packung zu 30 Tabletten, für Anna Muster"
        in (order["body"])
    )
    await step(hass, "approve")
    assert len(mails) == 1
    assert mails[0].data["target"] == ["ordination@example.com"]
    assert mails[0].data["title"] == "Rezeptanforderung für Anna Muster"
    assert mails[0].data["data"] == {"send": True}
    assert "Guten Tag Dr. Muster,<br>" in mails[0].data["message"]
    assert state(hass, STATUS) == "requested"

    # No answer: a reminder after five days, but never a second mail.
    await clock(8, days=5, step=30)
    assert order_titles(pushes) == [NO_ANSWER]
    await press(hass, pushes[-1], 0)
    assert state(hass, STATUS) == "ready"
    before = float(state(hass, STOCK))
    pickup = next(p for p in pushes if p.data.get("title", "").startswith("Abholen"))
    await press(hass, pickup, 0)
    await press(hass, pickup, 0)
    assert float(state(hass, STOCK)) == before + 30
    assert state(hass, STATUS) == "none"
    assert len(mails) == 1


async def test_only_the_text_that_was_seen_can_be_approved(
    hass: HomeAssistant, setup: Setup, mails: list[ServiceCall]
) -> None:
    await setup(person(), doctor(), rx(), evening(), **MAIL_OPTION)
    with pytest.raises(ServiceValidationError):
        await step(hass, "approve", revision="something else")
    order = (await orders(hass))[0]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            c.DOMAIN,
            "update_order",
            {"order_id": order["order_id"], "step": "approve"},
            blocking=True,
        )
    assert mails == []
    await step(hass, "approve")
    with pytest.raises(ServiceValidationError):
        await step(hass, "approve")
    assert len(mails) == 1


async def test_one_order_per_doctor_and_none_twice(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
) -> None:
    await setup(
        person(),
        person(BERT, "Bert Beispiel"),
        doctor(),
        rx(),
        rx(PLACEBOL, **{c.CONF_NAME: "Placebol", c.CONF_DISPLAY_NAME: "Medikament 2"}),
        evening(),
        evening("plan_b", **{c.CONF_PERSON: BERT, c.CONF_MEDICATION: PLACEBOL}),
        **MAIL_OPTION,
    )
    found = await orders(hass)
    assert len(found) == 1
    assert found[0]["persons"] == ["Anna Muster", "Bert Beispiel"]
    await clock(8)
    # Nobody learns what the other one takes.
    assert order_titles(pushes) == [
        DUE,
        "Zu bestellen: Placebol 10 mg, 1 Packung bei Dr. Muster",
    ]
    await step(hass, "approve")
    await clock(9, days=1, step=30)
    assert len(await orders(hass)) == 1
    assert len(mails) == 1

    # Anna picks up hers, the order stays open for Bert.
    await clock(8, days=5, step=30)
    pickup = [p for p in pushes if p.data.get("title") == NO_ANSWER][0]
    await press(hass, pickup, 1)
    assert float(state(hass, STOCK)) > 30
    assert state(hass, "sensor.medikament_2_stock") == "10.0"
    assert len(await orders(hass)) == 1


async def test_automatic_sends_once_and_escalates(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
) -> None:
    await setup(
        person(), doctor(), rx(**{c.CONF_AUTOMATIC: True}), evening(), **MAIL_OPTION
    )
    await clock(7, 59)
    assert mails == []
    await clock(8)
    assert len(mails) == 1
    assert order_titles(pushes) == [ORDERED]
    await clock(12, 30)
    # Every 10 minutes for 4 hours, then it stays marked.
    assert order_titles(pushes) == [ORDERED] * 24
    assert hass.states.get(STATUS).attributes["orders"][0]["unconfirmed"] is True
    await press(hass, pushes[0], 0)
    assert hass.states.get(STATUS).attributes["orders"][0]["unconfirmed"] is False
    assert state(hass, STATUS) == "requested"
    await clock(9, days=1, step=30)
    assert len(mails) == 1


async def test_confirming_stops_the_escalation(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
) -> None:
    await setup(
        person(), doctor(), rx(**{c.CONF_AUTOMATIC: True}), evening(), **MAIL_OPTION
    )
    await clock(8, 10)
    await press(hass, pushes[0], 0)
    await clock(12)
    assert order_titles(pushes) == [ORDERED] * 2


async def test_cancelled_automatic_does_not_send_again(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
) -> None:
    await setup(
        person(), doctor(), rx(**{c.CONF_AUTOMATIC: True}), evening(), **MAIL_OPTION
    )
    await clock(8)
    await step(hass, "cancel")
    assert await orders(hass) == []
    await clock(9, days=1, step=30)
    found = await orders(hass)
    assert [(o["status"], o["automatic"]) for o in found] == [("due", False)]
    assert len(mails) == 1


async def test_automatic_needs_a_mail_account(
    hass: HomeAssistant, setup: Setup, clock: Clock
) -> None:
    await setup(person(), doctor(), rx(**{c.CONF_AUTOMATIC: True}), evening())
    await clock(9)
    found = await orders(hass)
    assert [(o["status"], o["channel"]) for o in found] == [("due", "copy")]


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (HomeAssistantError("ordination@example.com"), "not_sent"),
        (TimeoutError("ordination@example.com"), "unknown"),
    ],
)
async def test_failed_mail_waits_for_a_person(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
    problem: str,
) -> None:
    attempts = []

    async def fail(call: ServiceCall) -> None:
        attempts.append(call)
        raise error

    hass.services.async_register("notify", "gmail", fail)
    await setup(
        person(), doctor(), rx(**{c.CONF_AUTOMATIC: True}), evening(), **MAIL_OPTION
    )
    await clock(9)
    assert len(attempts) == 1
    assert state(hass, STATUS) == "problem"
    assert (await orders(hass))[0]["problem"] == problem
    await clock(9, days=1, step=30)
    assert len(attempts) == 1

    ours = [
        r.getMessage()
        for r in caplog.records
        if r.name.startswith("custom_components.pille") or r.levelno > logging.INFO
    ]
    assert any("could not be sent" in message for message in ours)
    assert not any("example.com" in m or "Muster" in m for m in ours)

    mails = async_mock_service(hass, "notify", "gmail")
    await step(hass, "approve")
    assert len(mails) == 1
    assert state(hass, STATUS) == "requested"


async def test_restart_while_sending_does_not_send_again(
    hass: HomeAssistant,
    setup: Setup,
    pushes: list[ServiceCall],
    mails: list[ServiceCall],
    clock: Clock,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup(person(), doctor(), rx(), evening(), **MAIL_OPTION)
    await clock(8)
    await hass.config_entries.async_unload(entry.entry_id)
    # What the file looks like when the power fails at the worst moment.
    stored = hass_storage["pille.pille_entry"]["data"]["orders"][0]
    stored |= {"status": "approved", "sending": True, "body": "x"}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (await orders(hass))[0]["problem"] == "unknown"
    assert order_titles(pushes)[-1].startswith("Versand unklar")
    await clock(9, days=1, step=30)
    assert mails == []


async def test_text_is_escaped_and_the_subject_is_one_line(
    hass: HomeAssistant, setup: Setup, mails: list[ServiceCall]
) -> None:
    await setup(
        person(name="Anna <b>Muster"),
        doctor(**{c.CONF_SUBJECT: "Rezept\r\nBcc: x@example.com"}),
        rx(),
        evening(),
        **MAIL_OPTION,
    )
    await step(hass, "approve")
    assert "\n" not in mails[0].data["title"]
    assert "Anna &lt;b&gt;Muster" in mails[0].data["message"]


async def test_draft_is_not_sent(
    hass: HomeAssistant, setup: Setup, mails: list[ServiceCall]
) -> None:
    await setup(
        person(),
        doctor(),
        rx(**{c.CONF_AUTOMATIC: True}),
        evening(),
        **MAIL_OPTION,
        **{c.OPT_MAIL_DRAFT: True},
    )
    assert (await orders(hass))[0]["automatic"] is False
    await step(hass, "approve")
    assert mails[0].data["data"] == {"send": False}
    assert state(hass, STATUS) == "approved"
    await step(hass, "requested")
    assert state(hass, STATUS) == "requested"


@pytest.mark.parametrize(
    ("data", "channel"),
    [
        ({c.CONF_METHOD: "phone", c.CONF_PHONE: "+43 1 000"}, "phone"),
        ({c.CONF_METHOD: "form", c.CONF_FORM_URL: "https://example.com/f"}, "form"),
    ],
)
async def test_phone_and_form_never_send(
    hass: HomeAssistant,
    setup: Setup,
    mails: list[ServiceCall],
    data: dict[str, str],
    channel: str,
) -> None:
    await setup(
        person(),
        doctor(**data),
        rx(**{c.CONF_AUTOMATIC: True}),
        evening(),
        **MAIL_OPTION,
    )
    assert (await orders(hass))[0]["channel"] == channel
    await step(hass, "approve")
    assert state(hass, STATUS) == "approved"
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.dr_muster_requested"},
        blocking=True,
    )
    assert state(hass, STATUS) == "requested"
    assert state(hass, "button.dr_muster_requested") == "unavailable"
    assert mails == []


async def test_shopping_without_a_doctor(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(
        person(),
        person(BERT, "Bert Beispiel"),
        medication(**{c.CONF_BUFFER_DAYS: 7, c.CONF_PACKAGES: 2}),
        evening(),
        evening("plan_b", **{c.CONF_PERSON: BERT}),
    )
    await clock(8)
    assert order_titles(pushes) == ["Einkaufen: Testomed 10 mg, 2 Packungen"] * 2
    anna, bert = pushes
    await press(hass, anna, 0)
    await press(hass, bert, 0)
    assert state(hass, STOCK) == "70.0"
    assert state(hass, OPEN_ORDERS) == "0"


async def test_vacation_moves_the_order_forward(
    hass: HomeAssistant, setup: Setup, clock: Clock
) -> None:
    # Stock for 20 days, normally ordered 12 days before the end.
    away = {c.CONF_VACATION_FROM: "2026-01-19", c.CONF_VACATION_TO: "2026-02-01"}
    await setup(person(), doctor(**away), rx(**{c.CONF_INITIAL_STOCK: 20}), evening())
    await clock(12, days=1, step=30)
    assert state(hass, STATUS) == "none"
    await clock(12, days=1, step=30)
    assert state(hass, STATUS) == "due"


async def test_corrected_stock_withdraws_the_order(
    hass: HomeAssistant, setup: Setup, pushes: list[ServiceCall], clock: Clock
) -> None:
    await setup(person(), doctor(), rx(), evening())
    await clock(8)
    await hass.services.async_call(
        c.DOMAIN, "set_stock", {"medication": STOCK, "amount": 100}, blocking=True
    )
    await hass.async_block_till_done()
    assert state(hass, STATUS) == "none"
    assert titles(pushes) == [DUE, "clear_notification"]


async def test_who_may_see_and_change_orders(
    hass: HomeAssistant, setup: Setup, mails: list[ServiceCall]
) -> None:
    contexts = {}
    for name in ("anna", "bert", "stranger"):
        user = MockUser(id=name, name=name).add_to_hass(hass)
        contexts[name] = Context(user_id=user.id)
    await setup(
        person(**{c.CONF_HA_USER: "anna"}),
        person(BERT, "Bert Beispiel", **{c.CONF_HA_USER: "bert"}),
        doctor(),
        rx(),
        evening(),
        **MAIL_OPTION,
    )
    assert len(await orders(hass, contexts["anna"])) == 1
    assert await orders(hass, contexts["bert"]) == []
    with pytest.raises(Unauthorized):
        await orders(hass, contexts["stranger"])
    with pytest.raises(ServiceValidationError):
        await step(hass, "approve", contexts["bert"])
    assert mails == []
    await step(hass, "approve", contexts["anna"])
    assert len(mails) == 1


async def options_flow(hass: HomeAssistant, entry: Any, *steps: Any) -> dict[str, Any]:
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    for data in ({"next_step_id": "orders"}, *steps):
        result = await flow.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_approve_and_pick_up_in_the_ui(
    hass: HomeAssistant, setup: Setup, mails: list[ServiceCall]
) -> None:
    entry = await setup(person(), doctor(), rx(), evening(), **MAIL_OPTION)
    choice = {"order": (await orders(hass))[0]["order_id"]}
    result = await options_flow(hass, entry, choice)
    details = result["description_placeholders"]["details"]
    assert "ordination@example.com" in details
    assert "für Anna Muster" in details

    result = await options_flow(hass, entry, choice, {"step": "approve_mail"})
    assert result["reason"] == "order_updated"
    assert len(mails) == 1

    result = await options_flow(hass, entry, choice, {"step": "received"})
    field = next(iter(result["data_schema"].schema))
    assert str(field) == "1. Testomed 10 mg (Tabletten)"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {str(field): 28}
    )
    assert result["reason"] == "order_updated"
    assert state(hass, STOCK) == "38.0"
    result = await options_flow(hass, entry)
    assert result["reason"] == "no_orders"


async def test_mail_account_can_be_chosen(hass: HomeAssistant, setup: Setup) -> None:
    MockConfigEntry(domain="google_mail", title="anna@example.com").add_to_hass(hass)
    entry = await setup(person())
    flow = hass.config_entries.options
    result = await flow.async_init(entry.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "settings"})
    await flow.async_configure(
        result["flow_id"],
        c.DEFAULT_OPTIONS
        | {c.OPT_MAIL_SERVICE: "anna_example_com", c.OPT_MAIL_DRAFT: False},
    )
    assert entry.options[c.OPT_MAIL_SERVICE] == "anna_example_com"


@pytest.mark.parametrize(
    ("data", "errors"),
    [
        ({c.CONF_EMAIL: ""}, {c.CONF_EMAIL: "email_required"}),
        (
            {c.CONF_EMAIL: "a@example.com, b@example.com"},
            {c.CONF_EMAIL: "invalid_email"},
        ),
        ({c.CONF_METHOD: "phone"}, {c.CONF_PHONE: "phone_required"}),
        (
            {c.CONF_METHOD: "form", c.CONF_FORM_URL: "javascript:alert(1)"},
            {c.CONF_FORM_URL: "invalid_url"},
        ),
        (
            {c.CONF_VACATION_FROM: "2026-02-01"},
            {c.CONF_VACATION_TO: "vacation_incomplete"},
        ),
        (
            {c.CONF_TEMPLATE: "{medikamente} {x}"},
            {c.CONF_TEMPLATE: "unknown_placeholder"},
        ),
        ({c.CONF_TEMPLATE: "Hallo"}, {c.CONF_TEMPLATE: "medication_missing"}),
        ({}, None),
    ],
)
async def test_doctor_form(
    hass: HomeAssistant, setup: Setup, data: dict[str, str], errors: Any
) -> None:
    entry = await setup(person())
    flow = hass.config_entries.subentries
    result = await flow.async_init(
        (entry.entry_id, c.SUBENTRY_DOCTOR), context={"source": SOURCE_USER}
    )
    values = {
        c.CONF_NAME: "Dr. Muster",
        c.CONF_METHOD: "mail",
        c.CONF_EMAIL: "ordination@example.com",
        c.CONF_LEAD_DAYS: 5,
    } | data
    result = await flow.async_configure(result["flow_id"], values)
    if errors is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
    else:
        assert result["errors"] == errors


async def test_automatic_is_only_offered_with_a_mail_doctor(
    hass: HomeAssistant, setup: Setup
) -> None:
    entry = await setup(
        person(), doctor(**{c.CONF_METHOD: "phone", c.CONF_PHONE: "1"}), rx()
    )
    flow = hass.config_entries.subentries
    result = await entry.start_subentry_reconfigure_flow(hass, TESTOMED)
    basics = {
        c.CONF_NAME: "Testomed",
        c.CONF_PRESCRIPTION: True,
        c.CONF_UNIT: "Tablette",
        c.CONF_PACKAGE_SIZE: 30,
        c.CONF_MIN_STOCK: 0,
    }
    result = await flow.async_configure(result["flow_id"], basics)
    reorder = {c.CONF_PACKAGES: 1, c.CONF_BUFFER_DAYS: 7, c.CONF_DOCTOR: DOCTOR}
    result = await flow.async_configure(
        result["flow_id"], reorder | {c.CONF_AUTOMATIC: True}
    )
    assert result["errors"] == {c.CONF_AUTOMATIC: "automatic_needs_mail"}
    result = await flow.async_configure(
        result["flow_id"], reorder | {c.CONF_AUTOMATIC: False}
    )
    assert result["reason"] == "reconfigure_successful"
    assert ANNA in entry.subentries


async def test_data_of_the_previous_version_still_loads(
    hass: HomeAssistant, setup: Setup, clock: Clock, hass_storage: dict[str, Any]
) -> None:
    entry = await setup(person(), rx(**{c.CONF_INITIAL_STOCK: 5}), evening())
    await hass.config_entries.async_unload(entry.entry_id)
    for key in ("orders", "order_pause", "automatic_used"):
        del hass_storage["pille.pille_entry"]["data"][key]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # The doctor is not known yet, so there is no text to approve.
    found = await orders(hass)
    assert [(o["status"], o["steps"]) for o in found] == [
        ("due", ["requested", "cancel"])
    ]
