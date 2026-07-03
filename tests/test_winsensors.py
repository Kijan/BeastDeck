# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests für die reinen Konvertierungsfunktionen (laufen ohne Windows)."""
import pytest

from beastdeck.winsensors import deci_kelvin_to_celsius, millivolt_to_volt


def test_deci_kelvin_to_celsius():
    assert deci_kelvin_to_celsius(2732) == pytest.approx(0.05, abs=0.001)
    assert deci_kelvin_to_celsius(3182) == pytest.approx(45.05, abs=0.001)
    # 0 K
    assert deci_kelvin_to_celsius(0) == pytest.approx(-273.15)


def test_millivolt_to_volt():
    assert millivolt_to_volt(12600) == pytest.approx(12.6)
    assert millivolt_to_volt(0) == 0.0
