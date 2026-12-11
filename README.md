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

## 1.7.5

- Geräteerkennung am BRUNNER-Energiemanager: Schweigt das Gerät auf die Register eines Moduls, das nicht verbaut ist, gilt dieses Modul als „keine Antwort“, statt die ganze Erkennung mit „keine Verbindung“ abzubrechen. Die übrigen Register des Moduls werden dann übersprungen. Nur wenn kein einziges Modul antwortet, ist es ein Verbindungsfehler.
- Die Erkennung liest in denselben Blöcken wie der Betrieb.
- Hinweis: Der Energiemanager erlaubt nur eine Verbindung. Für die Erkennung eine schon eingerichtete Brunner-Integration vorher deaktivieren. Die Erkennung dauert dort 2–3 Minuten.

## 1.7.4

- Register 2956 heißt jetzt „Solar Kollektor außen (2)“ (bisher derselbe Name wie 2950).
- Liest das Gerät Holding-Register über Input-Register (BRUNNER-Energiemanager), wird „Heizkreis 2 Sommer ab“ (3185) nicht mehr als leeres Eingabefeld angelegt, sondern deaktiviert: Unter derselben Adresse liegt „Wärmeerzeuger 1 gestern“, der Wert ist so nicht lesbar.

## 1.7.3

- Wärmemengen der Heizzentrale nach dem Brunner-Display korrigiert (Heizkreis 1, 2, Warmwasser, Solar, PV, Kachelofenkreis, Wärmeerzeuger 1):
  - „aktuelles Jahr“ (32 Bit) ist in 0,1 kWh gezählt, nicht in kWh (z. B. 103.489 → 10.348,9 kWh).
  - „letzte 6 Monate“ ist in 2-kWh-Schritten gezählt; bisher wurde durch 2 geteilt statt mal 2 gerechnet (z. B. 765,5 → 3.062 kWh).
- Hinweis: Das Brunner-Display rechnet bei 5 Tagen, 4 Wochen, 6 Monaten und dem Jahr den heutigen Tag dazu, die Modbus-Register nicht.
- Nach dem Update kann bei „aktuelles Jahr gesamt“ in den Statistiken einmalig ein Sprung nach unten erscheinen.

## 1.7.2

- Behoben: Ab dem PV-Block blieben bei einer echten Anlage alle Werte leer (PV, Wärmepumpe, BSH, BPH, EOS). Der Energiemanager beantwortet Abfragen nicht, die an einer Adresse beginnen oder enden, die er nicht kennt; der Randausgleich aus 1.7.0 hat genau solche Adressen mitgelesen.
- Der falsche erste Wert einer Antwort wird jetzt so ausgeglichen: Liegt direkt davor ein bekanntes Register, wird es mitgelesen und verworfen; sonst wird das erste Register einzeln nachgelesen. Über das Blockende hinaus wird nicht mehr gelesen.
- Ein einzelner Block ohne Antwort bricht die Abfrage nicht mehr ab; erst zwei in Folge gelten als Verbindungsfehler.
- Weiterer Platzhalter: 1310,8 °C (0x3334).

## 1.7.1

- Bestätigt an einer echten Anlage: Ohne den Randausgleich aus 1.7.0 steht im ersten Register jedes Blocks der Wert des letzten Registers (z. B. „Pellets heute“ = „Pellets akt. Jahr“, „EOS Brennraum“ = Batteriespannung). Ab 1.7.0 stimmen diese Werte.
- Weitere Platzhalter des BRUNNER-Energiemanagers für „Fühler nicht angeschlossen“: 1000,0 °C (0x2710) und -1310,8 °C (0xCCCC) bei Heizzentrale und BPH, 120,0 °C (0x04B0) und 1350,0 °C (0x34BC) bei der EOS. Ein echter Messwert von genau 120,0 °C erscheint dadurch kurz als „nicht verfügbar“. Solche Temperaturen sind jetzt „nicht verfügbar“ statt eines unsinnigen Werts.
- Pelletverbrauch „letzte 4 Wochen“ und „letzte 6 Monate“ jetzt in kg statt in t (das Gerät liefert kg), damit als Gewicht mit Symbol und Statistik. „Pellets akt. Jahr“ (High/Low/gesamt) hat jetzt die Einheit kg. Hat HA für diese Sensoren schon Statistiken in t, meldet es die Einheitenänderung unter Entwicklerwerkzeuge › Statistiken; dort „Einheit aktualisieren“ wählen.

