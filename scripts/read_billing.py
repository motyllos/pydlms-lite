#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
read_billing.py - stan rejestrów z zamknięcia JEDNEGO okresu rozliczeniowego (jak *72 w readoucie IEC),
licznik L+G z adresowaniem LN (e650/e550), klient publiczny, bez kluczy.

Okres: domyślnie ostatni zamknięty = bieżąca wartość licznika okresów VZ (1-0:0.1.0.255);
       --vz N wybiera konkretny (np. --vz 71 = poprzedni miesiąc).

Rejestr historyczny w DLMS to ten sam kod z polem F zamiast 255. Kolejność prób dla każdej wielkości:
  1-1:C.D.E.VZ   (F = numer okresu, odpowiednik *VZ z IEC)
  1-1:C.D.E.101  (F = 101: ostatni zamknięty okres; tylko gdy czytamy ostatni)
  1-0:...        (to samo z B = 0)
Pierwszy kod, który zadziała, jest zapamiętywany i używany dla kolejnych wielkości.
Znacznik czasu zamknięcia: 1-0:0.1.2.VZ / .101 (jeśli licznik go udostępnia).

Odmowa licznika (read-write-denied / object-undefined) nie psuje łącza - próbujemy dalej.
Brak odpowiedzi / FRMR - nowe połączenie (bez ponawiania ramki, które rozsynchronizowuje HDLC).

Przykłady:
  python3 scripts/read_billing.py --port /dev/ttyACM0 --lg 12345678 --no-rlrq
  python3 scripts/read_billing.py --port /dev/ttyACM0 --lg 12345678 --no-rlrq --vz 71
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import logging
import sys
from datetime import datetime

from pydlms_lite.axdr import cosem_datetime_to_dt
from pydlms_lite.cli import add_connection_args, describe_target, make_client, make_transport, resolve_args, setup_logging
from pydlms_lite.client import DlmsError
from pydlms_lite.cosem import UNITS, parse_scaler_unit, scaled

log = logging.getLogger("dlms.billing")

QUANTITIES = [
    ("1.8.0", "czynna pobrana A+"),
    ("2.8.0", "czynna oddana A-"),
    ("5.8.0", "bierna QI"),
    ("8.8.0", "bierna QIV"),
]
VZ_CANDIDATES = [(3, "1-0:0.1.0.255"), (1, "1-0:0.1.0.255"), (1, "0-0:0.1.0.255"), (3, "0-0:0.1.0.255")]
CLOCK = (8, "0-0:1.0.0.255")
# odpowiedź licznika = odmowa, łącze dalej sprawne
REFUSALS = ("denied", "undefined", "unavailable", "unmatched", "inconsistent", "scope", "other-reason",
            "hardware", "temporary", "odmowa")


class Link:
    """Połączenie z odtwarzaniem po błędzie łącza."""

    def __init__(self, a):
        self.a = a
        self.t = self.c = None
        self.reconnects = 0

    def open(self):
        self.t = make_transport(self.a)
        self.c = make_client(self.a, self.t)
        self.c.retries = 0
        self.c.connect_link()
        self.c.associate()

    def close(self):
        if self.c is not None:
            try:
                self.c.close()
            except Exception:  # noqa: BLE001 - zamykanie po błędzie
                pass
        if self.t is not None:
            self.t.close()
        self.t = self.c = None

    def get(self, cls, obis, attr):
        """Wartość albo None przy odmowie. Błąd łącza -> nowe połączenie, wynik None (bez ponawiania)."""
        try:
            return self.c.get(cls, obis, attr)
        except DlmsError as e:
            msg = str(e)
            if any(x in msg for x in REFUSALS):
                log.info("GET %s/%s/%d: odmowa (%s)", cls, obis, attr, msg)
                return None
            log.warning("GET %s/%s/%d: błąd łącza (%s) - nowe połączenie", cls, obis, attr, msg)
            self.close()
            self.reconnects += 1
            if self.reconnects > 3:
                raise DlmsError(f"łącze zrywa się powtarzalnie, ostatnio przy {obis}: {msg}")
            self.open()
            return None


