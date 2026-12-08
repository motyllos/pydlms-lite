#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
meter_sim.py - prosty symulator licznika DLMS/HDLC na wirtualnym porcie (pty), do testów bez sprzętu.

UWAGA: symulator używa tych samych modułów co klient, więc wykrywa błędy logiki sesji
(numeracja ramek, segmentacja, bloki), ale NIE potwierdza zgodności z prawdziwym licznikiem.
To robi dopiero test na sprzęcie.

Uruchom:  python3 meter_sim.py            -> wypisze ścieżkę portu, np. /dev/pts/5
Opcje:    --physical 17 --addr-size 2    -> licznik odpowiada tylko na ten adres
          --password 12345678            -> wymaga LLS z tym hasłem
          --max-info 32                  -> mała ramka wymusza segmentację HDLC
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import os
import pty
import socket
import tty

from pydlms_lite import hdlc as H
from pydlms_lite.apdu import obis_to_bytes
from datetime import datetime, timedelta

from pydlms_lite.axdr import cosem_datetime_to_dt, decode, decode_length
from pydlms_lite.cosem import datetime_to_cosem

PROFILE_OBIS = "1-1:99.1.0.255"
NULL_TS = False
PERIOD = 900


def profile_rows():
    """
    Profil jak w L+G e650: 200 okresów 15-min do ostatniego pełnego kwadransu, luka 3 okresów
    (zanik zasilania), duplikat znacznika o północy ze statusem 0x080008 (zdarzenie).
    """
    now = datetime.now().replace(second=0, microsecond=0)
    end = now - timedelta(minutes=now.minute % 15)
    rows = []
    for i in range(200):
        ts = end - timedelta(seconds=PERIOD * (199 - i))
        if 120 <= i < 123:
            continue  # luka
        rows.append((ts, 0x800008, 1000000 + i * 25, 25))
        if ts.hour == 0 and ts.minute == 0:
            rows.append((ts, 0x080008, 1000000 + i * 25, 25))
    return rows


def ring_order(rows, write_pos=150):
    """Fizyczne pozycje bufora cyklicznego: najnowszy wpis leży w środku, nie na końcu."""
    k = len(rows) - write_pos
    return rows[k:] + rows[:k]


def encode_rows(rows):
    out = bytes([0x01, len(rows)]) if len(rows) < 128 else bytes([0x01, 0x81, len(rows)])
    for k, (ts, st, energy, inc) in enumerate(rows):
        # e650 (zaobserwowane): pełny czas w każdym wierszu; NULL_TS=True -> czas tylko w pierwszym wierszu
        tsb = (b"\x09\x0C" + datetime_to_cosem(ts)) if (k == 0 or not NULL_TS) else b"\x00"
        out += (b"\x02\x04" + tsb + b"\x06" + st.to_bytes(4, "big") + b"\x06" + energy.to_bytes(4, "big")
                + b"\x06" + inc.to_bytes(4, "big"))
    return out


def profile_response(attr, sel):
    if attr == 3:
        cols = [(8, "0-0:1.0.0.255", 2), (3, "0-0:96.240.12.255", 18), (3, "1-1:1.8.0.255", 2), (3, "1-1:32.7.0.255", 11)]
        return bytes([0x01, len(cols)]) + b"".join(
            b"\x02\x04\x12" + c.to_bytes(2, "big") + b"\x09\x06" + obis_to_bytes(o) + bytes([0x0F, at]) + b"\x12\x00\x00"
            for c, o, at in cols)
    if attr == 4:
        return b"\x06" + PERIOD.to_bytes(4, "big")
    if attr == 7:
        return b"\x06" + len(profile_rows()).to_bytes(4, "big")
    if attr == 5:
        return b"\x16\x01"
    if attr == 8:
        return b"\x06" + (4000).to_bytes(4, "big")
    if attr == 2:
        rows = profile_rows()
        if sel and sel[0] == 2:
            frm = int.from_bytes(sel[4:8], "big")
            to = int.from_bytes(sel[9:13], "big") or len(rows)
            rows = ring_order(rows)[frm - 1:to]
        elif sel and sel[0] == 1:
            v, _ = decode(sel, 1)
            dfrom = cosem_datetime_to_dt(v.value[1].value)
            dto = cosem_datetime_to_dt(v.value[2].value)
            rows = [r for r in rows if dfrom <= r[0] <= dto]
        return encode_rows(rows)
    return None

