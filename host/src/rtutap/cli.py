"""Command Line Interface for RTUtap."""

import argparse
from pathlib import Path
import sys
import time
from typing import Any, Sequence
import serial
from rtutap.analyze import analyze_logic_csv, print_analysis_table
from rtutap.cobs import CobsParser, PacketType
from rtutap.crc import check_crc
from rtutap.events import EventDecoder
from rtutap.export import CsvExporter, JsonlExporter
from rtutap.frame import Direction, FrameAssembler, ModbusFrame
from rtutap.modbus import build_request, decode_pdu
from rtutap.stats import SessionStats
from rtutap.text_decoder import TextDecoder
from rtutap.transport import Transport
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


def find_port(desired_port: str | None = None) -> str | None:
    """Find a serial port by name or locate RTUtap device by VID:PID / description."""
    if not desired_port:
        desired_port = ""

    if "://" in desired_port:
        return desired_port

    import serial.tools.list_ports

    try:
        ports = list(serial.tools.list_ports.comports())
    except Exception:
        ports = []

    if not ports:
        return desired_port if desired_port else None

    # 1. Exact match on device name (case-insensitive)
    if desired_port:
        d_upper = desired_port.upper()
        for p in ports:
            if getattr(p, "device", "").upper() == d_upper:
                return p.device

    # 2. Check for RTUtap USB CDC (0xCAFE:0x4001)
    for p in ports:
        if getattr(p, "vid", None) == 0xCAFE and getattr(p, "pid", None) == 0x4001:
            return p.device

    # A port that was NAMED but does not exist falls back to the RTUtap USB device only (the COM number follows the device, so it can change after a replug);
    # never to the DAP-Link or any other port: `send` on the wrong port would put a frame on a bus nobody asked for (review 2026-10-26).
    if desired_port:
        return desired_port

    # 3. No port given: DAP-Link UART0 (0xCAFE:0x1001), then a description containing RTUtap
    for p in ports:
        if getattr(p, "vid", None) == 0xCAFE and getattr(p, "pid", None) == 0x1001:
            return p.device
    for p in ports:
        if "RTUTAP" in (getattr(p, "description", None) or "").upper():
            return p.device

    return desired_port if desired_port else None


def send_bus_cfg(
    transport: Any,
    baud: int,
    parity: str = "E",
    stop: int = 1,
    timeout: float = 1.0,
) -> tuple[bool, str]:
    """Send @CFG <baud> <N|E|O> <1|2> to firmware and wait for CFG OK / CFG ERR reply."""
    cmd = f"@CFG {baud} {parity.upper()} {stop}\n"
    transport.write(cmd.encode("ascii"))
    transport.flush()

    t_deadline = time.perf_counter() + timeout
    while time.perf_counter() < t_deadline:
        line = transport.readline()
        if not line:
            continue
        line_clean = line.strip()
        if line_clean.startswith("CFG OK"):
            return True, line_clean
        if line_clean.startswith("CFG ERR"):
            return False, line_clean

    return False, f"CFG ERR: No response from firmware to '@CFG {baud} {parity} {stop}' within {timeout:.1f}s"


# ---- Subcommand: ports ------------------------------------------------------


def cmd_ports(args: argparse.Namespace) -> int:
    import serial.tools.list_ports

    ports = list(serial.tools.list_ports.comports())
    if not ports:
        print("No serial ports found.")
        return 0

    ports.sort(key=lambda p: getattr(p, "device", ""))

    print(f"{'Port':<8} {'VID:PID':<10} {'Serial Number':<34} {'Description':<38} {'Match'}")
    print("-" * 105)

    for p in ports:
        device = getattr(p, "device", "-")
        vid = getattr(p, "vid", None)
        pid = getattr(p, "pid", None)
        vid_pid = f"{vid:04X}:{pid:04X}" if (vid is not None and pid is not None) else "-"
        serial_no = getattr(p, "serial_number", None) or "-"
        desc = getattr(p, "description", None) or "-"

        match_str = ""
        if vid == 0xCAFE and pid == 0x4001:
            match_str = "<- RTUtap (USB CDC)"
        elif vid == 0xCAFE and pid == 0x1001:
            match_str = "<- DAP-Link (UART0)"
        elif "RTUTAP" in desc.upper():
            match_str = "<- RTUtap"
        elif "CMSIS-DAP" in desc.upper() or "DAPLINK" in desc.upper():
            match_str = "<- DAP-Link"

        print(f"{device:<8} {vid_pid:<10} {serial_no:<34} {desc:<38} {match_str}")

    return 0


