"""Orchestrator: bündelt Sensoren, EC, Kühlerzustand und MQTT.

poll() läuft im Poll-Worker-Thread (siehe ui.PollThread), NICHT im
UI-Thread – WMI-Abfragen können 50–500 ms blockieren und würden sonst die
Oberfläche ruckeln lassen. Die spätere Temp->Pumpe/Lüfter-Kurve hängt sich
ebenfalls hier rein (Hook unten).
"""
from __future__ import annotations

import logging
from typing import Optional

from .config import AppConfig
from .cooler import CoolerController
from .ec import EcReader, get_ec_reader
from .ha import HAClient
from .models import Telemetry
from .sensors import SensorHub

log = logging.getLogger(__name__)


class Controller:
    def __init__(self, cfg: AppConfig, cooler: CoolerController) -> None:
        self.cfg = cfg
        self.cooler = cooler
        self.ha = HAClient(cfg.homeassistant)
        self.last = Telemetry()
        # Sensoren/EC werden LAZY beim ersten poll() erzeugt – also im
        # Poll-Thread. WMI ist COM-basiert und gehört in den Thread, der es
        # auch benutzt (winsensors ruft dort CoInitialize).
        self.sensors: Optional[SensorHub] = None
        self.ec: Optional[EcReader] = None

    def poll(self) -> Telemetry:
        """Einen Messzyklus ausführen und Telemetrie zurückgeben.

        Läuft im Poll-Worker-Thread – hier darf blockiert werden.
        """
        if self.sensors is None or self.ec is None:
            self.sensors = SensorHub()
            self.ec = get_ec_reader()
        s = self.sensors.read()
        t = Telemetry(
            cpu_temp_c=self.ec.read_cpu_temp_c(),   # CPU-Temp kommt aus dem EC
            gpu_temp_c=s.get("gpu_temp_c"),
            fan_duty_percent=self.ec.read_fan_duty_percent(),
            fan1_rpm=self.ec.read_fan1_rpm(),
            fan2_rpm=self.ec.read_fan2_rpm(),
            battery_percent=self.ec.read_battery_percent(),
            pack_voltage_v=self.ec.read_pack_voltage_v(),
        )
        self.last = t

        # --- Hook für spätere Kurve --------------------------------------- #
        # self._apply_curve(t)

        # --- HA publizieren (Telemetrie + Kühlerzustand) ------------------ #
        payload = t.as_dict()
        payload.update(self.cooler.state.as_dict())
        self.ha.publish_state(payload)
        return t

    # def _apply_curve(self, t: Telemetry) -> None:
    #     """Träge geregelte Lüfter-/Pumpenkurve mit Hysterese – kommt später.
    #     Regelgröße ist der geglättete CPU/GPU-Wert (Wassertemp gibt es nicht)."""
    #     ...

    def close(self) -> None:
        # Erst den Poll-Thread stoppen (macht die UI), dann hier aufräumen.
        if self.sensors is not None:
            self.sensors.close()
        if self.ec is not None:
            self.ec.close()
        self.ha.close()
        self.cooler.close()
