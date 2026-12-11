"""DataUpdateCoordinator fuer den Brunner Modbus Server."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    BrunnerAuthError,
    BrunnerClient,
    BrunnerConnectionError,
    BrunnerForbiddenError,
)
from .local import ir_regs, live_key
from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN, STALE_AFTER

_LOGGER = logging.getLogger(__name__)

type BrunnerConfigEntry = ConfigEntry[BrunnerCoordinator]


@dataclass
class BrunnerData:
    """Ein Abruf vom Server."""

    health: dict[str, Any] = field(default_factory=dict)
    values: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def last_ok(self) -> float | None:
        """Zeitpunkt der letzten erfolgreichen Geraeteabfrage des Servers."""
        return self.health.get("last_ok")

    @property
    def device_ok(self) -> bool:
        """True, wenn der Server den Energiemanager zuletzt erreicht hat."""
        last_ok = self.last_ok
        return (
            bool(self.health.get("configured"))
            and last_ok is not None
            and time.time() - last_ok < STALE_AFTER
        )


class BrunnerCoordinator(DataUpdateCoordinator[BrunnerData]):
    """Fragt /health und /live des Servers ab."""

    config_entry: BrunnerConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: BrunnerConfigEntry, client: BrunnerClient | Any
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.register_map: dict[str, Any] = {}
        # Register -> Eintrag der Registerkarte (values, div, range ...) inkl. Gruppe
        # Schluessel wie in live ("3141", bei IR/HR-Kollision "3185h") -> Registerkarten-Eintrag
        self.registers: dict[str, dict[str, Any]] = {}
        self.write_enabled = False
        self.server_config: dict[str, Any] = {}
        # Registry-ID des Server-/Verbindungsgeraets (via_device_id der Komponenten)
        self.hub_device_id: str | None = None

    async def _async_setup(self) -> None:
        """Einmalig beim Start: Registerkarte und (mit Passwort) Server-Konfiguration."""
        try:
            self.register_map = await self.client.register_map()
            if self.client.has_password:
                self.server_config = await self.client.server_config()
        except BrunnerAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except BrunnerForbiddenError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="forbidden"
            ) from err
        except BrunnerConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        irs = ir_regs(self.register_map)
        self.registers = {
            live_key(reg["kind"], reg["reg"], irs): reg | {"group": group}
            for group, grp in self.register_map.items()
            for reg in grp.get("registers", [])
        }
        self.write_enabled = bool(self.server_config.get("write"))

    async def _async_update_data(self) -> BrunnerData:
        try:
            health, live = await asyncio.gather(
                self.client.health(), self.client.live()
            )
        except BrunnerForbiddenError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="forbidden"
            ) from err
        except BrunnerConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        return BrunnerData(health=health, values=live.get("values") or {})

    @property
    def server_groups(self) -> list[str] | None:
        """Geraete, die der Server abfragt (nur mit Passwort bekannt)."""
        groups = self.server_config.get("groups")
        return list(groups) if isinstance(groups, list) else None

    def live_groups(self) -> set[str]:
        """Geraete, fuer die der letzte Abruf Werte enthielt."""
        return {v.get("group") for v in (self.data.values if self.data else {}).values()}

    def group_title(self, group: str) -> str:
        """Anzeigename einer Gruppe laut Registerkarte."""
        return self.register_map.get(group, {}).get("title", group)
