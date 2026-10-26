"""Unit and regression tests for logic analyzer CSV decoding in rtutap.analyze."""

from pathlib import Path
import pytest
from rtutap.analyze import analyze_logic_csv
from rtutap.cli import main

BENCH_DIR = Path(__file__).resolve().parent.parent.parent / "docs" / "bench"


def test_analyze_usb_adapter_qmodmaster():
    csv_file = BENCH_DIR / "2026-10-26_usb_adapter_qmodmaster.csv"
    if not csv_file.exists():
        pytest.skip(f"Benchmark capture {csv_file} not found")

    frames, stats = analyze_logic_csv(
        csv_path=csv_file,
        tx_ch=0,
        de_ch=1,
        baud=9600,
        parity="E",
        stop=1,
    )

    # Assertions according to bench specification:
    # 49 frames, 49 DE pulses, 0 parity errors
    assert len(frames) == 49
    pulses = [f for f in frames if f.de_pulse is not None]
    assert len(pulses) == 49
    total_bad = sum(f.bad_chars for f in frames)
    assert total_bad == 0

    # All frames should have valid CRC
    assert all(f.crc_ok for f in frames)
    assert stats.total_frames == 49


def test_analyze_adapter_fixed():
    csv_file = BENCH_DIR / "2026-10-26_adapter_fixed.csv"
    if not csv_file.exists():
        pytest.skip(f"Benchmark capture {csv_file} not found")

    frames, stats = analyze_logic_csv(
        csv_path=csv_file,
        tx_ch=0,
        de_ch=1,
        rx_ch=2,
        baud=9600,
        parity="E",
        stop=1,
    )

    # Assertions according to bench specification:
    # 12 frames, 12 pulses, 0 parity errors
    assert len(frames) == 12
    pulses = [f for f in frames if f.de_pulse is not None]
    assert len(pulses) == 12
    total_bad = sum(f.bad_chars for f in frames)
    assert total_bad == 0
    assert all(f.crc_ok for f in frames)


def test_analyze_cli_subcommand(tmp_path: Path):
    csv_file = BENCH_DIR / "2026-10-26_adapter_fixed.csv"
    if not csv_file.exists():
        pytest.skip(f"Benchmark capture {csv_file} not found")

    summary_file = tmp_path / "summary.json"
    rc = main([
        "analyze",
        str(csv_file),
        "--tx", "0",
        "--de", "1",
        "--baud", "9600",
        "--parity", "E",
        "--stop", "1",
        "--summary-json", str(summary_file),
    ])
    assert rc == 0
    assert summary_file.exists()

