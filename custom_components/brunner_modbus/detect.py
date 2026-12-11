"""Automatische Erkennung der verbauten Komponenten.

Die Register jeder Gruppe der Registerkarte werden ueber die Modbus-Verbindung direkt vom
Energiemanager gelesen. Eine Gruppe gilt als verbaut, wenn das Geraet ihre
Register beantwortet und die Werte plausibel aussehen:

  * Temperatur (°C) zwischen -40 und 150 °C und kein Platzhalter (0, 0x7FFF, 0x8000, 0xFFFF und BRUNNER-Platzhalter)
  * Statuswert, der in der Werteliste des Registers steht (0 zaehlt nicht)
  * Batteriespannung (V) zwischen 2 und 4 V (EOS)
  * Leistung/Zaehler/Druck/Gewicht ungleich 0 und kein Platzhalter

Bereiche werden in Bloecken gelesen (wie im Betrieb); lehnt das Geraet einen Block ab, wird
registerweise nachgelesen. Schweigt es auf einen Block (der BRUNNER-Energiemanager antwortet auf
Geraete, die er nicht hat, gar nicht), gilt die ganze Gruppe als nicht verbaut; erst wenn keine
einzige Gruppe antwortet, ist es ein Verbindungsfehler. Registerweise nachgelesen wird, damit auch einzelne fehlende Register gefunden werden. Die Grenzwerte sind ohne
echtes Geraet geschaetzt und werden mit dem Energiemanager nachgeschaerft.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .errors import BrunnerConnectionError, BrunnerModbusError, BrunnerNoAnswer
from .local import BrunnerLocalClient, blocks

MAX_BLOCK = 125
# 0x0FA0, 0x2710, 0xCCCC, 0x04B0, 0x34BC: BRUNNER fuer "Fuehler nicht angeschlossen"
PLACEHOLDERS = {0x7FFF, 0x8000, 0xFFFF, 0x0FA0, 0x2710, 0xCCCC, 0x3334, 0x04B0, 0x34BC}
TEMP_RANGE = (-40.0, 150.0)
BATTERY_RANGE = (2.0, 4.0)
# Ab dieser Punktzahl gilt eine Gruppe als verbaut
MIN_SCORE = 2.0
# Hoechstens so viele Register duerfen schweigen
MAX_SILENT_SHARE = 0.5


@dataclass
class GroupResult:
    """Ergebnis einer Gruppe."""

    group: str
    title: str
    total: int = 0
    answered: int = 0
    temps_ok: int = 0
    temps: int = 0
    enums_ok: int = 0
    battery_ok: bool = False
    nonzero: int = 0
    silent: list[int] = field(default_factory=list)

    @property
    def score(self) -> float:
        return self.temps_ok + 0.5 * self.enums_ok + 2.0 * self.battery_ok + 0.5 * self.nonzero

    @property
    def found(self) -> bool:
        if not self.total or self.answered == 0:
            return False
        if len(self.silent) > self.total * MAX_SILENT_SHARE:
            return False
        return self.score >= MIN_SCORE

    def reason(self) -> str:
        """Kurze Begruendung fuer den Dialog."""
        if self.answered == 0:
            return "keine Antwort"
        parts: list[str] = []
        if self.temps:
            parts.append(f"{self.temps_ok}/{self.temps} Temperaturen plausibel")
        if self.battery_ok:
            parts.append("Batterie 2–4 V")
        if self.enums_ok:
            parts.append(f"{self.enums_ok} gültige Statuswerte")
        if self.nonzero:
            parts.append(f"{self.nonzero} Werte ≠ 0")
        if self.silent:
            parts.append(f"{len(self.silent)} Register ohne Antwort")
        return ", ".join(parts) or "nur Nullen/Platzhalter"


def _value(reg: dict[str, Any], raw: int) -> float:
    if reg.get("signed") and raw >= 0x8000:
        raw -= 0x10000
    return raw / (reg.get("div") or 1)


def _blocks(regs: list[int]) -> list[tuple[int, int]]:
    """Fasst Register zu Lesebloecken von hoechstens MAX_BLOCK zusammen."""
    out: list[tuple[int, int]] = []
    for r in sorted(set(regs)):
        if out and r - out[-1][0] < MAX_BLOCK:
            out[-1] = (out[-1][0], r)
        else:
            out.append((r, r))
    return out


async def _read(client: BrunnerLocalClient, kind: str, regs: list[int]) -> dict[int, int | None]:
    """Liest Register; None = Geraet lehnt das Register ab.

    BrunnerNoAnswer (Schweigen) wird weitergereicht: die Gruppe gilt dann als nicht verbaut.
    """
    values: dict[int, int | None] = {}
    for _kind, start, cnt in blocks(sorted((kind, r) for r in set(regs))):
        end = start + cnt - 1
        try:
            block = await client.scan(kind, start, end)
        except BrunnerModbusError:
            block = None
        if block is not None:
            values.update({r: block.get(r) for r in regs if start <= r <= end})
            continue
        for r in (r for r in regs if start <= r <= end):
            try:
                values[r] = (await client.scan(kind, r, r)).get(r)
            except BrunnerModbusError:
                values[r] = None
    return values


def evaluate(group: str, info: dict[str, Any], values: dict[tuple[str, int], int | None]) -> GroupResult:
    """Bewertet die gelesenen Rohwerte einer Gruppe."""
    res = GroupResult(group=group, title=info.get("title", group))
    for reg in info.get("registers", []):
        res.total += 1
        raw = values.get((reg["kind"], reg["reg"]))
        if raw is None:
            res.silent.append(reg["reg"])
            continue
        res.answered += 1
        unit = reg.get("unit") or ""
        if unit == "°C":
            res.temps += 1
            if raw not in PLACEHOLDERS and raw != 0:
                v = _value(reg, raw)
                if TEMP_RANGE[0] <= v <= TEMP_RANGE[1]:
                    res.temps_ok += 1
        elif reg.get("values"):
            if raw != 0 and str(raw) in {str(k) for k in reg["values"]}:
                res.enums_ok += 1
        elif unit == "V":
            if BATTERY_RANGE[0] <= _value(reg, raw) <= BATTERY_RANGE[1]:
                res.battery_ok = True
        elif raw != 0 and raw not in PLACEHOLDERS:
            res.nonzero += 1
    return res


async def detect(
    client: BrunnerLocalClient,
    register_map: dict[str, Any],
    progress: Callable[[float], Awaitable[None] | None] | None = None,
) -> dict[str, GroupResult]:
    """Prueft alle Gruppen der Registerkarte; liefert {gruppe: GroupResult}."""
    results: dict[str, GroupResult] = {}
    groups = list(register_map.items())
    no_answer: BrunnerNoAnswer | None = None
    for n, (group, info) in enumerate(groups):
        values: dict[tuple[str, int], int | None] = {}
        try:
            for kind in ("IR", "HR"):
                regs = [r["reg"] for r in info.get("registers", []) if r["kind"] == kind]
                if regs:
                    values.update({(kind, r): v for r, v in (await _read(client, kind, regs)).items()})
        except BrunnerNoAnswer as err:
            # Schweigen: dieses Geraet gibt es nicht; restliche Bloecke der Gruppe ueberspringen
            no_answer = err
            values = {}
        results[group] = evaluate(group, info, values)
        if progress is not None:
            ret = progress((n + 1) / len(groups))
            if ret is not None:
                await ret
    if no_answer is not None and not any(r.answered for r in results.values()):
        raise BrunnerConnectionError(str(no_answer)) from no_answer
    return results
