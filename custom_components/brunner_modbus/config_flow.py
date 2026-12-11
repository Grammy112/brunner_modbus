"""Einrichtung ueber die Oberflaeche (Einstellungen > Geraete & Dienste)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    BrunnerAuthError,
    BrunnerClient,
    BrunnerConnectionError,
    BrunnerError,
    BrunnerForbiddenError,
)
from .detect import GroupResult, detect
from .const import (
    CONF_MODE,
    CONF_OFFSET,
    CONF_SCAN_INTERVAL,
    CONF_UNIT,
    CONF_WRITE,
    DEFAULT_DIRECT_PORT,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_UNIT,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    MODE_DIRECT,
    MODE_SERVER,
    OPT_DIRECT_GROUPS,
    OPT_DIRECT_SKIP,
    REFRESH_AFTER_CONFIG,
)
from .local import DEFAULT_GROUPS as DIRECT_DEFAULT_GROUPS, BrunnerLocalClient, load_register_map

CONF_GROUPS = "groups"
CONF_GROUP = "group"
CONF_REGISTERS = "registers"
CONF_DETECT = "detect"
CONF_SKIP_SILENT = "skip_silent"
from .coordinator import BrunnerConfigEntry

try:  # ab HA 2025.8: Optionen laden den Eintrag selbst neu
    from homeassistant.config_entries import OptionsFlowWithReload as _OptionsBase

    OPTIONS_RELOAD_BUILTIN = True
except ImportError:  # aeltere Versionen: Update-Listener in __init__.py
    _OptionsBase = OptionsFlow
    OPTIONS_RELOAD_BUILTIN = False

_LOGGER = logging.getLogger(__name__)

_PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _user_schema(defaults: Mapping[str, Any], *, detect_option: bool = False) -> vol.Schema:
    schema: dict[Any, Any] = {
        vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
        vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
        vol.Optional(CONF_PASSWORD): _PASSWORD_SELECTOR,
    }
    if detect_option:
        schema[vol.Required(CONF_DETECT, default=defaults.get(CONF_DETECT, True))] = BooleanSelector()
    return vol.Schema(schema)


def _direct_schema(
    defaults: Mapping[str, Any], groups: list[str], *, detect_option: bool = False
) -> vol.Schema:
    """Direktverbindung: Geraete-IP, Modbus-Port, Unit-ID, Offset und Geraete."""
    rmap = load_register_map()
    schema: dict[Any, Any] = {
        vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
        vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_DIRECT_PORT)): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
        vol.Required(CONF_UNIT, default=defaults.get(CONF_UNIT, DEFAULT_UNIT)): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
        vol.Required(CONF_OFFSET, default=str(defaults.get(CONF_OFFSET, 0))): SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value="0", label="0 (Register wie im Brunner-Dokument)"),
                    SelectOptionDict(value="-1", label="-1 (Gerät zählt ab 1)"),
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(CONF_GROUPS, default=groups): SelectSelector(
            SelectSelectorConfig(
                options=[SelectOptionDict(value=g, label=i.get("title", g)) for g, i in rmap.items()],
                multiple=True,
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_WRITE, default=bool(defaults.get(CONF_WRITE, False))): BooleanSelector(),
    }
    if detect_option:
        schema[vol.Required(CONF_DETECT, default=defaults.get(CONF_DETECT, False))] = BooleanSelector()
    return vol.Schema(schema)


def _clean_direct(user_input: Mapping[str, Any]) -> dict[str, Any]:
    return {
        CONF_MODE: MODE_DIRECT,
        CONF_HOST: user_input[CONF_HOST].strip(),
        CONF_PORT: int(user_input[CONF_PORT]),
        CONF_UNIT: int(user_input[CONF_UNIT]),
        CONF_OFFSET: int(user_input[CONF_OFFSET]),
        CONF_WRITE: bool(user_input.get(CONF_WRITE, False)),
    }


async def _validate_direct(data: Mapping[str, Any], groups: list[str]) -> tuple[dict[str, str], BrunnerLocalClient | None]:
    """Prueft, ob der Energiemanager direkt per Modbus antwortet."""
    client = BrunnerLocalClient(
        data[CONF_HOST], data[CONF_PORT], data[CONF_UNIT], data[CONF_OFFSET], groups
    )
    try:
        await client.test_connection()
    except BrunnerError as err:
        _LOGGER.debug("Direktverbindung fehlgeschlagen: %s", err)
        await client.close()
        return {"base": "cannot_connect_direct"}, None
    except Exception:
        _LOGGER.exception("Unerwarteter Fehler bei der Pruefung")
        await client.close()
        return {"base": "unknown"}, None
    return {}, client


class _DetectMixin:
    """Gemeinsamer Ablauf der automatischen Erkennung (Einrichtung und Optionen).

    Schritt detect zeigt den Fortschritt, solange der Server die Register liest,
    detect_result die erkannten Geraete zum Bestaetigen.
    """

    _detect_task: asyncio.Task | None = None
    _detect_results: dict[str, GroupResult] | None = None
    _detect_error: str | None = None

    def _detect_client(self) -> BrunnerClient:
        raise NotImplementedError

    def _detect_map(self) -> dict[str, Any]:
        raise NotImplementedError

    def _detect_current(self) -> tuple[list[str], dict[str, list[int]]]:
        """Bisherige Geraete und abgeschaltete Register des Servers."""
        raise NotImplementedError

    async def _detect_finish(self, groups: list[str], skip: dict[str, list[int]]) -> ConfigFlowResult | str:
        """Speichert die Auswahl; liefert das Ergebnis oder einen Fehlerschluessel."""
        raise NotImplementedError

    async def _run_detect(self) -> None:
        def _progress(share: float) -> None:
            update = getattr(self, "async_update_progress", None)
            if update is not None:
                update(share)

        try:
            self._detect_results = await detect(
                self._detect_client(), self._detect_map(), _progress
            )
        except BrunnerAuthError:
            self._detect_error = "invalid_auth"
        except BrunnerError as err:
            _LOGGER.warning("Automatische Erkennung fehlgeschlagen: %s", err)
            self._detect_error = "cannot_connect"

    async def async_step_detect(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Register aller Geraete lesen (Fortschritt)."""
        if self._detect_task is None:
            self._detect_results = None
            self._detect_error = None
            self._detect_task = self.hass.async_create_task(self._run_detect())  # type: ignore[attr-defined]
        if not self._detect_task.done():
            return self.async_show_progress(  # type: ignore[attr-defined]
                step_id="detect",
                progress_action="detect",
                progress_task=self._detect_task,
            )
        self._detect_task = None
        if self._detect_error is not None:
            return self.async_show_progress_done(next_step_id="detect_failed")  # type: ignore[attr-defined]
        return self.async_show_progress_done(next_step_id="detect_result")  # type: ignore[attr-defined]

    async def async_step_detect_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Erkennung nicht moeglich."""
        return self.async_abort(reason=f"detect_{self._detect_error}")  # type: ignore[attr-defined]

    async def async_step_detect_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Erkannte Geraete bestaetigen."""
        results = self._detect_results or {}
        rmap = self._detect_map()
        current, skip = self._detect_current()
        found = [g for g, r in results.items() if r.found]
        errors: dict[str, str] = {}
        if user_input is not None:
            groups = [g for g in user_input[CONF_GROUPS] if g in rmap]
            if not groups:
                errors[CONF_GROUPS] = "no_groups"
            else:
                new_skip = {g: list(v) for g, v in skip.items()}
                if user_input.get(CONF_SKIP_SILENT):
                    for g in groups:
                        res = results.get(g)
                        if res is None or not res.silent or len(res.silent) >= res.total:
                            continue
                        new_skip[g] = sorted(set(new_skip.get(g, [])) | set(res.silent))
                outcome = await self._detect_finish(groups, new_skip)
                if not isinstance(outcome, str):
                    return outcome
                errors["base"] = outcome
        elif not found:
            errors["base"] = "nothing_found"

        lines = []
        for g, info in rmap.items():
            res = results.get(g)
            if res is None:
                continue
            mark = "✅" if res.found else "▫️"
            lines.append(f"{mark} **{res.title}** – {res.reason()}")
        silent_total = sum(len(r.silent) for g, r in results.items() if r.found)
        options = [
            SelectOptionDict(
                value=g,
                label=f"{info.get('title', g)}" + (" ✅" if g in found else ""),
            )
            for g, info in rmap.items()
        ]
        return self.async_show_form(  # type: ignore[attr-defined]
            step_id="detect_result",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GROUPS, default=found or current): SelectSelector(
                        SelectSelectorConfig(
                            options=options, multiple=True, mode=SelectSelectorMode.LIST
                        )
                    ),
                    vol.Required(CONF_SKIP_SILENT, default=silent_total > 0): BooleanSelector(),
                }
            ),
            description_placeholders={
                "results": "\n\n".join(lines),
                "found": str(len(found)),
                "silent": str(silent_total),
            },
            errors=errors,
        )


