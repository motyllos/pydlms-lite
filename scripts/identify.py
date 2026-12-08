#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
scripts/identify.py - nawiązanie połączenia i identyfikacja licznika (bez kluczy).

Przykłady:
  python3 scripts/identify.py --port /dev/ttyUSB0                  # HDLC przez głowicę / RS485
  python3 scripts/identify.py --port /dev/ttyUSB0 --mode-e         # port optyczny, IEC 62056-21 tryb E
  python3 scripts/identify.py --tcp 192.168.1.50:4001 --lg 12345678  # Landis+Gyr za konwerterem RS485-TCP
  python3 scripts/identify.py --tcp 192.168.1.50:4001 --physical 6678 --addr-size 4
  python3 scripts/identify.py --tcp 192.168.1.50:4001 --scan 12345678   # szukanie adresu (tylko SNRM)
  python3 scripts/identify.py --tcp 192.168.1.50:4001 --scan --range 1 16383 --pause 0   # pełny przegląd
  python3 scripts/identify.py --tcp 192.168.1.50:4001 --physical 9950 --retries 3 --max-info 32  # zakłócona linia

Każde uruchomienie zapisuje pełny log ramek do logs/identify_<data>.log.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import logging
import sys
import time
from datetime import datetime

from pydlms_lite import hdlc as H
from pydlms_lite.axdr import cosem_datetime_to_dt
from pydlms_lite.cli import (add_connection_args, describe_target, hint_for, make_client, make_transport,
                      resolve_args, setup_logging)
from pydlms_lite.client import DlmsError
from pydlms_lite.cosem import fmt_value
from pydlms_lite.transport import open_mode_e

# (opis, klasa, OBIS, atrybut) - obiekty identyfikacyjne zwykle dostępne dla klienta publicznego
IDENT_OBJECTS = [
    ("Logical Device Name", 1, "0-0:42.0.0.255", 2),
    ("Numer seryjny (Device ID 1)", 1, "0-0:96.1.0.255", 2),
    ("Device ID 2", 1, "0-0:96.1.1.255", 2),
    ("Wersja firmware (aktywna)", 1, "1-0:0.2.0.255", 2),
    ("Zegar", 8, "0-0:1.0.0.255", 2),
    ("Bieżąca asocjacja - logical name", 15, "0-0:40.0.0.255", 1),
    ("Licznik ramek (public)", 1, "0-0:43.1.0.255", 2),
]


def scan_combos(a, serial_no: str):
    if a.range:
        return [(4, 1, p, "") for p in range(a.range[0], a.range[1] + 1)]
    combos = []
    s = "".join(c for c in serial_no if c.isdigit())
    if s:
        combos.append((4, 1, int(s[-4:]) + 1000, "Landis+Gyr: 4 cyfry + 1000 (potwierdzone e650)"))
        combos.append((4, 1, int(s[-4:]) + 100, "Apator: 4 cyfry + 100 (zaobserwowane na ESOX)"))
    combos += [(1, 1, None, "tylko logiczny - na wspólnej magistrali odpowiada kilka liczników!"),
               (2, 1, 17, ""), (2, 1, 16, ""), (2, 1, 1, ""), (4, 1, 17, ""), (4, 1, 16, ""), (4, 1, 1, "")]
    if s:
        for phys in (int(s[-4:]), int(s[-3:]), int(s[-2:]), int(s[-2:]) + 16, int(s) % 16384):
            combos.append((4, 1, phys, "z numeru - do weryfikacji"))
            if phys <= 0x7F:
                combos.append((2, 1, phys, "z numeru - do weryfikacji"))
    seen, out = set(), []
    for c in combos:
        if c[:3] not in seen:
            seen.add(c[:3])
            out.append(c)
    return out


