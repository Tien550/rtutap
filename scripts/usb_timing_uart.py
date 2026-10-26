"""Reads the burst lines of the USB timing trial from UART0 / COM17 (docs/phase7c_usb_plan.md step A) while another program (QModMaster, rtutap send, ...) owns the CDC port.

    host/.venv/Scripts/python.exe scripts/usb_timing_uart.py [--seconds 60] [--port COM17]

Prints one line per burst (packets, bytes, ZLP, max gap) and a summary: bursts, packets per burst histogram, largest gap between packets of one burst."""
import argparse
import re
import time

import serial

HDR = re.compile(r"B n=(\d+) bytes=(\d+) xor=([0-9A-F]{2}) zlp=(\d+) min=(\d+) max=(\d+) h=([\d,]+) sizes=([\d,]*) gaps=([\d,]*)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--port", default="COM17")
    a = ap.parse_args()
    ser = serial.Serial(a.port, 115200, timeout=0.2)
    end = time.time() + a.seconds
    buf = b""
    bursts = []
    while time.time() < end:
        buf += ser.read(512)
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            m = HDR.search(line.decode("ascii", "replace"))
            if m:
                n, nb, x, zlp, mn, mx, h, sizes, gaps = m.groups()
                bursts.append((int(n), int(nb), int(zlp), int(mx), sizes))
                print(f"burst: {n} packet(s), {nb} bytes, zlp {zlp}, max gap {mx} us, sizes {sizes[:60]}")
    ser.close()
    print(f"\n{len(bursts)} bursts")
    if bursts:
        from collections import Counter
        print("packets per burst:", dict(sorted(Counter(b[0] for b in bursts).items())))
        print("bytes per burst:", dict(sorted(Counter(b[1] for b in bursts).items())))
        print("ZLP total:", sum(b[2] for b in bursts), " largest gap between packets of one burst:", max(b[3] for b in bursts), "us")


if __name__ == "__main__":
    main()
