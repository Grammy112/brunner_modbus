# Brunner Modbus

Liest und schreibt BRUNNER-Geräte (Heizzentrale, Kessel, Kaminofen-Steuerung, Hausenergie) direkt per Modbus TCP.

## Installation über HACS

1. Home Assistant › **HACS** (Marketplace) › ⋮ › **Benutzerdefinierte Repositorys**.
2. Repository `https://github.com/Grammy112/brunner_modbus`, Typ **Integration**, hinzufügen.
3. **Brunner Modbus** suchen › **Installieren** › Home Assistant neu starten.
4. Einstellungen › Geräte & Dienste › Integration hinzufügen › **Brunner Modbus**.

Updates erscheinen danach unter Einstellungen › Updates. Ältere Version: HACS › Brunner Modbus › ⋮ › „Andere Version installieren“.
Das passende Dashboard: [Brunner Dashboard](https://github.com/Grammy112/brunner_dashboard).

## Neue Version veröffentlichen

`version` in `custom_components/brunner_modbus/manifest.json` erhöhen, committen, Tag `vX.Y.Z` pushen. Die GitHub-Action erstellt das Release.

# Änderungen

## 1.5.0

- Heizkreis 2 "Sommer ab" liest jetzt Register HR3185 (vorher HR3163). Die Entität behält ID und Zuordnungen.
- Ein/Aus wird nach dem Klartext der Registerkarte ausgewertet.

## 1.4.1

1.4.1: Warnung im HA-Log behoben ("deprecated `via_device` parameter", ab HA 2027.8 ein Fehler).
Die Komponenten-Geraete haengen jetzt per via_device_id am Verbindungsgeraet. Braucht HA 2026.7 oder neuer.

## 1.4.0

Neu: Schreiben auch in der Direktverbindung (Modbus TCP am Gerät).
- Beim Einrichten bzw. unter "Neu konfigurieren > Direkt per Modbus TCP" den Schalter
  "Schreiben erlauben" einschalten (Standard: aus).
- Dann werden Heizkreis ein/aus, wärmer/kälter, Sommer ab, Taster Zirkulation und
  Sperrkontakt PV zu Schaltern bzw. Zahlen, wie über den Server mit BR_WRITE=1.
- Geschrieben wird nur auf Holding-Register, die das Brunner-Dokument freigibt, nur innerhalb
  ihres Bereichs (Modbus-Funktion 6). Danach liest die Integration den Wert neu ein.
- Am echten Gerät erst nach einem Test einschalten (z. B. mit dem Brunner Simulator).

Verbindungsart (seit 1.3.0), beim Einrichten und unter "Neu konfigurieren":
- Über den Brunner Modbus Server (HTTP, Port meist 8122).
- Direkt per Modbus TCP am Gerät (z. B. 192.168.1.50 / Port 502 oder 1502).

Installation (HACS / Marketplace):
1. ⋮ > Benutzerdefinierte Repositorys > URL dieses Repositorys, Typ Integration.
2. Brunner Modbus installieren und Home Assistant neu starten.
3. Einstellungen > Geräte & Dienste > Integration hinzufügen > Brunner Modbus.

Direktverbindung: Adresse und Modbus-Port des Geräts, Unit-ID (meist 1), Offset (0, bei
verschobenen Werten -1), verbaute Komponenten, Schreiben erlauben. Geräte und Register später
unter Konfigurieren.
Viele Geräte erlauben nur eine Modbus-Verbindung: daneben keinen Server auf das Gerät loslassen.
Entitäts-IDs bleiben beim Umstellen der Verbindungsart gleich.
