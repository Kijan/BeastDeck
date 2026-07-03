"""PySide6-Frontend: Hauptfenster + Tray, Live-Telemetrie und Kühlersteuerung."""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .config import AppConfig
from .controller import Controller
from .models import (
    FAN_STEPS, LED_MODE_LABELS, LedMode, PUMP_DISPLAY_ORDER, PumpVoltage, Telemetry,
)

log = logging.getLogger(__name__)

# --- BeastDeck-Farbpalette (identisch zu KDeck) ----------------------------- #
PRIMARY = "#8b1a1a"      # dunkles Rot – Hauptakzent
PRIMARY_HOV = "#a52525"  # etwas heller (Hover)
PRIMARY_DIM = "#2d0808"  # sehr dunkel (deaktiviert/inaktiv)
FLASH = "#e83030"        # helles Rot (aktiver Zustand / Live-Press)

APP_QSS = f"""
QGroupBox {{
    border: 1px solid {PRIMARY_DIM};
    border-radius: 6px;
    margin-top: 8px;
    font-weight: bold;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
    color: {PRIMARY_HOV};
}}
QPushButton {{
    border: 1px solid {PRIMARY};
    border-radius: 4px;
    padding: 4px 10px;
}}
QPushButton:hover {{ background: {PRIMARY_HOV}; color: white; }}
QPushButton:pressed {{ background: {FLASH}; color: white; }}
QPushButton:checked {{ background: {PRIMARY}; color: white; }}
QPushButton:disabled {{ color: gray; border-color: {PRIMARY_DIM}; }}
QComboBox {{ border: 1px solid {PRIMARY}; border-radius: 4px; padding: 3px 6px; }}
QSlider::groove:horizontal {{ height: 4px; background: {PRIMARY_DIM}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {PRIMARY}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {FLASH}; width: 14px; margin: -6px 0; border-radius: 7px;
}}
"""


def _fmt(value, unit: str) -> str:
    return "n/a" if value is None else f"{value:.0f} {unit}".strip()


