# SPDX-License-Identifier: GPL-3.0-or-later
"""Diagnose: Was gibt die Uniwill-ACPI-WMI-Schnittstelle auf diesem Gerät her?

Aufruf:  python tools/ec_probe.py
(Falls Zugriffsfehler kommen, einmal in einer Admin-PowerShell probieren.)

Listet alle root\\WMI-Klassen mit ABBC0F6x-GUIDs samt Methoden auf und
versucht dann Testlesungen der bekannten EC-Register. NUR LESEND.
"""
import sys

REGS = {
    "CPU-Temp (0x043E)":     0x043E,
    "GPU-Temp (0x044F)":     0x044F,
    "Fan1-Duty (0x1804)":    0x1804,
    "Fan2-Duty (0x1809)":    0x1809,
    "Barebone-ID (0x0740)":  0x0740,
    "LC-Enable (0x07C7)":    0x07C7,
    "LC-Fan-Duty (0x07E6)":  0x07E6,
    "LC-Pump-Volt (0x07E7)": 0x07E7,
}


def main() -> int:
    if sys.platform != "win32":
        print("Nur unter Windows sinnvoll.")
        return 1

    import win32com.client

    locator = win32com.client.Dispatch("WbemScripting.SWbemLocator")
    svc = locator.ConnectServer(".", "root\\WMI")

    print("== Klassen mit ABBC0F6x-GUID in root\\WMI ==")
    found = []
    for cls in svc.SubclassesOf():
        try:
            guid = str(cls.Qualifiers_("guid").Value).strip("{}").lower()
        except Exception:
            continue
        if guid.startswith("abbc0f"):
            methods = []
            for m in cls.Methods_:
                try:
                    mid = int(m.Qualifiers_("WmiMethodId").Value)
                except Exception:
                    mid = None
                methods.append(f"{m.Name} (WmiMethodId={mid})")
            print(f"  {cls.Path_.Class}  guid={guid}")
            for m in methods:
                print(f"      Methode: {m}")
            found.append((guid, cls))
    if not found:
        print("  KEINE gefunden – Schnittstelle fehlt oder braucht Adminrechte.")
        return 1

    print("\n== Testlesungen über beastdeck.uniwill ==")
    sys.path.insert(0, ".")
    from beastdeck.uniwill import _UniwillWmi, fan_raw_to_percent

    try:
        uw = _UniwillWmi()
    except Exception as exc:
        print(f"  _UniwillWmi nicht initialisierbar: {exc}")
        if "80041003" in str(exc):
            print("  -> 0x80041003 = Zugriff verweigert. Bitte in einer")
            print("     ADMIN-PowerShell erneut ausführen.")
        return 1

    try:
        print(f"  Methodensignatur: {uw.describe_method()}")
    except Exception as exc:
        print(f"  Signatur nicht lesbar: {exc}")

    for name, addr in REGS.items():
        try:
            v = uw.ec_read(addr)
            extra = ""
            if "Duty" in name and v is not None:
                extra = f"  (= {fan_raw_to_percent(v)} %)"
            if "0x07E" in name and v is not None:
                extra = f"  (valid-Bit: {bool(v & 0x80)}, Wert: {v & 0x7F})"
            print(f"  {name:24s} = {v!r}{extra}")
        except Exception as exc:
            print(f"  {name:24s} FEHLER: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
