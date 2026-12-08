# SPDX-License-Identifier: MIT
# AI-generated code (Anthropic Claude), tested on real meters - see AI_DISCLOSURE.md
# Kod wygenerowany z użyciem AI (Anthropic Claude), testowany na licznikach - zob. AI_DISCLOSURE.md
"""
transport.py - fizyczny transport bajtów (port szeregowy) + otwarcie IEC 62056-21 w trybie E.

Każdy wysłany i odebrany bajt trafia do loggera 'dlms.wire' z kierunkiem i znacznikiem czasu,
żeby logi z testów dało się analizować offline.
"""
import logging
import time

import serial  # pyserial

from .hdlc import extract_frame, hexs

wire = logging.getLogger("dlms.wire")
log = logging.getLogger("dlms.transport")

# Znak prędkości w identyfikacji IEC 62056-21 (tryb C/E)
BAUD_CHAR = {"0": 300, "1": 600, "2": 1200, "3": 2400, "4": 4800, "5": 9600, "6": 19200}

PARITY = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}


class SerialTransport:
    def __init__(self, port: str, baud: int = 9600, fmt: str = "8N1",
                 rx_timeout: float = 5.0, inter_byte_timeout: float = 1.0):
        """
        fmt: np. '8N1' (HDLC) lub '7E1' (IEC 62056-21).
        rx_timeout: maksymalny czas oczekiwania na całą ramkę.
        inter_byte_timeout: cisza, po której uznajemy, że licznik przestał nadawać.
        Dla toru LoRa oba trzeba mocno zwiększyć (np. 30 s / 8 s).
        """
        self.port = port
        self.rx_timeout = rx_timeout
        self.inter_byte_timeout = inter_byte_timeout
        self.rxbuf = bytearray()
        # serial_for_url obsługuje: /dev/ttyUSB0, socket://host:port (konwerter RS485-TCP,
        # tryb transparentny), rfc2217://host:port (konwerter z RFC 2217 - zdalna zmiana prędkości)
        self.is_socket = port.startswith("socket://")
        self.ser = serial.serial_for_url(port, baudrate=baud, timeout=0.05)
        if self.is_socket:
            log.info("%s: TCP transparentny - prędkość i format ustawia konwerter, nie skrypt", port)
        self.set_format(baud, fmt)

    def set_format(self, baud: int, fmt: str):
        if self.is_socket:
            return  # po TCP nie da się zmienić parametrów linii RS485
        bits, par, stop = int(fmt[0]), fmt[1].upper(), fmt[2]
        try:
            self.ser.baudrate = baud
            self.ser.bytesize = {7: serial.SEVENBITS, 8: serial.EIGHTBITS}[bits]
            self.ser.parity = PARITY[par]
            self.ser.stopbits = {"1": serial.STOPBITS_ONE, "2": serial.STOPBITS_TWO}[stop]
        except (serial.SerialException, OSError, Exception) as e:
            if self.port.startswith("/dev/pts/"):  # wirtualny port testowy (symulator) nie zna 7 bitów
                log.warning("port wirtualny %s: pomijam ustawienie %s (%s)", self.port, fmt, e)
            else:
                raise
        log.info("port %s: %d %s", self.port, baud, fmt)

    def close(self):
        self.ser.close()

    def flush_input(self):
        n = self.ser.in_waiting
        if n:
            junk = self.ser.read(n)
            wire.debug("RX (odrzucone) %s", hexs(junk))
        self.rxbuf.clear()

    def send(self, data: bytes, label: str = ""):
        wire.debug("TX %s| %s", f"[{label}] " if label else "", hexs(data))
        self.ser.write(data)
        self.ser.flush()

    def _read_some(self) -> bytes:
        chunk = self.ser.read(max(1, self.ser.in_waiting))
        if chunk:
            wire.debug("RX raw | %s", hexs(chunk))
        return chunk

    def recv_frame(self) -> bytes | None:
        """Czeka na kompletną ramkę HDLC. None = timeout (z logiem tego, co przyszło)."""
        deadline = time.monotonic() + self.rx_timeout
        last_byte = None
        while True:
            frame = extract_frame(self.rxbuf)
            if frame:
                return frame
            now = time.monotonic()
            if now > deadline:
                break
            if last_byte and self.rxbuf and now - last_byte > self.inter_byte_timeout:
                log.warning("cisza %.1fs w środku ramki, bufor: %s", now - last_byte, hexs(self.rxbuf))
                break
            chunk = self._read_some()
            if chunk:
                self.rxbuf += chunk
                last_byte = time.monotonic()
        if self.rxbuf:
            log.warning("timeout, niekompletne dane w buforze (odrzucone): %s", hexs(self.rxbuf))
            # bez czyszczenia urwana ramka (zgubiony bajt) zjadałaby początek następnej odpowiedzi
            self.rxbuf.clear()
        return None

    def recv_line(self, timeout: float) -> bytes | None:
        """Dla IEC 62056-21: czyta do CR LF."""
        deadline = time.monotonic() + timeout
        buf = bytearray()
        while time.monotonic() < deadline:
            chunk = self.ser.read(1)
            if chunk:
                buf += chunk
                if buf.endswith(b"\r\n"):
                    wire.debug("RX line | %r", bytes(buf))
                    return bytes(buf)
        if buf:
            wire.debug("RX line (niepełna) | %r", bytes(buf))
        return None


