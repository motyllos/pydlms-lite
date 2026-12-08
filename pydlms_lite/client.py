# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
client.py - sesja DLMS po HDLC: SNRM/UA, AARQ/AARE, GET (z blokami), READ (SN), RLRQ, DISC.

Uwierzytelnienie: brak (klient publiczny), LLS (hasło) albo HLS-GMAC z szyfrowaniem (security=SecurityContext).

Odporność na zakłóconą linię RS485:
  - zgubiona/uszkodzona odpowiedź na ramkę I -> RR z prośbą o powtórzenie (licznik powtarza niepotwierdzoną
    ramkę), a gdy licznik nie dostał zapytania -> ta sama ramka I jeszcze raz (ten sam N(S) i licznik IC);
  - max_info_rx: krótsze ramki od licznika (SNRM), dłuższe APDU licznik segmentuje;
  - get(): po utracie łącza nowa sesja (reopen_budget razy).
"""
import json
import logging
import os

from . import apdu as A
from . import hdlc as H
from .axdr import decode

log = logging.getLogger("dlms.client")


class DlmsError(Exception):
    pass


class DlmsLinkError(DlmsError):
    """Brak poprawnej odpowiedzi na poziomie łącza (zgubione / uszkodzone ramki)."""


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
        self.max_info_rx = None     # SNRM: najdłuższe pole info ramek od licznika (np. 32 na zakłóconej linii)
        self.auto_switch_sn = True  # AARE "application-context-name-not-supported" z kontekstem SN -> AARQ SN
        self.reopen_budget = 2      # get(): ile razy wolno zestawić sesję od nowa po utracie łącza
        self.sn_objects = None      # SN: {obis: (adres bazowy, klasa)}
        self.sn_cache = None        # SN: plik JSON z listą obiektów (format jak scripts/read_profile_sn.py)
        self.ns = 0
        self.nr = 0
        self.link = {}
        self.assoc = {}
        log.info("adres klienta %s, adres serwera %s", H.hexs(self.src), H.hexs(self.dst))

    # ------------------------------------------------------------------ HDLC
    def _exchange(self, frame: bytes, label: str, retries: int | None = None) -> H.HdlcFrame:
        """Ramki nienumerowane (SNRM, DISC): wysyła, czeka na odpowiedź, przy błędzie wysyła ponownie."""
        retries = self.retries if retries is None else retries
        for attempt in range(retries + 1):
            self.t.flush_input()
            self.t.send(frame, label)
            f = self._recv_valid(label, attempt, retries)
            if f is not None:
                return f
        raise DlmsLinkError(f"{label}: brak poprawnej odpowiedzi")

    def _recv_valid(self, label: str, attempt: int = 0, retries: int = 0) -> H.HdlcFrame | None:
        """Jedna ramka z poprawnym HCS/FCS, zaadresowana do nas; inaczej None."""
        raw = self.t.recv_frame()
        if raw is None:
            log.warning("%s: brak odpowiedzi (próba %d/%d)", label, attempt + 1, retries + 1)
            return None
        try:
            f = H.parse_frame(raw)
        except ValueError as e:
            log.warning("%s: nieczytelna ramka (%s) %s", label, e, H.hexs(raw))
            return None
        log.debug("RX %s", f.describe())
        if not (f.hcs_ok and f.fcs_ok):
            log.warning("%s: błąd sumy kontrolnej, ramka odrzucona (próba %d/%d)", label, attempt + 1, retries + 1)
            return None
        if f.dst != list(self._decoded(self.src)):
            log.warning("%s: ramka do innego klienta dst=%s - pominięta", label, f.dst)
            return None
        return f

    def _transact(self, frame: bytes, label: str, ns_sent: int | None, rr_ok: bool = False,
                  retries: int | None = None) -> H.HdlcFrame:
        """
        Wymiana ramki numerowanej (I albo RR) z odzyskiwaniem po utracie odpowiedzi:
          - odpowiedź zgubiona/uszkodzona -> RR (N(R) = nasze V(R), bit P): licznik powtarza niepotwierdzoną
            ramkę I albo odpowiada RR - z jego N(R) wiadomo, czy dostał nasze zapytanie;
          - RR z N(R) = ns_sent+1 -> licznik ma zapytanie, odpowiedź zginęła -> znowu RR;
          - RR z N(R) = ns_sent   -> licznik nie dostał zapytania -> ta sama ramka I (te same bajty,
            ten sam N(S) i licznik IC - dla licznika to pierwszy odbiór);
          - ramka I z N(S) = V(R)-1 -> duplikat poprzedniej odpowiedzi, pomijany.
        Wcześniej ponawiano samą ramkę I: licznik traktował ją jako duplikat i odpowiadał RR
        ("oczekiwano ramki I, jest RR"), a numeracja HDLC rozjeżdżała się.
        """
        retries = self.retries if retries is None else retries
        poll = H.build_frame(self.dst, self.src, H.ctrl_rr(self.nr))
        self.t.flush_input()
        self.t.send(frame, label)
        for attempt in range(retries + 1):
            f = self._recv_valid(label, attempt, retries)
            if f is not None and f.kind == "I" and f.ns == ((self.nr - 1) & 7):
                log.warning("%s: duplikat poprzedniej odpowiedzi (N(S)=%d) - pominięty", label, f.ns)
                f = None
            if f is not None and f.kind == "RR" and ns_sent is not None:
                if f.nr == ((ns_sent + 1) & 7):
                    if rr_ok:
                        return f
                    log.warning("%s: licznik ma zapytanie, odpowiedź zginęła - RR z prośbą o powtórzenie", label)
                    again, again_label = poll, f"{label} RR"
                else:
                    log.warning("%s: licznik nie przyjął ramki (RR N(R)=%d) - wysyłam ją ponownie", label, f.nr)
                    again, again_label = frame, label
            elif f is not None:
                return f
            else:
                again, again_label = (poll, f"{label} RR") if ns_sent is not None else (frame, label)
            if attempt == retries:
                break
            self.t.flush_input()
            self.t.send(again, again_label)
        raise DlmsLinkError(f"{label}: brak poprawnej odpowiedzi")

    @staticmethod
    def _decoded(addr: bytes):
        parts, _ = H.decode_address(addr, 0)
        return parts

    def connect_link(self):
        self.t.flush_input()
        params = self.snrm_params
        if self.max_info_rx:
            # klucze z perspektywy klienta: max_info_rx = najdłuższe pole info, jakie licznik może nam wysłać
            params = dict(params or {})
            params.setdefault("max_info_tx", 128)
            params.update(max_info_rx=self.max_info_rx, window_tx=1, window_rx=1)
        f = self._exchange(H.build_snrm(self.dst, self.src, params), "SNRM")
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
            ns = self.ns
            frame = H.build_frame(self.dst, self.src, H.ctrl_i(ns, self.nr), chunk, segmented=not last)
            f = self._transact(frame, f"{label} I{idx}", ns_sent=ns, rr_ok=not last, retries=retries)
            self.ns = (ns + 1) & 7
            if not last and f.kind != "RR":
                raise DlmsLinkError(f"podczas segmentacji oczekiwano RR, jest {f.kind}")
        # odbiór odpowiedzi (może być w wielu segmentach)
        resp = bytearray()
        seg = 0
        while True:
            if f.kind == "FRMR":
                raise DlmsLinkError(f"FRMR od licznika: {f.info.hex()}")
            if f.kind == "DM":
                raise DlmsLinkError("DM - licznik zerwał łącze")
            if f.kind != "I":
                raise DlmsLinkError(f"oczekiwano ramki I, jest {f.kind}")
            if f.ns != self.nr:
                log.warning("N(S) licznika=%d, oczekiwano %d", f.ns, self.nr)
            self.nr = (f.ns + 1) & 7
            resp += f.info
            if not f.segmented:
                break
            seg += 1
            f = self._transact(H.build_frame(self.dst, self.src, H.ctrl_rr(self.nr)),
                               f"{label} segment {seg}", ns_sent=None, retries=retries)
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
        resp = self._send_i(self.security.wrap(apdu), label)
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
            resp = self._send_i(req, "HLS f(StoC) jawny")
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
            if self.assoc.get("diagnostic") == 2 and ctx == A.APP_CTX_SN.hex().upper() and self.auto_switch_sn:
                log.warning("licznik oczekuje kontekstu SN (short name) - ponawiam AARQ jako SN")
                self.logical_name = False
                return self._associate_sn()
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
        self.assoc["referencing"] = "SN"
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
        """
        Zwraca DlmsValue. Rzuca DlmsError z kodem DataAccessResult przy odmowie.
        LN: GET; SN: READ pod adresem z listy obiektów asocjacji (atrybut n = baza + 8*(n-1)).
        Przy utracie łącza (DlmsLinkError) zestawia sesję od nowa - najwyżej reopen_budget razy.
        """
        while True:
            try:
                if self.logical_name:
                    return self._get_ln(class_id, obis, attribute, access_selection)
                return self._get_sn(class_id, obis, attribute, access_selection)
            except DlmsLinkError as e:
                if self.reopen_budget <= 0:
                    raise
                self.reopen_budget -= 1
                log.warning("%s - zestawiam sesję od nowa (zostało %d)", e, self.reopen_budget)
                self.reopen()

    def reopen(self):
        """DISC (bez czekania na skutek) + SNRM + AARQ (z HLS, jeśli skonfigurowane)."""
        if self.link_up:
            self.link_up = False
            try:
                self._exchange(H.build_disc(self.dst, self.src), "DISC", retries=0)
            except DlmsError:
                pass
        self.connect_link()
        self.associate()

    def _get_ln(self, class_id, obis, attribute, access_selection):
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

    # ------------------------------------------------------------------ SN: odczyt pojedynczej nazwy
    def read_sn_value(self, name: int, label: str | None = None):
        """READ jednej nazwy SN; obsługuje transfer blokowy (block-number-access). Zwraca DlmsValue."""
        label = label or f"READ 0x{name:04X}"
        try:
            res = A.parse_read_response(self._send_i(A.build_read_request([name]), label))
        except ValueError as e:
            raise DlmsError(f"{label}: {e}") from e
        kind, val = res[0]
        if kind == "data":
            return val
        if kind == "error":
            raise DlmsError(f"{label}: {A.DATA_ACCESS_RESULT.get(val, f'?{val}')}")
        if kind != "block":
            raise DlmsError(f"{label}: nieoczekiwany wynik {kind}")
        last, nr, raw = val
        buf = bytearray(raw)
        while not last:
            res = A.parse_read_response(self._send_i(bytes([0x05, 0x01, 0x05]) + nr.to_bytes(2, "big"),
                                                     f"{label} blok {nr}"))
            kind, val = res[0]
            if kind != "block" or val[1] != nr + 1:
                raise DlmsError(f"{label}: zaburzona sekwencja bloków po bloku {nr} "
                                "(scripts/read_profile_sn.py ma pełną obsługę wariantów)")
            last, nr, raw = val
            buf += raw
        v, end = decode(bytes(buf), 0)
        return v

    def load_sn_objects(self) -> dict:
        """
        Lista obiektów asocjacji SN (atrybut 2 obiektu Association SN, zwykle 0xFA08) -> {obis: (baza, klasa)}.
        Buforowana w self.sn_cache w formacie scripts/read_profile_sn.py (wspólny plik dla obu skryptów).
        """
        objs = None
        if self.sn_cache and os.path.exists(self.sn_cache):
            with open(self.sn_cache, encoding="utf-8") as fh:
                objs = json.load(fh)
            log.info("lista obiektów SN z pliku %s (%d poz.)", self.sn_cache, len(objs))
        if objs is None:
            try:
                vaa = int(str(self.assoc.get("vaa_name") or "0xFA00"), 16)
            except ValueError:
                vaa = 0xFA00
            lst = self.read_sn_value(A.sn_attr(vaa, 2), "READ lista obiektów SN")
            objs = []
            for e in lst.value:
                f = e.value  # {base_name long, class_id long-unsigned, version unsigned, logical_name octet-string}
                objs.append({"base": f[0].value & 0xFFFF, "class_id": f[1].value, "version": f[2].value,
                             "obis": A.obis_to_str(bytes(f[3].value))})
            log.info("lista obiektów SN: %d poz.", len(objs))
            if self.sn_cache:
                os.makedirs(os.path.dirname(self.sn_cache) or ".", exist_ok=True)
                with open(self.sn_cache, "w", encoding="utf-8") as fh:
                    json.dump(objs, fh, indent=1)
        self.sn_objects = {o["obis"]: (o["base"], o["class_id"]) for o in objs}
        return self.sn_objects

    def _get_sn(self, class_id, obis, attribute, access_selection):
        label = f"READ {class_id}/{obis}/{attribute}"
        if access_selection:
            raise DlmsError(f"{label}: dostęp selektywny w SN - użyj scripts/read_profile_sn.py")
        if self.sn_objects is None:
            self.load_sn_objects()
        key = A.obis_to_str(A.obis_to_bytes(obis))
        ent = self.sn_objects.get(key)
        if ent is None:
            raise DlmsError(f"{label}: object-undefined (brak {key} na liście obiektów SN)")
        base, cls = ent
        if cls != class_id and not (class_id == 15 and cls == 12):  # asocjacja: LN = klasa 15, SN = 12
            log.warning("%s: na liście obiektów klasa %d", label, cls)
        name = A.sn_attr(base, attribute)
        return self.read_sn_value(name, f"{label} (0x{name:04X})")

    # ------------------------------------------------------------------ całość
    def open(self):
        self.connect_link()
        return self.associate()

    def close(self):
        if self.use_rlrq:
            self.release()
        self.disconnect_link()
