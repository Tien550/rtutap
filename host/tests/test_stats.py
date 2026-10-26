"""Unit tests for SessionStats and SlaveStats in rtutap.stats."""

import json
from pathlib import Path
from rtutap.frame import Direction, ModbusFrame
from rtutap.modbus import decode_pdu
from rtutap.stats import SessionStats, SlaveStats


def test_slave_stats_metrics():
    st = SlaveStats(slave=1)
    min_t, avg_t, max_t, p95_t = st.get_response_time_metrics()
    assert min_t is None and avg_t is None and max_t is None and p95_t is None

    # Single value
    st.response_times_ms.append(20.0)
    min_t, avg_t, max_t, p95_t = st.get_response_time_metrics()
    assert min_t == 20.0 and avg_t == 20.0 and max_t == 20.0 and p95_t == 20.0

    # Multiple values: 10, 20, 30, 40, 50, 60, 70, 80, 90, 100
    st.response_times_ms = [float(x) for x in range(10, 110, 10)]
    min_t, avg_t, max_t, p95_t = st.get_response_time_metrics()
    assert min_t == 10.0
    assert avg_t == 55.0
    assert max_t == 100.0
    # idx = int(0.95 * 9) = int(8.55) = 8 -> 9th element = 90.0
    assert p95_t == 90.0

    d = st.to_dict()
    assert d["slave"] == 1
    assert d["response_time_ms"]["p95"] == 90.0


def test_session_stats_recording(tmp_path: Path):
    stats = SessionStats(baud=9600, parity="E", stopbits=1)
    assert stats.char_bits == 11
    assert abs(stats.char_time_s - (11.0 / 9600.0)) < 1e-6

    # Create dummy request and response frames
    # Req: 01 03 00 00 00 01 84 0A (8 bytes)
    req_frame = ModbusFrame(
        data=bytes.fromhex("010300000001840A"),
        sof_us=1_000_000,
        eof_us=1_009_166,
        crc_ok=True,
        direction=Direction.REQ,
        pdu=decode_pdu(bytes.fromhex("0300000001"), is_response=False),
    )
    # Rsp: 01 03 02 12 34 B5 33 (7 bytes), response_time = 20ms
    rsp_frame = ModbusFrame(
        data=bytes.fromhex("0103021234B533"),
        sof_us=1_029_166,
        eof_us=1_037_183,
        crc_ok=True,
        direction=Direction.RSP,
        pdu=decode_pdu(bytes.fromhex("03021234"), is_response=True),
        response_time_us=20_000,
    )
    # Err frame: slave 2, bad CRC, gap warning
    bad_frame = ModbusFrame(
        data=bytes.fromhex("02030000"),
        sof_us=2_000_000,
        eof_us=2_004_000,
        crc_ok=False,
        direction=Direction.REQ,
        warnings=["gap violation (silence between t1.5 and t3.5)"],
    )

    stats.record_frame(req_frame)
    stats.record_frame(rsp_frame)
    stats.record_frame(bad_frame)
    stats.record_warning_text("line_low_long asserted")
    stats.record_warning_text("WARN OVERFLOW lost=10")

    assert stats.total_frames == 3
    assert stats.total_bytes == 8 + 7 + 4
    assert stats.line_low_long_episodes == 1
    assert stats.overflow_drops == 1

    # Check slave 1
    st1 = stats.slaves[1]
    assert st1.frames_seen == 2
    assert st1.requests == 1
    assert st1.responses == 1
    assert st1.crc_errors == 0
    assert len(st1.response_times_ms) == 1
    assert st1.response_times_ms[0] == 20.0

    # Check slave 2
    st2 = stats.slaves[2]
    assert st2.frames_seen == 1
    assert st2.requests == 0
    assert st2.responses == 0
    assert st2.crc_errors == 1
    assert st2.gap_violations == 1

    # Check duration and bus utilization
    stats.set_duration(1.0)
    assert stats.duration_seconds == 1.0
    assert stats.frames_per_second == 3.0
    # 19 bytes * (11/9600) s / 1.0s = 0.02177 * 100 = 2.18%
    assert abs(stats.bus_utilization_percent - 2.177) < 0.05

    # Export to dict and JSON
    d = stats.to_dict()
    assert d["total_frames"] == 3
    assert "1" in d["slaves"]
    assert "2" in d["slaves"]

    json_path = tmp_path / "stats.json"
    stats.save_json(json_path)
    assert json_path.exists()
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["total_frames"] == 3
    assert loaded["line_low_long_episodes"] == 1


def test_bad_crc_not_counted_as_request_or_response():
    """Verify that frames with CRC=BAD are not counted as requests or responses.

    Exact scenario: 22 frames in a loopback session (10 requests, 10 responses,
    2 bad-CRC frames). Reqs must be 10 (not 12), Rsps must be 10, CRC Err must be 2.
    """
    stats = SessionStats(baud=9600, parity="E", stopbits=1)

    # 10 Request frames (CRC OK)
    for i in range(10):
        req = ModbusFrame(
            data=bytes.fromhex("010300000001840A"),
            sof_us=i * 200_000,
            eof_us=i * 200_000 + 8_000,
            crc_ok=True,
            direction=Direction.REQ,
            pdu=decode_pdu(bytes.fromhex("0300000001"), is_response=False),
        )
        stats.record_frame(req)

    # 10 Response frames (CRC OK, with response_time)
    for i in range(10):
        rsp = ModbusFrame(
            data=bytes.fromhex("0103021234B533"),
            sof_us=i * 200_000 + 20_000,
            eof_us=i * 200_000 + 27_000,
            crc_ok=True,
            direction=Direction.RSP,
            pdu=decode_pdu(bytes.fromhex("03021234"), is_response=True),
            response_time_us=20_000,
        )
        stats.record_frame(rsp)

    # 2 Corrupted frames (CRC BAD)
    for i in range(2):
        corrupted = ModbusFrame(
            data=bytes.fromhex("0103021234DEAD"),
            sof_us=2_000_000 + i * 100_000,
            eof_us=2_000_000 + i * 100_000 + 7_000,
            crc_ok=False,
            direction=Direction.TX,
        )
        stats.record_frame(corrupted)

    assert stats.total_frames == 22
    st1 = stats.slaves[1]
    assert st1.frames_seen == 22
    assert st1.requests == 10
    assert st1.responses == 10
    assert st1.crc_errors == 2