def check_keyboard_stats(stats: SessionStats) -> None:
    """Check non-blockingly if user pressed 's' or '?' to request stats summary."""
    try:
        if sys.stdin.isatty():
            if sys.platform == "win32":
                import msvcrt
                while msvcrt.kbhit():
                    ch = msvcrt.getch()
                    if ch in (b"s", b"S", b"?"):
                        stats.print_summary()
            else:
                import select
                r, _, _ = select.select([sys.stdin], [], [], 0)
                if r:
                    line = sys.stdin.readline()
                    if line.strip().lower() in ("s", "?"):
                        stats.print_summary()
    except Exception:
        pass


# ---- Subcommand: sniff ------------------------------------------------------


def cmd_sniff(args: argparse.Namespace) -> int:
    csv_exp = CsvExporter(args.csv) if args.csv else None
    jsonl_exp = JsonlExporter(args.jsonl) if args.jsonl else None

    bus_baud = getattr(args, "bus_baud", None) or args.baud
    bus_parity = getattr(args, "bus_parity", "E")
    bus_stop = getattr(args, "bus_stop", 1)
    stats = SessionStats(baud=bus_baud, parity=bus_parity, stopbits=bus_stop)

    print(f"Connecting to {args.port} at {args.baud} baud (format={args.format})...")
    print("Press Ctrl+C to stop (or press 's' for on-demand summary).\n")
    print_table_header()

    target_port = find_port(args.port) or args.port
    transport = SerialTransport(port=target_port, baudrate=args.baud, timeout=0.1)

    try:
        transport.open()
        if getattr(args, "bus_baud", None):
            ok, reply = send_bus_cfg(transport, args.bus_baud, args.bus_parity, args.bus_stop)
            print(f"Bus configuration: {reply}")
            if not ok:
                return 1
    except (serial.SerialException, OSError) as e:
        print(f"Error opening port {target_port}: {e}", file=sys.stderr)
        return 1

    decoder = TextDecoder()
    cobs_parser = CobsParser()
    ev_decoder = EventDecoder()
    assembler = FrameAssembler()

    try:
        while True:
            try:
                check_keyboard_stats(stats)
                if args.format == "text":
                    line = transport.readline()
                    if not line:
                        continue
                    parsed = decoder.parse_line(line)
                    if parsed.kind == "frame" and parsed.frame:
                        print_frame_row(parsed.frame)
                        stats.record_frame(parsed.frame)
                        if csv_exp:
                            csv_exp.write_frame(parsed.frame)
                        if jsonl_exp:
                            jsonl_exp.write_frame(parsed.frame)
                    elif parsed.kind == "warn":
                        stats.record_warning_text(parsed.data.get("message", parsed.raw))
                        ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                        print(f"{ts_str}WARN: {parsed.data.get('message', parsed.raw)}")
                    elif parsed.kind == "banner" and (parsed.raw.startswith("BUS CONFIG") or parsed.raw.startswith("== mode")):
                        print(f"[device] {parsed.raw}")      # the effective bus configuration: a stale one from an earlier ADAPTER session is visible at once
                    elif parsed.kind == "tx_done":
                        ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                        flags = ",".join(parsed.data.get("flags", [])) or "none"
                        print(f"{ts_str}TX_DONE: bytes={parsed.data.get('bytes')} flags={flags}")
                else:
                    chunk = transport.read(64)
                    if not chunk:
                        continue
                    for pkt_type, seq, payload in cobs_parser.feed(chunk):
                        if pkt_type == PacketType.EVENTS:
                            for ev in ev_decoder.decode_bytes(payload):
                                for frame in assembler.feed_event(ev):
                                    print_frame_row(frame)
                                    stats.record_frame(frame)
                                    if csv_exp:
                                        csv_exp.write_frame(frame)
                                    if jsonl_exp:
                                        jsonl_exp.write_frame(frame)

            except (serial.SerialException, OSError) as err:
                print(f"\n[DISCONNECTED] Port {transport.port} lost ({err}). Waiting for reconnect...")
                if csv_exp:
                    csv_exp.write_gap_marker("DISCONNECTED")
                if jsonl_exp:
                    jsonl_exp.write_gap_marker("DISCONNECTED")

                transport.close()
                # Reconnection polling loop
                reconnected = False
                while not reconnected:
                    time.sleep(0.5)
                    cand_port = find_port(args.port)
                    if cand_port:
                        try:
                            transport.port = cand_port
                            transport.open()
                            print(f"[RECONNECTED] Port {cand_port} restored.")
                            if getattr(args, "bus_baud", None):
                                ok, reply = send_bus_cfg(transport, args.bus_baud, args.bus_parity, args.bus_stop)
                                print(f"Bus configuration: {reply}")
                            reconnected = True
                        except (serial.SerialException, OSError):
                            continue
    except KeyboardInterrupt:
        print("\nSniff stopped by user.")
    finally:
        transport.close()
        if csv_exp:
            csv_exp.close()
        if jsonl_exp:
            jsonl_exp.close()
        stats.print_summary()
        if getattr(args, "summary_json", None):
            try:
                stats.save_json(args.summary_json)
                print(f"Summary JSON written to: {args.summary_json}")
            except Exception as e:
                print(f"Error writing summary JSON to {args.summary_json}: {e}", file=sys.stderr)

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

    target_port = find_port(args.port) or args.port
    transport = SerialTransport(
        port=target_port,
        baudrate=args.baud,
        parity=args.parity,
        stopbits=args.stopbits,
        timeout=inter_char_timeout,
    )

    t_start = time.perf_counter()
    while True:
        try:
            cand = find_port(args.port) or args.port
            transport.port = cand
            transport.open()
            break
        except (serial.SerialException, OSError) as e:
            if time.perf_counter() - t_start > args.timeout:
                print(f"Error opening port {target_port}: {e}", file=sys.stderr)
                return 1
            time.sleep(0.2)

    try:
        # Flush any stale input
        try:
            while transport.read(256):
                pass
        except (serial.SerialException, OSError):
            pass

        t_send = time.perf_counter()
        try:
            transport.write(req_frame)
            transport.flush()
        except (serial.SerialException, OSError) as e:
            print(f"Communication error on {transport.port}: {e}", file=sys.stderr)
            return 1

        # Wait for first response byte up to args.timeout
        t_deadline = t_send + args.timeout
        rsp_buf = bytearray()
        first_byte_time = None

        while time.perf_counter() < t_deadline:
            try:
                b = transport.read(1)
            except (serial.SerialException, OSError) as e:
                print(f"Communication error during read: {e}", file=sys.stderr)
                return 1
            if b:
                first_byte_time = time.perf_counter()
                rsp_buf.extend(b)
                break

        if not rsp_buf:
            print(f"No response received from slave within {args.timeout:.3f}s.", file=sys.stderr)
            return 1

        # Read remainder of frame until silence >= t3.5
        while True:
            try:
                chunk = transport.read(64)
            except (serial.SerialException, OSError) as e:
                print(f"Communication error during frame reception: {e}", file=sys.stderr)
                return 1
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
    if not path.is_file():
        print(f"Error: File not found: {args.file}", file=sys.stderr)
        return 1

    fmt = args.format
    if fmt == "auto":
        # Auto-detect: if starts with '#' or '[' it's text; if binary or contains 0x00 it's events
        try:
            with open(path, "rb") as f:
                head = f.read(4096)
            # Find first non-empty, non-comment line
            non_empty = [line.strip() for line in head.split(b"\n") if line.strip() and not line.strip().startswith(b"#")]
            first_sig = non_empty[0] if non_empty else b""
            if first_sig.startswith(b"[") or b"len=" in head or b"INFO" in head or b"RTUtap" in head:
                fmt = "text"
            else:
                fmt = "events"
        except Exception:
            fmt = "text"

    print(f"Replaying {path.name} (detected format: {fmt})...\n")
    print_table_header()

    csv_exp = CsvExporter(args.csv) if args.csv else None
    jsonl_exp = JsonlExporter(args.jsonl) if args.jsonl else None

    count = 0
    stats = SessionStats()
    transport = FileTransport(str(path))
    transport.open()

    try:
        if fmt == "text":
            decoder = TextDecoder()
            while True:
                line = transport.readline()
                if not line:
                    break
                parsed = decoder.parse_line(line)
                if parsed.kind == "frame" and parsed.frame:
                    print_frame_row(parsed.frame)
                    stats.record_frame(parsed.frame)
                    count += 1
                    if csv_exp:
                        csv_exp.write_frame(parsed.frame)
                    if jsonl_exp:
                        jsonl_exp.write_frame(parsed.frame)
                elif parsed.kind == "warn":
                    stats.record_warning_text(parsed.data.get("message", parsed.raw))
                    ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                    print(f"{ts_str}WARN: {parsed.data.get('message', parsed.raw)}")
                elif parsed.kind == "tx_done":
                    ts_str = f"[{parsed.timestamp_s:12.6f}] " if parsed.timestamp_s is not None else ""
                    flags = ",".join(parsed.data.get("flags", [])) or "none"
                    print(f"{ts_str}TX_DONE: bytes={parsed.data.get('bytes')} flags={flags}")
        else:
            # Events mode
            cobs_parser = CobsParser()
            ev_decoder = EventDecoder()
            assembler = FrameAssembler()

            while True:
                chunk = transport.read(64)
                if not chunk:
                    break
                for pkt_type, seq, payload in cobs_parser.feed(chunk):
                    if pkt_type == PacketType.EVENTS:
                        for ev in ev_decoder.decode_bytes(payload):
                            for frame in assembler.feed_event(ev):
                                print_frame_row(frame)
                                stats.record_frame(frame)
                                count += 1
                                if csv_exp:
                                    csv_exp.write_frame(frame)
                                if jsonl_exp:
                                    jsonl_exp.write_frame(frame)
    finally:
        transport.close()
        if csv_exp:
            csv_exp.close()
        if jsonl_exp:
            jsonl_exp.close()

    print(f"\nReplay complete: {count} frames processed.")
    stats.print_summary()
    if getattr(args, "summary_json", None):
        try:
            stats.save_json(args.summary_json)
            print(f"Summary JSON written to: {args.summary_json}")
        except Exception as e:
            print(f"Error writing summary JSON to {args.summary_json}: {e}", file=sys.stderr)
    return 0


