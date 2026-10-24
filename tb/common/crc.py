"""Reference CRC-16/MODBUS for the testbenches: bitwise, written independently of rtl/crc16_modbus.v.

The host package (Phase 6) has its own implementation; this one only serves the RTL tests.
"""

POLY = 0xA001
INIT = 0xFFFF


def crc16(data, crc=INIT):
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ POLY if crc & 1 else crc >> 1
    return crc


def append_crc(data):
    """Frame + CRC, low byte first (the Modbus RTU wire order)."""
    c = crc16(data)
    return bytes(data) + bytes([c & 0xFF, c >> 8])


def to_bits(data):
    """The bit order the CRC consumes: bytes in frame order, LSB first within each byte."""
    return [(b >> i) & 1 for b in data for i in range(8)]


def from_bits(bits):
    assert len(bits) % 8 == 0
    return bytes(sum(bit << i for i, bit in enumerate(bits[n:n + 8])) for n in range(0, len(bits), 8))
