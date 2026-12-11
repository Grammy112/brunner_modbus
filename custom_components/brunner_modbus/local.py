"""Direktverbindung zum Energiemanager per Modbus TCP.

Schlanker Modbus-Client (Funktionen 3, 4 und 6) mit den Abfragen, die Koordinator, Entitaeten,
Erkennung und Geraete-/Registerauswahl brauchen (health, live, map, scan, Konfiguration).

Home Assistant ist der Modbus-Client am Geraet. Viele
Energiemanager vertragen nur eine Verbindung; daneben sollte kein anderes Programm das Geraet abfragen.
Schreiben (Modbus-Funktion 6) ist nur moeglich, wenn es beim Einrichten eingeschaltet wurde, und
nur auf Holding-Register, die die Registerkarte als schreibbar fuehrt, innerhalb ihres Bereichs
(nur mit "Schreiben erlauben").
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
from pathlib import Path
import struct
import time
from typing import Any

from .errors import BrunnerConnectionError, BrunnerModbusError, BrunnerNoAnswer, BrunnerWriteError

DEFAULT_GROUPS = ["bsh", "bhz"]
REQUEST_PAUSE = 0.1  # Sekunden zwischen zwei Anfragen
# Nach dem Schliessen braucht der BRUNNER-Energiemanager einige Sekunden, bis er eine neue
# Verbindung annimmt (er bedient nur eine); sonst trennt er sie sofort wieder.
RECONNECT_PAUSE = 5.0
REQUEST_TIMEOUT = 8.0  # der Energiemanager antwortet mitunter erst nach 2-3 s
MAX_REGS = 125
# So meldet der Energiemanager einen nicht angeschlossenen Fuehler (gemessen an einer Anlage):
# 0x0FA0 = 400,0 °C, 0x2710 = 1000,0 °C, 0xCCCC = -1310,8 °C (Heizzentrale, BPH),
# 0x04B0 = 120,0 °C, 0x34BC = 1350,0 °C (EOS bei kaltem Ofen an allen freien Fuehlern)
# 0x3334 = 1310,8 °C (ohne Vorzeichen gelesenes 0xCCCC)
NO_SENSOR = frozenset({0x0FA0, 0x2710, 0xCCCC, 0x3334, 0x04B0, 0x34BC})
BLOCK_GAP = 8
BLOCK_LEN = 60


def _read_map() -> dict[str, Any]:
    with open(Path(__file__).parent / "registers.json", encoding="utf-8") as f:
        return json.load(f)


# Beim Import lesen (HA importiert Integrationen im Executor), nicht spaeter im Event-Loop
_MAP: dict[str, Any] = _read_map()


def load_register_map() -> dict[str, Any]:
    """Registerkarte im Format von GET /map des Servers (registers.json); nur lesen."""
    return _MAP


def ir_regs(rmap: dict[str, Any]) -> frozenset[int]:
    """Registernummern, die es als Input-Register gibt."""
    return frozenset(
        r["reg"] for grp in rmap.values() for r in grp.get("registers", []) if r.get("kind") == "IR"
    )


def live_key(kind: str, reg: int, irs: frozenset[int]) -> str:
    """Schluessel eines Registers in live/registers, wie im Server (brunnermap.live_key):
    "3141"; ein Holding-Register mit der Nummer eines Input-Registers bekommt "<reg>h"
    (z. B. 3185: IR "Waermeerzeuger 1 gestern", HR "Heizkreis 2 Sommer ab")."""
    return f"{reg}h" if kind == "HR" and reg in irs else str(reg)


def blocks(regs: list[tuple[str, int]]) -> list[tuple[str, int, int]]:
    """Fasst Register gleichen Typs zu Lesebloecken zusammen (wie brunnermap.blocks)."""
    out: list[tuple[str, int, int]] = []
    for kind in ("IR", "HR"):
        cur: list[int] | None = None
        for r in sorted({a for k, a in regs if k == kind}):
            if cur and r - cur[1] <= BLOCK_GAP and r - cur[0] < BLOCK_LEN:
                cur[1] = r
            else:
                if cur:
                    out.append((kind, cur[0], cur[1] - cur[0] + 1))
                cur = [r, r]
        if cur:
            out.append((kind, cur[0], cur[1] - cur[0] + 1))
    return out


def decode(raw: int | None, reg: dict[str, Any]) -> tuple[Any, str | None]:
    """Rohwert -> (Anzeigewert, Klartext), wie im Server."""
    if raw is None:
        return None, None
    v = raw - 0x10000 if reg.get("signed") and raw >= 0x8000 else raw
    d = abs(reg.get("div") or 1) or 1
    if raw in NO_SENSOR and reg.get("unit") == "°C":
        return None, None
    val = v if d == 1 else round(v / d, 2)
    return val, (reg.get("values") or {}).get(str(v))


class _ModbusTcp:
    """Minimaler Modbus-TCP-Client (Funktion 3/4 lesen), aus Version 0.2."""

    def __init__(self, host: str, port: int, unit: int, timeout: float = REQUEST_TIMEOUT) -> None:
        self.host, self.port, self.unit, self.timeout = host, port, unit, timeout
        self._r: asyncio.StreamReader | None = None
        self._w: asyncio.StreamWriter | None = None
        self._tid = 0
        self._lock = asyncio.Lock()
        self._last = 0.0
        self._closed_at = 0.0
        self.reconnect_pause = RECONNECT_PAUSE

    async def close(self) -> None:
        if self._w is not None:
            self._w.close()
            try:
                await self._w.wait_closed()
            except OSError:
                pass
            self._closed_at = time.monotonic()
        self._r = self._w = None

    async def _pause_before_connect(self) -> None:
        """Vor einer neuen Verbindung warten, bis das Geraet die alte freigegeben hat."""
        if self._w is None and self._closed_at:
            gap = self.reconnect_pause - (time.monotonic() - self._closed_at)
            if gap > 0:
                await asyncio.sleep(gap)

    async def read(self, kind: str, address: int, count: int = 1) -> list[int]:
        fc = 4 if kind == "IR" else 3
        async with self._lock:
            gap = REQUEST_PAUSE - (time.monotonic() - self._last)
            if gap > 0:
                await asyncio.sleep(gap)
            try:
                reused = self._w is not None
                await self._pause_before_connect()
                try:
                    return await asyncio.wait_for(self._read(fc, address, count), self.timeout)
                except (ConnectionError, asyncio.IncompleteReadError, OSError) as err:
                    if not reused or isinstance(err, TimeoutError):
                        raise  # keine Antwort: nicht sofort erneut fragen
                    # Geraet hat die offene Verbindung geschlossen (manche beantworten nur eine
                    # Anfrage je Verbindung): einmal mit frischer Verbindung wiederholen
                    await self.close()
                    await self._pause_before_connect()
                    return await asyncio.wait_for(self._read(fc, address, count), self.timeout)
            except BrunnerModbusError:
                raise
            except BaseException:
                await self.close()
                raise
            finally:
                self._last = time.monotonic()

    async def write_register(self, address: int, raw: int) -> None:
        """Ein Holding-Register schreiben (Funktion 6). Kein Wiederholen bei Verbindungsfehler:
        ob der erste Versuch angekommen ist, ist dann unklar."""
        async with self._lock:
            gap = REQUEST_PAUSE - (time.monotonic() - self._last)
            if gap > 0:
                await asyncio.sleep(gap)
            await self._pause_before_connect()
            try:
                pdu = await asyncio.wait_for(
                    self._request(struct.pack(">BHH", 6, address, raw & 0xFFFF)), self.timeout
                )
            except BrunnerModbusError:
                raise
            except BaseException:
                await self.close()
                raise
            finally:
                self._last = time.monotonic()
        if pdu[:5] != struct.pack(">BHH", 6, address, raw & 0xFFFF):
            raise ConnectionError("unerwartete Antwort auf Schreibbefehl")

    async def _request(self, req: bytes) -> bytes:
        """Eine Anfrage (PDU) senden, Antwort-PDU zurueck; Modbus-Exception als Fehler."""
        if self._w is None:
            self._r, self._w = await asyncio.open_connection(self.host, self.port)
        assert self._r is not None
        self._tid = (self._tid + 1) & 0xFFFF
        self._w.write(struct.pack(">HHHB", self._tid, 0, len(req) + 1, self.unit) + req)
        await self._w.drain()
        tid, _, length, _ = struct.unpack(">HHHB", await self._r.readexactly(7))
        pdu = await self._r.readexactly(length - 1)
        if tid != self._tid:
            raise ConnectionError("falsche Transaktions-ID")
        if pdu[0] & 0x80:
            raise BrunnerModbusError(f"Modbus-Exception {pdu[1]}")
        return pdu

    async def _read(self, fc: int, address: int, count: int) -> list[int]:
        pdu = await self._request(struct.pack(">BHH", fc, address, count))
        if pdu[0] != fc or pdu[1] != 2 * count:
            raise ConnectionError("unerwartete Antwort")
        return list(struct.unpack(f">{count}H", pdu[2 : 2 + 2 * count]))


class BrunnerLocalClient:
    """Liest und schreibt den Energiemanager direkt per Modbus TCP."""

    is_local = True

    def __init__(
        self,
        host: str,
        port: int,
        unit: int = 1,
        offset: int = 0,
        groups: list[str] | None = None,
        skip: dict[str, list[int]] | None = None,
        on_save: Callable[[dict[str, Any]], Awaitable[None] | None] | None = None,
        write: bool = False,
    ) -> None:
        self.host, self.port, self.unit, self.offset = host, port, unit, offset
        self._modbus = _ModbusTcp(host, port, unit)
        self._map = load_register_map()
        self._irs = ir_regs(self._map)
        groups = [g for g in (groups or DEFAULT_GROUPS) if g in self._map]
        self._config: dict[str, Any] = {
            "groups": groups or list(DEFAULT_GROUPS),
            "skip": {g: list(v) for g, v in (skip or {}).items()},
            "write": bool(write),
        }
        # schreibbare Holding-Register laut Registerkarte: reg -> Eintrag
        self._writable: dict[int, dict[str, Any]] = {
            r["reg"]: r
            for grp in self._map.values()
            for r in grp.get("registers", [])
            if r.get("kind") == "HR" and r.get("writable") and r.get("range")
        }
        self._on_save = on_save
        self._state: dict[str, Any] = {
            "started": time.time(), "last_ok": None, "last_error": None, "polls": 0,
            "errors": 0, "block_errors": {}, "poll_dur": None, "poll_requests": 0, "poll_regs": 0,
            "hr_via_ir": False,
        }
        # Holding-Register ueber Input-Register derselben Adresse lesen (BRUNNER beantwortet
        # Funktion 3 nicht); wird beim ersten Schweigen auf eine Holding-Abfrage eingeschaltet
        self._hr_via_ir = False
        # Randausgleich je Leseblock: (Art, Start) -> Register davor lesbar?
        self._pad_ok: dict[tuple[str, int], bool] = {}
        self._known = frozenset(
            (r["kind"], r["reg"]) for grp in self._map.values() for r in grp.get("registers", [])
        )
        self._live: dict[str, dict[str, Any]] = {}
        self._poll_lock = asyncio.Lock()
        self._polled_at = 0.0

    async def health(self) -> dict[str, Any]:
        await self._ensure_polled()
        return dict(self._state) | {"configured": True}

    async def live(self) -> dict[str, Any]:
        await self._ensure_polled()
        return {"time": self._state["last_ok"], "values": self._live}

    async def register_map(self) -> dict[str, Any]:
        return self._map

    async def current_config(self) -> dict[str, Any]:
        return {k: (list(v) if isinstance(v, list) else v) for k, v in self._config.items()}

    async def save_config(self, changes: dict[str, Any]) -> dict[str, Any]:
        if "groups" in changes:
            groups = [g for g in changes["groups"] if g in self._map]
            if not groups:
                raise BrunnerConnectionError("Mindestens ein Gerät auswählen")
            self._config["groups"] = groups
        if "skip" in changes:
            self._config["skip"] = {g: sorted(int(r) for r in v) for g, v in changes["skip"].items()}
        self._polled_at = 0.0  # beim naechsten Abruf neu lesen
        if self._on_save is not None:
            res = self._on_save(await self.current_config())
            if asyncio.iscoroutine(res):
                await res
        return await self.current_config()

    async def write(self, reg: int, value: float) -> None:
        """Wert pruefen, umrechnen und per Funktion 6 schreiben."""
        if not self._config["write"]:
            raise BrunnerWriteError("Schreiben ist in dieser Direktverbindung ausgeschaltet")
        meta = self._writable.get(int(reg))
        if meta is None:
            raise BrunnerWriteError(f"Register {reg} ist nicht zum Schreiben freigegeben")
        lo, hi = meta["range"]
        if not lo <= value <= hi:
            raise BrunnerWriteError(f"Wert {value:g} außerhalb von {lo}…{hi}")
        div = abs(meta.get("div") or 1) or 1
        raw = int(round(value * div))
        if raw < 0 and not meta.get("signed"):
            raise BrunnerWriteError(f"Register {reg} kennt keine negativen Werte")
        try:
            await self._modbus.write_register(int(reg) + self.offset, raw)
        except BrunnerModbusError as err:
            raise BrunnerWriteError(f"Gerät lehnt ab: {err}") from err
        except (OSError, TimeoutError, EOFError, asyncio.IncompleteReadError) as err:
            raise BrunnerConnectionError(f"{self.host}:{self.port}: {err or type(err).__name__}") from err
        self._polled_at = 0.0  # beim naechsten Abruf neu lesen

    async def scan(self, kind: str, start: int, end: int) -> dict[int, int]:
        """Rohwerte start..end direkt vom Geraet (fuer die Erkennung)."""
        try:
            regs = await self._read_regs(kind, start, end - start + 1)
        except BrunnerModbusError:
            raise
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise BrunnerNoAnswer(f"{self.host}:{self.port}: keine Antwort") from err
        except (OSError, EOFError, asyncio.IncompleteReadError) as err:
            raise BrunnerConnectionError(f"{self.host}:{self.port}: {err or type(err).__name__}") from err
        return {start + i: r for i, r in enumerate(regs) if r is not None}

    async def _read_regs(self, kind: str, start: int, count: int) -> list[int | None]:
        """Register start..start+count-1 lesen, mit den Eigenheiten des BRUNNER-Energiemanagers.

        * An der ersten Stelle einer Antwort steht der Wert des letzten abgefragten Registers
          (gemessen an einer Anlage; die Brunner-Anleitung rät, eine Adresse vorher zu beginnen).
          Siehe _read_fixed.
        * Funktion 3 (Holding-Register) beantwortet er nicht: Schweigt das Geraet darauf, werden
          Holding-Register ueber Input-Register derselben Adresse gelesen (wie in der Brunner-
          Anleitung). Adressen, unter denen ein anderes Input-Register liegt, bleiben dann leer.
        """
        fc_kind = kind
        if kind == "HR" and self._hr_via_ir:
            fc_kind = "IR"
        try:
            regs: list[int | None] = list(await self._read_fixed(fc_kind, start, count))
        except (TimeoutError, asyncio.TimeoutError):
            if kind != "HR" or self._hr_via_ir:
                raise
            self._hr_via_ir = True
            self._state["hr_via_ir"] = True
            return await self._read_regs(kind, start, count)
        if fc_kind != kind:
            regs = [None if (start + i) in self._irs else r for i, r in enumerate(regs)]
        return regs

    async def _read_fixed(self, kind: str, start: int, count: int) -> list[int]:
        """Liest so, dass der falsche erste Wert nicht gebraucht wird.

        Bevorzugt: ein Register davor mitlesen und verwerfen. Unbekannte Adressen beantwortet der
        Energiemanager aber nicht (keine Exception, sondern Schweigen); deshalb nur, wenn das
        Register davor in der Registerkarte steht oder sich schon als lesbar gezeigt hat. Sonst:
        den Block normal lesen und das erste Register einzeln nachlesen (bei einem einzelnen
        Register ist das erste zugleich das letzte, der Wert stimmt). Geraete ohne diese Eigenheit
        liefern in beiden Faellen dieselben Werte.
        """
        addr = start + self.offset
        key = (kind, start)
        pad = self._pad_ok.get(key)
        if pad is None:
            pad = (kind, start - 1) in self._known
        if pad and addr >= 1 and count + 1 <= MAX_REGS:
            try:
                regs = (await self._modbus.read(kind, addr - 1, count + 1))[1:]
                self._pad_ok[key] = True
                return regs
            except BrunnerModbusError:
                self._pad_ok[key] = False
            except (TimeoutError, asyncio.TimeoutError):
                self._pad_ok[key] = False  # Register davor unbekannt: kuenftig ohne
        regs = await self._modbus.read(kind, addr, count)
        if count > 1:
            regs = list(regs)
            regs[0] = (await self._modbus.read(kind, addr, 1))[0]
        return regs

    async def test_connection(self) -> None:
        """Prueft, ob das Geraet per Modbus antwortet (eine Modbus-Exception zaehlt als Antwort)."""
        first = next(r for g in self._config["groups"] for r in self._map[g]["registers"])
        try:
            await self.scan(first["kind"], first["reg"], first["reg"])
        except BrunnerModbusError:
            return

    async def close(self) -> None:
        await self._modbus.close()

    # ---------------------------------------------------------------- Abfrage
    def _entries(self) -> list[dict[str, Any]]:
        out = []
        for g in self._config["groups"]:
            skip = set(self._config["skip"].get(g, []))
            out.extend(r | {"group": g} for r in self._map[g]["registers"] if r["reg"] not in skip)
        return out

    async def _ensure_polled(self) -> None:
        async with self._poll_lock:
            if time.monotonic() - self._polled_at < 2:
                return  # health und live desselben Abrufs teilen sich eine Abfrage
            try:
                await self._poll()
            finally:
                self._polled_at = time.monotonic()

    async def _poll(self) -> None:
        ents = self._entries()
        wanted = {(e["kind"], e["reg"]) for e in ents}
        raw: dict[tuple[str, int], int] = {}
        berr: dict[str, str] = {}
        requests = 0
        t0 = time.monotonic()
        conn_error: Exception | None = None
        timeouts = 0  # Zeitueberschreitungen in Folge
        for kind, start, cnt in blocks(sorted(wanted)):
            if conn_error is not None:
                break
            try:
                requests += 1
                regs = await self._read_regs(kind, start, cnt)
                raw.update({(kind, start + i): r for i, r in enumerate(regs) if r is not None})
                timeouts = 0
                continue
            except BrunnerModbusError:
                pass  # Block mit Luecke: einzeln nachlesen
            except (TimeoutError, asyncio.TimeoutError) as err:
                # Der Energiemanager schweigt auf Adressen, die er nicht kennt. Ein einzelner
                # Block darf deshalb nicht die ganze Abfrage abbrechen; erst zwei in Folge.
                timeouts += 1
                berr[f"{kind}{start}"] = "keine Antwort"
                if timeouts >= 2:
                    conn_error = err
                    break
                continue
            except (OSError, EOFError, asyncio.IncompleteReadError) as err:
                conn_error = err
                break
            for reg in range(start, start + cnt):
                if (kind, reg) not in wanted:
                    continue
                try:
                    requests += 1
                    val = (await self._read_regs(kind, reg, 1))[0]
                    if val is not None:
                        raw[(kind, reg)] = val
                except BrunnerModbusError as err:
                    berr[f"{kind}{reg}"] = str(err)
                except (OSError, TimeoutError, EOFError, asyncio.IncompleteReadError) as err:
                    conn_error = err
                    break
        self._state["poll_requests"] = requests
        self._state["poll_regs"] = len(ents)
        if conn_error is not None and not raw:
            self._state["errors"] += 1
            self._state["last_error"] = (
                f"{time.strftime('%H:%M:%S')}: {conn_error or type(conn_error).__name__}"
            )
            return  # letzte Werte bleiben; nach STALE_AFTER gelten sie als veraltet
        live: dict[str, dict[str, Any]] = {}
        for e in ents:
            val, text = decode(raw.get((e["kind"], e["reg"])), e)
            live[live_key(e["kind"], e["reg"], self._irs)] = {
                "group": e["group"], "reg": e["reg"], "kind": e["kind"], "name": e["name"],
                "value": val, "unit": e["unit"], "text": text,
                "writable": self._config["write"] and e["reg"] in self._writable and e["kind"] == "HR",
            }
        # 32-Bit-Summen aus (Low)/(High); Faktor wie beim (Low)-Register
        divs = {(e["kind"], e["reg"]): {"div": e.get("div")} for e in ents}
        for k, e in list(live.items()):
            if not e["name"].endswith("(Low)"):
                continue
            hi_name = e["name"][:-5] + "(High)"
            hi = next((x for x in live.values() if x["name"] == hi_name and x["group"] == e["group"]), None)
            lo_raw = raw.get((e["kind"], e["reg"]))
            hi_raw = raw.get((hi["kind"], hi["reg"])) if hi else None
            if lo_raw is not None and hi_raw is not None:
                live[k + "+"] = {
                    "group": e["group"], "reg": e["reg"], "kind": e["kind"],
                    "name": e["name"][:-6] + " gesamt", "value": decode((hi_raw << 16) | lo_raw, divs.get((e["kind"], e["reg"]), {}))[0],
                    "unit": e["unit"], "text": None, "writable": False,
                }
        self._live = live
        self._state.update(
            last_ok=time.time(), block_errors=berr, polls=self._state["polls"] + 1,
            poll_dur=round(time.monotonic() - t0, 2),
            last_error=None if conn_error is None else self._state["last_error"],
        )
