"""Windows-Telemetrie ohne Ring0-Treiber (Zwischenlösung).

Liefert die "einfachen" Werte, die Windows ohne Kernel-Treiber und ohne
Adminrechte herausgibt – als Übergang, bis der echte EC-Reader (CPU-Kern-Temp,
Lüfter-RPM) steht:

  * Akkustand (%)     -> GetSystemPowerStatus (kernel32), immer verfügbar,
                         keine Abhängigkeit, kein Admin.
  * Pack-Spannung (V) -> WMI  root\\wmi : BatteryStatus.Voltage (in mV).
  * "CPU"-Temp (°C)   -> WMI  root\\wmi : MSAcpi_ThermalZoneTemperature.
                         ACHTUNG: das ist die grobe ACPI-Zonen-Temperatur, NICHT
                         die echte CPU-Kern-Temp. Sie ist träge und liegt oft
                         unter der realen Kern-Temp – nur als grober Anhaltspunkt,
                         bis der EC-Reader die echte Temp liefert. Auf manchen
                         Geräten ist die Zone nur mit Admin lesbar -> dann None.

Laptop-Lüfter-RPM gibt Windows hier NICHT her – das bleibt dem späteren
EC-Reader vorbehalten (Lüfter-RPM -> None).

Alle Werte degradieren sauber auf None. Der WMI-Zugriff nutzt das optionale
Paket `wmi` (zieht pywin32). Fehlt es, bleiben Spannung und Thermal-Temp None;
der Akkustand läuft trotzdem, weil er nur ctypes braucht.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from typing import Optional

from .ec import EcReader

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Reine Konvertierungen (ohne Windows testbar)
# --------------------------------------------------------------------------- #
def deci_kelvin_to_celsius(deci_kelvin: int) -> float:
    """MSAcpi_ThermalZoneTemperature liefert Zehntel-Kelvin -> Grad Celsius."""
    return deci_kelvin / 10.0 - 273.15


def millivolt_to_volt(millivolt: int) -> float:
    return millivolt / 1000.0


# --------------------------------------------------------------------------- #
# Akkustand über kernel32 (kein WMI, keine Abhängigkeit, kein Admin)
# --------------------------------------------------------------------------- #
class _SystemPowerStatus(ctypes.Structure):
    # Reihenfolge exakt wie SYSTEM_POWER_STATUS (winbase.h)
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def read_battery_percent_win() -> Optional[float]:
    """Akkustand in Prozent über GetSystemPowerStatus. None, wenn unbekannt."""
    status = _SystemPowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    pct = status.BatteryLifePercent
    if pct == 255:  # 255 == "Status unbekannt"
        return None
    return float(pct)


# --------------------------------------------------------------------------- #
# Reader
# --------------------------------------------------------------------------- #
class WmiReader(EcReader):
    """Zwischenlösung: einfache Windows-Telemetrie ohne Ring0-Treiber."""

    def __init__(self) -> None:
        self._wmi = None  # root\wmi-Namespace, wenn verfügbar
        if sys.platform != "win32":
            log.info("WmiReader: kein Windows – liefert überall None.")
            return
        try:
            # WMI ist COM-basiert: Wenn der Reader in einem Worker-Thread
            # erzeugt wird (Poll-Thread), muss COM dort initialisiert werden.
            # pythoncom kommt mit pywin32, das `wmi` ohnehin mitbringt.
            try:
                import pythoncom
                pythoncom.CoInitialize()
            except Exception:  # noqa: BLE001
                pass
            import wmi  # optional, zieht pywin32
            self._wmi = wmi.WMI(namespace="root\\wmi")
            log.info(
                "WmiReader aktiv: Akku über kernel32, Pack-Spannung und "
                "Thermal-Zone-Temp über WMI."
            )
        except Exception as exc:  # noqa: BLE001
            log.info(
                "WmiReader: WMI nicht verfügbar (%s). Akkustand läuft trotzdem, "
                "Spannung/Temp bleiben n/a. Tipp: 'pip install wmi' schaltet sie frei.",
                exc,
            )

    # -- Akku --------------------------------------------------------------- #
    def read_battery_percent(self) -> Optional[float]:
        if sys.platform != "win32":
            return None
        try:
            return read_battery_percent_win()
        except Exception as exc:  # noqa: BLE001
            log.debug("Akku-Lesefehler: %s", exc)
            return None

    # -- Pack-Spannung ------------------------------------------------------ #
    def read_pack_voltage_v(self) -> Optional[float]:
        if self._wmi is None:
            return None
        try:
            for bat in self._wmi.BatteryStatus():
                mv = getattr(bat, "Voltage", None)
                if mv:
                    return round(millivolt_to_volt(int(mv)), 3)
        except Exception as exc:  # noqa: BLE001
            log.debug("Spannungs-Lesefehler: %s", exc)
        return None

    # -- Temperatur (grobe ACPI-Zone, NICHT CPU-Kern) ----------------------- #
    def read_cpu_temp_c(self) -> Optional[float]:
        if self._wmi is None:
            return None
        try:
            temps = []
            for zone in self._wmi.MSAcpi_ThermalZoneTemperature():
                raw = getattr(zone, "CurrentTemperature", None)
                if raw:
                    temps.append(deci_kelvin_to_celsius(int(raw)))
            if temps:
                # heißeste Zone als Anhaltspunkt
                return round(max(temps), 1)
        except Exception as exc:  # noqa: BLE001
            log.debug("Thermal-Zone-Lesefehler: %s", exc)
        return None

    # Lüfter-Duty liefert erst der UniwillEcReader (uniwill.py) –
    # hier greift die Default-Implementierung der Basisklasse (None).
