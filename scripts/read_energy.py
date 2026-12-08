#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
read_energy.py - szybki odczyt bieżących liczydeł energii: 1.8.0, 2.8.0, 5.8.0, 8.8.0, 1.8.1 (strefa T1)
(+ opcjonalnie 6.8.0, 7.8.0, 3.8.0, 4.8.0 przez --all, dowolne inne przez --obis C.D.E).

Bez kluczy (np. Landis+Gyr e650, klient publiczny):
  python3 read_energy.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
  python3 read_energy.py --port /dev/ttyACM0 --lg 12345678 --no-rlrq --obis 1.8.2 --obis 1.8.3

Z kluczami (np. Apator, klient 2 = asocjacja 'read', HLS-GMAC + szyfrowanie):
  python3 read_energy.py --tcp 192.168.1.51:4001 --keys keys/meter_keys.xml --meter 87654321

Wyjście: tabela; --csv PLIK dopisuje wiersze (host_time;meter_time;serial;obis;value;unit),
--json wypisuje JSON (do dalszego przetwarzania).
Liczniki SN (short name, np. L+G ZMD B40) wykrywane automatycznie z AARE; lista obiektów buforowana
w scripts/state/sn_objects_<numer>.json (wspólnie z read_profile_sn.py).
Zakłócona linia RS485: --retries 3 --max-info 32.

Kod wyjścia 3 tylko przy braku podstawowych (1.8.0, 2.8.0, 5.8.0, 8.8.0); brak strefy / --obis to ostrzeżenie.

Licznik ramek klienta: state/ic_<licznik>_c<klient>.json (start = max(zapisany+1, czas Unix)).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime

from pydlms_lite.axdr import cosem_datetime_to_dt
from pydlms_lite.cli import (add_connection_args, describe_target, hint_for, make_transport, resolve_args,
                             setup_logging, sn_objects_path)
from pydlms_lite.client import DlmsError, HdlcDlmsClient
from pydlms_lite.cosem import UNITS, parse_scaler_unit, scaled

ENERGY = [("1.8.0", "czynna pobrana A+"), ("2.8.0", "czynna oddana A-"),
          ("5.8.0", "bierna QI"), ("8.8.0", "bierna QIV")]
OPTIONAL = [("1.8.1", "czynna pobrana A+ T1")]
EXTRA = [("6.8.0", "bierna QII"), ("7.8.0", "bierna QIII"), ("3.8.0", "bierna pobrana R+"),
         ("4.8.0", "bierna oddana R-")]
KILO = {"Wh": "kWh", "varh": "kvarh", "VAh": "kVAh"}


def read_quantity(c, cd, b_cache):
    """Próbuje 1-0:C.D.E.255, potem 1-1: (L+G). Zwraca (obis, wartość, jednostka) albo (None, błąd, None)."""
    order = [b_cache["b"]] if b_cache.get("b") is not None else [0, 1]
    last_err = None
    for b in order:
        obis = f"1-{b}:{cd}.255"
        try:
            s, u = parse_scaler_unit(c.get(3, obis, 3))
            v = c.get(3, obis, 2).value
            b_cache["b"] = b
            return obis, scaled(v, s), UNITS.get(u, f"?{u}")
        except DlmsError as e:
            last_err = str(e).split(": ", 1)[-1]
    return None, last_err, None


def cde_arg(s):
    """'1.8.2', '1-1:1.8.2', '1-1:1.8.2.255' -> '1.8.2' (grupa B dobierana jak dla pozostałych)."""
    m = re.fullmatch(r"(?:\d+-\d+:)?(\d+)\.(\d+)\.(\d+)(?:\.255)?", s.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"zły kod: {s} (oczekiwano C.D.E, np. 1.8.2)")
    return ".".join(m.groups())


def make_security(a):
    from pydlms_lite.keys import load_keys
    from pydlms_lite.security import InvocationCounter, SecurityContext
    k = load_keys(a.keys, a.meter, a.assoc)
    if "guek" not in k or "gak" not in k:
        raise DlmsError(f"asocjacja '{a.assoc}' nie ma kluczy GUEK/GAK w pliku")
    st = a.system_title.encode("ascii") if len(a.system_title) == 8 else bytes.fromhex(a.system_title)
    ic = InvocationCounter(os.path.join(a.state_dir, f"ic_{k['serial']}_c{a.client}.json"))
    return SecurityContext(k["guek"], k["gak"], st, ic), k


