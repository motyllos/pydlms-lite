# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
axdr.py - dekodowanie i kodowanie danych DLMS (A-XDR, Green Book: Data ::= CHOICE).

Dekoder zwraca obiekty Pythona; typ DLMS zachowany w klasie DlmsValue (do logów i analizy).
"""
import struct
from datetime import datetime, timedelta, timezone

# Tagi typów (IEC 62056-6-2 / Blue Book, tab. "Data")
NULL = 0x00
ARRAY = 0x01
STRUCTURE = 0x02
BOOLEAN = 0x03
BIT_STRING = 0x04
INT32 = 0x05
UINT32 = 0x06
OCTET_STRING = 0x09
VISIBLE_STRING = 0x0A
UTF8_STRING = 0x0C
BCD = 0x0D
INT8 = 0x0F
INT16 = 0x10
UINT8 = 0x11
UINT16 = 0x12
COMPACT_ARRAY = 0x13
INT64 = 0x14
UINT64 = 0x15
ENUM = 0x16
FLOAT32 = 0x17
FLOAT64 = 0x18
DATE_TIME = 0x19
DATE = 0x1A
TIME = 0x1B
DONT_CARE = 0xFF

TYPE_NAMES = {
    0x00: "null", 0x01: "array", 0x02: "structure", 0x03: "boolean", 0x04: "bit-string",
    0x05: "int32", 0x06: "uint32", 0x09: "octet-string", 0x0A: "visible-string",
    0x0C: "utf8-string", 0x0D: "bcd", 0x0F: "int8", 0x10: "int16", 0x11: "uint8",
    0x12: "uint16", 0x13: "compact-array", 0x14: "int64", 0x15: "uint64", 0x16: "enum",
    0x17: "float32", 0x18: "float64", 0x19: "date-time", 0x1A: "date", 0x1B: "time",
}

_FIXED = {  # tag: (rozmiar, format struct)
    INT8: (1, ">b"), INT16: (2, ">h"), INT32: (4, ">i"), INT64: (8, ">q"),
    UINT8: (1, ">B"), UINT16: (2, ">H"), UINT32: (4, ">I"), UINT64: (8, ">Q"),
    ENUM: (1, ">B"), FLOAT32: (4, ">f"), FLOAT64: (8, ">d"), BCD: (1, ">b"),
}


class DlmsValue:
    def __init__(self, tag, value):
        self.tag = tag
        self.value = value

    @property
    def type_name(self):
        return TYPE_NAMES.get(self.tag, f"0x{self.tag:02X}")

    def plain(self):
        """Wartość bez opakowań (rekurencyjnie)."""
        if isinstance(self.value, list):
            return [v.plain() for v in self.value]
        return self.value

    def __repr__(self):
        if isinstance(self.value, list):
            return f"{self.type_name}[{', '.join(repr(v) for v in self.value)}]"
        if isinstance(self.value, bytes):
            return f"{self.type_name}({self.value.hex().upper()})"
        return f"{self.type_name}({self.value!r})"


def decode_length(buf: bytes, pos: int) -> tuple[int, int]:
    """Długość BER: <0x80 jednobajtowa, 0x8N = N kolejnych bajtów."""
    b = buf[pos]
    if b < 0x80:
        return b, pos + 1
    n = b & 0x7F
    return int.from_bytes(buf[pos + 1:pos + 1 + n], "big"), pos + 1 + n


def encode_length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def decode(buf: bytes, pos: int = 0) -> tuple[DlmsValue, int]:
    tag = buf[pos]
    pos += 1
    if tag == NULL or tag == DONT_CARE:
        return DlmsValue(tag, None), pos
    if tag in (ARRAY, STRUCTURE):
        n, pos = decode_length(buf, pos)
        items = []
        for _ in range(n):
            v, pos = decode(buf, pos)
            items.append(v)
        return DlmsValue(tag, items), pos
    if tag == BOOLEAN:
        return DlmsValue(tag, buf[pos] != 0), pos + 1
    if tag == BIT_STRING:
        nbits, pos = decode_length(buf, pos)
        nbytes = (nbits + 7) // 8
        bits = "".join(f"{b:08b}" for b in buf[pos:pos + nbytes])[:nbits]
        return DlmsValue(tag, bits), pos + nbytes
    if tag in (OCTET_STRING, VISIBLE_STRING, UTF8_STRING):
        n, pos = decode_length(buf, pos)
        raw = bytes(buf[pos:pos + n])
        if len(raw) != n:
            raise ValueError("string urwany")
        if tag == VISIBLE_STRING:
            return DlmsValue(tag, raw.decode("ascii", errors="replace")), pos + n
        if tag == UTF8_STRING:
            return DlmsValue(tag, raw.decode("utf-8", errors="replace")), pos + n
        return DlmsValue(tag, raw), pos + n
    if tag in _FIXED:
        size, fmt = _FIXED[tag]
        return DlmsValue(tag, struct.unpack(fmt, buf[pos:pos + size])[0]), pos + size
    if tag == DATE_TIME:
        return DlmsValue(tag, bytes(buf[pos:pos + 12])), pos + 12
    if tag == DATE:
        return DlmsValue(tag, bytes(buf[pos:pos + 5])), pos + 5
    if tag == TIME:
        return DlmsValue(tag, bytes(buf[pos:pos + 4])), pos + 4
    if tag == COMPACT_ARRAY:
        raise NotImplementedError("compact-array - do zrobienia w kolejnym kroku")
    raise ValueError(f"nieznany typ danych 0x{tag:02X} na pozycji {pos - 1}")


# ---------------------------------------------------------------------------
# Kodowanie (na razie tylko to, co potrzebne do zapytań)
# ---------------------------------------------------------------------------
def enc_octet_string(b: bytes) -> bytes:
    return bytes([OCTET_STRING]) + encode_length(len(b)) + b


def enc_uint8(v): return bytes([UINT8, v & 0xFF])
def enc_uint16(v): return bytes([UINT16]) + v.to_bytes(2, "big")
def enc_uint32(v): return bytes([UINT32]) + v.to_bytes(4, "big")
def enc_int8(v): return bytes([INT8]) + struct.pack(">b", v)


def enc_structure(*items: bytes) -> bytes:
    return bytes([STRUCTURE]) + encode_length(len(items)) + b"".join(items)


# ---------------------------------------------------------------------------
# Data/czas COSEM (12 bajtów, Blue Book 4.1.6.1)
# ---------------------------------------------------------------------------
def cosem_datetime_to_str(b: bytes) -> str:
    """Zwraca czytelny opis; pola 0xFF/0xFFFF = 'nieokreślone'."""
    if len(b) != 12:
        return f"(date-time {len(b)}B: {b.hex()})"
    year = int.from_bytes(b[0:2], "big")
    month, day, dow, hour, minute, sec, hund = b[2], b[3], b[4], b[5], b[6], b[7], b[8]
    dev = int.from_bytes(b[9:11], "big", signed=True)
    status = b[11]

    def f(v, w, undef):
        return "*" * w if v == undef else f"{v:0{w}d}"
    s = (f"{f(year, 4, 0xFFFF)}-{f(month, 2, 0xFF)}-{f(day, 2, 0xFF)} "
         f"{f(hour, 2, 0xFF)}:{f(minute, 2, 0xFF)}:{f(sec, 2, 0xFF)}")
    if hund not in (0xFF, 0):
        s += f".{hund:02d}"
    if dev != -32768:  # 0x8000 = nieokreślone
        s += f" dev={dev}min"
    if status != 0xFF:
        s += f" status=0x{status:02X}"
        if status & 0x80:
            s += "(DST)"
    return s


def cosem_datetime_to_dt(b: bytes):
    """datetime (z tz jeśli podano odchylenie) albo None gdy pola nieokreślone."""
    if len(b) != 12:
        return None
    year = int.from_bytes(b[0:2], "big")
    if year == 0xFFFF or 0xFF in (b[2], b[3], b[5], b[6]):
        return None
    sec = 0 if b[7] == 0xFF else b[7]
    dt = datetime(year, b[2], b[3], b[5], b[6], sec)
    dev = int.from_bytes(b[9:11], "big", signed=True)
    if dev != -32768:
        # Blue Book: deviation = minuty od czasu lokalnego do UTC (UTC = local + dev).
        # Uwaga: część liczników stosuje odwrotny znak - sprawdzić w praktyce.
        dt = dt.replace(tzinfo=timezone(timedelta(minutes=-dev)))
    return dt
