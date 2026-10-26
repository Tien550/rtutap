"""Host-timing measurement of USB CDC writes (docs/phase7c_usb_plan.md step A). Talks to the trial firmware platform/ag32/trial/ag32_usb_timing (VID_CAFE&PID_4001), which logs
every USB OUT packet it receives and answers each burst (30 ms of silence) with one text line "B n=.. bytes=.. xor=.. zlp=.. min=.. max=.. h=.. sizes=.. gaps=..".

    host/.venv/Scripts/python.exe scripts/usb_timing.py [--reps 20] [--load] [--port COM19] [--out report.md]

Cases (each repeated --reps times, 60 ms apart):
  single   : one write() of N bytes (1, 2, 8, 25, 63, 64, 65, 100, 127, 128, 129, 192, 255, 256) - what QModMaster / pymodbus / the Phase 6 tool do
  bytewise : N separate write() calls of one byte (N = 8, 25, 64, 100, 256)
  split2   : one frame written in two halves with a pause of 0 / 0.5 / 2 / 10 ms between the writes (N = 8, 100)
--load starts CPU burner processes on every core and a disk copy loop during the run; --hostile runs the burners at HIGH priority (the writer, a normal-priority process, is then preempted).
Output: per case the packets per burst, ZLP count, the gap statistics between packets of one burst (us), and verdicts for the framing rules (docs/phase7c_usb_plan.md section 2).
"""

import argparse
import multiprocessing
import os
import re
import shutil
import statistics
import sys
import tempfile
import threading
import time

import serial
import serial.tools.list_ports

HDR = re.compile(r"B n=(\d+) bytes=(\d+) xor=([0-9A-F]{2}) zlp=(\d+) min=(\d+) max=(\d+) h=([\d,]+) sizes=([\d,]*) gaps=([\d,]*)")


def find_port(arg):
    if arg:
        return arg
    for p in serial.tools.list_ports.comports():
        if p.vid == 0xCAFE and p.pid == 0x4001:
            return p.device
    sys.exit("trial CDC port (VID CAFE : PID 4001) not found")


def burn(high=False):
    if high and os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x80)          # HIGH_PRIORITY_CLASS: starves normal-priority writers
    x = 0
    while True:
        x = (x * 1103515245 + 12345) & 0xFFFFFFFF


