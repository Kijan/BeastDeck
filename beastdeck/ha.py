"""Home-Assistant-Anbindung über MQTT mit Auto-Discovery.

Veröffentlicht Sensoren (Temperaturen, Pumpe, Lüfter, Akku, Pack-Spannung) als
HA-MQTT-Discovery-Entities. Steuerung (Pumpe/Lüfter per HA setzen) ist als
Erweiterung vorgesehen, aber hier noch nicht aktiv (nur Sensoren).
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from .config import HAConfig

log = logging.getLogger(__name__)

# key -> (Anzeigename, Einheit, device_class, icon)
_SENSORS = {
    "cpu_temp_c":     ("CPU Temperatur",   "°C", "temperature", None),
    "gpu_temp_c":     ("GPU Temperatur",   "°C", "temperature", None),
    "fan_duty_percent": ("Laptop-Lüfter",  "%",  None,          "mdi:fan"),
    "fan1_rpm":        ("Lüfter 1",        "rpm", None,         "mdi:fan"),
    "fan2_rpm":        ("Lüfter 2",        "rpm", None,         "mdi:fan"),
    "battery_percent":("Akkustand",        "%",  "battery",     None),
    "pack_voltage_v": ("Pack-Spannung",    "V",  "voltage",     None),
    "pump_voltage":   ("Pumpenspannung",   "V",  "voltage",     "mdi:pump"),
    "fan_percent":    ("Kühler-Lüfter",    "%",  None,          "mdi:fan"),
    "meter_state":    ("Durchfluss-Status", None, None,         "mdi:water-check"),
}


class HAClient:
    def __init__(self, cfg: HAConfig) -> None:
        self.cfg = cfg
        self._client = None
        self._connected = False
        if not cfg.enabled:
            return
        try:
            import paho.mqtt.client as mqtt
            self._client = mqtt.Client(
                mqtt.CallbackAPIVersion.VERSION2, client_id=cfg.node_id
            )
            if cfg.username:
                self._client.username_pw_set(cfg.username, cfg.password)
            self._client.will_set(self._availability_topic(), "offline", retain=True)
            # Discovery + "online" erst NACH erfolgreichem Connect publizieren:
            # connect_async() kehrt sofort zurück, QoS-0-Publishes vor dem
            # Verbindungsaufbau gehen verloren. Über on_connect läuft das
            # außerdem bei jedem Reconnect erneut (z.B. nach Broker-Neustart),
            # sonst bliebe die Availability dauerhaft "offline".
            self._client.on_connect = self._on_connect
            self._client.on_disconnect = self._on_disconnect
            self._client.connect_async(cfg.host, cfg.port, keepalive=30)
            self._client.loop_start()
            log.info("MQTT: verbinde mit %s:%s …", cfg.host, cfg.port)
        except Exception as exc:  # noqa: BLE001
            log.warning("MQTT/HA nicht verfügbar: %s", exc)
            self._client = None

    # -- Callbacks (laufen im paho-Netzwerk-Thread) --------------------------- #
    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            log.warning("MQTT-Verbindung abgelehnt: %s", reason_code)
            return
        self._connected = True
        log.info("MQTT verbunden -> %s:%s", self.cfg.host, self.cfg.port)
        self._publish_discovery()
        client.publish(self._availability_topic(), "online", retain=True)

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        self._connected = False
        log.warning("MQTT getrennt (%s) – paho verbindet automatisch neu.", reason_code)

    # -- Topics ------------------------------------------------------------- #
    def _availability_topic(self) -> str:
        return f"{self.cfg.node_id}/availability"

    def _state_topic(self) -> str:
        return f"{self.cfg.node_id}/state"

    def _discovery_topic(self, key: str) -> str:
        return f"{self.cfg.discovery_prefix}/sensor/{self.cfg.node_id}/{key}/config"

    # -- Discovery ---------------------------------------------------------- #
    def _device_block(self) -> dict:
        return {
            "identifiers": [self.cfg.node_id],
            "name": self.cfg.device_name,
            "manufacturer": "DIY (Tongfang GY6)",
            "model": "Erazer Beast 16 X1 Ultimate Cooler",
        }

    def _publish_discovery(self) -> None:
        for key, (name, unit, dev_class, icon) in _SENSORS.items():
            cfg = {
                "name": name,
                "unique_id": f"{self.cfg.node_id}_{key}",
                "state_topic": self._state_topic(),
                "value_template": f"{{{{ value_json.{key} }}}}",
                "availability_topic": self._availability_topic(),
                "device": self._device_block(),
            }
            if unit:
                cfg["unit_of_measurement"] = unit
            if dev_class:
                cfg["device_class"] = dev_class
                cfg["state_class"] = "measurement"
            if icon:
                cfg["icon"] = icon
            self._client.publish(self._discovery_topic(key), json.dumps(cfg), retain=True)
        log.info("HA-Discovery veröffentlicht (%d Sensoren).", len(_SENSORS))

    # -- State -------------------------------------------------------------- #
    def publish_state(self, payload: dict) -> None:
        if not self._connected or self._client is None:
            return
        # None-Werte rauswerfen, damit HA "unavailable"/leer korrekt handhabt
        clean = {k: v for k, v in payload.items() if v is not None}
        self._client.publish(self._state_topic(), json.dumps(clean))

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.publish(self._availability_topic(), "offline", retain=True)
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
        self._connected = False
