"""Konfiguration laden. Nutzt tomllib (Python 3.11+; Fallback: tomli).

Robustheit: Eine kaputte oder unvollständige config.toml darf den Start nie
verhindern – unbekannte Schlüssel werden (mit Warnung) ignoriert, Parse-Fehler
führen zu Standardwerten.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, fields
from pathlib import Path

try:
    import tomllib  # Py 3.11+
except ModuleNotFoundError:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:
        tomllib = None

log = logging.getLogger(__name__)


@dataclass
class CoolerConfig:
    address: str = ""
    name_filter: str = "LCT"
    auto_connect: bool = True


@dataclass
class HAConfig:
    enabled: bool = False
    host: str = "homeassistant.local"
    port: int = 1883
    username: str = ""
    password: str = ""
    discovery_prefix: str = "homeassistant"
    node_id: str = "beastdeck"
    device_name: str = "Erazer Beast 16 X1 Ultimate"


def _filtered(cls, raw: dict, section: str) -> dict:
    """Nur bekannte Dataclass-Felder durchlassen.

    Ein Tippfehler in der config.toml soll eine Warnung geben, keinen
    TypeError beim Dataclass-Konstruktor.
    """
    known = {f.name for f in fields(cls)}
    unknown = sorted(set(raw) - known)
    if unknown:
        log.warning(
            "config: unbekannte Schlüssel in [%s] ignoriert: %s",
            section, ", ".join(unknown),
        )
    return {k: v for k, v in raw.items() if k in known}


@dataclass
class AppConfig:
    poll_interval_s: float = 2.0
    show_min_max: bool = True   # Min/Max-Spalten in der Telemetrie (wie HWiNFO)
    cooler: CoolerConfig = field(default_factory=CoolerConfig)
    homeassistant: HAConfig = field(default_factory=HAConfig)

    @classmethod
    def load(cls, path: str | Path = "config.toml") -> "AppConfig":
        path = Path(path)
        if not path.exists():
            log.info("config: %s nicht gefunden – Standardwerte aktiv.", path)
            return cls()
        if tomllib is None:  # pragma: no cover
            log.warning("config: kein TOML-Parser (Python < 3.11 ohne tomli) – Standardwerte aktiv.")
            return cls()
        try:
            with path.open("rb") as fh:
                raw = tomllib.load(fh)
        except Exception as exc:  # noqa: BLE001 – kaputte Config darf den Start nicht verhindern
            log.error("config: %s nicht lesbar (%s) – Standardwerte aktiv.", path, exc)
            return cls()
        general = raw.get("general", {})
        return cls(
            poll_interval_s=float(general.get("poll_interval_s", 2.0)),
            show_min_max=bool(general.get("show_min_max", True)),
            cooler=CoolerConfig(**_filtered(CoolerConfig, raw.get("cooler", {}), "cooler")),
            homeassistant=HAConfig(
                **_filtered(HAConfig, raw.get("homeassistant", {}), "homeassistant")
            ),
        )
