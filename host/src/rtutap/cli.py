"""Command Line Interface for RTUtap."""

import argparse
from pathlib import Path
import sys
import time
from typing import Sequence
from rtutap.cobs import CobsParser, PacketType
from rtutap.crc import check_crc
from rtutap.events import EventDecoder
from rtutap.export import CsvExporter, JsonlExporter
from rtutap.frame import Direction, FrameAssembler, ModbusFrame
from rtutap.modbus import build_request, decode_pdu
from rtutap.text_decoder import TextDecoder
from rtutap.transport.file import FileTransport
from rtutap.transport.serial import SerialTransport


def calc_t35_seconds(baud: int, parity: str, stopbits: int) -> float:
    """Calculate t3.5 frame silence duration in seconds (Modbus RTU standard)."""
    if baud > 19200:
        return 0.001750  # Fixed 1.75 ms above 19200 baud
    char_bits = 1 + 8 + (0 if parity.upper() == "N" else 1) + stopbits
    return (3.5 * char_bits) / float(baud)


def print_frame_row(frame: ModbusFrame) -> None:
    """Print one tabular row for a Modbus frame."""
    ts_str = f"{frame.sof_us / 1_000_000.0:12.6f}"
    dir_str = f"{frame.direction.value:4}"
    slv_str = f"{frame.slave:3}"
    fc_str = f"0x{frame.fc:02X}"
    crc_str = "OK " if frame.crc_ok else "BAD"
    rsp_str = f"{frame.response_time_ms:7.2f}" if frame.response_time_ms is not None else "       "
    summary_str = f"{frame.summary[:36]:<36}"
    warn_str = "; ".join(frame.warnings) if frame.warnings else ""

    print(f"[{ts_str}] {dir_str} {slv_str}  {fc_str}  {summary_str}  CRC={crc_str}  rsp={rsp_str}ms  {warn_str}")


def print_table_header() -> None:
    print(
        f"{'TIMESTAMP (s)':<14} {'DIR':<4} {'SLV':<3}  {'FC':<4}  {'SUMMARY':<36}  {'CRC':<7}  {'RSP (ms)':<10}  WARNINGS"
    )
    print("-" * 105)


# ---- Subcommand: sniff ------------------------------------------------------


def cmd_sniff(args: argparse.Namespace) -> int:
    csv_exp = CsvExporter(args.csv) if args.csv else None
    jsonl_exp = JsonlExporter(args.jsonl) if args.jsonl else None

    print(f"Connecting to {args.port} at {args.baud} baud (format={args.format})...")
    print("Press Ctrl+C to stop.\n")
    print_table_header()

    transport = SerialTransport(port=args.port, baudrate=args.baud, timeout=0.1)

    try:
        transport.open()
        if args.format == "text":
            decoder = TextDecoder()
            while True:
                line = transport.readline()
                if not line:
                    continue
                parsed = decoder.parse_line(line)
                if parsed.kind == "frame" and parsed.frame:
                    print_frame_row(parsed.frame)
                    if csv_exp:
                        csv_exp.write_frame(parsed.frame)
                    if jsonl_exp:
                        jsonl_exp.write_frame(parsed.frame)
                elif parsed.kind == "warn":
                    ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                    print(f"{ts_str}WARN: {parsed.data.get('message', parsed.raw)}")
                elif parsed.kind == "tx_done":
                    ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                    flags = ",".join(parsed.data.get("flags", [])) or "none"
                    print(f"{ts_str}TX_DONE: bytes={parsed.data.get('bytes')} flags={flags}")
        else:
            # Events mode (COBS binary / 8-byte LE event words)
            cobs_parser = CobsParser()
            ev_decoder = EventDecoder()
            assembler = FrameAssembler()

            while True:
                chunk = transport.read(64)
                if not chunk:
                    continue
                for pkt_type, seq, payload in cobs_parser.feed(chunk):
                    if pkt_type == PacketType.EVENTS:
                        for ev in ev_decoder.decode_bytes(payload):
                            for frame in assembler.feed_event(ev):
                                print_frame_row(frame)
                                if csv_exp:
                                    csv_exp.write_frame(frame)
                                if jsonl_exp:
                                    jsonl_exp.write_frame(frame)

    except KeyboardInterrupt:
        print("\nSniff stopped by user.")
    finally:
        transport.close()
        if csv_exp:
            csv_exp.close()
        if jsonl_exp:
            jsonl_exp.close()

    return 0