LOGICAL_DEVICE_NAME = b"SIM0000012345678"
OBJECTS = {
    (1, "0-0:42.0.0.255", 2): bytes([0x09, len(LOGICAL_DEVICE_NAME)]) + LOGICAL_DEVICE_NAME,
    (1, "0-0:96.1.0.255", 2): bytes([0x09, 8]) + b"12345678",
    (1, "0-0:96.1.1.255", 2): bytes([0x0A, 90]) + (b"DLUGI-IDENT-" * 8)[:90],  # wymusza segmentację HDLC
    (8, "0-0:1.0.0.255", 2): bytes.fromhex("090C07EA0B19030F1E0000FFC400"),
    (15, "0-0:40.0.0.255", 1): bytes.fromhex("0906") + obis_to_bytes("0-0:40.0.0.255"),
    (1, "0-0:43.1.0.255", 2): bytes.fromhex("0600000F3F"),
}
# ---- SN (short name) jak L+G ZMD B40 - dane z logu MAP110 (numer seryjny zmieniony) ----
SN_NAMES = [0xFD00, 0xFD08, 0x0400, 0x0408, 0x2BC0, 0x2BC8, 0x58B0, 0x58B8, 0x58E8, 0x58F0, 0x5920, 0x5928,
            0x5958, 0x5960, 0x5990, 0x5998, 0x59C8, 0x59D0, 0x1CE0, 0x1CE8, 0x1CF0, 0x1D98, 0x1DA0, 0x1DA8,
            0x1E40, 0x1E48, 0x1E50, 0x1EF8, 0x1F00, 0x1F08, 0x2478, 0x2480, 0x2488, 0x2528, 0x2530, 0x2538,
            0x25D8, 0x25E0, 0x25E8, 0x2688, 0x2690, 0x2698, 0x2738, 0x2740, 0x2748]
SN_RESP = bytes.fromhex(
    "0C2D00090600002A0000FF0009104C475A313233343330323600000000000009060000616100FF000904000000000009060000010000FF"
    "00090C07EA0B1A040D1400FF8000000009060100000000FF000A000009060100000001FF000A000009060100000002FF000A0000090601"
    "00000003FF000A000009060000600100FF000A0831323334333032360009060000600101FF000A0000090601010F0800FF001400000000"
    "1F8ABA2C0002020FFE161E0009060101020800FF00140000000000C477560002020FFE161E0009060101050800FF0014000000001548C6"
    "1F0002020FFE16200009060101060800FF001400000000005C45670002020FFE16200009060101070800FF0014000000000002DA8C0002"
    "020FFE16200009060101080800FF001400000000005C0F070002020FFE16200009060101010800FF0014000000001EC642D60002020FFE"
    "161E0009060101090800FF001400000000269CF60C0002020FFE161F00090600007F000000001400000000000000000002020F001600")


