"""Bench helper for the RTUtap USB data port (Phase 7c, docs/phase7c_usb_plan.md section 7). Finds the CDC port by VID:PID CAFE:4001 (or --port COMn); pyserial only.

    host/.venv/Scripts/python.exe scripts/usb_bench.py ports
    ... sniff-check                      SNIFF (switches open): banner on open, '?', junk, @CFG round trips
    ... loopback-check                   LOOPBACK (PIN_21 -> GND): 'T' self-test must PASS, @CFG refusal of the self-test at another bus config
    ... adapter-send [--baud 9600 --parity E --stop 1] [--hex "01 03 00 00 00 01 84 0A"] [--bytewise] [--seconds 3]
    ... adapter-soak [--count 300 --period 250 --jitter 0 --size 8 --bytewise]     (ADAPTER, PIN_22 -> GND; compare with scripts/read_diag.ps1 or the logic analyzer)
    ... adapter-stress [--periods 50 30 20 15 12 10 9 8 5 0 --count 100]            prints the firmware counter deltas per step (read_diag.ps1 through the debugger)
    ... line-coding                      ADAPTER: walks 9600 8E1 -> 19200 8N2 -> 115200 8O1 -> unsupported (7E1, 300 baud, 1.5 stop) -> 9600 8E1, one frame each (analyzer)
    ... reopen [--count 20]              ADAPTER/SNIFF: open and close the port repeatedly (DTR edges, banner, stale data)
The ADAPTER commands open the port with the requested line coding: Windows sends SET_LINE_CODING, the firmware applies it to the bus (8N/E/O, 1/2 stop, 1200-115200)."""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time

import serial
import serial.tools.list_ports

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQ = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A])
PARITY = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}


def find_port(arg):
    if arg:
        return arg
    for p in serial.tools.list_ports.comports():
        if p.vid == 0xCAFE and p.pid == 0x4001:
            return p.device
    sys.exit("RTUtap USB port (VID CAFE : PID 4001) not found - USB1 plugged in? firmware Phase 7c flashed?")


def open_port(a, baud=115200, parity="N", stop=1, dtr=True):
    s = serial.Serial(find_port(a.port), baud, parity=PARITY[parity], stopbits=stop, timeout=0.05, write_timeout=5)
    s.dtr = dtr
    s.rts = False
    return s


def read_for(s, sec, until=None):
    end = time.time() + sec
    buf = b""
    while time.time() < end:
        buf += s.read(4096)
        if until and re.search(until, buf.decode("ascii", "replace")):
            break
    return buf.decode("ascii", "replace")


def diag():
    """firmware counters: through the debugger (read_diag.ps1); if SWD does not answer, through the UART0 log (key '?', COM17)"""
    out = subprocess.run(["powershell.exe", "-NoProfile", "-File", os.path.join(ROOT, "scripts", "read_diag.ps1"), "-Json"], capture_output=True, text=True).stdout
    try:
        return json.loads(out)
    except ValueError:
        return diag_uart()


UART_KEYS = {"ADAPTER pc_frames": "pc_frames", "ADAPTER frames_tx": "frames_tx", "ADAPTER frames_dropped": "frames_dropped", "ADAPTER pc_bytes": "pc_bytes", "ADAPTER tx_done_bad": "tx_done_bad",
             "ADAPTER bytes_to_pc": "bytes_to_pc", "USB frame queue stalls": "uf_stalls", "USB frames discarded": "uf_discarded_frames", "USB line codings refused": "lc_rejected_events",
             "USB bytes refused (bad line coding)": "usb_refused_bytes"}


def diag_uart(port="COM17"):
    s = serial.Serial(port, 115200, timeout=0.1)
    s.reset_input_buffer()
    s.write(b"?")
    txt = read_for(s, 3, r"USB flash UID ok")
    s.close()
    d = {}
    for m in re.finditer(r"^([A-Za-z ()]+?)=(d+)", txt, re.M):
        if m.group(1) in UART_KEYS:
            d[UART_KEYS[m.group(1)]] = int(m.group(2))
    return d


