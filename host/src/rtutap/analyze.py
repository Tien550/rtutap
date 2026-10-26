"""Logic analyzer CSV decoder for RTUtap.

Decodes Saleae digital CSV captures (Time [s], Channel 0..N) into Modbus RTU frames,
extracts DE lead/tail timings and character pitch, and computes session statistics.
Reuses the verified sampling and edge-detection algorithm from scripts/bench_analyze.py.
"""

import csv
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any, Sequence
from rtutap.crc import check_crc
from rtutap.frame import Direction, ModbusFrame
from rtutap.modbus import decode_pdu
from rtutap.stats import SessionStats


@dataclass
class DecodedChar:
    byte: int
    t_start: float
    ok: bool


@dataclass
class AnalyzedFrame:
    index: int
    timestamp_s: float
    raw_bytes: bytes
    crc_ok: bool
    summary: str
    pdu: Any
    de_pulse: tuple[float, float] | None = None
    lead_us: float | None = None
    tail_us: float | None = None
    pitch_min_bits: float | None = None
    pitch_max_bits: float | None = None
    char_count: int = 0
    bad_chars: int = 0
    response_time_ms: float | None = None


def load_csv(path: str | Path) -> tuple[list[str], list[tuple[float, list[int]]]]:
    """Load Saleae logic analyzer CSV (Time [s], Channel 0, Channel 1, ...)."""
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        header = next(r)
        rows: list[tuple[float, list[int]]] = []
        for line_no, row in enumerate(r, start=2):
            if not row or not row[0].strip():
                continue
            try:
                t = float(row[0])
                vals = [int(v.strip()) for v in row[1:] if v.strip()]
                rows.append((t, vals))
            except (ValueError, IndexError):
                continue
    return header, rows


def extract_edges(rows: list[tuple[float, list[int]]], ch: int) -> list[tuple[float, int]]:
    """Extract [(t, level)] transitions for channel ch."""
    out: list[tuple[float, int]] = []
    last: int | None = None
    for t, v in rows:
        if ch < len(v):
            level = v[ch]
            if level != last:
                out.append((t, level))
                last = level
    return out


def level_at_time(edges: list[tuple[float, int]], t: float) -> int:
    """Find signal level at time t given a sorted list of transitions."""
    if not edges:
        return 1
    lv = edges[0][1]
    for te, l in edges:
        if te <= t:
            lv = l
        else:
            break
    return lv


def decode_uart_chars(
    tx_edges: list[tuple[float, int]],
    baud: int,
    parity: str = "E",
    stop: int = 1,
    t_start_limit: float = 0.0,
    t_end_limit: float = float("inf"),
) -> tuple[list[DecodedChar], int]:
    """Decode UART characters from edge transitions within [t_start_limit, t_end_limit)."""
    bit = 1.0 / float(baud)
    par = parity.upper()
    nbits = 1 + 8 + (0 if par == "N" else 1) + stop
    chars: list[DecodedChar] = []
    cursor = t_start_limit

    for t, l in tx_edges:
        if l != 0 or t < cursor or t >= t_end_limit:
            continue

        # Sample all bits at center: (k + 0.5) * bit
        bits = [level_at_time(tx_edges, t + (k + 0.5) * bit) for k in range(nbits)]
        byte_val = sum(bits[1 + k] << k for k in range(8))

        # Check start bit == 0 and stop bits == 1
        ok = (bits[0] == 0) and all(b == 1 for b in bits[nbits - stop :])

        if par != "N":
            par_bit = bits[9]
            ones = bin(byte_val).count("1") + par_bit
            if par == "E":
                ok = ok and (ones % 2 == 0)
            elif par == "O":
                ok = ok and (ones % 2 == 1)

        chars.append(DecodedChar(byte=byte_val, t_start=t, ok=ok))
        cursor = t + (nbits - 0.5) * bit

    return chars, nbits


