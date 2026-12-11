"""Einrichtung ohne Servermodus: direkt das Modbus-Formular, Neu konfigurieren, alter Servereintrag."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "brunner_modbus"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    yield


@pytest.fixture
def ok_conn():
    with patch(
        "custom_components.brunner_modbus.local.BrunnerLocalClient.test_connection", AsyncMock()
    ) as m, patch(
        "custom_components.brunner_modbus.local.BrunnerLocalClient.close", AsyncMock()
    ):
        yield m


async def test_user_step_is_direct_form(hass, ok_conn):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    keys = {str(k) for k in result["data_schema"].schema}
    assert "password" not in keys
    assert {"host", "port", "unit", "offset", "groups", "write", "detect"} <= keys

    with patch("custom_components.brunner_modbus.async_setup_entry", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": "192.168.188.215", "port": 502, "unit": 1, "offset": "0", "groups": ["bhz"], "write": True, "detect": False},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"mode": "direct", "host": "192.168.188.215", "port": 502, "unit": 1, "offset": 0, "write": True}
    assert result["options"]["direct_groups"] == ["bhz"]


async def test_old_server_entry_fails_and_reconfigures(hass, ok_conn):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="192.168.188.213:8122",
                            data={"mode": "server", "host": "192.168.188.213", "port": 8122, "password": "x"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "1.6.0" in (entry.reason or "")

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "reconfigure"
    with patch("custom_components.brunner_modbus.async_setup_entry", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": "192.168.188.215", "port": 502, "unit": 1, "offset": "0", "groups": ["bhz", "bph"], "write": False},
        )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.data["mode"] == "direct" and "password" not in entry.data
    assert entry.unique_id == "192.168.188.215:502"
    assert entry.options["direct_groups"] == ["bhz", "bph"]


async def test_direct_entry_loads(hass):
    """Echter Einrichtungsweg mit gemocktem Geraet: Abfrage, Entitaeten, Verbindungsgeraet."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id="10.0.0.1:502",
                            data={"mode": "direct", "host": "10.0.0.1", "port": 502, "unit": 1, "offset": 0, "write": False},
                            options={"direct_groups": ["bhz"], "direct_skip": {}})
    entry.add_to_hass(hass)

    # ueber den HA-Loader laden (wie bei der Einrichtung), dann patchen
    import importlib

    from homeassistant.loader import async_get_integration

    integ = await async_get_integration(hass, DOMAIN)
    await integ.async_get_component()
    local = importlib.import_module(f"{integ.pkg_path}.local")
    diagnostics = importlib.import_module(f"{integ.pkg_path}.diagnostics")

    async def fake_read(self, kind, address, count=1):
        return [400] * count  # 40,0 °C bei Teiler 10

    with patch.object(local._ModbusTcp, "read", fake_read), patch.object(local._ModbusTcp, "close", AsyncMock()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        from homeassistant.helpers import device_registry as dr

        devs = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        hub = next((d for d in devs if (DOMAIN, entry.entry_id) in d.identifiers), None)
        assert hub is not None and hub.name == "Brunner Modbus"
        assert len(hass.states.async_entity_ids("sensor")) > 10
        d = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert "config" in d and d["config"]["groups"] == ["bhz"]
        assert await hass.config_entries.async_unload(entry.entry_id)
