# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests für den BLE-Befehlsrahmen und den SimulatedCooler.

Das Rahmenformat ist genau der Teil, den man nicht am lebenden Gerät
debuggen will – daher hier festgenagelt.
"""
from beastdeck.cooler import (
    CMD_FAN, CMD_LINE_OFF, CMD_PUMP, CMD_RESET, CMD_RGB, HEADER, TRAILER,
    METER_FLOW_OK, SimulatedCooler, _frame, decode_notify,
)
from beastdeck.models import PumpVoltage


def test_frame_layout():
    f = _frame(CMD_PUMP, 0x01, 60, int(PumpVoltage.V7))
    assert len(f) == 8
    assert f[0] == HEADER == 0xFE
    assert f[-1] == TRAILER == 0xEF
    assert f[1] == CMD_PUMP == 0x1C
    assert f[2] == 0x01          # enable
    assert f[3] == 60            # duty
    assert f[4] == 0x02          # Wire-Byte für 7 V


def test_frame_defaults_zero():
    f = _frame(CMD_RESET, 0x00, 0x01)
    assert list(f) == [0xFE, 0x19, 0x00, 0x01, 0x00, 0x00, 0x00, 0xEF]


def test_opcodes():
    assert (CMD_RESET, CMD_FAN, CMD_PUMP, CMD_RGB) == (0x19, 0x1B, 0x1C, 0x1E)


def test_decode_notify_meter_push():
    # Echte Frames vom LCT22002 (5 Byte, kürzer als das 8-Byte-Schema)
    assert decode_notify(bytes.fromhex("fe 31 05 01 ef".replace(" ", ""))) == ("meter", 1)
    assert decode_notify(bytes.fromhex("fe3105 04 ef".replace(" ", ""))) == ("meter", 4)
    # 8-Byte-Variante laut Protokoll-Doku, 0x32 = Antwort auf Query
    assert decode_notify(bytes([0xFE, 0x32, 0x00, 2, 0, 0, 0, 0xEF])) == ("meter", METER_FLOW_OK)


def test_decode_notify_firmware_string():
    kind, value = decode_notify(b"CoolingSystem FW V1.00.00")
    assert kind == "fw"
    assert value == "CoolingSystem FW V1.00.00"


def test_decode_notify_garbage():
    assert decode_notify(b"") == (None, None)
    assert decode_notify(bytes([0xFE, 0x31, 0x05])) == (None, None)   # abgeschnitten
    assert decode_notify(bytes([0xFE, 0x99, 0, 0, 0, 0, 0, 0xEF])) == (None, None)


def test_line_off_frame():
    # Beim Trennen: Line-off (0x38), NICHT das 0x19-Sleep
    assert list(_frame(CMD_LINE_OFF, 0x00)) == [0xFE, 0x38, 0x00, 0, 0, 0, 0, 0xEF]


def test_simulated_cooler_state_transitions():
    c = SimulatedCooler()
    assert not c.state.connected

    assert c.connect().result() is True
    assert c.state.connected
    assert c.state.pump_voltage == PumpVoltage.V7
    assert c.state.fan_percent == 25

    c.set_pump(PumpVoltage.V12).result()
    assert c.state.pump_voltage == PumpVoltage.V12

    c.set_fan(75).result()
    assert c.state.fan_percent == 75

    c.set_rgb(True).result()
    assert c.state.rgb_on

    # Lüfter-LED (eigener Befehl) darf ebenfalls ohne Fehler laufen
    assert c.set_fan_led(True).result() is True

    # Entlüften/Befüllen läuft im Simulator ohne Fehler durch
    assert c.prime().result() is True

    c.disconnect().result()
    assert not c.state.connected


def test_prime_frames():
    from beastdeck.cooler import CMD_RESET, CMD_PUMP, _frame
    from beastdeck.models import PumpVoltage
    # Input-Water Start/Stop (System Mode 0x19)
    assert list(_frame(CMD_RESET, 0x01, 0x04, 0x50)) == [0xFE, 0x19, 0x01, 0x04, 0x50, 0, 0, 0xEF]
    assert list(_frame(CMD_RESET, 0x00, 0x04)) == [0xFE, 0x19, 0x00, 0x04, 0, 0, 0, 0xEF]
    # Pumpe im Priming: aus / 8V·100%
    assert list(_frame(CMD_PUMP, 0x00)) == [0xFE, 0x1C, 0x00, 0, 0, 0, 0, 0xEF]
    assert list(_frame(CMD_PUMP, 0x01, 100, int(PumpVoltage.V8))) == [0xFE, 0x1C, 0x01, 100, 0x03, 0, 0, 0xEF]


def test_led_frames():
    from beastdeck.cooler import CMD_RGB, CMD_FAN_RGB, _frame
    # Tank-LED (0x1E) und Lüfter-LED (0x33), gleiches Rahmenlayout
    assert list(_frame(CMD_RGB, 0x01, 255, 0, 0, 1)) == [0xFE, 0x1E, 0x01, 255, 0, 0, 1, 0xEF]
    assert list(_frame(CMD_FAN_RGB, 0x01, 255, 0, 0, 1)) == [0xFE, 0x33, 0x01, 255, 0, 0, 1, 0xEF]
    assert list(_frame(CMD_FAN_RGB, 0x00)) == [0xFE, 0x33, 0x00, 0, 0, 0, 0, 0xEF]
