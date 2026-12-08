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
(RS485-to-Ethernet converter). It reads meters without keys (public client)
and with keys (HLS-GMAC + AES-GCM encryption).

Runtime messages, logs and code comments are in Polish.

### Installation

You need Linux, Python 3.10 or newer and git.

**1. Download**

```bash
git clone https://github.com/motyllos/pydlms-lite.git
cd pydlms-lite
```

**2. Create a virtual environment and install dependencies**

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

On Debian/Ubuntu, if `venv` is missing: `sudo apt install python3-venv`.

**3. Check the installation** (no meter needed)

```bash
python3 tests/test_offline.py
```

The last line should read `Wszystkie testy przeszły: 57` (all tests passed).

**4. Serial port access** (only for USB/RS485 adapters, not for TCP)

```bash
sudo usermod -aG dialout $USER     # then log out and back in
```

**Every new terminal session:** go to the `pydlms-lite` directory and run
`. .venv/bin/activate` before using the scripts.

**Update:** `git pull` in the `pydlms-lite` directory.

### First readout

```bash
# Meter on an optical probe / USB-RS485 adapter
python3 scripts/identify.py --port /dev/ttyUSB0

# Landis+Gyr behind an RS485-TCP converter
python3 scripts/identify.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq

# Current energy registers (A+, A-, QI, QIV)
python3 scripts/read_energy.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq

# Meter with keys (put the key file in keys/, it is ignored by git)
python3 scripts/read_energy.py --tcp 192.168.1.51:4001 --keys keys/meter_keys.xml --meter 87654321
```

`--lg` computes the HDLC address of a Landis+Gyr meter from its serial number.
For other meters, find the address with `scripts/identify.py --scan`.
Every run writes a full frame log to `logs/`; add `-v` to see frames on screen.
Each script lists its options with `--help`.

### Scripts

| Script | What it does |
|---|---|
| `scripts/identify.py` | connect, identify the meter, scan HDLC addresses |
| `scripts/read_energy.py` | current energy registers, with or without keys |
| `scripts/read_billing.py` | registers at the close of a billing period |
| `scripts/read_profile.py` | load profile to CSV (LN meters) |
| `scripts/read_profile_sn.py` | load profile to CSV (older SN meters, e.g. L+G ZMD) |
| `scripts/list_objects.py` | object list and all readable registers |
| `scripts/inspect_security.py` | associations and security settings (public client) |
| `examples/lg_to_mysql.py` | example: periodic readout into MySQL |
| `tools/meter_sim.py` | meter simulator for testing without hardware |

The library itself is in `pydlms_lite/`.

### Tested meters

| Meter | Referencing | Security |
|---|---|---|
| Landis+Gyr E650 / E550 | LN | public client |
| Landis+Gyr ZMD (fw B40) | SN | public client |
| Apator (with key file) | LN | HLS-GMAC + encryption, client 2 |

Known quirks: Landis+Gyr does not answer RLRQ (use `--no-rlrq`) and its profile
entry numbers are ring-buffer positions (select by date). With keys, the client
invocation counter is kept in `state/`: do not delete it. If the meter expects a
specific client system title, set `--system-title` or `DLMS_SYSTEM_TITLE`
(default `PYDLMS01`).

### Several meters on one RS485 line, noisy line

Use the full 4-byte address with the physical part (`--physical`, `--lg`):
with the logical address alone (1 byte) every meter on the line answers and the
frames collide. `scripts/identify.py --scan <serial>` tries the usual address
rules; `--scan --range 1 16383 --pause 0` checks every physical address (about
two hours). A scan hit counts only when the reply comes from the address that
was asked.

If frames get lost or corrupted (log: `błąd sumy kontrolnej`, `brak odpowiedzi`,
`cisza ... w środku ramki`), add `--retries 3 --max-info 32`. The client then asks
the meter to repeat a lost reply, resends a request the meter did not hear, and
gets short frames from the meter, so a damaged frame costs one short repeat.
`get()` opens a new session after a lasting link loss. This only works around the
line: check termination (120 Ω), A/B bias, the common ground, and the
converter's serial format (8N1, same speed as the meter).

SN meters (e.g. Landis+Gyr ZMD B40) are detected from the association reply;
`read_energy.py` and `identify.py` switch to SN on their own and keep the object
list in `scripts/state/sn_objects_<serial>.json`, shared with
`read_profile_sn.py`.

### Security

Never commit key files or the `state/` directory; `keys/`, `*.xml` and
`state/` are in `.gitignore`. A data-collection host needs only the keys of
the `read` association.

### License

MIT, see [LICENSE](LICENSE).

---

## Polski

Niewielki klient DLMS/COSEM (IEC 62056) w czystym Pythonie do odczytu
liczników energii elektrycznej pod Linuxem: przez port szeregowy (głowica
optyczna, RS485) lub TCP (konwerter RS485–Ethernet). Odczytuje liczniki bez
kluczy (klient publiczny) i z kluczami (HLS-GMAC + szyfrowanie AES-GCM).

### Instalacja

Potrzebujesz Linuxa, Pythona 3.10 lub nowszego i gita.

**1. Pobranie**

```bash
git clone https://github.com/motyllos/pydlms-lite.git
cd pydlms-lite
```

**2. Środowisko wirtualne i zależności**

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Na Debianie/Ubuntu, jeśli brakuje `venv`: `sudo apt install python3-venv`.

**3. Sprawdzenie instalacji** (bez licznika)

