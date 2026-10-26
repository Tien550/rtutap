import struct
import pytest
from rtutap.events import (
    BYTE_FLAG_GAP_VIOLATION_BEFORE,
    BYTE_FLAG_OWN_TX,
    BYTE_FLAG_PARITY_ERR,
    EOF_FLAG_CRC_OK,
    EOF_FLAG_OVERFLOW_IN_FRAME,
    MASK40,
    TS40,
    TS_HALF,
    EventDecoder,
    EventType,
    TX_DONE_FLAG_COLLISION,
)


def make_word(ev_type: int, flags: int, aux: int, ts: int) -> int:
    return ((ev_type & 0xF) << 60) | ((flags & 0xFF) << 52) | ((aux & 0xFFF) << 40) | (ts & MASK40)


def test_decode_sof():
    decoder = EventDecoder()
    w = make_word(EventType.SOF, 0, 0, 1_000_000)
    ev = decoder.decode_word(w)
    assert ev.event_type == EventType.SOF
    assert ev.ts40 == 1_000_000
    assert ev.abs_us == 1_000_000
    assert ev.is_valid is True


def test_decode_byte_flags():
    decoder = EventDecoder()
    # BYTE 0x03, parity error, own_tx, start bit at 1_234_567
    flags = BYTE_FLAG_PARITY_ERR | BYTE_FLAG_OWN_TX | BYTE_FLAG_GAP_VIOLATION_BEFORE
    w = make_word(EventType.BYTE, flags, 0x003, 1_234_567)
    ev = decoder.decode_word(w)
    assert ev.event_type == EventType.BYTE
    assert ev.byte_value == 0x03
    assert ev.is_own_tx is True
    assert ev.has_parity_error is True
    assert ev.abs_us == 1_234_567


def test_decode_eof():
    decoder = EventDecoder()
    # EOF count 8, CRC OK
    flags = EOF_FLAG_CRC_OK
    w = make_word(EventType.EOF, flags, 8, 2_000_000)
    ev = decoder.decode_word(w)
    assert ev.event_type == EventType.EOF
    assert ev.crc_ok is True
    assert ev.eof_byte_count == 8
    assert ev.overflow_in_frame is False
    assert ev.abs_us == 2_000_000


def test_decode_tx_done():
    decoder = EventDecoder()
    flags = TX_DONE_FLAG_COLLISION
    w = make_word(EventType.TX_DONE, flags, 8, 3_000_000)
    ev = decoder.decode_word(w)
    assert ev.event_type == EventType.TX_DONE
    assert ev.tx_collision is True
    assert ev.tx_characters == 8


def test_decode_overflow():
    decoder = EventDecoder()
    w = make_word(EventType.OVERFLOW, 1, 42, 4_000_000)
    ev = decoder.decode_word(w)
    assert ev.event_type == EventType.OVERFLOW
    assert ev.overflow_saturated is True
    assert ev.lost_events == 42


def test_epoch_extension_and_upper_half_rule():
    decoder = EventDecoder()
    # Event before wrap (near end of 40-bit range)
    t_before = TS40 - 500  # in upper half (>= TS_HALF)
    ev1 = decoder.decode_word(make_word(EventType.BYTE, 0, 0x55, t_before))
    assert ev1.abs_us == t_before

    # TS_ROLLOVER event
    ev_roll = decoder.decode_word(make_word(EventType.TS_ROLLOVER, 0, 1, 0))
    assert ev_roll.event_type == EventType.TS_ROLLOVER
    assert decoder.epoch == 1
    assert decoder.post_roll is True

    # Delayed event stamped BEFORE wrap (e.g. t_before + 10, still >= TS_HALF)
    # but delivered AFTER TS_ROLLOVER
    t_delayed = TS40 - 400
    ev_delayed = decoder.decode_word(make_word(EventType.BYTE, 0, 0xAA, t_delayed))
    # Should resolve to epoch 0, NOT epoch 1!
    assert ev_delayed.abs_us == t_delayed

    # Event stamped AFTER wrap (e.g. t = 50 µs, < TS_HALF)
    ev_after = decoder.decode_word(make_word(EventType.BYTE, 0, 0x12, 50))
    # Should resolve to epoch 1: 1 * TS40 + 50
    assert ev_after.abs_us == TS40 + 50
    assert decoder.post_roll is False

    # Subsequent event in epoch 1
    ev_after2 = decoder.decode_word(make_word(EventType.BYTE, 0, 0x34, 100))
    assert ev_after2.abs_us == TS40 + 100


def test_reserved_types_do_not_crash():
    decoder = EventDecoder()
    # Reserved type 7
    w = make_word(7, 0, 0, 123)
    ev = decoder.decode_word(w)
    assert ev.event_type == 7
    assert ev.is_valid is False


def test_decode_bytes():
    decoder = EventDecoder()
    w1 = make_word(EventType.SOF, 0, 0, 100)
    w2 = make_word(EventType.BYTE, 0, 0x01, 200)
    raw = struct.pack("<QQ", w1, w2)

    events = list(decoder.decode_bytes(raw))
    assert len(events) == 2
    assert events[0].event_type == EventType.SOF
    assert events[1].byte_value == 0x01

