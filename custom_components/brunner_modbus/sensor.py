"""Sensoren: Messwerte des Energiemanagers und Diagnose des Servers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfMass,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import BrunnerConfigEntry, BrunnerCoordinator, BrunnerData
from .entity import (
    BrunnerEntity,
    BrunnerRegisterEntity,
    add_register_entities,
    server_device_info,
)

# Lesende Entitaeten ueber den Coordinator: keine Begrenzung noetig
PARALLEL_UPDATES = 0

# Einheit laut Registerkarte -> (device_class, HA-Einheit)
UNIT_MAP: dict[str, tuple[SensorDeviceClass | None, str | None]] = {
    "°C": (SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS),
    "kW": (SensorDeviceClass.POWER, UnitOfPower.KILO_WATT),
    "kWh": (SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "bar": (SensorDeviceClass.PRESSURE, UnitOfPressure.BAR),
    "V": (SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT),
    "kg": (SensorDeviceClass.WEIGHT, UnitOfMass.KILOGRAMS),
    # Tonnen kennt die Geraeteklasse "weight" nicht: ohne Klasse, Einheit "t"
    "t": (None, "t"),
}

# Momentanwerte
_MEASUREMENT_CLASSES = {
    SensorDeviceClass.TEMPERATURE,
    SensorDeviceClass.POWER,
    SensorDeviceClass.PRESSURE,
    SensorDeviceClass.VOLTAGE,
}


def _state_class(
    name: str, device_class: SensorDeviceClass | None
) -> SensorStateClass | None:
    """Zustandsklasse aus Name und Art des Registers ableiten.

    - Momentanwerte (Temperatur, Leistung, Druck, Spannung): measurement
    - Zaehler, die nur steigen oder taeglich/jaehrlich auf 0 gehen
      ("... heute", "... gesamt", "Anzahl der ..."): total_increasing - dafuer taugen sie
      auch fuer das Energie-Dashboard bzw. die Langzeitstatistik
    - Rueckblicke ("gestern", "letzte 5 Tage", "letzte 4 Wochen" ...): keine, sie sind
      gleitende Fenster und keine Zaehler
    """
    low = name.lower()
    if device_class in _MEASUREMENT_CLASSES:
        return SensorStateClass.MEASUREMENT
    if low.endswith(("(low)", "(high)")):
        return None
    if low.endswith((" heute", " gesamt")) or low.startswith("anzahl der"):
        return SensorStateClass.TOTAL_INCREASING
    if device_class is None and not any(
        w in low for w in ("gestern", "letzte", "tage", "jahr", "status")
    ):
        return SensorStateClass.MEASUREMENT  # z. B. Waermepumpe COP
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrunnerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Sensoren anlegen."""
    coordinator = entry.runtime_data
    async_add_entities(
        BrunnerDiagnosticSensor(coordinator, description)
        for description in DIAGNOSTIC_SENSORS
    )
    add_register_entities(
        coordinator, entry, async_add_entities, "sensor", _make_register_sensor
    )


def _make_register_sensor(
    coordinator: BrunnerCoordinator, key: str
) -> SensorEntity:
    return BrunnerRegisterSensor(coordinator, key)


class BrunnerRegisterSensor(BrunnerRegisterEntity, SensorEntity):
    """Messwert oder Klartext-Zustand eines Registers."""

    def __init__(self, coordinator: BrunnerCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        meta = self._meta
        name = str(meta.get("name", key))
        values: dict[str, str] | None = meta.get("values")
        if values:
            # Register mit Klartext (z. B. Betriebsstufe EOS) -> Auswahlzustand
            self._enum = True
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = list(dict.fromkeys(values.values()))
            return
        self._enum = False
        device_class, unit = UNIT_MAP.get(meta.get("unit") or "", (None, None))
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit or (meta.get("unit") or None)
        self._attr_state_class = _state_class(name, device_class)
        div = meta.get("div") or 1
        if device_class is not None:
            self._attr_suggested_display_precision = 0 if abs(div) == 1 else 1

    @property
    def native_value(self) -> Any:
        """Wert bzw. Klartext."""
        entry = self.entry
        if self._enum:
            text = entry.get("text")
            return text if text in (self._attr_options or []) else None
        return entry.get("value")


@dataclass(frozen=True, kw_only=True)
class BrunnerDiagnosticSensorDescription(SensorEntityDescription):
    """Beschreibung eines Diagnose-Sensors des Servers."""

    value_fn: Callable[[BrunnerData], Any]


def _ts(value: float | None) -> datetime | None:
    return dt_util.utc_from_timestamp(value) if value else None


DIAGNOSTIC_SENSORS: tuple[BrunnerDiagnosticSensorDescription, ...] = (
    BrunnerDiagnosticSensorDescription(
        key="last_poll",
        translation_key="last_poll",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: _ts(d.health.get("last_ok")),
    ),
    BrunnerDiagnosticSensorDescription(
        key="poll_duration",
        translation_key="poll_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.health.get("poll_dur"),
    ),
    BrunnerDiagnosticSensorDescription(
        key="polls",
        translation_key="polls",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda d: d.health.get("polls"),
    ),
    BrunnerDiagnosticSensorDescription(
        key="poll_errors",
        translation_key="poll_errors",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.health.get("errors"),
    ),
    BrunnerDiagnosticSensorDescription(
        key="registers_without_response",
        translation_key="registers_without_response",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: len(d.health.get("block_errors") or {}),
    ),
    BrunnerDiagnosticSensorDescription(
        key="last_error",
        translation_key="last_error",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: (d.health.get("last_error") or "")[:255] or None,
    ),
)


class BrunnerDiagnosticSensor(BrunnerEntity, SensorEntity):
    """Status der Abfragen des Servers (aus /health)."""

    entity_description: BrunnerDiagnosticSensorDescription

    def __init__(
        self,
        coordinator: BrunnerCoordinator,
        description: BrunnerDiagnosticSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{description.key}"
        self._attr_device_info = server_device_info(coordinator)

    @property
    def native_value(self) -> Any:
        """Wert aus /health."""
        return self.entity_description.value_fn(self.coordinator.data)
