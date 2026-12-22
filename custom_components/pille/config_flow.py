"""Setup through the user interface."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import time
from decimal import Decimal
import re
from typing import Any
from urllib.parse import urlsplit

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)
from homeassistant.util import dt as dt_util, slugify
import voluptuous as vol

from . import const as c, texts
from .models import Order, OrderMethod, Problem, Rhythm, Timing
from .replicator import Replicator, Step

# One plain address. Lists or line breaks could send the mail to somebody else.
EMAIL = re.compile(r"[^@\s,;:<>\"()]+@[^@\s,;:<>\"()]+\.[^@\s,;:<>\"()]+")

UNITS = ["Tablette", "Kapsel", "Tropfen", "ml", "Hub", "Ampulle", "Beutel", "Stück"]


def _number(
    minimum: float, maximum: float, step: float | str = 1, unit: str | None = None
) -> NumberSelector:
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _select(options: list[str], key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=options, translation_key=key, mode=SelectSelectorMode.LIST
        )
    )


def _choices(items: Mapping[str, Mapping[str, Any]], key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=sid, label=data[key])
                for sid, data in items.items()
            ],
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _clean(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Strip texts and drop empty ones."""
    cleaned = {
        key: value.strip() if isinstance(value, str) else value
        for key, value in user_input.items()
    }
    return {key: value for key, value in cleaned.items() if value not in ("", None)}


