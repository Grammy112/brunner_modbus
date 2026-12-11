"""Schalter: freigegebene Ein/Aus-Register (Heizkreis ein/aus, Zirkulation, PV-Sperrkontakt).

Gibt es nur, wenn Schreiben erlaubt ist: ueber den Server mit Passwort und BR_WRITE=1,
in der Direktverbindung mit eingeschaltetem "Schreiben erlauben".
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BrunnerConfigEntry
from .entity import BrunnerRegisterEntity, add_register_entities, is_on_value, on_off_raw
from .write import async_write_register

# Schreibbefehle nacheinander an den Server
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrunnerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Schalter anlegen."""
    add_register_entities(
        entry.runtime_data, entry, async_add_entities, "switch", BrunnerRegisterSwitch
    )


class BrunnerRegisterSwitch(BrunnerRegisterEntity, SwitchEntity):
    """Ein/Aus-Holding-Register."""

    @property
    def is_on(self) -> bool | None:
        """Ein."""
        return is_on_value(self._meta, self.entry)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Einschalten."""
        raw = on_off_raw(self._meta)[0]
        await async_write_register(self.coordinator, int(self._meta["reg"]), raw, str(self.name))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Ausschalten."""
        raw = on_off_raw(self._meta)[1]
        await async_write_register(self.coordinator, int(self._meta["reg"]), raw, str(self.name))
