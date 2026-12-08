#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
scripts/inspect_security.py - rozpoznanie zabezpieczeń licznika KLIENTEM PUBLICZNYM (bez kluczy).

Nic nie loguje się z hasłem ani kluczem, więc nie zwiększa liczników nieudanych logowań.
Czyta z listy obiektów:
  - każdą Association LN (klasa 15): adres klienta/serwera (atr. 3), kontekst aplikacji (atr. 4),
    xDLMS (atr. 5), mechanizm uwierzytelnienia (atr. 6), status (atr. 8), wskazanie Security setup (atr. 9)
  - każdy Security setup (klasa 64): polityka (atr. 2), suite (atr. 3), system title klienta/serwera (atr. 4, 5)
  - liczniki ramek: obiekty 0-x:43.1.y.255 (klasa 1)
  - opcjonalnie sprawdza plik kluczy (--keys) - wypisuje tylko obecność i długości, nie wartości

Przykład:
  python3 scripts/inspect_security.py --tcp 192.168.1.51:4001 --no-rlrq --keys keys/meter_keys.xml
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import logging
import sys

from pydlms_lite.cli import (add_connection_args, describe_target, hint_for, make_client, make_transport,
                      resolve_args, setup_logging)
from pydlms_lite.client import DlmsError
from pydlms_lite.cosem import (APP_CONTEXTS, MECHANISMS, SECURITY_SUITES, conformance_from_value, describe_policy,
                        fmt_value, last_component, parse_object_list)
from pydlms_lite.keys import describe as describe_keys, load_keys


def g(c, cls, obis, attr):
    try:
        return c.get(cls, obis, attr), None
    except DlmsError as e:
        return None, str(e).split(": ", 1)[-1]
    except Exception as e:
        logging.exception("%s/%s", obis, attr)
        return None, f"dekodowanie: {e}"


def main():
    ap = argparse.ArgumentParser(description="DLMS: rozpoznanie zabezpieczeń (klient publiczny)")
    add_connection_args(ap)
    ap.add_argument("--keys", help="plik XML z kluczami (tylko weryfikacja kompletności)")
    a = resolve_args(ap.parse_args())
    path = setup_logging("security", a.verbose)
    print(f"log: {path}\nCel: {describe_target(a)}")
    if a.client != 16 or a.password:
        print("skrypt działa wyłącznie klientem publicznym 16 bez hasła")
        return 2

    t = make_transport(a)
    try:
        c = make_client(a, t)
        c.connect_link()
        c.associate()
        objs = parse_object_list(c.get(15, "0-0:40.0.0.255", 2))
        assocs = [o for o in objs if o["class_id"] == 15]
        secs = [o for o in objs if o["class_id"] == 64]
        fcs = [o for o in objs if o["class_id"] == 1 and o["obis"].split(":")[1].startswith("43.1.")]
        print(f"obiektów: {len(objs)}; asocjacji: {len(assocs)}, security setup: {len(secs)}, "
              f"liczników ramek: {len(fcs)}")

        print("\n== Asocjacje (klasa 15) ==")
        for o in assocs:
            ob = o["obis"]
            print(f"\n{ob}  (wersja {o['version']})")
            v, e = g(c, 15, ob, 3)
            if v is not None:
                cl, sv = v.value[0].value, v.value[1].value
                print(f"  klient SAP {cl}, serwer SAP {sv}")
            else:
                print(f"  partnerzy: ! {e}")
            v, e = g(c, 15, ob, 4)
            ctx = last_component(v)
            print(f"  kontekst aplikacji: {ctx} = {APP_CONTEXTS.get(ctx, '?')}" if v is not None else f"  kontekst: ! {e}")
            v, e = g(c, 15, ob, 6)
            mech = last_component(v)
            print(f"  mechanizm: {mech} = {MECHANISMS.get(mech, '?')}" if v is not None else f"  mechanizm: ! {e}")
            v, e = g(c, 15, ob, 5)
            if v is not None and isinstance(v.value, list) and len(v.value) >= 4:
                f = v.value
                conf = conformance_from_value(f[0])
                print(f"  xDLMS: max odbiór {f[1].value}, max nadawanie {f[2].value}, wersja {f[3].value}")
                if conf:
                    print(f"  conformance: {', '.join(conf)}")
            elif e:
                print(f"  xDLMS: ! {e}")
            v, e = g(c, 15, ob, 9)
            if v is not None:
                print(f"  security setup: {fmt_value(v)}")
            elif o["version"] >= 1:
                print(f"  security setup: ! {e}")

        print("\n== Security setup (klasa 64) ==")
        for o in secs:
            ob = o["obis"]
            print(f"\n{ob}  (wersja {o['version']})")
            v, e = g(c, 64, ob, 2)
            print(f"  polityka: {describe_policy(v, o['version'])}" if v is not None else f"  polityka: ! {e}")
            v, e = g(c, 64, ob, 3)
            print(f"  suite: {SECURITY_SUITES.get(v.value, v.value)}" if v is not None else f"  suite: ! {e}")
            for attr, name in ((4, "system title klienta"), (5, "system title licznika")):
                v, e = g(c, 64, ob, attr)
                print(f"  {name}: {fmt_value(v) if v is not None else '! ' + e}")

        print("\n== Liczniki ramek (0-x:43.1.y.255) ==")
        for o in fcs:
            v, e = g(c, 1, o["obis"], 2)
            print(f"  {o['obis']:18s} {fmt_value(v) if v is not None else '! ' + e}")
        if not fcs:
            print("  brak w liście obiektów klienta publicznego")

        c.close()
    except (DlmsError, RuntimeError, OSError) as e:
        print(f"\nBŁĄD: {e}{hint_for(e, a)}\nSzczegóły w {path}")
        return 1
    finally:
        t.close()

    if a.keys:
        print("\n== Plik kluczy ==")
        for name in ("public", "read", "managed", "fwu"):
            try:
                print(f"  {describe_keys(load_keys(a.keys, None, name))}")
            except ValueError as e:
                print(f"  {name}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
