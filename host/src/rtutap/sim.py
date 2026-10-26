"""RTUtap device simulator for end-to-end testing without hardware.

Emulates the text protocol of the RTUtap AG32 firmware over a TCP socket
(connectable via pyserial's 'socket://127.0.0.1:<port>' URL) or in-memory buffer.

Supports:
  - Startup banner with BUS CONFIG (t1.5 and t3.5 calculations)
  - '@CFG <baud> <P> <S>' configuration commands with 'CFG OK' / 'CFG ERR' replies
  - '?' status command responding with STATUS lines
  - Frame lines with timestamp, CRC status, and optional response time (rsp=+...ms)
  - WARN lines (gap violation, overflow, line_low_long)
  - Interactive request-response loop: responds to valid Modbus RTU frames from 'rtutap send'
"""

import socket
import socketserver
import sys
import threading
import time
from typing import Any
from rtutap.crc import check_crc, crc16


def calc_timings_us(baud: int, parity: str, stopbits: int) -> tuple[int, int]:
    """Calculate t1.5 and t3.5 in microseconds according to Modbus RTU spec."""
    if baud > 19200:
        return 750, 1750
    char_bits = 1 + 8 + (0 if parity.upper() == "N" else 1) + stopbits
    t15_us = int((1.5 * char_bits * 1_000_000) / float(baud))
    t35_us = int((3.5 * char_bits * 1_000_000) / float(baud))
    return t15_us, t35_us


class ThreadedTCPRequestHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sim: DeviceSimulator = self.server.simulator  # type: ignore
        sim._register_client(self.request)

        # Like the real firmware (which sends its banner 250 ms after the host opened the port), wait a moment before the first bytes: pyserial's Serial.open() ends by draining
        # the input buffer, so a banner that arrives while open() is still finishing is thrown away (race found on a loaded CI runner, 2026-10-26: banner or the initial frame
        # lines lost in about 3 % of the runs).
        if sim.connect_delay_s > 0:
            time.sleep(sim.connect_delay_s)

        # Send banner on connection
        if sim.banner_enabled:
            banner = sim.build_banner()
            try:
                self.request.sendall(banner.encode("ascii"))
            except Exception:
                pass

        # Send any queued initial frames
        for initial_line in sim.initial_lines:
            try:
                line_bytes = (initial_line.rstrip("\r\n") + "\r\n").encode("ascii")
                self.request.sendall(line_bytes)
            except Exception:
                pass

        buf = bytearray()
        try:
            while not sim._stop_event.is_set():
                self.request.settimeout(0.1)
                try:
                    data = self.request.recv(1024)
                except socket.timeout:
                    continue
                except (ConnectionResetError, OSError):
                    break

                if not data:
                    break

                buf.extend(data)

                # 1. Check for ASCII commands starting with '@' or '?'
                if buf.startswith(b"@") or buf.startswith(b"?"):
                    if b"\n" in buf:
                        idx = buf.index(b"\n")
                        raw_line = bytes(buf[: idx + 1])
                        del buf[: idx + 1]

                        line_str = raw_line.decode("ascii", errors="replace").strip()
                        if line_str.startswith("@CFG"):
                            resp = sim.handle_cfg(line_str)
                            self.request.sendall(resp.encode("ascii"))
                        elif line_str == "?":
                            resp = sim.handle_status()
                            self.request.sendall(resp.encode("ascii"))
                    continue

                # 2. Check if buffer contains a valid Modbus RTU request frame
                if len(buf) >= 4 and check_crc(bytes(buf)):
                    req_bytes = bytes(buf)
                    buf.clear()
                    resp_bytes = sim.handle_modbus_request(req_bytes)
                    if resp_bytes:
                        # Emulate slave response time (~15ms)
                        time.sleep(0.015)
                        self.request.sendall(resp_bytes)
        finally:
            sim._unregister_client(self.request)


