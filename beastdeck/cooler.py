# SPDX-License-Identifier: GPL-3.0-or-later
# BLE-Protokoll abgeleitet aus tomups/watercooler-manager (GPL-3.0),
# ursprünglich aus dem TUXEDO Control Center.
"""BLE-Steuerung des Kühlers (Tongfang GY6 / LCT21001 / LCT22002).

Protokoll aus tomups/watercooler-manager (GPL-3.0) übernommen:
  * Transport: Nordic UART Service (NUS), Write auf CHAR_TX.
  * Rahmen (8 Byte): [0xFE, CMD, enable, p1, p2, 0x00, 0x00, 0xEF]
  * Befehle: RESET=0x19, FAN=0x1B, PUMP=0x1C, RGB=0x1E
  * Pumpenspannung als Enum-Byte (siehe models.PumpVoltage).

Liefert:
  * CoolerController     – abstraktes Interface
  * SimulatedCooler      – Dummy ohne Hardware (--simulate)
  * BleakCoolerController – echtes BLE über bleak (eigener asyncio-Thread)
"""
from __future__ import annotations

import asyncio
import logging
import threading
from abc import ABC, abstractmethod
from concurrent.futures import Future
from typing import Optional, Tuple

from .models import CoolerState, PumpVoltage, PUMP_DEFAULT_DUTY

log = logging.getLogger(__name__)

# --- Nordic UART Service ---------------------------------------------------- #
NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # Schreiben (Befehle)
NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # Notify (evtl. Telemetrie?)

# --- Befehls-Opcodes -------------------------------------------------------- #
# Quelle: Protokoll-Doku aus GCUService.exe (reverse-engineered, s. Gist von
# Chocapikk) + tomups/watercooler-manager.
CMD_RESET = 0x19        # System Mode: Sleep (enable=0,p1=1) / Priming (p1=4)
CMD_FAN = 0x1B
CMD_PUMP = 0x1C
CMD_RGB = 0x1E          # Head LED (Tank)
CMD_FAN_RGB = 0x33      # Fan LED (Lüfter-Strip; LCT22002)
CMD_QUERY_METER = 0x32  # Meter-State aktiv abfragen (Antwort: FE 32 xx SS ... EF)
CMD_SEND_TELEMETRY = 0x30  # Firmware-Befehl: 25-Byte-Telemetrie-Notification.
                        # Das offizielle Tool sendet ihn NIE – Inhalt undekodiert.
                        # Experimenteller Probe-Weg, um evtl. mehr Daten zu finden.
CMD_LINE_OFF = 0x38     # Sauberes "Line-off" beim Trennen (das schickt das
                        # offizielle Tool beim Disconnect – NICHT das Sleep!)

HEADER = 0xFE
TRAILER = 0xEF

# Handshake: ASCII "sw" (OHNE 0xFE-Rahmen) an TX -> Gerät antwortet mit dem
# Firmware-String auf RX. Das offizielle Tool wertet die Verbindung erst nach
# dieser Antwort als hergestellt; ohne Handshake trennt das Gerät nach ~30 s
# (Watchdog).
HANDSHAKE = b"sw"

# Meter-State (Durchfluss): 2 = OK, alles andere = Warnung (zählt laut
# Original-Host nur als Fehler, wenn die Pumpe gerade läuft).
METER_FLOW_OK = 2

# Gerätenamen, nach denen gescannt wird.
DEVICE_NAMES = ("LCT21001", "LCT22002")


def _frame(cmd: int, enable: int, p1: int = 0, p2: int = 0, p3: int = 0, p4: int = 0) -> bytearray:
    return bytearray([HEADER, cmd, enable, p1, p2, p3, p4, TRAILER])


