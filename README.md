# BeastDeck

Ein selbstgebautes Steuer- und Monitoring-Tool für die externe Wasserkühlung
(Tongfang GY6, Modell LCT22002) an meinem Erazer Beast 16 X1 Ultimate.

Die Idee dahinter: Pumpe, Lüfter und RGB selbst in der Hand haben, ohne aufs
Control Center angewiesen zu sein – mit einer schlanken PySide6-Oberfläche,
Live-Werten im Tray und der Option, alles an Home Assistant zu hängen.

Stand jetzt ist es ein lauffähiges Grundgerüst. Es startet, zeigt ein Fenster
mit Tray-Icon, pollt regelmäßig die Telemetrie und lässt sich auch komplett
ohne Hardware im Simulationsmodus ausprobieren. Die BLE-Steuerung steht; der
lesende Zugriff auf den Embedded Controller ist vorbereitet, aber noch nicht
verdrahtet.

## Schnellstart

Voraussetzung: Python 3.11 oder neuer (wegen `tomllib`).

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install -r requirements.txt

# UI sofort ohne Kühler testen:
python -m beastdeck --simulate
```

Für den echten Betrieb mit angeschlossenem Kühler:

```bash
copy config.example.toml config.toml   # Windows  (cp unter Linux)
# config.toml anpassen: BLE-Name oder -Adresse, optional MQTT für Home Assistant
python -m beastdeck
```

## Was schon läuft

- PySide6-Fenster mit System-Tray, schließt sich in den Tray statt zu beenden
- BLE-Steuerung über Nordic UART: Pumpe (7/8/11/12 V), Lüfter (25/50/75/90 %), RGB
- Live-Telemetrie im Poll-Takt
- GPU-Temperatur über NVML (pynvml) – läuft ohne Admin-Rechte und ohne Zusatz-DLL
- Home-Assistant-Anbindung per MQTT-Discovery: die Sensoren tauchen in HA von selbst auf
- Simulationsmodus, um die Oberfläche ohne Kühler zu testen
- Verbindungs-Handshake wie im offiziellen Tool: nach dem Connect wird `"sw"`
  gesendet und auf den Firmware-String gewartet. Ohne diesen Schritt trennt
  der Kühler die Verbindung nach ~30 Sekunden (Watchdog).
- Der Kühler sendet Meter-State-Pushes (`FE 31 …`) – das ist der
  Durchfluss-Status (2 = OK, alles andere = Warnung, z.B. Luft im Kreislauf
  oder Wasserstand niedrig). BeastDeck dekodiert sie, zeigt Warnungen in der
  Statuszeile und publiziert den Status nach HA. Wassertemperatur gibt das
  Protokoll dagegen nicht her.
- Auto-Reconnect mit Backoff, wenn die BLE-Verbindung unerwartet wegfällt.
  Beim gewollten Trennen wird `FE 38` (Line-off) gesendet, wie im Original.
- Telemetrie-Polling läuft in einem Worker-Thread (WMI kann blockieren), die
  UI bleibt flüssig. BLE-Verbindungsabrisse werden erkannt, die Regler in der
  UI spiegeln den echten Kühlerzustand.

## Tests

```bash
pip install pytest
python -m pytest
```

Abgedeckt: BLE-Befehlsrahmen, Pumpen-Enum (Wire-Byte vs. Volt), Config-Laden
(inkl. Tippfehler und kaputter TOML) und die WMI-Konvertierungen.

## EC-Zugriff (CPU-Temp, Laptop-Lüfter)

Der Embedded Controller des Laptops wird über die **ACPI-WMI-Schnittstelle**
des Uniwill-BIOS gelesen (GUID `ABBC0F6F-…`, Method-ID 4) – derselbe Weg, den
das Control Center und die TUXEDO-Treiber nutzen. **Kein Ring0-Treiber nötig**,
der ursprünglich geplante WinRing0-Weg ist damit vom Tisch. Der Reader ist
strikt lesend, validiert sich beim Start selbst (Plausibilitätscheck der
CPU-Temp) und fällt sonst auf die einfache Windows-Telemetrie zurück.

Gelesen werden: CPU-Temperatur (EC `0x043E`) und Laptop-Lüfter-Duty
(EC `0x1804`, 0–200 → %). Drehzahl (RPM) gibt der EC nicht her – es gibt
schlicht kein Register dafür. `python tools/ec_probe.py` zeigt, was die
Schnittstelle auf dem konkreten Gerät liefert.

## Home Assistant

In der `config.toml` unter `[homeassistant]` einfach `enabled = true` setzen und
die Broker-Daten eintragen. Beim Start legt BeastDeck über MQTT-Discovery
automatisch Sensoren für CPU-, GPU- und Wassertemperatur, Akku, Pack-Spannung,
Pumpe und Lüfter an. Die Steuerung aus HA heraus (Schalter und Number-Entities)
ist der nächste Schritt, aktuell sind es nur Sensoren.

## Gut zu wissen

**Admin-Rechte:** Der EC-Zugriff läuft über ACPI-WMI statt über einen
Ring0-Treiber. Je nach Windows-Konfiguration kann das Ausführen der
WMI-Methode trotzdem erhöhte Rechte brauchen – falls die EC-Werte `n/a`
bleiben, einmal als Administrator starten und `python tools/ec_probe.py`
prüfen. Ohne EC läuft alles andere weiter. Die GPU-Temp über NVML braucht
weder Admin noch eine Zusatz-DLL.

**Nur ein BLE-Host gleichzeitig:** Nicht parallel zum Erazer/XMG Control Center
verbinden – die beiden streiten sich sonst um die eine BLE-Verbindung.

**EC schreiben kommt bewusst später:** Die echte 80-%-Ladegrenze ist ein
zurückgestellter Meilenstein. Erst messen (vor allem die Pack-Spannung), und
erst wenn die Register über die offenen TUXEDO-Treiber verifiziert sind, wird
geschrieben. Falsche EC-Schreibzugriffe können Nebenwirkungen haben.

## Roadmap

- [x] Lauffähiges Skelett: UI, Tray, GPU-Temp, MQTT, Simulation
- [x] BLE-Steuerung für Pumpe, Lüfter und RGB aus dem Protokoll verdrahtet
- [x] Verbindungs-Handshake, Meter-State (Durchfluss), Auto-Reconnect
- [x] EC lesen über ACPI-WMI (statt Ring0): CPU-Temp, Lüfter-Duty
- [ ] Temp→Lüfter/Pumpe-Kurve, träge geregelt mit Hysterese, idealerweise auf Wassertemp
- [ ] HA-Steuerung (Schalter/Number) statt nur Sensoren
- [ ] Ladegrenze über das EC-Charge-Threshold-Register, abgesichert über Pack-Spannung
- [ ] Anbindung der Auto-Wake-Hardware (eigenes Elektronik-Thema)

## Credits

BeastDeck steht auf den Schultern anderer:

- **[tomups/watercooler-manager](https://github.com/tomups/watercooler-manager)**
  (GPL-3.0) – von hier stammt das BLE-Protokoll des Kühlers: Nordic UART, der
  Aufbau der Befehlsrahmen und die Codes für die Pumpenspannung.
- **[TUXEDO Control Center](https://github.com/tuxedocomputers/tuxedo-control-center)**
  und die tuxedo-drivers – ursprüngliche Quelle der Bluetooth-Kommandos und
  Referenz für die EC-Register der Uniwill/Tongfang-Familie.
- **[Chocapikks Protokoll-Doku](https://gist.github.com/Chocapikk/0baa8e68b87f8ed0873c39504184ebc6)** –
  vollständiges, aus `GCUService.exe` reverse-engineertes BLE-Protokoll
  inklusive Response-Seite. Daher stammen der `"sw"`-Handshake, die
  Meter-State-Dekodierung und das Line-off-Kommando.

## Lizenz

GPL-3.0-or-later.

BeastDeck verwendet Code aus `tomups/watercooler-manager`, der unter der GNU
General Public License v3.0 steht. Als abgeleitetes Werk steht BeastDeck damit
ebenfalls unter GPL-3.0. Kurz gefasst:

- Du darfst BeastDeck nutzen, studieren, ändern und weitergeben.
- Bei einer Weitergabe (auch als fertige `.exe`) muss der vollständige
  Quellcode unter GPL-3.0 verfügbar sein, inklusive der hier enthaltenen
  Dateien und deiner eigenen Änderungen.
