# pydlms-lite

> [!IMPORTANT]
> **🤖 AI-generated code / Kod wygenerowany z użyciem AI.**
> The source code was generated with AI (Anthropic Claude) and tested on real
> meters by a human maintainer. It has not been audited. See
> [AI_DISCLOSURE.md](AI_DISCLOSURE.md).
> Kod źródłowy wygenerowano z użyciem AI (Anthropic Claude) i przetestowano
> na prawdziwych licznikach. Nie był audytowany. Zob.
> [AI_DISCLOSURE.md](AI_DISCLOSURE.md).

[English](#english) · [Polski](#polski)

---

## English

A small pure-Python DLMS/COSEM (IEC 62056) client for reading electricity
meters on Linux, over a serial port (optical probe, RS485) or TCP
(RS485-to-Ethernet converters). Dependencies are minimal: `pyserial`, plus
`cryptography` only for meters that need keys.

> Runtime messages, logs and code comments are in **Polish**. The library API
> (function and class names) is in English.

### Features

- HDLC framing (segmentation, 1/2/4-byte addressing), A-XDR encoding,
  AARQ/AARE, GET with block transfer, READ for Short Name meters
- Logical Name (LN) and Short Name (SN) referencing
- Security: public client (no keys), LLS (password), HLS-GMAC with
  authenticated encryption (Security Suite 0, AES-128-GCM); keys loaded from
  an XML file
- Register, clock, billing-period and load-profile reading (class 7, range and
  entry selectors)
- IEC 62056-21 mode E opening (optical port)
- Meter simulator and offline tests, no hardware needed

### Repository layout

```
pydlms_lite/        library
  hdlc.py           HDLC frames, addresses, CRC
  axdr.py           A-XDR data, COSEM date-time
  apdu.py           AARQ/AARE, GET, READ (SN), ACTION, RLRQ
  transport.py      serial / socket:// / rfc2217://, IEC 62056-21 mode E
  client.py         session: link, association, GET with blocks
  cosem.py          COSEM model: classes, units, object list, profile selectors
  security.py       Suite 0, HLS-GMAC, invocation counter
  keys.py           XML key file loader
  cli.py            shared command-line options
scripts/            command-line tools
  identify.py         connect and identify a meter, scan HDLC addresses
  list_objects.py     object list and all readable registers
  read_energy.py      current energy registers (A+, A-, QI, QIV, ...), with or without keys
  read_billing.py     registers at the close of a billing period (*VZ)
  read_profile.py     load profiles, LN meters
  read_profile_sn.py  load profiles, SN meters (older Landis+Gyr ZMD)
  inspect_security.py associations and security setup (public client only)
examples/
  lg_to_mysql.py      periodic Landis+Gyr readout into MySQL (cron example)
  meter_data.sql      table for the example
  keys.example.xml    key file format (fake values)
tools/meter_sim.py  meter simulator on a virtual serial port or TCP
tests/test_offline.py
```

### Installation

```bash
git clone https://github.com/motyllos/pydlms-lite.git
cd pydlms-lite
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # or: pip install -e ".[security]"
python3 tests/test_offline.py            # or: pytest
```

The scripts also run straight from the repository without `pip install`.

### Quick start

```bash
# Identify a meter on an optical probe / RS485 adapter
python3 scripts/identify.py --port /dev/ttyUSB0
# Landis+Gyr behind an RS485-TCP converter (HDLC address from the serial number)
python3 scripts/identify.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
# Find the HDLC address (SNRM only, no association)
python3 scripts/identify.py --tcp 192.168.1.50:4001 --scan 12345678

# Current energy registers
python3 scripts/read_energy.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
# ...with keys (HLS-GMAC + encryption, client 2 = "read" association)
python3 scripts/read_energy.py --tcp 192.168.1.51:4001 --keys keys/meter_keys.xml --meter 87654321

# Last 96 profile periods to CSV
python3 scripts/read_profile.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq \
    --profile 1-0:99.1.0.255 --last 96
# One month from an SN meter
python3 scripts/read_profile_sn.py --port /dev/ttyACM0 --lg 12343026 --no-rlrq \
    --profile 1-0:99.1.0.255 --month 2026-11
```

Each run writes a full frame log to `logs/`. Add `-v` to see frames on screen.

### Trying it without a meter

```bash
python3 tools/meter_sim.py --e650 --physical 6678 --addr-size 4   # prints e.g. /dev/pts/5
python3 scripts/read_energy.py --port /dev/pts/5 --lg 12345678 --no-rlrq
```

`--secure` simulates a meter with keys and writes `sim_keys.xml`; `--sn`
simulates a Short Name meter; `--tcp PORT` listens on TCP instead of a pty.
The simulator uses the same modules as the client, so it catches session logic
errors but does not prove compatibility with a real meter.

### Tested meters

| Meter | Referencing | Security | Link |
|---|---|---|---|
| Landis+Gyr E650 / E550 | LN | public client 16 | TCP (RS485 converter), optical USB |
| Landis+Gyr ZMD (older series, fw B40) | SN | public client 16 | optical USB |
| Apator (with key file) | LN | HLS-GMAC + encryption, client 2 | TCP (RS485 converter) |

Other meters may work but have not been tested. Reports are welcome.

### Known meter quirks

- Landis+Gyr: HDLC server address = last 4 digits of the serial number +
  1000 (4-byte addressing, option `--lg`); the meter does not answer RLRQ
  (use `--no-rlrq`).
- Landis+Gyr: profile entry numbers are ring-buffer positions, so select
  profile data by date range, not by entry.
- Landis+Gyr public client: billing profiles may be refused
  (`read-write-denied`); reading the full object list may hang the meter.
- Older ZMD meters accept only SN referencing (legacy conformance block).
- HLS-GMAC: the f(StoC) proof must use the invocation counter of the frame
  that carries it. The client invocation counter is stored in `state/`. Do not
  delete it, or the meter will reject frames.
- Client system title: default `PYDLMS01`. If your meter expects a specific
  one, set `--system-title` or the `DLMS_SYSTEM_TITLE` variable.

### Security notes

Never commit key files (`keys/`, `*.xml`) or the `state/` directory; both are
listed in `.gitignore`. Meter keys allow reading, and sometimes writing, a
real billing device. A data-collection host needs only the keys of the
`read` association.

### License

MIT, see [LICENSE](LICENSE).

---

## Polski

Niewielki klient DLMS/COSEM (IEC 62056) w czystym Pythonie do odczytu
liczników energii elektrycznej pod Linuxem: przez port szeregowy (głowica
optyczna, RS485) lub TCP (konwertery RS485–Ethernet). Zależności są
minimalne: `pyserial`, a `cryptography` tylko dla liczników z kluczami.

> Komunikaty, logi i komentarze w kodzie są **po polsku**. API biblioteki
> (nazwy funkcji i klas) jest po angielsku.

### Funkcje

- Ramki HDLC (segmentacja, adresy 1/2/4-bajtowe), kodowanie A-XDR,
  AARQ/AARE, GET z transferem blokowym, READ dla liczników Short Name
- Adresowanie Logical Name (LN) i Short Name (SN)
- Bezpieczeństwo: klient publiczny (bez kluczy), LLS (hasło), HLS-GMAC z
  szyfrowaniem (Security Suite 0, AES-128-GCM); klucze z pliku XML
- Odczyt rejestrów, zegara, stanów z zamknięcia okresu rozliczeniowego i
  profili obciążenia (klasa 7, selektory zakresu dat i numerów wpisów)
- Otwarcie IEC 62056-21 w trybie E (port optyczny)
- Symulator licznika i testy offline, bez potrzeby sprzętu

### Struktura repozytorium

```
pydlms_lite/        biblioteka
  hdlc.py           ramki HDLC, adresy, CRC
  axdr.py           dane A-XDR, data-czas COSEM
  apdu.py           AARQ/AARE, GET, READ (SN), ACTION, RLRQ
  transport.py      port szeregowy / socket:// / rfc2217://, IEC 62056-21 tryb E
  client.py         sesja: łącze, asocjacja, GET z blokami
  cosem.py          model COSEM: klasy, jednostki, lista obiektów, selektory profili
  security.py       Suite 0, HLS-GMAC, licznik ramek
  keys.py           wczytywanie pliku kluczy XML
  cli.py            wspólne opcje wiersza poleceń
scripts/            narzędzia wiersza poleceń
  identify.py         połączenie i identyfikacja licznika, skanowanie adresów HDLC
  list_objects.py     lista obiektów i wszystkie dostępne rejestry
  read_energy.py      bieżące liczydła energii (A+, A-, QI, QIV, ...), z kluczami lub bez
  read_billing.py     stany z zamknięcia okresu rozliczeniowego (*VZ)
  read_profile.py     profile obciążenia, liczniki LN
  read_profile_sn.py  profile obciążenia, liczniki SN (starsze Landis+Gyr ZMD)
  inspect_security.py asocjacje i ustawienia zabezpieczeń (tylko klient publiczny)
examples/
  lg_to_mysql.py      cykliczny odczyt Landis+Gyr do MySQL (przykład dla crona)
  meter_data.sql      tabela dla przykładu
  keys.example.xml    format pliku kluczy (fałszywe wartości)
tools/meter_sim.py  symulator licznika na wirtualnym porcie lub TCP
tests/test_offline.py
```

### Instalacja

```bash
git clone https://github.com/motyllos/pydlms-lite.git
cd pydlms-lite
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # albo: pip install -e ".[security]"
python3 tests/test_offline.py            # albo: pytest
```

Skrypty działają też wprost z katalogu repozytorium, bez `pip install`.

### Szybki start

```bash
# Identyfikacja licznika na głowicy optycznej / adapterze RS485
python3 scripts/identify.py --port /dev/ttyUSB0
# Landis+Gyr za konwerterem RS485-TCP (adres HDLC z numeru seryjnego)
python3 scripts/identify.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
# Szukanie adresu HDLC (tylko SNRM, bez asocjacji)
python3 scripts/identify.py --tcp 192.168.1.50:4001 --scan 12345678

# Bieżące liczydła energii
python3 scripts/read_energy.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq
# ...z kluczami (HLS-GMAC + szyfrowanie, klient 2 = asocjacja "read")
python3 scripts/read_energy.py --tcp 192.168.1.51:4001 --keys keys/meter_keys.xml --meter 87654321

# Ostatnie 96 okresów profilu do CSV
python3 scripts/read_profile.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq \
    --profile 1-0:99.1.0.255 --last 96
# Jeden miesiąc z licznika SN
python3 scripts/read_profile_sn.py --port /dev/ttyACM0 --lg 12343026 --no-rlrq \
    --profile 1-0:99.1.0.255 --month 2026-11
```

Każde uruchomienie zapisuje pełny log ramek w `logs/`. Opcja `-v` pokazuje
ramki na ekranie.

### Próba bez licznika

```bash
python3 tools/meter_sim.py --e650 --physical 6678 --addr-size 4   # wypisze np. /dev/pts/5
python3 scripts/read_energy.py --port /dev/pts/5 --lg 12345678 --no-rlrq
```

`--secure` symuluje licznik z kluczami i zapisuje `sim_keys.xml`; `--sn`
symuluje licznik Short Name; `--tcp PORT` nasłuchuje na TCP zamiast pty.
Symulator używa tych samych modułów co klient, więc wykrywa błędy logiki
sesji, ale nie potwierdza zgodności z prawdziwym licznikiem.

### Przetestowane liczniki

| Licznik | Adresowanie | Zabezpieczenie | Łącze |
|---|---|---|---|
| Landis+Gyr E650 / E550 | LN | klient publiczny 16 | TCP (konwerter RS485), USB optyczne |
| Landis+Gyr ZMD (starsza seria, fw B40) | SN | klient publiczny 16 | USB optyczne |
| Apator (z plikiem kluczy) | LN | HLS-GMAC + szyfrowanie, klient 2 | TCP (konwerter RS485) |

Inne liczniki mogą działać, ale nie były testowane. Zgłoszenia są mile
widziane.

### Znane osobliwości liczników

- Landis+Gyr: adres serwera HDLC = 4 ostatnie cyfry numeru seryjnego +
  1000 (adresowanie 4-bajtowe, opcja `--lg`); licznik nie odpowiada na RLRQ
  (użyj `--no-rlrq`).
- Landis+Gyr: numery wpisów profilu to pozycje w buforze cyklicznym, więc
  dane profilu wybieraj zakresem dat, a nie numerem wpisu.
- Landis+Gyr, klient publiczny: profile rozliczeniowe mogą być odrzucane
  (`read-write-denied`); odczyt pełnej listy obiektów może zawiesić licznik.
- Starsze liczniki ZMD przyjmują tylko adresowanie SN (stary blok
  conformance).
- HLS-GMAC: dowód f(StoC) musi używać licznika wywołań ramki, w której jest
  przesyłany. Licznik wywołań klienta jest zapisywany w `state/`. Nie usuwaj
  go, bo licznik zacznie odrzucać ramki.
- System title klienta: domyślnie `PYDLMS01`. Jeśli licznik oczekuje
  konkretnego, ustaw `--system-title` albo zmienną `DLMS_SYSTEM_TITLE`.

### Bezpieczeństwo

Nigdy nie commituj plików kluczy (`keys/`, `*.xml`) ani katalogu `state/`;
oba są w `.gitignore`. Klucze licznika pozwalają odczytywać, a czasem
zapisywać, dane rzeczywistego urządzenia rozliczeniowego. Host zbierający
dane potrzebuje wyłącznie kluczy asocjacji `read`.

### Licencja

MIT, zob. [LICENSE](LICENSE).
