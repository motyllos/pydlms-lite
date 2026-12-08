# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
keys.py - wczytywanie kluczy z pliku XML 'securityfile' (przykład: examples/keys.example.xml).

Zwraca dla wskazanego licznika i asocjacji: GUEK (unicast), GAK (authentication), GBEK (broadcast),
master (KEK) i hasło LLS. Domyślnie bierze sekcję type="current" (fallback: "default").

Zasada: skrypty odczytowe potrzebują wyłącznie asocjacji 'read' - master/managed/fwu nie powinny
leżeć na hoście zbierającym dane.
"""
import xml.etree.ElementTree as ET

KEY_ALIASES = {"unicast": "guek", "authentication": "gak", "broadcast": "gbek", "master": "kek"}


def load_keys(path: str, serial: str | None = None, assoc: str = "read", key_type: str = "current") -> dict:
    root = ET.parse(path).getroot()
    meters = root.findall(".//meter_keys")
    if not meters:
        raise ValueError("brak <meter_keys> w pliku")
    if serial:
        m = [x for x in meters if serial in (x.get("serial_number"), x.get("meter_id"), x.get("cover_name"))]
        if not m:
            raise ValueError(f"licznik {serial} nie występuje w pliku "
                             f"(są: {', '.join(x.get('serial_number', '?') for x in meters)})")
        meter = m[0]
    elif len(meters) == 1:
        meter = meters[0]
    else:
        raise ValueError("plik zawiera wiele liczników - podaj numer seryjny")
    types = {t.get("name"): t for t in meter.findall("type")}
    t = types.get(key_type) or types.get("default")
    if t is None:
        raise ValueError(f"brak sekcji type={key_type}/default")
    a = [x for x in t.findall("assoc") if x.get("name") == assoc]
    if not a:
        raise ValueError(f"brak asocjacji '{assoc}' (są: {', '.join(x.get('name') for x in t.findall('assoc'))})")
    a = a[0]
    out = {"meter_id": meter.get("meter_id"), "serial": meter.get("serial_number"), "assoc": assoc,
           "type": t.get("name")}
    for k in a.findall("./keys/key"):
        name = KEY_ALIASES.get(k.get("name"), k.get("name"))
        out[name] = bytes.fromhex(k.get("hexvalue"))
    pw = a.find("password")
    if pw is not None and pw.get("hexvalue"):
        out["password"] = bytes.fromhex(pw.get("hexvalue"))
    return out


def describe(keys: dict) -> str:
    """Opis bez ujawniania kluczy (do logów): tylko obecność i długość."""
    parts = [f"{keys['meter_id']} assoc={keys['assoc']} ({keys['type']})"]
    for k in ("guek", "gak", "gbek", "kek"):
        if k in keys:
            parts.append(f"{k.upper()}={len(keys[k])}B")
    if "password" in keys:
        parts.append(f"hasło={len(keys['password'])} znaków")
    return ", ".join(parts)