# ---- Subcommand: analyze ----------------------------------------------------


def cmd_analyze(args: argparse.Namespace) -> int:
    try:
        frames, stats = analyze_logic_csv(
            csv_path=args.csv_file,
            tx_ch=args.tx,
            de_ch=args.de,
            rx_ch=args.rx,
            baud=args.baud,
            parity=args.parity,
            stop=args.stop,
        )
    except Exception as e:
        print(f"Error analyzing CSV capture {args.csv_file}: {e}", file=sys.stderr)
        return 1

    print(f"Decoded {len(frames)} frames from {args.csv_file}:\n")
    print_analysis_table(frames)
    stats.print_summary()

    if getattr(args, "summary_json", None):
        try:
            stats.save_json(args.summary_json)
            print(f"Summary JSON written to: {args.summary_json}")
        except Exception as e:
            print(f"Error writing summary JSON to {args.summary_json}: {e}", file=sys.stderr)
            return 1

    return 0


# ---- Parser setup -----------------------------------------------------------


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rtutap",
        description="RTUtap Modbus RTU bus analyzer & USB-RS485 adapter host tool.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Subcommand: ports
    p_ports = sub.add_parser("ports", help="List serial ports and detect RTUtap devices")
    p_ports.set_defaults(func=cmd_ports)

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
    p_sniff.add_argument("--bus-baud", type=int, help="Configure bus baud rate via @CFG command (e.g. 9600, 19200)")
    p_sniff.add_argument("--bus-parity", choices=["N", "E", "O"], default="E", help="Bus parity for @CFG (default: E)")
    p_sniff.add_argument("--bus-stop", type=int, choices=[1, 2], default=1, help="Bus stop bits for @CFG (default: 1)")
    p_sniff.add_argument("--csv", help="Export frames to CSV file")
    p_sniff.add_argument("--jsonl", help="Export frames to JSON Lines file")
    p_sniff.add_argument("--summary-json", help="Export session summary to JSON file")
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
    p_replay.add_argument("--summary-json", help="Export session summary to JSON file")
    p_replay.set_defaults(func=cmd_replay)

    # Subcommand: analyze
    p_analyze = sub.add_parser("analyze", help="Decode a Saleae logic-analyzer CSV capture")
    p_analyze.add_argument("csv_file", help="Path to Saleae CSV file (Time [s], Channels 0..N)")
    p_analyze.add_argument("--tx", type=int, required=True, help="Channel number for TX signal")
    p_analyze.add_argument("--de", type=int, help="Channel number for DE signal (optional)")
    p_analyze.add_argument("--rx", type=int, help="Channel number for RX signal (optional)")
    p_analyze.add_argument("--baud", type=int, default=9600, help="RS-485 baud rate (default: 9600)")
    p_analyze.add_argument("--parity", choices=["N", "E", "O"], default="E", help="Parity (default: E)")
    p_analyze.add_argument("--stop", type=int, choices=[1, 2], default=1, help="Stop bits (default: 1)")
    p_analyze.add_argument("--summary-json", help="Export session summary to JSON file")
    p_analyze.set_defaults(func=cmd_analyze)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
