#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
scripts/list_objects.py - lista obiektów licznika + odczyt rejestrów z jednostką.

1. Czyta object_list asocjacji (0-0:40.0.0.255, atrybut 2) i zapisuje ją do objects_<cel>.json.
   Jeśli licznik odmówi lub odpowiedź będzie za duża (brak transferu blokowego), używa listy zapasowej.
2. Dla rejestrów (klasy 3, 4) czyta scaler_unit (atr. 3) i wartość (atr. 2), dla klasy 4 także
   czas przechwycenia (atr. 5). Wynik: tabela na ekranie + registers_<cel>_<data>.csv.

Przykłady:
  python3 scripts/list_objects.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
  python3 scripts/list_objects.py --tcp 192.168.1.50:4001 --lg 12345679 --no-rlrq --no-list   # tylko lista zapasowa
  python3 scripts/list_objects.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq --classes 1,3,4
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import csv
import json
import logging
import sys
from datetime import datetime

from pydlms_lite.cli import (add_connection_args, describe_target, hint_for, make_client, make_transport,
                      resolve_args, setup_logging)
from pydlms_lite.client import DlmsError
from pydlms_lite.cosem import (CLASS_NAMES, UNITS, fmt_value, parse_object_list, parse_scaler_unit,
                        readable_attributes, scaled)

# Lista zapasowa: energia i moc w dwóch konwencjach kanału B (0 i 1 - L+G w trybie IEC używa 1-1:)
FALLBACK = []
for b in (0, 1):
    for c in (1, 2, 3, 4, 5, 6, 7, 8, 15, 16):
        for e in (0, 1, 2):
            FALLBACK.append((3, f"1-{b}:{c}.8.{e}.255"))
    for c in (1, 2):
        FALLBACK.append((4, f"1-{b}:{c}.6.0.255"))   # moc maksymalna (Extended register)
    for c in (32, 52, 72, 31, 51, 71, 14, 13):
        FALLBACK.append((3, f"1-{b}:{c}.7.0.255"))   # napięcia, prądy, częstotliwość, cos fi


def read_object_list(c):
    v = c.get(15, "0-0:40.0.0.255", 2)
    return parse_object_list(v)


KILO = {"Wh": "kWh", "varh": "kvarh", "VAh": "kVAh"}


def format_quantity(r) -> str:
    """Liczba ze skalerem i jednostką; energię dodatkowo w k-jednostkach; inne typy przez fmt_value."""
    v = r["value"]
    if not isinstance(v, (int, float)) or isinstance(v, bool) or r["scaled"] is None:
        return r["raw"]
    unit = r["unit"] if r["unit"] not in (None, "bez jednostki") else ""
    s = f"{r['scaled']} {unit}".rstrip()
    if unit in KILO:
        s += f"  = {r['scaled'] / 1000:.4f} {KILO[unit]}"
    return s


def read_register(c, cls, obis, readable):
    row = {"class": cls, "obis": obis, "value": None, "scaler": None, "unit": None,
           "scaled": None, "capture_time": None, "error": None, "raw": None}
    try:
        if readable is None or 3 in readable:
            s, u = parse_scaler_unit(c.get(cls, obis, 3))
            row["scaler"], row["unit"] = s, UNITS.get(u, f"?{u}")
        v = c.get(cls, obis, 2)
        row["raw"] = fmt_value(v)
        row["value"] = v.value
        if row["scaler"] is not None:
            row["scaled"] = scaled(v.value, row["scaler"])
        if cls == 4 and (readable is None or 5 in readable):
            try:
                row["capture_time"] = fmt_value(c.get(cls, obis, 5))
            except DlmsError as e:
                row["capture_time"] = f"! {e}"
    except DlmsError as e:
        row["error"] = str(e).split(": ", 1)[-1]
    except Exception as e:
        logging.exception("dekodowanie %s", obis)
        row["error"] = f"dekodowanie: {e}"
    return row


