#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
scripts/read_profile.py - profile obciążenia (Profile generic, klasa 7), adresowanie LN.
Dla starszych liczników SN (np. L+G ZMD) użyj scripts/read_profile_sn.py.

Etap A (domyślnie, bezpieczny): metadane każdego profilu (okres, wpisy, pojemność, sortowanie,
  kolumny z jednostkami) + test dwóch metod dostępu:
  - selektor 2 (entry): ostatnie 2 numery wpisów
  - selektor 1 (range): ostatnie 2 okresy wg ZEGARA LICZNIKA
  Wynik testu e650: numer wpisu = pozycja w buforze cyklicznym (NIE kolejność czasowa),
  dlatego pobieranie danych idzie zakresem dat.

Etap B: --last N    -> ostatnie N okresów wg zegara licznika, porcjami (--chunk okresów)
        --from/--to -> zakres dat (czas lokalny licznika), np. do uzupełniania braków
Etap C: --full      -> cały bufor bez selekcji (świadomie - może być bardzo duży)

Duplikaty znacznika czasu (np. znacznik zdarzenia o północy w L+G) są scalane: wartości z pierwszego
wiersza, status = OR obu; każde scalenie trafia do logu.

Przykłady:
  python3 scripts/read_profile.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
  python3 scripts/read_profile.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq --profile 1-0:99.1.0.255 --last 96
  python3 scripts/read_profile.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq --profile 1-0:99.1.0.255 \\
      --from "2026-11-01 00:00" --to "2026-11-26 00:00"
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import csv
import logging
import sys
from datetime import datetime, timedelta

from pydlms_lite.axdr import OCTET_STRING, cosem_datetime_to_dt
from pydlms_lite.cli import (add_connection_args, describe_target, hint_for, make_client, make_transport,
                      resolve_args, setup_logging)
from pydlms_lite.client import DlmsError
from pydlms_lite.cosem import (SORT_METHODS, UNITS, entry_descriptor, fmt_value, parse_capture_objects,
                        parse_object_list, parse_scaler_unit, range_descriptor, scaled)

log = logging.getLogger("dlms.profile")

# Atrybuty rejestrów, do których stosujemy skaler z atr. 3:
#   2  - wartość (norma)
#   11 - L+G e650: wartość średnia z okresu (atrybut producenta) - ZAŁOŻENIE potwierdzone
#        porównaniem z bieżącymi napięciami/prądami, oznaczane '?' w nagłówku
SCALED_ATTRS = {2: "", 11: "?"}


def human_period(s):
    if not s:
        return "0 (asynchroniczny/zdarzenia)"
    return f"{s // 60} min" if s % 60 == 0 else f"{s} s"


def try_get(c, cls, obis, attr, sel=None):
    try:
        return c.get(cls, obis, attr, sel), None
    except DlmsError as e:
        return None, str(e).split(": ", 1)[-1]


class Profile:
    def __init__(self, obis):
        self.obis = obis
        self.period = None
        self.entries = None
        self.capacity = None
        self.sort_method = None
        self.columns = []
        self.errors = {}

    @property
    def clock_col(self):
        for i, col in enumerate(self.columns):
            if col["class_id"] == 8 and col["attribute"] == 2:
                return i
        return None

    @property
    def status_cols(self):
        return [i for i, col in enumerate(self.columns)
                if col["class_id"] != 8 and col.get("scaler") is None and col["obis"].startswith("0-0:96.240")]

    def header(self):
        out = []
        for col in self.columns:
            name = f"{col['obis']}/{col['attribute']}"
            if col.get("unit") and col["unit"] != "bez jednostki" and not col["unit"].startswith("!"):
                name += f" [{col['unit']}{SCALED_ATTRS.get(col['attribute'], '')}]"
            out.append(name)
        return out


def read_metadata(c, obis) -> Profile:
    p = Profile(obis)
    for attr, name in ((4, "period"), (7, "entries"), (8, "capacity"), (5, "sort_method")):
        v, err = try_get(c, 7, obis, attr)
        if err:
            p.errors[name] = err
        else:
            setattr(p, name, v.value)
    v, err = try_get(c, 7, obis, 3)
    if err:
        p.errors["capture_objects"] = err
        return p
    p.columns = parse_capture_objects(v)
    su_cache = {}
    for col in p.columns:
        col["scaler"], col["unit"] = None, None
        if col["class_id"] in (3, 4, 5) and col["attribute"] in SCALED_ATTRS:
            key = (col["class_id"], col["obis"])
            if key not in su_cache:
                su_cache[key] = try_get(c, col["class_id"], col["obis"], 3)
            su, err = su_cache[key]
            if su is not None:
                s, u = parse_scaler_unit(su)
                col["scaler"], col["unit"] = s, UNITS.get(u, f"?{u}")
            else:
                col["unit"] = f"! {err}"
    return p