def _sn_table():
    from pydlms_lite.axdr import decode as _d
    tab, p = {}, 2
    for name in SN_NAMES:
        assert SN_RESP[p] == 0x00
        _, q = _d(SN_RESP, p + 1)
        tab[name] = SN_RESP[p + 1:q]
        p = q
    tab[0xFF08] = bytes.fromhex("0A03423430")
    # lista obiektów asocjacji SN (0xFA00 atr. 2): structure {base long, class, version, LN}
    entries = [(0x2BC0, 8, "0-0:1.0.0.255"), (0x5990, 1, "0-0:96.1.0.255"), (0x25D8, 3, "1-1:1.8.0.255"),
               (0x1D98, 3, "1-1:2.8.0.255"), (0x1E40, 3, "1-1:5.8.0.255"), (0x1EF8, 3, "1-1:6.8.0.255"),
               (0x2478, 3, "1-1:7.8.0.255"), (0x2528, 3, "1-1:8.8.0.255"), (0x1CE0, 3, "1-1:15.8.0.255")]
    tab[0xFA08] = bytes([0x01, len(entries)]) + b"".join(
        b"\x02\x04\x10" + bn.to_bytes(2, "big") + b"\x12" + cl.to_bytes(2, "big") + b"\x11\x00\x09\x06"
        + obis_to_bytes(ob) for bn, cl, ob in entries)
    return tab


SN_TABLE = _sn_table()
AARE_SN = bytes.fromhex("6128A109060760857405080102A203020100A305A103020100BE0F040D0800065F04001802200960FA00")


def _entry(cid, obis, attr_modes, version=0):
    acc = b"".join(bytes([0x02, 0x03, 0x0F, a, 0x16, mode, 0x00]) for a, mode in attr_modes)
    return (bytes([0x02, 0x04, 0x12]) + cid.to_bytes(2, "big") + bytes([0x11, 0x00, 0x09, 0x06])
            + obis_to_bytes(obis) + bytes([0x02, 0x02, 0x01, len(attr_modes)]) + acc + bytes([0x01, 0x00]))



def _fix_version(entry, version):
    # bajt wersji: po 0x12 cid(2) 0x11 -> indeks 6
    return entry[:6] + bytes([version]) + entry[7:]


REG = [(1, 1), (2, 1), (3, 1)]
OBJECT_LIST_ENTRIES = [
    _entry(15, "0-0:40.0.0.255", [(1, 1), (2, 1)]),
    _entry(1, "0-0:42.0.0.255", [(1, 1), (2, 1)]),
    _entry(8, "0-0:1.0.0.255", [(1, 1), (2, 1)]),
    _entry(3, "1-1:1.8.0.255", REG),
    _entry(3, "1-1:32.7.0.255", REG),
    _entry(4, "1-1:1.6.0.255", REG + [(4, 1), (5, 1)]),
    _entry(3, "1-1:2.8.0.255", [(1, 1), (2, 0), (3, 1)]),   # bez prawa odczytu wartości
    _entry(3, "1-1:5.8.0.255", REG),                         # zgłoszony, ale licznik go nie ma
    _entry(7, "1-1:99.1.0.255", [(1, 1), (2, 1)]),
    _fix_version(_entry(15, "0-0:40.0.2.255", [(1, 1), (3, 1), (4, 1), (5, 1), (6, 1), (9, 1)]), 2),
    _fix_version(_entry(64, "0-0:43.0.2.255", [(1, 1), (2, 1), (3, 1), (4, 1), (5, 1)]), 1),
    _entry(1, "0-0:43.1.2.255", [(1, 1), (2, 1)]),
]
OBJECTS[(15, "0-0:40.0.2.255", 3)] = bytes.fromhex("02020F02120001")                  # klient 2, serwer 1
OBJECTS[(15, "0-0:40.0.2.255", 4)] = bytes.fromhex("020711021110 1202F4 1105 1108 1101 1103".replace(" ", ""))
OBJECTS[(15, "0-0:40.0.2.255", 5)] = bytes.fromhex("02060418001E1D12018012018011060F000900")
OBJECTS[(15, "0-0:40.0.2.255", 6)] = bytes.fromhex("090760857405080205")              # HLS-GMAC
OBJECTS[(15, "0-0:40.0.2.255", 9)] = bytes.fromhex("090600002B0002FF")
OBJECTS[(64, "0-0:43.0.2.255", 2)] = bytes.fromhex("166C")
OBJECTS[(64, "0-0:43.0.2.255", 3)] = bytes.fromhex("1600")
OBJECTS[(64, "0-0:43.0.2.255", 4)] = bytes.fromhex("09080000000000000000")
OBJECTS[(64, "0-0:43.0.2.255", 5)] = bytes.fromhex("0908") + b"APA12345"
OBJECTS[(1, "0-0:43.1.2.255", 2)] = bytes.fromhex("060000012C")
OBJECTS[(15, "0-0:40.0.0.255", 2)] = (bytes([0x01, len(OBJECT_LIST_ENTRIES)]) + b"".join(OBJECT_LIST_ENTRIES))
OBJECTS[(3, "1-1:1.8.0.255", 2)] = bytes.fromhex("060012D687")          # 1234567
OBJECTS[(3, "1-1:1.8.0.255", 3)] = bytes.fromhex("02020F00161E")        # skaler 0, Wh
OBJECTS[(3, "1-1:32.7.0.255", 2)] = bytes.fromhex("1208FD")             # 2301
OBJECTS[(3, "1-1:32.7.0.255", 3)] = bytes.fromhex("02020FFF1623")       # skaler -1, V
OBJECTS[(4, "1-1:1.6.0.255", 2)] = bytes.fromhex("0600001194")          # 4500
OBJECTS[(4, "1-1:1.6.0.255", 3)] = bytes.fromhex("02020F00161B")        # skaler 0, W
OBJECTS[(4, "1-1:1.6.0.255", 5)] = bytes.fromhex("090C07EA0B1A040A0F00FF800000")