def main():
    p = argparse.ArgumentParser(description="DLMS: lista obiektów i rejestry")
    add_connection_args(p)
    p.add_argument("--no-list", action="store_true", help="pomiń object_list, użyj listy zapasowej")
    p.add_argument("--classes", default="3,4", help="klasy do odczytu z listy obiektów (np. 1,3,4)")
    p.add_argument("--max", type=int, default=200, help="maksymalna liczba odczytanych obiektów")
    p.add_argument("--show-errors", action="store_true", help="pokaż też obiekty z błędem odczytu")
    a = resolve_args(p.parse_args())
    path = setup_logging("objects", a.verbose)
    tag = (a.lg or (str(a.physical) if a.physical else "addr1")) + "_" + a.port.split("/")[-1].replace(":", "-")
    print(f"log: {path}\nCel: {describe_target(a)}")
    classes = {int(x) for x in a.classes.split(",") if x}

    t = make_transport(a)
    try:
        c = make_client(a, t)
        c.connect_link()
        assoc = c.associate()
        print(f"asocjacja OK, conformance: {', '.join(assoc.get('conformance_names', []))}, "
              f"max PDU {assoc.get('server_max_pdu')}")

        targets = []
        if not a.no_list:
            print("\n== Lista obiektów (0-0:40.0.0.255 atr. 2) ==")
            try:
                objs = read_object_list(c)
                fn = f"objects_{tag}.json"
                with open(fn, "w", encoding="utf-8") as f:
                    json.dump(objs, f, ensure_ascii=False, indent=1)
                counts = {}
                for o in objs:
                    counts[o["class_id"]] = counts.get(o["class_id"], 0) + 1
                print(f"{len(objs)} obiektów, zapisano {fn}")
                for cid, n in sorted(counts.items()):
                    print(f"  klasa {cid:3d} {CLASS_NAMES.get(cid, '?'):26s} {n:4d}")
                for o in objs:
                    if o["class_id"] in classes:
                        targets.append((o["class_id"], o["obis"], readable_attributes(o)))
                skipped = [x for x in targets if x[2] is not None and 2 not in x[2]]
                if skipped:
                    print(f"  {len(skipped)} obiektów bez prawa odczytu wartości dla tego klienta - pominięte")
                targets = [x for x in targets if x[2] is None or 2 in x[2]]
            except DlmsError as e:
                print(f"! object_list niedostępna: {e} -> lista zapasowa")
            except Exception as e:
                logging.exception("object_list")
                print(f"! błąd dekodowania object_list: {e} -> lista zapasowa (szczegóły w logu)")
        if not targets:
            targets = [(cls, ob, None) for cls, ob in FALLBACK]

        print(f"\n== Rejestry ({min(len(targets), a.max)} obiektów) ==")
        rows = []
        for cls, obis, readable in targets[:a.max]:
            r = read_register(c, cls, obis, readable)
            rows.append(r)
            if r["error"]:
                if a.show_errors:
                    print(f"{obis:18s} kl.{cls}  ! {r['error']}")
                continue
            val = format_quantity(r)
            numeric = isinstance(r["value"], (int, float)) and not isinstance(r["value"], bool)
            extra = (f"   (surowo {r['value']}, skaler {r['scaler']})"
                     if numeric and r["scaler"] not in (None, 0) else "")
            ct = f"   @ {r['capture_time']}" if r["capture_time"] else ""
            print(f"{obis:18s} kl.{cls}  {val}{extra}{ct}")
        ok = sum(1 for r in rows if not r["error"])
        errs = {}
        for r in rows:
            if r["error"]:
                errs[r["error"]] = errs.get(r["error"], 0) + 1
        print(f"\nodczytane: {ok}/{len(rows)}; błędy: {errs or 'brak'}")

        fn = f"registers_{tag}_{datetime.now():%Y%m%d_%H%M%S}.csv"
        with open(fn, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["obis"], delimiter=";")
            w.writeheader()
            w.writerows(rows)
        print(f"zapisano {fn}")
        c.close()
        return 0
    except (DlmsError, RuntimeError, OSError) as e:
        print(f"\nBŁĄD: {e}{hint_for(e, a)}\nSzczegóły w {path}")
        return 1
    finally:
        t.close()


if __name__ == "__main__":
    sys.exit(main() or 0)
