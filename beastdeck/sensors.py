"""Temperatur-Sensorik.

GPU : NVML (pynvml) – fragt den ohnehin installierten NVIDIA-Treiber ab,
      läuft ohne Admin und ohne Zusatz-DLL, sofort einsatzbereit.

CPU : kommt NICHT mehr von hier. Die CPU-Temperatur wird zusammen mit Akku,
      Pack-Spannung und Lüfter-RPM aus dem Embedded Controller gelesen
      (siehe ec.py) – eine Quelle, ein Treiber, keine LibreHardwareMonitor-DLL.

Hinweis: Eine Wassertemperatur gibt es nicht – der Kühler liefert per BLE nur
Firmware-Version und Durchfluss-Status (am Gerät verifiziert).
"""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger(__name__)


class GpuSensor:
    """GPU-Temperatur via NVML."""

    def __init__(self) -> None:
        self._ok = False
        self._handle = None
        try:
            import pynvml
            pynvml.nvmlInit()
            self._pynvml = pynvml
            self._handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            self._ok = True
            log.info("NVML initialisiert (GPU-Temp verfügbar).")
        except Exception as exc:  # noqa: BLE001
            log.warning("NVML nicht verfügbar: %s", exc)

    def read_temp_c(self) -> Optional[float]:
        if not self._ok:
            return None
        try:
            t = self._pynvml.nvmlDeviceGetTemperature(
                self._handle, self._pynvml.NVML_TEMPERATURE_GPU
            )
            return float(t)
        except Exception as exc:  # noqa: BLE001
            log.debug("GPU-Temp-Lesefehler: %s", exc)
            return None

    def close(self) -> None:
        if self._ok:
            try:
                self._pynvml.nvmlShutdown()
            except Exception:
                pass


class SensorHub:
    """Bündelt die treiberlosen Telemetriequellen (aktuell nur GPU via NVML)."""

    def __init__(self) -> None:
        self.gpu = GpuSensor()

    def read(self) -> dict:
        return {
            "gpu_temp_c": self.gpu.read_temp_c(),
        }

    def close(self) -> None:
        self.gpu.close()
