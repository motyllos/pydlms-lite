# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
cli.py - wspólne opcje wiersza poleceń, logowanie i budowa połączenia dla skryptów w scripts/.
"""
import logging
import os
import sys
from datetime import datetime

from .client import HdlcDlmsClient
from .transport import SerialTransport, open_mode_e

log = logging.getLogger("dlms.cli")


def add_connection_args(p):
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--port", help="/dev/ttyUSB0, socket://host:port lub rfc2217://host:port")
    g.add_argument("--tcp", help="host:port konwertera RS485-TCP (= --port socket://host:port)")
    p.add_argument("--baud", type=int, default=9600)
    p.add_argument("--format", default="8N1", help="8N1 dla HDLC")
    p.add_argument("--mode-e", action="store_true", help="otwarcie IEC 62056-21 w trybie E (300 Bd)")
    p.add_argument("--client", type=int, default=16, help="adres klienta (16 = public)")
    p.add_argument("--logical", type=int, default=1, help="adres logiczny serwera")
    p.add_argument("--physical", type=int, default=None, help="adres fizyczny serwera")
    p.add_argument("--addr-size", type=int, default=None, choices=[1, 2, 4],
                   help="domyślnie 1 bez --physical, 4 z --physical")
    p.add_argument("--lg", default=None, metavar="SERIAL",
                   help="Landis+Gyr: adres 4B, fizyczny = ostatnie 4 cyfry numeru + 1000")
    p.add_argument("--password", default=None, help="hasło LLS (włącza LLS)")
    p.add_argument("--no-rlrq", action="store_true",
                   help="nie wysyłaj RLRQ (e650/e550 go nie obsługują) - tylko DISC")
    p.add_argument("--timeout", type=float, default=None, help="timeout ramki [s]; domyślnie 5, TCP 8, LoRa: 30")
    p.add_argument("--ibt", type=float, default=1.0, help="cisza między bajtami [s]; LoRa: 8")
    p.add_argument("--retries", type=int, default=1,
                   help="powtórzenia przy zgubionej/uszkodzonej ramce (zakłócona linia RS485: 3)")
    p.add_argument("--max-info", type=int, default=None, metavar="N",
                   help="najdłuższe pole info ramek od licznika (np. 32); krótsze ramki rzadziej giną na "
                        "zakłóconej linii, licznik segmentuje dłuższe odpowiedzi (może wynegocjować więcej)")
    p.add_argument("-v", "--verbose", action="store_true", help="ramki HEX także na ekranie")


def resolve_args(a):
    if a.tcp:
        a.port = f"socket://{a.tcp}"
    if a.timeout is None:
        a.timeout = 8.0 if a.port.startswith("socket://") else 5.0
    if a.lg:
        digits = "".join(c for c in a.lg if c.isdigit())
        a.physical = int(digits[-4:]) + 1000
        a.addr_size = 4
    if a.addr_size is None:
        a.addr_size = 4 if a.physical is not None else 1
    return a


def setup_logging(prefix: str, verbose: bool) -> str:
    os.makedirs("logs", exist_ok=True)
    path = datetime.now().strftime(f"logs/{prefix}_%Y%m%d_%H%M%S.log")
    fmt = logging.Formatter("%(asctime)s.%(msecs)03d %(name)-15s %(levelname)-7s %(message)s", "%H:%M:%S")
    fh = logging.FileHandler(path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    ch = logging.StreamHandler(sys.stderr)
    ch.setLevel(logging.DEBUG if verbose else logging.WARNING)
    ch.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(fh)
    root.addHandler(ch)
    return path


def make_transport(a):
    return SerialTransport(a.port, a.baud, a.format, rx_timeout=a.timeout, inter_byte_timeout=a.ibt)


def sn_objects_path(a) -> str:
    """Plik z listą obiektów SN - ten sam dla read_energy, identify i read_profile_sn (scripts/state/)."""
    tag = a.lg or (str(a.physical) if a.physical else "addr1")
    return os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "state", f"sn_objects_{tag}.json")


def make_client(a, t):
    if a.mode_e:
        info = open_mode_e(t)
        print(f"IEC 62056-21: producent {info['manufacturer']}, ident '{info['ident']}', HDLC {info['baud']} Bd")
    c = HdlcDlmsClient(t, client_address=a.client, server_logical=a.logical,
                       server_physical=a.physical, server_address_size=a.addr_size,
                       password=a.password.encode() if a.password is not None else None,
                       retries=a.retries, use_rlrq=not a.no_rlrq)
    c.max_info_rx = getattr(a, "max_info", None)
    c.sn_cache = sn_objects_path(a)
    return c


def describe_target(a) -> str:
    s = f"{a.port}, klient {a.client}, serwer log={a.logical}"
    if a.physical is not None:
        s += f" fiz={a.physical} ({a.addr_size}B)"
    return s


def hint_for(err, a) -> str:
    """Podpowiedź do typowych błędów połączenia."""
    s = str(err)
    if "SNRM" in s:
        h = "\nPodpowiedź: licznik nie odpowiada na ten adres HDLC."
        if a.lg:
            h += " --lg liczy adres wg reguły Landis+Gyr (4 cyfry + 1000) - innych producentów nie dotyczy."
        h += " Sprawdź adres przez scripts/identify.py --scan <numer>."
        return h
    if "brak poprawnej odpowiedzi" in s or "błąd sumy" in s:
        return ("\nPodpowiedź: ramki giną albo są przekłamane (zakłócona linia RS485, inny master na magistrali)."
                " Spróbuj --retries 3 --max-info 32 i sprawdź linię: scripts/identify.py --scan, terminacja 120 Ω,"
                " polaryzacja A/B, masa.")
    if "authentication-failure" in s:
        h = "\nPodpowiedź: złe hasło/klucz albo zły klient"
        if getattr(a, "keys", None):
            h += (", albo licznik ramek klienta niższy niż ostatnio przyjęty przez licznik "
                  "(plik state/ic_*.json; jeśli 'odszyfrowanie nie powiodło się' - to klucze)")
        return h + ". NIE ponawiaj w pętli - licznik może zablokować port po serii nieudanych logowań."
    return ""