def main():
    ap = argparse.ArgumentParser(description="Odczyt bieżących energii (A+, A-, QI, QIV, A+ T1)")
    add_connection_args(ap)
    ap.add_argument("--keys", help="plik XML z kluczami -> HLS-GMAC + szyfrowanie")
    ap.add_argument("--meter", help="numer seryjny w pliku kluczy (gdy plik ma kilka liczników)")
    ap.add_argument("--assoc", default="read", help="asocjacja z pliku kluczy (domyślnie read)")
    ap.add_argument("--system-title", default=os.environ.get("DLMS_SYSTEM_TITLE", "PYDLMS01"),
                    help="system title klienta: 8 znaków ASCII albo 16 hex (zmienna DLMS_SYSTEM_TITLE)")
    ap.add_argument("--state-dir", default="state", help="katalog na licznik ramek")
    ap.add_argument("--all", action="store_true", help="także 6.8.0, 7.8.0, 3.8.0, 4.8.0")
    ap.add_argument("--hls-plain", action="store_true",
                    help="wyślij f(StoC) w jawnym ACTION (gdy licznik milczy na szyfrowany)")
    ap.add_argument("--obis", action="append", type=cde_arg, default=[],
                    help="dodatkowy rejestr C.D.E (można wielokrotnie), np. --obis 1.8.2 --obis 2.8.1")
    ap.add_argument("--csv", help="dopisz wynik do pliku CSV")
    ap.add_argument("--json", action="store_true", help="wynik jako JSON na stdout")
    a = ap.parse_args()
    if a.keys and a.client == 16:
        a.client = 2  # Apator: klient 2 = asocjacja 'read' (zweryfikowane odszyfrowaniem AARE)
    a = resolve_args(a)
    path = setup_logging("energy", a.verbose)

    wanted = [(cd, n, True) for cd, n in ENERGY] + [(cd, n, False) for cd, n in OPTIONAL]
    wanted += [(cd, n, False) for cd, n in EXTRA] if a.all else []
    for cd in a.obis:
        if cd not in [w[0] for w in wanted]:
            wanted.append((cd, f"rejestr {cd}", False))

    t, c = None, None
    try:
        security, keyinfo = (make_security(a) if a.keys else (None, None))
        t = make_transport(a)
        c = HdlcDlmsClient(t, client_address=a.client, server_logical=a.logical, server_physical=a.physical,
                           server_address_size=a.addr_size, retries=a.retries, use_rlrq=not (a.no_rlrq or a.keys),
                           security=security,
                           password=a.password.encode() if a.password and not a.keys else None)
        c.hls_plain = a.hls_plain
        c.max_info_rx = a.max_info
        c.sn_cache = sn_objects_path(a)
        if not a.json:
            print(f"log: {path}\nCel: {describe_target(a)}"
                  + (f", HLS-GMAC ({keyinfo['meter_id']}, asocjacja {a.assoc})" if keyinfo else ""))
        c.connect_link()
        c.associate()
        if not c.logical_name and not a.json:
            print(f"adresowanie SN, lista obiektów: {c.sn_cache}")
        host_time = datetime.now()
        meter_time, serial = None, None
        try:
            dt = cosem_datetime_to_dt(c.get(8, "0-0:1.0.0.255", 2).value)
            meter_time = dt.replace(tzinfo=None) if dt else None
        except DlmsError:
            pass
        try:
            sv = c.get(1, "0-0:96.1.0.255", 2).value
            serial = sv.decode(errors="replace") if isinstance(sv, bytes) else str(sv)
        except DlmsError:
            pass
        rows, b_cache = [], {}
        for cd, name, required in wanted:
            obis, val, unit = read_quantity(c, cd, b_cache)
            rows.append({"obis": obis or f"?:{cd}", "name": name, "value": val if obis else None,
                         "unit": unit, "error": None if obis else val, "required": required})
        c.close()
    except (DlmsError, RuntimeError, OSError) as e:
        print(f"BŁĄD: {e}{hint_for(e, a)}\nSzczegóły w {path}", file=sys.stderr)
        return 1
    except Exception as e:  # np. błąd kryptografii
        print(f"BŁĄD: {type(e).__name__}: {e}\nSzczegóły w {path}", file=sys.stderr)
        return 1
    finally:
        if c is not None and c.link_up:
            c.disconnect_link()  # nie zostawiaj otwartego łącza po błędzie
        if t:
            t.close()

    if a.json:
        print(json.dumps({"host_time": f"{host_time:%Y-%m-%d %H:%M:%S}",
                          "meter_time": f"{meter_time:%Y-%m-%d %H:%M:%S}" if meter_time else None,
                          "serial": serial, "values": rows}, ensure_ascii=False, indent=1))
    else:
        print(f"licznik {serial}, czas licznika {meter_time}, czas hosta {host_time:%Y-%m-%d %H:%M:%S}\n")
        for r in rows:
            if r["error"]:
                print(f"  {r['obis']:16s} {r['name']:22s} ! {r['error']}")
                continue
            k = f"{r['value'] / 1000:>14.3f} {KILO[r['unit']]}" if r["unit"] in KILO else f"{r['value']} {r['unit']}"
            print(f"  {r['obis']:16s} {r['name']:22s} {k}")
    if a.csv:
        new = not os.path.exists(a.csv)
        with open(a.csv, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            if new:
                w.writerow(["host_time", "meter_time", "serial", "obis", "value", "unit"])
            for r in rows:
                if not r["error"]:
                    w.writerow([f"{host_time:%Y-%m-%d %H:%M:%S}", f"{meter_time:%Y-%m-%d %H:%M:%S}" if meter_time else "",
                                serial, r["obis"], r["value"], r["unit"]])
    return 0 if all(not r["error"] for r in rows if r["required"]) else 3


if __name__ == "__main__":
    sys.exit(main() or 0)
