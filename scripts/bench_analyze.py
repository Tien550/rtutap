"""Analyse a Saleae digital CSV (Time [s], Channel n ...) of the RS-485 pins: decode the TX channel as 9600 8E1, list the DE pulses and the DE lead / tail around every frame.

    python scripts/bench_analyze.py docs/bench/2026-10-26_adapter_1.csv --tx 1 --de 2 [--rx 0] [--baud 9600]

Output: per DE pulse the bytes decoded inside it, its length, the lead (DE rise -> first start bit) and the tail (last stop bit end -> DE fall); then totals and the longest DE-high time.
Written for docs/phase7b_plan.md (ADAPTER bug analysis of 2026-10-26); the capture files are the owner's bench data.
"""

import argparse
import csv
import sys


def load(path):
    with open(path, newline="") as f:
        r = csv.reader(f)
        head = next(r)
        rows = [(float(x[0]), [int(v) for v in x[1:]]) for x in r]
    return head, rows


def edges(rows, ch):
    """[(t, level)] for every change of channel ch (the first row is the initial level)"""
    out, last = [], None
    for t, v in rows:
        if v[ch] != last:
            out.append((t, v[ch]))
            last = v[ch]
    return out


def decode(tx_edges, baud, t_end):
    """8E1 characters: [(byte, t_start, ok)]. A start bit is a falling edge when no character is being decoded."""
    bit = 1.0 / baud
    chars, i, n = [], 0, len(tx_edges)

    def level(t):
        lv = tx_edges[0][1]
        for te, l in tx_edges:
            if te <= t:
                lv = l
            else:
                break
        return lv

    cursor = 0.0
    for t, l in tx_edges:
        if l != 0 or t < cursor:
            continue
        bits = [level(t + (k + 0.5) * bit) for k in range(11)]
        byte = sum(bits[1 + k] << k for k in range(8))
        ok = bits[0] == 0 and bits[10] == 1 and bits[9] == (bin(byte).count("1") & 1)
        chars.append((byte, t, ok))
        cursor = t + 10.5 * bit
    return chars


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--tx", type=int, required=True)
    ap.add_argument("--de", type=int, required=True)
    ap.add_argument("--rx", type=int)
    ap.add_argument("--baud", type=int, default=9600)
    a = ap.parse_args()
    head, rows = load(a.csv)
    t_end = rows[-1][0]
    txe, dee = edges(rows, a.tx), edges(rows, a.de)
    chars = decode(txe, a.baud, t_end)
    bit = 1.0 / a.baud
    pulses, start = [], None
    for t, l in dee:
        if l == 1:
            start = t
        elif start is not None:
            pulses.append((start, t))
            start = None
    if start is not None:
        pulses.append((start, t_end))
    print(f"{a.csv}: {len(rows)} rows, {t_end:.3f} s; TX = channel {a.tx}, DE = channel {a.de}; {len(chars)} characters decoded ({sum(1 for c in chars if not c[2])} with bad parity/stop), {len(pulses)} DE pulses")
    per = []
    for (s, e) in pulses:
        inside = [c for c in chars if s - 1e-4 <= c[1] <= e]
        per.append((s, e, inside))
    # group pulses into bursts (pulses closer than 5 ms belong to one Modbus frame attempt)
    bursts, cur = [], []
    for p in per:
        if cur and p[0] - cur[-1][1] > 0.005:
            bursts.append(cur)
            cur = []
        cur.append(p)
    if cur:
        bursts.append(cur)
    sizes = {}
    for b in bursts:
        key = (len(b), tuple(sum(len(p[2]) for p in [q]) for q in b))
        sizes[key] = sizes.get(key, 0) + 1
    for (npul, per_pulse), cnt in sorted(sizes.items(), key=lambda kv: -kv[1]):
        print(f"  {cnt:3d} x burst with {npul} DE pulse(s), characters per pulse {list(per_pulse)}")
    leads = [(ins[0][1] - s) * 1e6 for b in bursts for (s, e, ins) in b if ins]
    tails = [(e - (ins[-1][1] + 11 * bit)) * 1e6 for b in bursts for (s, e, ins) in b if ins]
    if leads:
        print(f"  all {len(leads)} DE pulses: lead {min(leads):.1f} .. {max(leads):.1f} us, tail {min(tails):.1f} .. {max(tails):.1f} us")
    b0 = next((b for b in bursts if len(b) >= 1 and b[0][2]), None)
    if b0:
        print("  first burst:")
        prev_end = None
        for (s, e, inside) in b0:
            by = " ".join(f"{c[0]:02X}" for c in inside)
            lead = (inside[0][1] - s) * 1e6 if inside else float("nan")
            tail = (e - (inside[-1][1] + 11 * bit)) * 1e6 if inside else float("nan")
            gap = f", {(s - prev_end) * 1e6:.1f} us since the previous DE fall" if prev_end else ""
            print(f"    DE {s:.6f}: {(e - s) * 1e6:8.1f} us high, bytes [{by}], lead {lead:6.1f} us, tail {tail:6.1f} us{gap}")
            prev_end = e
        starts = [c[1] for _, _, ins in b0 for c in ins]
        if len(starts) > 1:
            d = [(starts[i + 1] - starts[i]) * 1e6 for i in range(len(starts) - 1)]
            print(f"    start-to-start spacing of the characters: {min(d):.0f} .. {max(d):.0f} us (character time {11 * bit * 1e6:.0f} us)")
    if per:
        longest = max(per, key=lambda p: p[1] - p[0])
        print(f"  longest DE-high time: {(longest[1] - longest[0]) * 1e3:.3f} ms at t = {longest[0]:.3f} s")
    if a.rx is not None:
        rxe = edges(rows, a.rx)
        print(f"  RX channel {a.rx}: {len(rxe) - 1} edges")


if __name__ == "__main__":
    sys.exit(main())
