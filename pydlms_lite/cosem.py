# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
cosem.py - wiedza o modelu COSEM: nazwy klas, jednostki, lista obiektów asocjacji, formatowanie wartości.
"""
from .axdr import DATE_TIME, OCTET_STRING, cosem_datetime_to_str

CLASS_NAMES = {
    1: "Data", 3: "Register", 4: "Extended register", 5: "Demand register", 6: "Register activation",
    7: "Profile generic", 8: "Clock", 9: "Script table", 10: "Schedule", 11: "Special days table",
    12: "Association SN", 15: "Association LN", 17: "SAP assignment", 18: "Image transfer",
    19: "IEC local port setup", 20: "Activity calendar", 21: "Register monitor",
    22: "Single action schedule", 23: "IEC HDLC setup", 24: "IEC twisted pair setup",
    26: "Utility tables", 27: "Modem configuration", 28: "Auto answer", 29: "Auto connect",
    40: "Push setup", 41: "TCP-UDP setup", 42: "IPv4 setup", 45: "GPRS modem setup",
    61: "Register table", 62: "Compact data", 63: "Status mapping", 64: "Security setup",
    70: "Disconnect control", 71: "Limiter",
}

# Blue Book, tabela jednostek (enum w scaler_unit)
UNITS = {
    1: "a", 2: "mo", 3: "wk", 4: "d", 5: "h", 6: "min", 7: "s", 8: "°", 9: "°C", 10: "waluta",
    11: "m", 12: "m/s", 13: "m3", 14: "m3", 15: "m3/h", 16: "m3/h", 17: "m3/d", 18: "m3/d",
    19: "l", 20: "kg", 21: "N", 22: "Nm", 23: "Pa", 24: "bar", 25: "J", 26: "J/h", 27: "W",
    28: "VA", 29: "var", 30: "Wh", 31: "VAh", 32: "varh", 33: "A", 34: "C", 35: "V", 36: "V/m",
    37: "F", 38: "Ω", 39: "Ωm2/m", 40: "Wb", 41: "T", 42: "A/m", 43: "H", 44: "Hz",
    45: "1/(Wh)", 46: "1/(varh)", 47: "1/(VAh)", 48: "V2h", 49: "A2h", 50: "kg/s", 51: "S",
    52: "K", 53: "1/(V2h)", 54: "1/(A2h)", 55: "1/m3", 56: "%", 57: "Ah",
    254: "inna", 255: "bez jednostki",
}

# Tryby dostępu atrybutów (Association LN wersja 0/1)
ATTR_ACCESS = {0: "brak", 1: "R", 2: "W", 3: "RW", 4: "R(auth)", 5: "W(auth)", 6: "RW(auth)"}
READABLE = {1, 3, 4, 6}


def obis_str(b: bytes) -> str:
    return f"{b[0]}-{b[1]}:{b[2]}.{b[3]}.{b[4]}.{b[5]}"


def fmt_value(v) -> str:
    """Czytelny opis DlmsValue (tekst, OBIS, data-czas albo surowe)."""
    if v is None:
        return "-"
    if v.tag == OCTET_STRING and isinstance(v.value, bytes):
        b = v.value
        stripped = b.rstrip(b"\x00")  # L+G dopełnia nazwy zerami do 16 B
        if stripped and all(32 <= c < 127 for c in stripped):
            pad = f", +{len(b) - len(stripped)}x00" if len(stripped) != len(b) else ""
            return f"'{stripped.decode()}'  ({b.hex().upper()}{pad})"
        if len(b) == 6:
            return f"{b.hex().upper()}  (OBIS {obis_str(b)})"
        if len(b) == 12:
            return f"{cosem_datetime_to_str(b)}  ({b.hex().upper()})"
        return b.hex().upper()
    if v.tag == DATE_TIME:
        return cosem_datetime_to_str(v.value)
    if isinstance(v.value, list):
        return "[" + ", ".join(fmt_value(x) for x in v.value) + "]"
    return repr(v)


def parse_scaler_unit(v) -> tuple[int, int]:
    """scaler_unit ::= structure {scaler integer, unit enum}."""
    items = v.value
    return items[0].value, items[1].value


def scaled(value, scaler: int):
    if not isinstance(value, (int, float)):
        return value
    if scaler >= 0:
        return value * (10 ** scaler)
    return round(value * (10 ** scaler), -scaler)


def parse_object_list(v) -> list[dict]:
    """
    object_list ::= array of structure {
        class_id long-unsigned, version unsigned, logical_name octet-string,
        access_rights structure { attribute_access array, method_access array } }
    Odporne na brak access_rights (część liczników).
    """
    out = []
    for entry in v.value:
        f = entry.value
        obj = {"class_id": f[0].value, "version": f[1].value,
               "obis": obis_str(f[2].value),
               "class_name": CLASS_NAMES.get(f[0].value, "?"),
               "attributes": {}, "methods": {}}
        if len(f) > 3 and isinstance(f[3].value, list) and f[3].value:
            attr_acc = f[3].value[0].value or []
            for a in attr_acc:
                af = a.value
                obj["attributes"][af[0].value] = af[1].value
            if len(f[3].value) > 1 and f[3].value[1].value:
                for m in f[3].value[1].value:
                    mf = m.value
                    obj["methods"][mf[0].value] = mf[1].value
        out.append(obj)
    return out


def readable_attributes(obj: dict) -> list[int]:
    """Atrybuty z prawem odczytu; gdy licznik nie podał praw - None (nie wiadomo)."""
    if not obj["attributes"]:
        return None
    return [a for a, m in obj["attributes"].items() if m in READABLE]


# ---------------------------------------------------------------------------
# Profile generic (klasa 7)
# ---------------------------------------------------------------------------
def parse_capture_objects(v) -> list[dict]:
    """capture_objects ::= array of structure {class_id, logical_name, attribute_index, data_index}."""
    out = []
    for e in v.value:
        f = e.value
        out.append({"class_id": f[0].value, "obis": obis_str(f[1].value),
                    "attribute": f[2].value, "data_index": f[3].value if len(f) > 3 else 0})
    return out


def datetime_to_cosem(dt) -> bytes:
    """datetime (czas lokalny licznika) -> 12 B; odchylenie nieokreślone, status nieokreślony."""
    dow = dt.isoweekday()
    return (dt.year.to_bytes(2, "big") + bytes([dt.month, dt.day, dow, dt.hour, dt.minute, dt.second, 0xFF])
            + b"\x80\x00" + b"\xFF")


def entry_descriptor(from_entry: int, to_entry: int, from_col: int = 1, to_col: int = 0) -> bytes:
    """Selektor 2 (entry_descriptor). to_entry=0 -> do końca, to_col=0 -> wszystkie kolumny."""
    return (b"\x02"  # access_selector = 2
            + bytes([0x02, 0x04])
            + b"\x06" + from_entry.to_bytes(4, "big") + b"\x06" + to_entry.to_bytes(4, "big")
            + b"\x12" + from_col.to_bytes(2, "big") + b"\x12" + to_col.to_bytes(2, "big"))


def range_descriptor(dt_from, dt_to, clock_obis: bytes = bytes([0, 0, 1, 0, 0, 255])) -> bytes:
    """Selektor 1 (range_descriptor) po zegarze 0-0:1.0.0.255 atr. 2; wszystkie kolumny."""
    restricting = (bytes([0x02, 0x04]) + b"\x12\x00\x08" + b"\x09\x06" + clock_obis
                   + b"\x0F\x02" + b"\x12\x00\x00")
    return (b"\x01"  # access_selector = 1
            + bytes([0x02, 0x04]) + restricting
            + b"\x09\x0C" + datetime_to_cosem(dt_from)
            + b"\x09\x0C" + datetime_to_cosem(dt_to)
            + b"\x01\x00")  # selected_values: pusta tablica = wszystkie kolumny


# ---------------------------------------------------------------------------
# Association LN (klasa 15) i Security setup (klasa 64) - odczyt klientem publicznym
# ---------------------------------------------------------------------------
MECHANISMS = {0: "brak (lowest)", 1: "LLS (hasło)", 2: "HLS (producenta)", 3: "HLS-MD5", 4: "HLS-SHA1",
              5: "HLS-GMAC", 6: "HLS-SHA256", 7: "HLS-ECDSA"}
APP_CONTEXTS = {1: "LN bez szyfrowania", 2: "SN bez szyfrowania", 3: "LN z szyfrowaniem", 4: "SN z szyfrowaniem"}
SECURITY_POLICY_V0 = {0: "brak", 1: "wszystko uwierzytelniane", 2: "wszystko szyfrowane",
                      3: "uwierzytelniane i szyfrowane"}
SECURITY_POLICY_V1_BITS = {2: "uwierzytelniane żądania", 3: "szyfrowane żądania", 4: "podpisane żądania",
                           5: "uwierzytelniane odpowiedzi", 6: "szyfrowane odpowiedzi", 7: "podpisane odpowiedzi"}
SECURITY_SUITES = {0: "Suite 0 (AES-GCM-128)", 1: "Suite 1 (ECDH P-256, AES-GCM-128)",
                   2: "Suite 2 (ECDH P-384, AES-GCM-256)"}
SORT_METHODS = {1: "FIFO", 2: "LIFO", 3: "największe", 4: "najmniejsze", 5: "najbliżej zera", 6: "najdalej od zera"}


def last_component(v) -> int | None:
    """Ostatni element nazwy OID (structure liczb albo octet-string BER) - id mechanizmu/kontekstu."""
    if v is None:
        return None
    if isinstance(v.value, list) and v.value:
        return v.value[-1].value
    if isinstance(v.value, bytes) and v.value:
        return v.value[-1]
    return None


def describe_policy(v, version: int = 0) -> str:
    """Security setup v0: enum 0..3. v1+: enum z flagami bitowymi (bit 2 = 0x04 ... bit 7 = 0x80)."""
    if v is None:
        return "?"
    val = v.value
    if isinstance(val, str):  # gdyby licznik zwrócił bit-string
        val = int(val, 2) if val else 0
    if not isinstance(val, int):
        return repr(v)
    if version == 0:
        return f"{val} = {SECURITY_POLICY_V0.get(val, '?')}"
    bits = [name for bit, name in SECURITY_POLICY_V1_BITS.items() if val & (1 << bit)]
    return f"0x{val:02X} = {', '.join(bits) or 'brak'}"


def conformance_from_value(v) -> list[str]:
    """xDLMS_context_info.conformance (bit-string 24) -> nazwy usług."""
    from .apdu import conformance_names
    if v is None or not isinstance(v.value, str) or not v.value:
        return []
    return conformance_names(int(v.value.ljust(24, "0")[:24], 2))
