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


def test_cli_ports_listing(monkeypatch, capsys):
    from types import SimpleNamespace
    import serial.tools.list_ports
    from rtutap.cli import main

    mock_ports = [
        SimpleNamespace(
            device="COM21",
            vid=0xCAFE,
            pid=0x4001,
            serial_number="313550411634383851A4CD007883024C",
            description="USB Serial Device (COM21)",
        ),
        SimpleNamespace(
            device="COM17",
            vid=0xCAFE,
            pid=0x1001,
            serial_number="32355041053932375269F50078010656",
            description="USB Serial (Interface 1) (COM17)",
        ),
        SimpleNamespace(
            device="COM3",
            vid=0x1234,
            pid=0x5678,
            serial_number="0001",
            description="Generic Serial",
        ),
    ]

    monkeypatch.setattr(serial.tools.list_ports, "comports", lambda: mock_ports)

    ret = main(["ports"])
    assert ret == 0

    out = capsys.readouterr().out
    assert "COM21" in out
    assert "CAFE:4001" in out
    assert "<- RTUtap (USB CDC)" in out
    assert "COM17" in out
    assert "CAFE:1001" in out
    assert "<- DAP-Link (UART0)" in out
    assert "COM3" in out


def test_cli_find_port(monkeypatch):
    from types import SimpleNamespace
    import serial.tools.list_ports
    from rtutap.cli import find_port

    mock_ports = [
        SimpleNamespace(
            device="COM21",
            vid=0xCAFE,
            pid=0x4001,
            serial_number="12345",
            description="RTUtap USB CDC",
        ),
    ]
    monkeypatch.setattr(serial.tools.list_ports, "comports", lambda: mock_ports)

    assert find_port("loop://") == "loop://"
    assert find_port("COM21") == "COM21"
    # When given a non-existent port, falls back to locating RTUtap by VID:PID
    assert find_port("COM99") == "COM21"


def test_cli_send_bus_cfg():
    from rtutap.cli import send_bus_cfg

    class MockCfgTransport:
        def __init__(self, reply: str) -> None:
            self.reply = reply
            self.written: list[bytes] = []

        def write(self, data: bytes) -> int:
            self.written.append(data)
            return len(data)

        def flush(self) -> None:
            pass

        def readline(self) -> str:
            r = self.reply
            self.reply = ""
            return r

    # Success case
    t_ok = MockCfgTransport("CFG OK 19200 8E1 (t1.5=750 us, t3.5=1750 us)\r\n")
    ok, reply = send_bus_cfg(t_ok, baud=19200, parity="E", stop=1, timeout=0.1)
    assert ok is True
    assert "CFG OK" in reply
    assert t_ok.written == [b"@CFG 19200 E 1\n"]

    # Error case
    t_err = MockCfgTransport("CFG ERR parity must be N, E or O\r\n")
    ok, reply = send_bus_cfg(t_err, baud=9600, parity="X", stop=1, timeout=0.1)
    assert ok is False
    assert "CFG ERR" in reply


def test_cli_sniff_reconnect(monkeypatch, capsys, tmp_path):
    import serial
    import rtutap.cli as cli_mod
    from rtutap.cli import main

    csv_file = tmp_path / "reconnect.csv"
    jsonl_file = tmp_path / "reconnect.jsonl"

    call_count = 0

    class MockReconnectTransport:
        def __init__(self, port: str, baudrate: int = 115200, timeout: float = 0.1) -> None:
            self.port = port
            self.is_open = False

        def open(self) -> None:
            self.is_open = True

        def close(self) -> None:
            self.is_open = False

        def readline(self) -> str:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # First call: simulate device disconnect
                raise serial.SerialException("device disconnected")
            elif call_count == 2:
                # Second call after reconnect: valid frame line
                return "[0.030175] len=8 CRC=OK TX gap=-  01 03 00 00 00 01 84 0A\r\n"
            else:
                # Stop the sniff loop
                raise KeyboardInterrupt()

    monkeypatch.setattr(cli_mod, "SerialTransport", MockReconnectTransport)
    # Fast reconnect poll interval in tests
    monkeypatch.setattr(cli_mod.time, "sleep", lambda s: None)

    ret = main(["sniff", "--port", "COM21", "--csv", str(csv_file), "--jsonl", str(jsonl_file)])
    assert ret == 0

    out = capsys.readouterr().out
    assert "[DISCONNECTED]" in out
    assert "[RECONNECTED]" in out
    assert "ReadHoldingRegs" in out

    # Verify gap markers in exported files
    csv_text = csv_file.read_text(encoding="utf-8")
    assert "--- DISCONNECTED ---" in csv_text
    assert "01 03 00 00 00 01 84 0A" in csv_text

    jsonl_text = jsonl_file.read_text(encoding="utf-8")
    assert '"event": "gap"' in jsonl_text