# ---- Subcommand: send -------------------------------------------------------


def cmd_send(args: argparse.Namespace) -> int:
    # 1. Build request frame
    try:
        req_frame = build_request(
            slave=args.slave,
            fc=args.fc,
            addr=args.addr,
            count=args.count,
            value=args.value,
        )
    except Exception as e:
        print(f"Error building request: {e}", file=sys.stderr)
        return 1

    req_pdu = decode_pdu(req_frame[1:-2], is_response=False)
    print(f"TX Frame: [{req_frame.hex(' ').upper()}] ({req_pdu.summary()})")

    t35_s = calc_t35_seconds(args.baud, args.parity, args.stopbits)
    # Give a slight margin for serial driver jitter (min 2 ms)
    inter_char_timeout = max(t35_s * 1.5, 0.002)

    transport = SerialTransport(
        port=args.port,
        baudrate=args.baud,
        parity=args.parity,
        stopbits=args.stopbits,
        timeout=inter_char_timeout,
    )

    try:
        transport.open()
        # Flush any stale input
        while transport.read(256):
            pass

        t_send = time.perf_counter()
        transport.write(req_frame)
        transport.flush()

        # Wait for first response byte up to args.timeout
        t_deadline = t_send + args.timeout
        rsp_buf = bytearray()
        first_byte_time = None

        while time.perf_counter() < t_deadline:
            b = transport.read(1)
            if b:
                first_byte_time = time.perf_counter()
                rsp_buf.extend(b)
                break

        if not rsp_buf:
            print(f"No response received from slave within {args.timeout:.3f}s.", file=sys.stderr)
            return 1

        # Read remainder of frame until silence >= t3.5
        while True:
            chunk = transport.read(64)
            if not chunk:
                # Silence timeout hit -> end of frame
                break
            rsp_buf.extend(chunk)

        t_end = time.perf_counter()
        rsp_ms = ((first_byte_time or t_end) - t_send) * 1000.0

        raw_rsp = bytes(rsp_buf)
        crc_ok = check_crc(raw_rsp)
        crc_str = "OK" if crc_ok else "BAD"

        print(f"RX Frame: [{raw_rsp.hex(' ').upper()}] in {rsp_ms:.2f}ms (CRC: {crc_str})")

        if not crc_ok:
            print("ERROR: Response failed CRC verification!", file=sys.stderr)
            return 2

        if len(raw_rsp) >= 3:
            slave = raw_rsp[0]
            rsp_pdu = decode_pdu(raw_rsp[1:-2], is_response=True)
            print(f"Decoded:  Slave {slave} -> {rsp_pdu.summary()}")
            if rsp_pdu.is_exception:
                print(f"Slave reported exception: {rsp_pdu.summary()}", file=sys.stderr)
                return 3
        else:
            print(f"Response too short ({len(raw_rsp)} bytes)", file=sys.stderr)
            return 4

    finally:
        transport.close()

    return 0


# ---- Subcommand: replay -----------------------------------------------------