class PilleConfigFlow(ConfigFlow, domain=c.DOMAIN):
    """Create the one PILLE entry."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what PILLE is not, then create the entry."""
        if user_input is not None:
            return self.async_create_entry(title="PILLE", data={})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return PilleOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return what can be added to PILLE."""
        return {
            c.SUBENTRY_PERSON: PersonFlow,
            c.SUBENTRY_MEDICATION: MedicationFlow,
            c.SUBENTRY_PLAN: PlanFlow,
            c.SUBENTRY_DOCTOR: DoctorFlow,
        }


class PilleOptionsFlow(OptionsFlow):
    """Handle orders and change the settings."""

    def __init__(self) -> None:
        """Initialize."""
        self._order_id = ""
        self._revision = ""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        return self.async_show_menu(step_id="init", menu_options=["orders", "settings"])

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change intervals and the mail account."""
        if user_input is not None:
            data = _clean(user_input)
            return self.async_create_entry(
                data={
                    key: int(value) if key in c.DEFAULT_OPTIONS else value
                    for key, value in data.items()
                }
            )
        current = c.DEFAULT_OPTIONS | dict(self.config_entry.options)
        # The Google Mail integration names its action after the account.
        accounts = {
            slugify(entry.title): entry.title
            for entry in self.hass.config_entries.async_entries("google_mail")
        }
        if chosen := current.get(c.OPT_MAIL_SERVICE):
            accounts.setdefault(chosen, chosen)
        schema = vol.Schema(
            {
                vol.Required(c.OPT_SNOOZE_MINUTES): _number(5, 120, unit="min"),
                vol.Required(c.OPT_REPEAT_MINUTES): _number(5, 120, unit="min"),
                vol.Required(c.OPT_MISSED_AFTER_HOURS): _number(1, 4, unit="h"),
                vol.Required(c.OPT_ALARM_CHAIN_MINUTES): _number(1, 60, unit="min"),
                vol.Optional(c.OPT_MAIL_SERVICE): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=value, label=label)
                            for value, label in accounts.items()
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(c.OPT_MAIL_DRAFT, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(schema, current),
        )

    @property
    def _replicator(self) -> Replicator | None:
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return None
        return self.config_entry.runtime_data.replicator

    def _order(self) -> Order | None:
        """Return the chosen order while something can be done with it."""
        if (replicator := self._replicator) is None:
            return None
        for order in replicator.open_orders():
            if order.id == self._order_id and replicator.steps(order):
                return order
        return None

    async def async_step_orders(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose an order."""
        if user_input is not None:
            self._order_id = user_input["order"]
            return await self.async_step_order()
        orders = self._replicator.open_orders() if self._replicator else []
        if not orders:
            return self.async_abort(reason="no_orders")
        return self.async_show_form(
            step_id="orders",
            data_schema=vol.Schema(
                {
                    vol.Required("order", default=orders[0].id): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(
                                    value=order.id, label=texts.order_title(order)
                                )
                                for order in orders
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_order(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the text of an order and what can be done with it."""
        order = self._order()
        if order is None:
            return self.async_abort(reason="order_changed")
        replicator = self._replicator
        assert replicator is not None
        if user_input is not None:
            step = user_input["step"]
            if step.startswith(Step.APPROVE):
                # Only the text shown before can be approved.
                if not await replicator.async_approve(order.id, self._revision):
                    return self.async_abort(reason="order_changed")
                if order.problem:
                    return self.async_abort(
                        reason=(
                            "order_not_sent"
                            if order.problem is Problem.NOT_SENT
                            else "order_unknown"
                        )
                    )
                return self.async_abort(reason="order_updated")
            if step == Step.RECEIVED:
                return await self.async_step_received()
            done = await replicator.async_step(order.id, Step(step))
            return self.async_abort(reason="order_updated" if done else "order_changed")

        letter = replicator.letter(order)
        self._revision = letter.revision
        steps = [
            f"approve_{letter.channel}" if step is Step.APPROVE else step.value
            for step in replicator.steps(order)
        ]
        return self.async_show_form(
            step_id="order",
            data_schema=vol.Schema({vol.Required("step"): _select(steps, "step")}),
            description_placeholders={
                "details": texts.order_details(
                    order,
                    letter.channel,
                    letter.recipient,
                    letter.subject,
                    letter.body,
                    replicator.doctors.get(order.doctor_id or ""),
                )
            },
        )

    async def async_step_received(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how much was picked up."""
        order = self._order()
        if order is None:
            return self.async_abort(reason="order_changed")
        fields = {
            f"{number}. {item.name} ({texts.plural(item.unit)})": item
            for number, item in enumerate(order.items, 1)
            if item.received is None
        }
        if user_input is not None:
            replicator = self._replicator
            assert replicator is not None
            done = await replicator.async_step(
                order.id,
                Step.RECEIVED,
                amounts={
                    fields[key].medication_id: Decimal(str(value))
                    for key, value in user_input.items()
                    if key in fields
                },
            )
            return self.async_abort(reason="order_updated" if done else "order_changed")
        return self.async_show_form(
            step_id="received",
            data_schema=vol.Schema(
                {
                    vol.Required(key, default=float(item.amount)): _number(
                        0, 100000, "any"
                    )
                    for key, item in fields.items()
                }
            ),
        )


class _SubentryFlow(ConfigSubentryFlow):
    """Add and change share the same steps."""

    @property
    def _current(self) -> dict[str, Any]:
        """Return the stored values when changing an entry."""
        if self.source == SOURCE_RECONFIGURE:
            return dict(self._get_reconfigure_subentry().data)
        return {}

    def _others(self, subentry_type: str) -> dict[str, Mapping[str, Any]]:
        """Return all subentries of a type except the one being changed."""
        own = (
            self._reconfigure_subentry_id if self.source == SOURCE_RECONFIGURE else None
        )
        return {
            sid: subentry.data
            for sid, subentry in self._get_entry().subentries.items()
            if subentry.subentry_type == subentry_type and sid != own
        }

    def _finish(self, title: str, data: dict[str, Any]) -> SubentryFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                title=title,
                data=data,
            )
        return self.async_create_entry(title=title, data=data)


class PersonFlow(_SubentryFlow):
    """Add or change a person."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            if not data.get(c.CONF_NAME):
                errors[c.CONF_NAME] = "name_required"
            elif not data.get(c.CONF_NOTIFY):
                errors[c.CONF_NOTIFY] = "notify_required"
            else:
                return self._finish(data[c.CONF_NAME], data)

        values = user_input if user_input is not None else self._current
        phones = {
            name
            for name in self.hass.services.async_services().get("notify", {})
            if name.startswith("mobile_app_")
        } | set(values.get(c.CONF_NOTIFY, ()))
        users = [
            SelectOptionDict(value=user.id, label=user.name or user.id)
            for user in await self.hass.auth.async_get_users()
            if user.is_active and not user.system_generated
        ]
        schema = vol.Schema(
            {
                vol.Required(c.CONF_NAME): TextSelector(),
                vol.Required(c.CONF_NOTIFY): SelectSelector(
                    SelectSelectorConfig(options=sorted(phones), multiple=True)
                ),
                vol.Optional(c.CONF_ALARM_SENSOR): EntitySelector(
                    EntitySelectorConfig(
                        filter={
                            "integration": "mobile_app",
                            "domain": "sensor",
                            "device_class": "timestamp",
                        }
                    )
                ),
                vol.Optional(c.CONF_HA_USER): SelectSelector(
                    SelectSelectorConfig(
                        options=users, mode=SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Required(
                    c.CONF_SHOW_ON_LOCK_SCREEN, default=False
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
        )

    async_step_reconfigure = async_step_user


class MedicationFlow(_SubentryFlow):
    """Add or change a medication: first what it is, then how to reorder it."""

    def __init__(self) -> None:
        """Initialize."""
        self._basics: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the form."""
        errors: dict[str, str] = {}
        current = self._current
        others = self._others(c.SUBENTRY_MEDICATION)
        if user_input is not None:
            data = _clean(user_input)
            if not data.get(c.CONF_NAME):
                errors[c.CONF_NAME] = "name_required"
            elif data[c.CONF_PRESCRIPTION] and self._is_shared():
                errors[c.CONF_PRESCRIPTION] = "prescription_shared"
            else:
                data.setdefault(
                    c.CONF_DISPLAY_NAME,
                    current.get(c.CONF_DISPLAY_NAME) or _free_name(others),
                )
                if c.CONF_INITIAL_STOCK in current:
                    data[c.CONF_INITIAL_STOCK] = current[c.CONF_INITIAL_STOCK]
                self._basics = data
                return await self.async_step_reorder()

        fields: dict[Any, Any] = {
            vol.Required(c.CONF_NAME): TextSelector(),
            vol.Optional(c.CONF_STRENGTH): TextSelector(),
            vol.Optional(c.CONF_DISPLAY_NAME): TextSelector(),
            vol.Required(c.CONF_PRESCRIPTION, default=True): BooleanSelector(),
            vol.Required(c.CONF_UNIT, default=UNITS[0]): SelectSelector(
                SelectSelectorConfig(
                    options=UNITS,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(c.CONF_PACKAGE_SIZE): _number(0.01, 100000, "any"),
            vol.Required(c.CONF_MIN_STOCK, default=0): _number(0, 100000, "any"),
        }
        if self.source != SOURCE_RECONFIGURE:
            fields[vol.Required(c.CONF_INITIAL_STOCK)] = _number(0, 100000, "any")
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), user_input if user_input is not None else current
            ),
            errors=errors,
            last_step=False,
        )

    async_step_reconfigure = async_step_user

    async def async_step_reorder(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask when, how much and from whom to reorder."""
        errors: dict[str, str] = {}
        prescription = self._basics[c.CONF_PRESCRIPTION]
        doctors = self._others(c.SUBENTRY_DOCTOR)
        if user_input is not None:
            data = _clean(user_input)
            doctor = doctors.get(data.get(c.CONF_DOCTOR, ""), {})
            if (
                data.get(c.CONF_AUTOMATIC)
                and doctor.get(c.CONF_METHOD) != OrderMethod.MAIL
            ):
                errors[c.CONF_AUTOMATIC] = "automatic_needs_mail"
            else:
                return self._finish(
                    self._basics[c.CONF_DISPLAY_NAME], self._basics | data
                )

        fields: dict[Any, Any] = {
            vol.Required(c.CONF_PACKAGES, default=1): _number(1, 20),
            vol.Required(c.CONF_BUFFER_DAYS, default=c.DEFAULT_BUFFER_DAYS): _number(
                0, 90, unit="d"
            ),
        }
        if prescription:
            fields[vol.Optional(c.CONF_DOCTOR)] = _choices(doctors, c.CONF_NAME)
            fields[vol.Required(c.CONF_AUTOMATIC, default=False)] = BooleanSelector()
        values = user_input if user_input is not None else self._current
        if values.get(c.CONF_DOCTOR) not in doctors:
            # Deleted in the meantime.
            values = {k: v for k, v in values.items() if k != c.CONF_DOCTOR}
        return self.async_show_form(
            step_id="reorder",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), values),
            errors=errors,
            last_step=True,
        )

    def _is_shared(self) -> bool:
        """Return if several persons take the medication being changed."""
        if self.source != SOURCE_RECONFIGURE:
            return False
        persons = {
            plan[c.CONF_PERSON]
            for plan in self._others(c.SUBENTRY_PLAN).values()
            if plan[c.CONF_MEDICATION] == self._reconfigure_subentry_id
        }
        return len(persons) > 1


def _free_name(others: Mapping[str, Mapping[str, Any]]) -> str:
    """Return the first unused neutral name."""
    taken = {data[c.CONF_DISPLAY_NAME] for data in others.values()}
    number = 1
    while f"Medikament {number}" in taken:
        number += 1
    return f"Medikament {number}"


class PlanFlow(_SubentryFlow):
    """Add or change a plan: first who and what, then when."""

    def __init__(self) -> None:
        """Initialize."""
        self._basics: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask who takes what and how often."""
        persons = self._others(c.SUBENTRY_PERSON)
        medications = self._others(c.SUBENTRY_MEDICATION)
        if not persons or not medications:
            return self.async_abort(reason="person_and_medication_first")

        errors: dict[str, str] = {}
        if user_input is not None:
            person = user_input[c.CONF_PERSON]
            medication = user_input[c.CONF_MEDICATION]
            others = self._others(c.SUBENTRY_PLAN).values()
            if medications[medication].get(c.CONF_PRESCRIPTION, True) and any(
                plan[c.CONF_MEDICATION] == medication and plan[c.CONF_PERSON] != person
                for plan in others
            ):
                errors[c.CONF_MEDICATION] = "prescription_shared"
            elif user_input[c.CONF_TIMING] == Timing.ALARM and not persons[person].get(
                c.CONF_ALARM_SENSOR
            ):
                errors[c.CONF_TIMING] = "no_alarm_sensor"
            else:
                self._basics = dict(user_input)
                return await self.async_step_details()

        schema = vol.Schema(
            {
                vol.Required(c.CONF_PERSON): _choices(persons, c.CONF_NAME),
                vol.Required(c.CONF_MEDICATION): _choices(
                    medications, c.CONF_DISPLAY_NAME
                ),
                vol.Required(c.CONF_DOSE): _number(0.01, 1000, "any"),
                vol.Required(c.CONF_RHYTHM, default=Rhythm.DAILY.value): _select(
                    [r.value for r in Rhythm], c.CONF_RHYTHM
                ),
                vol.Required(c.CONF_TIMING, default=Timing.FIXED.value): _select(
                    [t.value for t in Timing], c.CONF_TIMING
                ),
                vol.Required(c.CONF_ESCALATION, default=False): BooleanSelector(),
                vol.Required(c.CONF_LOUD, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input if user_input is not None else self._current
            ),
            errors=errors,
            last_step=False,
        )

    async_step_reconfigure = async_step_user

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask for days and times."""
        rhythm = Rhythm(self._basics[c.CONF_RHYTHM])
        timing = Timing(self._basics[c.CONF_TIMING])
        errors: dict[str, str] = {}
        if user_input is not None:
            details = _clean(user_input)
            errors = _check_details(details)
            if not errors:
                medication = self._others(c.SUBENTRY_MEDICATION)[
                    self._basics[c.CONF_MEDICATION]
                ]
                person = self._others(c.SUBENTRY_PERSON)[self._basics[c.CONF_PERSON]]
                return self._finish(
                    f"{person[c.CONF_NAME]}: {medication[c.CONF_DISPLAY_NAME]}",
                    self._basics | details,
                )

        fields: dict[Any, Any] = {}
        if rhythm is Rhythm.WEEKDAYS:
            fields[vol.Required(c.CONF_WEEKDAYS)] = SelectSelector(
                SelectSelectorConfig(
                    options=list(c.WEEKDAYS),
                    multiple=True,
                    translation_key=c.CONF_WEEKDAYS,
                    mode=SelectSelectorMode.LIST,
                )
            )
        if rhythm is Rhythm.INTERVAL:
            fields[vol.Required(c.CONF_INTERVAL_DAYS, default=2)] = _number(2, 365)
            fields[
                vol.Required(
                    c.CONF_START_DATE, default=dt_util.now().date().isoformat()
                )
            ] = DateSelector()
        else:
            fields[vol.Optional(c.CONF_START_DATE)] = DateSelector()
        fields[vol.Optional(c.CONF_END_DATE)] = DateSelector()
        if timing is Timing.FIXED:
            fields[vol.Required(c.CONF_TIMES)] = SelectSelector(
                SelectSelectorConfig(
                    options=[f"{hour:02}:00" for hour in range(24)],
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        else:
            fields |= {
                vol.Required(c.CONF_ALARM_MINUTES, default=15): _number(
                    0, 240, unit="min"
                ),
                vol.Required(c.CONF_ALARM_FROM, default="04:00:00"): TimeSelector(),
                vol.Required(c.CONF_ALARM_TO, default="11:00:00"): TimeSelector(),
                vol.Required(c.CONF_ALARM_LATEST, default="11:00:00"): TimeSelector(),
            }
        return self.async_show_form(
            step_id="details",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields),
                user_input if user_input is not None else self._current,
            ),
            errors=errors,
            last_step=True,
        )


def _check_details(details: dict[str, Any]) -> dict[str, str]:
    """Validate days and times, and bring times into the form HH:MM."""
    if details.get(c.CONF_WEEKDAYS) == []:
        return {c.CONF_WEEKDAYS: "weekday_required"}
    start, end = details.get(c.CONF_START_DATE), details.get(c.CONF_END_DATE)
    if start and end and end < start:
        return {c.CONF_END_DATE: "end_before_start"}
    if c.CONF_TIMES in details:
        try:
            times = {
                f"{time.fromisoformat(value):%H:%M}" for value in details[c.CONF_TIMES]
            }
        except ValueError:
            return {c.CONF_TIMES: "invalid_time"}
        if not times:
            return {c.CONF_TIMES: "time_required"}
        details[c.CONF_TIMES] = sorted(times)
    if c.CONF_ALARM_FROM in details:
        begin, stop, latest = (
            time.fromisoformat(details[key])
            for key in (c.CONF_ALARM_FROM, c.CONF_ALARM_TO, c.CONF_ALARM_LATEST)
        )
        if stop <= begin:
            return {c.CONF_ALARM_TO: "window_empty"}
        if latest <= begin:
            return {c.CONF_ALARM_LATEST: "latest_before_window"}
    return {}


class DoctorFlow(_SubentryFlow):
    """Add or change a doctor."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = _check_doctor(data)
            if not errors:
                return self._finish(data[c.CONF_NAME], data)

        schema = vol.Schema(
            {
                vol.Required(c.CONF_NAME): TextSelector(),
                vol.Required(c.CONF_METHOD, default=OrderMethod.MAIL.value): _select(
                    [method.value for method in OrderMethod], c.CONF_METHOD
                ),
                vol.Optional(c.CONF_EMAIL): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.EMAIL)
                ),
                vol.Optional(c.CONF_PHONE): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.TEL)
                ),
                vol.Optional(c.CONF_FORM_URL): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.URL)
                ),
                vol.Required(c.CONF_LEAD_DAYS, default=c.DEFAULT_LEAD_DAYS): _number(
                    0, 90, unit="d"
                ),
                vol.Optional(c.CONF_ADDRESS): TextSelector(),
                vol.Optional(c.CONF_HOURS): TextSelector(),
                vol.Optional(c.CONF_VACATION_FROM): DateSelector(),
                vol.Optional(c.CONF_VACATION_TO): DateSelector(),
                vol.Optional(c.CONF_SUBJECT): TextSelector(),
                vol.Optional(c.CONF_TEMPLATE): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
            }
        )
        values = user_input
        if values is None:
            values = {
                c.CONF_SUBJECT: texts.DEFAULT_SUBJECT,
                c.CONF_TEMPLATE: texts.DEFAULT_TEMPLATE,
            } | self._current
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
        )

    async_step_reconfigure = async_step_user


def _check_doctor(data: dict[str, Any]) -> dict[str, str]:
    """Validate the data of a doctor."""
    if not data.get(c.CONF_NAME):
        return {c.CONF_NAME: "name_required"}
    needed = {
        OrderMethod.MAIL: (c.CONF_EMAIL, "email_required"),
        OrderMethod.PHONE: (c.CONF_PHONE, "phone_required"),
        OrderMethod.FORM: (c.CONF_FORM_URL, "form_required"),
    }
    key, error = needed[OrderMethod(data[c.CONF_METHOD])]
    if not data.get(key):
        return {key: error}
    if c.CONF_EMAIL in data and not EMAIL.fullmatch(data[c.CONF_EMAIL]):
        return {c.CONF_EMAIL: "invalid_email"}
    if c.CONF_FORM_URL in data and not _is_web_address(data[c.CONF_FORM_URL]):
        return {c.CONF_FORM_URL: "invalid_url"}
    begin, end = data.get(c.CONF_VACATION_FROM), data.get(c.CONF_VACATION_TO)
    if bool(begin) != bool(end):
        return {c.CONF_VACATION_TO: "vacation_incomplete"}
    if begin and end and end < begin:
        return {c.CONF_VACATION_TO: "end_before_start"}
    for key in (c.CONF_SUBJECT, c.CONF_TEMPLATE):
        if texts.unknown_placeholders(data.get(key, "")):
            return {key: "unknown_placeholder"}
    if c.CONF_TEMPLATE in data and "{medikamente}" not in data[c.CONF_TEMPLATE]:
        return {c.CONF_TEMPLATE: "medication_missing"}
    return {}


def _is_web_address(value: str) -> bool:
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and bool(parts.hostname)
