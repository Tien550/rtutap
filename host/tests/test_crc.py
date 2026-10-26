import pytest
from rtutap.crc import append_crc, check_crc, crc16, split_crc


def test_modbus_crc_golden_vector():
    # Standard Modbus vector: 01 03 00 00 00 01 -> CRC bytes 84 0A (CRC = 0x0A84)
    data = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01])
    crc = crc16(data)
    assert crc == 0x0A84
    frame = append_crc(data)
    assert frame == bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])
    assert check_crc(frame) is True


def test_modbus_crc_exception_vector():
    # Modbus exception response vector: 01 83 02 -> CRC bytes C0 F1 (CRC = 0xF1C0)
    data = bytes([0x01, 0x83, 0x02])
    crc = crc16(data)
    assert crc == 0xF1C0
    frame = append_crc(data)
    assert frame == bytes([0x01, 0x83, 0x02, 0xC0, 0xF1])
    assert check_crc(frame) is True


def test_modbus_crc_response_vector():
    # Response from Phase 7a log: 01 03 02 12 34 -> B5 33 (CRC = 0x33B5)
    data = bytes([0x01, 0x03, 0x02, 0x12, 0x34])
    crc = crc16(data)
    assert crc == 0x33B5
    frame = append_crc(data)
    assert frame == bytes([0x01, 0x03, 0x02, 0x12, 0x34, 0xB5, 0x33])
    assert check_crc(frame) is True


def test_check_crc_detects_corruption():
    frame = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])
    assert check_crc(frame) is True

    # Single bit corruption
    corrupted = bytearray(frame)
    corrupted[0] ^= 1
    assert check_crc(corrupted) is False

    # Corrupt CRC byte
    corrupted_crc = bytearray(frame)
    corrupted_crc[-1] ^= 0xFF
    assert check_crc(corrupted_crc) is False


def test_split_crc():
    frame = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])
    payload, rx_crc, calc_crc = split_crc(frame)
    assert payload == bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01])
    assert rx_crc == 0x0A84
    assert calc_crc == 0x0A84

    with pytest.raises(ValueError, match="too short"):
        split_crc(b"\x01")