def decode_rows(p: Profile, buffer_value, last_ts=None):
    """Bufor -> lista (datetime|None, [komórki]). Puste znaczniki czasu: poprzedni + okres (oznaczone)."""
    rows = []
    ci = p.clock_col
    for entry in buffer_value.value:
        cells = entry.value
        ts, reconstructed, row = None, False, []
        for i, cell in enumerate(cells):
            col = p.columns[i] if i < len(p.columns) else {}
            if i == ci:
                if cell.tag == OCTET_STRING and isinstance(cell.value, bytes) and len(cell.value) == 12:
                    ts = cosem_datetime_to_dt(cell.value)
                    ts = ts.replace(tzinfo=None) if ts else None
                if ts is None and last_ts is not None and p.period:
                    ts, reconstructed = last_ts + timedelta(seconds=p.period), True
                row.append(None)  # wypełniane niżej
            elif isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                row.append(scaled(cell.value, col["scaler"]) if col.get("scaler") is not None else cell.value)
            else:
                row.append(fmt_value(cell))
        if ci is not None:
            row[ci] = (f"{ts:%Y-%m-%d %H:%M:%S}" + ("*" if reconstructed else "")) if ts else "?"
        last_ts = ts or last_ts
        rows.append((ts, row))
    return rows, last_ts


def merge_duplicates(p: Profile, rows):
    """Scala wiersze o tym samym znaczniku czasu; status = OR, reszta z pierwszego. Zwraca (wiersze, liczba scaleń)."""
    out, seen, merged = [], {}, 0
    for ts, row in rows:
        if ts is not None and ts in seen and isinstance(row[p.clock_col], str) and row[p.clock_col].endswith("*"):
            log.warning("duplikat %s na czasie ODTWORZONYM - kolejne znaczniki mogą być przesunięte o okres; "
                        "wiersz zachowany bez scalania", ts)
            out.append((ts, row))
            continue
        if ts is not None and ts in seen:
            first = out[seen[ts]][1]
            for i in p.status_cols:
                if isinstance(first[i], int) and isinstance(row[i], int):
                    first[i] |= row[i]
            diff = [p.header()[i] for i in range(len(row)) if i != p.clock_col and i not in p.status_cols
                    and row[i] != first[i]]
            log.info("scalono duplikat %s; status -> %s; różne wartości: %s", ts,
                     [first[i] for i in p.status_cols], diff or "brak")
            merged += 1
            continue
        seen[ts] = len(out)
        out.append((ts, row))
    return out, merged


def test_access(c, p: Profile, meter_now):
    res = {}
    if not p.entries:
        return {"entry": "pominięty (0 wpisów)", "range": "pominięty (0 wpisów)"}
    n = p.entries
    v, err = try_get(c, 7, p.obis, 2, entry_descriptor(max(1, n - 1), n))
    if v is not None:
        res["entry_rows"], _ = decode_rows(p, v)
        res["entry"] = f"OK, {len(v.value)} wierszy"
        times = [ts for ts, _ in res["entry_rows"] if ts]
        if p.period and meter_now and times and abs((meter_now - max(times)).total_seconds()) > 3 * p.period:
            res["entry"] += ("  <- UWAGA: to nie są najnowsze dane; numer wpisu = pozycja w buforze "
                             "cyklicznym, używaj zakresu dat")
    else:
        res["entry"] = f"BŁĄD: {err}"
    if p.period and meter_now and p.clock_col is not None:
        v, err = try_get(c, 7, p.obis, 2, range_descriptor(meter_now - timedelta(seconds=2 * p.period), meter_now))
        res["range"] = f"OK, {len(v.value)} wierszy" if v is not None else f"BŁĄD: {err}"
        if v is not None:
            res["range_rows"], _ = decode_rows(p, v)
    else:
        res["range"] = "pominięty (profil zdarzeń bez okresu albo brak zegara)"
    return res


def read_range(c, p: Profile, dt_from, dt_to, chunk_periods):
    """Zakres dat porcjami; granice porcji rozłączne (koniec - 1 s)."""
    step = timedelta(seconds=p.period * chunk_periods)
    rows, last_ts, t0 = [], None, dt_from
    while t0 <= dt_to:
        t1 = min(dt_to, t0 + step - timedelta(seconds=1))
        v = c.get(7, p.obis, 2, range_descriptor(t0, t1))
        chunk, last_ts = decode_rows(p, v, last_ts)
        rows += chunk
        print(f"  {t0:%Y-%m-%d %H:%M} .. {t1:%Y-%m-%d %H:%M}: {len(chunk)} wierszy")
        t0 = t1 + timedelta(seconds=1)
    return rows


def write_csv(p: Profile, rows, tag):
    fn = f"profile_{tag}_{p.obis.replace(':', '_')}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(fn, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(p.header())
        w.writerows(r for _, r in rows)
    return fn


