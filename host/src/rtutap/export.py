"""Exporters for CSV and JSON Lines formats."""

import csv
from dataclasses import asdict
import json
from pathlib import Path
from typing import IO
from rtutap.frame import ModbusFrame


class CsvExporter:
    """Exports Modbus frames to a CSV file."""

    FIELDNAMES = [
        "timestamp_s",
        "direction",
        "slave",
        "fc",
        "summary",
        "crc_ok",
        "rsp_ms",
        "hex_data",
        "warnings",
    ]

    def __init__(self, target: str | Path | IO[str]) -> None:
        if isinstance(target, (str, Path)):
            self._file = open(target, "w", newline="", encoding="utf-8")
            self._should_close = True
        else:
            self._file = target
            self._should_close = False
        self._writer = csv.DictWriter(self._file, fieldnames=self.FIELDNAMES)
        self._writer.writeheader()

    def write_frame(self, frame: ModbusFrame) -> None:
        row = {
            "timestamp_s": f"{frame.sof_us / 1_000_000.0:.6f}",
            "direction": frame.direction.value,
            "slave": frame.slave,
            "fc": f"0x{frame.fc:02X}",
            "summary": frame.summary,
            "crc_ok": "OK" if frame.crc_ok else "BAD",
            "rsp_ms": f"{frame.response_time_ms:.3f}" if frame.response_time_ms is not None else "",
            "hex_data": frame.data.hex(" ").upper(),
            "warnings": "; ".join(frame.warnings),
        }
        self._writer.writerow(row)
        self._file.flush()

    def write_gap_marker(self, message: str = "DISCONNECTED") -> None:
        """Write a gap marker line into the CSV file."""
        row = {
            "timestamp_s": "",
            "direction": "",
            "slave": "",
            "fc": "",
            "summary": f"--- {message} ---",
            "crc_ok": "",
            "rsp_ms": "",
            "hex_data": "",
            "warnings": message,
        }
        self._writer.writerow(row)
        self._file.flush()

    def close(self) -> None:
        if self._should_close and self._file:
            self._file.close()


class JsonlExporter:
    """Exports Modbus frames to JSON Lines format."""

    def __init__(self, target: str | Path | IO[str]) -> None:
        if isinstance(target, (str, Path)):
            self._file = open(target, "w", encoding="utf-8")
            self._should_close = True
        else:
            self._file = target
            self._should_close = False

    def write_frame(self, frame: ModbusFrame) -> None:
        item = {
            "sof_us": frame.sof_us,
            "eof_us": frame.eof_us,
            "timestamp_s": frame.sof_us / 1_000_000.0,
            "direction": frame.direction.value,
            "slave": frame.slave,
            "fc": frame.fc,
            "summary": frame.summary,
            "crc_ok": frame.crc_ok,
            "response_time_ms": frame.response_time_ms,
            "hex_data": frame.data.hex().upper(),
            "warnings": frame.warnings,
        }
        self._file.write(json.dumps(item) + "\n")
        self._file.flush()

    def write_gap_marker(self, message: str = "DISCONNECTED") -> None:
        """Write a gap marker object into the JSONL file."""
        item = {
            "event": "gap",
            "message": message,
        }
        self._file.write(json.dumps(item) + "\n")
        self._file.flush()

    def close(self) -> None:
        if self._should_close and self._file:
            self._file.close()