```bash
python3 tests/test_offline.py
```

Ostatnia linia powinna brzmieć `Wszystkie testy przeszły: 57`.

**4. Dostęp do portu szeregowego** (tylko dla adapterów USB/RS485, nie dla TCP)

```bash
sudo usermod -aG dialout $USER     # potem wyloguj się i zaloguj ponownie
```

**W każdej nowej sesji terminala:** przejdź do katalogu `pydlms-lite` i uruchom
`. .venv/bin/activate`, zanim użyjesz skryptów.

**Aktualizacja:** `git pull` w katalogu `pydlms-lite`.

### Pierwszy odczyt

```bash
# Licznik na głowicy optycznej / adapterze USB-RS485
python3 scripts/identify.py --port /dev/ttyUSB0

# Landis+Gyr za konwerterem RS485-TCP
python3 scripts/identify.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq

# Bieżące liczydła energii (A+, A-, QI, QIV)
python3 scripts/read_energy.py --tcp 192.168.1.50:4001 --lg 12345678 --no-rlrq

# Licznik z kluczami (plik kluczy włóż do keys/, git go pomija)
python3 scripts/read_energy.py --tcp 192.168.1.51:4001 --keys keys/meter_keys.xml --meter 87654321
```

`--lg` wylicza adres HDLC licznika Landis+Gyr z numeru seryjnego. Dla innych
liczników adres znajdziesz przez `scripts/identify.py --scan`. Każde
uruchomienie zapisuje pełny log ramek w `logs/`; `-v` pokazuje ramki na
ekranie. Każdy skrypt wypisuje swoje opcje po `--help`.

### Skrypty

| Skrypt | Co robi |
|---|---|
| `scripts/identify.py` | połączenie, identyfikacja licznika, skanowanie adresów HDLC |
| `scripts/read_energy.py` | bieżące liczydła energii, z kluczami lub bez |
| `scripts/read_billing.py` | stany z zamknięcia okresu rozliczeniowego |
| `scripts/read_profile.py` | profil obciążenia do CSV (liczniki LN) |
| `scripts/read_profile_sn.py` | profil obciążenia do CSV (starsze liczniki SN, np. L+G ZMD) |
| `scripts/list_objects.py` | lista obiektów i wszystkie dostępne rejestry |
| `scripts/inspect_security.py` | asocjacje i ustawienia zabezpieczeń (klient publiczny) |
| `examples/lg_to_mysql.py` | przykład: cykliczny odczyt do MySQL |
| `tools/meter_sim.py` | symulator licznika do testów bez sprzętu |

Sama biblioteka jest w katalogu `pydlms_lite/`.

### Przetestowane liczniki

| Licznik | Adresowanie | Zabezpieczenie |
|---|---|---|
| Landis+Gyr E650 / E550 | LN | klient publiczny |
| Landis+Gyr ZMD (fw B40) | SN | klient publiczny |
| Apator (z plikiem kluczy) | LN | HLS-GMAC + szyfrowanie, klient 2 |

Znane osobliwości: Landis+Gyr nie odpowiada na RLRQ (użyj `--no-rlrq`), a
numery wpisów w jego profilu to pozycje w buforze cyklicznym (wybieraj datami).
Przy kluczach licznik ramek klienta jest zapisywany w `state/`: nie usuwaj go.
Jeśli licznik oczekuje konkretnego system title klienta, ustaw
`--system-title` albo `DLMS_SYSTEM_TITLE` (domyślnie `PYDLMS01`).

### Kilka liczników na jednej linii RS485, zakłócona linia

Używaj pełnego adresu 4-bajtowego z częścią fizyczną (`--physical`, `--lg`):
na sam adres logiczny (1 bajt) odpowiadają wszystkie liczniki na linii i ramki
się zderzają. `scripts/identify.py --scan <numer>` sprawdza typowe reguły
adresów; `--scan --range 1 16383 --pause 0` sprawdza każdy adres fizyczny (ok.
dwóch godzin). Trafienie liczy się tylko wtedy, gdy odpowiedź przyszła z adresu,
o który pytano.

Jeśli ramki giną albo są przekłamane (log: `błąd sumy kontrolnej`, `brak
odpowiedzi`, `cisza ... w środku ramki`), dodaj `--retries 3 --max-info 32`.
Klient prosi wtedy licznik o powtórzenie zgubionej odpowiedzi, ponawia zapytanie,
którego licznik nie usłyszał, i dostaje od licznika krótkie ramki, więc uszkodzona
ramka kosztuje jedno krótkie powtórzenie. Po trwałej utracie łącza `get()`
zestawia nową sesję. To tylko obejście: sprawdź terminację (120 Ω), polaryzację
A/B, wspólną masę i format portu konwertera (8N1, ta sama prędkość co licznik).

Liczniki SN (np. Landis+Gyr ZMD B40) są rozpoznawane z odpowiedzi na asocjację:
`read_energy.py` i `identify.py` same przełączają się na SN, a listę obiektów
trzymają w `scripts/state/sn_objects_<numer>.json`, wspólnie z
`read_profile_sn.py`.

### Bezpieczeństwo

Nigdy nie commituj plików kluczy ani katalogu `state/`; `keys/`, `*.xml` i
`state/` są w `.gitignore`. Host zbierający dane potrzebuje wyłącznie kluczy
asocjacji `read`.

### Licencja

MIT, zob. [LICENSE](LICENSE).
