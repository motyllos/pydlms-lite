# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
security.py - Security Suite 0 (AES-GCM-128) dla DLMS/COSEM: szyfrowanie APDU (glo-*), HLS-GMAC,
licznik ramek (invocation counter) z trwałym zapisem.

Parametry zweryfikowane na prawdziwym liczniku Apator (odszyfrowanie AARE):
  IV  = system title nadawcy (8 B) || invocation counter (4 B)
  AAD = SC || GAK                    (SC=0x30: uwierzytelnianie + szyfrowanie)
  tag = 12 B (GCM skrócony do 96 bitów)
  glo-APDU = tag | długość | SC | IC | szyfrogram | tag

AES wykonuje biblioteka 'cryptography' (pip install cryptography); cała reszta jest tutaj.
"""
import json
import logging
import os
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .axdr import decode_length, encode_length

log = logging.getLogger("dlms.security")

SC_AUTH = 0x10
SC_ENC = 0x20
SC_AUTH_ENC = 0x30
TAG_LEN = 12

# APDU jawne -> glo-ciphered (Green Book, tabela znaczników)
GLO_REQUEST = {0xC0: 0xC8, 0xC1: 0xC9, 0xC3: 0xCB}
GLO_RESPONSE = {0xCC: 0xC4, 0xCD: 0xC5, 0xCF: 0xC7}
GLO_INITIATE_REQUEST = 0x21
GLO_INITIATE_RESPONSE = 0x28


class SecurityError(Exception):
    pass


def _gcm_encrypt(key, iv, aad, plaintext):
    e = Cipher(algorithms.AES(key), modes.GCM(iv)).encryptor()
    e.authenticate_additional_data(aad)
    ct = e.update(plaintext) + e.finalize()
    return ct, e.tag[:TAG_LEN]


def _gcm_decrypt(key, iv, aad, ct, tag):
    d = Cipher(algorithms.AES(key), modes.GCM(iv, tag, min_tag_length=TAG_LEN)).decryptor()
    d.authenticate_additional_data(aad)
    return d.update(ct) + d.finalize()


class InvocationCounter:
    """
    Licznik ramek klienta, zapisywany na dysk PRZED wysłaniem ramki.
    Start = max(ostatnia zapisana + 1, czas Unix): zawsze rośnie między uruchomieniami,
    nawet bez pliku stanu. Licznik odrzuca IC nie większy od ostatnio przyjętego.
    """
    def __init__(self, path: str, floor_unix: bool = True):
        self.path = path
        self.value = 0
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.value = json.load(f).get("ic", 0)
        if floor_unix:
            self.value = max(self.value, int(time.time()))

    def next(self) -> int:
        self.value += 1
        if self.value > 0xFFFFFFFF:
            raise SecurityError("licznik ramek przekroczył 2^32 - wymagana zmiana kluczy")
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ic": self.value, "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
        os.replace(tmp, self.path)
        return self.value


class SecurityContext:
    def __init__(self, guek: bytes, gak: bytes, client_system_title: bytes, ic: InvocationCounter,
                 sc: int = SC_AUTH_ENC):
        if len(guek) != 16 or len(gak) != 16:
            raise SecurityError("GUEK i GAK muszą mieć 16 B (Suite 0)")
        if len(client_system_title) != 8:
            raise SecurityError("system title klienta musi mieć 8 B")
        self.guek = guek
        self.gak = gak
        self.client_st = client_system_title
        self.server_st = None
        self.ic = ic
        self.sc = sc
        self.server_ic = None

    # ------------------------------------------------------------ szyfrowanie
    def _aad(self, sc, extra=b""):
        return bytes([sc]) + self.gak + extra if sc & SC_AUTH else b""

    def protect(self, plaintext: bytes) -> bytes:
        """Zwraca SC || IC || szyfrogram || tag (bez znacznika glo)."""
        ic = self.ic.next()
        iv = self.client_st + ic.to_bytes(4, "big")
        sc = self.sc
        if sc & SC_ENC:
            ct, tag = _gcm_encrypt(self.guek, iv, self._aad(sc), plaintext)
        else:  # tylko uwierzytelnianie: jawny tekst w AAD
            ct, tag = plaintext, _gcm_encrypt(self.guek, iv, self._aad(sc, plaintext), b"")[1]
        return bytes([sc]) + ic.to_bytes(4, "big") + ct + (tag if sc & SC_AUTH else b"")

    def unprotect(self, body: bytes) -> bytes:
        """body = SC || IC || szyfrogram || tag; zwraca jawny tekst. Wymaga system title licznika."""
        if self.server_st is None:
            raise SecurityError("nieznany system title licznika")
        sc, ic = body[0], int.from_bytes(body[1:5], "big")
        data = body[5:]
        iv = self.server_st + ic.to_bytes(4, "big")
        try:
            if sc & SC_ENC and sc & SC_AUTH:
                pt = _gcm_decrypt(self.guek, iv, self._aad(sc), data[:-TAG_LEN], data[-TAG_LEN:])
            elif sc & SC_ENC:
                d = Cipher(algorithms.AES(self.guek), modes.CTR(iv + b"\x00\x00\x00\x02")).decryptor()
                pt = d.update(data) + d.finalize()
            elif sc & SC_AUTH:
                pt = data[:-TAG_LEN]
                _gcm_decrypt(self.guek, iv, self._aad(sc, pt), b"", data[-TAG_LEN:])
            else:
                pt = data
        except Exception as e:
            raise SecurityError(f"odszyfrowanie nie powiodło się (SC=0x{sc:02X}, IC={ic}): "
                                f"zły GUEK/GAK albo system title licznika") from e
        if self.server_ic is not None and ic <= self.server_ic:
            log.warning("IC licznika nie rośnie: %d <= %d (możliwa powtórka ramki)", ic, self.server_ic)
        self.server_ic = ic
        return pt

    # ------------------------------------------------------------ glo-APDU
    def wrap(self, apdu: bytes) -> bytes:
        tag = GLO_REQUEST.get(apdu[0])
        if tag is None:
            raise SecurityError(f"brak odpowiednika glo dla APDU 0x{apdu[0]:02X}")
        body = self.protect(apdu)
        return bytes([tag]) + encode_length(len(body)) + body

    def unwrap(self, apdu: bytes) -> bytes:
        if apdu[0] not in GLO_RESPONSE and apdu[0] != GLO_INITIATE_RESPONSE:
            return apdu  # jawne (np. exception-response 0xD8)
        ln, p = decode_length(apdu, 1)
        return self.unprotect(apdu[p:p + ln])

    # ------------------------------------------------------------ HLS-GMAC
    def gmac(self, system_title: bytes, ic: int, challenge: bytes) -> bytes:
        """f(challenge) = SC(0x10) || IC || GMAC(SC || GAK || challenge) z IV = system title || IC."""
        iv = system_title + ic.to_bytes(4, "big")
        _, tag = _gcm_encrypt(self.guek, iv, bytes([SC_AUTH]) + self.gak + challenge, b"")
        return bytes([SC_AUTH]) + ic.to_bytes(4, "big") + tag

    def client_proof(self, stoc: bytes, same_ic_as_next_frame: bool = True) -> bytes:
        """
        f(StoC). same_ic_as_next_frame=True: IC dowodu = IC ramki glo-action, która go niesie
        (przykład HLS-GMAC w Green Book, tak robi Gurux). Licznik po odszyfrowaniu ramki zapamiętuje jej IC;
        dowód z niższym IC traktuje jak powtórkę i zrywa asocjację (zaobserwowane na liczniku Apator).
        """
        ic = self.ic.value + 1 if same_ic_as_next_frame else self.ic.next()
        return self.gmac(self.client_st, ic, stoc)

    def verify_server_proof(self, proof: bytes, ctos: bytes) -> bool:
        if len(proof) != 1 + 4 + TAG_LEN or proof[0] != SC_AUTH:
            return False
        ic = int.from_bytes(proof[1:5], "big")
        return self.gmac(self.server_st, ic, ctos) == proof
