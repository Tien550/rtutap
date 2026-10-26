"""Modbus RTU CRC-16 implementation.

Polynomial: 0xA001 (bit-reversed 0x8005), init: 0xFFFF.
On the wire, Modbus RTU transmits CRC low byte first, then high byte.
"""

from typing import Sequence, Union

ByteSequence = Union[bytes, bytearray, Sequence[int]]

# Precomputed lookup table for 0xA001 polynomial
_TABLE: list[int] = []
for _b in range(256):
    _crc = _b
    for _ in range(8):
        _crc = (_crc >> 1) ^ 0xA001 if (_crc & 1) else (_crc >> 1)
    _TABLE.append(_crc)


def crc16(data: ByteSequence, init: int = 0xFFFF) -> int:
    """Calculate 16-bit Modbus CRC over data."""
    crc = init
    for b in data:
        crc = (crc >> 8) ^ _TABLE[(crc ^ b) & 0xFF]
    return crc


def append_crc(data: ByteSequence) -> bytes:
    """Append 2-byte Modbus CRC to data (low byte first)."""
    c = crc16(data)
    return bytes(data) + bytes([c & 0xFF, (c >> 8) & 0xFF])


def check_crc(frame: ByteSequence) -> bool:
    """Check if the frame has a valid appended Modbus CRC.

    Frame must have at least 2 bytes (the CRC itself).
    Calculating CRC over the entire frame (including CRC bytes) evaluates to 0.
    """
    if len(frame) < 2:
        return False
    return crc16(frame) == 0


def split_crc(frame: ByteSequence) -> tuple[bytes, int, int]:
    """Split frame into payload, received CRC, and calculated CRC.

    Returns:
        (payload, received_crc, calculated_crc)
    """
    data = bytes(frame)
    if len(data) < 2:
        raise ValueError(f"Frame too short for CRC: {len(data)} bytes")
    payload = data[:-2]
    rx_crc = data[-2] | (data[-1] << 8)
    calc_crc = crc16(payload)
    return payload, rx_crc, calc_crc