class DeviceSimulator:
    """Threaded RTUtap device simulator."""

    def __init__(
        self,
        baud: int = 9600,
        parity: str = "E",
        stopbits: int = 1,
        banner_enabled: bool = True,
        initial_lines: list[str] | None = None,
        connect_delay_s: float = 0.25,
    ) -> None:
        self.baud = baud
        self.parity = parity.upper()
        self.stopbits = stopbits
        self.banner_enabled = banner_enabled
        self.initial_lines = initial_lines or []
        self.connect_delay_s = connect_delay_s              # pause between accept and the banner / initial lines (see ThreadedTCPRequestHandler.handle)

        self.frames_seen = 0
        self.crc_errors = 0
        self.host = "127.0.0.1"
        self.port = 0

        self._server: socketserver.ThreadingTCPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._clients: list[socket.socket] = []
        self._clients_lock = threading.Lock()
        self._sim_start_time = time.perf_counter()

    def build_banner(self) -> str:
        t15, t35 = calc_timings_us(self.baud, self.parity, self.stopbits)
        return (
            "== mode SNIFF (text) ==\r\n"
            f"BUS CONFIG: {self.baud} 8{self.parity}{self.stopbits} (t1.5={t15} us, t3.5={t35} us)\r\n"
        )

    def handle_cfg(self, line: str) -> str:
        parts = line.strip().split()
        if len(parts) != 4:
            return "CFG ERR: format is @CFG <baud> <N|E|O> <1|2>\r\n"

        try:
            new_baud = int(parts[1])
            new_par = parts[2].upper()
            new_stop = int(parts[3])
        except ValueError:
            return "CFG ERR: invalid number format\r\n"

        valid_bauds = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200]
        if new_baud not in valid_bauds:
            return f"CFG ERR: unsupported baud {new_baud}\r\n"
        if new_par not in ("N", "E", "O"):
            return f"CFG ERR: unsupported parity {new_par}\r\n"
        if new_stop not in (1, 2):
            return f"CFG ERR: unsupported stop bits {new_stop}\r\n"

        self.baud = new_baud
        self.parity = new_par
        self.stopbits = new_stop
        t15, t35 = calc_timings_us(self.baud, self.parity, self.stopbits)

        return (
            f"CFG OK: baud={self.baud} parity={self.parity} stop={self.stopbits} t1.5={t15}us t3.5={t35}us\r\n"
            f"BUS CONFIG: {self.baud} 8{self.parity}{self.stopbits} (t1.5={t15} us, t3.5={t35} us)\r\n"
        )

    def handle_status(self) -> str:
        t15, t35 = calc_timings_us(self.baud, self.parity, self.stopbits)
        return (
            "STATUS mode=SNIFF state=RUNNING\r\n"
            f"STATUS baud={self.baud} format=8{self.parity}{self.stopbits}\r\n"
            f"STATUS timings t1.5={t15}us t3.5={t35}us\r\n"
            f"STATUS frames={self.frames_seen} crc_errs={self.crc_errors}\r\n"
        )

    def handle_modbus_request(self, req: bytes) -> bytes | None:
        """Handle raw Modbus RTU request frame: returns raw response frame if valid."""
        if len(req) < 4 or not check_crc(req):
            self.crc_errors += 1
            return None

        self.frames_seen += 1
        slave = req[0]
        fc = req[1]

        # Standard FC 03 read holding registers simulation
        if fc == 3 and len(req) >= 6:
            # req: slave, fc, addr_hi, addr_lo, count_hi, count_lo, crc_lo, crc_hi
            count = (req[4] << 8) | req[5]
            byte_count = count * 2
            resp_pdu = bytearray([slave, fc, byte_count])
            for _ in range(count):
                resp_pdu.extend([0x12, 0x34])  # value 0x1234 for each register
            crc_val = crc16(resp_pdu)
            resp_pdu.append(crc_val & 0xFF)
            resp_pdu.append((crc_val >> 8) & 0xFF)
            return bytes(resp_pdu)

        return None

    def _register_client(self, client_sock: socket.socket) -> None:
        with self._clients_lock:
            self._clients.append(client_sock)

    def _unregister_client(self, client_sock: socket.socket) -> None:
        with self._clients_lock:
            if client_sock in self._clients:
                self._clients.remove(client_sock)

    def broadcast_line(self, line: str) -> None:
        """Broadcast a line of text to all connected clients."""
        payload = (line.rstrip("\r\n") + "\r\n").encode("ascii")
        with self._clients_lock:
            for s in list(self._clients):
                try:
                    s.sendall(payload)
                except Exception:
                    pass

    def emit_frame(
        self,
        frame_bytes: bytes,
        crc_ok: bool = True,
        rsp_ms: float | None = None,
        is_tx: bool = False,
        gap_warn: bool = False,
    ) -> None:
        """Format and emit a frame line according to firmware rtutap_fmt.c:95."""
        ts = time.perf_counter() - self._sim_start_time
        crc_str = "CRC=OK" if crc_ok else "CRC=BAD"
        tx_str = " TX" if is_tx else ""
        rsp_str = f" rsp=+{rsp_ms:.3f}ms" if rsp_ms is not None else ""
        gap_str = " gap=+1.200ms" if gap_warn else ""
        data_hex = frame_bytes.hex(" ").upper()

        line = f"[{ts:12.6f}] len={len(frame_bytes)} {crc_str}{tx_str}{rsp_str}{gap_str}  {data_hex}"
        self.broadcast_line(line)
        self.frames_seen += 1
        if not crc_ok:
            self.crc_errors += 1

    def emit_warn(self, message: str) -> None:
        """Emit a warning line according to firmware main.c:245 / rtutap_fmt.c:107."""
        ts = time.perf_counter() - self._sim_start_time
        line = f"[{ts:12.6f}] WARN {message}"
        self.broadcast_line(line)

    def start(self) -> str:
        """Start simulator server on a free port. Returns pyserial socket:// URL."""
        self._stop_event.clear()

        class CustomThreadingTCPServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            simulator = self

        self._server = CustomThreadingTCPServer((self.host, 0), ThreadedTCPRequestHandler)
        self.port = self._server.server_address[1]

        self._server_thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._server_thread.start()
        return self.url

    def stop(self) -> None:
        """Stop simulator server and disconnect clients."""
        self._stop_event.set()
        with self._clients_lock:
            for s in list(self._clients):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                    s.close()
                except Exception:
                    pass
            self._clients.clear()

        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    @property
    def url(self) -> str:
        return f"socket://{self.host}:{self.port}"

    def __enter__(self) -> "DeviceSimulator":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()
