"""Brunner Modbus: BRUNNER Energiemanager (BSH/BHZ/EOS) ueber den Brunner Modbus Server
oder direkt per Modbus TCP."""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import BrunnerClient
from .local import BrunnerLocalClient

try:  # ab HA 2025.8 laedt der Options-Flow (OptionsFlowWithReload) selbst neu
    from homeassistant.config_entries import OptionsFlowWithReload  # noqa: F401

    OPTIONS_RELOAD_BUILTIN = True
except ImportError:
    OPTIONS_RELOAD_BUILTIN = False
from .const import (
    CONF_MODE,
    CONF_OFFSET,
    CONF_UNIT,
    CONF_WRITE,
    DEFAULT_UNIT,
    DOMAIN,
    MODE_DIRECT,
    OPT_DIRECT_GROUPS,
    OPT_DIRECT_SKIP,
)
from .coordinator import BrunnerConfigEntry, BrunnerCoordinator
from .entity import register_hub_device

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


def make_client(hass: HomeAssistant, entry: BrunnerConfigEntry) -> BrunnerClient | BrunnerLocalClient:
    """Client passend zur Verbindungsart des Eintrags."""
    data = entry.data
    if data.get(CONF_MODE) == MODE_DIRECT:

        def _save(cfg: dict[str, Any]) -> None:
            hass.config_entries.async_update_entry(
                entry,
                options={**entry.options, OPT_DIRECT_GROUPS: cfg["groups"], OPT_DIRECT_SKIP: cfg["skip"]},
            )

        return BrunnerLocalClient(
            data[CONF_HOST],
            data[CONF_PORT],
            data.get(CONF_UNIT, DEFAULT_UNIT),
            data.get(CONF_OFFSET, 0),
            entry.options.get(OPT_DIRECT_GROUPS),
            entry.options.get(OPT_DIRECT_SKIP),
            on_save=_save,
            write=bool(data.get(CONF_WRITE, False)),
        )
    return BrunnerClient(
        async_get_clientsession(hass),
        data[CONF_HOST],
        data[CONF_PORT],
        data.get(CONF_PASSWORD),
    )


# Register, die laut Brunner-Registertabelle eine andere Adresse haben als frueher angenommen:
# (Gruppe, alte unique_id-Endung, neue). Die Entitaet behaelt so ihre ID und Zuordnungen.
_MOVED_REGISTERS = (("bhz", "HR3163", "HR3185"),)  # Heizkreis 2 Sommer ab (1.5.0)


async def _async_migrate_unique_ids(hass: HomeAssistant, entry: BrunnerConfigEntry) -> None:
    """unique_id verschobener Register umschreiben (HR3163 -> HR3185)."""
    registry = er.async_get(hass)

    @callback
    def _update(ent: er.RegistryEntry) -> dict[str, Any] | None:
        for group, old, new in _MOVED_REGISTERS:
            old_uid = f"{entry.entry_id}_{group}_{old}"
            if ent.unique_id != old_uid:
                continue
            new_uid = f"{entry.entry_id}_{group}_{new}"
            if registry.async_get_entity_id(ent.domain, DOMAIN, new_uid):
                return None  # gibt es schon, alte bleibt als verwaiste Entitaet
            return {"new_unique_id": new_uid}
        return None

    await er.async_migrate_entries(hass, entry.entry_id, _update)


async def async_setup_entry(hass: HomeAssistant, entry: BrunnerConfigEntry) -> bool:
    """Eintrag einrichten."""
    await _async_migrate_unique_ids(hass, entry)
    client = make_client(hass, entry)
    coordinator = BrunnerCoordinator(hass, entry, client)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        if isinstance(client, BrunnerLocalClient):
            await client.close()
        raise
    entry.runtime_data = coordinator
    coordinator.hub_device_id = register_hub_device(coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if not OPTIONS_RELOAD_BUILTIN:
        entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: BrunnerConfigEntry) -> None:
    """Nach Aenderung der Optionen neu laden."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: BrunnerConfigEntry) -> bool:
    """Eintrag entladen."""
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok and isinstance(entry.runtime_data.client, BrunnerLocalClient):
        await entry.runtime_data.client.close()
    return ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: BrunnerConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Geraete loeschen, die nicht mehr abgefragt werden (Konfigurieren > Geraete)."""
    prefix = f"{entry.entry_id}_"
    for domain, ident in device_entry.identifiers:
        if domain != DOMAIN:
            continue
        if ident == entry.entry_id:
            return False  # der Server bzw. die Verbindung selbst
        if ident.startswith(prefix):
            return ident[len(prefix):] not in entry.runtime_data.live_groups()
    return True
