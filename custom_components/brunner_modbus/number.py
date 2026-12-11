"""Zahlen: freigegebene Einstellwerte (Heizkreis waermer/kaelter, Sommer ab).

Gibt es nur, wenn Schreiben erlaubt ist: ueber den Server mit Passwort und BR_WRITE=1,
in der Direktverbindung mit eingeschaltetem "Schreiben erlauben".
"""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BrunnerConfigEntry, BrunnerCoordinator
from .entity import BrunnerRegisterEntity, add_register_entities
from .write import async_write_register

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrunnerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Zahlen anlegen."""
    add_register_entities(
        entry.runtime_data, entry, async_add_entities, "number", BrunnerRegisterNumber
    )


class BrunnerRegisterNumber(BrunnerRegisterEntity, NumberEntity):
    """Einstellbares Holding Register mit Wertebereich laut Server."""

    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: BrunnerCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        lo, hi = self._meta.get("range") or (0, 0)
        self._attr_native_min_value = float(lo)
        self._attr_native_max_value = float(hi)
        div = abs(self._meta.get("div") or 1)
        self._attr_native_step = 1 / div
        name = str(self._meta.get("name", "")).lower()
        if self._meta.get("unit") == "°C":
            if "wärmer" in name or "kälter" in name:
                # Verschiebung der Heizkurve: Temperaturdifferenz
                self._attr_native_unit_of_measurement = UnitOfTemperature.KELVIN
            else:
                self._attr_device_class = NumberDeviceClass.TEMPERATURE
                self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def native_value(self) -> float | None:
        """Aktueller Wert."""
        value = self.entry.get("value")
        return None if value is None else float(value)

    async def async_set_native_value(self, value: float) -> None:
        """Wert schreiben."""
        await async_write_register(self.coordinator, int(self._meta["reg"]), value, str(self.name))
