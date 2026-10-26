"""Frame assembly, Modbus ADU representation, and request/response pairing."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Generator, Sequence
from rtutap.crc import check_crc, crc16
from rtutap.events import (
    BYTE_FLAG_BREAK,
    BYTE_FLAG_FRAMING_ERR,
    BYTE_FLAG_GAP_VIOLATION_BEFORE,
    BYTE_FLAG_OWN_TX,
    BYTE_FLAG_PARITY_ERR,
    EOF_FLAG_ANY_FRAMING_ERR,
    EOF_FLAG_ANY_PARITY_ERR,
    EOF_FLAG_CRC_OK,
    EOF_FLAG_GAP_VIOLATION,
    EOF_FLAG_OVERFLOW_IN_FRAME,
    EOF_FLAG_TOO_LONG,
    EOF_FLAG_TOO_SHORT,
    Event,
    EventType,
)
from rtutap.modbus import ModbusPDU, decode_pdu


class Direction(str, Enum):
    REQ = "REQ"
    RSP = "RSP"
    TX = "TX"
    RX = "RX"
    UNKNOWN = "?"


@dataclass
class ModbusFrame:
    """Complete assembled Modbus RTU frame with timing and protocol metadata."""

    data: bytes  # Full frame (slave + PDU + CRC)
    sof_us: int  # Start of frame timestamp (µs)
    eof_us: int  # End of frame timestamp (µs)
    crc_ok: bool
    is_tx: bool = False
    direction: Direction = Direction.UNKNOWN
    pdu: ModbusPDU | None = None
    response_time_us: int | None = None  # Valid for responses (response.sof_us - request.eof_us)
    warnings: list[str] = field(default_factory=list)

    @property
    def slave(self) -> int:
        return self.data[0] if len(self.data) >= 1 else 0

    @property
    def fc(self) -> int:
        return self.data[1] if len(self.data) >= 2 else 0

    @property
    def response_time_ms(self) -> float | None:
        return self.response_time_us / 1000.0 if self.response_time_us is not None else None

    @property
    def summary(self) -> str:
        if self.pdu:
            return self.pdu.summary()
        return self.data.hex().upper()


class PairingEngine:
    """Pairs Modbus RTU requests with responses and infers direction."""

    def __init__(self, max_response_us: int = 1_000_000, echo_response_us: int = 200_000) -> None:
        self.max_response_us = max_response_us
        self.echo_response_us = echo_response_us
        self._pending_req: ModbusFrame | None = None

    def reset(self) -> None:
        self._pending_req = None

    def process(self, frame: ModbusFrame) -> ModbusFrame:
        """Process a frame: detect request vs response, pair, compute response time."""
        if not frame.crc_ok or len(frame.data) < 4:
            # Bad CRC or too short frame cannot be paired safely
            self._pending_req = None
            if frame.is_tx:
                frame.direction = Direction.TX
            return frame

        addr = frame.slave
        fc = frame.fc

        is_rsp = False
        if (
            self._pending_req is not None
            and addr == self._pending_req.slave
            and addr != 0
            and (fc == self._pending_req.fc or fc == (self._pending_req.fc | 0x80))
            and frame.sof_us >= self._pending_req.eof_us
        ):
            gap_us = frame.sof_us - self._pending_req.eof_us
            is_echo = frame.data == self._pending_req.data
            threshold = self.echo_response_us if is_echo else self.max_response_us
            if gap_us <= threshold:
                is_rsp = True
                frame.direction = Direction.RSP
                frame.response_time_us = gap_us
                self._pending_req = None  # Matched: request resolved

        if not is_rsp:
            # Not a response to the stored request
            frame.direction = Direction.REQ
            # PDU decoded as request
            frame.pdu = decode_pdu(frame.data[1:-2], is_response=False)
            self._pending_req = frame
        else:
            # Decode PDU as response
            frame.pdu = decode_pdu(frame.data[1:-2], is_response=True)

        if frame.is_tx:
            frame.direction = Direction.TX

        return frame


class FrameAssembler:
    """Assembles hardware events into ModbusFrames and pairs them."""

    def __init__(self) -> None:
        self.pairing = PairingEngine()
        self.current_bytes: list[int] = []
        self.current_flags: list[int] = []
        self.current_ts: list[int] = []
        self.in_frame = False
        self.sof_us = 0
        self.own_all = True
        self.own_any = False
        self.stream_errors = 0
        self.dropped_events = 0
        self.line_low_long = False

    def reset(self) -> None:
        self.pairing.reset()
        self.current_bytes.clear()
        self.current_flags.clear()
        self.current_ts.clear()
        self.in_frame = False
        self.sof_us = 0
        self.own_all = True
        self.own_any = False
        self.stream_errors = 0

    def feed_event(self, ev: Event) -> Generator[ModbusFrame, None, None]:
        """Feed a single Event and yield any completed ModbusFrames."""
        if ev.event_type == EventType.SOF:
            if self.in_frame:
                self.stream_errors += 1
            self.in_frame = True
            self.current_bytes.clear()
            self.current_flags.clear()
            self.current_ts.clear()
            self.sof_us = ev.abs_us
            self.own_all = True
            self.own_any = False

        elif ev.event_type == EventType.BYTE:
            if not self.in_frame:
                self.stream_errors += 1
                return
            b = ev.byte_value
            self.current_bytes.append(b)
            self.current_flags.append(ev.flags)
            self.current_ts.append(ev.abs_us)
            if ev.flags & BYTE_FLAG_OWN_TX:
                self.own_any = True
            else:
                self.own_all = False

        elif ev.event_type == EventType.EOF:
            if not self.in_frame:
                self.stream_errors += 1
                return
            self.in_frame = False
            raw_bytes = bytes(self.current_bytes)
            crc_ok = ev.crc_ok if ev.is_valid else check_crc(raw_bytes)
            is_tx = self.own_all if self.current_bytes else False

            warnings: list[str] = []
            if ev.flags & EOF_FLAG_GAP_VIOLATION:
                warnings.append("gap violation (silence between t1.5 and t3.5)")
            if ev.flags & EOF_FLAG_ANY_PARITY_ERR:
                warnings.append("parity error in frame")
            if ev.flags & EOF_FLAG_ANY_FRAMING_ERR:
                warnings.append("framing error in frame")
            if ev.flags & EOF_FLAG_TOO_SHORT:
                warnings.append("frame too short (< 4 bytes)")
            if ev.flags & EOF_FLAG_TOO_LONG:
                warnings.append("frame too long (> 256 bytes)")
            if ev.flags & EOF_FLAG_OVERFLOW_IN_FRAME:
                warnings.append("overflow in frame (dropped events)")

            frame = ModbusFrame(
                data=raw_bytes,
                sof_us=self.sof_us,
                eof_us=ev.abs_us,
                crc_ok=crc_ok,
                is_tx=is_tx,
                warnings=warnings,
            )
            # Process pairing & decode PDU
            paired_frame = self.pairing.process(frame)
            yield paired_frame

        elif ev.event_type == EventType.OVERFLOW:
            self.dropped_events += ev.lost_events

