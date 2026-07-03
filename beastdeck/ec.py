"""Embedded-Controller-Zugriff – BEWUSST NUR LESEND.

Hier sollen später CPU-Temperatur, Akkustand, Pack-Spannung und
Laptop-Lüfter-RPM aus dem EC des Tongfang-GY6-Chassis kommen – dieselbe
Quelle, aus der das Control Center seine Werte holt. Die CPU-Temp läuft
bewusst über diesen Pfad (statt über eine LibreHardwareMonitor-DLL): eine
Quelle, ein Treiber.

Bewusste Sicherheits-Leitplanke:
  * Dieses Modul kann (vorerst) NUR LESEN. Es gibt keinen Schreibpfad.
  * Das Charge-Threshold-Register (echte 80%%-Grenze) ist der spätere
    Meilenstein und kommt erst, wenn die Register über die offenen
    TUXEDO-Treiber (tuxedo-drivers / tuxedo-control-center) verifiziert sind.
  * Falsche EC-Schreibzugriffe können Nebenwirkungen haben -> erst messen,
    dann (viel später) schreiben.

Umsetzungswege (Windows):
  * EC-Zugriff über einen Treiber wie WinRing0/inpoutx64 (Admin nötig).
    Userspace kommt unter Windows NICHT an die EC-I/O-Ports – ein Ring0-
    Treiber ist hier unumgänglich (derselbe für CPU-Temp/Akku/RPM/Ladegrenze).
  * Register-Maps: siehe tuxedo-drivers (clevo_acpi/uniwill) als Referenz für
    die GY6/Uniwill-Familie – auch für das CPU-Temp-Register.

Bis ein realer Reader verdrahtet ist, liefert StubEcReader überall None.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Optional

log = logging.getLogger(__name__)


class EcReader(ABC):
    @abstractmethod
    def read_cpu_temp_c(self) -> Optional[float]: ...
    @abstractmethod
    def read_battery_percent(self) -> Optional[float]: ...
    @abstractmethod
    def read_pack_voltage_v(self) -> Optional[float]: ...

    def read_fan_duty_percent(self) -> Optional[float]:
        """Laptop-Lüfter-Duty in % (0–200 im EC -> Prozent)."""
        return None

    def read_fan1_rpm(self) -> Optional[int]:
        """Drehzahl Laptop-Lüfter 1 (RPM), falls der EC sie liefert."""
        return None

    def read_fan2_rpm(self) -> Optional[int]:
        """Drehzahl Laptop-Lüfter 2 (RPM)."""
        return None

    def close(self) -> None:  # optional override
        pass


class StubEcReader(EcReader):
    """Platzhalter ohne echten EC-Zugriff – alles None."""

    def __init__(self) -> None:
        log.info("EC-Reader: Stub aktiv (kein EC-Zugriff, Werte = n/a).")

    def read_cpu_temp_c(self) -> Optional[float]:
        return None

    def read_battery_percent(self) -> Optional[float]:
        return None

    def read_pack_voltage_v(self) -> Optional[float]:
        return None


def get_ec_reader() -> EcReader:
    """Passenden Reader auswählen (bester zuerst).

    1. UniwillEcReader – echter EC-Zugriff über die ACPI-WMI-Schnittstelle
       des BIOS (GUID ABBC0F6F). CPU-Temp und Lüfter-Duty direkt aus dem EC,
       KEIN Ring0-Treiber nötig. Validiert sich beim Start selbst.
    2. WmiReader – Fallback: Akku, Pack-Spannung, grobe Thermal-Zone-Temp.
    3. StubEcReader – alles n/a (Nicht-Windows).
    """
    import sys

    if sys.platform == "win32":
        try:
            from .uniwill import UniwillEcReader
            return UniwillEcReader()
        except Exception as exc:  # noqa: BLE001
            log.info(
                "Uniwill-EC-Reader nicht verfügbar (%s) – Fallback auf WmiReader. "
                "Tipp: tools/ec_probe.py zeigt, was die WMI-Schnittstelle hergibt.",
                exc,
            )
        try:
            from .winsensors import WmiReader
            return WmiReader()
        except Exception as exc:  # noqa: BLE001
            log.warning("WmiReader nicht ladbar (%s) – Stub aktiv.", exc)
    return StubEcReader()
