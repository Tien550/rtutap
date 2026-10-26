"""Per-frame decode of a Saleae CSV with a DIFFERENT line coding for every DE pulse (the line-coding walk of scripts/usb_bench.py, docs/hw_test.md 7.2).

    python scripts/bench_linecoding.py docs/bench/2026-10-26_usb_linecoding.csv --tx 0 --de 1 \
        --expect 9600:E:1 19200:N:2 115200:O:1 9600:E:1 115200:N:1 9600:E:1 [--frame "01 03 00 00 00 01 84 0A"]

The i-th DE pulse is decoded with the i-th --expect setting (baud:parity:stop, 8 data bits); the decode also tries every other baud / parity / stop combination of the supported set and
reports which one fits best, so a wrong baud rate shows up as "decoded as ...". Prints the bytes, parity / stop errors, character pitch (bits), DE lead and tail (us and tick16 = 1/16 bit).
Exit code 1 on any mismatch or a wrong number of pulses.
"""

import argparse
import sys

sys.path.insert(0, __file__.rsplit("\\", 1)[0] if "\\" in __file__ else __file__.rsplit("/", 1)[0])
from bench_analyze import edges, load  # noqa: E402

BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200]


def level_at(ed, t):
    lv = ed[0][1]
    for te, l in ed:
        if te <= t:
            lv = l
        else:
            break
    return lv


def decode(ed, t0, t1, baud, parity, stop):
    """characters [(byte, t_start, ok)] with start edges inside [t0, t1)"""
    bit = 1.0 / baud
    nbits = 1 + 8 + (1 if parity != "N" else 0) + stop
    out, cursor = [], t0
    for t, l in ed:
        if l != 0 or t < cursor or t >= t1:
            continue
        bits = [level_at(ed, t + (k + 0.5) * bit) for k in range(nbits)]
        byte = sum(bits[1 + k] << k for k in range(8))
        ok = bits[0] == 0 and all(b == 1 for b in bits[nbits - stop:])
        if parity != "N":
            ones = bin(byte).count("1") + bits[9]
            ok = ok and (ones % 2 == (0 if parity == "E" else 1))
        out.append((byte, t, ok))
        cursor = t + (nbits - 0.5) * bit
    return out, nbits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--tx", type=int, required=True)
    ap.add_argument("--de", type=int, required=True)
    ap.add_argument("--expect", nargs="+", required=True)
    ap.add_argument("--frame", default="01 03 00 00 00 01 84 0A")
    a = ap.parse_args()
    want = bytes.fromhex(a.frame)
    head, rows = load(a.csv)
    txe, dee = edges(rows, a.tx), edges(rows, a.de)
    pulses, start = [], None
    for t, l in dee:
        if l == 1:
            start = t
        elif start is not None:
            pulses.append((start, t))
            start = None
    exp = [tuple(x.split(":")) for x in a.expect]
    exp = [(int(b), p.upper(), int(s)) for b, p, s in exp]
    print(f"{a.csv}: {len(pulses)} DE pulses, {len(exp)} expected")
    bad = 0 if len(pulses) == len(exp) else 1
    if bad:
        print("MISMATCH: number of DE pulses differs from the expected frames")
    for i, ((s, e), (baud, par, stop)) in enumerate(zip(pulses, exp)):
        chars, nbits = decode(txe, s - 1e-4, e, baud, par, stop)
        data = bytes(c[0] for c in chars)
        errs = sum(1 for c in chars if not c[2])
        bit = 1.0 / baud
        pitch = [(chars[k + 1][1] - chars[k][1]) / bit for k in range(len(chars) - 1)]
        lead = (chars[0][1] - s) if chars else float("nan")
        tail = (e - (chars[-1][1] + nbits * bit)) if chars else float("nan")
        tick = bit / 16
        ok = data == want and errs == 0 and all(abs(p - nbits) < 0.2 for p in pitch)
        line = f"  pulse {i + 1}: expect {baud} 8{par}{stop}: bytes [{data.hex(' ')}] {errs} bad chars, pitch {min(pitch, default=0):.2f}..{max(pitch, default=0):.2f} bits (want {nbits}), "
        line += f"lead {lead * 1e6:.1f} us = {lead / tick:.1f} tick16, tail {tail * 1e6:.2f} us = {tail / tick:.1f} tick16 -> {'OK' if ok else 'FAIL'}"
        print(line)
        if not ok:
            bad = 1
            best = None
            for b in BAUDS:
                for p in "NEO":
                    for st in (1, 2):
                        cs, _ = decode(txe, s - 1e-4, e, b, p, st)
                        sc = sum(1 for c in cs if c[2]) if bytes(c[0] for c in cs) == want else -1
                        if sc > (best[0] if best else -1):
                            best = (sc, b, p, st)
            print(f"    best fit: {best[1:] if best else 'none (the frame does not decode with any supported setting)'}")
    # refused steps: nothing may happen outside the pulses
    inside = sum(1 for t, l in txe if l == 0 and any(s - 1e-4 <= t <= e for s, e in pulses))
    outside = sum(1 for t, l in txe if l == 0 and not any(s - 1e-4 <= t <= e for s, e in pulses))
    print(f"TX falling edges inside DE pulses: {inside}, outside any pulse: {outside}  (outside must be 0)")
    if outside:
        bad = 1
    print("RESULT:", "PASS" if not bad else "FAIL")
    return bad


if __name__ == "__main__":
    sys.exit(main())