def analyze_logic_csv(
    csv_path: str | Path,
    tx_ch: int,
    de_ch: int | None = None,
    rx_ch: int | None = None,
    baud: int = 9600,
    parity: str = "E",
    stop: int = 1,
) -> tuple[list[AnalyzedFrame], SessionStats]:
    """Analyze Saleae CSV and return list of decoded Modbus frames and SessionStats."""
    header, rows = load_csv(csv_path)
    if not rows:
        raise ValueError(f"No valid data rows found in {csv_path}")

    t_end = rows[-1][0]
    tx_edges = extract_edges(rows, tx_ch)

    bit = 1.0 / float(baud)
    par = parity.upper()
    char_bits = 1 + 8 + (0 if par == "N" else 1) + stop

    pulses: list[tuple[float, float]] = []
    if de_ch is not None:
        de_edges = extract_edges(rows, de_ch)
        start_t: float | None = None
        for t, l in de_edges:
            if l == 1:
                start_t = t
            elif start_t is not None:
                pulses.append((start_t, t))
                start_t = None
        if start_t is not None:
            pulses.append((start_t, t_end))

    session_stats = SessionStats(baud=baud, parity=parity, stopbits=stop)

    # Frame extraction
    analyzed_frames: list[AnalyzedFrame] = []

    if de_ch is not None and pulses:
        # Group by DE pulses
        for idx, (s, e) in enumerate(pulses, start=1):
            chars, nbits = decode_uart_chars(tx_edges, baud, par, stop, t_start_limit=s - 1e-4, t_end_limit=e)
            data_bytes = bytes(c.byte for c in chars)
            bad_count = sum(1 for c in chars if not c.ok)

            lead_us: float | None = None
            tail_us: float | None = None
            pitch_min: float | None = None
            pitch_max: float | None = None

            if chars:
                lead_us = (chars[0].t_start - s) * 1e6
                last_stop_end = chars[-1].t_start + nbits * bit
                tail_us = (e - last_stop_end) * 1e6
                if len(chars) > 1:
                    pitches = [(chars[k + 1].t_start - chars[k].t_start) / bit for k in range(len(chars) - 1)]
                    pitch_min = min(pitches)
                    pitch_max = max(pitches)

            crc_ok = check_crc(data_bytes) if len(data_bytes) >= 3 else False
            slave = data_bytes[0] if data_bytes else 0
            fc = data_bytes[1] if len(data_bytes) > 1 else 0

            # Decode PDU
            summary = "Empty frame"
            pdu = None
            if len(data_bytes) >= 4:
                try:
                    pdu = decode_pdu(data_bytes[1:-2], is_response=False)
                    summary = pdu.summary()
                except Exception as ex:
                    summary = f"PDU decode error: {ex}"

            aframe = AnalyzedFrame(
                index=idx,
                timestamp_s=s,
                raw_bytes=data_bytes,
                crc_ok=crc_ok,
                summary=summary,
                pdu=pdu,
                de_pulse=(s, e),
                lead_us=lead_us,
                tail_us=tail_us,
                pitch_min_bits=pitch_min,
                pitch_max_bits=pitch_max,
                char_count=len(chars),
                bad_chars=bad_count,
            )
            analyzed_frames.append(aframe)

            # Build ModbusFrame for session stats
            warnings = []
            if bad_count > 0:
                warnings.append(f"{bad_count} parity/framing errors")
            if not crc_ok:
                warnings.append("CRC error")

            mframe = ModbusFrame(
                data=data_bytes,
                sof_us=int(s * 1_000_000),
                eof_us=int(e * 1_000_000),
                crc_ok=crc_ok,
                is_tx=True,
                direction=Direction.REQ,
                pdu=pdu,
                warnings=warnings,
            )
            session_stats.record_frame(mframe)
    else:
        # Group by t3.5 line silence
        t35_s = 0.001750 if baud > 19200 else (3.5 * char_bits) / float(baud)
        chars, nbits = decode_uart_chars(tx_edges, baud, par, stop, t_start_limit=0.0, t_end_limit=t_end)

        # Split into bursts when gap > t3.5
        frames_chars: list[list[DecodedChar]] = []
        cur_chars: list[DecodedChar] = []
        for c in chars:
            if cur_chars:
                prev_end = cur_chars[-1].t_start + nbits * bit
                if c.t_start - prev_end >= t35_s:
                    frames_chars.append(cur_chars)
                    cur_chars = []
            cur_chars.append(c)
        if cur_chars:
            frames_chars.append(cur_chars)

        for idx, f_chars in enumerate(frames_chars, start=1):
            data_bytes = bytes(c.byte for c in f_chars)
            bad_count = sum(1 for c in f_chars if not c.ok)
            s = f_chars[0].t_start
            e = f_chars[-1].t_start + nbits * bit
            crc_ok = check_crc(data_bytes) if len(data_bytes) >= 3 else False
            slave = data_bytes[0] if data_bytes else 0
            fc = data_bytes[1] if len(data_bytes) > 1 else 0

            pitch_min = None
            pitch_max = None
            if len(f_chars) > 1:
                pitches = [(f_chars[k + 1].t_start - f_chars[k].t_start) / bit for k in range(len(f_chars) - 1)]
                pitch_min = min(pitches)
                pitch_max = max(pitches)

            summary = "Empty frame"
            pdu = None
            if len(data_bytes) >= 4:
                try:
                    pdu = decode_pdu(data_bytes[1:-2], is_response=False)
                    summary = pdu.summary()
                except Exception as ex:
                    summary = f"PDU decode error: {ex}"

            aframe = AnalyzedFrame(
                index=idx,
                timestamp_s=s,
                raw_bytes=data_bytes,
                crc_ok=crc_ok,
                summary=summary,
                pdu=pdu,
                pitch_min_bits=pitch_min,
                pitch_max_bits=pitch_max,
                char_count=len(f_chars),
                bad_chars=bad_count,
            )
            analyzed_frames.append(aframe)

            mframe = ModbusFrame(
                data=data_bytes,
                sof_us=int(s * 1_000_000),
                eof_us=int(e * 1_000_000),
                crc_ok=crc_ok,
                is_tx=True,
                direction=Direction.REQ,
                pdu=pdu,
            )
            session_stats.record_frame(mframe)

    if rx_ch is not None:
        rx_edges = extract_edges(rows, rx_ch)
        t35_s = 0.001750 if baud > 19200 else (3.5 * char_bits) / float(baud)
        rx_chars, nbits = decode_uart_chars(rx_edges, baud, par, stop, t_start_limit=0.0, t_end_limit=t_end)

        rx_frames_chars: list[list[DecodedChar]] = []
        cur_chars: list[DecodedChar] = []
        for c in rx_chars:
            if cur_chars:
                prev_end = cur_chars[-1].t_start + nbits * bit
                if c.t_start - prev_end >= t35_s:
                    rx_frames_chars.append(cur_chars)
                    cur_chars = []
            cur_chars.append(c)
        if cur_chars:
            rx_frames_chars.append(cur_chars)

        for f_chars in rx_frames_chars:
            data_bytes = bytes(c.byte for c in f_chars)
            bad_count = sum(1 for c in f_chars if not c.ok)
            s = f_chars[0].t_start
            e = f_chars[-1].t_start + nbits * bit
            crc_ok = check_crc(data_bytes) if len(data_bytes) >= 3 else False

            summary = "Empty frame"
            pdu = None
            if len(data_bytes) >= 3:
                try:
                    pdu = decode_pdu(data_bytes[1:-2], is_response=True)
                    summary = pdu.summary()
                except Exception as ex:
                    summary = f"PDU decode error: {ex}"

            rsp_time_ms = None
            for prev_f in reversed(analyzed_frames):
                if prev_f.timestamp_s < s:
                    prev_end = prev_f.de_pulse[1] if prev_f.de_pulse else prev_f.timestamp_s + (len(prev_f.raw_bytes) * nbits * bit)
                    diff_ms = (s - prev_end) * 1000.0
                    if 0 <= diff_ms <= 2000.0:
                        rsp_time_ms = diff_ms
                    break

            aframe = AnalyzedFrame(
                index=0,
                timestamp_s=s,
                raw_bytes=data_bytes,
                crc_ok=crc_ok,
                summary=f"RX: {summary}",
                pdu=pdu,
                response_time_ms=rsp_time_ms,
                char_count=len(f_chars),
                bad_chars=bad_count,
            )
            analyzed_frames.append(aframe)

            mframe = ModbusFrame(
                data=data_bytes,
                sof_us=int(s * 1_000_000),
                eof_us=int(e * 1_000_000),
                crc_ok=crc_ok,
                is_tx=False,
                direction=Direction.RSP,
                pdu=pdu,
                response_time_us=int(rsp_time_ms * 1000) if rsp_time_ms is not None else None,
            )
            session_stats.record_frame(mframe)

        analyzed_frames.sort(key=lambda f: f.timestamp_s)
        for i, f in enumerate(analyzed_frames, start=1):
            f.index = i

    session_stats.set_duration(t_end - rows[0][0])
    return analyzed_frames, session_stats


