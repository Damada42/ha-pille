"""Local persistence of stock and intake log."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .models import Dose

STORAGE_VERSION = 1


@dataclass(slots=True)
class PlanState:
    """Since when the current version of a plan applies."""

    fingerprint: str
    since: datetime


@dataclass(slots=True)
class PilleData:
    """Everything PILLE has to remember."""

    last_check: datetime | None = None
    doses: dict[str, Dose] = field(default_factory=dict)
    stock: dict[str, Decimal] = field(default_factory=dict)
    movements: list[dict[str, Any]] = field(default_factory=list)
    plans: dict[str, PlanState] = field(default_factory=dict)
    rings: dict[str, list[datetime]] = field(default_factory=dict)
    warned: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON friendly dict."""
        return {
            "last_check": self.last_check.isoformat() if self.last_check else None,
            "doses": [dose.as_dict() for dose in self.doses.values()],
            "stock": {key: str(value) for key, value in self.stock.items()},
            "movements": list(self.movements),
            "plans": {
                key: {
                    "fingerprint": state.fingerprint,
                    "since": state.since.isoformat(),
                }
                for key, state in self.plans.items()
            },
            "rings": {
                key: [ring.isoformat() for ring in rings]
                for key, rings in self.rings.items()
            },
            "warned": dict(self.warned),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PilleData:
        """Restore from a dict."""
        doses = [Dose.from_dict(dose) for dose in data["doses"]]
        return cls(
            last_check=(
                datetime.fromisoformat(data["last_check"])
                if data["last_check"]
                else None
            ),
            doses={dose.id: dose for dose in doses},
            stock={key: Decimal(value) for key, value in data["stock"].items()},
            movements=data["movements"],
            plans={
                key: PlanState(
                    state["fingerprint"], datetime.fromisoformat(state["since"])
                )
                for key, state in data["plans"].items()
            },
            rings={
                key: [datetime.fromisoformat(ring) for ring in rings]
                for key, rings in data["rings"].items()
            },
            warned=data["warned"],
        )


class PilleStore:
    """Load and save the data in a file only Home Assistant can read."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize."""
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            f"{DOMAIN}.{entry_id}",
            private=True,
            atomic_writes=True,
        )

    async def load(self) -> PilleData:
        """Load the data."""
        data = await self._store.async_load()
        return PilleData.from_dict(data) if data else PilleData()

    async def save(self, data: PilleData) -> None:
        """Write the data now, a lost confirmation could cause a double dose."""
        await self._store.async_save(data.as_dict())

    async def remove(self) -> None:
        """Delete the file."""
        await self._store.async_remove()