def open_mode_e(t: SerialTransport, device_address: str = "", sign_on_timeout: float = 3.0,
                sign_on_baud: int = 300) -> dict:
    """
    IEC 62056-21 tryb E: 300 Bd 7E1, '/?!' -> identyfikacja '/XXXZ\\2...' -> ACK 2 Z 2 -> HDLC 8N1 na Z.
    Zwraca dane identyfikacji. Rzuca RuntimeError gdy licznik nie odpowie lub nie zgłasza trybu E.
    """
    if t.is_socket:
        raise RuntimeError("tryb E wymaga zmiany prędkości 300 -> 9600 w trakcie sesji; przez socket:// "
                           "to niemożliwe. Użyj HDLC bezpośrednio albo rfc2217:// jeśli konwerter to wspiera")
    t.set_format(sign_on_baud, "7E1")  # norma: 300 Bd; część L+G na RS485 przyjmuje od razu 9600
    t.flush_input()
    req = f"/?{device_address}!\r\n".encode("ascii")
    t.send(req, "IEC sign-on")
    line = t.recv_line(sign_on_timeout)
    if not line or not line.startswith(b"/"):
        raise RuntimeError(f"brak identyfikacji IEC 62056-21 (odebrano: {line!r})")
    ident = line[1:-2]
    manufacturer = ident[0:3].decode("ascii", errors="replace")
    zchar = chr(ident[3])
    rest = ident[4:]
    mode_e = rest.startswith(b"\\2")
    info = {"raw": line, "manufacturer": manufacturer, "baud_char": zchar,
            "baud": BAUD_CHAR.get(zchar), "mode_e": mode_e,
            "ident": rest.decode("ascii", errors="replace")}
    log.info("identyfikacja IEC: %s", info)
    if not mode_e:
        raise RuntimeError("licznik nie zgłasza trybu E (brak '\\2' po znaku prędkości); "
                           "spróbuj bezpośrednio HDLC 8N1 albo trybu C")
    if info["baud"] is None:
        raise RuntimeError(f"nieznany znak prędkości {zchar!r}")
    # ACK: <ACK> '2' (protokół HDLC) Z '2' (tryb binarny) CR LF
    ack = b"\x06" + b"2" + zchar.encode() + b"2\r\n"
    t.send(ack, "IEC ACK -> HDLC")
    time.sleep(0.3)  # licznik przełącza prędkość; norma: >=200 ms
    t.set_format(info["baud"], "8N1")
    t.flush_input()
    return info
