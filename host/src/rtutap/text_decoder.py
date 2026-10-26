"""Text monitor decoder for RTUtap firmware console output on UART0/COM17.

Parses text output from:
  - platform/ag32/rtutap_sniff/src/rtutap_fmt.c
  - platform/ag32/rtutap_sniff/src/main.c

Supported line formats and firmware citations:
  1. Frame line:
     rtutap_fmt.c:95
     Format: [12.345678] len=8 [got=6] CRC=OK|BAD [TX|TX?] [ERR=par,gap...] [rsp=+20.318ms] [gap=+...ms]  01 03 00 00 00 01 84 0A
  2. WARN gap violation:
     rtutap_fmt.c:107
     Format: [12.346913] WARN gap violation (silence between t1.5 and t3.5 inside a frame)
  3. WARN OVERFLOW:
     rtutap_fmt.c:152
     Format: [12.350000] WARN OVERFLOW lost=17 sat=0|1
  4. TX_DONE:
     rtutap_fmt.c:161
     Format: [12.345700] TX_DONE bytes=8 flags=none|collision,echo_missing,aborted,backed_off
  5. WARN line_low_long:
     main.c:245 (ts_note)
     Format: [timestamp] WARN line_low_long asserted ... / [timestamp] line_low_long cleared
  6. WARN console dropped lines:
     main.c:546
     Format: WARN console dropped lines=N
  7. STATUS lines:
     main.c:287-319 (print_status)
     Format: STATUS <key>=<value> / ADAPTER <key>=<value>
  8. Mode switch & device banner lines:
     main.c:226-232 (mode banner), main.c:499-506 (firmware banner)
     Format: == mode <name> ... == / RTUtap AG32 firmware ... / DEVICE_ID=... / SYSCLK=...
  9. SELFTEST verdict lines:
     main.c:339 (start), rtutap_selftest.c:75 (verdict)
     Format: SELFTEST start / SELFTEST PASS ... / SELFTEST FAIL ...
  10. Unknown lines:
     Never crashes; returns kind="unknown" and preserves the raw text.
"""

from dataclasses import dataclass, field
import re
from typing import Any, Generator, Sequence
from rtutap.crc import check_crc
from rtutap.frame import Direction, ModbusFrame
from rtutap.modbus import decode_pdu

# Regex for frame lines:
# Examples:
# [12.345678] len=8 CRC=OK  01 03 00 00 00 01 84 0A
# [12.366000] len=7 CRC=OK rsp=+20.318ms  01 03 02 12 34 B5 33
# [0.030175] len=8 CRC=OK TX gap=-  01 03 00 00 00 01 84 0A
# [0.059733] len=7 CRC=OK TX gap=+20.345ms  01 03 02 12 34 B5 33
# [12.346912] len=5 got=4 CRC=BAD TX? ERR=par,gap  01 03 02 00 05
RE_FRAME = re.compile(
    r"^\[(\d+\.\d{6})\]\s+"
    r"len=(\d+)"
    r"(?:\s+got=(\d+))?"
    r"\s+CRC=(OK|BAD)"
    r"(\s+TX\??)?"
    r"(?:\s+ERR=(\S+))?"
    r"(?:\s+rsp=\+([\d.]+)ms)?"
    r"(?:\s+gap=(\S+))?"
    r"\s\s+(.*)$"
)

# Regex for WARN lines with timestamp:
# [12.346913] WARN gap violation (silence between t1.5 and t3.5 inside a frame)
# [12.350000] WARN OVERFLOW lost=17 sat=0
# [12.345678] WARN line_low_long asserted ...
RE_WARN_TS = re.compile(r"^\[(\d+\.\d{6})\]\s+WARN\s+(.*)$")

# Regex for TX_DONE lines:
# [12.345700] TX_DONE bytes=8 flags=none
RE_TX_DONE = re.compile(r"^\[(\d+\.\d{6})\]\s+TX_DONE\s+bytes=(\d+)\s+flags=(\S+)$")

# Regex for plain WARN lines without timestamp:
# WARN console dropped lines=12
RE_WARN_PLAIN = re.compile(r"^WARN\s+(.*)$")

# Regex for STATUS lines:
# STATUS key=value
# ADAPTER key=value
RE_STATUS = re.compile(r"^(STATUS|ADAPTER)\s+(.*?)(?:=(.*))?$")

# Regex for mode banners:
# == mode SNIFF ... ==
# == phase SNIFF ... ==
RE_BANNER = re.compile(r"^==\s+(?:mode|phase)\s+(.*?)\s+==$")

# Regex for selftest lines:
# SELFTEST PASS ...
RE_SELFTEST = re.compile(r"^SELFTEST\s+(.*)$")


@dataclass
class ParsedLine:
    """Result of parsing a single text line from firmware console."""

    kind: str  # "frame", "warn", "tx_done", "status", "banner", "selftest", "unknown"
    raw: str
    timestamp_s: float | None = None
    frame: ModbusFrame | None = None
    data: dict[str, Any] = field(default_factory=dict)


