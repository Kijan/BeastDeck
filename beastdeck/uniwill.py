# SPDX-License-Identifier: GPL-3.0-or-later
# EC-Zugriffsweg und Registeradressen aus tuxedo-cc-wmi / tuxedo-drivers
# (GPL, TUXEDO Computers GmbH) übernommen.
"""Uniwill/Tongfang-EC lesen über die ACPI-WMI-Schnittstelle – NUR LESEND.

Der Clou: Es braucht KEINEN Ring0-Treiber (WinRing0/inpoutx64). Das ACPI-BIOS
der Uniwill-Geräte exponiert eine WMI-Methode (GUID ABBC0F6F-...-C90629100000,
Method-ID 4), über die EC-RAM gelesen werden kann – derselbe Weg, den das
offizielle Control Center (GCUService) und die TUXEDO-Treiber (im WMI-Modus)
nutzen.

Aufbau des Eingabepuffers (40 Bytes, aus tuxedo-cc-wmi tongfang_wmi.h):
  byte[0] = Adresse low, byte[1] = Adresse high
  byte[2] = Daten low,   byte[3] = Daten high   (für uns immer 0 – nur lesen!)
  byte[5] = 1 -> LESEN   (0 wäre Schreiben; ein Schreibpfad ist hier bewusst
                          NICHT implementiert)
Antwortpuffer: byte[0] = Daten low, byte[1] = Daten high.

Registeradressen (Uniwill-Familie, aus tuxedo-cc-wmi):
  0x043E  CPU-/Fan1-Temperatur in °C (direkt)
  0x044F  GPU-/Fan2-Temperatur in °C
  0x1804  Lüfter-1-Duty, 0..200 (0xC8 = 100 %)
  0x1809  Lüfter-2-Duty, 0..200
  0x0740  Barebone-ID (zur Identifikation/Logging)
"""
from __future__ import annotations

import logging
from typing import Optional

from .winsensors import WmiReader

log = logging.getLogger(__name__)

# GUID der Uniwill-Management-Schnittstelle "BC" (EC-RAM-Zugriff)
UNIWILL_EC_GUID = "abbc0f6f-8ea1-11d1-00a0-c90629100000"
EC_METHOD_ID = 4

REG_CPU_TEMP = 0x043E
REG_GPU_TEMP = 0x044F
REG_FAN1_DUTY = 0x1804
REG_FAN2_DUTY = 0x1809
REG_BAREBONE_ID = 0x0740

# Lüfter-Drehzahl (RPM), 16-bit, BYTE1 = High. Namen + Adressen stammen aus
# GCUService.exe (ADDR_EC_MAIN_FAN_RPM_BYTE1/2 etc.), auf diesem Gerät als
# echtes RPM verifiziert (idle ~1560, Last bis ~3000).
# "MAIN"/"SECOND" = die zwei Laptop-Lüfter (links/rechts), NICHT fest CPU/GPU.
REG_FAN1_RPM_HI = 0x0464   # Lüfter 1 (GCUService: MAIN)
REG_FAN1_RPM_LO = 0x0465
REG_FAN2_RPM_HI = 0x046C   # Lüfter 2 (GCUService: SECOND; Low liegt bei 0x046B!)
REG_FAN2_RPM_LO = 0x046B

FAN_RPM_MAX = 10000  # Plausibilitätsgrenze
FAN_DUTY_MAX = 200  # 0xC8 = 100 % (NB02_FAN_SPEED_MAX in tuxedo-drivers)


# --------------------------------------------------------------------------- #
# Reine Funktionen (ohne Windows testbar)
# --------------------------------------------------------------------------- #
def fan_raw_to_percent(raw: Optional[int]) -> Optional[float]:
    """EC-Lüfter-Duty (0..200) in Prozent. 0xFF u.ä. gelten als ungültig."""
    if raw is None or raw < 0 or raw > FAN_DUTY_MAX:
        return None
    return round(raw * 100.0 / FAN_DUTY_MAX, 1)


def plausible_temp(t: Optional[int]) -> bool:
    """Grober Sanity-Check: EC-Temperatur muss wie eine Temperatur aussehen.
    0x00/0xFF deuten auf ein falsches Register oder kaputtes Lesen hin."""
    return t is not None and 5 <= t <= 110


