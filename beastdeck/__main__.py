"""Einstiegspunkt:  python -m beastdeck  [--simulate] [--config PFAD]

Aufruf-Beispiele:
    python -m beastdeck                 # echter Betrieb, liest config.toml
    python -m beastdeck --simulate      # UI ohne Hardware testen
    python -m beastdeck --config foo.toml --debug

Argumente:
    --config PFAD   Pfad zur config.toml (Standard: config.toml im CWD)
    --simulate      Kühler simulieren (SimulatedCooler statt BLE)
    --debug         Debug-Logging (nur BeastDeck; bleak/asyncio bleiben auf INFO)
    --debug-ble     Zusätzlich bleak/asyncio-Debug (BLE-Scanner, sehr gesprächig)
"""
from __future__ import annotations

import argparse
import logging
import sys

 
def main() -> int:
    parser = argparse.ArgumentParser(description="BeastDeck")
    parser.add_argument("--config", default="config.toml", help="Pfad zur config.toml")
    parser.add_argument(
        "--simulate", action="store_true",
        help="Kühler simulieren (UI ohne Hardware testen)",
    )
    parser.add_argument("--debug", action="store_true", help="Debug-Logging (nur BeastDeck)")
    parser.add_argument(
        "--debug-ble", action="store_true",
        help="Zusätzlich bleak/asyncio-Debug (BLE-Scanner, sehr gesprächig)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
    )
    # --debug soll BeastDecks eigenes Debug zeigen, nicht das Advertising-
    # Gebrabbel jedes Bluetooth-Geräts in Reichweite. Fremd-Logger auf INFO
    # deckeln; wer bleak-Debug wirklich braucht: --debug-ble.
    if args.debug and not args.debug_ble:
        for noisy in ("bleak", "asyncio"):
            logging.getLogger(noisy).setLevel(logging.INFO)

    from PySide6.QtWidgets import QApplication

    from .config import AppConfig
    from .controller import Controller
    from .ui import MainWindow

    cfg = AppConfig.load(args.config)

    # QApplication zuerst erzeugen, damit Qt COM sauber im STA-Modus
    # initialisiert, BEVOR andere Komponenten (z.B. BLE/WinRT) den
    # Apartment-Mode belegen – sonst scheitert OleInitialize() mit einer Warnung.
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # Tray-Betrieb

    if args.simulate:
        from .cooler import SimulatedCooler
        cooler = SimulatedCooler()
    else:
        from .cooler import BleakCoolerController
        cooler = BleakCoolerController(
            address=cfg.cooler.address, name_filter=cfg.cooler.name_filter
        )

    controller = Controller(cfg, cooler)

    win = MainWindow(cfg, controller)
    win.show()

    try:
        return app.exec()
    finally:
        win.shutdown()      # erst den Poll-Thread stoppen …
        controller.close()  # … dann Sensoren/EC/MQTT/BLE aufräumen


if __name__ == "__main__":
    raise SystemExit(main())
