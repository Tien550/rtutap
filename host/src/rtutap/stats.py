"""Session statistics tracker and summary reporter for RTUtap."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import time
from typing import Any
from rtutap.frame import Direction, ModbusFrame


@dataclass
class SlaveStats:
    slave: int
    frames_seen: int = 0
    requests: int = 0
    responses: int = 0
    crc_errors: int = 0
    exceptions: int = 0
    gap_violations: int = 0
    response_times_ms: list[float] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        rt_min, rt_avg, rt_max, rt_p95 = self.get_response_time_metrics()
        return {
            "slave": self.slave,
            "frames_seen": self.frames_seen,
            "requests": self.requests,
            "responses": self.responses,
            "crc_errors": self.crc_errors,
            "exceptions": self.exceptions,
            "gap_violations": self.gap_violations,
            "response_time_ms": {
                "min": round(rt_min, 3) if rt_min is not None else None,
                "avg": round(rt_avg, 3) if rt_avg is not None else None,
                "max": round(rt_max, 3) if rt_max is not None else None,
                "p95": round(rt_p95, 3) if rt_p95 is not None else None,
            },
        }

    def get_response_time_metrics(self) -> tuple[float | None, float | None, float | None, float | None]:
        if not self.response_times_ms:
            return None, None, None, None
        s = sorted(self.response_times_ms)
        rt_min = s[0]
        rt_max = s[-1]
        rt_avg = sum(s) / float(len(s))
        idx = int(0.95 * (len(s) - 1))
        rt_p95 = s[idx]
        return rt_min, rt_avg, rt_max, rt_p95


class SessionStats:
    """Tracks session metrics across frames and generates ASCII tables / JSON output."""

    def __init__(self, baud: int = 9600, parity: str = "E", stopbits: int = 1) -> None:
        self.baud = baud
        self.parity = parity.upper()
        self.stopbits = stopbits
        self.char_bits = 1 + 8 + (0 if self.parity == "N" else 1) + self.stopbits
        self.char_time_s = float(self.char_bits) / float(self.baud)

        self.start_wall_time = time.perf_counter()
        self.end_wall_time: float | None = None
        self.explicit_duration_s: float | None = None
        self.first_frame_ts_s: float | None = None
        self.last_frame_ts_s: float | None = None

        self.total_frames = 0
        self.total_bytes = 0
        self.overflow_drops = 0
        self.line_low_long_episodes = 0

        self.slaves: dict[int, SlaveStats] = {}

    def get_slave(self, slave_addr: int) -> SlaveStats:
        if slave_addr not in self.slaves:
            self.slaves[slave_addr] = SlaveStats(slave=slave_addr)
        return self.slaves[slave_addr]

    def record_frame(self, frame: ModbusFrame) -> None:
        self.total_frames += 1
        byte_count = len(frame.data)
        self.total_bytes += byte_count

        ts_s = frame.sof_us / 1_000_000.0
        if self.first_frame_ts_s is None or ts_s < self.first_frame_ts_s:
            self.first_frame_ts_s = ts_s
        if self.last_frame_ts_s is None or ts_s > self.last_frame_ts_s:
            self.last_frame_ts_s = ts_s

        st = self.get_slave(frame.slave)
        st.frames_seen += 1

        if not frame.crc_ok:
            st.crc_errors += 1
        else:
            if frame.direction == Direction.REQ or (frame.direction == Direction.TX and frame.response_time_ms is None):
                st.requests += 1
            elif frame.direction == Direction.RSP or (frame.direction == Direction.TX and frame.response_time_ms is not None):
                st.responses += 1

            # Exception check: fc has bit 7 set (>= 0x80) or summary indicates exception
            if frame.fc >= 0x80 or "Exception" in frame.summary or (frame.pdu and getattr(frame.pdu, "is_exception", False)):
                st.exceptions += 1

            if frame.response_time_ms is not None:
                st.response_times_ms.append(frame.response_time_ms)

        # Check gap violation
        has_gap = any("gap" in w.lower() for w in frame.warnings)
        if has_gap:
            st.gap_violations += 1

        # Check warnings on frame
        for w in frame.warnings:
            self.record_warning_text(w)

    def record_warning_text(self, text: str) -> None:
        t_low = text.lower()
        if "line_low_long" in t_low or "bus held low" in t_low:
            self.line_low_long_episodes += 1
        elif "overflow" in t_low or "drop" in t_low:
            self.overflow_drops += 1

    def set_duration(self, duration_s: float) -> None:
        """Set explicit duration in seconds (useful for offline analysis / replay)."""
        self.explicit_duration_s = max(0.0, float(duration_s))

    def finish(self) -> None:
        if self.end_wall_time is None:
            self.end_wall_time = time.perf_counter()

    @property
    def duration_seconds(self) -> float:
        if self.explicit_duration_s is not None:
            return self.explicit_duration_s
        span = 0.0
        if self.first_frame_ts_s is not None and self.last_frame_ts_s is not None:
            span = max(0.0, self.last_frame_ts_s - self.first_frame_ts_s)
        wall_dur = 0.0
        if self.end_wall_time is not None:
            wall_dur = max(0.0, self.end_wall_time - self.start_wall_time)
        return max(span, wall_dur)

    @property
    def frames_per_second(self) -> float:
        dur = self.duration_seconds
        if dur > 0:
            return self.total_frames / dur
        return 0.0

    @property
    def bus_utilization_percent(self) -> float:
        dur = self.duration_seconds
        if dur > 0 and self.total_bytes > 0:
            active_time_s = self.total_bytes * self.char_time_s
            pct = (active_time_s / dur) * 100.0
            return min(pct, 100.0)
        return 0.0

    def to_dict(self) -> dict[str, Any]:
        self.finish()
        dur = self.duration_seconds
        fps = self.frames_per_second
        util = self.bus_utilization_percent

        slaves_dict = {}
        for s_addr in sorted(self.slaves.keys()):
            slaves_dict[str(s_addr)] = self.slaves[s_addr].to_dict()

        return {
            "duration_s": round(dur, 3),
            "total_frames": self.total_frames,
            "total_bytes": self.total_bytes,
            "frames_per_second": round(fps, 2),
            "bus_utilization_pct": round(util, 2),
            "overflow_drops": self.overflow_drops,
            "line_low_long_episodes": self.line_low_long_episodes,
            "baud": self.baud,
            "parity": self.parity,
            "stopbits": self.stopbits,
            "slaves": slaves_dict,
        }

    def save_json(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    def print_summary(self, file=None) -> None:
        if file is None:
            file = sys.stdout

        self.finish()
        dur = self.duration_seconds
        fps = self.frames_per_second
        util = self.bus_utilization_percent

        print("\n" + "=" * 105, file=file)
        print("                                  SESSION SUMMARY", file=file)
        print("=" * 105, file=file)
        print(
            f"Duration: {dur:8.3f} s | Total Frames: {self.total_frames:<5} ({fps:5.2f} fps) | "
            f"Bus Util: {util:5.2f}% | Drops: {self.overflow_drops:<3} | Line Low: {self.line_low_long_episodes}",
            file=file,
        )
        print("-" * 105, file=file)

        if not self.slaves:
            print("No Modbus traffic detected for any slave address.", file=file)
            print("=" * 105 + "\n", file=file)
            return

        print(
            f"{'SLV':<5} {'Frames':<7} {'Reqs':<6} {'Rsps':<6} {'CRC Err':<8} {'Excs':<6} {'Gaps':<6} "
            f"{'Rsp Min':<10} {'Rsp Avg':<10} {'Rsp Max':<10} {'Rsp P95':<10}",
            file=file,
        )
        print("-" * 105, file=file)

        for s_addr in sorted(self.slaves.keys()):
            st = self.slaves[s_addr]
            rt_min, rt_avg, rt_max, rt_p95 = st.get_response_time_metrics()
            min_str = f"{rt_min:7.2f} ms" if rt_min is not None else "-"
            avg_str = f"{rt_avg:7.2f} ms" if rt_avg is not None else "-"
            max_str = f"{rt_max:7.2f} ms" if rt_max is not None else "-"
            p95_str = f"{rt_p95:7.2f} ms" if rt_p95 is not None else "-"

            print(
                f"{st.slave:<5} {st.frames_seen:<7} {st.requests:<6} {st.responses:<6} {st.crc_errors:<8} "
                f"{st.exceptions:<6} {st.gap_violations:<6} {min_str:<10} {avg_str:<10} {max_str:<10} {p95_str:<10}",
                file=file,
            )

        print("=" * 105 + "\n", file=file)