# --------------------------------------------------------------------------- #
# WMI-Unterbau
# --------------------------------------------------------------------------- #
class _UniwillWmi:
    """Findet die ACPI-WMI-Klasse zur Uniwill-GUID und führt EC-Lesungen aus.

    Die Klassen-/Methodennamen stehen im ACPI-BMOF des BIOS und sind je nach
    Gerät unterschiedlich benannt – deshalb wird über die GUID-Qualifier
    gesucht statt über einen festen Namen.
    """

    def __init__(self) -> None:
        import win32com.client  # kommt mit pywin32 (Abhängigkeit von `wmi`)

        locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
        self._svc = locator.ConnectServer(".", "root\\WMI")
        self._cls = None
        self._method_name: Optional[str] = None
        self._instance = None

        for cls in self._svc.SubclassesOf():
            try:
                guid = str(cls.Qualifiers_("guid").Value)
            except Exception:  # noqa: BLE001 – Klassen ohne guid-Qualifier
                continue
            if guid.strip("{}").lower() != UNIWILL_EC_GUID:
                continue
            for m in cls.Methods_:
                try:
                    mid = int(m.Qualifiers_("WmiMethodId").Value)
                except Exception:  # noqa: BLE001
                    continue
                if mid == EC_METHOD_ID:
                    self._cls = cls
                    self._method_name = m.Name
                    break
            if self._cls is not None:
                break

        if self._cls is None:
            raise RuntimeError(
                "keine WMI-Klasse mit Uniwill-GUID ABBC0F6F/MethodId 4 in root\\WMI"
            )

        try:
            for inst in self._svc.InstancesOf(self._cls.Path_.Class):
                self._instance = inst
                break
        except Exception as exc:  # noqa: BLE001
            if "80041003" in str(exc):
                raise RuntimeError(
                    "Zugriff verweigert (WBEM_E_ACCESS_DENIED) – die ACPI-WMI-"
                    "Methode braucht Adminrechte. BeastDeck als Administrator "
                    "starten, dann liefert der EC CPU-Temp und Lüfter-Duty."
                ) from exc
            raise
        if self._instance is None:
            raise RuntimeError(f"keine Instanz von {self._cls.Path_.Class}")

        log.debug(
            "Uniwill-WMI: Klasse %s, Methode %s",
            self._cls.Path_.Class, self._method_name,
        )

    def describe_method(self) -> str:
        """Signatur der Methode (Parameter, CIM-Typen) – für Diagnose."""
        method = self._cls.Methods_(self._method_name)
        parts = [f"{self._cls.Path_.Class}.{self._method_name}"]
        for direction, params in (("in", method.InParameters),
                                  ("out", method.OutParameters)):
            if params is None:
                continue
            for p in params.Properties_:
                parts.append(
                    f"{direction}:{p.Name} cim={p.CIMType} array={p.IsArray}"
                )
        return "  ".join(parts)

    @staticmethod
    def _build_payload(addr: int, cim: int, is_array: bool):
        """Eingabepuffer im Typ bauen, den das BIOS-MOF deklariert.

        Logisches Layout (aus tuxedo-cc-wmi): byte[0/1] = Adresse low/high,
        byte[2/3] = Daten (0 – wir lesen nur), byte[5] = 1 -> READ.
        CIM-Typen: 17 = uint8, 18 = uint16, 19/3 = (u)int32, 21 = uint64.
        """
        b = [0] * 8
        b[0], b[1], b[5] = addr & 0xFF, (addr >> 8) & 0xFF, 0x01
        if is_array and cim == 17:                       # uint8[] -> 40 Bytes
            return b + [0] * 32
        if is_array and cim == 18:                       # uint16[] -> 20 Words
            return [b[0] | b[1] << 8, b[2] | b[3] << 8, b[4] | b[5] << 8] + [0] * 17
        if is_array and cim in (3, 19):                  # uint32[] -> 10 DWords
            d0 = b[0] | b[1] << 8 | b[2] << 16 | b[3] << 24
            d1 = b[4] | b[5] << 8 | b[6] << 16 | b[7] << 24
            return [d0, d1] + [0] * 8
        if not is_array and cim == 21:                   # einzelner uint64
            # Die 8 logischen Bytes ergeben GENAU einen 64-Bit-Wert; das
            # READ-Flag (Byte 5) landet in Bit 40. Ohne dieses Flag echot
            # das BIOS nur die Adresse zurück (gemessen auf dem GY6).
            val = 0
            for i, byte in enumerate(b):
                val |= byte << (8 * i)
            return val
        if not is_array and cim in (3, 19):              # einzelner uint32
            # Nur 4 Bytes -> das READ-Flag passt nicht rein. Vermutlich
            # funktionsunfähig, aber besser als gar kein Versuch.
            return b[0] | b[1] << 8 | b[2] << 16 | b[3] << 24
        return None

    def ec_read(self, addr: int) -> Optional[int]:
        """Ein Byte aus dem EC-RAM lesen. Kein Schreibpfad – bewusst."""
        method = self._cls.Methods_(self._method_name)
        in_params = method.InParameters.SpawnInstance_()
        prop = None
        for p in in_params.Properties_:
            prop = p
            break
        if prop is None:
            return None

        payload = self._build_payload(addr, int(prop.CIMType), bool(prop.IsArray))
        if payload is None:
            log.debug(
                "Uniwill-WMI: unbekannter Parametertyp (cim=%s, array=%s)",
                prop.CIMType, prop.IsArray,
            )
            return None
        # WMI-Eigenheit: uint64 wird in COM als String übergeben.
        if not bool(prop.IsArray) and int(prop.CIMType) == 21:
            payload = str(payload)
        in_params.Properties_(prop.Name).Value = payload

        out = self._instance.ExecMethod_(self._method_name, in_params)
        for p in out.Properties_:
            v = p.Value
            if isinstance(v, (list, tuple)) and v:
                # Erstes Element enthält data_low (egal wie breit getypt).
                return int(v[0]) & 0xFF
            if isinstance(v, int):
                return v & 0xFF
        return None