def disk_loop(stop):
    d = tempfile.mkdtemp(prefix="usbload_")
    blob = os.urandom(8 * 1024 * 1024)
    i = 0
    try:
        while not stop.is_set():
            p = os.path.join(d, f"f{i % 4}.bin")
            with open(p, "wb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            shutil.copyfile(p, p + ".copy")
            i += 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def pattern(n):
    return bytes((i * 7 + 3) & 0xFF for i in range(n))


def xor_of(b):
    x = 0
    for v in b:
        x ^= v
    return x


def busy_wait(sec):
    end = time.perf_counter() + sec
    while time.perf_counter() < end:
        pass


class Dev:
    def __init__(self, port):
        self.ser = serial.Serial(port, 115200, timeout=0.05, write_timeout=2)
        self.ser.dtr = True
        self.buf = b""
        time.sleep(0.2)
        self.ser.reset_input_buffer()

    def burst_line(self, wait=0.5):
        end = time.perf_counter() + wait
        while time.perf_counter() < end:
            self.buf += self.ser.read(256)
            if b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                m = HDR.search(line.decode("ascii", "replace"))
                if m:
                    n, nbytes, x, zlp, mn, mx, h, sizes, gaps = m.groups()
                    return dict(n=int(n), bytes=int(nbytes), xor=int(x, 16), zlp=int(zlp), min=int(mn), max=int(mx), h=[int(v) for v in h.split(",")],
                                sizes=[int(v) for v in sizes.split(",") if v], gaps=[int(v) for v in gaps.split(",") if v])
        return None


def run_case(dev, kind, n, reps, param=0.0):
    data = pattern(n)
    out = []
    for _ in range(reps):
        dev.buf = b""
        if kind == "single":
            dev.ser.write(data)
        elif kind == "bytewise":
            for i in range(n):
                dev.ser.write(data[i:i + 1])
        elif kind == "split2":
            h = n // 2
            dev.ser.write(data[:h])
            if param:
                busy_wait(param)
            dev.ser.write(data[h:])
        time.sleep(0.06)
        out.append(dev.burst_line())
        time.sleep(0.01)
    return out


def summarize(kind, n, param, res, expect_bursts_per_rep):
    ok = [r for r in res if r]
    lost = len(res) - len(ok)
    data = pattern(n)
    bursts = len(ok)
    wrong = sum(1 for r in ok if r["bytes"] != n or r["xor"] != xor_of(data))
    pk = [r["n"] for r in ok]
    zlp = sum(r["zlp"] for r in ok)
    gaps = [g for r in ok for g in r["gaps"]]
    maxgap = max((r["max"] for r in ok), default=0)
    hist = [sum(r["h"][i] for r in ok) for i in range(8)]
    last_sizes = ok[0]["sizes"] if ok else []
    return dict(kind=kind, n=n, param=param, reps=len(res), no_line=lost, wrong_data=wrong, packets_min=min(pk, default=0), packets_max=max(pk, default=0), zlp=zlp,
                max_gap_us=maxgap, mean_gap_us=int(statistics.mean(gaps)) if gaps else 0, hist=hist, sizes=last_sizes[:12])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=20)
    ap.add_argument("--load", action="store_true")
    ap.add_argument("--hostile", action="store_true")
    ap.add_argument("--port")
    ap.add_argument("--out")
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    port = find_port(a.port)
    procs, stop, th = [], threading.Event(), None
    if a.load or a.hostile:
        for _ in range(os.cpu_count() or 4):
            p = multiprocessing.Process(target=burn, args=(a.hostile,), daemon=True)
            p.start()
            procs.append(p)
        th = threading.Thread(target=disk_loop, args=(stop,), daemon=True)
        th.start()
        time.sleep(1.0)
    dev = Dev(port)
    sizes = [1, 2, 8, 25, 63, 64, 65, 100, 127, 128, 129, 192, 255, 256] if not a.quick else [8, 64, 100, 128, 256]
    rows = []
    for n in sizes:
        rows.append(summarize("single", n, 0, run_case(dev, "single", n, a.reps), 1))
    for n in ([8, 25, 64, 100, 256] if not a.quick else [8, 100]):
        rows.append(summarize("bytewise", n, 0, run_case(dev, "bytewise", n, max(5, a.reps // 4) if n >= 100 else a.reps), 1))
    for n in (8, 100):
        for gap in (0.0, 0.0005, 0.002, 0.010):
            rows.append(summarize("split2", n, gap, run_case(dev, "split2", n, a.reps, gap), 1))
    dev.ser.close()
    stop.set()
    for p in procs:
        p.terminate()
    title = f"USB OUT packet timing, port {port}, reps {a.reps}, load {('HOSTILE (HIGH-priority CPU burners on every core + disk copy)' if a.hostile else 'ON (CPU burners on every core + disk copy)') if (a.load or a.hostile) else 'off'}"
    lines = [f"# {title}", "", "| case | bytes | param | reps | no result | wrong data | packets/burst | ZLP | max gap us | mean gap us | gap hist (<0.5,<1,<1.5,<2,<3,<5,<10,>=10 ms) | first packet sizes |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        par = f"{r['param'] * 1000:g} ms" if r["kind"] == "split2" else ""
        lines.append(f"| {r['kind']} | {r['n']} | {par} | {r['reps']} | {r['no_line']} | {r['wrong_data']} | {r['packets_min']}..{r['packets_max']} | {r['zlp']} | {r['max_gap_us']} | {r['mean_gap_us']} | {','.join(map(str, r['hist']))} | {','.join(map(str, r['sizes']))} |")
    text = "\n".join(lines)
    print(text)
    if a.out:
        open(a.out, "w", encoding="utf-8", newline="\n").write(text + "\n")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
