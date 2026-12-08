# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
pydlms_lite - lekki klient DLMS/COSEM (IEC 62056) w czystym Pythonie.

Moduły:
  hdlc       ramki HDLC, adresy, CRC
  axdr       kodowanie i dekodowanie danych A-XDR, data-czas COSEM
  apdu       AARQ/AARE, GET, READ (SN), ACTION, RLRQ
  transport  port szeregowy / socket:// / rfc2217://, otwarcie IEC 62056-21 w trybie E
  client     sesja: SNRM/UA, asocjacja (public, LLS, HLS-GMAC), GET z transferem blokowym
  cosem      model COSEM: klasy, jednostki, lista obiektów, selektory profili
  security   Security Suite 0 (AES-GCM-128), HLS-GMAC, licznik ramek
  keys       wczytywanie kluczy z pliku XML
  cli        wspólne opcje wiersza poleceń dla skryptów
"""
__version__ = "0.2.0"
