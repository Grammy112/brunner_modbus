"""Gemeinsamer Schreibweg fuer Schalter und Zahlen."""

from __future__ import annotations

import asyncio

from homeassistant.exceptions import HomeAssistantError

from .errors import BrunnerConnectionError, BrunnerWriteError
from .const import DOMAIN, REFRESH_DELAY_AFTER_WRITE
from .coordinator import BrunnerCoordinator


async def async_write_register(
    coordinator: BrunnerCoordinator, reg: int, value: float, name: str
) -> None:
    """Schreibt per Modbus TCP am Geraet und liest danach neu ein.

    Freigabe, erlaubte Register und Wertebereich prueft BrunnerLocalClient.write.
    """
    try:
        await coordinator.client.write(reg, value)
    except (BrunnerWriteError, BrunnerConnectionError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="write_failed",
            translation_placeholders={"name": name, "error": str(err)},
        ) from err
    # kurz warten, bis das Geraet den neuen Wert meldet, dann nachlesen
    await asyncio.sleep(REFRESH_DELAY_AFTER_WRITE)
    await coordinator.async_request_refresh()
