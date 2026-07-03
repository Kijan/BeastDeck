# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests für das Config-Laden – Standardwerte, Tippfehler, kaputte Dateien."""
import logging

import pytest

from beastdeck import config as config_mod
from beastdeck.config import AppConfig

pytestmark = pytest.mark.skipif(
    config_mod.tomllib is None, reason="kein TOML-Parser verfügbar"
)


def test_missing_file_gives_defaults(tmp_path):
    cfg = AppConfig.load(tmp_path / "gibtsnicht.toml")
    assert cfg.poll_interval_s == 2.0
    assert cfg.cooler.name_filter == "LCT"
    assert not cfg.homeassistant.enabled


def test_load_valid_file(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(
        """
[general]
poll_interval_s = 5

[cooler]
address = "AA:BB:CC:DD:EE:FF"
auto_connect = false

[homeassistant]
enabled = true
host = "mqtt.local"
""",
        encoding="utf-8",
    )
    cfg = AppConfig.load(p)
    assert cfg.poll_interval_s == 5.0
    assert cfg.cooler.address == "AA:BB:CC:DD:EE:FF"
    assert cfg.cooler.auto_connect is False
    assert cfg.cooler.name_filter == "LCT"  # Default bleibt
    assert cfg.homeassistant.enabled is True
    assert cfg.homeassistant.host == "mqtt.local"


def test_unknown_keys_ignored_with_warning(tmp_path, caplog):
    p = tmp_path / "config.toml"
    p.write_text("[cooler]\nadress = \"tippfehler\"\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        cfg = AppConfig.load(p)  # darf NICHT mit TypeError crashen
    assert cfg.cooler.address == ""  # Tippfehler-Key wurde ignoriert
    assert any("adress" in r.message for r in caplog.records)


def test_broken_toml_gives_defaults(tmp_path, caplog):
    p = tmp_path / "config.toml"
    p.write_text("[cooler\nkaputt", encoding="utf-8")
    with caplog.at_level(logging.ERROR):
        cfg = AppConfig.load(p)
    assert cfg.poll_interval_s == 2.0
