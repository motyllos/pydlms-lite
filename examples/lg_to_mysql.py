#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
lg_to_mysql.py - PRZYKŁAD: cykliczny odczyt licznika Landis+Gyr przez DLMS/COSEM (klient publiczny,
bez kluczy), zapis do MySQL (tabela meter_data, zob. meter_data.sql) i opcjonalnie wysyłka JSON
metodą POST na własny endpoint HTTP.

EXAMPLE: periodic Landis+Gyr readout over DLMS/COSEM (public client, no keys) into a MySQL table
and optionally POST as JSON to your own HTTP endpoint. Adapt to your setup.

Połączenie (--mode):
  auto   (domyślnie) najpierw HDLC bezpośrednio, potem tryb E (otwarcie IEC 62056-21 -> HDLC)
  hdlc   tylko HDLC 9600 8N1
  mode-e tylko tryb E: /?<numer>! na --sign-on-baud (domyślnie 9600), potem HDLC
Adres HDLC: Landis+Gyr = ostatnie 4 cyfry numeru + 1000 (4 bajty), awaryjnie adres 1-bajtowy.
Adresowanie obiektów (--ref):
  auto (domyślnie) LN; gdy licznik odpowie, że oczekuje SN -> ponownie z SN
  ln               kody OBIS (np. e650)
  sn               krótkie nazwy (np. ZMD B40 - potwierdzone logiem MAP110)

Kolumny (kWh / kvarh):
  energy_in <- 1.8.0, energy_out <- 2.8.0, reactive_5..8 <- 5.8.0..8.8.0   (kanał B=1 L+G, awaryjnie B=0)

Przykłady:
  lg_to_mysql.py --meter 12343026 --dry-run          # tylko odczyt, bez bazy
  lg_to_mysql.py --meter 12343026 --ref sn           # odczyt + zapis do bazy (cron)
  lg_to_mysql.py --meter 12343026 --url http://serwer/store.php   # + wysyłka JSON
  lg_to_mysql.py --meter 12343026 --init-db          # utwórz tabelę meter_data, jeśli nie istnieje
  lg_to_mysql.py --meter 12343026 --sn-discover      # SN: mapa adresów z listy obiektów licznika

Konfiguracja bazy w zmiennych środowiskowych: METER_DB_HOST, METER_DB_NAME, METER_DB_USER,
METER_DB_PASSWORD. Adres wysyłki: --url albo METER_SERVER_URL (brak = bez wysyłki).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), ".."))  # repo bez pip install
import argparse
import fcntl
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

from pydlms_lite import apdu as A                                   # noqa: E402
from pydlms_lite.axdr import OCTET_STRING, cosem_datetime_to_dt  # noqa: E402
from pydlms_lite.client import DlmsError, HdlcDlmsClient       # noqa: E402
from pydlms_lite.cosem import UNITS, obis_str, parse_scaler_unit, scaled  # noqa: E402
from pydlms_lite.transport import SerialTransport, open_mode_e  # noqa: E402

SERVER_URL = os.environ.get("METER_SERVER_URL")  # None = bez wysyłki
DB_CONFIG = {
    "host": os.environ.get("METER_DB_HOST", "localhost"),
    "database": os.environ.get("METER_DB_NAME", "meter_data"),
    "user": os.environ.get("METER_DB_USER", "meter_reader"),
    "password": os.environ.get("METER_DB_PASSWORD", ""),
}
STATE_DIR = os.path.join(SCRIPT_DIR, "state")

# kolumna bazy -> (C.D.E, klucz JSON)
COLUMNS = [
    ("energy_in", "1.8.0", "energy_in"),
    ("energy_out", "2.8.0", "energy_out"),
    ("reactive_5", "5.8.0", "reactive_energy_5"),
    ("reactive_6", "6.8.0", "reactive_energy_6"),
    ("reactive_7", "7.8.0", "reactive_energy_7"),
    ("reactive_8", "8.8.0", "reactive_energy_8"),
]
REQUIRED = ("energy_in", "energy_out", "reactive_5", "reactive_8")  # jak w process_meter_data.sh

