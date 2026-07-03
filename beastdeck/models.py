"""Datenklassen für Telemetrie und Kühlerzustand."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from enum import IntEnum
from typing import Optional


class PumpVoltage(IntEnum):
    """Pumpenstufen.

    ACHTUNG: Der Enum-WERT ist das Byte, das über BLE gesendet wird
    (so wie im watercooler-manager). Das ist NICHT die echte Spannung!
    Für Anzeige/HA gibt es die Eigenschaft .volts.
    """
    V11 = 0x00
    V12 = 0x01
    V7 = 0x02
    V8 = 0x03

    @property
    def volts(self) -> int:
        return {
            PumpVoltage.V7: 7,
            PumpVoltage.V8: 8,
            PumpVoltage.V11: 11,
            PumpVoltage.V12: 12,
        }[self]


# Anzeige-Reihenfolge im UI (12 V ist die "versteckte" Extra-Stufe).
PUMP_DISPLAY_ORDER = (PumpVoltage.V7, PumpVoltage.V8, PumpVoltage.V11, PumpVoltage.V12)

# Standard-Tastverhältnis der Pumpe (wie im offiziellen Tool).
PUMP_DEFAULT_DUTY = 60

# Lüfterstufen in Prozent.
FAN_STEPS = (25, 50, 75, 90)

# Pumpen-Duty (PWM): min. nicht zu tief, sonst Strömungswarnung/Stillstand.
PUMP_DUTY_MIN = 30
PUMP_DUTY_MAX = 100


class LedMode(IntEnum):
    """LED-Modus-Byte (byte[6] des RGB-Rahmens, aus dem Protokoll)."""
    STATIC = 0x00
    BREATHE = 0x01
    COLORFUL = 0x02
    BREATHE_COLOR = 0x03


# Anzeigenamen für die UI (Reihenfolge = Dropdown-Reihenfolge).
LED_MODE_LABELS = (
    (LedMode.STATIC, "Statisch"),
    (LedMode.BREATHE, "Atmen"),
    (LedMode.COLORFUL, "Bunt"),
    (LedMode.BREATHE_COLOR, "Atmen bunt"),
)


@dataclass
class Telemetry:
    """Ein Messzyklus. Felder sind Optional -> None == "n/a"."""
    cpu_temp_c: Optional[float] = None
    gpu_temp_c: Optional[float] = None
    # Wassertemperatur gibt es bewusst nicht: der Kühler liefert per BLE nur
    # Firmware-Version + Durchfluss-Status (am Gerät verifiziert), sonst nichts.
    fan_duty_percent: Optional[float] = None   # Laptop-Lüfter-Duty aus dem EC
    fan1_rpm: Optional[int] = None             # Laptop-Lüfter 1 (EC 0x0464, BE)
    fan2_rpm: Optional[int] = None             # Laptop-Lüfter 2 (EC 0x046C, BE)
    battery_percent: Optional[float] = None
    pack_voltage_v: Optional[float] = None     # ehrliche Messgröße für die Ladegrenze

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class CoolerState:
    connected: bool = False
    pump_voltage: Optional[PumpVoltage] = None
    fan_percent: Optional[int] = None
    rgb_on: bool = False
    fw_version: Optional[str] = None       # Antwort auf den "sw"-Handshake
    meter_state: Optional[int] = None      # roher Wert aus FE-31/32-Frames
    water_flow_ok: Optional[bool] = None   # meter_state == 2 -> Durchfluss OK
    priming: bool = False                  # Befüll-/Entlüftungssequenz läuft
    prime_cycle: int = 0                   # aktueller Zyklus (1..8) während Priming

    def as_dict(self) -> dict:
        d = asdict(self)
        # Für HA/Anzeige die ECHTE Spannung publizieren, nicht das Wire-Byte.
        d["pump_voltage"] = self.pump_voltage.volts if self.pump_voltage is not None else None
        return d