def _make_tray_icon() -> QIcon:
    """Icon: dunkelroter Kreis (KDeck-PRIMARY) mit schwarzem B."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(PRIMARY))
    p.drawEllipse(4, 4, 56, 56)
    p.setPen(QColor("black"))
    font = p.font()
    font.setBold(True)
    font.setPixelSize(36)
    p.setFont(font)
    p.drawText(pix.rect(), Qt.AlignCenter, "B")
    p.end()
    return QIcon(pix)


class PollThread(QThread):
    """Führt controller.poll() außerhalb des UI-Threads aus.

    WMI-Abfragen können 50–500 ms blockieren – im UI-Thread würde das die
    Oberfläche alle poll_interval_s ruckeln lassen. Das Ergebnis kommt per
    Signal (automatisch queued) zurück in den Mainthread.
    """

    telemetry = Signal(object)  # Telemetry

    def __init__(self, controller: Controller, interval_s: float, parent=None) -> None:
        super().__init__(parent)
        self._ctrl = controller
        self._interval = max(0.5, float(interval_s))
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                t = self._ctrl.poll()
                self.telemetry.emit(t)
            except Exception:  # noqa: BLE001
                log.exception("Poll fehlgeschlagen")
            self._stop.wait(self._interval)

    def stop(self) -> None:
        self._stop.set()
        self.wait(5000)


class MainWindow(QMainWindow):
    def __init__(self, cfg: AppConfig, controller: Controller) -> None:
        super().__init__()
        self.cfg = cfg
        self.ctrl = controller
        self.setWindowTitle("BeastDeck")
        self.setMinimumWidth(380)

        self._value_labels: dict[str, QLabel] = {}
        self._connecting = False   # laufender Verbindungsversuch (UI-Sperre)
        # RGB-Zustand getrennt pro Ziel (Tank / Lüfter), Start: Rot
        self._tank_color = (255, 0, 0)
        self._tank_mode = LedMode.STATIC
        self._fan_color = (255, 0, 0)
        self._fan_mode = LedMode.STATIC
        self._controls_on = False
        self.setStyleSheet(APP_QSS)
        self._build_ui()
        self._build_tray()

        self._poll_thread = PollThread(controller, cfg.poll_interval_s, self)
        self._poll_thread.telemetry.connect(self._on_telemetry)
        self._poll_thread.start()

        if cfg.cooler.auto_connect:
            self._on_connect()

    # -- UI-Aufbau ---------------------------------------------------------- #
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)

        # Verbindungszeile
        conn = QHBoxLayout()
        self.status_lbl = QLabel("● getrennt")
        self.status_lbl.setStyleSheet("color:#c0392b;")
        self.connect_btn = QPushButton("Verbinden")
        self.connect_btn.clicked.connect(self._on_connect)
        self.disconnect_btn = QPushButton("Trennen")
        self.disconnect_btn.clicked.connect(self._on_disconnect)
        self.disconnect_btn.setEnabled(False)
        conn.addWidget(self.status_lbl, 1)
        conn.addWidget(self.connect_btn)
        conn.addWidget(self.disconnect_btn)
        root.addLayout(conn)

        # Telemetrie
        tele = QGroupBox("Telemetrie")
        grid = QGridLayout(tele)
        # Kopfzeile für die Min/Max-Spalten (wie HWiNFO)
        self._minmax_header = QLabel("min / max")
        self._minmax_header.setStyleSheet("color:gray; font-size:11px;")
        grid.addWidget(self._minmax_header, 0, 2, alignment=Qt.AlignRight)
        rows = [
            ("cpu_temp_c", "CPU"), ("gpu_temp_c", "GPU"),
            ("battery_percent", "Akku"), ("pack_voltage_v", "Pack-Spannung"),
            ("fan_duty_percent", "Lüfter-Duty"),
            ("fan1_rpm", "Lüfter 1"), ("fan2_rpm", "Lüfter 2"),
        ]
        self._minmax_labels: dict[str, QLabel] = {}
        for i, (key, label) in enumerate(rows, start=1):
            grid.addWidget(QLabel(f"{label}:"), i, 0)
            val = QLabel("n/a")
            val.setStyleSheet("font-family:'Consolas',monospace;")
            grid.addWidget(val, i, 1, alignment=Qt.AlignRight)
            self._value_labels[key] = val
            mm = QLabel("")
            mm.setStyleSheet("color:gray; font-family:'Consolas',monospace; font-size:11px;")
            grid.addWidget(mm, i, 2, alignment=Qt.AlignRight)
            self._minmax_labels[key] = mm
        # Durchfluss-Status (aus dem Meter-State des Kühlers, nicht aus Telemetry)
        flow_row = len(rows) + 1
        grid.addWidget(QLabel("Durchfluss:"), flow_row, 0)
        self._flow_lbl = QLabel("n/a")
        self._flow_lbl.setStyleSheet("font-family:'Consolas',monospace;")
        grid.addWidget(self._flow_lbl, flow_row, 1, alignment=Qt.AlignRight)
        grid.setColumnStretch(1, 1)
        root.addWidget(tele)

        # Min/Max-Speicher pro Kennwert (Session)
        self._minmax: dict[str, tuple] = {}
        self._show_minmax = getattr(self.cfg, "show_min_max", True)
        self._minmax_header.setVisible(self._show_minmax)

        # Pumpe: Spannungsstufen (7 V = leiseste Stufe) + Entlüften
        pump = QGroupBox("Pumpe")
        pcol = QVBoxLayout(pump)
        prow = QHBoxLayout()
        self.pump_group = QButtonGroup(self)
        for v in PUMP_DISPLAY_ORDER:
            btn = QPushButton(f"{v.volts} V")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, vv=v: self._on_pump(vv))
            self.pump_group.addButton(btn, v.volts)
            prow.addWidget(btn)
        pcol.addLayout(prow)
        self.prime_btn = QPushButton("Entlüften / Befüllen (~68 s)")
        self.prime_btn.clicked.connect(self._on_prime)
        pcol.addWidget(self.prime_btn)
        root.addWidget(pump)

        # Kühler-Lüfter: Stufen als Buttons (konsistent zur Pumpe)
        fan = QGroupBox("Kühler-Lüfter")
        frow = QHBoxLayout(fan)
        self.fan_group = QButtonGroup(self)
        for p in FAN_STEPS:
            btn = QPushButton(f"{p} %")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, pp=p: self._on_fan(pp))
            self.fan_group.addButton(btn, p)
            frow.addWidget(btn)
        root.addWidget(fan)

        # RGB-Beleuchtung: Master-Schalter + je eine Zeile für Tank und Lüfter
        rgb = QGroupBox("RGB-Beleuchtung")
        rcol = QVBoxLayout(rgb)

        # Master-Zeile: An/Aus + "beide zusammen"
        top = QHBoxLayout()
        self.rgb_master = QPushButton("Beleuchtung an")
        self.rgb_master.setCheckable(True)
        self.rgb_master.toggled.connect(self._on_rgb_master)
        top.addWidget(self.rgb_master, 1)
        self.rgb_link_cb = QCheckBox("Synchron")
        self.rgb_link_cb.setChecked(True)
        self.rgb_link_cb.toggled.connect(self._on_rgb_link)
        top.addWidget(self.rgb_link_cb)
        rcol.addLayout(top)

        # Je eine vollständige Steuerzeile pro Ziel
        self.tank_widgets = self._build_led_row(rcol, "Tank", "tank")
        self.fan_widgets = self._build_led_row(rcol, "Lüfter", "fan")
        root.addWidget(rgb)

        self.setCentralWidget(central)
        self._set_controls_enabled(False)

    def _build_led_row(self, parent_layout, label: str, target: str) -> dict:
        """Eine RGB-Steuerzeile (Label + Modus + Farbe + Vorschau) für ein Ziel."""
        row = QHBoxLayout()
        lbl = QLabel(f"{label}:")
        lbl.setMinimumWidth(48)
        row.addWidget(lbl)
        mode = QComboBox()
        for m, mlabel in LED_MODE_LABELS:
            mode.addItem(mlabel, int(m))
        mode.currentIndexChanged.connect(lambda _i, t=target: self._on_led_mode(t))
        row.addWidget(mode, 1)
        color_btn = QPushButton("Farbe…")
        color_btn.clicked.connect(lambda _=False, t=target: self._on_led_color(t))
        row.addWidget(color_btn)
        swatch = QLabel()
        swatch.setFixedSize(20, 20)
        row.addWidget(swatch)
        parent_layout.addLayout(row)
        widgets = {"label": lbl, "mode": mode, "color_btn": color_btn, "swatch": swatch}
        self._update_swatch(target, widgets)
        return widgets

    def _led_color(self, target: str):
        return self._tank_color if target == "tank" else self._fan_color

    def _led_mode(self, target: str) -> LedMode:
        return self._tank_mode if target == "tank" else self._fan_mode

    def _update_swatch(self, target: str, widgets: dict) -> None:
        r, g, b = self._led_color(target)
        widgets["swatch"].setStyleSheet(
            f"background: rgb({r},{g},{b}); border: 1px solid {PRIMARY_DIM};"
        )

    def _build_tray(self) -> None:
        icon = _make_tray_icon()
        self.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("BeastDeck")
        menu = QMenu()
        show = QAction("Fenster zeigen", self)
        show.triggered.connect(self.showNormal)
        reset_mm = QAction("Min/Max zurücksetzen", self)
        reset_mm.triggered.connect(self._reset_minmax)
        toggle_mm = QAction("Min/Max anzeigen", self)
        toggle_mm.setCheckable(True)
        toggle_mm.setChecked(getattr(self.cfg, "show_min_max", True))
        toggle_mm.toggled.connect(self._toggle_minmax)
        probe = QAction("Kühler abfragen (experimentell)", self)
        probe.triggered.connect(self._on_query_telemetry)
        quit_a = QAction("Beenden", self)
        quit_a.triggered.connect(QApplication.quit)
        menu.addAction(show)
        menu.addSeparator()
        menu.addAction(toggle_mm)
        menu.addAction(reset_mm)
        menu.addAction(probe)
        menu.addSeparator()
        menu.addAction(quit_a)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self.showNormal() if r == QSystemTrayIcon.Trigger else None
        )
        self.tray.show()

    # -- Aktionen ----------------------------------------------------------- #
    def _set_controls_enabled(self, on: bool) -> None:
        self._controls_on = on
        for b in self.pump_group.buttons():
            b.setEnabled(on)
        for b in self.fan_group.buttons():
            b.setEnabled(on)
        self.rgb_master.setEnabled(on)
        self.rgb_link_cb.setEnabled(on)
        for w in self.tank_widgets.values():
            w.setEnabled(on)
        self._update_fan_row_enabled()

    def _update_fan_row_enabled(self) -> None:
        # Lüfter-Zeile aus, wenn "beide zusammen" aktiv (Tank steuert dann beides)
        enable = self._controls_on and not self.rgb_link_cb.isChecked()
        for w in self.fan_widgets.values():
            w.setEnabled(enable)

    def _on_connect(self) -> None:
        if self._connecting:
            return  # es läuft schon ein Versuch – keinen zweiten starten
        self._connecting = True
        self.connect_btn.setEnabled(False)
        fut = self.ctrl.cooler.connect()
        fut.add_done_callback(lambda f: self._after_connect(f))

    def _after_connect(self, fut) -> None:
        # Läuft im BLE-Thread; nur das Flag setzen und loggen. Die Anzeige
        # zieht der nächste Telemetrie-Tick im Mainthread nach.
        self._connecting = False
        try:
            fut.result()
        except Exception as exc:  # noqa: BLE001
            log.warning("Verbinden fehlgeschlagen: %s", exc)

    def _on_disconnect(self) -> None:
        self.ctrl.cooler.disconnect()

    def _on_pump(self, v: PumpVoltage) -> None:
        self.ctrl.cooler.set_pump(v)  # Standard-Duty (Pumpe reagiert nur auf Spannung)

    def _on_query_telemetry(self) -> None:
        # Sendet 0x30/0x32 an den Kühler; Antworten erscheinen als "RX"-Zeilen
        # in der Konsole (siehe Log). Rein lesend/experimentell.
        self.ctrl.cooler.query_telemetry()

    def _on_prime(self) -> None:
        ans = QMessageBox.question(
            self, "Entlüften / Befüllen",
            "Die Entlüftungssequenz läuft ~68 Sekunden. Die Pumpe schaltet dabei "
            "mehrfach an/aus (8 V, volle Leistung), um Luft aus dem Kreislauf zu "
            "drücken. Solange keine anderen Bedienungen.\n\nJetzt starten?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self.prime_btn.setEnabled(False)
            self.ctrl.cooler.prime()

    def _on_fan(self, percent: int) -> None:
        self.ctrl.cooler.set_fan(int(percent))

    # -- RGB ---------------------------------------------------------------- #
    def _on_rgb_master(self, on: bool) -> None:
        self.rgb_master.setText("Beleuchtung an" if on else "Beleuchtung aus")
        self._apply_rgb()

    def _on_rgb_link(self, _linked: bool) -> None:
        self._update_fan_row_enabled()
        self._apply_rgb()

    def _on_led_mode(self, target: str) -> None:
        combo = self.tank_widgets["mode"] if target == "tank" else self.fan_widgets["mode"]
        m = LedMode(combo.currentData())
        if target == "tank":
            self._tank_mode = m
        else:
            self._fan_mode = m
        self._apply_rgb()

    def _on_led_color(self, target: str) -> None:
        cur = self._led_color(target)
        col = QColorDialog.getColor(QColor(*cur), self, "RGB-Farbe wählen")
        if not col.isValid():
            return
        rgbv = (col.red(), col.green(), col.blue())
        widgets = self.tank_widgets if target == "tank" else self.fan_widgets
        if target == "tank":
            self._tank_color = rgbv
        else:
            self._fan_color = rgbv
        self._update_swatch(target, widgets)
        self._apply_rgb()

    def _send_one(self, target: str, color, mode: LedMode, on: bool) -> None:
        # Bei Statisch kurz aus/an: erzwingt volle Helligkeit statt gedimmtem
        # Reststand aus dem Atmen-Modus.
        static = mode == LedMode.STATIC
        m = int(mode)
        if target == "tank":
            if on and static:
                self.ctrl.cooler.set_rgb(False)
            self.ctrl.cooler.set_rgb(on, color, m)
        else:
            if on and static:
                self.ctrl.cooler.set_fan_led(False)
            self.ctrl.cooler.set_fan_led(on, color, m)

    def _mirror_tank_to_fan(self) -> None:
        """Synchron-Modus: Lüfter übernimmt Farbe + Modus vom Tank – auch in
        der (ausgegrauten) Anzeige, nicht nur beim Senden."""
        self._fan_color = self._tank_color
        self._fan_mode = self._tank_mode
        self._update_swatch("fan", self.fan_widgets)
        combo = self.fan_widgets["mode"]
        idx = combo.findData(int(self._tank_mode))
        if idx >= 0 and idx != combo.currentIndex():
            combo.blockSignals(True)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    def _apply_rgb(self) -> None:
        on = self.rgb_master.isChecked()
        if self.rgb_link_cb.isChecked():
            self._mirror_tank_to_fan()  # Lüfter-Anzeige an Tank angleichen
        self._send_one("tank", self._tank_color, self._tank_mode, on)
        self._send_one("fan", self._fan_color, self._fan_mode, on)

    # -- Poll-Takt (Slot, läuft im Mainthread) -------------------------------- #
    def _on_telemetry(self, t: Telemetry) -> None:
        d = t.as_dict()
        units = {
            "cpu_temp_c": "°C", "gpu_temp_c": "°C",
            "battery_percent": "%", "pack_voltage_v": "V", "fan_duty_percent": "%",
            "fan1_rpm": "rpm", "fan2_rpm": "rpm",
        }
        for key, lbl in self._value_labels.items():
            v = d.get(key)
            if key == "pack_voltage_v" and v is not None:
                lbl.setText(f"{v:.2f} V")
            else:
                lbl.setText(_fmt(v, units.get(key, "")))
            self._update_minmax(key, v, units.get(key, ""))

        state = self.ctrl.cooler.state
        connected = state.connected
        # Durchfluss-Status anzeigen (Meter-State: 2 = OK, sonst Warnung)
        flow = state.water_flow_ok
        ms = state.meter_state
        if not connected or ms is None:
            self._flow_lbl.setText("n/a")
            self._flow_lbl.setStyleSheet("font-family:'Consolas',monospace; color:gray;")
        elif flow:
            self._flow_lbl.setText(f"OK ({ms})")
            self._flow_lbl.setStyleSheet("font-family:'Consolas',monospace; color:#27ae60;")
        else:
            self._flow_lbl.setText(f"⚠ Warnung ({ms})")
            self._flow_lbl.setStyleSheet("font-family:'Consolas',monospace; color:#e67e22;")
        priming = getattr(state, "priming", False)
        if priming:
            cyc = getattr(state, "prime_cycle", 0)
            self.status_lbl.setText(f"● Entlüften läuft … Zyklus {cyc}/8")
            self.status_lbl.setStyleSheet("color:#e67e22;")
        elif connected and state.water_flow_ok is False:
            self.status_lbl.setText("● verbunden – ⚠ Durchfluss prüfen")
            self.status_lbl.setStyleSheet("color:#e67e22;")
        elif not connected and self._connecting:
            self.status_lbl.setText("● verbinde …")
            self.status_lbl.setStyleSheet("color:#e67e22;")
        else:
            self.status_lbl.setText("● verbunden" if connected else "● getrennt")
            self.status_lbl.setStyleSheet(
                "color:#27ae60;" if connected else "color:#c0392b;"
            )
        self.connect_btn.setEnabled(not connected and not self._connecting)
        self.disconnect_btn.setEnabled(connected and not priming)
        # Während des Entlüftens alle Bedienelemente sperren
        self._set_controls_enabled(connected and not priming)
        self.prime_btn.setEnabled(connected and not priming)
        self._sync_controls(state)

    # -- Min/Max (Session, wie HWiNFO) -------------------------------------- #
    def _update_minmax(self, key: str, value, unit: str) -> None:
        mm_lbl = self._minmax_labels.get(key)
        if mm_lbl is None:
            return
        if not self._show_minmax:
            mm_lbl.setText("")
            return
        if value is not None:
            lo, hi = self._minmax.get(key, (value, value))
            lo, hi = min(lo, value), max(hi, value)
            self._minmax[key] = (lo, hi)
        if key in self._minmax:
            lo, hi = self._minmax[key]
            if key == "pack_voltage_v":
                mm_lbl.setText(f"{lo:.2f} / {hi:.2f}")
            else:
                mm_lbl.setText(f"{lo:.0f} / {hi:.0f}")

    def _reset_minmax(self) -> None:
        self._minmax.clear()
        for lbl in self._minmax_labels.values():
            lbl.setText("")

    def _toggle_minmax(self, on: bool) -> None:
        self._show_minmax = on
        self._minmax_header.setVisible(on)
        if not on:
            for lbl in self._minmax_labels.values():
                lbl.setText("")

    def _sync_controls(self, state) -> None:
        """Regler auf den ECHTEN Kühlerzustand setzen (z.B. 7 V/25 % nach dem
        Auto-Start beim Verbinden) – ohne dabei neue BLE-Befehle auszulösen."""
        if state.pump_voltage is not None:
            btn = self.pump_group.button(state.pump_voltage.volts)
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)  # löst clicked NICHT aus
        if state.fan_percent is not None:
            btn = self.fan_group.button(state.fan_percent)
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)
        if self.rgb_master.isChecked() != state.rgb_on:
            self.rgb_master.blockSignals(True)
            self.rgb_master.setChecked(state.rgb_on)
            self.rgb_master.setText("Beleuchtung an" if state.rgb_on else "Beleuchtung aus")
            self.rgb_master.blockSignals(False)

    # -- Lebenszyklus --------------------------------------------------------- #
    def shutdown(self) -> None:
        """Poll-Thread stoppen – vor controller.close() aufrufen."""
        self._poll_thread.stop()

    def closeEvent(self, event) -> None:
        # In den Tray minimieren statt beenden
        if self.tray.isVisible():
            self.hide()
            event.ignore()
