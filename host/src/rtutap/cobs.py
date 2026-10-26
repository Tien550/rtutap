"""Consistent Overhead Byte Stuffing (COBS) codec and packet framing.

Encodes binary packets so that 0x00 never appears in the payload, allowing
0x00 to be used as an unambiguous packet delimiter.
"""

from typing import Generator, Sequence, Union

ByteSequence = Union[bytes, bytearray, Sequence[int]]


class CobsError(ValueError):
    """Raised when COBS decoding fails."""


def cobs_encode(data: ByteSequence) -> bytes:
    """Encode arbitrary bytes using standard COBS algorithm."""
    src = bytes(data)
    dest = bytearray()
    code_idx = 0
    code = 1
    dest.append(0)  # placeholder for first code

    for b in src:
        if b == 0:
            dest[code_idx] = code
            code_idx = len(dest)
            dest.append(0)
            code = 1
        else:
            dest.append(b)
            code += 1
            if code == 0xFF:
                dest[code_idx] = 0xFF
                code_idx = len(dest)
                dest.append(0)
                code = 1

    if code == 1 and code_idx >= 255 and dest[code_idx - 255] == 0xFF:
        # A 254-byte non-zero block was just completed at the very end of the stream.
        # No following zero byte was replaced, so no additional block code byte is needed.
        dest.pop()
    else:
        dest[code_idx] = code

    return bytes(dest)


def cobs_decode(data: ByteSequence) -> bytes:
    """Decode standard COBS-encoded bytes.

    Raises:
        CobsError: If the input data is malformed.
    """
    src = bytes(data)
    if not src:
        return b""

    dest = bytearray()
    idx = 0
    length = len(src)

    while idx < length:
        code = src[idx]
        if code == 0:
            raise CobsError(f"Unexpected zero byte at index {idx}")
        idx += 1
        num_data = code - 1
        if idx + num_data > length:
            raise CobsError(f"COBS block extends past end of data: code={code}, remaining={length - idx}")

        for _ in range(num_data):
            b = src[idx]
            if b == 0:
                raise CobsError(f"Unexpected zero byte in COBS block at index {idx}")
            dest.append(b)
            idx += 1

        if code < 0xFF and idx < length:
            dest.append(0)

    return bytes(dest)


class PacketType:
    """Packet types for RTUtap link protocol (SPEC §4, docs/host_protocol.md)."""

    # Device -> Host
    EVENTS = 0x01
    STATUS = 0x02
    ACK = 0x03

    # Host -> Device
    CONFIG = 0x81
    SET_MODE = 0x82
    SEND_FRAME = 0x83
    GET_STATUS = 0x84


def encode_packet(pkt_type: int, seq: int, payload: ByteSequence = b"") -> bytes:
    """Encode a packet [type: u8][seq: u8][payload] with COBS and delimiter b'\x00'."""
    raw = bytes([pkt_type & 0xFF, seq & 0xFF]) + bytes(payload)
    return cobs_encode(raw) + b"\x00"


def decode_packet(data: ByteSequence) -> tuple[int, int, bytes]:
    """Decode a single COBS packet (without the delimiter b'\x00').

    Returns:
        (pkt_type, seq, payload)
    """
    raw = cobs_decode(data)
    if len(raw) < 2:
        raise CobsError(f"Packet too short: {len(raw)} bytes (minimum 2 for type and seq)")
    pkt_type = raw[0]
    seq = raw[1]
    payload = raw[2:]
    return pkt_type, seq, payload


class CobsParser:
    """Streaming COBS frame parser that accumulates bytes and yields decoded packets."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped_bytes = 0

    def feed(self, chunk: ByteSequence) -> Generator[tuple[int, int, bytes], None, None]:
        """Feed chunk of bytes and yield any complete (pkt_type, seq, payload) tuples."""
        for b in chunk:
            if b == 0:
                if self._buf:
                    try:
                        pkt = decode_packet(self._buf)
                        yield pkt
                    except CobsError:
                        self.dropped_bytes += len(self._buf)
                    finally:
                        self._buf.clear()
            else:
                self._buf.append(b)

    def reset(self) -> None:
        """Clear parser buffer."""
        self._buf.clear()