class BrunnerConfigFlow(_DetectMixin, ConfigFlow, domain=DOMAIN):
    """Config Flow fuer Brunner Modbus."""

    VERSION = 1

    def __init__(self) -> None:
        """Init."""
        self._data: dict[str, Any] = {}
        self._client: BrunnerClient | None = None
        self._rmap: dict[str, Any] = {}
        self._server_cfg: dict[str, Any] = {}
        self._mode = MODE_SERVER

    # Erkennung waehrend der Einrichtung
    def _detect_client(self) -> BrunnerClient:
        assert self._client is not None
        return self._client

    def _detect_map(self) -> dict[str, Any]:
        return self._rmap

    def _detect_current(self) -> tuple[list[str], dict[str, list[int]]]:
        cfg = self._server_cfg
        return list(cfg.get(CONF_GROUPS, [])), {
            g: list(v) for g, v in (cfg.get("skip") or {}).items()
        }

    async def _detect_finish(
        self, groups: list[str], skip: dict[str, list[int]]
    ) -> ConfigFlowResult | str:
        if self._mode == MODE_DIRECT:
            client = self._detect_client()
            if isinstance(client, BrunnerLocalClient):
                await client.close()
            return self.async_create_entry(
                title="Brunner Energiemanager (direkt)",
                data=self._data,
                options={OPT_DIRECT_GROUPS: groups, OPT_DIRECT_SKIP: skip},
            )
        try:
            await self._detect_client().save_config({CONF_GROUPS: groups, "skip": skip})
        except BrunnerAuthError:
            return "invalid_auth"
        except BrunnerError as err:
            _LOGGER.warning("Server-Konfiguration nicht gespeichert: %s", err)
            return "save_failed"
        return self.async_create_entry(title="Brunner Energiemanager", data=self._data)

    async def _validate(self, data: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
        """Prueft Erreichbarkeit und (falls angegeben) das Passwort."""
        errors: dict[str, str] = {}
        info: dict[str, Any] = {}
        client = BrunnerClient(
            async_get_clientsession(self.hass),
            data[CONF_HOST],
            data[CONF_PORT],
            data.get(CONF_PASSWORD),
        )
        try:
            info["health"] = await client.health()
            info["map"] = await client.register_map()
            info["client"] = client
            if client.has_password:
                info["config"] = await client.server_config()
        except BrunnerForbiddenError:
            errors["base"] = "forbidden"
        except BrunnerAuthError:
            errors[CONF_PASSWORD] = "invalid_auth"
        except BrunnerConnectionError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unerwarteter Fehler bei der Pruefung")
            errors["base"] = "unknown"
        return errors, info

    @staticmethod
    def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
        data = {
            CONF_MODE: MODE_SERVER,
            CONF_HOST: user_input[CONF_HOST].strip(),
            CONF_PORT: int(user_input[CONF_PORT]),
        }
        if user_input.get(CONF_PASSWORD):
            data[CONF_PASSWORD] = user_input[CONF_PASSWORD]
        return data

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Verbindungsart waehlen."""
        return self.async_show_menu(step_id="user", menu_options=[MODE_SERVER, MODE_DIRECT])

    async def async_step_direct(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Direkt per Modbus TCP am Energiemanager (wie Version 0.2)."""
        errors: dict[str, str] = {}
        groups = list((user_input or {}).get(CONF_GROUPS) or DIRECT_DEFAULT_GROUPS)
        if user_input is not None:
            data = _clean_direct(user_input)
            await self.async_set_unique_id(f"{data[CONF_HOST].lower()}:{data[CONF_PORT]}")
            self._abort_if_unique_id_configured()
            if not groups:
                errors[CONF_GROUPS] = "no_groups"
            else:
                errors, client = await _validate_direct(data, groups)
            if not errors:
                assert client is not None
                if user_input.get(CONF_DETECT):
                    self._mode = MODE_DIRECT
                    self._data = data
                    self._client = client
                    self._rmap = load_register_map()
                    self._server_cfg = await client.server_config()
                    return await self.async_step_detect()
                await client.close()
                return self.async_create_entry(
                    title="Brunner Energiemanager (direkt)",
                    data=data,
                    options={OPT_DIRECT_GROUPS: groups, OPT_DIRECT_SKIP: {}},
                )
        return self.async_show_form(
            step_id="direct",
            data_schema=_direct_schema(user_input or {}, groups, detect_option=True),
            errors=errors,
        )

    async def async_step_server(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Server-Adresse und optional Passwort."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = self._clean(user_input)
            await self.async_set_unique_id(f"{data[CONF_HOST].lower()}:{data[CONF_PORT]}")
            self._abort_if_unique_id_configured()
            want_detect = bool(user_input.get(CONF_DETECT))
            if want_detect and CONF_PASSWORD not in data:
                errors[CONF_PASSWORD] = "detect_needs_password"
            else:
                errors, info = await self._validate(data)
            if not errors:
                if not want_detect:
                    return self.async_create_entry(title="Brunner Energiemanager", data=data)
                self._data = data
                self._client = info["client"]
                self._rmap = info["map"]
                self._server_cfg = info.get("config") or {}
                return await self.async_step_detect()
        return self.async_show_form(
            step_id="server",
            data_schema=_user_schema(user_input or {}, detect_option=True),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Verbindungsart waehlen (die bisherige steht vorn)."""
        current = self._get_reconfigure_entry().data.get(CONF_MODE, MODE_SERVER)
        order = [MODE_DIRECT, MODE_SERVER] if current == MODE_DIRECT else [MODE_SERVER, MODE_DIRECT]
        return self.async_show_menu(
            step_id="reconfigure", menu_options=[f"reconfigure_{m}" for m in order]
        )

    async def async_step_reconfigure_direct(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Direktverbindung einstellen oder vom Server darauf umstellen."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        was_direct = entry.data.get(CONF_MODE) == MODE_DIRECT
        groups = list(
            (user_input or {}).get(CONF_GROUPS)
            or entry.options.get(OPT_DIRECT_GROUPS)
            or DIRECT_DEFAULT_GROUPS
        )
        if user_input is not None:
            data = _clean_direct(user_input)
            unique_id = f"{data[CONF_HOST].lower()}:{data[CONF_PORT]}"
            if unique_id != entry.unique_id:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
            if not groups:
                errors[CONF_GROUPS] = "no_groups"
            else:
                errors, client = await _validate_direct(data, groups)
                if client is not None:
                    await client.close()
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=unique_id,
                    data=data,
                    options={
                        **entry.options,
                        OPT_DIRECT_GROUPS: groups,
                        OPT_DIRECT_SKIP: entry.options.get(OPT_DIRECT_SKIP, {}),
                    },
                )
        defaults: Mapping[str, Any] = user_input or (entry.data if was_direct else {})
        return self.async_show_form(
            step_id="reconfigure_direct",
            data_schema=_direct_schema(defaults, groups),
            errors=errors,
        )

    async def async_step_reconfigure_server(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adresse, Port oder Passwort des Servers aendern bzw. auf den Server umstellen."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = self._clean(user_input)
            if CONF_PASSWORD not in data and entry.data.get(CONF_PASSWORD):
                data[CONF_PASSWORD] = entry.data[CONF_PASSWORD]  # nur im Servermodus gespeichert
            unique_id = f"{data[CONF_HOST].lower()}:{data[CONF_PORT]}"
            if unique_id != entry.unique_id:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
            errors, _ = await self._validate(data)
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, data=data
                )
        was_server = entry.data.get(CONF_MODE, MODE_SERVER) == MODE_SERVER
        return self.async_show_form(
            step_id="reconfigure_server",
            data_schema=_user_schema(user_input or (entry.data if was_server else {})),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Passwort wurde in der Server-Oberflaeche geaendert."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Neues Passwort abfragen."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            errors, _ = await self._validate(data)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=data)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD_SELECTOR}),
            description_placeholders={"host": entry.data[CONF_HOST]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: BrunnerConfigEntry) -> BrunnerOptionsFlow:
        """Optionen."""
        return BrunnerOptionsFlow()


class BrunnerOptionsFlow(_DetectMixin, _OptionsBase):
    """Optionen: Abrufintervall in HA sowie Geraete und Register im Server."""

    def __init__(self) -> None:
        """Init."""
        self._group: str | None = None

    @property
    def _coordinator(self):
        return self.config_entry.runtime_data

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Was soll eingestellt werden?"""
        return self.async_show_menu(
            step_id="init", menu_options=["detect_start", "devices", "registers", "interval"]
        )

    # ------------------------------------------------------------ Automatische Erkennung
    async def async_step_detect_start(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Erst Passwort/Verbindung pruefen, dann lesen."""
        cfg, reason = await self._load_server()
        if cfg is None:
            return self.async_abort(reason=reason)
        return await self.async_step_detect()

    def _detect_client(self) -> BrunnerClient:
        return self._coordinator.client

    def _detect_map(self) -> dict[str, Any]:
        return self._coordinator.register_map

    def _detect_current(self) -> tuple[list[str], dict[str, list[int]]]:
        cfg = self._coordinator.server_config or {}
        return list(cfg.get(CONF_GROUPS, [])), {
            g: list(v) for g, v in (cfg.get("skip") or {}).items()
        }

    async def _detect_finish(
        self, groups: list[str], skip: dict[str, list[int]]
    ) -> ConfigFlowResult | str:
        error = await self._save_server({CONF_GROUPS: groups, "skip": skip})
        if error is not None:
            return error
        return self.async_create_entry(data=dict(self.config_entry.options))

    # ------------------------------------------------------------ Abrufintervall
    async def async_step_interval(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Abrufintervall in Home Assistant."""
        if user_input is not None:
            return self.async_create_entry(
                data={**self.config_entry.options,
                      CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])}
            )
        current = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        return self.async_show_form(
            step_id="interval",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL,
                            max=MAX_SCAN_INTERVAL,
                            step=1,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
        )

    # ------------------------------------------------------------ Server-Konfiguration
    async def _load_server(self) -> tuple[dict[str, Any] | None, str | None]:
        """Aktuelle Server-Konfiguration; (None, Abbruchgrund) ohne Passwort/Verbindung."""
        coordinator = self._coordinator
        if not coordinator.client.has_password:
            return None, "password_required"
        try:
            cfg = await coordinator.client.server_config()
        except BrunnerAuthError:
            return None, "invalid_auth"
        except BrunnerError:
            return None, "cannot_connect"
        coordinator.server_config = cfg
        return cfg, None

    async def _save_server(self, changes: dict[str, Any]) -> str | None:
        coordinator = self._coordinator
        try:
            coordinator.server_config = await coordinator.client.save_config(changes)
        except BrunnerAuthError:
            return "invalid_auth"
        except BrunnerError as err:
            _LOGGER.warning("Server-Konfiguration nicht gespeichert: %s", err)
            return "save_failed"

        async def _refresh_later() -> None:
            # Der Server fragt sofort neu ab; danach erscheinen die Entitaeten von selbst.
            await asyncio.sleep(REFRESH_AFTER_CONFIG)
            await coordinator.async_request_refresh()

        self.hass.async_create_background_task(_refresh_later(), f"{DOMAIN}_refresh")
        return None

    def _group_options(self) -> list[SelectOptionDict]:
        rmap = self._coordinator.register_map
        return [
            SelectOptionDict(
                value=g,
                label=f"{info.get('title', g)} ({len(info.get('registers', []))} Register)",
            )
            for g, info in rmap.items()
        ]

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Verbaute Komponenten: welche Geraete der Server abfragt."""
        cfg, reason = await self._load_server()
        if cfg is None:
            return self.async_abort(reason=reason)
        errors: dict[str, str] = {}
        if user_input is not None:
            groups = [g for g in user_input[CONF_GROUPS] if g in self._coordinator.register_map]
            if not groups:
                errors[CONF_GROUPS] = "no_groups"
            else:
                error = await self._save_server({CONF_GROUPS: groups})
                if error is None:
                    return self.async_create_entry(data=dict(self.config_entry.options))
                errors["base"] = error
        return self.async_show_form(
            step_id="devices",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GROUPS, default=list(cfg.get(CONF_GROUPS, []))): SelectSelector(
                        SelectSelectorConfig(
                            options=self._group_options(),
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_registers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Geraet waehlen, dessen Register eingestellt werden."""
        cfg, reason = await self._load_server()
        if cfg is None:
            return self.async_abort(reason=reason)
        if user_input is not None:
            self._group = user_input[CONF_GROUP]
            return await self.async_step_register_select()
        groups = [g for g in cfg.get(CONF_GROUPS, []) if g in self._coordinator.register_map]
        options = [o for o in self._group_options() if o["value"] in groups]
        return self.async_show_form(
            step_id="registers",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GROUP, default=groups[0] if groups else None): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
        )

    async def async_step_register_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Register eines Geraets an- und abwaehlen."""
        assert self._group is not None
        coordinator = self._coordinator
        group = self._group
        info = coordinator.register_map.get(group, {})
        regs = info.get("registers", [])
        skip_all: dict[str, list[int]] = {
            g: list(v) for g, v in (coordinator.server_config.get("skip") or {}).items()
        }
        skipped = set(skip_all.get(group, []))
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = {int(r) for r in user_input[CONF_REGISTERS]}
            if not chosen:
                errors[CONF_REGISTERS] = "no_registers"
            else:
                skip_all[group] = sorted({r["reg"] for r in regs if r["reg"] not in chosen})
                if not skip_all[group]:
                    skip_all.pop(group)
                error = await self._save_server({"skip": skip_all})
                if error is None:
                    return self.async_create_entry(data=dict(self.config_entry.options))
                errors["base"] = error
        # Eine Zeile je Registernummer; gibt es sie als IR und HR (z. B. 3185), beide Namen
        labels: dict[int, list[str]] = {}
        for r in regs:
            labels.setdefault(r["reg"], []).append(
                r["name"] + (f" ({r['unit']})" if r.get("unit") else "")
                + (" ✎" if r.get("writable") else "")
            )
        options = [
            SelectOptionDict(value=str(reg), label=f"{reg} · " + " / ".join(names))
            for reg, names in labels.items()
        ]
        return self.async_show_form(
            step_id="register_select",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_REGISTERS,
                        default=[str(reg) for reg in labels if reg not in skipped],
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=options, multiple=True, mode=SelectSelectorMode.LIST
                        )
                    )
                }
            ),
            description_placeholders={
                "device": info.get("title", group),
                "total": str(len(regs)),
            },
            errors=errors,
        )
