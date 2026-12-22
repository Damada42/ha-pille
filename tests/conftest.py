"""Fixtures. All persons and medications are invented."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant, ServiceCall
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.pille import const as c

VIENNA = ZoneInfo("Europe/Vienna")
ANNA = "person_anna"
BERT = "person_bert"
TESTOMED = "med_testomed"
PLACEBOL = "med_placebol"
ALARM = "sensor.phone_next_alarm"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Load integrations from custom_components."""


@pytest.fixture(autouse=True)
async def _vienna(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Start every test on a Monday at 07:00 in Vienna."""
    await hass.config.async_set_time_zone("Europe/Vienna")
    freezer.move_to(datetime(2026, 1, 12, 7, 0, tzinfo=VIENNA))


def subentry(kind: str, sid: str, title: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return a subentry with a fixed id."""
    return ConfigSubentryData(
        data=data,
        subentry_id=sid,
        subentry_type=kind,
        title=title,
        unique_id=None,
    )


def person(sid: str = ANNA, name: str = "Anna Muster", **data: Any) -> dict[str, Any]:
    """Return a person."""
    values = {c.CONF_NAME: name, c.CONF_NOTIFY: [f"mobile_app_{sid}"]} | data
    return subentry(c.SUBENTRY_PERSON, sid, name, values)


def medication(sid: str = TESTOMED, **data: Any) -> dict[str, Any]:
    """Return a medication."""
    values = {
        c.CONF_NAME: "Testomed",
        c.CONF_STRENGTH: "10 mg",
        c.CONF_DISPLAY_NAME: "Medikament 1",
        c.CONF_UNIT: "Tablette",
        c.CONF_PACKAGE_SIZE: 30,
        c.CONF_PRESCRIPTION: False,
        c.CONF_MIN_STOCK: 3,
        c.CONF_BUFFER_DAYS: 0,
        c.CONF_INITIAL_STOCK: 10,
    } | data
    return subentry(c.SUBENTRY_MEDICATION, sid, values[c.CONF_DISPLAY_NAME], values)


def plan(sid: str = "plan_a", **data: Any) -> dict[str, Any]:
    """Return a plan, by default Anna takes one Testomed at 08:00."""
    values = {
        c.CONF_PERSON: ANNA,
        c.CONF_MEDICATION: TESTOMED,
        c.CONF_DOSE: 1,
        c.CONF_RHYTHM: "daily",
        c.CONF_TIMING: "fixed",
        c.CONF_TIMES: ["08:00"],
        c.CONF_ESCALATION: False,
        c.CONF_LOUD: False,
    } | data
    return subentry(c.SUBENTRY_PLAN, sid, "Plan", values)


def alarm_plan(**data: Any) -> dict[str, Any]:
    """Return a plan 20 minutes after the alarm, at 10:00 at the latest."""
    return plan(
        **{
            c.CONF_TIMING: "alarm",
            c.CONF_ALARM_MINUTES: 20,
            c.CONF_ALARM_FROM: "04:00:00",
            c.CONF_ALARM_TO: "11:00:00",
            c.CONF_ALARM_LATEST: "10:00:00",
        }
        | data
    )


DOCTOR = "doctor_muster"


def doctor(sid: str = DOCTOR, **data: Any) -> dict[str, Any]:
    """Return a doctor who takes orders by mail."""
    values = {
        c.CONF_NAME: "Dr. Muster",
        c.CONF_METHOD: "mail",
        c.CONF_EMAIL: "ordination@example.com",
        c.CONF_LEAD_DAYS: 5,
    } | data
    return subentry(c.SUBENTRY_DOCTOR, sid, values[c.CONF_NAME], values)


type Setup = Callable[..., Awaitable[MockConfigEntry]]


@pytest.fixture
def setup(hass: HomeAssistant) -> Setup:
    """Return a function that sets PILLE up with the given subentries."""

    async def _setup(*subentries: dict[str, Any], **options: Any) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=c.DOMAIN,
            title="PILLE",
            entry_id="pille_entry",
            subentries_data=subentries,
            options=options,
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup


@pytest.fixture
def pushes(hass: HomeAssistant) -> list[ServiceCall]:
    """Record all push notifications to Anna and Bert."""
    calls = async_mock_service(hass, "notify", f"mobile_app_{ANNA}")
    bert = async_mock_service(hass, "notify", f"mobile_app_{BERT}")

    class Both(list):
        def __iter__(self):
            return iter([*calls, *bert])

        def __len__(self):
            return len(calls) + len(bert)

        def __getitem__(self, index):
            return [*calls, *bert][index]

        def clear(self):
            calls.clear()
            bert.clear()

    return Both()


type Clock = Callable[..., Awaitable[None]]


@pytest.fixture
def clock(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Clock:
    """Return a function that moves the clock forward, by default every minute."""

    async def _until(
        hour: int, minute: int = 0, *, days: int = 0, step: int = 1
    ) -> None:
        now = datetime.now(VIENNA)
        target = (now + timedelta(days=days)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        assert target > now
        while (now := datetime.now(VIENNA)) < target:
            freezer.tick(min(target - now, timedelta(minutes=step)))
            async_fire_time_changed(hass, datetime.now(VIENNA))
            await hass.async_block_till_done()

    return _until


def titles(pushes: list[ServiceCall]) -> list[str]:
    """Return the titles, or the message for clearing notifications."""
    return [call.data.get("title", call.data["message"]) for call in pushes]


async def press(hass: HomeAssistant, call: ServiceCall, index: int) -> None:
    """Press a button of a notification."""
    action = call.data["data"]["actions"][index]["action"]
    hass.bus.async_fire(c.EVENT_NOTIFICATION_ACTION, {"action": action})
    await hass.async_block_till_done()


TAKEN, SNOOZE, SKIPPED = range(3)
