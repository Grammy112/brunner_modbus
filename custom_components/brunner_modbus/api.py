"""HTTP-Client fuer den Brunner Modbus Server (CT 113, Port 8122).

Die Integration spricht nicht selbst Modbus mit dem Energiemanager, sondern liest den
Zwischenspeicher des Servers. So bleibt es bei genau einem Modbus-Client am Geraet; der Server
regelt Takt und Sperre.

Endpunkte (siehe server.py):
  GET  /health      Status der Abfragen
  GET  /live        letzte Abfrage {key: {group, reg, kind, name, value, unit, text, writable}}
  GET  /map         Registerkarte {Gruppe: {title, rec, registers: [...]}}
  POST /login       {password} -> Sitzungs-Cookie "bsess"
  GET  /config.json (angemeldet) aktuelle Konfiguration inkl. "write"
  POST /write       (angemeldet) {reg, value}
  POST /config      (angemeldet) {groups: [...], skip: {gruppe: [register]}} Geraete/Register waehlen
"""

from __future__ import annotations

import asyncio
from http import HTTPStatus
from typing import Any

import aiohttp

REQUEST_TIMEOUT = 15
SESSION_COOKIE = "bsess"


class BrunnerError(Exception):
    """Grundklasse aller Fehler des Clients."""


class BrunnerConnectionError(BrunnerError):
    """Server nicht erreichbar oder unerwartete Antwort."""


class BrunnerForbiddenError(BrunnerError):
    """Server lehnt die IP von Home Assistant ab (BR_ALLOW)."""


class BrunnerAuthError(BrunnerError):
    """Passwort falsch, nicht gesetzt oder Anmeldung voruebergehend gesperrt."""


class BrunnerModbusError(BrunnerError):
    """Das Geraet hat eine Anfrage mit einer Modbus-Exception beantwortet."""


class BrunnerWriteError(BrunnerError):
    """Der Server hat den Schreibbefehl abgelehnt."""