def to_dt(v):
    raw = getattr(v, "value", None)
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 12:
        return None
    try:
        dt = cosem_datetime_to_dt(bytes(raw))
    except Exception:  # noqa: BLE001
        return None
    return dt.replace(tzinfo=None) if dt else None


def read_register(link, obis):
    """(wartość w kWh/kvarh lub jednostce licznika, jednostka) albo None."""
    v = link.get(3, obis, 2)
    if v is None or not isinstance(v.value, (int, float)):
        return None
    su = link.get(3, obis, 3)
    if su is None:
        return v.value, "?"
    s, u = parse_scaler_unit(su)
    x, unit = scaled(v.value, s), UNITS.get(u, f"?{u}")
    if unit in ("Wh", "varh"):
        return x / 1000, "k" + unit
    return x, unit


def candidates(cde, vz, latest):
    fs = [vz] + ([101] if latest else [])
    return [f"{a}-{b}:{cde}.{f}" for a, b in (("1", "1"), ("1", "0")) for f in fs]


def main():
    ap = argparse.ArgumentParser(description="Stan rejestrów z zamknięcia okresu rozliczeniowego (*VZ)")
    add_connection_args(ap)
    ap.add_argument("--vz", type=int, help="numer okresu (domyślnie ostatni zamknięty = VZ licznika)")
    a = resolve_args(ap.parse_args())
    path = setup_logging("billing", a.verbose)
    print(f"log: {path}\nCel: {describe_target(a)}")

    link = Link(a)
    try:
        link.open()
        meter_now = to_dt(link.get(*CLOCK, 2))
        vz_now, vz_src = None, None
        for cls, obis in VZ_CANDIDATES:
            v = link.get(cls, obis, 2)
            if v is not None and isinstance(v.value, int):
                vz_now, vz_src = v.value, obis
                break
        print(f"czas licznika {meter_now}, czas hosta {datetime.now():%Y-%m-%d %H:%M:%S}, "
              f"licznik okresów VZ = {vz_now}" + (f" ({vz_src})" if vz_src else " (niedostępny)"))
        vz = a.vz if a.vz is not None else vz_now
        if vz is None:
            print("brak VZ - podaj --vz N")
            return 2
        latest = vz == vz_now
        if latest and meter_now and meter_now.day == 1 and meter_now.hour == 0:
            print("uwaga: okres zamknął się przed chwilą (zegar licznika)")

        # znacznik czasu zamknięcia okresu
        ts = None
        for f in [vz] + ([101] if latest else []):
            for obis in (f"1-0:0.1.2.{f}", f"0-0:0.1.2.{f}"):
                for cls in (3, 1):
                    ts = to_dt(link.get(cls, obis, 2))
                    if ts:
                        break
                if ts:
                    break
            if ts:
                break
        print(f"\nokres *{vz:02d}" + (" (ostatni zamknięty)" if latest else "")
              + (f", zamknięty {ts}" if ts else ", znacznik zamknięcia niedostępny") + "\n")

        pattern, ok = None, 0
        for cde, name in QUANTITIES:
            cands = candidates(cde, vz, latest)
            if pattern:  # najpierw wariant, który zadziałał dla poprzedniej wielkości
                first = pattern.replace("C.D.E", cde)
                cands = [first] + [c for c in cands if c != first]
            res = None
            for obis in cands:
                res = read_register(link, obis)
                if res:
                    a_b, rest = obis.split(":")
                    pattern = f"{a_b}:C.D.E.{rest.split('.')[-1]}"
                    break
            if res:
                ok += 1
                print(f"  {obis:16s} {name:22s} {res[0]:12.3f} {res[1]}")
            else:
                print(f"  {cde + '*' + format(vz, '02d'):16s} {name:22s} {'brak':>12s}  (odmowa/nie istnieje: {', '.join(cands)})")
        link.close()
        if not ok:
            print("\nŻaden rejestr historyczny nie jest dostępny dla klienta publicznego - potrzebna asocjacja z hasłem"
                  " albo odczyt rejestrów bieżących zaraz po zamknięciu okresu.")
            return 1
        return 0
    except (DlmsError, RuntimeError, OSError) as e:
        print(f"\nBŁĄD: {e}\nSzczegóły w {path}")
        return 1
    finally:
        link.close()


if __name__ == "__main__":
    sys.exit(main() or 0)
