#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
read_profile_sn.py - profile (Profile generic, klasa 7) z liczników Landis+Gyr adresowanych
krótkimi nazwami (SN), np. ZMD firmware B40, które odrzucają kontekst LN
("application-context-name-not-supported -> licznik oczekuje kontekstu: SN").

Korzysta z modułów pakietu pydlms_lite (cli, client, axdr, cosem):
  - łącze HDLC, segmentacja, AARQ SN (bajt w bajt jak MAP110) - HdlcDlmsClient z logical_name=False
  - tu: READ z parameterized-access (selektor 1 range / 2 entry), transfer blokowy SN,
        lista obiektów asocjacji SN (mapa OBIS -> adres bazowy), dekodowanie bufora

Adresy SN: atrybut n obiektu = adres bazowy + 8*(n-1). Profile generic:
  atr.2 buffer, 3 capture_objects, 4 capture_period, 5 sort_method, 7 entries_in_use, 8 profile_entries

Tryby:
  (bez --profile)            lista profili z listy obiektów + metadane + test: ostatnie 2 wpisy (range i entry)
  --profile OBIS --last N     ostatnie N okresów wg ZEGARA LICZNIKA -> CSV
  --profile OBIS --from/--to  zakres dat (czas licznika) -> CSV
  --profile OBIS --full       cały bufor bez selekcji (może być duży)

L+G w kolejnych wierszach odpowiedzi często wstawia null zamiast czasu - czas jest wtedy odtwarzany
(poprzedni + okres) i oznaczany w CSV kolumną 'czas_odtw' = 1.

Przykłady:
  python3 scripts/read_profile_sn.py --port /dev/ttyACM0 --lg 12343026 --no-rlrq
  python3 scripts/read_profile_sn.py --port /dev/ttyACM0 --lg 12343026 --no-rlrq --profile 1-1:99.1.0.255 --last 96
  python3 scripts/read_profile_sn.py --port /dev/ttyACM0 --lg 12343026 --no-rlrq --profile 1-1:99.1.0.255 \\
      --from "2026-11-01 00:00" --to "2026-11-30 00:00"

Dzień / miesiąc (czas licznika, z wierszem granicznym 00:00 na obu końcach - przyrost = ostatni - pierwszy):
  ... --profile 1-0:99.1.0.255 --day 2026-11-15
  ... --profile 1-0:99.1.0.255 --month 2026-11

Port współdzielony z odczytem z crona (np. examples/lg_to_mysql.py co 15 min): przed każdym pełnym kwadransem
sesja jest zamykana i wznawiana po nim (--no-cron-guard wyłącza); blokada /tmp/meter_<port>.lock wspólna
dla wszystkich skryptów, które jej używają. Zerwane łącze -> nowe połączenie i ponowienie porcji (max 3).

Lista obiektów jest buforowana w state/sn_objects_<numer>.json (--refresh-objects wymusza ponowny odczyt).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import csv
import fcntl
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta

from pydlms_lite.axdr import cosem_datetime_to_dt, decode
from pydlms_lite.cli import add_connection_args, describe_target, make_client, make_transport, resolve_args, setup_logging
from pydlms_lite.client import DlmsError
from pydlms_lite.cosem import UNITS, obis_str, parse_scaler_unit, scaled

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(SCRIPT_DIR, "state")
OUT_DIR = os.path.join(SCRIPT_DIR, "profiles")
DEFAULT_VAA = 0xFA00
LOCK_WAIT_S = 120     # wspólna blokada portu z innymi skryptami
GUARD_BEFORE = 45     # s przed pełnym kwadransem: zamknij sesję
GUARD_AFTER = 90      # s po pełnym kwadransie: wznów (odczyt z crona trwa kilka s)
MAX_RECONNECTS = 3

log = logging.getLogger("dlms.profile_sn")

DATA_ACCESS_RESULT = {
    0: "success", 1: "hardware-fault", 2: "temporary-failure", 3: "read-write-denied", 4: "object-undefined",
    9: "object-class-inconsistent", 11: "object-unavailable", 12: "type-unmatched",
    13: "scope-of-access-violated", 14: "data-block-unavailable", 15: "long-get-aborted",
    16: "no-long-get-in-progress", 19: "data-block-number-invalid", 250: "other-reason",
}


class AccessError(Exception):
    """Licznik odpowiedział data-access-error (odpowiedź poprawna, odmowa)."""

    def __init__(self, code):
        self.code = code
        super().__init__(f"{DATA_ACCESS_RESULT.get(code, '?')} ({code})")


def sn(base: int, attr: int) -> int:
    return (base + 8 * (attr - 1)) & 0xFFFF


# ---------------------------------------------------------------------------
# Kodowanie / dekodowanie usług READ (SN)
# ---------------------------------------------------------------------------
def _len(buf: bytes, p: int):
    b = buf[p]
    if b < 0x80:
        return b, p + 1
    n = b & 0x7F
    return int.from_bytes(buf[p + 1:p + 1 + n], "big"), p + 1 + n


