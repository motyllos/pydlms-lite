# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
test_offline.py - testy bez licznika. Uruchom: python3 tests/test_offline.py  albo  pytest

Wektory oznaczone [ZNANY] pochodzą z publicznie znanych przykładów ramek DLMS
(dokumentacja Gurux / przykłady Green Book). Pozostałe sprawdzają spójność kodu.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
from pydlms_lite import apdu as A
from pydlms_lite import hdlc as H
from pydlms_lite.axdr import cosem_datetime_to_str, decode

ok = 0


def check(name, cond, detail=""):
    global ok
    if not cond:
        raise AssertionError(f"BŁĄD: {name} {detail}")
    ok += 1
    print(f"  OK  {name}")


print("HDLC")
srv, cli = H.encode_server_address(1), H.encode_client_address(16)
check("[ZNANY] adres serwera 1 -> 03, klienta 16 -> 21", srv == b"\x03" and cli == b"\x21")
check("[ZNANY] SNRM = 7E A0 07 03 21 93 0F 01 7E",
      H.build_snrm(srv, cli) == bytes.fromhex("7EA00703219 30F017E".replace(" ", "")))
aarq_frame = H.build_frame(srv, cli, H.ctrl_i(0, 0), H.LLC_REQUEST + bytes.fromhex(
    "601DA109060760857405080101BE10040E01000000065F1F0400007E1F04B0"))
check("[ZNANY] AARQ: nagłówek A0 2B 03 21 10, HCS FB AF", aarq_frame[1:8] == bytes.fromhex("A02B032110FBAF"),
      H.hexs(aarq_frame[:8]))
f = H.parse_frame(aarq_frame)
check("parse: I-frame, HCS i FCS poprawne", f.kind == "I" and f.hcs_ok and f.fcs_ok)
bad = bytearray(aarq_frame); bad[20] ^= 0xFF
check("parse: wykrycie przekłamanego bajtu (FCS)", not H.parse_frame(bytes(bad)).fcs_ok)
check("adres 2B (log 1, fiz 17) = 02 23", H.encode_server_address(1, 17, 2) == b"\x02\x23")
check("adres 4B (log 1, fiz 1234) = 00 02 12 A5", H.encode_server_address(1, 1234, 4) == bytes.fromhex("000212A5"))
parts, _ = H.decode_address(bytes.fromhex("000212A5"), 0)
check("dekodowanie adresu 4B", parts == [0, 1, 9, 82] and (parts[2] << 7 | parts[3]) == 1234)
ua_info = bytes.fromhex("818014050200800602008007040000000108040000000 1".replace(" ", ""))
check("parametry UA", H.decode_snrm_params(ua_info) ==
      {"max_info_tx": 128, "max_info_rx": 128, "window_tx": 1, "window_rx": 1})
check("ctrl RR N(R)=3 = 0x71", H.ctrl_rr(3) == 0x71)
check("ctrl I N(S)=1 N(R)=1 = 0x32", H.ctrl_i(1, 1) == 0x32)

buf = bytearray(b"\x00\xFF" + aarq_frame[:10])
check("extract: niekompletna ramka -> None", H.extract_frame(buf) is None)
buf += aarq_frame[10:] + H.build_disc(srv, cli)
check("extract: pierwsza ramka po śmieciach", H.extract_frame(buf) == aarq_frame)
check("extract: druga ramka", H.parse_frame(H.extract_frame(buf)).kind == "DISC")

print("APDU")
check("[ZNANY] AARQ LN bez uwierzytelnienia",
      A.build_aarq(max_pdu=0x04B0) == bytes.fromhex("601DA109060760857405080101BE10040E01000000065F1F0400007E1F04B0"))
lls = A.build_aarq(password=b"00000000")
check("AARQ LLS zawiera mechanizm i hasło",
      bytes.fromhex("8B0760857405080201") in lls and bytes.fromhex("AC0A800830303030303030 30".replace(" ", "")) in lls
      and lls[1] == len(lls) - 2)
aare = bytes.fromhex("6129A109060760857405080101A203020100A305A103020100BE10040E0800065F1F0400001E1D04C80007")
r = A.parse_aare(aare)
check("[ZNANY] AARE: accepted, conformance 0x001E1D, max PDU 1224",
      r["result"] == 0 and r["conformance"] == 0x001E1D and r["server_max_pdu"] == 0x04C8, str(r))
check("conformance -> nazwy", "get" in r["conformance_names"] and "block-transfer-with-get-or-read" in r["conformance_names"])
rej = A.parse_aare(bytes.fromhex("6129A109060760857405080101A203020101A305A10302010DBE10040E0800065F1F0400001E1D04C80007"))
check("AARE odrzucone: authentication-failure", rej["result"] == 1 and "authentication-failure" in rej["diagnostic_text"])
check("[ZNANY] GET logical device name = C0 01 C1 00 01 00 00 2A 00 00 FF 02 00",
      A.build_get_request(1, "0-0:42.0.0.255", 2) == bytes.fromhex("C001C10001 00002A0000FF0200".replace(" ", "")))