def check_gaps(p: Profile, rows):
    """Lista luk (brakujących okresów) w ciągu wierszy."""
    gaps = []
    times = sorted(ts for ts, _ in rows if ts)
    for a, b in zip(times, times[1:]):
        if p.period and (b - a).total_seconds() > p.period:
            gaps.append((a, b, int((b - a).total_seconds() // p.period) - 1))
    return gaps


def parse_dt(s):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"zła data: {s}")


def main():
    ap = argparse.ArgumentParser(description="DLMS: profile obciążenia")
    add_connection_args(ap)
    ap.add_argument("--profile", action="append", help="OBIS profilu (można wielokrotnie); domyślnie wszystkie")
    ap.add_argument("--no-test", action="store_true", help="tylko metadane, bez testu metod dostępu")
    ap.add_argument("--last", type=int, default=0, help="ostatnie N okresów wg zegara licznika (zakres dat)")
    ap.add_argument("--from", dest="dt_from", type=parse_dt, help="początek zakresu (czas licznika)")
    ap.add_argument("--to", dest="dt_to", type=parse_dt, help="koniec zakresu (domyślnie: zegar licznika)")
    ap.add_argument("--chunk", type=int, default=24, help="okresów na jedno zapytanie")
    ap.add_argument("--full", action="store_true", help="cały bufor bez selekcji")
    a = resolve_args(ap.parse_args())
    path = setup_logging("profile", a.verbose)
    tag = a.lg or (str(a.physical) if a.physical else "addr1")
    print(f"log: {path}\nCel: {describe_target(a)}")
    fetch = a.last or a.dt_from or a.full
    if fetch and (not a.profile or len(a.profile) != 1):
        print("--last/--from/--full wymaga dokładnie jednego --profile")
        return 2

    t = make_transport(a)
    try:
        c = make_client(a, t)
        c.connect_link()
        assoc = c.associate()
        print(f"asocjacja OK, conformance: {', '.join(assoc.get('conformance_names', []))}")

        clk, _ = try_get(c, 8, "0-0:1.0.0.255", 2)
        meter_now = cosem_datetime_to_dt(clk.value) if clk is not None else None
        if meter_now is not None:
            meter_now = meter_now.replace(tzinfo=None)
            drift = (meter_now - datetime.now()).total_seconds()
            print(f"zegar licznika: {meter_now}  (host: {datetime.now():%Y-%m-%d %H:%M:%S}, różnica {drift:+.0f} s)")

        obis_list = a.profile
        if not obis_list:
            objs = parse_object_list(c.get(15, "0-0:40.0.0.255", 2))
            obis_list = [o["obis"] for o in objs if o["class_id"] == 7]
            print(f"profile z listy obiektów: {', '.join(obis_list)}")

        for obis in obis_list:
            print(f"\n== Profil {obis} ==")
            p = read_metadata(c, obis)
            print(f"okres: {human_period(p.period) if p.period is not None else '?'}, "
                  f"wpisów: {p.entries} / pojemność {p.capacity}, "
                  f"sortowanie: {SORT_METHODS.get(p.sort_method, p.sort_method)}"
                  + (f", błędy: {p.errors}" if p.errors else ""))
            for i, col in enumerate(p.columns, 1):
                unit = ""
                if col.get("unit"):
                    unit = f" [{col['unit']}{SCALED_ATTRS.get(col['attribute'], '')}, skaler {col['scaler']}]"
                print(f"  kol.{i:2d}: klasa {col['class_id']:2d} {col['obis']:18s} atr.{col['attribute']}{unit}")
            if any(col["attribute"] == 11 for col in p.columns):
                print("  ('?' = skaler z atr. 3 zastosowany do atr. 11 - założenie dla L+G, sprawdź z wyświetlaczem)")

            if not fetch and not a.no_test:
                res = test_access(c, p, meter_now)
                print(f"  dostęp selektor 2 (entry, ostatnie 2): {res['entry']}")
                for _, r in res.get("entry_rows", []):
                    print(f"      {r}")
                print(f"  dostęp selektor 1 (range, 2 okresy):   {res['range']}")
                for _, r in res.get("range_rows", []):
                    print(f"      {r}")
                continue

            rows = []
            if a.full:
                print("  czytam cały bufor (bez selekcji)...")
                rows, _ = decode_rows(p, c.get(7, obis, 2))
                rows.sort(key=lambda x: x[0] or datetime.min)
            else:
                if not p.period:
                    print("  profil bez okresu - użyj --full")
                    continue
                dt_to = a.dt_to or meter_now
                dt_from = a.dt_from or (dt_to - timedelta(seconds=p.period * a.last))
                rows = read_range(c, p, dt_from, dt_to, a.chunk)
            rows, merged = merge_duplicates(p, rows)
            gaps = check_gaps(p, rows)
            print(f"  zapisano {write_csv(p, rows, tag)} ({len(rows)} wierszy, scalonych duplikatów: {merged})")
            if gaps:
                print(f"  LUKI ({len(gaps)}):")
                for g0, g1, n in gaps[:20]:
                    print(f"    {g0} -> {g1}: brak {n} okresów")
            else:
                print("  ciągłość: bez luk")
        c.close()
        return 0
    except (DlmsError, RuntimeError, OSError) as e:
        print(f"\nBŁĄD: {e}{hint_for(e, a)}\nSzczegóły w {path}")
        return 1
    finally:
        t.close()


if __name__ == "__main__":
    sys.exit(main() or 0)
