# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests für die Datenmodelle – v.a. die Wire-Byte/Volt-Trennung."""
from beastdeck.models import CoolerState, PumpVoltage, Telemetry


def test_pump_wire_bytes():
    # Diese Zuordnung kommt aus dem Protokoll (watercooler-manager) und
    # ist bewusst NICHT nach Spannung sortiert.
    assert int(PumpVoltage.V11) == 0x00
    assert int(PumpVoltage.V12) == 0x01
    assert int(PumpVoltage.V7) == 0x02
    assert int(PumpVoltage.V8) == 0x03


def test_pump_volts_property():
    assert {v.volts for v in PumpVoltage} == {7, 8, 11, 12}


def test_cooler_state_publishes_real_volts():
    s = CoolerState(connected=True, pump_voltage=PumpVoltage.V7, fan_percent=25)
    d = s.as_dict()
    assert d["pump_voltage"] == 7  # echte Spannung, nicht Wire-Byte 0x02
    assert d["fan_percent"] == 25


def test_cooler_state_none_voltage():
    assert CoolerState().as_dict()["pump_voltage"] is None


def test_telemetry_defaults_none():
    d = Telemetry().as_dict()
    assert set(d) == {
        "cpu_temp_c", "gpu_temp_c",
        "fan_duty_percent", "fan1_rpm", "fan2_rpm",
        "battery_percent", "pack_voltage_v",
    }
    assert all(v is None for v in d.values())