def cmd_replay(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        print(f"Error: file not found: {path}", file=sys.stderr)
        return 1

    csv_exp = CsvExporter(args.csv) if args.csv else None
    jsonl_exp = JsonlExporter(args.jsonl) if args.jsonl else None

    # Detect format if auto
    fmt = args.format
    if fmt == "auto":
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        fmt = "events"
        for line in lines:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if (
                s.startswith("[")
                or s.startswith("==")
                or s.startswith("STATUS")
                or s.startswith("RTUtap")
                or "len=" in s
            ):
                fmt = "text"
                break
            if len(s) == 16:
                try:
                    int(s, 16)
                    fmt = "events"
                    break
                except ValueError:
                    pass

    print(f"Replaying {path.name} (detected format: {fmt})...\n")
    print_table_header()

    frame_count = 0
    bad_crc_count = 0
    req_count = 0
    rsp_count = 0

    if fmt == "text":
        decoder = TextDecoder()
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        for line in lines:
            parsed = decoder.parse_line(line)
            if parsed.kind == "frame" and parsed.frame:
                frame_count += 1
                if not parsed.frame.crc_ok:
                    bad_crc_count += 1
                if parsed.frame.response_time_us is not None or parsed.frame.direction == Direction.RSP:
                    rsp_count += 1
                else:
                    req_count += 1

                print_frame_row(parsed.frame)
                if csv_exp:
                    csv_exp.write_frame(parsed.frame)
                if jsonl_exp:
                    jsonl_exp.write_frame(parsed.frame)
            elif parsed.kind == "warn":
                ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                print(f"{ts_str}WARN: {parsed.data.get('message', parsed.raw)}")
            elif parsed.kind == "tx_done":
                ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                flags = ",".join(parsed.data.get("flags", [])) or "none"
                print(f"{ts_str}TX_DONE: bytes={parsed.data.get('bytes')} flags={flags}")

    else:
        # Hex events file or binary dump
        ev_decoder = EventDecoder()
        assembler = FrameAssembler()
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        for ev in ev_decoder.decode_hex_lines(lines):
            for frame in assembler.feed_event(ev):
                frame_count += 1
                if not frame.crc_ok:
                    bad_crc_count += 1
                if frame.response_time_us is not None or frame.direction == Direction.RSP:
                    rsp_count += 1
                else:
                    req_count += 1

                print_frame_row(frame)
                if csv_exp:
                    csv_exp.write_frame(frame)
                if jsonl_exp:
                    jsonl_exp.write_frame(frame)

    if csv_exp:
        csv_exp.close()
    if jsonl_exp:
        jsonl_exp.close()

    print("\n" + "=" * 50)
    print(
        f"Replay complete: {frame_count} frames ({req_count} requests, {rsp_count} responses, {bad_crc_count} bad CRC)"
    )
    if args.csv:
        print(f"Exported CSV: {args.csv}")
    if args.jsonl:
        print(f"Exported JSONL: {args.jsonl}")

    return 0


# ---- Parser setup -----------------------------------------------------------


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rtutap",
        description="RTUtap Modbus RTU bus analyzer & USB-RS485 adapter host tool.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Subcommand: sniff
    p_sniff = sub.add_parser("sniff", help="Sniff live Modbus traffic from device")
    p_sniff.add_argument("--port", required=True, help="Serial port (e.g. COM17, /dev/ttyUSB0, loop://)")
    p_sniff.add_argument("--baud", type=int, default=115200, help="Baud rate (default: 115200 for text monitor)")
    p_sniff.add_argument(
        "--format",
        choices=["text", "events"],
        default="text",
        help="Input format: 'text' (firmware console) or 'events' (COBS binary)",
    )
    p_sniff.add_argument("--csv", help="Export frames to CSV file")
    p_sniff.add_argument("--jsonl", help="Export frames to JSON Lines file")
    p_sniff.set_defaults(func=cmd_sniff)

    # Subcommand: send
    p_send = sub.add_parser("send", help="Send a Modbus RTU request frame in ADAPTER mode")
    p_send.add_argument("--port", required=True, help="Serial port (e.g. COM17, loop://)")
    p_send.add_argument("--baud", type=int, default=9600, help="Baud rate on RS-485 bus (default: 9600)")
    p_send.add_argument("--parity", choices=["N", "E", "O"], default="E", help="Parity (default: E)")
    p_send.add_argument("--stopbits", type=int, choices=[1, 2], default=1, help="Stop bits (default: 1)")
    p_send.add_argument("--slave", type=int, default=1, help="Slave address (1..247, default: 1)")
    p_send.add_argument("--fc", type=int, default=3, help="Function code (1, 2, 3, 4, 5, 6, 15, 16, default: 3)")
    p_send.add_argument("--addr", type=int, default=0, help="Register/coil address (default: 0)")
    p_send.add_argument("--count", type=int, default=1, help="Quantity of registers/coils (default: 1)")
    p_send.add_argument("--value", type=int, help="Single value for FC 05 or FC 06")
    p_send.add_argument(
        "--timeout",
        type=float,
        default=1.0,
        help="Response timeout in seconds (default: 1.0)",
    )
    p_send.set_defaults(func=cmd_send)

    # Subcommand: replay
    p_replay = sub.add_parser("replay", help="Replay a captured text log or simulation dump")
    p_replay.add_argument("file", help="Log or dump file path")
    p_replay.add_argument(
        "--format",
        choices=["auto", "text", "events"],
        default="auto",
        help="File format (default: auto)",
    )
    p_replay.add_argument("--csv", help="Export frames to CSV file")
    p_replay.add_argument("--jsonl", help="Export frames to JSON Lines file")
    p_replay.set_defaults(func=cmd_replay)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