def print_analysis_table(frames: list[AnalyzedFrame], file=None) -> None:
    if file is None:
        file = sys.stdout

    print(
        f"{'#':<4} {'TIME (s)':<12} {'BYTES':<24} {'CRC':<5} {'DE LEAD':<10} {'DE TAIL':<10} {'PITCH (bits)':<14} {'SUMMARY'}",
        file=file,
    )
    print("-" * 115, file=file)

    for f in frames:
        b_hex = f.raw_bytes.hex(" ").upper()
        if len(b_hex) > 23:
            b_hex = b_hex[:20] + "..."
        crc_str = "OK" if f.crc_ok else "BAD"
        lead_str = f"{f.lead_us:6.1f} µs" if f.lead_us is not None else "-"
        tail_str = f"{f.tail_us:6.1f} µs" if f.tail_us is not None else "-"
        if f.pitch_min_bits is not None and f.pitch_max_bits is not None:
            pitch_str = f"{f.pitch_min_bits:4.1f}..{f.pitch_max_bits:4.1f}"
        else:
            pitch_str = "-"

        print(
            f"{f.index:<4} {f.timestamp_s:12.6f} {b_hex:<24} {crc_str:<5} {lead_str:<10} {tail_str:<10} "
            f"{pitch_str:<14} {f.summary}",
            file=file,
        )