## 1.7.0

Angepasst an das Verhalten eines echten BRUNNER-Energiemanagers (Port 1502, Unit-ID 1):

- **Erster und letzter Wert einer Abfrage:** Der Energiemanager liefert sie falsch (siehe Brunner-Anleitung „Einbindung des Energiemanagers in Smart-Home-Systeme“). Jede Abfrage beginnt jetzt ein Register früher und endet eins später; diese Randwerte werden verworfen. Geräte, die die Nachbarregister nicht kennen, werden wie bisher gelesen. Der Register-Offset bleibt dafür auf 0.
- **Kein Fühler:** 400,0 °C (0x0FA0) bedeutet „Fühler nicht angeschlossen“. Solche Temperaturen sind jetzt „nicht verfügbar“ und zählen bei der automatischen Erkennung nicht als plausibel.
- **Holding-Register:** Der Energiemanager beantwortet Funktion 3 nicht. Schweigt das Gerät darauf, werden Holding-Register über die Input-Register derselben Adresse gelesen (wie in der Brunner-Anleitung). Schreiben bleibt unverändert. Unter Diagnose zeigt `hr_via_ir`, ob das aktiv ist.
- **Langsame Antworten, nur eine Verbindung:** Wartezeit je Anfrage 8 s statt 5 s; nach einer Zeitüberschreitung wird nicht sofort erneut gefragt, und vor einer neuen Verbindung wartet die Integration 5 s, bis der Energiemanager die alte freigegeben hat.
- Wichtig: Der Energiemanager bedient nur **eine** Modbus-Verbindung. Daneben darf kein anderes Programm (z. B. ein `modbus:`-Abschnitt in der configuration.yaml) dieselbe Adresse abfragen.

## 1.6.2

- Einrichtungsformular: Unit-ID als Zahlenfeld statt Schieberegler (Standard 1). Hilfetexte ohne Beispieladresse und Port aus der Entwicklung; der Modbus-Port ist meist 502.

## 1.6.1

- Neues Register der Heizzentrale: IR 2950 „Solar Kollektor außen“ (°C) laut Brunner-Registertabelle. Es liegt im ohnehin gelesenen Block 2941–2955, die Abfrage dauert dadurch nicht länger. Ohne Kollektorfühler liefert das Gerät 0 °C; dann lässt sich das Register unter Konfigurieren › Register je Gerät abwählen.

## 1.6.0

- Nur noch Direktverbindung per Modbus TCP. Der Weg über den Brunner Modbus Server (HTTP mit Passwort) ist entfallen, damit auch das Passwortfeld, die Auswahl der Verbindungsart und das erneute Anmelden.
- Einrichten und „Neu konfigurieren“ öffnen direkt die Modbus-Einstellungen: Adresse, Port, Unit-ID, Offset, verbaute Komponenten, Schreiben erlauben, automatische Erkennung.
- Ein noch vorhandener Eintrag aus dem Servermodus startet nicht mehr und meldet das. Unter ⋮ › Neu konfigurieren die Adresse des Energiemanagers eintragen; Entitäten und IDs bleiben erhalten.
- Das Verbindungsgerät heißt jetzt „Brunner Modbus“ statt „Brunner Modbus Server“.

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
  Sperrkontakt PV zu Schaltern bzw. Zahlen.
- Geschrieben wird nur auf Holding-Register, die das Brunner-Dokument freigibt, nur innerhalb
  ihres Bereichs (Modbus-Funktion 6). Danach liest die Integration den Wert neu ein.
- Am echten Gerät erst nach einem Test einschalten (z. B. mit dem Brunner Simulator).


Installation (HACS / Marketplace):
1. ⋮ > Benutzerdefinierte Repositorys > URL dieses Repositorys, Typ Integration.
2. Brunner Modbus installieren und Home Assistant neu starten.
3. Einstellungen > Geräte & Dienste > Integration hinzufügen > Brunner Modbus.

Direktverbindung: Adresse und Modbus-Port des Geräts, Unit-ID (meist 1), Offset (0, bei
verschobenen Werten -1), verbaute Komponenten, Schreiben erlauben. Geräte und Register später
unter Konfigurieren.
Viele Geräte erlauben nur eine Modbus-Verbindung: daneben kein anderes Programm das Gerät abfragen lassen.
