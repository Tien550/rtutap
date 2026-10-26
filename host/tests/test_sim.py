"""Integration tests for RTUtap device simulator and end-to-end CLI commands."""

import json
from pathlib import Path
import threading
import time
from rtutap.cli import main, send_bus_cfg
from rtutap.sim import DeviceSimulator
from rtutap.transport.serial import SerialTransport


def test_device_simulator_protocol():
    with DeviceSimulator(baud=9600, parity="E", stopbits=1) as sim:
        transport = SerialTransport(port=sim.url, baudrate=115200, timeout=0.5)
        transport.open()

        # 1. Read initial banner
        line1 = transport.readline()
        assert "== mode SNIFF" in line1
        line2 = transport.readline()
        assert "BUS CONFIG: 9600 8E1" in line2

        # 2. Test @CFG with valid parameters
        ok, reply = send_bus_cfg(transport, baud=19200, parity="N", stop=2, timeout=1.0)
        assert ok is True
        assert "CFG OK" in reply
        assert "baud=19200" in reply
        assert sim.baud == 19200
        assert sim.parity == "N"
        assert sim.stopbits == 2

        # 3. Test @CFG with invalid parameters
        ok, reply = send_bus_cfg(transport, baud=99999, parity="E", stop=1, timeout=1.0)
        assert ok is False
        assert "CFG ERR" in reply

        # 4. Test '?' status query
        transport.write(b"?\n")
        transport.flush()
        status_line = transport.readline()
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


def test_end_to_end_sniff(tmp_path: Path):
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

    def interrupt_after_delay():
        t_start = time.perf_counter()
        while time.perf_counter() - t_start < 3.0:
            time.sleep(0.1)
            with sim._clients_lock:
                if len(sim._clients) > 0 and (time.perf_counter() - t_start) > 0.4:
                    break
        import _thread
        _thread.interrupt_main()

    th = threading.Thread(target=interrupt_after_delay, daemon=True)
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
