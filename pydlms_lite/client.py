# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
client.py - sesja DLMS po HDLC: SNRM/UA, AARQ/AARE, GET (z blokami), RLRQ, DISC.

Uwierzytelnienie: brak (klient publiczny), LLS (hasło) albo HLS-GMAC z szyfrowaniem (security=SecurityContext).
"""
import logging
import os

from . import apdu as A
from . import hdlc as H
from .axdr import decode

log = logging.getLogger("dlms.client")


class DlmsError(Exception):
    pass


class HdlcDlmsClient:
    def __init__(self, transport, client_address=16, server_logical=1, server_physical=None,
                 server_address_size=1, password: bytes | None = None, logical_name=True,
                 conformance=A.CONFORMANCE_LN_DEFAULT, max_pdu=0xFFFF, snrm_params=None, retries=1,
                 use_rlrq=True, security=None):
        self.t = transport
        self.src = H.encode_client_address(client_address)
        self.dst = H.encode_server_address(server_logical, server_physical, server_address_size)
        self.password = password
        self.logical_name = logical_name
        self.conformance = conformance
        self.max_pdu = max_pdu
        self.snrm_params = snrm_params
        self.retries = retries
        self.use_rlrq = use_rlrq  # e650/e550 nie obsługują RLRQ (service-unsupported)
        self.security = security  # dlms_security.SecurityContext albo None
        self.hls_plain = False     # True: f(StoC) w jawnym ACTION (niektóre liczniki przed końcem HLS)
        self.link_up = False
        self.ns = 0
        self.nr = 0
        self.link = {}
        self.assoc = {}
        log.info("adres klienta %s, adres serwera %s", H.hexs(self.src), H.hexs(self.dst))

    # ------------------------------------------------------------------ HDLC
    def _exchange(self, frame: bytes, label: str, retries: int | None = None) -> H.HdlcFrame:
        """Wysyła ramkę, czeka na odpowiedź. Powtarza przy timeout (retries)."""
        retries = self.retries if retries is None else retries
        for attempt in range(retries + 1):
            self.t.send(frame, label)
            raw = self.t.recv_frame()
            if raw is None:
                log.warning("%s: brak odpowiedzi (próba %d/%d)", label, attempt + 1, retries + 1)
                continue
            f = H.parse_frame(raw)
            log.debug("RX %s", f.describe())
            if not (f.hcs_ok and f.fcs_ok):
                log.warning("%s: błąd sumy kontrolnej, ramka odrzucona", label)
                continue
            if f.dst != list(self._decoded(self.src)):
                log.warning("ramka do innego klienta: dst=%s", f.dst)
            return f
        raise DlmsError(f"{label}: brak poprawnej odpowiedzi")

    @staticmethod
    def _decoded(addr: bytes):
        parts, _ = H.decode_address(addr, 0)
        return parts

    def connect_link(self):
        self.t.flush_input()
        f = self._exchange(H.build_snrm(self.dst, self.src, self.snrm_params), "SNRM")
        if f.kind == "DM":
            raise DlmsError("licznik odpowiedział DM (disconnected mode) - odrzuca SNRM; "
                            "sprawdź adres klienta/serwera")
        if f.kind != "UA":
            raise DlmsError(f"oczekiwano UA, jest {f.kind}")
        self.link = H.decode_snrm_params(f.info)
        self.ns = self.nr = 0
        self.link_up = True
        log.info("łącze HDLC zestawione; parametry licznika: %s", self.link or "domyślne")
        return self.link

    def disconnect_link(self):
        self.link_up = False
        try:
            f = self._exchange(H.build_disc(self.dst, self.src), "DISC")
            log.info("DISC -> %s", f.kind)
        except DlmsError as e:
            log.warning("DISC bez odpowiedzi: %s", e)

    def _send_i(self, payload: bytes, label: str, retries: int | None = None) -> bytes:
        """Wysyła APDU w ramce I (LLC + ewentualna segmentacja), zwraca pełne APDU odpowiedzi."""
        data = H.LLC_REQUEST + payload
        max_tx = self.link.get("max_info_rx", 128)  # ile licznik przyjmie w jednej ramce
        chunks = [data[i:i + max_tx] for i in range(0, len(data), max_tx)] or [b""]
        f = None
        for idx, chunk in enumerate(chunks):
            last = idx == len(chunks) - 1
            frame = H.build_frame(self.dst, self.src, H.ctrl_i(self.ns, self.nr), chunk, segmented=not last)
            f = self._exchange(frame, f"{label} I{idx}", retries)
            self.ns = (self.ns + 1) & 7
            if not last:
                if f.kind != "RR":
                    raise DlmsError(f"podczas segmentacji oczekiwano RR, jest {f.kind}")
        # odbiór odpowiedzi (może być w wielu segmentach)
        resp = bytearray()
        while True:
            if f.kind == "FRMR":
                raise DlmsError(f"FRMR od licznika: {f.info.hex()}")
            if f.kind == "DM":
                raise DlmsError("DM - licznik zerwał łącze")
            if f.kind != "I":
                raise DlmsError(f"oczekiwano ramki I, jest {f.kind}")
            if f.ns != self.nr:
                log.warning("N(S) licznika=%d, oczekiwano %d", f.ns, self.nr)
            self.nr = (f.ns + 1) & 7
            resp += f.info
            if not f.segmented:
                break
            f = self._exchange(H.build_frame(self.dst, self.src, H.ctrl_rr(self.nr)), "RR")
        if resp[:3] != H.LLC_RESPONSE:
            log.warning("nietypowy nagłówek LLC: %s", resp[:3].hex())
            return bytes(resp)
        return bytes(resp[3:])

    # ------------------------------------------------------------------ DLMS
    def _xfer(self, apdu: bytes, label: str) -> bytes:
        """Wysyła APDU usługi (GET/SET/ACTION); przy aktywnym bezpieczeństwie szyfruje i odszyfrowuje."""
        if self.security is None:
            return self._send_i(apdu, label)
        log.debug("%s jawnie: %s", label, H.hexs(apdu))
        resp = self._send_i(self.security.wrap(apdu), label, retries=0)
        plain = self.security.unwrap(resp)
        log.debug("%s odpowiedź jawnie: %s", label, H.hexs(plain))
        return plain

    def _associate_hls(self) -> dict:
        from .security import GLO_INITIATE_REQUEST, SecurityError
        from .axdr import encode_length
        sec = self.security
        ini = A.build_initiate_request(self.conformance, self.max_pdu)
        body = sec.protect(ini)
        glo = bytes([GLO_INITIATE_REQUEST]) + encode_length(len(body)) + body
        ctos = os.urandom(16)
        aarq = A.build_aarq_hls(sec.client_st, ctos, glo)
        log.debug("AARQ (HLS): %s", H.hexs(aarq))
        resp = self._send_i(aarq, "AARQ")
        log.debug("AARE: %s", H.hexs(resp))
        self.assoc = A.parse_aare(resp)
        st = self.assoc.get("server_system_title")
        if st:
            sec.server_st = bytes.fromhex(st)
        ui = self.assoc.get("user_info_raw", b"")
        if ui[:1] == bytes([0x28]) and sec.server_st:
            try:
                plain = sec.unwrap(ui)
                self.assoc.update(A._parse_initiate_response(plain))
                self.assoc["initiate_response_plain"] = plain.hex().upper()
            except SecurityError as e:
                self.assoc["decrypt_error"] = str(e)
        log.info("AARE: %s", {k: v for k, v in self.assoc.items() if k not in ("raw_tags", "user_info_raw")})
        if self.assoc.get("result") != 0:
            parts = [self.assoc.get("result_text"), self.assoc.get("diagnostic_text"),
                     self.assoc.get("service_error"), self.assoc.get("decrypt_error")]
            raise DlmsError("asocjacja odrzucona: " + " / ".join(p for p in parts if p))
        if "decrypt_error" in self.assoc:
            raise DlmsError(f"AARE przyjęte, ale nie da się go odszyfrować: {self.assoc['decrypt_error']}")
        stoc = self.assoc.get("server_challenge")
        if not stoc:
            raise DlmsError("AARE bez wyzwania StoC - licznik nie prowadzi HLS")
        # HLS krok 3-4: f(StoC) przez ACTION reply_to_HLS_authentication (metoda 1) na bieżącej asocjacji
        # jawny ACTION: dowód ma własny IC; szyfrowany: ten sam IC co ramka glo-action
        proof = sec.client_proof(bytes.fromhex(stoc), same_ic_as_next_frame=not self.hls_plain)
        log.debug("f(StoC) z IC %d", int.from_bytes(proof[1:5], "big"))
        req = A.build_action_request(15, "0-0:40.0.0.255", 1, bytes([0x09, len(proof)]) + proof)
        if self.hls_plain:
            log.debug("HLS f(StoC) jawnie (--hls-plain): %s", H.hexs(req))
            resp = self._send_i(req, "HLS f(StoC) jawny", retries=0)
            resp = self.security.unwrap(resp)  # licznik może odpowiedzieć szyfrowanie albo jawnie
        else:
            resp = self._xfer(req, "HLS f(StoC)")
        result, val = A.parse_action_response(resp)
        if result != 0:
            raise DlmsError(f"HLS odrzucone przez licznik: {A.ACTION_RESULT.get(result, result)} "
                            "(zły GAK/GUEK, zły licznik ramek albo zły klient)")
        if val is None or not isinstance(val.value, bytes):
            log.warning("licznik nie odesłał f(CtoS) - nie można zweryfikować licznika")
        elif not sec.verify_server_proof(val.value, ctos):
            raise DlmsError("f(CtoS) od licznika NIEPOPRAWNE - licznik nie zna tego samego klucza")
        else:
            log.info("HLS-GMAC: licznik zweryfikowany (f(CtoS) poprawne)")
        self.assoc["hls"] = "OK"
        return self.assoc

    def associate(self) -> dict:
        if self.security is not None:
            return self._associate_hls()
        if not self.logical_name:
            return self._associate_sn()
        aarq = A.build_aarq(self.password, self.logical_name, self.conformance, self.max_pdu)
        log.debug("AARQ: %s", H.hexs(aarq))
        resp = self._send_i(aarq, "AARQ")
        log.debug("AARE: %s", H.hexs(resp))
        self.assoc = A.parse_aare(resp)
        log.info("AARE: %s", {k: v for k, v in self.assoc.items() if k != "raw_tags"})
        if self.assoc.get("result") != 0:
            parts = [self.assoc.get("result_text"), self.assoc.get("diagnostic_text"),
                     self.assoc.get("service_error")]
            msg = "asocjacja odrzucona: " + " / ".join(p for p in parts if p)
            ctx = self.assoc.get("app_context", "")
            if self.assoc.get("diagnostic") == 2 and ctx:
                wanted = {"60857405080101": "LN bez szyfrowania", "60857405080102": "SN (short name)",
                          "60857405080103": "LN z szyfrowaniem (klucze)", "60857405080104": "SN z szyfrowaniem"}
                msg += f" -> licznik oczekuje kontekstu: {wanted.get(ctx, ctx)}"
            raise DlmsError(msg)
        return self.assoc

    def _associate_sn(self) -> dict:
        aarq = A.build_aarq_sn()
        log.debug("AARQ (SN): %s", H.hexs(aarq))
        resp = self._send_i(aarq, "AARQ-SN")
        log.debug("AARE: %s", H.hexs(resp))
        self.assoc = A.parse_aare(resp)
        log.info("AARE: %s", {k: v for k, v in self.assoc.items() if k not in ("raw_tags", "user_info_raw")})
        if self.assoc.get("result") != 0:
            parts = [self.assoc.get("result_text"), self.assoc.get("diagnostic_text"), self.assoc.get("service_error")]
            raise DlmsError("asocjacja SN odrzucona: " + " / ".join(p for p in parts if p))
        return self.assoc

    def read_sn(self, names: list[int], chunk: int = 20) -> list:
        """READ (SN) wielu nazw; porcjami po `chunk` (licznik przyjmuje 62 B w ramce - segmentacja HDLC)."""
        out = []
        for i in range(0, len(names), chunk):
            part = names[i:i + chunk]
            resp = self._send_i(A.build_read_request(part), f"READ {len(part)} nazw")
            res = A.parse_read_response(resp)
            if len(res) != len(part):
                raise DlmsError(f"READ: {len(res)} odpowiedzi na {len(part)} nazw")
            out += res
        return out

    def release(self):
        try:
            resp = self._send_i(A.build_rlrq(), "RLRQ")
            if resp[:1] == b"\x63":
                log.info("RLRE (asocjacja zwolniona): %s", H.hexs(resp))
            elif resp[:1] == b"\x0E":
                log.info("licznik odrzucił RLRQ: %s (%s) - asocjację zamknie DISC",
                         A.describe_service_error(resp), H.hexs(resp))
            else:
                log.warning("nieoczekiwana odpowiedź na RLRQ: %s", H.hexs(resp))
        except DlmsError as e:
            log.warning("RLRQ nie powiodło się (wiele liczników zwalnia asocjację dopiero na DISC): %s", e)

    def get(self, class_id: int, obis: str, attribute: int, access_selection: bytes | None = None):
        """Zwraca DlmsValue. Rzuca DlmsError z kodem DataAccessResult przy odmowie."""
        req = A.build_get_request(class_id, obis, attribute, access_selection)
        label = f"GET {class_id}/{obis}/{attribute}"
        r = A.parse_get_response(self._xfer(req, label))
        if r.kind == "normal":
            if r.error is not None:
                raise DlmsError(f"{label}: {r.error_text}")
            return r.data
        if r.kind != "block":
            raise DlmsError(f"{label}: {r.kind} {r.error_text} raw={H.hexs(r.raw)}")
        # transfer blokowy
        raw = bytearray()
        while True:
            if r.error is not None:
                raise DlmsError(f"{label}: blok {r.block_number}: {r.error_text}")
            raw += r.raw
            log.debug("%s: blok %d, %d B, ostatni=%s", label, r.block_number, len(r.raw), r.last)
            if r.last:
                break
            r = A.parse_get_response(self._xfer(A.build_get_request_next(r.block_number), "GET-NEXT"))
        val, end = decode(bytes(raw), 0)
        if end != len(raw):
            log.warning("%s: %d nadmiarowych bajtów po zdekodowaniu", label, len(raw) - end)
        return val

    # ------------------------------------------------------------------ całość
    def open(self):
        self.connect_link()
        return self.associate()

    def close(self):
        if self.use_rlrq:
            self.release()
        self.disconnect_link()