BLOCK_OBJECTS = {  # odpowiadane transferem blokowym (2 bloki)
    (1, "1-0:0.2.0.255", 2): bytes([0x09, 20]) + b"FW 1.23.456 SIM-BLOK",
}
AARE_OK = bytes.fromhex("6129A109060760857405080101A203020100A305A103020100BE10040E0800065F1F0400001E1D04C80007")
AARE_AUTH_FAIL = bytes.fromhex("6129A109060760857405080101A203020101A305A10302010DBE10040E0800065F1F0400001E1D04C80007")


def lookup(key, table):
    cls, ob, attr = key
    for (c, o, a), v in table.items():
        if c == cls and obis_to_bytes(o) == ob and a == attr:
            return v
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--physical", type=int, default=None)
    ap.add_argument("--addr-size", type=int, default=1)
    ap.add_argument("--password", default=None)
    ap.add_argument("--max-info", type=int, default=32)
    ap.add_argument("--apator", action="store_true",
                    help="klienci jak (przypuszczalnie) Apator: 16 otwarty, 1/2/3 wymagają kontekstu z szyfrowaniem, inni milczą")
    ap.add_argument("--secure", action="store_true",
                    help="klient 2 wymaga HLS-GMAC + szyfrowania; klucze testowe zapisuje do sim_keys.xml")
    ap.add_argument("--configured-title", default=None,
                    help="po AARQ licznik deszyfruje ramki TYM system title (np. DNV01235), nie z AARQ")
    ap.add_argument("--accept-plain-hls", action="store_true", help="przyjmij f(StoC) w jawnym ACTION")
    ap.add_argument("--strict-hls-ic", action="store_true",
                    help="jak Apator: IC dowodu f(StoC) <= IC ramki -> cisza, zerwanie łącza, DM na DISC")
    ap.add_argument("--mode-e-only", action="store_true",
                    help="HDLC dopiero po otwarciu IEC 62056-21 /?..! + ACK 2Z2 (tryb E)")
    ap.add_argument("--require-ctx", type=int, default=None,
                    help="odrzuć AARQ LN (diag 2) i podaj w AARE oczekiwany kontekst: 2=SN, 3=LN z szyfrowaniem")
    ap.add_argument("--sn", action="store_true", help="licznik SN jak L+G ZMD B40 (log MAP110); LN odrzucany")
    ap.add_argument("--null-ts", action="store_true", help="profil: znacznik czasu tylko w pierwszym wierszu odpowiedzi")
    ap.add_argument("--e650", action="store_true",
                    help="zachowanie jak L+G e650 z testu: conformance 0x00021A, ramki 128/62, brak RLRQ")
    ap.add_argument("--tcp", type=int, default=None, help="nasłuch TCP na tym porcie (jak konwerter RS485-TCP)")
    a = ap.parse_args()

    global NULL_TS
    NULL_TS = a.null_ts
    sec = None
    if a.secure:
        import tempfile
        from pydlms_lite.security import InvocationCounter, SecurityContext
        guek, gak = os.urandom(16), os.urandom(16)
        with open("sim_keys.xml", "w") as kf:
            kf.write(f"""<securityfile><meters_keys><meter_keys meter_id="SIMAPA0087654321" serial_number="87654321">
<type name="current"><assoc name="public"/><assoc name="read"><keys>
<key name="authentication" hexvalue="{gak.hex()}"/><key name="unicast" hexvalue="{guek.hex()}"/>
</keys></assoc></type></meter_keys></meters_keys></securityfile>""")
        server_st = bytes.fromhex("4150413300000001")
        sec = SecurityContext(guek, gak, server_st,
                              InvocationCounter(os.path.join(tempfile.mkdtemp(), "ic.json"), floor_unix=False))
        sec_state = {"stoc": None, "ctos": None, "auth": False, "last_ic": -1}
        for cd, val in (("1.8.0", 1234567891), ("2.8.0", 5000), ("5.8.0", 222333), ("8.8.0", 444555)):
            OBJECTS[(3, f"1-0:{cd}.255", 2)] = b"\x06" + val.to_bytes(4, "big")
            OBJECTS[(3, f"1-0:{cd}.255", 3)] = bytes.fromhex("02020FFF161E" if cd[0] in "12" else "02020FFF1620")
        print("klucze testowe: sim_keys.xml", flush=True)
    if a.e650:
        for cd, val in (("2.8.0", 0), ("5.8.0", 3321), ("6.8.0", 0), ("7.8.0", 0), ("8.8.0", 551357892)):
            OBJECTS[(3, f"1-1:{cd}.255", 2)] = b"\x06" + val.to_bytes(4, "big")
            OBJECTS[(3, f"1-1:{cd}.255", 3)] = bytes.fromhex("02020FFF161E" if cd[0] in "12" else "02020FFF1620")
        OBJECTS[(3, "1-1:1.8.0.255", 2)] = b"\x06" + (1660862683).to_bytes(4, "big")
        OBJECTS[(3, "1-1:1.8.0.255", 3)] = bytes.fromhex("02020FFF161E")
        OBJECTS[(1, "0-0:42.0.0.255", 2)] = bytes([0x09, 16]) + b"LGZ12345678" + bytes(5)
    my_addr = list(H.decode_address(H.encode_server_address(1, a.physical, a.addr_size), 0)[0])
    if a.tcp:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", a.tcp))
        srv.listen(1)
        print(f"Symulator licznika na TCP: 127.0.0.1:{a.tcp}  (adres {my_addr})", flush=True)
        conn = None

        def rd():
            nonlocal conn
            while True:
                if conn is None:
                    conn, _ = srv.accept()
                d = conn.recv(1024)
                if d:
                    return d
                conn.close()
                conn = None  # klient się rozłączył - czekaj na następnego

        def wr(b):
            conn.sendall(b)
    else:
        master, slave = pty.openpty()
        tty.setraw(slave)
        print(f"Symulator licznika na porcie: {os.ttyname(slave)}  (adres {my_addr})", flush=True)

        def rd():
            return os.read(master, 1024)

        def wr(b):
            os.write(master, b)

    buf = bytearray()
    nr = ns = 0
    pending_tx = []          # segmenty odpowiedzi do wysłania po RR
    block_state = {}         # (raw, next_block)
    rx_assembly = bytearray()

    def send(dst, ctrl, info=b"", seg=False):
        wr(H.build_frame(dst, H.encode_server_address(1, a.physical, a.addr_size), ctrl, info, seg))

    def send_apdu(dst, apdu):
        nonlocal ns, pending_tx
        data = H.LLC_RESPONSE + apdu
        tx = 128 if a.e650 else a.max_info
        chunks = [data[i:i + tx] for i in range(0, len(data), tx)]
        pending_tx = chunks[1:]
        send(dst, H.ctrl_i(ns, nr), chunks[0], seg=bool(pending_tx))
        ns = (ns + 1) & 7

    cur_client = 16
    link = {"up": False}

    def handle_secure(dst, apdu):
        """Strona licznika dla klienta 2: AARQ HLS, glo-ACTION (HLS), glo-GET."""
        from pydlms_lite.axdr import decode_length as dl, encode_length as el
        from pydlms_lite.security import SecurityError
        if apdu[0] == 0x60:
            tags, p = {}, 2
            ln, p = dl(apdu, 1)
            end = p + ln
            while p < end:
                t_ = apdu[p]; l_, q = dl(apdu, p + 1); tags[t_] = apdu[q:q + l_]; p = q + l_
            sec.server_st = bytes(tags[0xA6][2:])           # system title klienta (do odszyfrowania)
            sec_state["ctos"] = bytes(tags[0xAC][2:])
            sec_state["aarq_title"] = sec.server_st
            glo = bytes(tags[0xBE][2:])
            ln, q = dl(glo, 1)
            body = glo[q:q + ln]
            ic = int.from_bytes(body[1:5], "big")
            try:
                ini = sec.unprotect(body)
                ok = ini[0] == 0x01 and ic > sec_state["last_ic"]
            except SecurityError:
                ok = False
            sec_state["last_ic"] = max(sec_state["last_ic"], ic)
            sec_state["stoc"] = os.urandom(16)
            resp_plain = bytes.fromhex("0800065F1F040000121401800007")
            body = sec.protect(resp_plain)
            glo_r = bytes([0x28]) + el(len(body)) + body
            aare = (bytes.fromhex("A109060760857405080103")
                    + (bytes.fromhex("A203020100A305A103020100") if ok else bytes.fromhex("A203020101A305A10302010D"))
                    + bytes.fromhex("A40A0408") + bytes.fromhex("4150413300000001")
                    + bytes.fromhex("880207808907") + bytes.fromhex("60857405080205")
                    + bytes([0xAA, 0x12, 0x80, 0x10]) + sec_state["stoc"]
                    + bytes([0xBE]) + el(len(glo_r) + 2) + bytes([0x04]) + el(len(glo_r)) + glo_r)
            send_apdu(dst, bytes([0x61]) + el(len(aare)) + aare)
            return
        if apdu[0] == 0xC3 and a.accept_plain_hls and apdu[12] == 0x01:
            proof = apdu[15:]
            pic = int.from_bytes(proof[1:5], "big")
            if sec.gmac(sec_state["aarq_title"], pic, sec_state["stoc"]) == proof:
                sec_state["auth"] = True
                mine = sec.gmac(bytes.fromhex("4150413300000001"), 778, sec_state["ctos"])
                send_apdu(dst, b"\xC7\x01" + apdu[2:3] + b"\x00\x01\x00\x09" + bytes([len(mine)]) + mine)
            return
        if apdu[0] in (0xC8, 0xCB):
            if a.configured_title:
                sec.server_st = a.configured_title.encode()
            ln, q = dl(apdu, 1)
            body = apdu[q:q + ln]
            ic = int.from_bytes(body[1:5], "big")
            try:
                plain = sec.unprotect(body)
            except SecurityError:
                return  # licznik milczy na złą ramkę
            if ic <= sec_state["last_ic"]:
                return
            sec_state["last_ic"] = ic
            if plain[0] == 0xC3 and plain[12] == 0x01:   # ACTION HLS reply_to_HLS_authentication
                proof = plain[15:]
                pic = int.from_bytes(proof[1:5], "big")
                good = sec.gmac(sec.server_st, pic, sec_state["stoc"]) == proof
                if a.strict_hls_ic and pic < ic:
                    link["up"] = False   # dowód ze "starym" IC = powtórka -> zerwij bez odpowiedzi
                    return
                if good:
                    sec_state["auth"] = True
                    mine = sec.gmac(bytes.fromhex("4150413300000001"), 777, sec_state["ctos"])
                    resp = b"\xC7\x01" + plain[2:3] + b"\x00\x01\x00\x09" + bytes([len(mine)]) + mine
                else:
                    resp = b"\xC7\x01" + plain[2:3] + b"\x03"
                body = sec.protect(resp)
                send_apdu(dst, bytes([0xCF]) + el(len(body)) + body)
                return
            if plain[:2] == b"\xC0\x01" and sec_state["auth"]:
                cls = int.from_bytes(plain[3:5], "big")
                v = lookup((cls, bytes(plain[5:11]), plain[11]), OBJECTS)
                if cls == 8:
                    v = b"\x09\x0C" + datetime_to_cosem(datetime.now())
                resp = b"\xC4\x01" + plain[2:3] + (b"\x00" + v if v is not None else b"\x01\x04")
                body = sec.protect(resp)
                send_apdu(dst, bytes([0xCC]) + el(len(body)) + body)
                return

    def handle_apdu(dst, apdu):
        if a.sn:
            if apdu[0] == 0x60:
                if bytes.fromhex("60857405080102") in apdu:
                    send_apdu(dst, AARE_SN)
                else:  # LN -> application-context-name-not-supported, oczekiwany SN
                    send_apdu(dst, bytes.fromhex("6129A109060760857405080102A203020101A305A103020102"
                                                 "BE10040E0800065F1F040000121401800007"))
                return
            if apdu[0] == 0x05:
                n, p = decode_length(apdu, 1)
                out = bytes([0x0C]) + bytes([n])
                for _ in range(n):
                    name = int.from_bytes(apdu[p + 1:p + 3], "big")
                    p += 3
                    v = SN_TABLE.get(name)
                    out += (b"\x00" + v) if v is not None else b"\x01\x04"
                send_apdu(dst, out)
                return
        if sec is not None and cur_client == 2:
            handle_secure(dst, apdu)
            return
        if apdu[0] == 0x60:  # AARQ
            ok = True
            if a.password is not None:
                ok = (b"\x8B\x07\x60\x85\x74\x05\x08\x02\x01" in apdu
                      and a.password.encode() in apdu)
            aare = AARE_OK if ok else AARE_AUTH_FAIL
            if a.require_ctx:
                aare = bytes.fromhex(f"6129A10906076085740508010{a.require_ctx}A203020101A305A103020102"
                                     "BE10040E0800065F1F040000121401800007")
            if a.apator and cur_client != 16:
                # rejected-permanent, acse-service-user: application-context-name-not-supported
                aare = bytes.fromhex("6129A109060760857405080101A203020101A305A103020102BE10040E0800065F1F040000121401800007")
            if a.e650:
                aare = aare.replace(bytes.fromhex("5F1F0400001E1D04C80007"), bytes.fromhex("5F1F040000021A13880000"))
            send_apdu(dst, aare)
        elif apdu[0] == 0x62:  # RLRQ
            send_apdu(dst, bytes.fromhex("0E010302" if a.e650 else "6303800100"))
        elif apdu[:2] == b"\xC0\x01":
            cls = int.from_bytes(apdu[3:5], "big")
            key = (cls, bytes(apdu[5:11]), apdu[11])
            sel = bytes(apdu[13:]) if len(apdu) > 12 and apdu[12] == 1 else None
            if cls == 7 and bytes(apdu[5:11]) == obis_to_bytes(PROFILE_OBIS):
                v = profile_response(apdu[11], sel)
                send_apdu(dst, b"\xC4\x01" + apdu[2:3] + (b"\x00" + v if v is not None else b"\x01\x04"))
                return
            if cls == 8 and apdu[11] == 2:
                send_apdu(dst, b"\xC4\x01" + apdu[2:3] + b"\x00\x09\x0C" + datetime_to_cosem(datetime.now()))
                return
            v = lookup(key, OBJECTS)
            if v is not None:
                send_apdu(dst, b"\xC4\x01" + apdu[2:3] + b"\x00" + v)
                return
            v = lookup(key, BLOCK_OBJECTS)
            if v is not None:
                half = len(v) // 2
                block_state["parts"] = [v[:half], v[half:]]
                part = block_state["parts"][0]
                send_apdu(dst, b"\xC4\x02" + apdu[2:3] + b"\x00" + (1).to_bytes(4, "big") + b"\x00"
                          + bytes([len(part)]) + part)
                return
            send_apdu(dst, b"\xC4\x01" + apdu[2:3] + b"\x01\x04")  # object-undefined
        elif apdu[:2] == b"\xC0\x02":
            bn = int.from_bytes(apdu[3:7], "big")
            part = block_state["parts"][bn]
            last = bn + 1 == len(block_state["parts"])
            send_apdu(dst, b"\xC4\x02" + apdu[2:3] + (b"\x01" if last else b"\x00")
                      + (bn + 1).to_bytes(4, "big") + b"\x00" + bytes([len(part)]) + part)

    iec = {"open": not a.mode_e_only, "hdlc_seen": False}
    while True:
        buf += rd()
        if not iec["open"]:
            if b"/?" in buf and b"!\r\n" in buf:
                print("IEC sign-on:", bytes(buf), flush=True)
                wr(b"/LGZ5\\2ZMD3104107.B32\r\n")
                del buf[:buf.index(b"!\r\n") + 3]
            if b"\x06" in buf and b"\r\n" in buf[buf.index(b"\x06"):]:
                i = buf.index(b"\x06")
                print("IEC ACK:", bytes(buf[i:i + 6]), flush=True)
                del buf[:buf.index(b"\r\n", i) + 2]
                iec["open"] = True
            continue
        while (raw := H.extract_frame(buf)) is not None:
            f = H.parse_frame(raw)
            print("RX", f.describe(), flush=True)
            if f.dst != my_addr or not (f.hcs_ok and f.fcs_ok):
                continue  # milczenie, jak prawdziwy licznik
            dst = H.encode_client_address(f.src[0])
            if (a.apator or a.secure) and f.src[0] not in (16, 1, 2, 3):
                continue  # obcy klient - cisza
            if f.kind == "SNRM":
                link["up"] = True
                iec["hdlc_seen"] = True
                nr = ns = 0
                pending_tx = []
                send(dst, H.CTRL_UA, H.encode_snrm_params(
                    {"max_info_tx": 128 if a.e650 else a.max_info, "max_info_rx": 62 if a.e650 else a.max_info,
                     "window_tx": 1, "window_rx": 1}))
            elif f.kind == "DISC":
                send(dst, H.CTRL_UA if link["up"] else H.CTRL_DM)
                link["up"] = False
            elif f.kind == "RR" and pending_tx:
                chunk = pending_tx.pop(0)
                send(dst, H.ctrl_i(ns, nr), chunk, seg=bool(pending_tx))
                ns = (ns + 1) & 7
            elif f.kind == "I":
                if not link["up"]:
                    continue
                nr = (f.ns + 1) & 7
                rx_assembly += f.info
                if f.segmented:
                    send(dst, H.ctrl_rr(nr))
                    continue
                apdu = bytes(rx_assembly[3:])
                cur_client = f.src[0]
                rx_assembly.clear()
                handle_apdu(dst, apdu)


if __name__ == "__main__":
    main()
