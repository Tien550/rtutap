import pytest
from rtutap.cobs import (
    CobsError,
    CobsParser,
    PacketType,
    cobs_decode,
    cobs_encode,
    decode_packet,
    encode_packet,
)


def test_cobs_standard_vectors():
    # Test vectors from RFC/Wikipedia COBS examples
    cases = [
        (b"", b"\x01"),
        (b"\x00", b"\x01\x01"),
        (b"\x00\x00", b"\x01\x01\x01"),
        (b"\x01\x02\x03", b"\x04\x01\x02\x03"),
        (b"\x01\x00\x02", b"\x02\x01\x02\x02"),
        (b"\x11\x22\x00\x33", b"\x03\x11\x22\x02\x33"),
        (b"\x11\x00\x00\x12", b"\x02\x11\x01\x02\x12"),
    ]
    for unencoded, expected_encoded in cases:
        enc = cobs_encode(unencoded)
        assert enc == expected_encoded
        dec = cobs_decode(enc)
        assert dec == unencoded
        assert b"\x00" not in enc


def test_cobs_long_blocks():
    # 254 non-zero bytes (single code 0xFF)
    data254 = bytes(range(1, 255))
    enc254 = cobs_encode(data254)
    assert enc254[0] == 0xFF
    assert enc254[1:] == data254
    assert cobs_decode(enc254) == data254

    # 255 non-zero bytes (block split: code 0xFF then code 0x02)
    data255 = bytes((i % 254) + 1 for i in range(255))
    enc255 = cobs_encode(data255)
    assert enc255[0] == 0xFF
    assert enc255[255] == 0x02
    assert cobs_decode(enc255) == data255


def test_cobs_decode_errors():
    with pytest.raises(CobsError, match="zero byte"):
        cobs_decode(b"\x00")

    with pytest.raises(CobsError, match="past end"):
        cobs_decode(b"\x05\x01\x02")


def test_packet_framing():
    payload = b"\x01\x03\x00\x00\x00\x01\x84\x0A"
    framed = encode_packet(PacketType.EVENTS, seq=42, payload=payload)
    assert framed.endswith(b"\x00")
    assert b"\x00" not in framed[:-1]

    # Decode packet without trailing delimiter
    pkt_type, seq, decoded_payload = decode_packet(framed[:-1])
    assert pkt_type == PacketType.EVENTS
    assert seq == 42
    assert decoded_payload == payload


def test_cobs_parser_streaming():
    parser = CobsParser()
    p1 = encode_packet(PacketType.EVENTS, seq=1, payload=b"hello")
    p2 = encode_packet(PacketType.STATUS, seq=2, payload=b"world")

    # Feed in fragments
    stream = p1 + p2
    packets = []
    # Split stream into chunks of 3 bytes
    for i in range(0, len(stream), 3):
        packets.extend(parser.feed(stream[i : i + 3]))

    assert len(packets) == 2
    assert packets[0] == (PacketType.EVENTS, 1, b"hello")
    assert packets[1] == (PacketType.STATUS, 2, b"world")

