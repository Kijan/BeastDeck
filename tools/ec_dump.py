# SPDX-License-Identifier: GPL-3.0-or-later
"""EC-RAM-Bereiche hex-dumpen – NUR LESEND. Braucht Adminrechte.

Aufrufe:
    python tools/ec_dump.py                          # Standard-Bereiche
    python tools/ec_dump.py --range 0400 04ff        # eigener Bereich (hex)
    python tools/ec_dump.py --diff 10                # 2 Snapshots im Abstand
                                                     # von 10 s, zeigt nur
                                                     # geänderte Bytes

Tipp für die Kühler-Suche: --diff nutzen und zwischen den Snapshots am
Kühler etwas ändern (Pumpe umschalten, Lüfter hoch) – was sich im EC
bewegt, gehört vermutlich dazu.

Standard-Bereiche (Uniwill-Familie, aus tuxedo-drivers bekannt belegt):
    0x0400-0x04FF   Temperaturen, Akku (Zyklen, XIF)
    0x0700-0x07FF   Features, Profile, LC-Spiegelregister, ROM-ID
    0x1800-0x181F   Lüfter-Duty, Tastatur-Backlight
"""
import argparse
import sys
import time

DEFAULT_RANGES = [(0x0400, 0x04FF), (0x0700, 0x07FF), (0x1800, 0x181F)]


def snapshot(uw, ranges):
    data = {}
    for start, end in ranges:
        for addr in range(start, end + 1):
            try:
                data[addr] = uw.ec_read(addr)
            except Exception:
                data[addr] = None
    return data


def hexdump(data, ranges):
    for start, end in ranges:
        print(f"\n-- 0x{start:04X}..0x{end:04X} --")
        base = start & ~0xF
        for row in range(base, end + 1, 16):
            cells, ascii_ = [], []
            for a in range(row, row + 16):
                if a < start or a > end:
                    cells.append("  ")
                    ascii_.append(" ")
                    continue
                v = data.get(a)
                cells.append("??" if v is None else f"{v:02x}")
                ascii_.append(chr(v) if v is not None and 32 <= v < 127 else ".")
            print(f"0x{row:04X}  {' '.join(cells)}  |{''.join(ascii_)}|")


def main() -> int:
    if sys.platform != "win32":
        print("Nur unter Windows sinnvoll.")
        return 1

    ap = argparse.ArgumentParser(description="EC-RAM-Dump (nur lesend)")
    ap.add_argument("--range", nargs=2, metavar=("START", "END"), action="append",
                    help="Bereich in hex, z.B. --range 0400 04ff (mehrfach möglich)")
    ap.add_argument("--diff", type=float, metavar="SEK",
                    help="zweiten Snapshot nach SEK Sekunden, nur Änderungen zeigen")
    ap.add_argument("--watch", metavar="ADDR",
                    help="eine Adresse (hex) fortlaufend lesen, Strg+C beendet")
    ap.add_argument("--word", action="store_true",
                    help="bei --watch: 16 Bit lesen (ADDR = Low-, ADDR+1 = High-Byte)")
    ap.add_argument("--interval", type=float, default=1.0,
                    help="bei --watch: Abstand in Sekunden (Standard 1.0)")
    args = ap.parse_args()

    ranges = ([(int(a, 16), int(b, 16)) for a, b in args.range]
              if args.range else DEFAULT_RANGES)
    n = sum(e - s + 1 for s, e in ranges)

    sys.path.insert(0, ".")
    from beastdeck.uniwill import _UniwillWmi

    try:
        uw = _UniwillWmi()
    except Exception as exc:
        print(f"Uniwill-WMI nicht initialisierbar: {exc}")
        if "80041003" in str(exc):
            print("-> Zugriff verweigert: bitte als Administrator ausführen.")
        return 1

    if args.watch:
        addr = int(args.watch, 16)
        if args.word:
            print(f"Beobachte 0x{addr:04X}+0x{addr+1:04X} – Strg+C beendet.")
            print("  Rohbytes + beide Endian-Deutungen; '~' = zerrissene Lesung verworfen")
        else:
            print(f"Beobachte 0x{addr:04X} – Strg+C beendet.")
        try:
            while True:
                ts = time.strftime('%H:%M:%S')
                if not args.word:
                    print(f"{ts}  0x{addr:04X} = {uw.ec_read(addr)}")
                    time.sleep(args.interval)
                    continue
                # Konsistente 16-Bit-Lesung: b0,b1,b0' – nur gültig, wenn b0==b0'
                # (sonst hat sich der Wert zwischen den zwei EC-Zugriffen geändert).
                b0 = uw.ec_read(addr)
                b1 = uw.ec_read(addr + 1)
                b0b = uw.ec_read(addr)
                if b0 is None or b1 is None:
                    print(f"{ts}  Lesefehler"); time.sleep(args.interval); continue
                torn = (b0 != b0b)
                be = (b0 << 8) | b1   # BYTE1 = High (laut GCUService)
                le = b0 | (b1 << 8)   # zum Vergleich
                flag = " ~zerrissen" if torn else ""
                print(f"{ts}  [{b0:3d} {b1:3d}]  BE={be:5d}  LE={le:5d}{flag}")
                time.sleep(args.interval)
        except KeyboardInterrupt:
            pass
        return 0

    print(f"{time.strftime('%H:%M:%S')}  Snapshot 1 startet ({n} Bytes) …")
    t0 = time.monotonic()
    snap1 = snapshot(uw, ranges)
    dauer = time.monotonic() - t0
    print(f"{time.strftime('%H:%M:%S')}  Snapshot 1 fertig ({dauer:.1f} s).")

    if args.diff is None:
        hexdump(snap1, ranges)
        return 0

    print(f"{time.strftime('%H:%M:%S')}  Warte {args.diff:.0f} s – "
          f"JETZT am Kühler/Laptop etwas ändern …")
    time.sleep(args.diff)
    print(f"{time.strftime('%H:%M:%S')}  Snapshot 2 startet "
          f"(dauert wieder ~{dauer:.0f} s – Zustand am besten so lange halten) …")
    snap2 = snapshot(uw, ranges)
    print(f"{time.strftime('%H:%M:%S')}  Snapshot 2 fertig.")
    print("\n== Geänderte Bytes ==")
    changed = 0
    for addr in sorted(snap1):
        a, b = snap1[addr], snap2.get(addr)
        if a != b:
            print(f"  0x{addr:04X}: {a!r} -> {b!r}")
            changed += 1
    print(f"({changed} Änderungen)" if changed else "(keine Änderungen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
