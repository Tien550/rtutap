from pathlib import Path
import pytest
from rtutap.text_decoder import TextDecoder


def test_parse_phase7a_selftest_log():
    # Load docs/phase7a_selftest_log.txt
    repo_root = Path(__file__).resolve().parent.parent.parent
    log_path = repo_root / "docs" / "phase7a_selftest_log.txt"
    assert log_path.exists(), f"Log file not found at {log_path}"

    decoder = TextDecoder()
    lines = log_path.read_text(encoding="utf-8").splitlines()

    kinds = {}
    frames = []
    tx_dones = []
    statuses = []

    for line in lines:
        p = decoder.parse_line(line)
        kinds[p.kind] = kinds.get(p.kind, 0) + 1
        if p.kind == "frame":
            frames.append(p)
        elif p.kind == "tx_done":
            tx_dones.append(p)
        elif p.kind == "status":
            statuses.append(p)

    # All lines parsed
    assert decoder.line_count == len(lines)
    # Check that we parsed expected frames
    assert len(frames) > 0
    # Every frame has ModbusFrame object
    for f in frames:
        assert f.frame is not None
        assert len(f.frame.data) in (7, 8)
        assert f.frame.is_tx is True

    # Bad CRC frame exists (DE AD)
    bad_frames = [f for f in frames if not f.frame.crc_ok]
    assert len(bad_frames) == 1
    assert bad_frames[0].frame.data.endswith(bytes([0xDE, 0xAD]))

    # Response frames have response_time_us
    rsp_frames = [f for f in frames if f.frame.response_time_us is not None]
    assert len(rsp_frames) > 0
    # Gap ~ 20.3 ms
    for rf in rsp_frames:
        if rf.data.get("len") == 7 and rf.frame.crc_ok:
            assert 19.0 <= (rf.frame.response_time_us / 1000.0) <= 21.5

    # TX_DONE lines
    assert len(tx_dones) > 0
    for td in tx_dones:
        assert td.data["bytes"] in (7, 8)
        assert td.data["flags"] == []

    # STATUS lines
    assert len(statuses) >= 8


def test_synthetic_frame_variants():
    decoder = TextDecoder()

    # Frame with got= and ERR=
    line1 = "[12.346912] len=5 got=4 CRC=BAD TX? ERR=par,gap  01 03 02 00 05"
    p1 = decoder.parse_line(line1)
    assert p1.kind == "frame"
    assert p1.frame.crc_ok is False
    assert p1.data["got"] == 4
    assert any("parity error" in w for w in p1.frame.warnings)
    assert any("gap violation" in w for w in p1.frame.warnings)

    # Frame with rsp=
    line2 = "[12.366000] len=7 CRC=OK rsp=+20.318ms  01 03 02 12 34 B5 33"
    p2 = decoder.parse_line(line2)
    assert p2.kind == "frame"
    assert p2.frame.crc_ok is True
    assert p2.frame.response_time_us == 20318

    # WARN gap violation
    line3 = "[12.346913] WARN gap violation (silence between t1.5 and t3.5 inside a frame)"
    p3 = decoder.parse_line(line3)
    assert p3.kind == "warn"
    assert p3.data["warn_type"] == "gap_violation"

    # WARN OVERFLOW
    line4 = "[12.350000] WARN OVERFLOW lost=17 sat=0"
    p4 = decoder.parse_line(line4)
    assert p4.kind == "warn"
    assert p4.data["warn_type"] == "overflow"
    assert "lost=17" in p4.data["message"]

    # WARN line_low_long asserted
    line5 = "[1.234567] WARN line_low_long asserted (PIN_16 held low >= 4010 us: check A/B polarity or bias resistors)"
    p5 = decoder.parse_line(line5)
    assert p5.kind == "warn"
    assert p5.data["warn_type"] == "line_low_long"

    # Line low cleared
    line6 = "line_low_long cleared (bus released)"
    p6 = decoder.parse_line(line6)
    assert p6.kind == "warn"
    assert p6.data["warn_type"] == "line_low_cleared"

    # Console dropped lines
    line7 = "WARN console dropped lines=42"
    p7 = decoder.parse_line(line7)
    assert p7.kind == "warn"
    assert p7.data["warn_type"] == "console"

    # Unknown line
    line8 = "Some completely unexpected gibberish from another tool"
    p8 = decoder.parse_line(line8)
    assert p8.kind == "unknown"
    assert p8.raw == line8



def test_bus_config_banner_line():
    """Phase 7c: the firmware announces the effective bus configuration when the port opens (a stale one from an earlier ADAPTER session must be visible)."""
    p = TextDecoder().parse_line("BUS CONFIG 115200 8N1 (source: USB line coding in ADAPTER; change with @CFG <baud> <N|E|O> <1|2>)")
    assert p.kind == "banner" and p.raw.startswith("BUS CONFIG 115200 8N1")
    p = TextDecoder().parse_line("== mode SNIFF (key: ?) bus 9600 8E1 ==")
    assert p.kind == "banner"
