# AI disclosure / Informacja o użyciu AI

## English

**The source code of this project was generated with the use of AI**
(Anthropic Claude), in an iterative conversation with a human maintainer.

How it was made:

- The maintainer defined the goals, provided real meter logs, reference
  traces (e.g. from the vendor's service software) and ran every version
  against physical meters.
- The AI wrote the code, the offline tests and the meter simulator, and
  fixed bugs based on the logs returned from real hardware.
- No third-party DLMS library code was copied. Public materials were used
  only as reference; behaviour was verified on real devices.

What this means for you:

- The code works on the meters listed in the README. It has **not** been
  audited, certified or tested against the full DLMS/COSEM (IEC 62056)
  specification.
- The security layer (HLS-GMAC, AES-GCM) has **not** had an independent
  security review. Do not treat it as a reference implementation.
- Review the code before using it in production or on meters you do not
  control. Provided "AS IS", see [LICENSE](LICENSE).

## Polski

**Kod źródłowy tego projektu został wygenerowany z użyciem AI**
(Anthropic Claude), w iteracyjnej rozmowie z opiekunem projektu.

Jak powstał:

- Opiekun określał cele, dostarczał logi z prawdziwych liczników i
  referencyjne zapisy transmisji (np. z oprogramowania serwisowego
  producenta) oraz uruchamiał każdą wersję na fizycznych licznikach.
- AI napisało kod, testy offline i symulator licznika oraz poprawiało błędy
  na podstawie logów z rzeczywistego sprzętu.
- Nie skopiowano kodu żadnej zewnętrznej biblioteki DLMS. Publiczne
  materiały służyły wyłącznie jako odniesienie; działanie sprawdzano na
  rzeczywistych urządzeniach.

Co to oznacza dla Ciebie:

- Kod działa na licznikach wymienionych w README. **Nie** był audytowany,
  certyfikowany ani testowany względem pełnej specyfikacji DLMS/COSEM
  (IEC 62056).
- Warstwa bezpieczeństwa (HLS-GMAC, AES-GCM) **nie** przeszła niezależnego
  przeglądu bezpieczeństwa. Nie traktuj jej jako implementacji wzorcowej.
- Przejrzyj kod przed użyciem produkcyjnym lub na licznikach, nad którymi
  nie masz kontroli. Dostarczany „TAK JAK JEST”, zob. [LICENSE](LICENSE).
