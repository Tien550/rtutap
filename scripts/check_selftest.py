"""Checks a captured UART0 log of the Phase 7a self-test firmware against the pass criteria of docs/phase7a_plan.md (criteria 1-5).

    python scripts/check_selftest.py selftest.log [--jumper]      (--jumper: criterion 5 is required, otherwise line_low_long lines must be absent)

Line formats: platform/ag32/rtutap_sniff/src/rtutap_fmt.h. Exit code 0 = all criteria met.
"""

import re
import sys

REQ = "01 03 00 00 00 01 84 0A"
RESP_HEAD = "01 03 02 12 34"
FRAME = re.compile(r"^\[(\d+)\.(\d{6})\] len=(\d+)(?: got=\d+)? CRC=(OK|BAD)( TX\??)?(?: ERR=(\S+))? gap=(-|\+[\d.]+ms)  ?(.*)$")
TXDONE = re.compile(r"^\[\d+\.\d{6}\] TX_DONE bytes=(\d+) flags=(\S+)$")


def main(path, jumper):
    lines = [l.rstrip("\r\n") for l in open(path, encoding="utf-8", errors="replace")]
    # only the last run counts (the capture can start with the tail of an earlier run)
    starts = [i for i, l in enumerate(lines) if l.startswith("RTUtap Phase 7a self-test")]
    if not starts:
        print("FAIL: no firmware banner in the log")
        return 1
    lines = lines[starts[-1]:]
    problems, notes = [], []
    frames, loop_frames, phase = [], [], None
    sniff_frames = 0
    low_on = low_off = 0
    for l in lines:
        if l.startswith("== phase SNIFF"):
            phase = "SNIFF"
        elif l.startswith("== phase LOOPBACK"):
            phase = "LOOPBACK"
        m = FRAME.match(l)
        if m:
            f = dict(len=int(m[3]), crc=m[4], tx=bool(m[5]), err=m[6], gap=None if m[7] == "-" else float(m[7][1:-2]), data=m[8], phase=phase, raw=l)
            frames.append(f)
            if phase == "LOOPBACK":
                loop_frames.append(f)
            else:
                sniff_frames += 1
                if not (jumper and f["data"] == "00" and f["err"] and "frm" in f["err"]):
                    problems.append(f"4: frame in a SNIFF phase: {l}")
        if "line_low_long ASSERTED" in l:
            low_on += 1
            if phase != "SNIFF":
                problems.append(f"line_low_long outside the SNIFF phase: {l}")
        if "line_low_long CLEARED" in l:
            low_off += 1
        for bad in ("OVERFLOW", "ev_overflow", "tx_overflow", "tx_wr_rejected", "tx_mode_rejected", "ERROR", "NOTE console dropped"):
            if bad in l:
                problems.append(f"3: {l}")
        m = TXDONE.match(l)
        if m and (m[2] != "none" or int(m[1]) not in (7, 8)):
            problems.append(f"3: unexpected TX_DONE: {l}")
        m = re.match(r"^\[[\d.]+\] STATUS (stream_errors|orphan_bytes|console_dropped_lines)=(\d+)$", l)
        if m and int(m[2]):
            problems.append(f"3: {l}")
    # criterion 1/2: group LOOPBACK frames into request / response / bad
    reqs = [f for f in loop_frames if f["data"] == REQ]
    resps = [f for f in loop_frames if f["data"].startswith(RESP_HEAD) and f["len"] == 7 and f["crc"] == "OK"]
    bads = [f for f in loop_frames if f["crc"] == "BAD"]
    others = [f for f in loop_frames if f not in reqs and f not in resps and f not in bads]
    for f in reqs:
        if not (f["len"] == 8 and f["crc"] == "OK" and f["tx"] and f["err"] is None):
            problems.append(f"1: bad request line: {f['raw']}")
    for f in resps:
        if not (f["tx"] and f["err"] is None):
            problems.append(f"1: bad response line: {f['raw']}")
        if f["gap"] is None or not (19.0 <= f["gap"] <= 21.5):
            problems.append(f"2: request -> response gap {f['gap']} ms outside 19.0 .. 21.5: {f['raw']}")
    for f in bads:
        if not (f["len"] == 7 and f["data"].startswith(RESP_HEAD) and f["data"].endswith("DE AD") and f["tx"]):
            problems.append(f"1: bad-CRC line wrong: {f['raw']}")
    for f in others:
        problems.append(f"1: unexpected frame in LOOPBACK: {f['raw']}")
    if len(reqs) < 20:
        problems.append(f"1: only {len(reqs)} requests seen (need >= 20: let the capture run >= 30 s)")
    if abs(len(reqs) - len(resps)) > 1:
        problems.append(f"1: {len(reqs)} requests but {len(resps)} responses")
    if len(bads) < len(reqs) // 5 - 1 or len(bads) > len(reqs) // 5 + 1:
        problems.append(f"1: {len(bads)} bad-CRC frames for {len(reqs)} cycles (expected one per 5)")
    if jumper and not (low_on and low_off):
        problems.append(f"5: line_low_long ASSERTED {low_on}x / CLEARED {low_off}x (jumper test needs both)")
    if not jumper and low_on:
        problems.append(f"5: line_low_long asserted without a jumper ({low_on}x): check the PIN_25 pull-up / wiring")
    gaps = [f["gap"] for f in resps if f["gap"] is not None]
    notes.append(f"{len(reqs)} requests, {len(resps)} responses, {len(bads)} bad-CRC frames, {sniff_frames} frames in SNIFF phases")
    if gaps:
        notes.append(f"response gap min/mean/max = {min(gaps):.3f} / {sum(gaps) / len(gaps):.3f} / {max(gaps):.3f} ms")
    print("\n".join(notes))
    if problems:
        print(f"FAIL ({len(problems)} problems, first 15):")
        print("\n".join(problems[:15]))
        return 1
    print("PASS: criteria 1-5 met")
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(args[0], "--jumper" in sys.argv))
