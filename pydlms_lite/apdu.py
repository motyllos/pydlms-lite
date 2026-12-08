# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
apdu.py - APDU warstwy aplikacji DLMS/COSEM (Green Book, IEC 62056-5-3).

Zakres (krok 1):
  - AARQ: bez uwierzytelnienia (klient publiczny) i LLS (hasło)
  - parsowanie AARE (wynik, diagnostyka, negocjowana zgodność i max PDU)
  - GET-Request-Normal, GET-Request-Next (transfer blokowy)
  - parsowanie GET-Response (Normal, WithDatablock)
  - RLRQ / RLRE
  - OBIS: konwersje tekst <-> 6 bajtów
"""
from .axdr import decode, decode_length, encode_length

# ---------------------------------------------------------------------------
# OBIS
# ---------------------------------------------------------------------------
def obis_to_bytes(obis: str) -> bytes:
    """Akceptuje '1-0:1.8.0.255', '1.0.1.8.0.255', '0-0:96.1.0*255', '1-0:1.8.0' (F=255)."""
    s = obis.strip().replace("-", ".").replace(":", ".").replace("*", ".").replace("&", ".")
    parts = [int(p) for p in s.split(".") if p != ""]
    if len(parts) == 5:
        parts.append(255)
    if len(parts) != 6 or any(not 0 <= p <= 255 for p in parts):
        raise ValueError(f"zły kod OBIS: {obis}")
    return bytes(parts)


def obis_to_str(b: bytes) -> str:
    return f"{b[0]}-{b[1]}:{b[2]}.{b[3]}.{b[4]}.{b[5]}"


# ---------------------------------------------------------------------------
# AARQ
# ---------------------------------------------------------------------------
# application-context-name: joint-iso-ctt(2) country(16) country-name(756) identified-organization(5)
# DLMS-UA(8) application-context(1) {1=LN no cipher, 2=SN no cipher, 3=LN cipher, 4=SN cipher}
APP_CTX_LN = bytes.fromhex("60857405080101")
APP_CTX_SN = bytes.fromhex("60857405080102")
MECH_LLS = bytes.fromhex("60857405080201")  # mechanism-name: low-level-security

# Conformance block (24 bity), proponowany przez klienta. 0x007E1F = bity 9-14
# (priority-mgmt, attribute0-get, block-transfer get/set/action, multiple-references)
# + bity 19-23 (get, set, selective-access, event-notification, action).
# Licznik odpowiada podzbiorem, który faktycznie obsługuje (log 'conformance_names').
CONFORMANCE_LN_DEFAULT = 0x007E1F

CONFORMANCE_BITS = {
    # numer bitu wg Green Book (0 = MSB z 24)
    1: "general-protection", 2: "general-block-transfer", 3: "read", 4: "write",
    5: "unconfirmed-write", 8: "attribute0-supported-with-set", 9: "priority-mgmt-supported",
    10: "attribute0-supported-with-get", 11: "block-transfer-with-get-or-read",
    12: "block-transfer-with-set-or-write", 13: "block-transfer-with-action",
    14: "multiple-references", 15: "information-report", 16: "data-notification",
    17: "access", 18: "parameterized-access", 19: "get", 20: "set",
    21: "selective-access", 22: "event-notification", 23: "action",
}


def conformance_names(value: int) -> list[str]:
    return [name for bit, name in sorted(CONFORMANCE_BITS.items()) if value & (1 << (23 - bit))]


def build_initiate_request(conformance: int = CONFORMANCE_LN_DEFAULT, max_pdu: int = 0xFFFF) -> bytes:
    return (bytes([0x01,        # initiateRequest
                   0x00,        # dedicated-key: brak
                   0x00,        # response-allowed: domyślnie TRUE
                   0x00,        # proposed-quality-of-service: brak
                   0x06,        # proposed-dlms-version-number = 6
                   0x5F, 0x1F, 0x04, 0x00])  # [APPLICATION 31] conformance, bit-string 4B, 0 bitów nieużytych
            + conformance.to_bytes(3, "big")
            + max_pdu.to_bytes(2, "big"))


def build_aarq(password: bytes | None = None, logical_name: bool = True,
               conformance: int = CONFORMANCE_LN_DEFAULT, max_pdu: int = 0xFFFF) -> bytes:
    ctx = APP_CTX_LN if logical_name else APP_CTX_SN
    body = bytes([0xA1, len(ctx) + 2, 0x06, len(ctx)]) + ctx
    if password is not None:
        body += bytes([0x8A, 0x02, 0x07, 0x80])                   # sender-acse-requirements: authentication
        body += bytes([0x8B, len(MECH_LLS)]) + MECH_LLS            # mechanism-name
        body += bytes([0xAC, len(password) + 2, 0x80, len(password)]) + password  # calling-authentication-value
    ini = build_initiate_request(conformance, max_pdu)
    body += bytes([0xBE, len(ini) + 2, 0x04, len(ini)]) + ini      # user-information
    return bytes([0x60]) + encode_length(len(body)) + body


ASSOC_RESULT = {0: "accepted", 1: "rejected-permanent", 2: "rejected-transient"}
ACSE_DIAG = {
    0: "null", 1: "no-reason-given", 2: "application-context-name-not-supported",
    3: "calling-AP-title-not-recognized", 4: "calling-AP-invocation-identifier-not-recognized",
    5: "calling-AE-qualifier-not-recognized", 6: "calling-AE-invocation-identifier-not-recognized",
    7: "called-AP-title-not-recognized", 8: "called-AP-invocation-identifier-not-recognized",
    9: "called-AE-qualifier-not-recognized", 10: "called-AE-invocation-identifier-not-recognized",
    11: "authentication-mechanism-name-not-recognised", 12: "authentication-mechanism-name-required",
    13: "authentication-failure", 14: "authentication-required",
}
CONFIRMED_SERVICE_ERROR = {
    1: "initiateError", 2: "getStatus", 3: "getNameList", 4: "getVariableAttribute",
    5: "read", 6: "write", 7: "getDataSetAttribute", 8: "getTIAttribute",
    9: "changeScope", 10: "start", 11: "stop", 12: "resume", 13: "makeUsable",
    14: "initiateLoad", 15: "loadSegment", 16: "terminateLoad", 17: "initiateUpLoad",
    18: "upLoadSegment", 19: "terminateUpLoad",
}


def _iter_tlv(buf: bytes, pos: int, end: int):
    while pos < end:
        tag = buf[pos]
        ln, p = decode_length(buf, pos + 1)
        yield tag, buf[p:p + ln]
        pos = p + ln


def parse_aare(apdu: bytes) -> dict:
    if not apdu or apdu[0] != 0x61:
        raise ValueError(f"oczekiwano AARE (0x61), jest 0x{apdu[0]:02X}" if apdu else "puste APDU")
    ln, pos = decode_length(apdu, 1)
    out = {"result": None, "diagnostic": None, "raw_tags": []}
    for tag, val in _iter_tlv(apdu, pos, pos + ln):
        out["raw_tags"].append(f"{tag:02X}")
        if tag == 0xA1:  # application-context-name
            out["app_context"] = val[2:].hex().upper()
        elif tag == 0xA2:  # result: 02 01 xx
            out["result"] = val[-1]
            out["result_text"] = ASSOC_RESULT.get(val[-1], f"?{val[-1]}")
        elif tag == 0xA3:  # result-source-diagnostic: A1|A2 03 02 01 xx
            src = "acse-service-user" if val[0] == 0xA1 else "acse-service-provider"
            out["diagnostic"] = val[-1]
            out["diagnostic_text"] = f"{src}: " + (ACSE_DIAG.get(val[-1], f"?{val[-1]}")
                                                   if val[0] == 0xA1 else str(val[-1]))
        elif tag == 0xA4:  # responding-AP-title (system title licznika)
            out["server_system_title"] = val[2:].hex().upper() if len(val) > 2 else val.hex()
        elif tag == 0x88:
            out["responder_acse_requirements"] = val.hex()
        elif tag == 0x89:
            out["mechanism_name"] = val.hex().upper()
        elif tag == 0xAA:  # responding-authentication-value (challenge S->C dla HLS)
            out["server_challenge"] = val[2:].hex().upper()
        elif tag == 0xBE:  # user-information: 04 len <xDLMS>
            out["user_info_raw"] = bytes(val[2:])
            out.update(_parse_initiate_response(val[2:]))
    return out


def _parse_initiate_response(x: bytes) -> dict:
    if not x:
        return {}
    if x[0] == 0x08:  # InitiateResponse
        p = 1
        if x[p]:  # negotiated-quality-of-service obecne
            p += 2
        else:
            p += 1
        version = x[p]; p += 1
        # conformance: 5F 1F 04 00 + 3 B (norma) albo 5F 04 00 + 3 B (starsze L+G, np. ZMD B40 - zob. log MAP110)
        if x[p:p + 2] == b"\x5F\x1F":
            conf = int.from_bytes(x[p + 4:p + 7], "big")
            p += 7
        elif x[p:p + 2] == b"\x5F\x04":
            conf = int.from_bytes(x[p + 3:p + 6], "big")
            p += 6
        else:
            return {"initiate_response": x.hex().upper()}
        max_pdu = int.from_bytes(x[p:p + 2], "big")
        vaa = int.from_bytes(x[p + 2:p + 4], "big")  # LN: 0x0007; SN: adres bazowy obiektu asocjacji (np. 0xFA00)
        return {"dlms_version": version, "conformance": conf,
                "conformance_names": conformance_names(conf),
                "server_max_pdu": max_pdu, "vaa_name": f"0x{vaa:04X}"}
    if x[0] == 0x0E:  # confirmedServiceError
        return {"service_error": describe_service_error(x)}
    return {"initiate_response": x.hex().upper()}


SERVICE_ERROR_CATEGORY = {
    0: "application-reference", 1: "hardware-resource", 2: "vde-state-error", 3: "service",
    4: "definition", 5: "access", 6: "initiate", 7: "load-data-set", 8: "change-scope",
    9: "task", 10: "other",
}
SERVICE_ERROR_CODES = {  # tylko najczęstsze kategorie
    3: {0: "other", 1: "pdu-size", 2: "service-unsupported"},
    6: {0: "other", 1: "dlms-version-too-low", 2: "incompatible-conformance",
        3: "pdu-size-too-short", 4: "refused-by-the-VDE-Handler"},
    5: {0: "other", 1: "scope-of-access-violated", 2: "object-access-violated",
        3: "hardware-fault", 4: "object-unavailable"},
}


def describe_service_error(apdu: bytes) -> str:
    """confirmedServiceError: 0E <usługa> <kategoria> <kod>."""
    if len(apdu) < 4 or apdu[0] != 0x0E:
        return apdu.hex().upper()
    svc = CONFIRMED_SERVICE_ERROR.get(apdu[1], f"?{apdu[1]}")
    cat = SERVICE_ERROR_CATEGORY.get(apdu[2], f"?{apdu[2]}")
    code = SERVICE_ERROR_CODES.get(apdu[2], {}).get(apdu[3], str(apdu[3]))
    return f"{svc} / {cat} / {code}"


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------
INVOKE_ID_PRIORITY = 0xC1  # invoke-id 1, service-class confirmed, priority high

DATA_ACCESS_RESULT = {
    0: "success", 1: "hardware-fault", 2: "temporary-failure", 3: "read-write-denied",
    4: "object-undefined", 9: "object-class-inconsistent", 11: "object-unavailable",
    12: "type-unmatched", 13: "scope-of-access-violated", 14: "data-block-unavailable",
    15: "long-get-aborted", 16: "no-long-get-in-progress", 17: "long-set-aborted",
    18: "no-long-set-in-progress", 19: "data-block-number-invalid", 250: "other-reason",
}


def build_get_request(class_id: int, obis: str | bytes, attribute: int,
                      access_selection: bytes | None = None, invoke: int = INVOKE_ID_PRIORITY) -> bytes:
    ob = obis if isinstance(obis, bytes) else obis_to_bytes(obis)
    apdu = bytes([0xC0, 0x01, invoke]) + class_id.to_bytes(2, "big") + ob + bytes([attribute])
    if access_selection:
        apdu += b"\x01" + access_selection
    else:
        apdu += b"\x00"
    return apdu


def build_get_request_next(block_number: int, invoke: int = INVOKE_ID_PRIORITY) -> bytes:
    return bytes([0xC0, 0x02, invoke]) + block_number.to_bytes(4, "big")


class GetResult:
    """Wynik GET: data (DlmsValue) albo error (kod DataAccessResult); dla bloków last/block_number/raw."""
    def __init__(self, kind, data=None, error=None, last=True, block_number=None, raw=b""):
        self.kind = kind
        self.data = data
        self.error = error
        self.last = last
        self.block_number = block_number
        self.raw = raw

    @property
    def error_text(self):
        return None if self.error is None else DATA_ACCESS_RESULT.get(self.error, f"?{self.error}")


def parse_get_response(apdu: bytes) -> GetResult:
    if not apdu:
        raise ValueError("puste APDU")
    if apdu[0] == 0xD8:  # ExceptionResponse
        return GetResult("exception", error=apdu[2] if len(apdu) > 2 else None, raw=apdu)
    if apdu[0] == 0x0E:  # confirmedServiceError (starsze liczniki)
        return GetResult("service-error", error=apdu[3] if len(apdu) > 3 else None, raw=apdu)
    if apdu[0] != 0xC4:
        raise ValueError(f"oczekiwano GET-Response (0xC4), jest 0x{apdu[0]:02X}")
    rtype = apdu[1]
    if rtype == 0x01:  # normal
        if apdu[3] == 0x00:
            val, _ = decode(apdu, 4)
            return GetResult("normal", data=val, raw=apdu)
        return GetResult("normal", error=apdu[4], raw=apdu)
    if rtype == 0x02:  # with-datablock
        last = apdu[3] != 0
        block = int.from_bytes(apdu[4:8], "big")
        if apdu[8] == 0x00:  # raw-data
            ln, p = decode_length(apdu, 9)
            return GetResult("block", last=last, block_number=block, raw=bytes(apdu[p:p + ln]))
        return GetResult("block", last=True, block_number=block, error=apdu[9])
    raise NotImplementedError(f"GET-Response typu {rtype} (with-list) - kolejny krok")


# ---------------------------------------------------------------------------
# Short Name (SN) - starsze liczniki L+G (ZMD ... B40); forma zgodna z logiem L+G MAP110
# ---------------------------------------------------------------------------
CONFORMANCE_SN_DEFAULT = 0x1C1320  # read, write, unconfirmed-write, block-transfer, multiple-ref, inf.-report, param.-access


def build_aarq_sn(conformance: int = CONFORMANCE_SN_DEFAULT, max_pdu: int = 0, legacy_tag: bool = True,
                  protocol_version: bool = True) -> bytes:
    """
    AARQ dla SN bez uwierzytelnienia. Domyślnie bajt w bajt jak MAP110:
    60 20 80 02 07 80 A1 09 06 07 60857405080102 BE 0F 04 0D 01 00 00 00 06 5F 04 00 1C1320 0000
    """
    ini = bytes([0x01, 0x00, 0x00, 0x00, 0x06])
    ini += (bytes([0x5F, 0x04, 0x00]) if legacy_tag else bytes([0x5F, 0x1F, 0x04, 0x00])) + conformance.to_bytes(3, "big")
    ini += max_pdu.to_bytes(2, "big")
    body = bytes([0x80, 0x02, 0x07, 0x80]) if protocol_version else b""
    body += bytes([0xA1, len(APP_CTX_SN) + 2, 0x06, len(APP_CTX_SN)]) + APP_CTX_SN
    body += bytes([0xBE, len(ini) + 2, 0x04, len(ini)]) + ini
    return bytes([0x60]) + encode_length(len(body)) + body


def build_read_request(base_names: list[int]) -> bytes:
    """ReadRequest: 05 <liczba> { 02 <nazwa 2 B> }... (variable-name)."""
    out = bytes([0x05]) + encode_length(len(base_names))
    for bn in base_names:
        out += b"\x02" + bn.to_bytes(2, "big")
    return out


def parse_read_response(apdu: bytes) -> list[tuple[str, object]]:
    """
    ReadResponse: 0C <liczba> { 00 <Data> | 01 <DataAccessResult> | 02 <data-block-result> | 03 <block-number> }.
    Zwraca [('data', DlmsValue) | ('error', kod) | ('block', (ostatni, nr, surowe bajty)) | ('block-number', nr)].
    """
    if apdu[:1] == b"\x0E":
        raise ValueError(f"confirmedServiceError: {describe_service_error(apdu)}")
    if apdu[:1] != b"\x0C":
        raise ValueError(f"oczekiwano ReadResponse (0x0C), jest 0x{apdu[0]:02X}")
    n, p = decode_length(apdu, 1)
    out = []
    for _ in range(n):
        choice = apdu[p]
        if choice == 0x00:
            v, p = decode(apdu, p + 1)
            out.append(("data", v))
        elif choice == 0x01:
            out.append(("error", apdu[p + 1]))
            p += 2
        elif choice == 0x02:  # last-block BOOLEAN, block-number Unsigned16, raw-data OCTET STRING
            last = apdu[p + 1] != 0
            nr = int.from_bytes(apdu[p + 2:p + 4], "big")
            ln, q = decode_length(apdu, p + 4)
            out.append(("block", (last, nr, bytes(apdu[q:q + ln]))))
            p = q + ln
        elif choice == 0x03:
            out.append(("block-number", int.from_bytes(apdu[p + 1:p + 3], "big")))
            p += 3
        else:
            raise NotImplementedError(f"ReadResponse: wariant 0x{choice:02X}")
    return out


def sn_attr(base: int, attribute: int) -> int:
    """Adres atrybutu w SN: baza + 8*(atrybut-1)."""
    return base + 8 * (attribute - 1)


# ---------------------------------------------------------------------------
# AARQ z HLS (Security Suite 0)
# ---------------------------------------------------------------------------
APP_CTX_LN_CIPHER = bytes.fromhex("60857405080103")
MECH_HLS_GMAC = bytes.fromhex("60857405080205")


def build_aarq_hls(client_system_title: bytes, ctos: bytes, glo_initiate: bytes,
                   mechanism: bytes = MECH_HLS_GMAC, ctx: bytes = APP_CTX_LN_CIPHER) -> bytes:
    """AARQ: kontekst LN z szyfrowaniem, calling-AP-title, HLS, wyzwanie CtoS, zaszyfrowany InitiateRequest."""
    body = bytes([0xA1, len(ctx) + 2, 0x06, len(ctx)]) + ctx
    body += bytes([0xA6, len(client_system_title) + 2, 0x04, len(client_system_title)]) + client_system_title
    body += bytes([0x8A, 0x02, 0x07, 0x80])
    body += bytes([0x8B, len(mechanism)]) + mechanism
    body += bytes([0xAC, len(ctos) + 2, 0x80, len(ctos)]) + ctos
    body += bytes([0xBE]) + encode_length(len(glo_initiate) + 2) + bytes([0x04]) + encode_length(len(glo_initiate)) + glo_initiate
    return bytes([0x60]) + encode_length(len(body)) + body


# ---------------------------------------------------------------------------
# ACTION
# ---------------------------------------------------------------------------
ACTION_RESULT = {0: "success", 1: "hardware-fault", 2: "temporary-failure", 3: "read-write-denied",
                 4: "object-undefined", 9: "object-class-inconsistent", 11: "object-unavailable",
                 12: "type-unmatched", 13: "scope-of-access-violated", 250: "other-reason"}


def build_action_request(class_id: int, obis: str | bytes, method: int, data: bytes | None,
                         invoke: int = INVOKE_ID_PRIORITY) -> bytes:
    ob = obis if isinstance(obis, bytes) else obis_to_bytes(obis)
    apdu = bytes([0xC3, 0x01, invoke]) + class_id.to_bytes(2, "big") + ob + bytes([method])
    return apdu + (b"\x01" + data if data is not None else b"\x00")


def parse_action_response(apdu: bytes) -> tuple[int, object]:
    """Zwraca (wynik, DlmsValue|None). Obsługuje Action-Response-Normal."""
    if apdu[0] == 0xD8:
        raise ValueError(f"exception-response: {apdu.hex()}")
    if apdu[:2] != b"\xC7\x01":
        raise ValueError(f"oczekiwano ACTION-Response-Normal, jest {apdu[:2].hex()}")
    result = apdu[3]
    if len(apdu) > 4 and apdu[4] == 0x01 and apdu[5] == 0x00:
        val, _ = decode(apdu, 6)
        return result, val
    return result, None


# ---------------------------------------------------------------------------
# RLRQ
# ---------------------------------------------------------------------------
def build_rlrq() -> bytes:
    return bytes([0x62, 0x03, 0x80, 0x01, 0x00])  # reason: normal