def decode_notify(data: bytes) -> Tuple[Optional[str], object]:
    """RX-Notification dekodieren (reine Funktion, testbar).

    Rückgabe:
      ("fw", str)    – Firmware-String (Antwort auf den "sw"-Handshake)
      ("meter", int) – Meter-State aus FE-31- (Push) oder FE-32-Frames (Antwort)
      (None, None)   – unbekannt/unvollständig
    """
    if not data:
        return (None, None)
    if data[0] != HEADER:
        # Alles ohne 0xFE-Header ist laut Protokoll der Firmware-String (UTF-8).
        try:
            return ("fw", data.decode("utf-8").strip())
        except UnicodeDecodeError:
            return (None, None)
    if len(data) >= 4 and data[1] in (0x31, 0x32):
        return ("meter", int(data[3]))
    return (None, None)


# --------------------------------------------------------------------------- #
# Interface
# --------------------------------------------------------------------------- #
class CoolerController(ABC):
    def __init__(self) -> None:
        self.state = CoolerState()

    @abstractmethod
    def connect(self) -> Future: ...
    @abstractmethod
    def disconnect(self) -> Future: ...
    @abstractmethod
    def set_pump(self, voltage: PumpVoltage, duty: int = PUMP_DEFAULT_DUTY) -> Future: ...
    @abstractmethod
    def set_fan(self, percent: int) -> Future: ...
    @abstractmethod
    def set_rgb(self, on: bool, color: Tuple[int, int, int] = (255, 255, 255), state: int = 0) -> Future: ...
    @abstractmethod
    def set_fan_led(self, on: bool, color: Tuple[int, int, int] = (255, 255, 255), state: int = 0) -> Future: ...
    @abstractmethod
    def prime(self) -> Future: ...

    def query_telemetry(self) -> Future:
        """Experimentelle Roh-Abfrage des Kühlers. Standard: nichts (Simulator)."""
        return _done_future(False)

    def close(self) -> None:
        """Aufräumen beim Programmende."""


def _done_future(result=None) -> Future:
    f: Future = Future()
    f.set_result(result)
    return f


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #
class SimulatedCooler(CoolerController):
    def connect(self) -> Future:
        self.state.connected = True
        self.state.pump_voltage = PumpVoltage.V7
        self.state.fan_percent = 25
        self.state.fw_version = "CoolingSystem FW V0.00.00 (sim)"
        self.state.meter_state = METER_FLOW_OK
        self.state.water_flow_ok = True
        log.info("[sim] verbunden – Pumpe läuft an (7V/25%)")
        return _done_future(True)

    def disconnect(self) -> Future:
        self.state.connected = False
        log.info("[sim] getrennt")
        return _done_future(True)

    def set_pump(self, voltage: PumpVoltage, duty: int = PUMP_DEFAULT_DUTY) -> Future:
        self.state.pump_voltage = voltage
        log.info("[sim] Pumpe -> %sV (duty %s%%)", voltage.volts, duty)
        return _done_future(True)

    def set_fan(self, percent: int) -> Future:
        self.state.fan_percent = percent
        log.info("[sim] Lüfter -> %s%%", percent)
        return _done_future(True)

    def set_rgb(self, on: bool, color=(255, 255, 255), state: int = 0) -> Future:
        self.state.rgb_on = on
        log.info("[sim] RGB Tank -> %s", "an" if on else "aus")
        return _done_future(True)

    def set_fan_led(self, on: bool, color=(255, 255, 255), state: int = 0) -> Future:
        log.info("[sim] RGB Lüfter -> %s", "an" if on else "aus")
        return _done_future(True)

    def prime(self) -> Future:
        # Simulation: Ablauf nur protokollieren (ohne echte 68 s Wartezeit)
        log.info("[sim] Entlüften/Befüllen – 8 Zyklen, ~68 s (simuliert übersprungen)")
        return _done_future(True)