class BrunnerClient:
    """Asynchroner Client fuer die JSON-Schnittstelle des Brunner Modbus Servers."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        password: str | None = None,
    ) -> None:
        self._session = session
        self._base = f"http://{host}:{port}"
        self._password = password or None
        self._token: str | None = None
        self._login_lock = asyncio.Lock()

    @property
    def base_url(self) -> str:
        """Adresse der Weboberflaeche."""
        return self._base

    @property
    def has_password(self) -> bool:
        """True, wenn ein Passwort fuer Konfiguration/Schreiben hinterlegt ist."""
        return self._password is not None

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        auth: bool = False,
    ) -> tuple[int, Any, aiohttp.ClientResponse]:
        headers: dict[str, str] = {}
        if auth and self._token:
            headers["Cookie"] = f"{SESSION_COOKIE}={self._token}"
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                async with self._session.request(
                    method, self._base + path, json=payload, headers=headers
                ) as resp:
                    try:
                        data = await resp.json(content_type=None)
                    except ValueError:
                        data = None
        except (aiohttp.ClientError, TimeoutError) as err:
            raise BrunnerConnectionError(
                f"{method} {path}: {err or type(err).__name__}"
            ) from err
        if resp.status == HTTPStatus.FORBIDDEN:
            raise BrunnerForbiddenError(
                "Der Server lehnt diese IP ab (BR_ALLOW in brunner.env)"
            )
        return resp.status, data, resp

    async def _get(self, path: str, *, auth: bool = False) -> Any:
        status, data, _ = await self._request("GET", path, auth=auth)
        if status == HTTPStatus.UNAUTHORIZED:
            raise BrunnerAuthError("Anmeldung erforderlich")
        if status != HTTPStatus.OK or data is None:
            raise BrunnerConnectionError(f"GET {path}: HTTP {status}")
        return data

    async def health(self) -> dict[str, Any]:
        """Status der Geraeteabfragen."""
        return await self._get("/health")

    async def live(self) -> dict[str, Any]:
        """Letzte Abfrage: {time, values}."""
        return await self._get("/live")

    async def register_map(self) -> dict[str, Any]:
        """Registerkarte aller Gruppen."""
        return await self._get("/map")

    async def login(self) -> None:
        """Meldet sich an und merkt sich das Sitzungs-Cookie."""
        if not self._password:
            raise BrunnerAuthError("Kein Passwort hinterlegt")
        async with self._login_lock:
            status, data, resp = await self._request(
                "POST", "/login", {"password": self._password}
            )
            if status == HTTPStatus.OK:
                morsel = resp.cookies.get(SESSION_COOKIE)
                if morsel is None or not morsel.value:
                    raise BrunnerConnectionError("Server lieferte kein Sitzungs-Cookie")
                self._token = morsel.value
                return
            self._token = None
            msg = (data or {}).get("error") if isinstance(data, dict) else None
            if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.TOO_MANY_REQUESTS):
                raise BrunnerAuthError(msg or f"HTTP {status}")
            raise BrunnerConnectionError(msg or f"POST /login: HTTP {status}")

    async def _authed_get(self, path: str) -> Any:
        if not self._token:
            await self.login()
        try:
            return await self._get(path, auth=True)
        except BrunnerAuthError:
            # Sitzung abgelaufen (8 h) oder Server neu gestartet: einmal neu anmelden
            await self.login()
            return await self._get(path, auth=True)

    async def server_config(self) -> dict[str, Any]:
        """Konfiguration des Servers (nur angemeldet), enthaelt u. a. groups und write."""
        return await self._authed_get("/config.json")

    async def write(self, reg: int, value: float) -> None:
        """Schreibt einen Anzeigewert in ein freigegebenes Holding Register."""
        for attempt in range(2):
            if not self._token:
                await self.login()
            status, data, _ = await self._request(
                "POST", "/write", {"reg": reg, "value": value}, auth=True
            )
            if status == HTTPStatus.UNAUTHORIZED and attempt == 0:
                self._token = None
                continue
            if status == HTTPStatus.OK and isinstance(data, dict) and data.get("ok"):
                return
            msg = data.get("error") if isinstance(data, dict) else None
            raise BrunnerWriteError(msg or f"HTTP {status}")
        raise BrunnerAuthError("Anmeldung fehlgeschlagen")

    async def scan(self, kind: str, start: int, end: int) -> dict[int, int]:
        """Rohwerte start..end (max. 125 Register) direkt vom Geraet, ueber den Server.

        BrunnerModbusError, wenn das Geraet den Bereich mit einer Modbus-Exception ablehnt.
        """
        path = f"/scan?from={start}&to={end}&kind={kind}"
        for attempt in range(2):
            if not self._token:
                await self.login()
            status, data, _ = await self._request("GET", path, auth=True)
            if status == HTTPStatus.UNAUTHORIZED and attempt == 0:
                self._token = None
                continue
            if status == HTTPStatus.OK and isinstance(data, dict):
                return {int(k): int(v) for k, v in data.items()}
            msg = data.get("error") if isinstance(data, dict) else None
            if msg and "Modbus-Exception" in msg:
                raise BrunnerModbusError(msg)
            raise BrunnerConnectionError(msg or f"GET /scan: HTTP {status}")
        raise BrunnerAuthError("Anmeldung fehlgeschlagen")

    async def save_config(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Aendert die Server-Konfiguration (z. B. groups, skip) und liefert die neue zurueck."""
        for attempt in range(2):
            if not self._token:
                await self.login()
            status, data, _ = await self._request("POST", "/config", changes, auth=True)
            if status == HTTPStatus.UNAUTHORIZED and attempt == 0:
                self._token = None
                continue
            if status == HTTPStatus.OK and isinstance(data, dict) and data.get("ok"):
                return data.get("config") or {}
            msg = data.get("error") if isinstance(data, dict) else None
            raise BrunnerConnectionError(msg or f"POST /config: HTTP {status}")
        raise BrunnerAuthError("Anmeldung fehlgeschlagen")
