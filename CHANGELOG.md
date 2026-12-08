# Changelog / Zmiany

## 0.2.0

### English
- HDLC recovery on noisy RS485 lines: a lost or corrupted reply is recovered with
  an RR poll (the meter repeats its unacknowledged frame); a request the meter
  did not hear is resent with the same N(S). Before, the client resent the I-frame,
  the meter answered RR to the duplicate ("oczekiwano ramki I, jest RR") and the
  HDLC sequence numbers went out of step.
- `--retries` now covers GET/READ and encrypted (HLS) requests too.
- New `--max-info N` (all scripts): shorter frames from the meter, longer
  replies are segmented, so one damaged byte costs one short repeat.
- `get()` opens a new session after a lasting link loss (`DlmsLinkError`, at most twice).
- The transport drops an incomplete frame after a timeout, so it no longer eats
  the start of the next reply.
- SN meters are detected from the AARE (context `...08 01 02`): `read_energy.py`
  and `identify.py` switch to SN on their own; the object list is cached in
  `scripts/state/sn_objects_<serial>.json` (shared with `read_profile_sn.py`).
- `identify.py --scan`: a hit counts only when the reply comes to our client from
  the address that was asked (a stale frame in the converter buffer gave false
  hits); a damaged reply from the right address is listed as "possible" and gets
  a DISC; new `--range FROM TO` for a full physical address sweep.
- `read_energy.py`: `--hls-plain`, DISC after an error.
- `parse_read_response` handles data-block-result and block-number.

### Polski
- Odzyskiwanie ramek HDLC na zakłóconej linii RS485: zgubiona albo uszkodzona
  odpowiedź jest odzyskiwana przez RR (licznik powtarza niepotwierdzoną ramkę);
  zapytanie, którego licznik nie usłyszał, jest wysyłane ponownie z tym samym N(S).
  Wcześniej klient ponawiał ramkę I, licznik odpowiadał RR na duplikat
  („oczekiwano ramki I, jest RR”), a numeracja HDLC się rozjeżdżała.
- `--retries` obejmuje teraz także GET/READ i zapytania szyfrowane (HLS).
- Nowa opcja `--max-info N` (wszystkie skrypty): krótsze ramki od licznika,
  dłuższe odpowiedzi licznik segmentuje, więc jeden przekłamany bajt to jedno
  krótkie powtórzenie.
- `get()` zestawia nową sesję po trwałej utracie łącza (`DlmsLinkError`, najwyżej 2 razy).
- Transport odrzuca urwaną ramkę po timeoucie, więc nie zjada ona początku następnej odpowiedzi.
- Liczniki SN rozpoznawane z AARE (kontekst `...08 01 02`): `read_energy.py`
  i `identify.py` same przełączają się na SN; lista obiektów w
  `scripts/state/sn_objects_<numer>.json` (wspólna z `read_profile_sn.py`).
- `identify.py --scan`: trafienie tylko, gdy odpowiedź przyszła do naszego klienta
  z adresu, o który pytano (zaległa ramka w buforze konwertera dawała fałszywe
  wyniki); uszkodzona odpowiedź z właściwego adresu trafia na listę „możliwe”
  i dostaje DISC; nowa opcja `--range OD DO` do pełnego przeglądu adresów.
- `read_energy.py`: `--hls-plain`, DISC po błędzie.
- `parse_read_response` obsługuje data-block-result i block-number.

## 0.1.0
- First public version / Pierwsza wersja publiczna.