gr = A.parse_get_response(bytes.fromhex("C401C1000910") + b"LGZ1234567890123")
check("GET-Response: octet-string", gr.data.value == b"LGZ1234567890123")
ge = A.parse_get_response(bytes.fromhex("C401C10104"))
check("GET-Response: object-undefined", ge.error_text == "object-undefined")
gb = A.parse_get_response(bytes.fromhex("C402C1" + "01" + "00000001" + "00" + "03" + "0A0141"))
check("GET-Response blok 1, ostatni, raw-data", gb.kind == "block" and gb.last and gb.block_number == 1 and gb.raw == bytes.fromhex("0A0141"))
check("OBIS: formaty zapisu", A.obis_to_bytes("1.0.1.8.0.255") == A.obis_to_bytes("1-0:1.8.0*255") == A.obis_to_bytes("1-0:1.8.0"))

print("A-XDR")
v, _ = decode(bytes.fromhex("020309044142434411050600000F3F"))
check("struktura [octet, uint8, uint32]", v.plain() == [b"ABCD", 5, 3903])
v, _ = decode(bytes.fromhex("0F FD".replace(" ", "")))
check("int8 ujemny (skaler -3)", v.value == -3)
dt = bytes.fromhex("07EA0B19030F1E0000FFC400")
check("date-time 2026-11-25 15:30:00", cosem_datetime_to_str(dt).startswith("2026-11-25 15:30:00"), cosem_datetime_to_str(dt))

print("SECURITY (Suite 0)")
import os, tempfile
from pydlms_lite.security import InvocationCounter, SecurityContext, SecurityError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
gk, ak = bytes(range(16)), bytes(range(16, 32))
cst, sst = b"PYDLMS01", bytes.fromhex("4150413300000001")
tmp = tempfile.mkdtemp()
cli = SecurityContext(gk, ak, cst, InvocationCounter(os.path.join(tmp, "c.json"), floor_unix=False))
srv = SecurityContext(gk, ak, sst, InvocationCounter(os.path.join(tmp, "s.json"), floor_unix=False))
srv.server_st, cli.server_st = cst, sst
body = cli.protect(b"\xC0\x01\xC1hello")
check("protect: SC=0x30, IC=1, tag 12 B", body[0] == 0x30 and body[1:5] == b"\x00\x00\x00\x01" and len(body) == 5 + 8 + 12)
iv = cst + body[1:5]
ref = AESGCM(gk).encrypt(iv, b"\xC0\x01\xC1hello", b"\x30" + ak)  # niezależna implementacja GCM
check("szyfrogram = AESGCM(GUEK, ST||IC, SC||GAK) z tagiem obciętym do 12 B", body[5:] == ref[:-4])
check("unprotect po stronie licznika", srv.unprotect(body) == b"\xC0\x01\xC1hello")
bad = bytearray(body); bad[7] ^= 1
try:
    srv.unprotect(bytes(bad)); check("wykrycie zmiany szyfrogramu", False)
except SecurityError:
    check("wykrycie zmiany szyfrogramu", True)
proof = cli.gmac(cst, 99, b"STOC-CHALLENGE16")
check("f(StoC): SC=0x10 || IC || GMAC 12 B", proof[0] == 0x10 and len(proof) == 17)
check("weryfikacja f(CtoS) symetryczna", SecurityContext(gk, ak, sst, cli.ic).gmac(cst, 99, b"STOC-CHALLENGE16") == proof)
check("wrap GET -> glo-get-request 0xC8", cli.wrap(A.build_get_request(3, "1-0:1.8.0.255", 2))[0] == 0xC8)
aarq = A.build_aarq_hls(cst, b"C" * 16, b"\x21\x03\x30\x00\x00")
check("AARQ HLS: kontekst 08 01 03, AP-title, mechanizm 08 02 05",
      bytes.fromhex("A109060760857405080103") in aarq and b"\xA6\x0A\x04\x08PYDLMS01" in aarq
      and bytes.fromhex("8B0760857405080205") in aarq and aarq[1] == len(aarq) - 2)
