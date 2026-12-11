"""Binaersensoren: Pumpen/Kontakte (Ein/Aus, Tuer) und Erreichbarkeit des Energiemanagers."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOOR_OPEN, DOOR_VALUES
from .coordinator import BrunnerConfigEntry, BrunnerCoordinator
from .entity import (
    BrunnerEntity,
    BrunnerRegisterEntity,
    add_register_entities,
    is_on_value,
    server_device_info,
)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrunnerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Binaersensoren anlegen."""
    coordinator = entry.runtime_data
    async_add_entities([BrunnerDeviceConnectivity(coordinator)])
    add_register_entities(
        coordinator, entry, async_add_entities, "binary_sensor", BrunnerRegisterBinarySensor
    )


class BrunnerRegisterBinarySensor(BrunnerRegisterEntity, BinarySensorEntity):
    """Register mit zwei Zustaenden (Aus/Ein oder Tuer offen/geschlossen)."""

    def __init__(self, coordinator: BrunnerCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        labels = set((self._meta.get("values") or {}).values())
        self._door = bool(labels) and labels <= DOOR_VALUES
        name = str(self._meta.get("name", "")).lower()
        if self._door:
            self._attr_device_class = BinarySensorDeviceClass.DOOR
        elif name.startswith("pumpe") or "anforderung" in name:
            self._attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        """Ein bzw. Tuer offen."""
        entry = self.entry
        if entry.get("value") is None:
            return None
        if self._door:
            return entry.get("text") == DOOR_OPEN
        return is_on_value(self._meta, entry)


class BrunnerDeviceConnectivity(BrunnerEntity, BinarySensorEntity):
    """Erreicht der Server den Energiemanager?"""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "device_connected"

    def __init__(self, coordinator: BrunnerCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_device_connected"
        self._attr_device_info = server_device_info(coordinator)

    @property
    def is_on(self) -> bool:
        """True, wenn die letzte Geraeteabfrage des Servers aktuell ist."""
        return self.coordinator.data.device_ok