def cosem_dt(dt: datetime) -> bytes:
    """Format jak zegar tego licznika w logu MAP110: setne 0xFF, odchylenie 0x8000 (nieokreślone), status 00."""
    return (dt.year.to_bytes(2, "big") + bytes([dt.month, dt.day, dt.isoweekday(), dt.hour, dt.minute, dt.second,
                                                0xFF]) + b"\x80\x00\x00")


def range_param(dt_from, dt_to, clock_ln: bytes, clock_class=8, clock_attr=2) -> bytes:
    """Selektor 1: range_descriptor {restricting_object, from, to, selected_values=[] (wszystkie)}."""
    restricting = (b"\x02\x04" + b"\x12" + clock_class.to_bytes(2, "big") + b"\x09\x06" + clock_ln
                   + b"\x0F" + bytes([clock_attr]) + b"\x12\x00\x00")
    return (b"\x02\x04" + restricting + b"\x09\x0C" + cosem_dt(dt_from) + b"\x09\x0C" + cosem_dt(dt_to)
            + b"\x01\x00")


def entry_param(from_entry: int, to_entry: int) -> bytes:
    """Selektor 2: entry_descriptor {from_entry, to_entry, from_selected_value=1, to_selected_value=0 (wszystkie)}."""
    return (b"\x02\x04" + b"\x06" + from_entry.to_bytes(4, "big") + b"\x06" + to_entry.to_bytes(4, "big")
            + b"\x12\x00\x01" + b"\x12\x00\x00")


def parse_results(apdu: bytes) -> list:
    """ReadResponse 0C: [('data', v) | ('error', kod) | ('block', (last, nr, raw)) | ('block-number', nr)]."""
    if apdu[:1] == b"\x0E":
        raise DlmsError(f"confirmedServiceError: {apdu.hex().upper()}")
    if apdu[:1] != b"\x0C":
        raise DlmsError(f"oczekiwano ReadResponse (0C), jest {apdu[:8].hex().upper()}")
    n, p = _len(apdu, 1)
    out = []
    for _ in range(n):
        ch = apdu[p]
        if ch == 0x00:
            v, p = decode(apdu, p + 1)
            out.append(("data", v))
        elif ch == 0x01:
            out.append(("error", apdu[p + 1]))
            p += 2
        elif ch == 0x02:
            last = apdu[p + 1] != 0
            nr = int.from_bytes(apdu[p + 2:p + 4], "big")
            ln, q = _len(apdu, p + 4)
            out.append(("block", (last, nr, bytes(apdu[q:q + ln]))))
            p = q + ln
        elif ch == 0x03:
            out.append(("block-number", int.from_bytes(apdu[p + 1:p + 3], "big")))
            p += 3
        else:
            raise DlmsError(f"ReadResponse: nieznany wariant 0x{ch:02X}")
    return out