# --------------------------------------------------------------------------- #
# Echtes BLE über bleak
# --------------------------------------------------------------------------- #
class BleakCoolerController(CoolerController):
    def __init__(self, address: str = "", name_filter: str = "LCT") -> None:
        super().__init__()
        self._address = address
        self._name_filter = name_filter
        self._client = None  # bleak.BleakClient
        self._fw_event: Optional[asyncio.Event] = None
        self._user_disconnect = False   # True = Nutzer hat getrennt -> kein Reconnect
        self._reconnecting = False
        self._verbose_rx = False        # während experimenteller Abfrage: RX roh loggen
        # Serialisiert Verbindungsversuche: Doppelklick auf "Verbinden" (oder
        # Klick während des Auto-Connects) darf keinen zweiten BleakClient
        # anlegen, der den ersten mitten im Aufbau überschreibt.
        self._connect_lock = asyncio.Lock()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="ble-loop", daemon=True)
        self._thread.start()

    # -- Loop-Verwaltung ---------------------------------------------------- #
    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _submit(self, coro) -> Future:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    # -- Öffentliche API ---------------------------------------------------- #
    def connect(self) -> Future:
        return self._submit(self._connect())

    def disconnect(self) -> Future:
        return self._submit(self._disconnect())

    def set_pump(self, voltage: PumpVoltage, duty: int = PUMP_DEFAULT_DUTY) -> Future:
        return self._submit(self._set_pump(voltage, duty))

    def set_fan(self, percent: int) -> Future:
        return self._submit(self._set_fan(percent))

    def set_rgb(self, on: bool, color=(255, 255, 255), state: int = 0) -> Future:
        return self._submit(self._set_rgb(on, color, state))

    def set_fan_led(self, on: bool, color=(255, 255, 255), state: int = 0) -> Future:
        return self._submit(self._set_fan_led(on, color, state))

    def prime(self) -> Future:
        return self._submit(self._prime())

    def query_telemetry(self) -> Future:
        return self._submit(self._query_telemetry())

    def close(self) -> None:
        try:
            self._submit(self._disconnect()).result(timeout=5)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)

    # -- Async-Implementierung ---------------------------------------------- #
    async def _find_address(self) -> Optional[str]:
        from bleak import BleakScanner
        if self._address:
            return self._address
        log.info("Scanne nach Kühler …")
        devices = await BleakScanner.discover(timeout=8.0)
        for d in devices:
            name = d.name or ""
            if any(m.lower() in name.lower() for m in DEVICE_NAMES) or \
               (self._name_filter and self._name_filter.lower() in name.lower()):
                log.info("Gefunden: %s (%s)", name, d.address)
                return d.address
        log.warning("Kein passender Kühler gefunden.")
        return None

    async def _connect(self) -> bool:
        async with self._connect_lock:
            return await self._connect_locked()

    async def _connect_locked(self) -> bool:
        from bleak import BleakClient
        if self._client and self._client.is_connected:
            return True  # schon verbunden – keinen zweiten Client anlegen
        self._user_disconnect = False
        addr = await self._find_address()
        if not addr:
            return False
        self._client = BleakClient(addr, disconnected_callback=self._on_disconnected)
        await self._client.connect(timeout=5.0)
        self.state.connected = self._client.is_connected
        log.info("BLE verbunden: %s", self.state.connected)

        # Notifications aktivieren – hierüber kommen Firmware-String (Handshake)
        # und die Meter-State-Pushes (Durchfluss).
        try:
            await self._client.start_notify(NUS_RX, self._on_notify)
        except Exception as exc:  # noqa: BLE001
            log.debug("Keine Notifications auf RX: %s", exc)

        # Handshake: "sw" senden, auf Firmware-String warten. Ohne diesen
        # Schritt wertet das Gerät die Verbindung nie als hergestellt und
        # trennt nach ~30 s (Watchdog).
        self._fw_event = asyncio.Event()
        try:
            await self._client.write_gatt_char(NUS_TX, bytearray(HANDSHAKE))
            await asyncio.wait_for(self._fw_event.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            log.warning("Keine Antwort auf 'sw'-Handshake – fahre trotzdem fort.")
        except Exception as exc:  # noqa: BLE001
            log.warning("Handshake fehlgeschlagen: %s", exc)

        # Pumpe/Lüfter explizit starten (das offizielle Tool stellt nach dem
        # Handshake ebenfalls sofort den letzten Zustand wieder her).
        await self._set_pump(PumpVoltage.V7, PUMP_DEFAULT_DUTY)
        await self._set_fan(25)
        return self.state.connected

    def _on_disconnected(self, _client) -> None:
        # Wird von bleak gerufen, wenn die Verbindung wegfällt (Reichweite,
        # Kühler aus, …) – sonst bliebe state.connected fälschlich True.
        was_connected = self.state.connected
        self.state.connected = False
        if self._user_disconnect or not was_connected:
            return
        log.warning("BLE-Verbindung verloren – starte Reconnect …")
        self._loop.call_soon_threadsafe(
            lambda: self._loop.create_task(self._reconnect())
        )

    async def _reconnect(self) -> None:
        if self._reconnecting:
            return
        self._reconnecting = True
        try:
            delay = 3.0
            while not self._user_disconnect and not self.state.connected:
                await asyncio.sleep(delay)
                try:
                    if await self._connect():
                        log.info("Reconnect erfolgreich.")
                        return
                except Exception as exc:  # noqa: BLE001
                    log.warning("Reconnect fehlgeschlagen: %s", exc)
                delay = min(delay * 2, 30.0)  # Backoff bis max. 30 s
        finally:
            self._reconnecting = False

    def _on_notify(self, _char, data: bytearray) -> None:
        # Während einer experimentellen Abfrage ALLES roh mitloggen.
        if self._verbose_rx:
            log.info("RX (%d B): %s", len(data), bytes(data).hex(" "))
        kind, value = decode_notify(bytes(data))
        if kind == "fw":
            self.state.fw_version = value
            log.info("Kühler-Firmware: %s", value)
            if self._fw_event is not None:
                self._fw_event.set()
        elif kind == "meter":
            self.state.meter_state = value
            if value == METER_FLOW_OK:
                if self.state.water_flow_ok is not True:
                    log.info("Durchfluss OK (Meter-State %d).", value)
                self.state.water_flow_ok = True
            elif self.state.pump_voltage is not None:
                # Fehler zählt laut Original-Host nur bei laufender Pumpe.
                if self.state.water_flow_ok is not False:
                    log.warning(
                        "Durchfluss-Warnung (Meter-State %d) – Wasserstand "
                        "prüfen, evtl. Luft im Kreislauf.", value,
                    )
                self.state.water_flow_ok = False
        else:
            log.debug("RX unbekannt: %s", bytes(data).hex(" "))

    async def _disconnect(self) -> bool:
        self._user_disconnect = True  # gewolltes Trennen -> kein Reconnect
        if self._client and self._client.is_connected:
            try:
                # Line-off wie das offizielle Tool beim Disconnect.
                # (FE 19 / Sleep ist NUR fürs Entkoppeln gedacht.)
                await self._write(_frame(CMD_LINE_OFF, 0x00))
            except Exception:
                pass
            await self._client.disconnect()
        self.state.connected = False
        return True

    async def _write(self, payload: bytearray) -> bool:
        if not (self._client and self._client.is_connected):
            log.warning("Write ignoriert – nicht verbunden: %s", bytes(payload).hex())
            return False
        await self._client.write_gatt_char(NUS_TX, payload)
        return True

    # State wird bewusst NUR nach erfolgreichem Write aktualisiert – sonst
    # zeigt die UI einen Zustand an, den die Hardware nie erreicht hat.

    async def _set_pump(self, voltage: PumpVoltage, duty: int = PUMP_DEFAULT_DUTY) -> bool:
        duty = max(0, min(100, int(duty)))
        # [0xFE, PUMP, 0x01, duty, voltage_byte, 0, 0, 0xEF]
        if not await self._write(_frame(CMD_PUMP, 0x01, duty, int(voltage))):
            return False
        self.state.pump_voltage = voltage
        log.info("Pumpe -> %sV (duty %s%%)", voltage.volts, duty)
        return True

    async def _set_fan(self, percent: int) -> bool:
        percent = max(0, min(100, int(percent)))
        # [0xFE, FAN, 0x01, duty, 0, 0, 0, 0xEF]
        if not await self._write(_frame(CMD_FAN, 0x01, percent)):
            return False
        self.state.fan_percent = percent
        log.info("Lüfter -> %s%%", percent)
        return True

    async def _led(self, cmd: int, on: bool, color, state: int) -> bool:
        """Gemeinsame LED-Logik für Tank (CMD_RGB) und Lüfter (CMD_FAN_RGB)."""
        if on:
            r, g, b = (max(0, min(255, int(c))) for c in color)
            # [0xFE, CMD, 0x01, r, g, b, state, 0xEF]
            return await self._write(_frame(cmd, 0x01, r, g, b, state & 0x03))
        return await self._write(_frame(cmd, 0x00))

    async def _set_rgb(self, on: bool, color=(255, 255, 255), state: int = 0) -> bool:
        if not await self._led(CMD_RGB, on, color, state):
            return False
        self.state.rgb_on = on
        log.info("RGB Tank -> %s", "an" if on else "aus")
        return True

    async def _set_fan_led(self, on: bool, color=(255, 255, 255), state: int = 0) -> bool:
        if not await self._led(CMD_FAN_RGB, on, color, state):
            return False
        log.info("RGB Lüfter -> %s", "an" if on else "aus")
        return True

    async def _query_telemetry(self) -> bool:
        """Experimentell: den Kühler nach mehr Daten fragen.

        Sendet CMD 0x30 (Send Telemetry – 25-Byte-Antwort, vom offiziellen Tool
        NIE genutzt, Inhalt unbekannt) und CMD 0x32 (Query Meter). Während der
        Wartezeit werden ALLE RX-Notifications roh geloggt, damit wir sehen, ob
        und was der Kühler zurückschickt.
        """
        if not (self._client and self._client.is_connected):
            log.warning("Abfrage: nicht verbunden.")
            return False
        log.info("Experimentelle Kühler-Abfrage: sende 0x30 (Telemetrie) + 0x32 (Meter) …")
        self._verbose_rx = True
        try:
            await self._write(_frame(CMD_SEND_TELEMETRY, 0x00))
            await asyncio.sleep(1.0)
            await self._write(_frame(CMD_QUERY_METER, 0x00))
            await asyncio.sleep(1.5)
            log.info("Abfrage beendet – oben stehende 'RX'-Zeilen zeigen die Antwort(en).")
            return True
        finally:
            self._verbose_rx = False

    async def _prime(self) -> bool:
        """Befüll-/Entlüftungssequenz ("Input Water") aus dem Protokoll:
        Start-Marker, Lüfter 50 %, dann 8× (Pumpe aus 0,5 s / 8 V·100 % 5,5 s /
        aus 2,5 s), Stop-Marker, danach Normalbetrieb. Dauer ~68 s.
        Das ist der einzige belegte Ort, an dem das Duty (100 %) wirkt.
        """
        if not (self._client and self._client.is_connected):
            log.warning("Entlüften: nicht verbunden.")
            return False
        self.state.priming = True
        log.info("Entlüften/Befüllen gestartet (~68 s) …")
        try:
            # Input-Water-Start:  FE 19 01 04 50 00 00 EF
            await self._write(_frame(CMD_RESET, 0x01, 0x04, 0x50))
            await self._set_fan(50)
            for i in range(8):
                self.state.prime_cycle = i + 1
                log.info("Entlüften: Zyklus %d/8", i + 1)
                await self._write(_frame(CMD_PUMP, 0x00));  await asyncio.sleep(0.5)
                await self._write(_frame(CMD_PUMP, 0x01, 100, int(PumpVoltage.V8)))
                await asyncio.sleep(5.5)
                await self._write(_frame(CMD_PUMP, 0x00));  await asyncio.sleep(2.5)
            # Input-Water-Stop:  FE 19 00 04 00 00 00 EF
            await self._write(_frame(CMD_RESET, 0x00, 0x04))
            # Normalbetrieb wiederherstellen
            await self._set_pump(PumpVoltage.V7, PUMP_DEFAULT_DUTY)
            await self._set_fan(25)
            log.info("Entlüften abgeschlossen.")
            return True
        finally:
            self.state.priming = False
            self.state.prime_cycle = 0
