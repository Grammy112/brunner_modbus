"""Eigenheiten des echten BRUNNER-Energiemanagers (gemessen an einer Anlage):

* an der ersten Stelle jeder Antwort steht der Wert des letzten abgefragten Registers,
* Abfragen, die an einer unbekannten Adresse beginnen oder enden, beantwortet er nicht,
* Funktion 3 (Holding-Register) wird nie beantwortet,
* 0x0FA0 (400,0 °C), 0x2710 (1000,0 °C) und 0xCCCC (-1310,8 °C) stehen fuer einen
  nicht angeschlossenen Fuehler.
"""

import importlib

import pytest

from homeassistant.loader import async_get_integration

NO_SENSOR = 0x0FA0


def truth(addr: int) -> int:
    if addr in (2947, 2948, 2949, 2950):
        return NO_SENSOR
    if addr == 2953:
        return 0x2710  # 1000,0 °C
    if addr == 2954:
        return 0xCCCC  # -1310,8 °C
    if addr == 2955:
        return 0x04B0  # 120,0 °C (EOS)
    return 100 + addr % 500


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    yield


async def _local(hass):
    integ = await async_get_integration(hass, "brunner_modbus")
    await integ.async_get_component()
    return importlib.import_module(f"{integ.pkg_path}.local")


async def test_brunner_quirks(hass, monkeypatch):
    local = await _local(hass)
    calls: list[tuple[str, int, int]] = []

    known = {r["reg"] for g in local.load_register_map().values() for r in g["registers"]}

    async def fake_read(self, kind, address, count=1):
        calls.append((kind, address, count))
        if kind == "HR" or address not in known or address + count - 1 not in known:
            raise TimeoutError
        vals = [truth(address + i) for i in range(count)]
        vals[0] = vals[-1]
        return vals

    monkeypatch.setattr(local._ModbusTcp, "read", fake_read)
    client = local.BrunnerLocalClient("127.0.0.1", 1502, groups=["bhz"], write=True)
    live = (await client.live())["values"]
    health = await client.health()

    assert health["errors"] == 0
    assert health["hr_via_ir"] is True
    assert live["2941"]["value"] == round(truth(2941) / 10, 2)  # erster Blockwert stimmt
    assert live["2946"]["value"] == round(truth(2946) / 10, 2)
    assert live["2947"]["value"] is None  # kein Fuehler statt 400 °C
    assert live["2953"]["value"] is None  # kein Fuehler statt 1000 °C
    assert live["2954"]["value"] is None  # kein Fuehler statt -1310,8 °C
    assert live["2955"]["value"] is None  # kein Fuehler statt 120,0 °C
    assert live["2976"]["value"] == truth(2976)  # Holding-Register ueber Input-Register
    assert live["3185h"]["value"] is None  # unter 3185 liegt ein anderes Input-Register
    assert live["3333"]["value"] == round(truth(3333) / 10, 2)  # Block nach unbekannter Adresse
    assert live["3331"]["value"] == truth(3331)
    # Faktoren nach dem Brunner-Display: 6 Monate in 2 kWh, aktuelles Jahr (32 Bit) in 0,1 kWh
    assert live["3218"]["value"] == truth(3218) * 2
    assert live["3219+"]["value"] == round(((truth(3220) << 16) | truth(3219)) / 10, 2)
    # keine Abfrage beginnt oder endet an einer unbekannten Adresse
    assert all(a in known and a + n - 1 in known for k, a, n in calls if k == "IR")


async def test_well_behaved_device_unchanged(hass, monkeypatch):
    """Ein Geraet, das Nachbarregister ablehnt, wird ohne Rand gelesen."""
    local = await _local(hass)
    from_errors = importlib.import_module(local.__name__.rsplit(".", 1)[0] + ".errors")
    wanted = {r["reg"] for r in local.load_register_map()["bhz"]["registers"]}

    async def fake_read(self, kind, address, count=1):
        regs = range(address, address + count)
        if any(a not in wanted for a in regs):
            raise from_errors.BrunnerModbusError("Modbus-Exception 2")
        return [400] * count

    monkeypatch.setattr(local._ModbusTcp, "read", fake_read)
    client = local.BrunnerLocalClient("127.0.0.1", 502, groups=["bhz"])
    live = (await client.live())["values"]
    assert live["2941"]["value"] == 40.0
    assert (await client.health())["hr_via_ir"] is False


async def test_unreadable_holding_register_disabled(hass, monkeypatch):
    """HR 3185 (Heizkreis 2 Sommer ab) ist bei Lesen ueber Input-Register nie lesbar: keine leere Entitaet."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    local = await _local(hass)
    known = {r["reg"] for g in local.load_register_map().values() for r in g["registers"]}

    async def fake_read(self, kind, address, count=1):
        if kind == "HR" or address not in known or address + count - 1 not in known:
            raise TimeoutError
        vals = [truth(address + i) for i in range(count)]
        vals[0] = vals[-1]
        return vals

    async def no_close(self):
        return None

    monkeypatch.setattr(local._ModbusTcp, "read", fake_read)
    monkeypatch.setattr(local._ModbusTcp, "close", no_close)
    entry = MockConfigEntry(
        domain="brunner_modbus", unique_id="127.0.0.1:1502",
        data={"mode": "direct", "host": "127.0.0.1", "port": 1502, "unit": 1, "offset": 0, "write": True},
        options={"direct_groups": ["bhz"]},
    )
    entry.add_to_hass(hass)
    reg = er.async_get(hass)
    old = reg.async_get_or_create("number", "brunner_modbus", f"{entry.entry_id}_bhz_HR3185", config_entry=entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert reg.async_get(old.entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert reg.async_get_entity_id("number", "brunner_modbus", f"{entry.entry_id}_bhz_HR3165") is not None
    names = [e.original_name for e in er.async_entries_for_config_entry(reg, entry.entry_id)]
    assert "Solar Kollektor außen (2)" in names
    assert len(names) == len(set(names))
    await hass.config_entries.async_unload(entry.entry_id)


async def test_detect_silent_groups(hass, monkeypatch):
    """Geraete, auf die der Energiemanager schweigt, gelten als nicht verbaut statt als Verbindungsfehler."""
    local = await _local(hass)
    detect = importlib.import_module(local.__name__.rsplit(".", 1)[0] + ".detect")
    rmap = local.load_register_map()
    present = {r["reg"] for g in ("bhz", "bph") for r in rmap[g]["registers"]}

    async def fake_read(self, kind, address, count=1):
        if kind == "HR" or address not in present or address + count - 1 not in present:
            raise TimeoutError
        vals = [truth(address + i) for i in range(count)]
        vals[0] = vals[-1]
        return vals

    monkeypatch.setattr(local._ModbusTcp, "read", fake_read)
    monkeypatch.setattr(local._ModbusTcp, "_pause_before_connect", lambda self: _noop())
    client = local.BrunnerLocalClient("127.0.0.1", 1502, groups=["bhz"])
    res = await detect.detect(client, rmap)
    assert res["bhz"].found and res["bph"].found
    assert not res["bsv"].found and res["bsv"].answered == 0


async def _noop():
    return None