# ---------------------------------------------------------------------------------------------------------------------------------------------- commands
def cmd_ports(a):
    for p in serial.tools.list_ports.comports():
        print(f"{p.device}  VID:PID={p.vid:04X}:{p.pid:04X}  serial={p.serial_number}  {p.description}" if p.vid else f"{p.device}  {p.description}")


def cmd_sniff_check(a):
    ok = True
    s = open_port(a)
    out = read_for(s, 1.5)
    print(out)
    ok &= "RTUtap AG32 firmware (Phase 7c)" in out and "USB serial=" in out and "== mode SNIFF" in out
    print("banner on open:", "OK" if ok else "FAIL")
    s.write(b"?")
    out = read_for(s, 3, r"USB flash UID ok")
    print(out)
    r = "applied mode=0" in out and "USB mounts=" in out
    print("status (?):", "OK" if r else "FAIL")
    ok &= r
    s.write(b"?\r\n")
    out = read_for(s, 2, r"USB flash UID ok")
    r = out.count("STATUS applied mode=") == 1
    print("'?' + CR LF gives one status:", "OK" if r else "FAIL")
    ok &= r
    s.write(REQ + b"TBLD")
    out = read_for(s, 1.5)
    r = not re.search("SELFTEST|LEDTEST|BAUDSWEEP|DLCHECK", out)
    print("junk bytes change nothing:", "OK" if r else "FAIL")
    ok &= r
    for text, want in [("@CFG 19200 E 1", "CFG OK 19200 8E1"), ("@CFG 4800 N 2", "CFG OK 4800 8N2"), ("@CFG 115200 O 1", "CFG OK 115200 8O1"), ("@CFG 100 E 1", "CFG ERR baud"),
                       ("@CFG 9600 X 1", "CFG ERR parity"), ("@CFG 9600 E 3", "CFG ERR stop"), ("@FOO", "CFG ERR unknown"), ("@CFG 9600 E 1", "CFG OK 9600 8E1")]:
        s.write(text.encode() + b"\n")
        out = read_for(s, 2, r"CFG (OK|ERR)")
        r = want in out
        print(f"  {text!r}: {'OK' if r else 'FAIL ' + out.strip()!r}")
        ok &= r
    s.close()
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def cmd_loopback_check(a):
    s = open_port(a)
    out = read_for(s, 1.2)
    s.write(b"T")
    out += read_for(s, 15, r"SELFTEST (PASS|FAIL|SKIPPED)")
    out += read_for(s, 0.3)
    print(out)
    ok = "SELFTEST PASS" in out
    s.write(b"@CFG 19200 E 1\n")
    out = read_for(s, 2, r"CFG (OK|ERR)")
    s.write(b"T")
    out += read_for(s, 3, r"SELFTEST (PASS|FAIL|SKIPPED)")
    skipped = "SELFTEST SKIPPED" in out
    print("self-test refused at 19200:", "OK" if skipped else "FAIL")
    s.write(b"@CFG 9600 E 1\n")
    out = read_for(s, 2, r"CFG (OK|ERR)")
    s.write(b"T")
    out = read_for(s, 15, r"SELFTEST (PASS|FAIL|SKIPPED)")
    again = "SELFTEST PASS" in out
    print("self-test PASS again at 9600 8E1:", "OK" if again else "FAIL")
    s.close()
    ok = ok and skipped and again
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def frame_bytes(a):
    return bytes.fromhex(a.hex) if a.hex else REQ


def cmd_adapter_send(a):
    s = open_port(a, a.baud, a.parity, a.stop)
    time.sleep(0.2)
    s.reset_input_buffer()
    f = frame_bytes(a)
    if a.bytewise:
        for b in f:
            s.write(bytes([b]))
    else:
        s.write(f)
    got = b""
    end = time.time() + a.seconds
    while time.time() < end:
        got += s.read(256)
    print(f"sent {len(f)} bytes ({'byte by byte' if a.bytewise else 'one write'}) at {a.baud} {a.parity} {a.stop}; received {len(got)} bytes: {got.hex(' ')}")
    s.close()
    return 0


