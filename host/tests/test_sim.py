"""Integration tests for RTUtap device simulator and end-to-end CLI commands."""

import json
from pathlib import Path
import threading
import time
from rtutap.cli import main, send_bus_cfg
from rtutap.sim import DeviceSimulator
from rtutap.transport.serial import SerialTransport


def read_line(transport, timeout=10.0):
    """Next non-empty line. SerialTransport.readline() returns '' on a read timeout; on a slow shared CI runner a single read can time out before the simulator thread has answered
    (flaky under CPU load, found 2026-10-26), so wait for the data with a generous deadline instead of reading once."""
    t_end = time.perf_counter() + timeout
    while time.perf_counter() < t_end:
        line = transport.readline()
        if line:
            return line
    return ""


def test_device_simulator_protocol():
    with DeviceSimulator(baud=9600, parity="E", stopbits=1) as sim:
        transport = SerialTransport(port=sim.url, baudrate=115200, timeout=0.5)
        transport.open()

        # 1. Read initial banner
        line1 = read_line(transport)
        assert "== mode SNIFF" in line1
        line2 = read_line(transport)
        assert "BUS CONFIG: 9600 8E1" in line2

        # 2. Test @CFG with valid parameters
        ok, reply = send_bus_cfg(transport, baud=19200, parity="N", stop=2, timeout=10.0)
        assert ok is True
        assert "CFG OK" in reply
        assert "baud=19200" in reply
        assert sim.baud == 19200
        assert sim.parity == "N"
        assert sim.stopbits == 2

        # 3. Test @CFG with invalid parameters
        ok, reply = send_bus_cfg(transport, baud=99999, parity="E", stop=1, timeout=10.0)
        assert ok is False
        assert "CFG ERR" in reply

        # 4. Test '?' status query
        transport.write(b"?\n")
        transport.flush()
        status_line = read_line(transport)
        assert "STATUS mode=SNIFF" in status_line

        transport.close()


def test_end_to_end_send():
    """Test 'rtutap send' against simulated device without hardware."""
    with DeviceSimulator(banner_enabled=False) as sim:
        # Send FC 03 Read Holding Registers request
        rc = main([
            "send",
            "--port", sim.url,
            "--baud", "9600",
            "--slave", "1",
            "--fc", "3",
            "--addr", "0",
            "--count", "1",
            "--timeout", "2.0",
        ])
        assert rc == 0
        assert sim.frames_seen >= 1


def test_end_to_end_sniff(tmp_path: Path, capsys):
    """Test 'rtutap sniff' against simulated device emitting frame lines."""
    initial_traffic = [
        "[1.000000] len=8 CRC=OK  01 03 00 00 00 01 84 0A",
        "[1.015000] len=7 CRC=OK rsp=+15.000ms  01 03 02 12 34 B5 33",
        "[1.050000] len=5 got=4 CRC=BAD ERR=par,gap  01 03 02 00 05",
        "[1.055000] WARN line_low_long asserted",
    ]
    summary_path = tmp_path / "sniff_summary.json"

    sim = DeviceSimulator(initial_lines=initial_traffic)
    sim.start()

    seen = []

    def interrupt_when_all_lines_were_printed():
        # event-driven (a fixed delay after the connect was flaky on a loaded CPU): stop the CLI once its output shows the LAST simulated line (the line_low_long warning),
        # with a 20 s safety limit so that a real failure still ends in the assertions below, not in a hang
        t_start = time.perf_counter()
        while time.perf_counter() - t_start < 20.0:
            time.sleep(0.05)
            seen.append(capsys.readouterr().out)
            if any("line_low_long" in chunk for chunk in seen):
                break
        time.sleep(0.2)
        import _thread
        _thread.interrupt_main()

    th = threading.Thread(target=interrupt_when_all_lines_were_printed, daemon=True)
    th.start()

    try:
        rc = main([
            "sniff",
            "--port", sim.url,
            "--format", "text",
            "--summary-json", str(summary_path),
        ])
        assert rc == 0
    finally:
        sim.stop()

    assert summary_path.exists()
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    assert data["total_frames"] == 3
    assert data["line_low_long_episodes"] == 1
    assert "1" in data["slaves"]
    assert data["slaves"]["1"]["crc_errors"] == 1
    assert data["slaves"]["1"]["response_time_ms"]["avg"] == 15.0