def scan(a, serial_no: str):
    """
    Wysyła SNRM dla kolejnych adresów serwera; zgłasza, który dał UA. Bez asocjacji.
    Trafienie liczy się tylko, gdy odpowiedź jest zaadresowana DO NAS i OD TEGO adresu, o który pytaliśmy
    (inaczej zaległa ramka z bufora konwertera albo odpowiedź innego licznika daje fałszywy wynik).
    Ramka z pasującymi adresami, ale złym FCS = "możliwe" - i też dostaje DISC, żeby licznik nie został w NRM.
    """
    combos = scan_combos(a, serial_no)
    t = make_transport(a)
    src = H.encode_client_address(a.client)
    my_parts = H.decode_address(src, 0)[0]
    found, maybe = [], []
    quiet = len(combos) > 50
    t0 = time.monotonic()
    try:
        for n, (size, logical, phys, note) in enumerate(combos, 1):
            if a.mode_e:
                try:
                    open_mode_e(t)
                except RuntimeError as e:
                    logging.warning("tryb E: %s", e)
                    continue
            dst = H.encode_server_address(logical, phys, size)
            want_parts = H.decode_address(dst, 0)[0]
            t.flush_input()
            t.send(H.build_snrm(dst, src), f"SCAN size={size} log={logical} phys={phys}")
            res, hit = "brak odpowiedzi", None
            for _ in range(3):  # odpowiedź + ewentualne obce ramki w buforze
                raw = t.recv_frame()
                if not raw:
                    break
                try:
                    f = H.parse_frame(raw)
                except ValueError as e:
                    res = f"nieczytelna ramka ({e})"
                    continue
                ours = f.dst == my_parts and f.src == want_parts
                if not ours:
                    res = f"obca ramka: {f.describe()}"
                    logging.warning("SCAN phys=%s: obca ramka %s", phys, f.describe())
                    continue
                res = f.describe()
                if f.kind in ("UA", "DM", "FRMR"):
                    hit = f.kind if (f.hcs_ok and f.fcs_ok) else f"{f.kind}?"
                break
            if hit:
                (found if not hit.endswith("?") else maybe).append((size, logical, phys, hit))
                t.flush_input()
                t.send(H.build_disc(dst, src), "DISC")  # nie zostawiaj licznika w NRM
                t.recv_frame()
            if not quiet or hit:
                print(f"size={size} logical={logical} physical={phys!s:>5}  ->  {res}"
                      + (f"   [{note}]" if note else ""), flush=True)
            elif n % 200 == 0:
                el = time.monotonic() - t0
                print(f"... {n}/{len(combos)} phys={phys}, {el:.0f}s, zostało ~{el / n * (len(combos) - n) / 60:.0f} min",
                      flush=True)
            if a.pause:
                time.sleep(a.pause)
    finally:
        t.close()
    print("\nOdpowiedzi:", found or "żadnej")
    if maybe:
        print("Możliwe (adres pasuje, ramka uszkodzona - sprawdź ponownie):", maybe)
    best = [f for f in found if f[0] == 4 and f[3] == "UA"]
    if best:
        print("Zalecane: " + " albo ".join(f"--addr-size 4 --physical {b[2]}" for b in best))


def identify(a):
    t = make_transport(a)
    try:
        c = make_client(a, t)
        print(f"Cel: {describe_target(a)}")
        print("\n== Łącze HDLC ==")
        link = c.connect_link()
        print(f"UA, parametry licznika: {link or 'domyślne (128 B, okno 1)'}")
        print("\n== Asocjacja ==")
        try:
            assoc = c.associate()
            print(f"adresowanie {assoc.get('referencing', 'LN')}")
        except DlmsError as e:
            print(f"ODRZUCONA: {e}")
            c.disconnect_link()
            return 2
        print(f"wersja DLMS {assoc.get('dlms_version')}, max PDU licznika {assoc.get('server_max_pdu')}")
        print(f"conformance 0x{assoc.get('conformance', 0):06X}: {', '.join(assoc.get('conformance_names', []))}")
        if assoc.get("server_system_title"):
            print(f"system title licznika: {assoc['server_system_title']}")
        print("\n== Identyfikacja ==")
        for name, cls, obis, attr in IDENT_OBJECTS:
            try:
                v = c.get(cls, obis, attr)
                host_now = datetime.now()
                print(f"{name:34s} {obis:16s} = {fmt_value(v)}")
                if cls == 8:
                    dt = cosem_datetime_to_dt(v.value)
                    if dt is not None:
                        diff = (dt.replace(tzinfo=None) - host_now).total_seconds()
                        print(f"{'':34s} {'':16s}   różnica licznik - host: {diff:+.0f} s"
                              f" (host {host_now:%H:%M:%S}; sprawdź NTP hosta)")
            except DlmsError as e:
                print(f"{name:34s} {obis:16s} ! {e}")
            except Exception as e:  # nieznany typ danych itp. - nie przerywaj sesji
                logging.exception("dekodowanie %s", obis)
                print(f"{name:34s} {obis:16s} ! błąd dekodowania: {e}")
        print("\n== Zamknięcie ==")
        c.close()
        print("OK")
        return 0
    finally:
        t.close()


def main():
    p = argparse.ArgumentParser(description="DLMS: połączenie i identyfikacja licznika")
    add_connection_args(p)
    p.add_argument("--scan", nargs="?", const="", default=None, metavar="SERIAL",
                   help="szukaj adresu serwera (tylko SNRM); opcjonalnie numer seryjny")
    p.add_argument("--serial", default=None, help="numer seryjny dla --scan (alternatywnie)")
    p.add_argument("--pause", type=float, default=0.5, help="przerwa między próbami w --scan [s]")
    p.add_argument("--range", type=int, nargs=2, metavar=("OD", "DO"),
                   help="--scan: przegląd adresów fizycznych OD..DO (adres 4-bajtowy, log=1)")
    a = resolve_args(p.parse_args())
    path = setup_logging("identify", a.verbose)
    print(f"log: {path}")
    try:
        if a.scan is not None:
            return scan(a, a.scan or a.serial or "")
        return identify(a)
    except (DlmsError, RuntimeError, OSError) as e:
        print(f"\nBŁĄD: {e}{hint_for(e, a)}\nSzczegóły w {path}")
        return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