# --------------------------------------------------------------------------- #
# Reader
# --------------------------------------------------------------------------- #
class UniwillEcReader(WmiReader):
    """CPU-Temp und Laptop-Lüfter-Duty direkt aus dem EC (via ACPI-WMI).

    Akku und Pack-Spannung kommen weiter aus der Basisklasse (kernel32/WMI).
    Wirft im Konstruktor, wenn die Schnittstelle fehlt oder Unsinn liefert –
    get_ec_reader() fällt dann auf den einfachen WmiReader zurück.
    """

    def __init__(self) -> None:
        super().__init__()  # CoInitialize + Akku/Spannung-Unterbau
        self._uw = _UniwillWmi()

        # Plausibilitätscheck, bevor wir dem Interface trauen.
        t = self._uw.ec_read(REG_CPU_TEMP)
        t_gpu = self._uw.ec_read(REG_GPU_TEMP)
        # Echo-Falle: Wenn das READ-Flag nicht ankommt, gibt das BIOS nur das
        # Adress-Low-Byte zurück – und 0x3E "sieht aus wie" 62 °C. Beide
        # Register gleichzeitig als Echo -> sicher kein echter Messwert.
        if t == (REG_CPU_TEMP & 0xFF) and t_gpu == (REG_GPU_TEMP & 0xFF):
            raise RuntimeError(
                "EC echot nur die Registeradresse zurück (READ-Flag kommt "
                "nicht an) – Werte wären Schein-Messwerte"
            )
        if not plausible_temp(t):
            raise RuntimeError(
                f"EC-Testlesung unplausibel (CPU-Temp-Register 0x043E = {t!r})"
            )
        barebone = self._uw.ec_read(REG_BAREBONE_ID)
        log.info(
            "Uniwill-EC-Reader aktiv: CPU %d °C, Barebone-ID 0x%02X "
            "(ACPI-WMI, kein Ring0-Treiber).",
            t, barebone if barebone is not None else 0,
        )

    def read_cpu_temp_c(self) -> Optional[float]:
        try:
            t = self._uw.ec_read(REG_CPU_TEMP)
            return float(t) if plausible_temp(t) else None
        except Exception as exc:  # noqa: BLE001
            log.debug("EC-CPU-Temp-Lesefehler: %s", exc)
            return None

    def read_fan_duty_percent(self) -> Optional[float]:
        try:
            return fan_raw_to_percent(self._uw.ec_read(REG_FAN1_DUTY))
        except Exception as exc:  # noqa: BLE001
            log.debug("EC-Lüfter-Lesefehler: %s", exc)
            return None

    def _read_fan_rpm(self, hi_addr: int, lo_addr: int) -> Optional[int]:
        """16-bit-RPM konsistent lesen (High/Low sind zwei EC-Zugriffe).

        Da die zwei Bytes nicht atomar gelesen werden, kann sich der Wert
        dazwischen ändern („zerrissene" Lesung). Wir lesen High, Low, High
        erneut und akzeptieren nur, wenn das High-Byte stabil blieb – sonst
        bis zu 2× wiederholen.
        """
        for _ in range(3):
            hi = self._uw.ec_read(hi_addr)
            lo = self._uw.ec_read(lo_addr)
            hi2 = self._uw.ec_read(hi_addr)
            if hi is None or lo is None:
                return None
            if hi == hi2:
                rpm = (hi << 8) | lo
                return rpm if 0 <= rpm <= FAN_RPM_MAX else None
        return None  # dauerhaft instabil (sehr schnelle Laständerung)

    def read_fan1_rpm(self) -> Optional[int]:
        """Drehzahl Laptop-Lüfter 1 (RPM)."""
        try:
            return self._read_fan_rpm(REG_FAN1_RPM_HI, REG_FAN1_RPM_LO)
        except Exception as exc:  # noqa: BLE001
            log.debug("EC-RPM-Lesefehler: %s", exc)
            return None

    def read_fan2_rpm(self) -> Optional[int]:
        """Drehzahl Laptop-Lüfter 2 (RPM)."""
        try:
            return self._read_fan_rpm(REG_FAN2_RPM_HI, REG_FAN2_RPM_LO)
        except Exception as exc:  # noqa: BLE001
            log.debug("EC-RPM-Lesefehler: %s", exc)
            return None