class SnReader:
    """READ (SN) na istniejącym kliencie HDLC: zwykły, wielokrotny, parametryzowany, z transferem blokowym."""

    def __init__(self, client, block_ack="received"):
        self.c = client
        self.block_ack = block_ack  # received: potwierdzamy numer odebranego bloku; next: prosimy o następny

    def _xfer(self, req: bytes, label: str) -> list:
        return parse_results(self.c._send_i(req, label))

    def _collect(self, first, label) -> bytes:
        last, nr, raw = first
        buf = bytearray(raw)
        switched = False
        log.info("%s: transfer blokowy, blok %d (%d B)", label, nr, len(raw))
        while not last:
            ask = nr if self.block_ack == "received" else nr + 1
            res = self._xfer(b"\x05\x01\x05" + ask.to_bytes(2, "big"), f"{label} blok {ask}")
            kind, val = res[0]
            if kind == "block" and val[1] == nr + 1:
                last, nr, raw = val
                buf += raw
                log.debug("%s: blok %d (%d B)%s", label, nr, len(raw), " ostatni" if last else "")
                continue
            if kind == "block" and val[1] == nr and not switched:
                # licznik powtórzył blok -> oczekuje numeru następnego
                log.warning("licznik powtórzył blok %d - przełączam potwierdzanie na 'next'", nr)
                self.block_ack, switched = "next", True
                continue
            if kind == "error" and not switched:
                other = "next" if self.block_ack == "received" else "received"
                log.warning("odmowa bloku (%s) - przełączam potwierdzanie na '%s'", AccessError(val), other)
                self.block_ack, switched = other, True
                continue
            raise DlmsError(f"{label}: zaburzona sekwencja bloków po bloku {nr}: {kind} {val if kind != 'block' else val[1]}"
                            f" (spróbuj --block-ack {'next' if self.block_ack == 'received' else 'received'})")
        return bytes(buf)

    @staticmethod
    def _decode_payload(raw: bytes):
        try:
            v, p = decode(raw, 0)
            if p == len(raw):
                return v
        except Exception:  # noqa: BLE001 - druga interpretacja poniżej
            pass
        res = parse_results(b"\x0C" + raw)  # wariant: bloki niosą listę wyników ReadResponse
        kind, val = res[0]
        if kind == "error":
            raise AccessError(val)
        return val

    def read(self, name: int, selector: int | None = None, param: bytes = b"", label: str | None = None):
        label = label or f"READ 0x{name:04X}"
        if selector is None:
            req = b"\x05\x01\x02" + name.to_bytes(2, "big")
        else:
            req = b"\x05\x01\x04" + name.to_bytes(2, "big") + bytes([selector]) + param
        res = self._xfer(req, label)
        if len(res) != 1:
            raise DlmsError(f"{label}: {len(res)} wyników zamiast 1")
        kind, val = res[0]
        if kind == "data":
            return val
        if kind == "error":
            raise AccessError(val)
        if kind == "block":
            return self._decode_payload(self._collect(val, label))
        raise DlmsError(f"{label}: nieoczekiwany wynik {kind}")

    def read_many(self, names: list[int], chunk: int = 15) -> list:
        """Wartości albo AccessError na pozycji odmowy."""
        out = []
        for i in range(0, len(names), chunk):
            part = names[i:i + chunk]
            req = b"\x05" + bytes([len(part)]) + b"".join(b"\x02" + n.to_bytes(2, "big") for n in part)
            label = f"READ {len(part)} nazw"
            res = self._xfer(req, label)
            if len(res) == 1 and res[0][0] == "block" and len(part) > 1:
                res = parse_results(b"\x0C" + self._collect(res[0][1], label))
            if len(res) != len(part):
                raise DlmsError(f"{label}: {len(res)} wyników")
            for kind, val in res:
                if kind == "data":
                    out.append(val)
                elif kind == "error":
                    out.append(AccessError(val))
                elif kind == "block":
                    out.append(self._decode_payload(self._collect(val, label)))
                else:
                    out.append(DlmsError(kind))
        return out


