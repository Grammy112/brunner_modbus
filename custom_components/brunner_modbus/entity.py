"""Gemeinsame Entitaetsklassen und Zuordnung Register -> Plattform."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Literal

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, DOOR_VALUES, MANUFACTURER, ON_OFF_VALUES
from .coordinator import BrunnerConfigEntry, BrunnerCoordinator

Platform = Literal["sensor", "binary_sensor", "switch", "number"]


def register_meta(coordinator: BrunnerCoordinator, key: str) -> dict[str, Any]:
    """Live-Eintrag ergaenzt um die Registerkarte (values, div, range).

    Schluessel mit "+" sind 32-Bit-Summen, gebildet aus (Low)/(High); sie haben
    keinen eigenen Eintrag in der Registerkarte.
    """
    live = coordinator.data.values.get(key, {}) if coordinator.data else {}
    meta = dict(live)
    if not key.endswith("+"):
        meta = coordinator.registers.get(key, {}) | meta
    return meta


def on_off_raw(meta: dict[str, Any]) -> tuple[int, int]:
    """Rohwerte (ein, aus) laut Klartext der Registerkarte.

    Brunner zaehlt nicht einheitlich: Heizkreis ein/aus ist 0 = Ein, 1 = Aus,
    Sperrkontakt PV und die Pumpen-Anzeigen 0 = Aus, 1 = Ein.
    """
    values = meta.get("values") or {}
    by_label = {label: int(raw) for raw, label in values.items()}
    return by_label.get("Ein", 1), by_label.get("Aus", 0)


def is_on_value(meta: dict[str, Any], entry: dict[str, Any]) -> bool | None:
    """Ein? Zuerst nach Klartext ("Ein"/"Aus"), sonst nach dem Rohwert fuer "Ein"."""
    text = entry.get("text")
    if text in ON_OFF_VALUES:
        return text == "Ein"
    value = entry.get("value")
    if value is None:
        return None
    return value == on_off_raw(meta)[0]


def platform_for(coordinator: BrunnerCoordinator, key: str) -> Platform:
    """Ordnet ein Register einer Plattform zu."""
    meta = register_meta(coordinator, key)
    if key.endswith("+"):
        return "sensor"
    rng = meta.get("range")
    if meta.get("kind") == "HR" and meta.get("writable") and rng and coordinator.write_enabled:
        return "switch" if list(rng) == [0, 1] else "number"
    labels = set((meta.get("values") or {}).values())
    if labels and (labels <= ON_OFF_VALUES or labels <= DOOR_VALUES):
        return "binary_sensor"
    return "sensor"


def group_device_info(coordinator: BrunnerCoordinator, group: str) -> DeviceInfo:
    """Ein Geraet je Komponente (BSH, BHZ, EOS ...), angehaengt an das Verbindungsgeraet."""
    entry = coordinator.config_entry
    title = coordinator.group_title(group)
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_{group}")},
        # kurz halten, er steckt in jeder Entitaets-ID: "BSH – Hausverbrauch ..." -> "BSH"
        name=title.split(" (")[0].split(" – ")[0],
        manufacturer=MANUFACTURER,
        model=title,
        # seit HA 2026.7: via_device_id statt via_device (faellt mit 2027.8 weg)
        via_device_id=coordinator.hub_device_id,
    )


def register_hub_device(coordinator: BrunnerCoordinator) -> str:
    """Legt das Geraet fuer die Modbus-Verbindung an (vor den Komponenten-Geraeten,
    die per via_device_id darauf zeigen) und gibt seine Registry-ID zurueck."""
    entry = coordinator.config_entry
    device = dr.async_get(coordinator.hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="Brunner Modbus",
        manufacturer=MANUFACTURER,
        model="Energiemanager (Modbus TCP)",
    )
    return device.id


def hub_device_info(coordinator: BrunnerCoordinator) -> DeviceInfo:
    """Das Geraet fuer die Modbus-Verbindung (Diagnose-Entitaeten)."""
    entry = coordinator.config_entry
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Brunner Modbus",
        manufacturer=MANUFACTURER,
        model="Energiemanager (Modbus TCP)",
    )


class BrunnerEntity(CoordinatorEntity[BrunnerCoordinator]):
    """Grundklasse."""

    _attr_has_entity_name = True


class BrunnerRegisterEntity(BrunnerEntity):
    """Entitaet fuer genau ein Register (bzw. eine 32-Bit-Summe)."""

    def __init__(self, coordinator: BrunnerCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._key = key
        meta = register_meta(coordinator, key)
        self._meta = meta
        self._group: str = meta.get("group", "unbekannt")
        # Typ + Registernummer ("HR3185"), das "h" des Live-Schluessels gehoert nicht hinein
        uid_key = key[:-1] if key.endswith("h") else key
        self._attr_unique_id = (
            f"{coordinator.config_entry.entry_id}_{self._group}_"
            f"{meta.get('kind', 'IR')}{uid_key}"
        )
        self._attr_name = meta.get("name", key)
        self._attr_device_info = group_device_info(coordinator, self._group)
        # Rohhaelften (Low)/(High) nur bei Bedarf; die Summe gibt es als eigene Entitaet
        if str(meta.get("name", "")).endswith(("(Low)", "(High)")):
            self._attr_entity_registry_enabled_default = False

    @property
    def entry(self) -> dict[str, Any]:
        """Aktueller Live-Eintrag."""
        return self.coordinator.data.values.get(self._key, {})

    @property
    def available(self) -> bool:
        """Nur verfuegbar, wenn das Geraet zuletzt erreicht wurde und ein Wert da ist."""
        return (
            super().available
            and self.coordinator.data.device_ok
            and self.entry.get("value") is not None
        )


def add_register_entities(
    coordinator: BrunnerCoordinator,
    entry: BrunnerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: Platform,
    factory: Callable[[BrunnerCoordinator, str], Entity | None],
) -> None:
    """Legt Entitaeten fuer alle Register dieser Plattform an, auch spaeter hinzukommende.

    Welche Register es gibt, haengt von den gewaehlten Komponenten ab. Kommen dort
    welche hinzu (oder ist der Energiemanager erst spaeter erreichbar), erscheinen die neuen
    Entitaeten beim naechsten Abruf.
    """
    # Register -> unique_id der angelegten Entitaet (None: Register ohne Entitaet)
    known: dict[str, str | None] = {}
    registry = er.async_get(coordinator.hass)

    def _gone(key: str) -> bool:
        """Entitaet wurde geloescht (z. B. mit ihrem Geraet), Register liefert aber wieder Werte."""
        uid = known[key]
        return uid is not None and registry.async_get_entity_id(platform, DOMAIN, uid) is None

    def _disable_unreadable(key: str) -> None:
        meta = register_meta(coordinator, key)
        uid = (
            f"{coordinator.config_entry.entry_id}_{meta.get('group', 'unbekannt')}_"
            f"{meta.get('kind', 'IR')}{key[:-1]}"
        )
        eid = registry.async_get_entity_id(platform, DOMAIN, uid)
        if eid and (ent := registry.async_get(eid)) and ent.disabled_by is None:
            registry.async_update_entity(eid, disabled_by=er.RegistryEntryDisabler.INTEGRATION)

    @callback
    def _check() -> None:
        if not coordinator.data:
            return
        new: list[Entity] = []
        keys: Iterable[str] = list(coordinator.data.values)
        for key in keys:
            if platform_for(coordinator, key) != platform:
                continue
            if key in known and not _gone(key):
                continue
            if key.endswith("h") and coordinator.data.health.get("hr_via_ir"):
                # Holding-Register, das das Geraet nur ueber Input-Register liefert; unter seiner
                # Adresse liegt ein anderes Input-Register (z. B. 3185): nie lesbar, also keine
                # Entitaet. Eine schon angelegte wird deaktiviert statt leer angezeigt.
                _disable_unreadable(key)
                known[key] = None
                continue
            ent = factory(coordinator, key)
            known[key] = ent.unique_id if ent is not None else None
            if ent is not None:
                new.append(ent)
        if new:
            async_add_entities(new)

    _check()
    entry.async_on_unload(coordinator.async_add_listener(_check))