hc = SecurityContext(gk, ak, cst, InvocationCounter(os.path.join(tmp, "h.json"), floor_unix=False))
hc.server_st = sst
pr = hc.client_proof(b"S" * 16)
fr = hc.wrap(A.build_action_request(15, "0-0:40.0.0.255", 1, bytes([0x09, 17]) + pr))
check("HLS: IC dowodu f(StoC) == IC ramki glo-action (Apator zrywa łącze przy różnych)", pr[1:5] == fr[3:7], f"{pr[1:5].hex()} vs {fr[3:7].hex()}")
ic_path = os.path.join(tmp, "ic.json")
c1 = InvocationCounter(ic_path); v1 = c1.next(); v2 = InvocationCounter(ic_path).next()
check("licznik ramek rośnie między uruchomieniami", v2 > v1)

print("SN - wektory z logu L+G MAP110 (ZMD B40, numer seryjny zmieniony)")
d = H.encode_server_address(1, 4026, 4)
c16 = H.encode_client_address(16)
check("[MAP110] adres 1/4026 = 00 02 3E 75", d == bytes.fromhex("00023E75"))
check("[MAP110] SNRM z parametrami 248/248, okno 1",
      H.build_snrm(d, c16, {"max_info_tx": 248, "max_info_rx": 248, "window_tx": 1, "window_rx": 1})
      == bytes.fromhex("7EA02100023E75219393D38180120501F80601F807040000000108040000000155B67E"))
ua = H.parse_frame(bytes.fromhex("7EA0212100023E7573DFE38180120501F806013E070400000001080400000001480E7E"))
check("[MAP110] UA: licznik przyjmuje 62 B", ua.hcs_ok and ua.fcs_ok and H.decode_snrm_params(ua.info)["max_info_rx"] == 62)
check("[MAP110] AARQ SN bajt w bajt", A.build_aarq_sn() == bytes.fromhex(
    "602080020780A109060760857405080102BE0F040D01000000065F04001C13200000"))
check("[MAP110] ramka I z AARQ bajt w bajt",
      H.build_frame(d, c16, H.ctrl_i(0, 0), H.LLC_REQUEST + A.build_aarq_sn()) == bytes.fromhex(
          "7EA03100023E752110C9D0E6E600602080020780A109060760857405080102BE0F040D01000000065F04001C1320000008047E"))
r = A.parse_aare(bytes.fromhex("6128A109060760857405080102A203020100A305A103020100BE0F040D0800065F04001802200960FA00"))
check("[MAP110] AARE SN: accepted, conformance 0x180220, PDU 2400, VAA 0xFA00",
      r["result"] == 0 and r["conformance"] == 0x180220 and r["server_max_pdu"] == 2400 and r["vaa_name"] == "0xFA00")
check("[MAP110] ReadRequest FD08, FF08", A.build_read_request([0xFD08, 0xFF08]) == bytes.fromhex("050202FD0802FF08"))
big = bytes.fromhex(
    "0C2D00090600002A0000FF0009104C475A313233343330323600000000000009060000616100FF000904000000000009060000010000FF"
    "00090C07EA0B1A040D1400FF8000000009060100000000FF000A000009060100000001FF000A000009060100000002FF000A0000090601"
    "00000003FF000A000009060000600100FF000A0831323334333032360009060000600101FF000A0000090601010F0800FF001400000000"
    "1F8ABA2C0002020FFE161E0009060101020800FF00140000000000C477560002020FFE161E0009060101050800FF0014000000001548C6"
    "1F0002020FFE16200009060101060800FF001400000000005C45670002020FFE16200009060101070800FF0014000000000002DA8C0002"
    "020FFE16200009060101080800FF001400000000005C0F070002020FFE16200009060101010800FF0014000000001EC642D60002020FFE"
    "161E0009060101090800FF001400000000269CF60C0002020FFE161F00090600007F000000001400000000000000000002020F001600")
res = A.parse_read_response(big)
check("[MAP110] ReadResponse 45 pozycji", len(res) == 45 and all(k == "data" for k, _ in res))
from pydlms_lite.cosem import parse_scaler_unit, obis_str, scaled
ln, val, su = res[36][1], res[37][1], res[38][1]
s_, u_ = parse_scaler_unit(su)
check("[MAP110] 0x25D8 = 1-1:1.8.0, int64 516309718, skaler -2, Wh -> 5163.09718 kWh",
      obis_str(ln.value) == "1-1:1.8.0.255" and val.value == 516309718 and (s_, u_) == (-2, 30)
      and abs(scaled(val.value, s_) / 1000 - 5163.09718) < 1e-6)
e15 = scaled(res[19][1].value, -2); e1 = scaled(res[37][1].value, -2); e2 = scaled(res[22][1].value, -2)
check("[MAP110] spójność: 15.8.0 = 1.8.0 + 2.8.0", abs(e15 - (e1 + e2)) < 0.01, f"{e15} vs {e1}+{e2}")

print(f"\nWszystkie testy przeszły: {ok}")


def test_all_checks_passed():
    """Dla pytest: wszystkie sprawdzenia wykonują się przy imporcie modułu."""
    assert ok > 0