# Adresy SN (short name) odczytane z logu L+G MAP110 dla jednego licznika ZMD (firmware B40).
# Są zależne od konfiguracji licznika - każdy odczyt weryfikuje kod OBIS pod adresem (atrybut 1).
# --sn-discover nadpisuje je mapą z listy obiektów licznika (state/sn_map_<numer>.json).
SN_MAP_DEFAULT = {"1.8.0": 0x25D8, "2.8.0": 0x1D98, "5.8.0": 0x1E40, "6.8.0": 0x1EF8,
                  "7.8.0": 0x2478, "8.8.0": 0x2528, "15.8.0": 0x1CE0,
                  "clock": 0x2BC0, "serial": 0x5990}

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS meter_data (
  id         INT(11)       NOT NULL AUTO_INCREMENT,
  meter      VARCHAR(20)   NOT NULL,
  energy_in  DECIMAL(12,2) NULL,
  energy_out DECIMAL(12,2) NULL,
  reactive_5 DECIMAL(12,2) NULL,
  reactive_6 DECIMAL(12,2) NULL,
  reactive_7 DECIMAL(12,2) NULL,
  reactive_8 DECIMAL(12,2) NULL,
  timestamp  TIMESTAMP     NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_meter (meter),
  KEY idx_timestamp (timestamp)
)"""

log = logging.getLogger("meter_reader")


def setup_logging(meter: str, debug: bool):
    handlers = [logging.StreamHandler()]
    try:
        handlers.insert(0, logging.FileHandler(f"/var/log/meter_reader_{meter}.log"))
    except OSError as e:
        print(f"uwaga: brak zapisu logu w /var/log: {e}", file=sys.stderr)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s", handlers=handlers)
    logging.getLogger("dlms").setLevel(logging.DEBUG if debug else logging.ERROR)
    logging.getLogger("mysql.connector").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Połączenie i odczyt
# ---------------------------------------------------------------------------
def addresses(meter: str):
    """(rozmiar, logiczny, fizyczny): reguła L+G potwierdzona na e650 (9797/9798), potem adres 1-bajtowy."""
    phys = int(meter[-4:]) + 1000
    return [(4, 1, phys), (1, 1, None)]


def try_connect(a):
    """Zwraca (transport, klient, opis) dla pierwszego działającego sposobu albo rzuca DlmsError."""
    modes = ["hdlc", "mode-e"] if a.mode == "auto" else [a.mode]
    refs = ["ln", "sn"] if a.ref == "auto" else [a.ref]
    errors = []
    for mode in modes:
        for size, logical, phys in addresses(a.meter):
            ref_list = list(refs)
            while ref_list:
                ref = ref_list.pop(0)
                c = None
                try:
                    t = SerialTransport(a.port, 9600, "8N1", rx_timeout=a.timeout, inter_byte_timeout=1.0)
                except OSError as e:
                    raise DlmsError(f"nie można otworzyć {a.port}: {e}")
                desc = f"{mode}, {ref.upper()}, adres {'fiz ' + str(phys) if phys else 'log 1'} ({size}B)"
                try:
                    if mode == "mode-e":
                        info = open_mode_e(t, device_address=a.meter, sign_on_baud=a.sign_on_baud)
                        desc += f", IEC: {info['manufacturer']} {info['ident']}"
                    c = HdlcDlmsClient(t, client_address=16, server_logical=logical, server_physical=phys,
                                       server_address_size=size, retries=0, use_rlrq=False,
                                       logical_name=(ref == "ln"))
                    c.connect_link()
                    c.associate()
                    c.ref = ref
                    return t, c, desc
                except (DlmsError, RuntimeError, OSError) as e:
                    errors.append(f"{desc}: {e}")
                    # łącze zestawione, asocjacja odrzucona -> DISC; inaczej licznik zostaje w trybie HDLC
                    # i ignoruje kolejne otwarcie IEC (/?..!) aż do swojego limitu bezczynności
                    if c is not None and c.link_up:
                        c.disconnect_link()
                    t.close()
                    time.sleep(1.5)
                    if "SNRM" in str(e) or "identyfikacji" in str(e):
                        break  # licznik nie odpowiada na tym adresie/trybie - inna adresacja obiektów nic nie da
                    if ref == "ln" and "SN (short name)" in str(e) and "sn" not in ref_list:
                        ref_list.append("sn")
            if mode == "mode-e" and errors and "identyfikacji" in errors[-1]:
                break
    raise DlmsError("żaden sposób połączenia nie zadziałał:\n  " + "\n  ".join(errors))


def load_sn_map(meter: str) -> dict:
    path = os.path.join(STATE_DIR, f"sn_map_{meter}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            m = {k: int(v, 16) if isinstance(v, str) else v for k, v in json.load(f).items()}
        log.info("Mapa SN z %s", path)
        return {**SN_MAP_DEFAULT, **m}
    return dict(SN_MAP_DEFAULT)


def read_values_sn(c, sn_map: dict) -> dict:
    """Jedno-dwa żądania READ: dla każdej kolumny (LN, wartość, scaler_unit) + zegar + numer."""
    names, plan = [], []
    for col, cde, _ in COLUMNS:
        base = sn_map.get(cde)
        if base is None:
            continue
        plan.append((col, cde, len(names)))
        names += [A.sn_attr(base, 1), A.sn_attr(base, 2), A.sn_attr(base, 3)]
    extra = {}
    for key in ("clock", "serial"):
        if key in sn_map:
            extra[key] = len(names)
            names.append(A.sn_attr(sn_map[key], 2))
    res = c.read_sn(names)
    out = {}
    for col, cde, i in plan:
        (k1, ln), (k2, val), (k3, su) = res[i:i + 3]
        if k1 != "data" or not isinstance(ln.value, bytes) or len(ln.value) != 6:
            log.error("%s: brak nazwy logicznej pod 0x%04X (%s)", cde, sn_map[cde], ln)
            out[col] = None
            continue
        ob = obis_str(ln.value)
        c_, d_, e_ = (int(x) for x in cde.split("."))
        if ln.value[0] != 1 or tuple(ln.value[2:5]) != (c_, d_, e_):
            log.error("%s: pod 0x%04X jest %s - mapa SN nie pasuje do licznika (uruchom --sn-discover)",
                      cde, sn_map[cde], ob)
            out[col] = None
            continue
        if k2 != "data" or k3 != "data":
            log.error("%s (%s): odmowa odczytu %s", cde, ob, A.DATA_ACCESS_RESULT.get(val if k2 != "data" else su))
            out[col] = None
            continue
        s, u = parse_scaler_unit(su)
        v = scaled(val.value, s)
        unit = UNITS.get(u, "?")
        out[col] = round(v / 1000, 4) if unit in ("Wh", "varh") else v
        log.debug("%s = %s (%s, skaler %d, %s)", ob, val.value, unit, s, out[col])
    if "clock" in extra:
        k, v = res[extra["clock"]]
        if k == "data" and v.tag == OCTET_STRING and len(v.value) == 12:
            dt = cosem_datetime_to_dt(v.value)
            out["meter_time"] = dt.replace(tzinfo=None) if dt else None
    if "serial" in extra:
        k, v = res[extra["serial"]]
        if k == "data":
            out["serial"] = v.value.decode(errors="replace") if isinstance(v.value, bytes) else str(v.value)
    return out


def sn_discover(c, meter: str) -> bool:
    """Lista obiektów asocjacji SN (atrybut 2 obiektu o adresie VAA z AARE) -> state/sn_map_<numer>.json."""
    vaa = int(c.assoc.get("vaa_name", "0xFA00"), 16)
    log.info("Odczyt listy obiektów SN spod 0x%04X ...", A.sn_attr(vaa, 2))
    (k, v), = c.read_sn([A.sn_attr(vaa, 2)])
    if k != "data":
        log.error("Licznik odmówił listy obiektów: %s", A.DATA_ACCESS_RESULT.get(v, v))
        return False
    m = {}
    for e in v.value:
        f = e.value  # structure {base_name long, class_id, version, logical_name}
        base, cls, ob = f[0].value & 0xFFFF, f[1].value, f[3].value
        if cls in (3, 4) and ob[0] == 1 and ob[3] == 8 and ob[4] == 0:
            m.setdefault(f"{ob[2]}.8.0", f"0x{base:04X}")
        if cls == 8:
            m.setdefault("clock", f"0x{base:04X}")
        if cls == 1 and tuple(ob[:5]) == (0, 0, 96, 1, 0):
            m.setdefault("serial", f"0x{base:04X}")
    os.makedirs(STATE_DIR, exist_ok=True)
    path = os.path.join(STATE_DIR, f"sn_map_{meter}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1)
    log.info("Lista obiektów: %d pozycji; zapisano mapę %s: %s", len(v.value), path, m)
    return True


def read_values(c, b_order=(1, 0)) -> dict:
    out = {}
    b_found = None
    for col, cde, _ in COLUMNS:
        for b in ([b_found] if b_found is not None else b_order):
            obis = f"1-{b}:{cde}.255"
            try:
                s, u = parse_scaler_unit(c.get(3, obis, 3))
                val = scaled(c.get(3, obis, 2).value, s)
                unit = UNITS.get(u, "?")
                out[col] = round(val / 1000, 4) if unit in ("Wh", "varh") else val
                if unit not in ("Wh", "varh"):
                    log.warning("%s: jednostka %s - zapis bez przeliczenia", obis, unit)
                b_found = b
                break
            except DlmsError as e:
                log.debug("%s: %s", obis, e)
        else:
            out[col] = None
            log.warning("%s: brak w liczniku (próbowano kanałów B=%s)", cde, b_order)
    return out


def read_meter(a) -> dict | None:
    t = c = None
    try:
        t, c, desc = try_connect(a)  # OSError z otwarcia portu też trafia do DlmsError
        log.info("Połączenie: %s", desc)
        data = {"meter": a.meter}
        if c.ref == "sn":
            if a.sn_discover and not sn_discover(c, a.meter):
                return None
            vals = read_values_sn(c, load_sn_map(a.meter))
            sn = vals.pop("serial", None)
            if sn and sn.strip() != a.meter:
                log.warning("Numer seryjny z licznika (%s) różni się od --meter (%s)", sn, a.meter)
            data.update(vals)
            data.setdefault("meter_time", None)
            return data
        try:
            dt = cosem_datetime_to_dt(c.get(8, "0-0:1.0.0.255", 2).value)
            data["meter_time"] = dt.replace(tzinfo=None) if dt else None
        except DlmsError:
            data["meter_time"] = None
        try:
            sn = c.get(1, "0-0:96.1.0.255", 2).value
            sn = sn.decode(errors="replace") if isinstance(sn, bytes) else str(sn)
            if sn.strip() != a.meter:
                log.warning("Numer seryjny z licznika (%s) różni się od --meter (%s)", sn, a.meter)
        except DlmsError:
            pass
        data.update(read_values(c))
        return data
    except DlmsError as e:
        log.error("Odczyt nieudany: %s", e)
        return None
    finally:
        if c is not None and c.link_up:
            c.disconnect_link()
        if t is not None:
            t.close()


# ---------------------------------------------------------------------------
# Wyjścia: plik, baza, serwer
# ---------------------------------------------------------------------------
def write_readout(data: dict, path: str):
    lines = [f"/LGZ {data['meter']}  DLMS/COSEM  {datetime.now():%Y-%m-%d %H:%M:%S}"]
    if data.get("meter_time"):
        lines += [f"0.9.1({data['meter_time']:%H:%M:%S})", f"0.9.2({data['meter_time']:%y-%m-%d})"]
    for col, cde, _ in COLUMNS:
        v = data.get(col)
        unit = "kWh" if cde[0] in "12" else "kvarh"
        lines.append(f"{cde}({v:.4f}*{unit})" if v is not None else f"{cde}(ERROR)")
    lines.append("!")
    try:
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:
        log.warning("Nie można zapisać %s: %s", path, e)


def db_connect():
    import mysql.connector
    return mysql.connector.connect(**DB_CONFIG)


def init_db() -> bool:
    try:
        conn = db_connect()
        cur = conn.cursor()
        cur.execute(CREATE_TABLE)
        conn.commit()
        cur.close()
        conn.close()
        log.info("Tabela meter_data gotowa (CREATE TABLE IF NOT EXISTS)")
        return True
    except Exception as e:
        log.error("Nie udało się utworzyć tabeli: %s", e)
        return False


def insert_to_database(data: dict) -> bool:
    conn = None
    try:
        conn = db_connect()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO meter_data (meter, energy_in, energy_out, reactive_5, reactive_6, reactive_7, reactive_8, "
            "timestamp) VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())",
            tuple(data.get(k) for k in ("meter", "energy_in", "energy_out", "reactive_5",
                                        "reactive_6", "reactive_7", "reactive_8")))
        conn.commit()
        log.info("Zapisano do bazy, ID: %s", cur.lastrowid)
        cur.close()
        return True
    except Exception as e:
        log.error("Błąd bazy danych: %s", e)
        return False
    finally:
        if conn is not None and conn.is_connected():
            conn.close()


def send_to_server(data: dict, url: str) -> bool:
    """JSON jak w process_meter_data.sh: wartości jako tekst z 4 miejscami po przecinku."""
    payload = {"meter_number": data["meter"]}
    for col, _, key in COLUMNS:
        v = data.get(col)
        payload[key] = f"{v:.4f}" if v is not None else ""
    body = json.dumps(payload, indent=4).encode()
    log.info("JSON: %s", json.dumps(payload))
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = r.read().decode(errors="replace").strip()
            # PHP zwraca 200 także przy błędzie krytycznym - sprawdzamy treść
            low = resp.lower()
            if any(w in low for w in ("fatal error", "warning", "error", "exception")):
                log.error("Serwer zwrócił błąd (HTTP %s): %s", r.status, " ".join(resp.split())[:500])
                return False
            log.info("Odpowiedź serwera (%s): %s", r.status, resp[:500])
            return 200 <= r.status < 300
    except (urllib.error.URLError, OSError) as e:
        log.error("Wysyłka na %s nieudana: %s", url, e)
        return False


# ---------------------------------------------------------------------------
def main():
    p = argparse.ArgumentParser(description="Odczyt Landis+Gyr przez DLMS/COSEM -> MySQL + serwer")
    p.add_argument("--port", default="/dev/ttyACM0")
    p.add_argument("--meter", required=True, help="numer seryjny licznika")
    p.add_argument("--mode", choices=["auto", "hdlc", "mode-e"], default="auto")
    p.add_argument("--ref", choices=["auto", "ln", "sn"], default="auto",
                   help="adresowanie obiektów: LN (OBIS) albo SN (krótkie nazwy, starsze L+G)")
    p.add_argument("--sn-discover", action="store_true",
                   help="SN: odczytaj listę obiektów licznika i zapisz mapę adresów (state/sn_map_<numer>.json)")
    p.add_argument("--sign-on-baud", type=int, default=9600, help="prędkość otwarcia IEC w trybie E (norma: 300)")
    p.add_argument("--timeout", type=float, default=5.0)
    p.add_argument("--url", default=SERVER_URL, help="endpoint HTTP dla JSON (domyślnie METER_SERVER_URL)")
    p.add_argument("--readout-file", default=None, help="zapisz odczyt w formacie zbliżonym do IEC do tego pliku")
    p.add_argument("--no-db", action="store_true", help="bez zapisu do bazy")
    p.add_argument("--no-send", action="store_true", help="bez wysyłki JSON mimo podanego --url")
    p.add_argument("--dry-run", action="store_true", help="tylko odczyt, bez bazy i bez wysyłki")
    p.add_argument("--init-db", action="store_true", help="utwórz tabelę meter_data i zakończ")
    p.add_argument("--debug", action="store_true", help="ramki HEX w logu")
    a = p.parse_args()
    setup_logging(a.meter, a.debug)
    if a.init_db:
        sys.exit(0 if init_db() else 1)

    log.info("=" * 60)
    log.info("Start odczytu %s z %s", a.meter, a.port)
    os.makedirs(STATE_DIR, exist_ok=True)
    lock = open(os.path.join(STATE_DIR, f"lock_{a.meter}"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.error("Poprzedni odczyt licznika %s jeszcze trwa - pomijam", a.meter)
        sys.exit(2)

    data = read_meter(a)
    if not data:
        sys.exit(1)
    log.info("Odczyt: %s", data)
    if a.readout_file:
        write_readout(data, a.readout_file)
    missing = [k for k in REQUIRED if data.get(k) is None]
    if missing:
        log.error("Brak wymaganych wartości: %s - nic nie zapisuję", missing)
        sys.exit(1)
    if a.dry_run:
        log.info("--dry-run: pomijam bazę i wysyłkę")
        sys.exit(0)
    ok_db = True if a.no_db else insert_to_database(data)
    ok_send = True if (a.no_send or not a.url) else send_to_server(data, a.url)
    sys.exit(0 if ok_db and ok_send else 1)


if __name__ == "__main__":
    main()
