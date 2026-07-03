"""BeastDeck – eigenes Steuer-/Monitoring-Tool für die externe
Laptop-Wasserkühlung (Tongfang GY6, Modell LCT22002).

Modulübersicht:
  config      – Konfiguration laden (TOML)
  models      – Datenklassen (Telemetrie, Kühlerzustand)
  cooler      – BLE-Steuerung (Pumpe/Lüfter/RGB) – Interface + bleak-Skelett
  sensors     – Temperaturen (GPU via NVML, CPU via LibreHardwareMonitor)
  ec          – Embedded Controller, NUR LESEND (Akku, Pack-Spannung, RPM)
  ha          – Home-Assistant-Anbindung via MQTT (Discovery)
  controller  – Orchestrator: Poll-Loop, Telemetrie, (später) Temp->Pumpe-Kurve
  ui          – PySide6-Fenster + Tray
"""

__version__ = "0.1.0"