def cmd_adapter_soak(a, quiet=False):
    s = open_port(a, a.baud, a.parity, a.stop)
    time.sleep(0.2)
    rnd = random.Random(7)
    sizes = [a.size] if a.size else [8]
    t0 = time.perf_counter()
    nxt = 0.0
    sent = rx = 0
    for i in range(a.count):
        while time.perf_counter() - t0 < nxt:
            time.sleep(0.0005)
        n = rnd.choice(sizes) if len(sizes) > 1 else sizes[0]
        f = REQ if n == 8 else bytes([1, 16]) + bytes(rnd.randrange(256) for _ in range(n - 2))
        if a.bytewise:
            for b in f:
                s.write(bytes([b]))
        else:
            s.write(f)
        sent += 1
        nxt += a.period / 1000.0 + (rnd.random() * a.jitter / 1000.0 if a.jitter else 0)
        if s.in_waiting:                                  # never block here: a read timeout would stretch the period
            rx += len(s.read(s.in_waiting))
    time.sleep(0.3)
    rx += len(s.read(4096))
    s.close()
    el = time.perf_counter() - t0
    msg = f"sent {sent} frames of {sizes[0]} bytes in {el:.1f} s (period {a.period} ms{', byte by byte' if a.bytewise else ''}), bytes received back: {rx}"
    if not quiet:
        print(msg)
    return msg


def cmd_adapter_stress(a):
    rows = []
    for p in a.periods:
        d0 = diag()
        a.period = p
        t0 = time.time()
        cmd_adapter_soak(a, quiet=True)
        time.sleep(0.5)
        d1 = diag()
        dt = time.time() - t0
        dd = {k: d1[k] - d0[k] for k in d1 if k in d0}
        rows.append((p, a.count, dd.get("pc_frames"), dd.get("frames_tx"), dd.get("frames_dropped"), dd.get("pc_bytes"), dd.get("tx_done_bad"), dd.get("uf_stalls"), dd.get("uf_discarded_frames"), round(dt, 1)))
        print(rows[-1])
    print("period_ms sent pc_frames on_bus dropped bytes_in tx_done_bad stalls discarded seconds")
    for r in rows:
        print(*r)
    return 0


def cmd_line_coding(a):
    steps = [(9600, "E", 1, True), (19200, "N", 2, True), (115200, "O", 1, True), (9600, "E", 1, True), (300, "E", 1, False), (9600, "E", 1.5, False), (115200, "N", 1, True), (9600, "E", 1, True)]
    for baud, par, stop, ok in steps:
        try:
            s = open_port(a, baud, par, stop)
        except (ValueError, serial.SerialException) as e:
            print(f"{baud} 8{par}{stop}: cannot open ({e})")
            continue
        time.sleep(0.5)
        s.write(REQ)
        time.sleep(0.4)
        s.close()
        print(f"{baud} 8{par}{stop}: one request sent, expected on the bus: {'yes' if ok else 'NO (refused: LED blinks, UART0 log line)'}")
        time.sleep(0.3)
    return 0


