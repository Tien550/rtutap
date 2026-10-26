"""64-bit hardware event word decoder for RTUtap.

Layout per docs/event_format.md:
  [63:60] type (4-bit)
  [59:52] flags (8-bit)
  [51:40] aux (12-bit)
  [39:0]  timestamp (40-bit free-running microsecond counter)

Handles 40-bit timestamp unwrapping and epoch extension beyond 40 bits.
"""

from dataclasses import dataclass
from enum import IntEnum
import struct
from typing import Generator, Iterable, Sequence, Union

MASK40 = (1 << 40) - 1
TS_HALF = 1 << 39
TS40 = 1 << 40


class EventType(IntEnum):
    INVALID = 0
    SOF = 1
    BYTE = 2
    EOF = 3
    OVERFLOW = 4
    TS_ROLLOVER = 5
    TX_DONE = 6


# Byte flags
BYTE_FLAG_PARITY_ERR = 0x01
BYTE_FLAG_FRAMING_ERR = 0x02
BYTE_FLAG_BREAK = 0x04
BYTE_FLAG_GAP_VIOLATION_BEFORE = 0x08
BYTE_FLAG_OWN_TX = 0x10

# EOF flags
EOF_FLAG_CRC_OK = 0x01
EOF_FLAG_ANY_PARITY_ERR = 0x02
EOF_FLAG_ANY_FRAMING_ERR = 0x04
EOF_FLAG_GAP_VIOLATION = 0x08
EOF_FLAG_TOO_SHORT = 0x10
EOF_FLAG_TOO_LONG = 0x20
EOF_FLAG_OVERFLOW_IN_FRAME = 0x40

# TX_DONE flags
TX_DONE_FLAG_COLLISION = 0x01
TX_DONE_FLAG_ECHO_MISSING = 0x02
TX_DONE_FLAG_ABORTED = 0x04
TX_DONE_FLAG_BACKED_OFF = 0x08


@dataclass(slots=True)
class Event:
    """Decoded 64-bit event word."""

    word: int
    event_type: EventType | int
    flags: int
    aux: int
    ts40: int  # Raw 40-bit timestamp (µs)
    abs_us: int  # Epoch-extended absolute timestamp (µs)

    @property
    def is_valid(self) -> bool:
        return self.event_type != EventType.INVALID and self.event_type <= 6

    # BYTE properties
    @property
    def byte_value(self) -> int:
        return self.aux & 0xFF

    @property
    def is_own_tx(self) -> bool:
        return bool(self.flags & BYTE_FLAG_OWN_TX) if self.event_type == EventType.BYTE else False

    @property
    def has_parity_error(self) -> bool:
        return bool(self.flags & BYTE_FLAG_PARITY_ERR) if self.event_type == EventType.BYTE else False

    @property
    def has_framing_error(self) -> bool:
        return bool(self.flags & BYTE_FLAG_FRAMING_ERR) if self.event_type == EventType.BYTE else False

    @property
    def is_break(self) -> bool:
        return bool(self.flags & BYTE_FLAG_BREAK) if self.event_type == EventType.BYTE else False

    # EOF properties
    @property
    def crc_ok(self) -> bool:
        return bool(self.flags & EOF_FLAG_CRC_OK) if self.event_type == EventType.EOF else False

    @property
    def eof_byte_count(self) -> int:
        return self.aux if self.event_type == EventType.EOF else 0

    @property
    def overflow_in_frame(self) -> bool:
        return bool(self.flags & EOF_FLAG_OVERFLOW_IN_FRAME) if self.event_type == EventType.EOF else False

    # OVERFLOW properties
    @property
    def lost_events(self) -> int:
        return self.aux if self.event_type == EventType.OVERFLOW else 0

    @property
    def overflow_saturated(self) -> bool:
        return bool(self.flags & 1) if self.event_type == EventType.OVERFLOW else False

    # TX_DONE properties
    @property
    def tx_characters(self) -> int:
        return self.aux if self.event_type == EventType.TX_DONE else 0

    @property
    def tx_collision(self) -> bool:
        return bool(self.flags & TX_DONE_FLAG_COLLISION) if self.event_type == EventType.TX_DONE else False

    @property
    def tx_echo_missing(self) -> bool:
        return bool(self.flags & TX_DONE_FLAG_ECHO_MISSING) if self.event_type == EventType.TX_DONE else False

    @property
    def tx_aborted(self) -> bool:
        return bool(self.flags & TX_DONE_FLAG_ABORTED) if self.event_type == EventType.TX_DONE else False

    @property
    def tx_backed_off(self) -> bool:
        return bool(self.flags & TX_DONE_FLAG_BACKED_OFF) if self.event_type == EventType.TX_DONE else False


class EventDecoder:
    """Decodes 64-bit event words, tracking rollover epoch and computing absolute timestamps."""

    def __init__(self) -> None:
        self.epoch = 0
        self.post_roll = False
        self.total_events = 0
        self.stream_errors = 0

    def reset(self) -> None:
        """Reset stream state (call on core restart)."""
        self.epoch = 0
        self.post_roll = False
        self.total_events = 0
        self.stream_errors = 0

    def decode_word(self, word: int) -> Event:
        """Decode a single 64-bit integer into an Event."""
        self.total_events += 1
        raw_type = (word >> 60) & 0xF
        flags = (word >> 52) & 0xFF
        aux = (word >> 40) & 0xFFF
        ts40 = word & MASK40

        try:
            ev_type = EventType(raw_type)
        except ValueError:
            ev_type = raw_type  # Reserved type (7..15)

        if ev_type == EventType.INVALID:
            self.stream_errors += 1

        if ev_type == EventType.TS_ROLLOVER:
            self.epoch += 1
            self.post_roll = True
            # Optional resync with 12-bit aux epoch counter if out of sync
            # Note: aux is the rollover count (low 12 bits)
            return Event(
                word=word,
                event_type=ev_type,
                flags=flags,
                aux=aux,
                ts40=0,
                abs_us=self.epoch * TS40,
            )

        # Epoch resolution per docs/event_format.md:
        # A word that follows a TS_ROLLOVER but has a timestamp in the upper half of
        # the range (>= 2^39) was stamped before the wrap and belongs to the previous epoch.
        cur_epoch = self.epoch
        if self.post_roll and ts40 >= TS_HALF and cur_epoch > 0:
            cur_epoch -= 1

        abs_us = cur_epoch * TS40 + ts40

        # When we see a low timestamp from SOF/BYTE/EOF, clear post_roll
        if self.post_roll and ts40 < TS_HALF and (ev_type in (EventType.SOF, EventType.BYTE, EventType.EOF)):
            self.post_roll = False

        return Event(
            word=word,
            event_type=ev_type,
            flags=flags,
            aux=aux,
            ts40=ts40,
            abs_us=abs_us,
        )

    def decode_bytes(self, data: bytes) -> Generator[Event, None, None]:
        """Decode a sequence of 8-byte little-endian words."""
        if len(data) % 8 != 0:
            raise ValueError(f"Data length {len(data)} is not a multiple of 8 bytes")
        for i in range(0, len(data), 8):
            (word,) = struct.unpack_from("<Q", data, i)
            yield self.decode_word(word)

    def decode_hex_lines(self, lines: Iterable[str]) -> Generator[Event, None, None]:
        """Decode hex lines (such as simulation dump files) where each line has a 16-hex digit word."""
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            word = int(line, 16)
            yield self.decode_word(word)

