"""Konstanten der Integration Brunner Modbus."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "brunner_modbus"
MANUFACTURER: Final = "BRUNNER"

# Verbindungsart: ueber den Brunner Modbus Server (HTTP) oder direkt per Modbus TCP am Geraet
CONF_MODE: Final = "mode"
MODE_SERVER: Final = "server"
MODE_DIRECT: Final = "direct"
CONF_UNIT: Final = "unit"
CONF_OFFSET: Final = "offset"
# Direktverbindung: Schreiben auf freigegebene Holding-Register erlauben (Modbus-Funktion 6)
CONF_WRITE: Final = "write"

# Vorschlaege im Einrichtungsdialog
DEFAULT_PORT: Final = 8122  # Brunner Modbus Server
DEFAULT_DIRECT_PORT: Final = 502  # Modbus TCP am Energiemanager
DEFAULT_UNIT: Final = 1

# Direktverbindung: gewaehlte Geraete und abgeschaltete Register (in den Optionen des Eintrags)
OPT_DIRECT_GROUPS: Final = "direct_groups"
OPT_DIRECT_SKIP: Final = "direct_skip"
DEFAULT_SCAN_INTERVAL: Final = 30  # Sekunden; Standard-Abfrageintervall des Servers
MIN_SCAN_INTERVAL: Final = 10
MAX_SCAN_INTERVAL: Final = 3600

CONF_SCAN_INTERVAL: Final = "scan_interval"

# Werte gelten als veraltet, wenn die letzte erfolgreiche Geraeteabfrage des Servers
# laenger als so viele Sekunden zurueckliegt (Server erreicht den Energiemanager nicht).
STALE_AFTER: Final = 300

# Nach einem Schreibbefehl fragt der Server sofort neu ab; so lange warten wir mit dem Nachlesen.
REFRESH_DELAY_AFTER_WRITE: Final = 2.5

# Klartexte des Servers (brunnermap.py), aus denen Binaersensoren werden
ON_OFF_VALUES: Final = frozenset({"Aus", "Ein"})
DOOR_VALUES: Final = frozenset({"Tür offen", "Tür geschlossen"})
DOOR_OPEN: Final = "Tür offen"

# nach Aenderung von Geraeten/Registern im Server: so lange warten, bis er neu abgefragt hat
REFRESH_AFTER_CONFIG: Final = 8
