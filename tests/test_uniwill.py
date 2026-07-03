# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests für die reinen Uniwill-EC-Hilfsfunktionen (laufen ohne Windows)."""
from beastdeck.uniwill import (
    FAN_DUTY_MAX, REG_CPU_TEMP, REG_FAN1_DUTY,
    REG_FAN1_RPM_HI, REG_FAN1_RPM_LO,
    REG_FAN2_RPM_HI, REG_FAN2_RPM_LO,
    UniwillEcReader, fan_raw_to_percent, plausible_temp,
)


def test_register_addresses():
    # Aus tuxedo-cc-wmi: uw_ec_read_addr(0x3e, 0x04, ...) etc.
    assert REG_CPU_TEMP == 0x043E
    assert REG_FAN1_DUTY == 0x1804
    # Aus GCUService.exe (ADDR_EC_MAIN_FAN_RPM_BYTE1/2)
    assert (REG_FAN1_RPM_HI, REG_FAN1_RPM_LO) == (0x0464, 0x0465)
    # Lüfter 2: BYTE2 (Low) liegt VOR BYTE1 (High)
    assert (REG_FAN2_RPM_HI, REG_FAN2_RPM_LO) == (0x046C, 0x046B)


class _FakeUw:
    """Fake-EC mit Skript pro Adresse (Liste -> nacheinander)."""
    def __init__(self, script):
        self.script = {a: list(v) for a, v in script.items()}
    def ec_read(self, addr):
        seq = self.script.get(addr, [0])
        return seq.pop(0) if len(seq) > 1 else seq[0]


def _reader_with(uw):
    r = UniwillEcReader.__new__(UniwillEcReader)  # __init__ umgehen (kein Windows)
    r._uw = uw
    return r


def test_fan_rpm_big_endian_stable():
    # High=6, Low=27 -> 6*256+27 = 1563 (Idle-Wert aus echtem Gerät)
    uw = _FakeUw({0x0464: [6], 0x0465: [27]})
    assert _reader_with(uw).read_fan1_rpm() == 1563


def test_fan_rpm_rejects_torn_read():
    # High wechselt zwischen den Lesungen (6 -> 7 -> 6 -> 7 ...) -> nie stabil
    uw = _FakeUw({0x0464: [6, 7, 6, 7, 6, 7, 6, 7, 6], 0x0465: [200]})
    assert _reader_with(uw).read_fan1_rpm() is None


def test_fan_rpm_implausible_is_none():
    uw = _FakeUw({0x0464: [255], 0x0465: [255]})  # 65535 > FAN_RPM_MAX
    assert _reader_with(uw).read_fan1_rpm() is None


def test_fan_raw_to_percent():
    assert fan_raw_to_percent(0) == 0.0
    assert fan_raw_to_percent(100) == 50.0
    assert fan_raw_to_percent(FAN_DUTY_MAX) == 100.0
    assert fan_raw_to_percent(0xFF) is None   # ungültig/uninitalisiert
    assert fan_raw_to_percent(None) is None
    assert fan_raw_to_percent(-1) is None


def test_plausible_temp():
    assert plausible_temp(45)
    assert plausible_temp(5) and plausible_temp(110)
    assert not plausible_temp(0)      # 0x00 = verdächtig
    assert not plausible_temp(0xFF)   # 0xFF = uninitialisiert
    assert not plausible_temp(None)
    assert not plausible_temp(4)
