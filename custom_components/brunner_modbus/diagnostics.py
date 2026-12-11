"""Diagnosedaten (Einstellungen > Geraete & Dienste > Brunner Modbus > Diagnose herunterladen)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import BrunnerConfigEntry

TO_REDACT = {CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BrunnerConfigEntry
) -> dict[str, Any]:
    """Diagnose fuer einen Eintrag."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "write_enabled": coordinator.write_enabled,
        "server_config": async_redact_data(coordinator.server_config, TO_REDACT),
        "groups": {g: v.get("title") for g, v in coordinator.register_map.items()},
        "health": data.health if data else None,
        "values": data.values if data else None,
    }
