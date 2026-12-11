"""Fehlerklassen der Integration."""

from __future__ import annotations


class BrunnerError(Exception):
    """Grundklasse."""


class BrunnerConnectionError(BrunnerError):
    """Geraet nicht erreichbar."""


class BrunnerModbusError(BrunnerError):
    """Das Geraet hat mit einer Modbus-Exception geantwortet."""


class BrunnerWriteError(BrunnerError):
    """Schreiben abgelehnt (ausgeschaltet, nicht freigegeben, ausserhalb des Bereichs)."""
