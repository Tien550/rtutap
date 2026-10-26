"""Serial transport based on pyserial.

Supports COM ports (real hardware, virtual CDC ports) and pyserial URLs (loop://).
"""

from typing import Any
import serial
from rtutap.transport import Transport

PARITY_MAP = {
    "N": serial.PARITY_NONE,
    "E": serial.PARITY_EVEN,
    "O": serial.PARITY_ODD,
    "M": serial.PARITY_MARK,
    "S": serial.PARITY_SPACE,
}

STOPBITS_MAP = {
    1: serial.STOPBITS_ONE,
    1.5: serial.STOPBITS_ONE_POINT_FIVE,
    2: serial.STOPBITS_TWO,
}


class SerialTransport(Transport):
    """Pyserial-backed transport with robust line buffering and reconnect support."""

    def __init__(
        self,
        port: str,
        baudrate: int = 115200,
        parity: str = "N",
        bytesize: int = 8,
        stopbits: int = 1,
        timeout: float = 1.0,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.parity = PARITY_MAP.get(parity.upper(), serial.PARITY_NONE)
        self.bytesize = bytesize
        self.stopbits = STOPBITS_MAP.get(stopbits, serial.STOPBITS_ONE)
        self.timeout = timeout
        self._ser: serial.Serial | None = None
        self._line_buffer = bytearray()

    def open(self) -> None:
        self._line_buffer.clear()
        if self._ser is None or not self._ser.is_open:
            self._ser = serial.serial_for_url(
                url=self.port,
                baudrate=self.baudrate,
                parity=self.parity,
                bytesize=self.bytesize,
                stopbits=self.stopbits,
                timeout=self.timeout,
            )

    def close(self) -> None:
        self._line_buffer.clear()
        if self._ser is not None and self._ser.is_open:
            self._ser.close()
            self._ser = None

    def clear_buffer(self) -> None:
        """Clear any buffered partial line data."""
        self._line_buffer.clear()

    def read(self, size: int = 1) -> bytes:
        if self._ser is None:
            raise RuntimeError("Serial port is not open")
        if self._line_buffer:
            out = bytes(self._line_buffer[:size])
            del self._line_buffer[:size]
            return out
        return self._ser.read(size)

    def readline(self) -> str:
        """Read a complete line ending in '\\n'.

        Never returns a partial line on read timeout; partial bytes are
        accumulated in an internal buffer until a full line arrives.
        Returns an empty string if no complete line is available yet.
        """
        if self._ser is None:
            raise RuntimeError("Serial port is not open")

        if b"\n" in self._line_buffer:
            idx = self._line_buffer.index(b"\n")
            line_bytes = bytes(self._line_buffer[: idx + 1])
            del self._line_buffer[: idx + 1]
            return line_bytes.decode("utf-8", errors="replace")

        # Read available bytes or wait up to timeout
        if hasattr(self._ser, "readline"):
            chunk = self._ser.readline()
        else:
            chunk = self._ser.read(64)

        if chunk:
            self._line_buffer.extend(chunk)

        if b"\n" in self._line_buffer:
            idx = self._line_buffer.index(b"\n")
            line_bytes = bytes(self._line_buffer[: idx + 1])
            del self._line_buffer[: idx + 1]
            return line_bytes.decode("utf-8", errors="replace")

        return ""

    def write(self, data: bytes) -> int:
        if self._ser is None:
            raise RuntimeError("Serial port is not open")
        return self._ser.write(data)

    def flush(self) -> None:
        if self._ser is not None:
            self._ser.flush()

    @property
    def is_open(self) -> bool:
        return self._ser is not None and self._ser.is_open
