# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
hdlc.py - warstwa łącza HDLC dla DLMS/COSEM (IEC 62056-46 / Green Book, rozdz. HDLC).

Zakres (krok 1):
  - FCS/HCS CRC-16 (wariant X.25 / RFC 1662)
  - kodowanie adresów klienta i serwera
  - budowa ramek: SNRM, DISC, I, RR
  - parsowanie ramek (UA, DM, FRMR, I, RR, RNR) z weryfikacją HCS i FCS
  - parsowanie parametrów negocjacji z UA
  - wyszukiwanie kompletnych ramek w strumieniu bajtów

Bez zależności zewnętrznych.
"""

FLAG = 0x7E

# Pola sterujące (bit P/F = 0x10 ustawiony)
CTRL_SNRM = 0x93
CTRL_DISC = 0x53
CTRL_UA = 0x73
CTRL_DM = 0x1F
CTRL_FRMR = 0x97
CTRL_UI = 0x13

# Nagłówek LLC (IEC 62056-46, 8.1)
LLC_REQUEST = bytes([0xE6, 0xE6, 0x00])
LLC_RESPONSE = bytes([0xE6, 0xE7, 0x00])


# ---------------------------------------------------------------------------
# CRC-16 (X.25): poly 0x1021 odbity = 0x8408, init 0xFFFF, xorout 0xFFFF,
# w ramce zapisywane LSB jako pierwszy.
# ---------------------------------------------------------------------------
def _make_table():
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_CRC_TABLE = _make_table()


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc = (crc >> 8) ^ _CRC_TABLE[(crc ^ b) & 0xFF]
    return crc ^ 0xFFFF


def crc_bytes(data: bytes) -> bytes:
    c = crc16(data)
    return bytes([c & 0xFF, c >> 8])


# ---------------------------------------------------------------------------
# Adresy
# ---------------------------------------------------------------------------
def encode_client_address(client: int) -> bytes:
    """Adres klienta: 1 bajt, (adres << 1) | 1."""
    if not 0 <= client <= 0x7F:
        raise ValueError("adres klienta musi być 0..127")
    return bytes([(client << 1) | 1])


def encode_server_address(logical: int, physical: int | None = None, size: int = 1) -> bytes:
    """
    Adres serwera: część górna (logical) i dolna (physical).
      size=1: tylko logical (7 bitów)               -> 1 bajt
      size=2: logical 7 bitów + physical 7 bitów     -> 2 bajty
      size=4: logical 14 bitów + physical 14 bitów   -> 4 bajty
    Każdy bajt niesie 7 bitów adresu w bitach 7..1; bit 0 = 1 tylko w ostatnim bajcie.
    """
    if size == 1:
        if physical not in (None, 0):
            raise ValueError("size=1 nie przenosi adresu fizycznego")
        parts = [logical & 0x7F]
    elif size == 2:
        if physical is None:
            raise ValueError("size=2 wymaga adresu fizycznego")
        parts = [logical & 0x7F, physical & 0x7F]
    elif size == 4:
        if physical is None:
            raise ValueError("size=4 wymaga adresu fizycznego")
        parts = [(logical >> 7) & 0x7F, logical & 0x7F,
                 (physical >> 7) & 0x7F, physical & 0x7F]
    else:
        raise ValueError("size musi być 1, 2 albo 4")
    out = bytearray(p << 1 for p in parts)
    out[-1] |= 1
    return bytes(out)


def decode_address(buf: bytes, pos: int) -> tuple[list[int], int]:
    """Czyta adres HDLC (bajty aż do bitu 0 = 1). Zwraca (lista 7-bitowych części, nowa pozycja)."""
    parts = []
    while True:
        if pos >= len(buf):
            raise ValueError("adres urwany")
        b = buf[pos]
        parts.append(b >> 1)
        pos += 1
        if b & 1:
            break
        if len(parts) > 4:
            raise ValueError("adres dłuższy niż 4 bajty")
    return parts, pos


# ---------------------------------------------------------------------------
# Budowa ramek
# ---------------------------------------------------------------------------
def build_frame(dst: bytes, src: bytes, control: int, info: bytes = b"", segmented: bool = False) -> bytes:
    """
    Ramka: 7E | format(2) | dst | src | ctrl | [HCS(2) | info] | FCS(2) | 7E
    Format: 0xA (typ 3) w 4 górnych bitach, bit S (segmentacja), 11 bitów długości
    (długość liczona bez flag).
    """
    header_len = 2 + len(dst) + len(src) + 1
    length = header_len + 2  # + FCS
    if info:
        length += 2 + len(info)  # + HCS + info
    if length > 0x7FF:
        raise ValueError("ramka za długa")
    fmt = 0xA000 | (0x0800 if segmented else 0) | length
    header = bytes([fmt >> 8, fmt & 0xFF]) + dst + src + bytes([control])
    body = header
    if info:
        body += crc_bytes(header) + info
    return bytes([FLAG]) + body + crc_bytes(body) + bytes([FLAG])


def ctrl_i(ns: int, nr: int, poll: bool = True) -> int:
    """Ramka I: RRR P SSS 0."""
    return ((nr & 7) << 5) | (0x10 if poll else 0) | ((ns & 7) << 1)


def ctrl_rr(nr: int, poll: bool = True) -> int:
    """Ramka RR: RRR P 0001."""
    return ((nr & 7) << 5) | (0x10 if poll else 0) | 0x01


def build_snrm(dst: bytes, src: bytes, params: dict | None = None) -> bytes:
    """SNRM; bez parametrów licznik przyjmuje wartości domyślne (128 B, okno 1)."""
    info = encode_snrm_params(params) if params else b""
    return build_frame(dst, src, CTRL_SNRM, info)


def build_disc(dst: bytes, src: bytes) -> bytes:
    return build_frame(dst, src, CTRL_DISC)


def encode_snrm_params(p: dict) -> bytes:
    """Parametry negocjacji (format 0x81, grupa 0x80) - ISO/IEC 13239."""
    def val(tag, v, n):
        return bytes([tag, n]) + v.to_bytes(n, "big")
    group = b""
    if "max_info_tx" in p:
        group += val(0x05, p["max_info_tx"], 1 if p["max_info_tx"] < 256 else 2)
    if "max_info_rx" in p:
        group += val(0x06, p["max_info_rx"], 1 if p["max_info_rx"] < 256 else 2)
    if "window_tx" in p:
        group += val(0x07, p["window_tx"], 4)
    if "window_rx" in p:
        group += val(0x08, p["window_rx"], 4)
    return bytes([0x81, 0x80, len(group)]) + group


def decode_snrm_params(info: bytes) -> dict:
    """Parsuje pole info z UA. Klucze z perspektywy LICZNIKA (tx = co licznik wysyła)."""
    out = {}
    if len(info) < 3 or info[0] != 0x81 or info[1] != 0x80:
        return out
    end = 3 + info[2]
    pos = 3
    names = {0x05: "max_info_tx", 0x06: "max_info_rx", 0x07: "window_tx", 0x08: "window_rx"}
    while pos + 2 <= min(end, len(info)):
        tag, n = info[pos], info[pos + 1]
        v = int.from_bytes(info[pos + 2:pos + 2 + n], "big")
        out[names.get(tag, f"0x{tag:02X}")] = v
        pos += 2 + n
    return out


# ---------------------------------------------------------------------------
# Parsowanie
# ---------------------------------------------------------------------------
class HdlcFrame:
    def __init__(self, raw, dst_parts, src_parts, control, info, segmented, hcs_ok, fcs_ok):
        self.raw = raw
        self.dst = dst_parts
        self.src = src_parts
        self.control = control
        self.info = info
        self.segmented = segmented
        self.hcs_ok = hcs_ok
        self.fcs_ok = fcs_ok

    @property
    def kind(self) -> str:
        c = self.control
        if c & 0x01 == 0:
            return "I"
        if c & 0x0F == 0x01:
            return "RR"
        if c & 0x0F == 0x05:
            return "RNR"
        base = c & 0xEF  # bez bitu P/F
        return {0x83: "SNRM", 0x43: "DISC", 0x63: "UA", 0x0F: "DM",
                0x87: "FRMR", 0x03: "UI"}.get(base, f"?0x{c:02X}")

    @property
    def ns(self):
        return (self.control >> 1) & 7

    @property
    def nr(self):
        return (self.control >> 5) & 7

    @property
    def final(self):
        return bool(self.control & 0x10)

    def describe(self) -> str:
        s = f"{self.kind} dst={self.dst} src={self.src} ctrl=0x{self.control:02X}"
        if self.kind in ("I", "RR", "RNR"):
            s += f" N(R)={self.nr}"
        if self.kind == "I":
            s += f" N(S)={self.ns}"
        if self.segmented:
            s += " SEG"
        if self.info:
            s += f" info={len(self.info)}B"
        if not (self.hcs_ok and self.fcs_ok):
            s += f" [HCS {'OK' if self.hcs_ok else 'BŁĄD'} / FCS {'OK' if self.fcs_ok else 'BŁĄD'}]"
        return s


def parse_frame(raw: bytes) -> HdlcFrame:
    """raw = pełna ramka z flagami 7E na obu końcach."""
    if len(raw) < 9 or raw[0] != FLAG or raw[-1] != FLAG:
        raise ValueError("to nie jest ramka HDLC")
    body = raw[1:-1]
    fmt = (body[0] << 8) | body[1]
    if fmt >> 12 != 0xA:
        raise ValueError(f"nieznany format ramki 0x{fmt:04X}")
    length = fmt & 0x7FF
    if length != len(body):
        raise ValueError(f"długość w nagłówku {length} != faktyczna {len(body)}")
    segmented = bool(fmt & 0x0800)
    dst, pos = decode_address(body, 2)
    src, pos = decode_address(body, pos)
    control = body[pos]
    pos += 1
    fcs_ok = crc16(body[:-2]) == int.from_bytes(body[-2:], "little")
    info = b""
    hcs_ok = True
    if len(body) > pos + 2:  # jest HCS i info
        hcs_ok = crc16(body[:pos]) == int.from_bytes(body[pos:pos + 2], "little")
        info = bytes(body[pos + 2:-2])
    return HdlcFrame(raw, dst, src, control, info, segmented, hcs_ok, fcs_ok)


def extract_frame(buf: bytearray) -> bytes | None:
    """
    Wyjmuje z bufora pierwszą kompletną ramkę (usuwa ją i śmieci przed nią).
    Zwraca None, jeśli ramka jeszcze niekompletna.
    """
    while buf:
        start = buf.find(FLAG)
        if start < 0:
            buf.clear()
            return None
        if start:
            del buf[:start]
        # sąsiednie flagi 7E 7E - pomiń pierwszą
        if len(buf) >= 2 and buf[1] == FLAG:
            del buf[0]
            continue
        if len(buf) < 3:
            return None
        fmt = (buf[1] << 8) | buf[2]
        if fmt >> 12 != 0xA:
            del buf[0]  # to nie był początek ramki
            continue
        total = (fmt & 0x7FF) + 2
        if len(buf) < total:
            return None
        if buf[total - 1] != FLAG:
            del buf[0]
            continue
        frame = bytes(buf[:total])
        del buf[:total]
        return frame
    return None


def hexs(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)