def cmd_soak_random(a):
    """random sizes (8, 25, 64, 100, 128, 256), every 10th frame written byte by byte, the next frame only after the previous one has left the bus (+ 20..200 ms); counters compared at the end"""
    d0 = diag()
    s = open_port(a, 9600, "E", 1)
    time.sleep(0.2)
    rnd = random.Random(a.seed)
    t0 = time.time()
    sent = nbytes = rx = 0
    while time.time() - t0 < a.seconds:
        n = rnd.choice([8, 25, 64, 100, 128, 256])
        f = bytes([rnd.randrange(1, 248), 16]) + bytes(rnd.randrange(256) for _ in range(n - 2))
        if rnd.random() < 0.1:
            for b in f:
                s.write(bytes([b]))
        else:
            s.write(f)
        sent += 1
        nbytes += n
        time.sleep(n * 11.06 / 9600 + rnd.uniform(0.02, 0.2))
        if s.in_waiting:
            rx += len(s.read(s.in_waiting))
        if sent % 1000 == 0:
            print(f"{int(time.time() - t0)} s: {sent} frames", flush=True)
    time.sleep(1)
    s.close()
    d1 = diag()
    dd = {k: d1[k] - d0[k] for k in d1 if k in d0}
    ok = dd.get("pc_frames") == sent and dd.get("frames_tx") == sent and dd.get("pc_bytes") == nbytes and not dd.get("frames_dropped") and not dd.get("tx_done_bad") and not dd.get("uf_discarded_frames")
    print(f"sent {sent} frames, {nbytes} bytes in {int(time.time() - t0)} s; firmware deltas: {dd}")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def cmd_refused(a):
    """only the refused line codings, held open for --hold seconds so the ADAPTER LED (5 Hz blink) can be watched"""
    for baud, par, stop in ((300, "E", 1), (9600, "E", 1.5)):
        s = open_port(a, baud, par, stop)
        print(f"{baud} 8{par}{stop}: port open, watch the ADAPTER LED for {a.hold} s (expected: blinks 5 Hz)", flush=True)
        time.sleep(0.5)
        s.write(REQ)
        time.sleep(a.hold)
        s.close()
        time.sleep(1)
    print("back to 9600 8E1 (LED steady on)")
    s = open_port(a, 9600, "E", 1)
    time.sleep(2)
    s.close()
    return 0


def cmd_reopen(a):
    bad = 0
    for i in range(a.count):
        s = open_port(a, 9600, "E", 1)
        out = read_for(s, 0.6)
        s.write(REQ)
        s.close()
        has_banner = "RTUtap AG32 firmware" in out
        print(f"open {i + 1}: {len(out)} text bytes, banner {'yes' if has_banner else 'no (ADAPTER: expected)'}")
    return 0 if not bad else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--parity", default="E")
    ap.add_argument("--stop", type=int, default=1)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("ports").set_defaults(fn=cmd_ports)
    sub.add_parser("sniff-check").set_defaults(fn=cmd_sniff_check)
    sub.add_parser("loopback-check").set_defaults(fn=cmd_loopback_check)
    p = sub.add_parser("adapter-send")
    p.add_argument("--hex")
    p.add_argument("--bytewise", action="store_true")
    p.add_argument("--seconds", type=float, default=3)
    p.set_defaults(fn=cmd_adapter_send)
    p = sub.add_parser("adapter-soak")
    p.add_argument("--count", type=int, default=300)
    p.add_argument("--period", type=float, default=250)
    p.add_argument("--jitter", type=float, default=0)
    p.add_argument("--size", type=int, default=8)
    p.add_argument("--bytewise", action="store_true")
    p.set_defaults(fn=cmd_adapter_soak)
    p = sub.add_parser("adapter-stress")
    p.add_argument("--periods", type=float, nargs="+", default=[50, 30, 20, 15, 12, 10, 9, 8, 5, 0])
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--size", type=int, default=8)
    p.add_argument("--bytewise", action="store_true")
    p.add_argument("--jitter", type=float, default=0)
    p.set_defaults(fn=cmd_adapter_stress)
    sub.add_parser("line-coding").set_defaults(fn=cmd_line_coding)
    p = sub.add_parser("soak-random")
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(fn=cmd_soak_random)
    p = sub.add_parser("refused")
    p.add_argument("--hold", type=float, default=8)
    p.set_defaults(fn=cmd_refused)
    p = sub.add_parser("reopen")
    p.add_argument("--count", type=int, default=20)
    p.set_defaults(fn=cmd_reopen)
    a = ap.parse_args()
    sys.exit(a.fn(a) or 0)


if __name__ == "__main__":
    main()
