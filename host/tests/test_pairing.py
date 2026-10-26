import pytest
from rtutap.events import (
    BYTE_FLAG_OWN_TX,
    EOF_FLAG_CRC_OK,
    EOF_FLAG_GAP_VIOLATION,
    Event,
    EventType,
)
from rtutap.frame import Direction, FrameAssembler, ModbusFrame, PairingEngine
from rtutap.modbus import build_request, decode_pdu


def make_ev(ev_type: EventType, flags: int = 0, aux: int = 0, abs_us: int = 0) -> Event:
    return Event(word=0, event_type=ev_type, flags=flags, aux=aux, ts40=abs_us, abs_us=abs_us)


def test_frame_assembly_from_events():
    assembler = FrameAssembler()
    req = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])

    events = [make_ev(EventType.SOF, 0, 0, 100_000)]
    for i, b in enumerate(req):
        events.append(make_ev(EventType.BYTE, 0, b, 100_000 + (i + 1) * 1000))
    events.append(make_ev(EventType.EOF, EOF_FLAG_CRC_OK | EOF_FLAG_GAP_VIOLATION, len(req), 110_000))

    frames = []
    for ev in events:
        frames.extend(assembler.feed_event(ev))

    assert len(frames) == 1
    f = frames[0]
    assert f.data == req
    assert f.slave == 1
    assert f.fc == 3
    assert f.crc_ok is True
    assert f.direction == Direction.REQ
    assert f.sof_us == 100_000
    assert f.eof_us == 110_000
    assert any("gap violation" in w for w in f.warnings)


def test_request_response_pairing():
    engine = PairingEngine()

    req_data = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])
    rsp_data = bytes([0x01, 0x03, 0x02, 0x12, 0x34, 0xB5, 0x33])

    req_frame = ModbusFrame(data=req_data, sof_us=100_000, eof_us=109_230, crc_ok=True)
    f1 = engine.process(req_frame)
    assert f1.direction == Direction.REQ
    assert f1.response_time_us is None

    # Response arrives at sof = 129_548 (response time = 129_548 - 109_230 = 20_318 us = 20.318 ms)
    rsp_frame = ModbusFrame(data=rsp_data, sof_us=129_548, eof_us=137_600, crc_ok=True)
    f2 = engine.process(rsp_frame)
    assert f2.direction == Direction.RSP
    assert f2.response_time_us == 20_318
    assert f2.response_time_ms == pytest.approx(20.318)


def test_exception_response_pairing():
    engine = PairingEngine()

    req_data = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])
    rsp_data = bytes([0x01, 0x83, 0x02, 0xC0, 0xF1])  # Exception 02

    req_frame = ModbusFrame(data=req_data, sof_us=100_000, eof_us=109_000, crc_ok=True)
    engine.process(req_frame)

    rsp_frame = ModbusFrame(data=rsp_data, sof_us=120_000, eof_us=125_000, crc_ok=True)
    f = engine.process(rsp_frame)
    assert f.direction == Direction.RSP
    assert f.response_time_us == 11_000
    assert f.pdu.is_exception is True

