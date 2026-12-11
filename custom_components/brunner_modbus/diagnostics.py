"""Diagnosedaten (Einstellungen > Geraete & Dienste > Brunner Modbus > Diagnose herunterladen)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import BrunnerConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BrunnerConfigEntry
) -> dict[str, Any]:
    """Diagnose fuer einen Eintrag."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": {
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "write_enabled": coordinator.write_enabled,
        "config": coordinator.current_config,
        "groups": {g: v.get("title") for g, v in coordinator.register_map.items()},
        "health": data.health if data else None,
        "values": data.values if data else None,
    }
