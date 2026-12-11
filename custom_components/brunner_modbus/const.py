"""Konstanten der Integration Brunner Modbus."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "brunner_modbus"
MANUFACTURER: Final = "BRUNNER"

# Verbindungsart. Seit 1.6.0 nur noch direkt per Modbus TCP am Geraet; der Weg ueber den
# Brunner Modbus Server (HTTP, "server") ist entfallen.
CONF_MODE: Final = "mode"
MODE_DIRECT: Final = "direct"
CONF_UNIT: Final = "unit"
CONF_OFFSET: Final = "offset"
# Direktverbindung: Schreiben auf freigegebene Holding-Register erlauben (Modbus-Funktion 6)
CONF_WRITE: Final = "write"

# Vorschlaege im Einrichtungsdialog
DEFAULT_DIRECT_PORT: Final = 502  # Modbus TCP am Energiemanager
DEFAULT_UNIT: Final = 1

# Direktverbindung: gewaehlte Geraete und abgeschaltete Register (in den Optionen des Eintrags)
OPT_DIRECT_GROUPS: Final = "direct_groups"
OPT_DIRECT_SKIP: Final = "direct_skip"
DEFAULT_SCAN_INTERVAL: Final = 30  # Sekunden
MIN_SCAN_INTERVAL: Final = 10
MAX_SCAN_INTERVAL: Final = 3600

CONF_SCAN_INTERVAL: Final = "scan_interval"

# Werte gelten als veraltet, wenn die letzte erfolgreiche Geraeteabfrage
# laenger als so viele Sekunden zurueckliegt.
STALE_AFTER: Final = 300

# Nach einem Schreibbefehl so lange warten, bis nachgelesen wird.
REFRESH_DELAY_AFTER_WRITE: Final = 2.5

# Klartexte der Registerkarte, aus denen Binaersensoren werden
ON_OFF_VALUES: Final = frozenset({"Aus", "Ein"})
DOOR_VALUES: Final = frozenset({"Tür offen", "Tür geschlossen"})
DOOR_OPEN: Final = "Tür offen"

# nach Aenderung von Geraeten/Registern: so lange warten, bis neu abgefragt wurde
REFRESH_AFTER_CONFIG: Final = 8
