"""Checks a captured UART0 log of the Phase 7b firmware (docs/phase7b_plan.md).

    python scripts/check_selftest.py loopback.log                 LOOPBACK: the self-test ('T' / SW2) verdict line is "SELFTEST PASS ..." (decided in the firmware), the frame lines of
                                                                  the run are the expected ones (10 requests, 10 responses with rsp= 19.5..21.5 ms, 2 bad-CRC frames), no WARN lines
    python scripts/check_selftest.py sniff.log --sniff [--jumper]  SNIFF with nothing on the bus: banner, no frame lines, no WARN lines (with --jumper: line_low_long asserted and cleared)

Line formats: platform/ag32/rtutap_sniff/src/rtutap_fmt.h. Exit code 0 = all criteria met.
"""

import re
import sys

FRAME = re.compile(r"^\[(\d+)\.(\d{6})\] len=(\d+)(?: got=\d+)? CRC=(OK|BAD)( TX\??)?(?: ERR=(\S+))?(?: rsp=\+([\d.]+)ms)?  ?(.*)$")
REQ = "01 03 00 00 00 01 84 0A"
RESP = "01 03 02 12 34 B5 33"
BAD = "01 03 02 12 34 DE AD"


def main(path, sniff, jumper):
    lines = [l.rstrip("\r\n") for l in open(path, encoding="utf-8-sig", errors="replace")]
    starts = [i for i, l in enumerate(lines) if l.startswith(("RTUtap AG32 firmware (Phase 7b)", "RTUtap AG32 firmware (Phase 7c)"))]
    if not starts:
        print("FAIL: no Phase 7b/7c firmware banner in the log")
        return 1
    lines = lines[starts[-1]:]
    problems = []
    frames = [(m, l) for l in lines for m in [FRAME.match(l)] if m]
    warns = [l for l in lines if "] WARN " in l]
    if sniff:
        if not any("== mode SNIFF" in l for l in lines):
            problems.append("no '== mode SNIFF' line")
        if jumper:
            if not any("line_low_long asserted" in l for l in warns):
                problems.append("jumper test: no 'WARN line_low_long asserted'")
            if not any("line_low_long cleared" in l for l in lines):
                problems.append("jumper test: no 'line_low_long cleared'")
        else:
            problems += [f"frame line on an idle bus: {l}" for _, l in frames]
            problems += [f"WARN on an idle bus: {l}" for l in warns]
        print(f"{len(frames)} frame lines, {len(warns)} WARN lines")
    else:
        verdicts = [l for l in lines if l.startswith("SELFTEST PASS") or l.startswith("SELFTEST FAIL")]
        if not verdicts:
            problems.append("no SELFTEST verdict line (send 'T' in LOOPBACK mode)")
        else:
            print(verdicts[-1])
            if not verdicts[-1].startswith("SELFTEST PASS"):
                problems.append("the firmware reports " + verdicts[-1])
        last = max((i for i, l in enumerate(lines) if l.startswith("SELFTEST start")), default=None)
        if last is None:
            problems.append("no 'SELFTEST start' line")
        else:
            run = [l for l in lines[last:] if FRAME.match(l)]
            data = [FRAME.match(l).group(8).strip() for l in run]
            if data.count(REQ) != 10 or data.count(RESP) != 10 or data.count(BAD) != 2 or len(data) != 22:
                problems.append(f"frame lines of the run: {data.count(REQ)} requests, {data.count(RESP)} responses, {data.count(BAD)} bad, {len(data)} total (expected 10 / 10 / 2 / 22)")
            rsp = [float(FRAME.match(l).group(7)) for l in run if FRAME.match(l).group(7)]
            if len(rsp) != 10 or not all(19.5 <= r <= 21.5 for r in rsp):
                problems.append(f"response times {rsp}")
            elif rsp:
                print(f"response time min/max {min(rsp):.3f} / {max(rsp):.3f} ms")
            problems += [f"WARN during the run: {l}" for l in lines[last:] if "] WARN " in l]
    if problems:
        print(f"FAIL ({len(problems)} problems):")
        print("\n".join(problems[:15]))
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sys.exit(main(args[0], "--sniff" in sys.argv, "--jumper" in sys.argv))
