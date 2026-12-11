"""Gemeinsamer Schreibweg fuer Schalter und Zahlen."""

from __future__ import annotations

import asyncio

from homeassistant.exceptions import HomeAssistantError

from .api import BrunnerAuthError, BrunnerConnectionError, BrunnerForbiddenError, BrunnerWriteError
from .const import DOMAIN, REFRESH_DELAY_AFTER_WRITE
from .coordinator import BrunnerCoordinator


async def async_write_register(
    coordinator: BrunnerCoordinator, reg: int, value: float, name: str
) -> None:
    """Schreibt ueber den Server bzw. direkt am Geraet und liest danach neu ein.

    Freigabe, erlaubte Register und Wertebereich prueft der Server (BR_WRITE=1) bzw. in der
    Direktverbindung BrunnerLocalClient.write.
    """
    try:
        await coordinator.client.write(reg, value)
    except BrunnerAuthError as err:
        coordinator.config_entry.async_start_reauth(coordinator.hass)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="auth_failed"
        ) from err
    except (BrunnerWriteError, BrunnerConnectionError, BrunnerForbiddenError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="write_failed",
            translation_placeholders={"name": name, "error": str(err)},
        ) from err
    # Der Server fragt nach dem Schreiben sofort neu ab; kurz warten, dann nachlesen
    await asyncio.sleep(REFRESH_DELAY_AFTER_WRITE)
    await coordinator.async_request_refresh()