class Session:
    """Połączenie: blokada portu, pauza na odczyt z crona (pełne kwadranse), odtwarzanie po zerwaniu."""

    def __init__(self, a, reader: SnReader):
        self.a = a
        self.r = reader
        self.t = None
        self.lockf = None
        self.assoc = {}

    def _lock(self):
        port = getattr(self.a, "port", None)
        if not port:
            return
        self.lockf = open(f"/tmp/meter_{os.path.basename(port)}.lock", "w")
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(self.lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise DlmsError(f"port {port} zajęty przez inny odczyt dłużej niż {LOCK_WAIT_S} s")
                time.sleep(1)

    def _unlock(self):
        if self.lockf is not None:
            fcntl.flock(self.lockf, fcntl.LOCK_UN)
            self.lockf.close()
            self.lockf = None

    def open(self):
        self._lock()
        self.t = make_transport(self.a)
        c = make_client(self.a, self.t)
        c.logical_name = False  # AARQ SN (kontekst 2.16.756.5.8.1.2) zamiast LN
        # powtórzenia ramek HDLC (--retries) są bezpieczne od 0.2.0 (RR z prośbą o powtórzenie);
        # przy trwałej utracie łącza dalej działa nowe połączenie (MAX_RECONNECTS)
        c.connect_link()
        self.assoc = c.associate()
        self.r.c = c
        return self.assoc

    def close(self):
        c, self.r.c = self.r.c, None
        if c is not None:
            try:
                c.close()
            except Exception:  # noqa: BLE001 - zamykanie po błędzie
                pass
        if self.t is not None:
            try:
                self.t.close()
            except Exception:  # noqa: BLE001
                pass
            self.t = None
        self._unlock()

    def reconnect(self, why: str):
        print(f"  łącze przerwane ({why}) - nowe połączenie")
        log.warning("nowe połączenie po błędzie: %s", why)
        self.close()
        time.sleep(3)
        self.open()

    def guard(self):
        """Przed pełnym kwadransem (czas hosta = czas crona) zwolnij port na odczyt z crona."""
        if self.a.no_cron_guard:
            return
        now = datetime.now()
        into = (now.minute % 15) * 60 + now.second
        left = 900 - into
        if left > GUARD_BEFORE and into >= GUARD_AFTER:
            return
        wait = left + GUARD_AFTER if left <= GUARD_BEFORE else GUARD_AFTER - into
        print(f"  pauza {wait} s na pełny kwadrans (odczyt z crona na tym porcie)")
        self.close()
        time.sleep(wait)
        self.open()


# ---------------------------------------------------------------------------
# Lista obiektów, metadane profilu
# ---------------------------------------------------------------------------
def norm_obis(s: str) -> str:
    parts = [int(x) for x in re.split(r"[-:.]", s.strip()) if x != ""]
    if len(parts) == 5:
        parts.append(255)
    if len(parts) != 6:
        raise argparse.ArgumentTypeError(f"zły OBIS: {s}")
    a, b, c, d, e, f = parts
    return f"{a}-{b}:{c}.{d}.{e}.{f}"


def read_object_list(r: SnReader, vaa: int) -> list[dict]:
    v = r.read(sn(vaa, 2), label="lista obiektów")
    objs = []
    for e in v.value:
        f = e.value  # {base_name long, class_id long-unsigned, version unsigned, logical_name octet-string}
        objs.append({"base": f[0].value & 0xFFFF, "class_id": f[1].value, "version": f[2].value,
                     "obis": obis_str(bytes(f[3].value))})
    return objs


def load_objects(r: SnReader, vaa: int, tag: str, refresh: bool) -> list[dict]:
    path = os.path.join(STATE_DIR, f"sn_objects_{tag}.json")
    if not refresh and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            objs = json.load(f)
        print(f"lista obiektów z {path} ({len(objs)} poz.; --refresh-objects odczyta ją z licznika)")
        return objs
    print("odczyt listy obiektów asocjacji SN ...")
    objs = read_object_list(r, vaa)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(objs, f, indent=1)
    print(f"lista obiektów: {len(objs)} poz. -> {path}")
    return objs


def to_dt(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 12:
        return None
    try:
        dt = cosem_datetime_to_dt(bytes(raw))
    except Exception:  # noqa: BLE001 - nieokreślony/uszkodzony czas = brak czasu
        return None
    return dt.replace(tzinfo=None) if dt else None


def human_period(s):
    if not s:
        return "0 (asynchroniczny/zdarzenia)"
    return f"{s // 60} min" if s % 60 == 0 else f"{s} s"


class Profile:
    def __init__(self, obj):
        self.base = obj["base"]
        self.obis = obj["obis"]
        self.period = self.entries = self.capacity = self.sort_method = None
        self.columns = []
        self.errors = {}
        self.incomplete = None

    @property
    def clock_col(self):
        for i, col in enumerate(self.columns):
            if col["class_id"] == 8 and col["attribute"] == 2:
                return i
        return None

    def header(self):
        out = []
        for col in self.columns:
            name = f"{col['obis']}/{col['attribute']}"
            if col.get("unit") and col["unit"] != "bez jednostki":
                name += f" [{col['unit']}]"
            out.append(name)
        return out


def scaler_attr(cls: int, attr: int):
    """Atrybut scaler_unit dla kolumny (klasa, atrybut) albo None."""
    if cls in (3, 4) and attr == 2:
        return 3
    if cls == 3 and attr == 11:
        return 3  # L+G: wartość średnia z okresu (atrybut producenta) - skaler z atr. 3 to ZAŁOŻENIE ('?')
    if cls == 5 and attr in (2, 3):
        return 4  # Demand register: scaler_unit to atr. 4
    return None


def read_metadata(r: SnReader, obj: dict, by_ln: dict) -> Profile:
    p = Profile(obj)
    names = [sn(p.base, a) for a in (3, 4, 5, 7, 8)]
    vals = r.read_many(names)
    for key, v in zip(("capture_objects", "period", "sort_method", "entries", "capacity"), vals):
        if isinstance(v, Exception):
            p.errors[key] = str(v)
        elif key != "capture_objects":
            setattr(p, key, v.value)
    cap = vals[0]
    if isinstance(cap, Exception):
        return p
    for e in cap.value:
        f = e.value  # {class_id, logical_name, attribute_index, data_index}
        p.columns.append({"class_id": f[0].value, "obis": obis_str(bytes(f[1].value)), "attribute": f[2].value,
                          "data_index": f[3].value, "scaler": None, "unit": None})
    plan = []
    for col in p.columns:
        sa = scaler_attr(col["class_id"], col["attribute"])
        if sa is None:
            continue
        o = by_ln.get(col["obis"])
        if o is None:
            log.warning("%s: kolumna %s nie ma adresu SN na liście obiektów - bez skalera", p.obis, col["obis"])
            continue
        plan.append((col, sn(o["base"], sa)))
    if plan:
        for (col, _), v in zip(plan, r.read_many([n for _, n in plan])):
            if isinstance(v, Exception):
                col["unit"] = f"!skaler: {v}"
                continue
            s, u = parse_scaler_unit(v)
            col["scaler"], col["unit"] = s, UNITS.get(u, f"?{u}") + ("?" if col["attribute"] == 11 else "")
    return p


# ---------------------------------------------------------------------------
# Bufor
# ---------------------------------------------------------------------------
def fmt_cell(col, v):
    if v is None:
        return ""
    if col["class_id"] == 8 and col["attribute"] == 2:
        dt = to_dt(v)
        return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else (v.hex().upper() if isinstance(v, (bytes, bytearray)) else v)
    if isinstance(v, (bytes, bytearray)):
        dt = to_dt(v) if len(v) == 12 else None
        if dt and 1990 <= dt.year <= 2099:
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        return bytes(v).hex().upper()
    if isinstance(v, int) and col.get("obis", "").startswith("0-0:96.240.") and col["attribute"] != 2:
        return f"0x{v:08X}"  # słowo statusu L+G (bity)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)) and col.get("scaler") is not None:
        x = scaled(v, col["scaler"])
        return round(x, max(0, -col["scaler"])) if isinstance(x, float) else x
    if isinstance(v, list):
        return json.dumps([getattr(i, "value", i) for i in v], default=str)
    return v


def decode_rows(p: Profile, arr, prev_ts=None):
    """-> [(czas, odtworzony, [komórki])], ostatni czas. Null w kolumnie zegara = poprzedni + okres."""
    rows, ci = [], p.clock_col
    for e in arr.value:
        raw = [x.value for x in e.value]
        if len(raw) != len(p.columns):
            log.warning("%s: wiersz ma %d pól, kolumn %d", p.obis, len(raw), len(p.columns))
        ts, inferred = None, 0
        if ci is not None and ci < len(raw):
            ts = to_dt(raw[ci])
            if ts is None and prev_ts is not None and p.period:
                ts, inferred = prev_ts + timedelta(seconds=p.period), 1
        cols = p.columns + [{"class_id": 0, "attribute": 0}] * max(0, len(raw) - len(p.columns))
        rows.append((ts, inferred, [fmt_cell(c, v) for c, v in zip(cols, raw)]))
        if ts is not None:
            prev_ts = ts
    return rows, prev_ts


def merge_rows(rows):
    """Usuwa duplikaty czasu (granice porcji, wpisy zdarzeń L+G o tej samej minucie) - zostaje pierwszy."""
    out, seen, dup = [], set(), 0
    for row in rows:
        if row[0] is not None and row[0] in seen:
            dup += 1
            log.info("duplikat czasu %s pominięty: %s", row[0], row[2])
            continue
        if row[0] is not None:
            seen.add(row[0])
        out.append(row)
    return out, dup


def find_gaps(p: Profile, rows):
    times = sorted(ts for ts, _, _ in rows if ts)
    return [(a, b, int((b - a).total_seconds() // p.period) - 1) for a, b in zip(times, times[1:])
            if p.period and (b - a).total_seconds() > p.period]


def floor_period(dt: datetime, period: int) -> datetime:
    midnight = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    sec = int((dt - midnight).total_seconds())
    return midnight + timedelta(seconds=sec - sec % period)


def fetch_range(r: SnReader, p: Profile, clock_ln: bytes, t_from, t_to, chunk_s: int, sess=None):
    """Porcjami po czasie; przy odmowie licznika porcja jest połowiona (do jednego okresu).
    Zerwane łącze: nowe połączenie i ta sama porcja (max MAX_RECONNECTS z rzędu), potem zwraca to, co ma."""
    rows, prev, cur, step, fails = [], None, t_from, chunk_s, 0
    while cur <= t_to:
        # ostatnia porcja kończy się dokładnie na t_to (włącznie) - bez osobnego zapytania o zakres zerowy
        end = t_to if cur + timedelta(seconds=step) >= t_to else cur + timedelta(seconds=step) - timedelta(seconds=1)
        try:
            if sess is not None:
                sess.guard()
            v = r.read(sn(p.base, 2), 1, range_param(cur, end, clock_ln), label=f"bufor {cur:%m-%d %H:%M}")
        except DlmsError as e:
            fails += 1
            if sess is None or fails > MAX_RECONNECTS:
                p.incomplete = f"przerwano od {cur} ({e})"
                print(f"  PRZERWANO: {e} - zapisuję odczytane dotąd wiersze")
                break
            try:
                sess.reconnect(str(e)[:80])
            except (DlmsError, RuntimeError, OSError) as e2:
                p.incomplete = f"przerwano od {cur} (nowe połączenie: {e2})"
                print(f"  PRZERWANO: nie da się połączyć ponownie ({e2})")
                break
            continue
        except AccessError as e:
            # połowienie ma sens tylko przy odmowie "za dużo" (other-reason, temporary, data-block-unavailable)
            if e.code in (250, 2, 14) and step > (p.period or 60):
                per = p.period or 60
                step = max(per, (step // 2) // per * per)  # wielokrotność okresu
                print(f"  odmowa ({e}) dla {cur} .. {end} - zmniejszam porcję do {human_period(step)}")
                continue
            if not rows:
                raise
            p.incomplete = f"odmowa od {cur} ({e})"
            print(f"  odmowa ({e}) dla {cur} .. {end} - zapisuję odczytane dotąd wiersze")
            break
        fails = 0
        chunk, prev = decode_rows(p, v, prev)
        rows += chunk
        print(f"  {cur:%Y-%m-%d %H:%M} .. {end:%Y-%m-%d %H:%M}: {len(chunk)} wierszy")
        cur = end + timedelta(seconds=1)
    return rows


def fetch_entries(r: SnReader, p: Profile, first: int, last: int, chunk: int):
    rows, prev = [], None
    for frm in range(first, last + 1, chunk):
        to = min(last, frm + chunk - 1)
        v = r.read(sn(p.base, 2), 2, entry_param(frm, to), label=f"wpisy {frm}-{to}")
        part, prev = decode_rows(p, v, prev)
        rows += part
        print(f"  wpisy {frm}-{to}: {len(part)} wierszy")
    return rows


def write_csv(p: Profile, rows, tag: str) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    times = [ts for ts, _, _ in rows if ts]
    span = f"{min(times):%Y%m%d%H%M}_{max(times):%Y%m%d%H%M}" if times else datetime.now().strftime("%Y%m%d%H%M%S")
    path = os.path.join(OUT_DIR, f"{tag}_{p.obis.replace(':', '_').replace('-', '_')}_{span}.csv")
    ci = p.clock_col
    hdr = [h for i, h in enumerate(p.header()) if i != ci]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["czas", "czas_odtw"] + hdr)
        for ts, inf, cells in rows:
            w.writerow([ts.strftime("%Y-%m-%d %H:%M:%S") if ts else "", inf]
                       + [c for i, c in enumerate(cells) if i != ci])
    return path


def report_rows(p, rows, tag, last=0):
    rows, dup = merge_rows(rows)
    rows.sort(key=lambda r: (r[0] is None, r[0] or datetime.min))
    if last:
        rows = rows[-last:]
    if dup:
        print(f"  pominięto {dup} duplikatów czasu (szczegóły w logu)")
    inf = sum(1 for _, i, _ in rows if i)
    if inf:
        print(f"  {inf} wierszy z czasem odtworzonym (null w kolumnie zegara)")
    if p.period and len(rows) > 1:
        first, last = rows[0], rows[-1]
        deltas = []
        for i, col in enumerate(p.columns):
            if col["attribute"] == 2 and col.get("unit") in ("Wh", "varh") and col["obis"].split(":")[1][:4] in (
                    "1.8.", "2.8.", "5.8.", "6.8.", "7.8.", "8.8."):
                a_, b_ = first[2][i], last[2][i]
                if isinstance(a_, (int, float)) and isinstance(b_, (int, float)):
                    deltas.append(f"{col['obis'].split(':')[1].rsplit('.', 1)[0]} = {(b_ - a_) / 1000:.3f} k{col['unit']}")
        if deltas:
            print(f"  przyrost {first[0]} .. {last[0]}: " + ", ".join(deltas))
    if p.incomplete:
        print(f"  UWAGA: dane niepełne - {p.incomplete}")
    gaps = find_gaps(p, rows)
    for a_, b_, n in gaps[:20]:
        print(f"  LUKA: {a_} -> {b_} (brak {n} okr.)")
    if not gaps and rows and p.period:
        print("  ciągłość OK")
    print(f"  zapisano {write_csv(p, rows, tag)} ({len(rows)} wierszy)")


def test_access(r, p, clock_ln, meter_now):
    """Ostatnie 2 wpisy: selektor 2 (entry) i selektor 1 (range wg zegara licznika)."""
    out = {}
    if p.entries:
        try:
            rows, _ = decode_rows(p, r.read(sn(p.base, 2), 2, entry_param(max(1, p.entries - 1), p.entries),
                                            label="test entry"))
            out["entry"] = (f"OK, {len(rows)} wierszy", rows)
        except (AccessError, DlmsError) as e:
            out["entry"] = (f"BŁĄD {e}", [])
    else:
        out["entry"] = ("pominięto (brak liczby wpisów)", [])
    if p.period and meter_now and clock_ln:
        t_to = meter_now
        t_from = floor_period(meter_now, p.period) - timedelta(seconds=p.period)
        try:
            rows, _ = decode_rows(p, r.read(sn(p.base, 2), 1, range_param(t_from, t_to, clock_ln), label="test range"))
            out["range"] = (f"OK, {len(rows)} wierszy ({t_from:%H:%M} .. {t_to:%H:%M})", rows)
        except (AccessError, DlmsError) as e:
            out["range"] = (f"BŁĄD {e}", [])
    elif meter_now and clock_ln and p.clock_col is not None:
        t_from = meter_now - timedelta(days=62)
        try:
            rows, _ = decode_rows(p, r.read(sn(p.base, 2), 1, range_param(t_from, meter_now, clock_ln),
                                            label="test range"))
            out["range"] = (f"OK, {len(rows)} wierszy (ostatnie 62 dni)", rows[-2:])
        except (AccessError, DlmsError) as e:
            out["range"] = (f"BŁĄD {e}", [])
    else:
        out["range"] = ("pominięto (brak zegara)", [])
    return out


def parse_dt(s):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError(f"zła data: {s}")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Profile DLMS z liczników L+G adresowanych SN (short name)")
    add_connection_args(ap)
    ap.add_argument("--profile", help="OBIS profilu (np. 1-0:99.1.0.255) albo adres SN (np. 0x6270)")
    ap.add_argument("--all", action="store_true", help="w trybie listy także wewnętrzne profile 0-0:127.x")
    ap.add_argument("--last", type=int, default=0, help="ostatnie N okresów wg zegara licznika")
    ap.add_argument("--from", dest="dt_from", type=parse_dt, help="początek (czas licznika)")
    ap.add_argument("--to", dest="dt_to", type=parse_dt, help="koniec (domyślnie: zegar licznika)")
    ap.add_argument("--day", type=lambda s: datetime.strptime(s, "%Y-%m-%d"),
                    help="jeden dzień RRRR-MM-DD (00:00 .. 00:00 następnego dnia, czas licznika)")
    ap.add_argument("--month", type=lambda s: datetime.strptime(s, "%Y-%m"),
                    help="jeden miesiąc RRRR-MM (1. dzień 00:00 .. 1. dzień następnego 00:00)")
    ap.add_argument("--no-cron-guard", action="store_true",
                    help="nie przerywaj sesji na pełne kwadranse (gdy nic innego nie używa portu)")
    ap.add_argument("--chunk", type=float, default=24, help="godzin na jedno zapytanie (domyślnie 24)")
    ap.add_argument("--by-entry", action="store_true", help="--last przez numery wpisów (selektor 2) zamiast dat")
    ap.add_argument("--full", action="store_true", help="cały bufor bez selekcji")
    ap.add_argument("--no-test", action="store_true", help="bez testu metod dostępu w trybie listy")
    ap.add_argument("--refresh-objects", action="store_true", help="odczytaj listę obiektów z licznika ponownie")
    ap.add_argument("--block-ack", choices=["received", "next"], default="received",
                    help="numer w żądaniu kolejnego bloku SN (przełącza się sam przy niezgodności)")
    a = resolve_args(ap.parse_args())
    path = setup_logging("profile_sn", a.verbose)
    tag = a.lg or (str(a.physical) if a.physical else "addr1")
    print(f"log: {path}\nCel: {describe_target(a)} (adresowanie SN)")
    if a.day or a.month:
        if a.last or a.dt_from or a.dt_to or a.full or (a.day and a.month):
            print("--day/--month nie łączy się z --last/--from/--to/--full ani ze sobą")
            return 2
        if a.day:
            a.dt_from, a.dt_to = a.day, a.day + timedelta(days=1)
        else:
            m = a.month
            a.dt_from, a.dt_to = m, (m.replace(year=m.year + 1, month=1) if m.month == 12 else m.replace(month=m.month + 1))
    fetch = a.last or a.dt_from or a.full
    if fetch and not a.profile:
        print("--last/--from/--full wymaga --profile")
        return 2

    r = SnReader(None, a.block_ack)
    sess = Session(a, r)
    try:
        assoc = sess.open()
        print(f"asocjacja SN OK, conformance: {', '.join(assoc.get('conformance_names', []))}, "
              f"PDU licznika {assoc.get('server_max_pdu')}")
        try:
            vaa = int(str(assoc.get("vaa_name") or ""), 16)
        except ValueError:
            vaa = DEFAULT_VAA

        objs = load_objects(r, vaa, tag, a.refresh_objects)
        by_ln = {o["obis"]: o for o in objs}

        meter_now, clock_ln = None, None
        clk = next((o for o in objs if o["class_id"] == 8), None)
        if clk:
            clock_ln = bytes(int(x) for x in re.split(r"[-:.]", clk["obis"]))
            try:
                meter_now = to_dt(r.read(sn(clk["base"], 2), label="zegar").value)
            except AccessError as e:
                print(f"zegar: odmowa {e}")
        if meter_now:
            drift = (meter_now - datetime.now()).total_seconds()
            print(f"zegar licznika: {meter_now}  (host: {datetime.now():%Y-%m-%d %H:%M:%S}, różnica {drift:+.0f} s)")

        profiles = [o for o in objs if o["class_id"] == 7]
        if a.profile:
            if a.profile.lower().startswith("0x"):
                sel = [o for o in profiles if o["base"] == int(a.profile, 16)]
            else:
                a.profile = norm_obis(a.profile)
                sel = [o for o in profiles if o["obis"] == a.profile]
                if len(sel) > 1:
                    print(f"{a.profile} występuje {len(sel)} razy - podaj adres SN: "
                          + ", ".join(f"0x{o['base']:04X}" for o in sel))
                    return 2
            if not sel:
                print(f"brak profilu {a.profile} na liście obiektów; dostępne: {', '.join(o['obis'] for o in profiles)}")
                return 2
            profiles = sel
        else:
            hidden = [] if a.all else [o for o in profiles if o["obis"].startswith("0-0:127.")]
            profiles = [o for o in profiles if o not in hidden]
            names = [f"{o['obis']} (0x{o['base']:04X})" for o in profiles]
            print(f"profile: {', '.join(names) or 'brak'}"
                  + (f"; pominięto {len(hidden)} wewnętrznych 0-0:127.x (--all)" if hidden else ""))

        for obj in profiles:
            print(f"\n== Profil {obj['obis']} (SN 0x{obj['base']:04X}) ==")
            p = read_metadata(r, obj, by_ln)
            print(f"okres: {human_period(p.period) if p.period is not None else '?'}, wpisów: {p.entries} / "
                  f"pojemność {p.capacity}, sortowanie: {p.sort_method}"
                  + (f", błędy: {p.errors}" if p.errors else ""))
            for i, col in enumerate(p.columns, 1):
                unit = f" [{col['unit']}, skaler {col['scaler']}]" if col.get("unit") else ""
                print(f"  kol.{i:2d}: klasa {col['class_id']:2d} {col['obis']:18s} atr.{col['attribute']}{unit}")
            if not p.columns:
                print("  brak kolumn (odmowa capture_objects) - bufora nie da się zinterpretować")
                continue

            if not fetch:
                if not a.no_test:
                    res = test_access(r, p, clock_ln, meter_now)
                    for key, name in (("entry", "selektor 2 (entry, ostatnie 2)"), ("range", "selektor 1 (range wg zegara)")):
                        msg, rows = res[key]
                        print(f"  dostęp {name}: {msg}")
                        for ts, inf, cells in rows:
                            print(f"      {ts}{' (odtw.)' if inf else ''}  {cells}")
                continue

            if a.full:
                print("  czytam cały bufor (bez selekcji)...")
                rows, _ = decode_rows(p, r.read(sn(p.base, 2), label="bufor cały"))
            elif a.by_entry and a.last:
                print("  UWAGA: w L+G numer wpisu to pozycja w buforze kołowym - wynik zostanie posortowany wg czasu,"
                      " ale po zawinięciu bufora nie musi to być ostatnie N okresów")
                if not p.entries:
                    print("  brak liczby wpisów - --by-entry niemożliwe")
                    continue
                rows = fetch_entries(r, p, max(1, p.entries - a.last + 1), p.entries,
                                     max(1, int(a.chunk * 3600 // (p.period or 3600))))
            elif not (clock_ln and p.clock_col is not None):
                print("  profil bez kolumny zegara - użyj --full")
                continue
            elif not p.period:
                now = meter_now or datetime.now()
                if a.last and not a.dt_from:
                    print(f"  profil bez okresu: czytam cały bufor ({p.entries} wpisów) i zostawiam {a.last} najnowszych")
                    rows, _ = decode_rows(p, r.read(sn(p.base, 2), label="bufor cały"))
                else:
                    t_from, t_to = a.dt_from, a.dt_to or now
                    print(f"  zakres (czas licznika): {t_from} .. {t_to}")
                    rows = fetch_range(r, p, clock_ln, t_from, t_to, int((t_to - t_from).total_seconds()) + 1, sess)
            else:
                now = meter_now or datetime.now()
                t_to = a.dt_to or now
                t_from = a.dt_from or (floor_period(now, p.period) - timedelta(seconds=p.period * (a.last - 1)))
                print(f"  zakres (czas licznika): {t_from} .. {t_to}")
                try:
                    rows = fetch_range(r, p, clock_ln, t_from, t_to, max(p.period, int(a.chunk * 3600)), sess)
                except AccessError as e:
                    if not (a.last and p.entries):
                        print(f"  licznik odrzuca selektor zakresu dat ({e}); dla --last spróbuj --by-entry")
                        continue
                    print(f"  licznik odrzuca selektor zakresu dat ({e}) - przechodzę na numery wpisów")
                    rows = fetch_entries(r, p, max(1, p.entries - a.last + 1), p.entries,
                                         max(1, int(a.chunk * 3600 // p.period)))
            report_rows(p, rows, tag, a.last if (a.last and not p.period) else 0)
        return 0
    except (DlmsError, AccessError, RuntimeError, OSError) as e:
        print(f"\nBŁĄD: {e}\nSzczegóły w {path}")
        return 1
    finally:
        sess.close()


if __name__ == "__main__":
    sys.exit(main() or 0)