class TextDecoder:
    """Parses text lines from the RTUtap firmware."""

    def __init__(self) -> None:
        self.line_count = 0
        self.frame_count = 0
        self.warn_count = 0
        self.unknown_count = 0

    def parse_line(self, line: str) -> ParsedLine:
        """Parse one line of text output. Never raises on invalid/unknown input."""
        self.line_count += 1
        s = line.rstrip("\r\n")

        # 1. Frame line check
        m_frame = RE_FRAME.match(s)
        if m_frame:
            self.frame_count += 1
            ts_str, len_str, got_str, crc_str, tx_str, err_str, rsp_str, gap_str, hex_bytes = m_frame.groups()
            ts_s = float(ts_str)
            sof_us = int(round(ts_s * 1_000_000))
            expected_len = int(len_str)
            got_len = int(got_str) if got_str else expected_len
            crc_ok = crc_str == "OK"
            is_tx = bool(tx_str and "TX" in tx_str)

            # Parse hex bytes
            hex_tokens = hex_bytes.split()
            byte_values: list[int] = []
            for tok in hex_tokens:
                if tok == "...":
                    break
                try:
                    byte_values.append(int(tok, 16))
                except ValueError:
                    pass
            raw_bytes = bytes(byte_values)

            warnings: list[str] = []
            if err_str:
                for err in err_str.split(","):
                    if err == "par":
                        warnings.append("parity error in frame")
                    elif err == "frm":
                        warnings.append("framing error in frame")
                    elif err == "gap":
                        warnings.append("gap violation (silence between t1.5 and t3.5)")
                    elif err == "short":
                        warnings.append("frame too short (< 4 bytes)")
                    elif err == "long":
                        warnings.append("frame too long (> 256 bytes)")
                    elif err == "ovf":
                        warnings.append("overflow in frame (dropped events)")

            rsp_time_us = None
            if rsp_str:
                rsp_time_us = int(round(float(rsp_str) * 1000.0))
            elif gap_str and gap_str != "-" and gap_str.startswith("+") and gap_str.endswith("ms"):
                try:
                    val_ms = float(gap_str[1:-2])
                    # In Phase 7a selftest log, responses have gap ~20ms, while cycle pauses have gap ~162ms
                    if val_ms <= 50.0:
                        rsp_time_us = int(round(val_ms * 1000.0))
                except ValueError:
                    pass

            # Direction inference from line text
            direction = Direction.UNKNOWN
            if is_tx:
                direction = Direction.TX
            elif rsp_time_us is not None:
                direction = Direction.RSP
            elif len(raw_bytes) >= 4:
                direction = Direction.REQ

            pdu = None
            if len(raw_bytes) >= 4:
                is_resp = (direction == Direction.RSP) or (rsp_time_us is not None)
                pdu = decode_pdu(raw_bytes[1:-2], is_response=is_resp)

            # Approximate EOF stamp if not known
            eof_us = sof_us + len(raw_bytes) * 1000

            frame = ModbusFrame(
                data=raw_bytes,
                sof_us=sof_us,
                eof_us=eof_us,
                crc_ok=crc_ok,
                is_tx=is_tx,
                direction=direction,
                pdu=pdu,
                response_time_us=rsp_time_us,
                warnings=warnings,
            )

            return ParsedLine(
                kind="frame",
                raw=s,
                timestamp_s=ts_s,
                frame=frame,
                data={
                    "len": expected_len,
                    "got": got_len,
                    "crc_ok": crc_ok,
                    "is_tx": is_tx,
                    "errors": err_str or "",
                    "rsp_ms": float(rsp_str) if rsp_str else None,
                },
            )

        # 2. WARN with timestamp
        m_warn_ts = RE_WARN_TS.match(s)
        if m_warn_ts:
            self.warn_count += 1
            ts_str, msg = m_warn_ts.groups()
            ts_s = float(ts_str)
            warn_type = "generic"
            if "gap violation" in msg:
                warn_type = "gap_violation"
            elif "OVERFLOW" in msg:
                warn_type = "overflow"
            elif "line_low_long" in msg:
                warn_type = "line_low_long"
            return ParsedLine(
                kind="warn",
                raw=s,
                timestamp_s=ts_s,
                data={"warn_type": warn_type, "message": msg},
            )

        # 3. TX_DONE
        m_txd = RE_TX_DONE.match(s)
        if m_txd:
            ts_str, bytes_str, flags_str = m_txd.groups()
            return ParsedLine(
                kind="tx_done",
                raw=s,
                timestamp_s=float(ts_str),
                data={
                    "bytes": int(bytes_str),
                    "flags": flags_str.split(",") if flags_str != "none" else [],
                },
            )

        # 4. Plain WARN
        m_warn_plain = RE_WARN_PLAIN.match(s)
        if m_warn_plain:
            self.warn_count += 1
            return ParsedLine(
                kind="warn",
                raw=s,
                data={"warn_type": "console", "message": m_warn_plain.group(1)},
            )

        # 5. STATUS / ADAPTER
        m_stat = RE_STATUS.match(s)
        if m_stat:
            prefix, key, val = m_stat.groups()
            return ParsedLine(
                kind="status",
                raw=s,
                data={"prefix": prefix, "key": key.strip(), "value": val.strip() if val else None},
            )

        # 6. Mode / phase banners
        m_banner = RE_BANNER.match(s)
        if m_banner:
            return ParsedLine(kind="banner", raw=s, data={"banner": m_banner.group(1)})

        # 7. SELFTEST verdict
        m_selftest = RE_SELFTEST.match(s)
        if m_selftest:
            return ParsedLine(kind="selftest", raw=s, data={"verdict": m_selftest.group(1)})

        # 8. Known informational headers
        if (
            s.startswith("RTUtap ")
            or s.startswith("DEVICE_ID=")
            or s.startswith("SYSCLK=")
            or s.startswith("VERSION=")
            or s.startswith("CLK_HZ=")
            or s.startswith("BAUDTEST")
            or s.startswith("BUS CONFIG")
        ):
            return ParsedLine(kind="banner", raw=s, data={"info": s})

        # 9. Line low long cleared (main.c:245)
        if "line_low_long cleared" in s:
            return ParsedLine(
                kind="warn",
                raw=s,
                data={"warn_type": "line_low_cleared", "message": s},
            )

        # 10. Fallback: unknown line (never crash)
        self.unknown_count += 1
        return ParsedLine(kind="unknown", raw=s)
