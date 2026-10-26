import json
from pathlib import Path
import pytest
from rtutap.cli import calc_t35_seconds, create_parser, main
from rtutap.crc import append_crc


def test_t35_calculation():
    # 9600 8E1: 11 bits -> 3.5 * 11 / 9600 = 4.010 ms
    t35_9600 = calc_t35_seconds(baud=9600, parity="E", stopbits=1)
    assert t35_9600 == pytest.approx(0.004010, rel=1e-3)

    # Above 19200 (e.g. 115200): fixed 1.750 ms
    t35_115200 = calc_t35_seconds(baud=115200, parity="N", stopbits=1)
    assert t35_115200 == pytest.approx(0.001750, rel=1e-3)


def test_cli_parser_arguments():
    parser = create_parser()

    # Sniff
    args = parser.parse_args(["sniff", "--port", "COM17", "--format", "text"])
    assert args.command == "sniff"
    assert args.port == "COM17"
    assert args.format == "text"

    # Send
    args = parser.parse_args(["send", "--port", "COM17", "--slave", "2", "--fc", "3", "--addr", "10", "--count", "5"])
    assert args.command == "send"
    assert args.slave == 2
    assert args.fc == 3
    assert args.addr == 10
    assert args.count == 5

    # Replay
    args = parser.parse_args(["replay", "some_file.txt", "--format", "events"])
    assert args.command == "replay"
    assert args.file == "some_file.txt"
    assert args.format == "events"


def test_cli_replay_text_and_export(tmp_path: Path, capsys):
    repo_root = Path(__file__).resolve().parent.parent.parent
    log_path = repo_root / "docs" / "phase7a_selftest_log.txt"
    csv_out = tmp_path / "out.csv"
    jsonl_out = tmp_path / "out.jsonl"

    ret = main(["replay", str(log_path), "--csv", str(csv_out), "--jsonl", str(jsonl_out)])
    assert ret == 0

    captured = capsys.readouterr()
    assert "Replay complete" in captured.out

    # Check exported CSV
    assert csv_out.exists()
    csv_lines = csv_out.read_text(encoding="utf-8").splitlines()
    assert len(csv_lines) > 10
    assert "timestamp_s,direction,slave,fc" in csv_lines[0]

    # Check exported JSONL
    assert jsonl_out.exists()
    jsonl_lines = jsonl_out.read_text(encoding="utf-8").splitlines()
    assert len(jsonl_lines) > 10
    first_record = json.loads(jsonl_lines[0])
    assert "sof_us" in first_record
    assert "slave" in first_record


def test_cli_replay_events_sim_dump(tmp_path: Path, capsys):
    dump_path = Path(__file__).parent / "fixtures" / "core_sniff_100000kHz_115200.txt"
    ret = main(["replay", str(dump_path), "--format", "events"])
    assert ret == 0

    captured = capsys.readouterr()
    assert "Replay complete" in captured.out


def test_cli_send_timeout(monkeypatch, capsys):
    import rtutap.cli as cli_mod
    orig_serial = cli_mod.SerialTransport

    class NoEchoSerial(orig_serial):
        def write(self, data: bytes) -> int:
            return len(data)  # Discard write so read buffer stays empty

    monkeypatch.setattr(cli_mod, "SerialTransport", NoEchoSerial)

    ret = main(["send", "--port", "loop://", "--timeout", "0.05"])
    assert ret == 1
    captured = capsys.readouterr()
    assert "No response received" in captured.err


def test_cli_send_success(monkeypatch, capsys):
    # Test send with a mock responder on loop://
    # Pre-populate loop buffer or mock SerialTransport
    import rtutap.cli as cli_mod

    # Build response: slave 1, fc 3, byte count 2, value 0x1234 + CRC
    rsp = append_crc(bytes([0x01, 0x03, 0x02, 0x12, 0x34]))

    orig_serial = cli_mod.SerialTransport

    class MockSerial(orig_serial):
        def write(self, data: bytes) -> int:
            # Immediately simulate slave transmitting response
            super().write(rsp)
            return len(data)

    monkeypatch.setattr(cli_mod, "SerialTransport", MockSerial)

    ret = main(["send", "--port", "loop://", "--slave", "1", "--fc", "3", "--addr", "0", "--count", "1"])
    assert ret == 0

    captured = capsys.readouterr()
    assert "RX Frame:" in captured.out
    assert "CRC: OK" in captured.out
    assert "ReadHoldingRegsResp" in captured.out
