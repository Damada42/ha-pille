"""Actions for dashboards and automations."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import DOMAIN
from .manager import PilleManager
from .models import Order
from .replicator import Step

ATTR_PERSON = "person"
ATTR_MEDICATION = "medication"
ATTR_DOSE_ID = "dose_id"
ATTR_AMOUNT = "amount"
ATTR_START = "start"
ATTR_END = "end"
ATTR_ORDER_ID = "order_id"
ATTR_STEP = "step"
ATTR_REVISION = "revision"

SERVICE_CONFIRM = "confirm_dose"
SERVICE_SKIP = "skip_dose"
SERVICE_UNDO = "undo_dose"
SERVICE_SET_STOCK = "set_stock"
SERVICE_GET_LOG = "get_log"
SERVICE_GET_ORDERS = "get_orders"
SERVICE_UPDATE_ORDER = "update_order"

DOSE_SCHEMA = vol.All(
    vol.Schema(
        {
            vol.Optional(ATTR_PERSON): cv.entity_id,
            vol.Optional(ATTR_DOSE_ID): cv.string,
        }
    ),
    cv.has_at_least_one_key(ATTR_PERSON, ATTR_DOSE_ID),
)
SET_STOCK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_MEDICATION): cv.entity_id,
        vol.Required(ATTR_AMOUNT): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=100000)
        ),
    }
)
GET_LOG_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PERSON): cv.entity_id,
        vol.Optional(ATTR_START): cv.datetime,
        vol.Optional(ATTR_END): cv.datetime,
    }
)

UPDATE_ORDER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ORDER_ID): cv.string,
        vol.Required(ATTR_STEP): vol.In([step.value for step in Step]),
        vol.Optional(ATTR_REVISION): cv.string,
    }
)


def _error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _manager(hass: HomeAssistant) -> PilleManager:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    raise _error("not_loaded")


def _owner(hass: HomeAssistant, entity_id: str, known: dict[str, Any]) -> str:
    """Return the person or medication an entity belongs to."""
    entity = er.async_get(hass).async_get(entity_id)
    if entity is None or entity.config_subentry_id not in known:
        raise _error("wrong_entity")
    return entity.config_subentry_id


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register all actions."""

    def open_dose_id(manager: PilleManager, call: ServiceCall) -> str:
        if dose_id := call.data.get(ATTR_DOSE_ID):
            return dose_id
        person_id = _owner(hass, call.data[ATTR_PERSON], manager.persons)
        doses = manager.open_doses(person_id)
        if not doses:
            raise _error("no_open_dose")
        if len(doses) > 1:
            raise _error("several_open_doses")
        return doses[0].id

    async def confirm(call: ServiceCall) -> None:
        manager = _manager(hass)
        if not await manager.async_take(open_dose_id(manager, call)):
            raise _error("dose_not_open")

    async def skip(call: ServiceCall) -> None:
        manager = _manager(hass)
        if not await manager.async_skip(open_dose_id(manager, call)):
            raise _error("dose_not_open")

    async def undo(call: ServiceCall) -> None:
        manager = _manager(hass)
        if (dose_id := call.data.get(ATTR_DOSE_ID)) is None:
            person_id = _owner(hass, call.data[ATTR_PERSON], manager.persons)
            dose = manager.last_closed(person_id)
            dose_id = dose.id if dose else ""
        if not await manager.async_undo(dose_id):
            raise _error("nothing_to_undo")

    async def set_stock(call: ServiceCall) -> None:
        manager = _manager(hass)
        medication_id = _owner(hass, call.data[ATTR_MEDICATION], manager.medications)
        await manager.async_set_stock(
            medication_id, Decimal(str(call.data[ATTR_AMOUNT]))
        )

    async def get_log(call: ServiceCall) -> ServiceResponse:
        manager = _manager(hass)
        person_id = _owner(hass, call.data[ATTR_PERSON], manager.persons)
        if call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            linked = manager.persons[person_id].ha_user
            if user is None or not (user.is_admin or user.id == linked):
                raise Unauthorized(context=call.context)
        end = dt_util.as_utc(call.data.get(ATTR_END) or dt_util.utcnow())
        start = dt_util.as_utc(call.data.get(ATTR_START) or end - timedelta(days=30))
        return {
            "doses": [
                {
                    "dose_id": dose.id,
                    "medication": dose.medication_name,
                    "amount": float(dose.amount),
                    "unit": dose.unit,
                    "due": dose.due.astimezone(manager.tz).isoformat(),
                    "status": dose.status.value,
                    "closed_at": (
                        dose.closed_at.astimezone(manager.tz).isoformat()
                        if dose.closed_at
                        else None
                    ),
                    "booked": float(dose.booked),
                }
                for dose in sorted(manager.data.doses.values(), key=lambda d: d.due)
                if dose.person_id == person_id and start <= dose.due <= end
            ]
        }

    async def visible_orders(manager: PilleManager, call: ServiceCall) -> list[Order]:
        """Return the open orders the caller may see.

        Administrators and automations see all, a linked user only orders without
        medication of others.
        """
        orders = manager.replicator.open_orders()
        if not call.context.user_id:
            return orders
        user = await hass.auth.async_get_user(call.context.user_id)
        if user is None:
            raise Unauthorized(context=call.context)
        if user.is_admin:
            return orders
        own = {p.id for p in manager.persons.values() if p.ha_user == user.id}
        if not own:
            raise Unauthorized(context=call.context)
        return [order for order in orders if own.issuperset(order.person_ids)]

    async def get_orders(call: ServiceCall) -> ServiceResponse:
        manager = _manager(hass)
        replicator = manager.replicator
        result = []
        for order in await visible_orders(manager, call):
            letter = replicator.letter(order)
            result.append(
                {
                    "order_id": order.id,
                    "status": order.status.value,
                    "problem": order.problem.value if order.problem else None,
                    "automatic": order.automatic,
                    "unconfirmed": order.unconfirmed,
                    "doctor": order.doctor_name,
                    "persons": replicator.person_names(order),
                    "items": [
                        {
                            "medication": item.name,
                            "packages": item.packages,
                            "amount": float(item.amount),
                            "unit": item.unit,
                            "received": (
                                None if item.received is None else float(item.received)
                            ),
                        }
                        for item in order.items
                    ],
                    "channel": letter.channel.value,
                    "recipient": letter.recipient,
                    "subject": letter.subject,
                    "body": letter.body,
                    "revision": letter.revision,
                    "steps": [step.value for step in replicator.steps(order)],
                }
            )
        return {"orders": result}

    async def update_order(call: ServiceCall) -> None:
        manager = _manager(hass)
        order_id, step = call.data[ATTR_ORDER_ID], Step(call.data[ATTR_STEP])
        if order_id not in {o.id for o in await visible_orders(manager, call)}:
            raise _error("order_unknown")
        if step is Step.APPROVE:
            if (revision := call.data.get(ATTR_REVISION)) is None:
                raise _error("revision_required")
            done = await manager.replicator.async_approve(order_id, revision)
        else:
            done = await manager.replicator.async_step(order_id, step)
        if not done:
            raise _error("step_not_possible")
        if step is Step.APPROVE and manager.data.orders[order_id].problem:
            raise _error("order_not_sent")

    register = hass.services.async_register
    register(DOMAIN, SERVICE_CONFIRM, confirm, DOSE_SCHEMA)
    register(DOMAIN, SERVICE_SKIP, skip, DOSE_SCHEMA)
    register(DOMAIN, SERVICE_UNDO, undo, DOSE_SCHEMA)
    register(DOMAIN, SERVICE_SET_STOCK, set_stock, SET_STOCK_SCHEMA)
    register(
        DOMAIN,
        SERVICE_GET_LOG,
        get_log,
        GET_LOG_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    register(DOMAIN, SERVICE_UPDATE_ORDER, update_order, UPDATE_ORDER_SCHEMA)
    register(
        DOMAIN,
        SERVICE_GET_ORDERS,
        get_orders,
        vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
