"""PILLE: reminds, counts and grumbles."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .manager import PilleManager
from .services import async_setup_services
from .store import PilleStore

type PilleConfigEntry = ConfigEntry[PilleManager]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.SENSOR,
]
ISSUE_ORPHANED_PLANS = "orphaned_plans"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PilleConfigEntry) -> bool:
    """Start the engine and its entities."""
    manager = PilleManager(hass, entry)
    await manager.async_setup()
    entry.runtime_data = manager

    if manager.orphaned_plans:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_ORPHANED_PLANS,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_ORPHANED_PLANS,
            translation_placeholders={"count": str(len(manager.orphaned_plans))},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ORPHANED_PLANS)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: PilleConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: PilleConfigEntry) -> bool:
    """Stop the engine, but let a mail on its way finish."""
    await entry.runtime_data.replicator.async_finish_sending()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: PilleConfigEntry) -> None:
    """Delete stock and intake log together with the integration."""
    await PilleStore(hass, entry.entry_id).remove()
    ir.async_delete_issue(hass, DOMAIN, ISSUE_ORPHANED_PLANS)
