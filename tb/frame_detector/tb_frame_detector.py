"""cocotb tests for frame_detector (SPEC section 5, docs/frame_detector.md). One cell = one (CLK_HZ, BAUD, MODE).

SCENARIO=normal runs every test below except the two special ones; SCENARIO=rollover (TS_W=1: a rollover every 2 us) runs only
rollover_collisions; SCENARIO=volume runs only long_frames_saturate."""

import os
import random

import bisect

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time
from common.baud import baud_inc
from common.crc import append_crc, crc16
from common.uartlib import report_dir

from fdlib import (
    BAUD, CLK_HZ, COMBOS, COMBOS3, FIXED, FULL, PERIOD_PS, SMOKE, Bench, Script, clk_edge_after, compare, declared_regs,
    model_events, random_frame, cfg_word, PAR_EVEN, PAR_NONE, PAR_ODD,
)

SCENARIO = os.environ.get("SCENARIO", "normal")
NORMAL = SCENARIO == "normal"
LOW_BAUD = BAUD < 9600                       # 1200: shrink the workloads, a character is 9 ms
# A simulated millisecond costs 4-8x more wall time at 48 / 100 MHz and a character is 9 ms at 1200 baud: the exhaustive sweeps
# (all 6 parity/stop combos, all override cases) run in the cheap 12 MHz cells from 9600 baud up; elsewhere the same logic is
# checked with one combo / fewer cases. The logic does not depend on the clock or the baud, only its units do.
HEAVY = CLK_HZ > 12_000_000
REDUCED = HEAVY or LOW_BAUD
BIG_FRAMES = BAUD >= 115200 or (BAUD >= 38400 and CLK_HZ <= 48_000_000)


async def new_bench(dut, par=PAR_EVEN, stop2=0, baud=None):
    b = Bench(dut)
    await b.setup()
    b.set_line(baud or BAUD, par, stop2)
    await ClockCycles(dut.clk, 6)            # synchronizer flush, first tick16
    return b


def rb():
    return random.randrange(256)


def name_of(par, stop2):
    return f"{BAUD} baud {'NEO'[par]}{2 if stop2 else 1}"


def combos_for_threshold_tests():
    """The thresholds depend on the character length (cb = 10, 11, 12) only in character-time mode, and the 12 MHz cells are
    the cheap ones: all combos there, one elsewhere (three in the full matrix). Fixed timings: one combo."""
    if FIXED or REDUCED:
        return COMBOS[:1]
    return COMBOS


# ---- normal traffic ---------------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def frames_normal(dut):
    """Random Modbus frames (good / bad CRC, 1..9 bytes), gaps below t1.5, silences above t3.5: SOF / BYTE... / EOF with
    the right data, flags, counts, timestamps and EOF emission time. Also measures the start_edge latency."""
    b = await new_bench(dut)
    nf = 2 if (SMOKE or LOW_BAUD) else 4 if HEAVY else 6 if not FULL else 8
    lats = []
    for par, stop2 in COMBOS:
        b.set_line(BAUD, par, stop2)
        t15, t35, band = b.thresholds()
        b.clear()
        sc = Script(b)
        max_gap_bits = max(0.0, (t15 - band) / b.bit_ps - 2)
        for f in range(nf):
            if f:
                sc.idle(t35 + band + random.uniform(0.15, 1.0) * t35)
            n = random.choice([1, 2, 3, 4, 4, 5, 6, 8, 9]) if not LOW_BAUD else random.choice([3, 4, 5])
            data = random_frame(n, good_crc=random.random() < 0.7)
            sc.frame(data, gap_bits=lambda: random.choice([0, 0, 0.5, 1.0, min(3.0, max_gap_bits)]))
        await sc.run()
        compare(b, name_of(par, stop2), b.events, model_events(b, sc.chars), eof_idle=True)
        assert len(b.start_t) == len(sc.chars), f"{len(b.start_t)} start_edge pulses for {len(sc.chars)} characters"
        lats += [(t - c.start) / PERIOD_PS for t, c in zip(b.start_t, sc.chars)]
    assert all(2.0 < x <= 3.0 + 1e-6 for x in lats), f"start_edge latency out of (2, 3] clocks: {min(lats):.2f}..{max(lats):.2f}"
    (report_dir() / f"fd_start_latency_{CLK_HZ // 1000}kHz_{BAUD}.txt").write_text(
        f"start_edge pulse after the real falling edge: {min(lats):.2f} .. {max(lats):.2f} clocks "
        f"({min(lats) * PERIOD_PS / 1e3:.1f} .. {max(lats) * PERIOD_PS / 1e3:.1f} ns), {len(lats)} characters, "
        f"CLK_HZ {CLK_HZ}; the timestamp register samples it one clock later\n")


# ---- exact thresholds ----------------------------------------------------------------------------------------------------
async def run_items(b, first, items, what, first_cfg=None):
    """Characters with the given idle gaps (ps) between them; `first` = (par, stop2) of the first character, items =
    [(gap_ps, par, stop2, side)] for the following ones (side = signals to set at the start of the gap, e.g. line_cfg). The exact
    oracle counts the ticks the detector must have seen in each gap; the DUT's event stream must equal the one built from those
    decisions. Returns (decisions, counts, chars)."""
    b.dut.line_cfg.value = cfg_word(*first) if first_cfg is None else first_cfg   # a previous chain may have left another format
    await ClockCycles(b.dut.clk, 3)
    b.clear()
    b.trace_on()
    sc = Script(b, par=first[0], stop2=first[1])
    sc.char(rb())
    for gap, par, stop2, side in items:
        sc.idle(gap, side=side)
        sc.char(rb(), par=par, stop2=stop2)
    _, t35_max, band = b.thresholds(cb=12)          # the longest character format: the silence a final EOF needs
    await sc.run(tail_ps=t35_max + band + 40 * PERIOD_PS + 2 * b.bit_ps)
    b.trace_off()
    chars = sc.chars
    assert len(b.t_valid) == len(chars), f"{what}: {len(b.t_valid)} valid pulses for {len(chars)} characters"
    decisions, counts = [], []
    for j in range(1, len(chars)):
        g16, gus = b.gap_counts(b.t_valid[j - 1], chars[j].start)
        l16, lus = b.gap_counts(b.t_valid[j - 1], chars[j].start, late=True)
        (u15, n15), (u35, n35) = b.count_thresholds(chars[j - 1].cb)
        g15, g35 = (l16 if u15 == "t16" else lus), (g16 if u35 == "t16" else gus)
        new = g35 >= n35
        decisions.append((new, g15 > n15 and not new))
        counts.append((g15, g35))
    compare(b, what, b.events, model_events(b, chars, decisions=decisions))
    return decisions, counts, chars


async def exact_chain(b, gaps, par, stop2, what, sides=None):
    return await run_items(b, (par, stop2), [(g, par, stop2, (sides or {}).get(i)) for i, g in enumerate(gaps)], what)


def probe_gaps(center_ps, unit_ps, span=2.5, step=1 / 3):
    n = int(span / step)
    return [center_ps + k * step * unit_ps for k in range(-n, n + 1)]


async def sweep_threshold(b, which, par, stop2, what):
    """Gaps around t1.5 (which = 15: the violation flag flips) or t3.5 (35: the frame splits) in 1/3-unit steps, then every
    clock across the interval where the decision flipped (the start edge moves over the tick that crosses the threshold:
    EOF-vs-start-edge race). Exact oracle on every gap."""
    t15, t35, _ = b.thresholds(cb=b.cb)
    (u15, n15), (u35, n35) = b.count_thresholds(b.cb)
    center, unit, n = (t15, u15, n15) if which == 15 else (t35, u35, n35)
    unit_ps = b.tick_ps if unit == "t16" else 1e6
    if unit == "t16":
        gaps = probe_gaps(center, unit_ps, span=2.0 if SMOKE else 2.5)
    else:
        # the us counters start at char_end, which sits on the tick16 grid: up to 1/16 bit earlier than the true end of the
        # character, so the flip is up to one tick16 below the nominal gap
        shift = -0.5 * b.tick_ps
        span = 2.5 + 0.5 * b.tick_ps / 1e6
        gaps = probe_gaps(center + shift, unit_ps, span=span, step=max(1 / 3, span / 8))
    dec, cnt, _ = await exact_chain(b, gaps, par, stop2, f"{what} coarse")
    idx = 0 if which == 35 else 1
    vals = [d[idx] for d in dec]
    assert True in vals and False in vals, (f"{what}: the decision never flipped over the sweep: {vals}; counts (g15, g35) "
                                            f"{cnt}, thresholds {b.count_thresholds(b.cb)}, gaps {[round(g / 1e6, 1) for g in gaps]} us")
    # The counting grid sits at a different phase against every character's end, so the decision is monotone in the gap only
    # up to +-1 unit: it flips inside a mixed region. The first True and the last False delimit it.
    first_true, last_false = vals.index(True), len(vals) - 1 - vals[::-1].index(False)
    lo_i, hi_i = max(0, min(first_true, last_false) - 1), max(first_true, last_false)
    assert gaps[hi_i] - gaps[lo_i] <= 3.1 * unit_ps + (b.tick_ps if unit == "us" else 0), \
        f"{what}: decision not settled within 3 units of the threshold: {vals}"
    seen = {c[1 - idx] for c in cnt}       # counts are (g15, g35), decisions are (new, violation)
    # the counts either side of the decision: t3.5 splits at count >= T (T-1 and T), t1.5 flags at count > T (T and T+1); a
    # >= vs > or off-by-one mutant is only visible when the count is exactly one of these
    need = {n - 1, n} if which == 35 else {n, n + 1}
    if SMOKE:
        return
    lo, hi = gaps[lo_i], gaps[hi_i]
    steps = int((hi - lo) / PERIOD_PS)
    stride = max(1, -(-steps // (24 if REDUCED else 80 if FULL else 30)))
    fine = [lo + k * PERIOD_PS for k in range(0, steps + 2, stride)]
    dec2, cnt2, _ = await exact_chain(b, fine, par, stop2, f"{what} fine")
    seen |= {c[1 - idx] for c in cnt2}
    # Each character meets the counting grid at its own phase, so which counts a probe lands on is pseudo-random: add random
    # probes around the mixed region until the counts above have been seen (each probe is checked against the oracle anyway).
    for _ in range(8):
        if need <= seen:
            break
        extra = [random.uniform(lo - unit_ps, hi + unit_ps) for _ in range(12 if LOW_BAUD else 24)]
        dec3, cnt3, _ = await exact_chain(b, extra, par, stop2, f"{what} extra")
        seen |= {c[1 - idx] for c in cnt3}
    assert need <= seen, f"{what}: the sweeps never counted exactly {sorted(need)}: saw {sorted(seen)}"


@cocotb.test(skip=not NORMAL)
async def gap_thresholds_exact(dut):
    """t1.5 and t3.5 for the parity/stop combos (character-time units: tick16, 24 / 56 per character bit) or the fixed
    750 / 1750 us (above 19200 baud): exact tick counting around each threshold, then clock by clock at the flip."""
    b = await new_bench(dut)
    for par, stop2 in combos_for_threshold_tests():
        b.set_line(BAUD, par, stop2)
        await sweep_threshold(b, 35, par, stop2, f"t3.5 {name_of(par, stop2)}")
        await sweep_threshold(b, 15, par, stop2, f"t1.5 {name_of(par, stop2)}")


@cocotb.test(skip=not NORMAL)
async def register_overrides(dut):
    """T15 / T35 overrides: 16-bit us, 0 = auto, independent per threshold, T35 wins when T35 <= T15; exact oracle."""
    b = await new_bench(dut)
    par, stop2 = PAR_EVEN, 0
    auto15, auto35, _ = b.thresholds()
    a15, a35 = int(auto15 / 1e6), int(auto35 / 1e6)
    cases = [("o35 only", 0, int(a35 * 0.6) + 3)]
    if not REDUCED:
        cases += [("o15 only", int(a15 * 0.5) + 2, 0), ("o35 below o15 (o35 wins)", int(a35 * 0.7) + 5, int(a35 * 0.4) + 5)]
    if FULL and not SMOKE and not REDUCED:
        cases += [("both", int(a35 * 0.3) + 5, int(a35 * 0.8) + 5), ("o35 above auto", 0, int(a35 * 1.5) + 3)]
    for name, o15, o35 in cases:
        b.set_overrides(o15, o35)
        for which in ((35,) if SMOKE or REDUCED else (35, 15)):
            if which == 15 and o15 and o35 and o35 <= o15:
                continue                       # T35 wins: gaps around T15 are already frame ends, nothing flips at T15
            if which == 35 and not o35 and not FULL:
                continue                       # an o15-only case: t3.5 stays automatic, covered by gap_thresholds_exact
            await sweep_threshold(b, which, par, stop2, f"override {name} (o15={o15}, o35={o35}) t{'1.5' if which == 15 else '3.5'}")
    b.set_overrides(0, 0)
    await sweep_threshold(b, 35, par, stop2, "override cleared (0 = auto)")


# ---- errors inside a frame, breaks --------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def errors_in_frame(dut):
    """Parity error, framing error and break inside a frame: BYTE flags, the frame goes on, EOF aggregates the flags; a break
    pauses the silence timers, so the frame closes t3.5 after the line is high again (EOF stamped at the end of the break
    character)."""
    b = await new_bench(dut)
    for par, stop2 in ([(PAR_EVEN, 0)] if SMOKE or HEAVY else [(PAR_EVEN, 0), (PAR_ODD, 1)]):
        b.set_line(BAUD, par, stop2)
        t15, t35, band = b.thresholds()
        bit = b.bit_ps
        cb = b.cb
        small = lambda: random.choice([0, 0.5, 1.0])
        b.clear()
        sc = Script(b)
        sc.idle_bits(2)
        gap = t35 + band + 0.3 * t35
        # 1. parity errors and framing errors (a stop bit held low; a character after it needs an idle bit to show its edge) in a
        #    frame whose CRC is good: the characters with errors are still part of the CRC (crc_ok = 1 together with the flags)
        d = random_frame(6)
        sc.char(d[0]).idle_bits(small()).char(d[1], bad_parity=True).idle_bits(small())
        sc.char(d[2], stop_low=(stop2,)).idle_bits(1.0).char(d[3]).idle_bits(small()).char(d[4], bad_parity=True, stop_low=(0,))
        sc.idle_bits(1.0).char(d[5])
        sc.idle(gap)
        # 2. a break in the middle of a frame (held for 1.5 characters), the frame continues after it
        sc.char(rb()).idle_bits(small()).char(rb()).brk(1.5 * cb * bit).idle_bits(1.0).char(rb()).idle_bits(small()).char(rb())
        sc.idle(gap)
        # 3. a break that ends a frame, held for 2 x t3.5: EOF only 3.5 characters after the line is released
        sc.char(rb()).idle_bits(small()).char(rb()).idle_bits(small()).char(rb()).brk(2 * t35)
        sc.idle(gap)
        # 4. errors on the first character of a frame (the first character takes a different path than the others)
        sc.char(rb(), bad_parity=True).idle_bits(small()).char(rb()).idle_bits(small()).char(rb())
        sc.idle(gap)
        sc.char(rb(), stop_low=(stop2,)).idle_bits(1.0).char(rb()).idle_bits(small()).char(rb())
        sc.idle(gap)
        sc.char(rb()).idle_bits(small()).char(rb()).idle_bits(small()).char(rb()).idle_bits(small()).char(rb())
        await sc.run()
        compare(b, f"errors {name_of(par, stop2)}", b.events, model_events(b, sc.chars), llow_ok=True)
        # only the break held for 2 x t3.5 is a stuck-low line; the 1.5-character break and every normal character are not
        assert len(b.llow_rises) == 1 and len(b.llow_falls) == 1, f"line_low_long rises {b.llow_rises}, falls {b.llow_falls}"
        flags = [e.flags for e in b.events if e.type == 2]
        assert any(f & 1 for f in flags) and any(f & 2 for f in flags) and any(f & 4 for f in flags), "an error flag never showed"
        first_eof = next(e for e in b.events if e.type == 3)
        assert first_eof.flags & 0x07 == 0x07, f"good-CRC frame with parity and framing errors: EOF flags {first_eof.flags:#04x}"


# ---- lengths ----------------------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def frame_lengths(dut):
    """1, 2, 3, 4, 5 bytes (too_short below 4); 256 (the maximum) and 257 (too_long) bytes where the simulation is affordable;
    BYTE events keep flowing for every character."""
    b = await new_bench(dut)
    b.set_line(BAUD, PAR_NONE, 0)
    t15, t35, band = b.thresholds()
    sizes = [1, 2, 3, 4, 5]
    if BIG_FRAMES and not SMOKE:
        sizes += [256, 257] + ([300] if FULL else [])
    b.clear()
    sc = Script(b)
    for n in sizes:
        sc.frame([rb() for _ in range(n)], gap_bits=0)
        sc.idle(t35 + band + 0.3 * t35)
    await sc.run()
    compare(b, f"lengths {name_of(PAR_NONE, 0)}", b.events, model_events(b, sc.chars))
    eofs = [e for e in b.events if e.type == 3]
    assert [e.aux for e in eofs] == sizes
    assert [bool(e.flags & 0x10) for e in eofs] == [n < 4 for n in sizes] and [bool(e.flags & 0x20) for e in eofs] == [n > 256 for n in sizes]


@cocotb.test(skip=SCENARIO != "volume")
async def long_frames_saturate(dut):
    """Frames of 4094 / 4095 / 4096 / 4100 bytes: the EOF count saturates at 4095, too_long stays set, every BYTE is delivered."""
    b = await new_bench(dut, PAR_NONE, 0)
    t15, t35, band = b.thresholds()
    sizes = [4094, 4095, 4096, 4100]
    b.clear()
    sc = Script(b)
    for n in sizes:
        sc.frame([rb() for _ in range(n)], gap_bits=0)
        sc.idle(t35 + band + 0.3 * t35)
    await sc.run()
    compare(b, "long frames", b.events, model_events(b, sc.chars), ts_check=False)
    assert [e.aux for e in b.events if e.type == 3] == [4094, 4095, 4095, 4095]
    assert sum(e.type == 2 for e in b.events) == sum(sizes)


# ---- CRC wiring ------------------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def crc_wiring(dut):
    """crc_ok per frame: good, bad, good right after a bad one (first byte clears), a 3-byte frame whose residual is 0 (crc_ok
    and too_short), a frame that starts with 0x00, a good frame with an extra byte (bad), the CRC sampled after the last byte."""
    b = await new_bench(dut, PAR_NONE, 0)
    t15, t35, band = b.thresholds()
    good = [0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A]          # SPEC section 5: CRC bytes 84 0A
    frames = [good, good[:-1] + [good[-1] ^ 0x10], random_frame(7), list(append_crc([0x00, rb(), rb(), rb()])), good + [0x77],
              random_frame(8), random_frame(3), [0xFF, 0xFF, 0xFF, 0xFF], good]       # random_frame(3): 1 byte + its CRC
    b.clear()
    sc = Script(b)
    for i, f in enumerate(frames):
        if i:
            sc.idle(t35 + band + random.uniform(0.1, 0.4) * t35)
        sc.frame(f, gap_bits=0)
    await sc.run()
    compare(b, "crc", b.events, model_events(b, sc.chars))
    oks = [e.flags & 1 for e in b.events if e.type == 3]
    assert oks == [int(crc16(f) == 0) for f in frames], f"crc_ok per frame {oks}"
    assert oks[:5] == [1, 0, 1, 1, 0] and oks[5:7] == [1, 1] and oks[-1] == 1, f"designed frames: {oks}"
    assert [bool(e.flags & 0x10) for e in b.events if e.type == 3][6] is True, "the 3-byte frame must be too_short"


# ---- configuration changes ---------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL or FIXED)
async def config_changes(dut):
    """line_cfg is frozen from every start_edge: the gap before a character uses the thresholds of the character before it,
    the gap after it the new ones; while idle (after an EOF) the config follows the live value. Exact oracle on each gap."""
    b = await new_bench(dut)
    cfg = lambda par, s2: {"line_cfg": cfg_word(par, s2)}
    tick = b.tick_ps
    E1, N1, O2 = (PAR_EVEN, 0), (PAR_NONE, 0), (PAR_ODD, 1)
    for name, a, c, ticks_between in (("t3.5 E1->N1", E1, N1, 590), ("t3.5 N1->O2", N1, O2, 600)):
        # a: first character; c: the second, sent in the new format right after the config change. The gap before c is
        # judged with a's threshold (616 / 560 ticks), the gap after c with c's own (560 / 672).
        items = [(ticks_between * tick, c[0], c[1], cfg(*c)), (ticks_between * tick, c[0], c[1], None)]
        dec, cnt, chars = await run_items(b, a, items, f"config {name}")
        t35a, t35c = 56 * chars[0].cb, 56 * chars[1].cb
        assert dec[0][0] == (cnt[0][1] >= t35a) and dec[1][0] == (cnt[1][1] >= t35c)
        assert dec[0][0] != dec[1][0], f"{name}: both gaps judged alike {dec} - the test would not tell frozen from live config"
    # t1.5: 250 ticks is above 240 (N1) and below 264 (E1)
    items = [(250 * tick, N1[0], N1[1], cfg(*N1)), (250 * tick, N1[0], N1[1], None)]
    dec, cnt, chars = await run_items(b, E1, items, "config t1.5 E1->N1")
    assert dec[0][1] is False and dec[1][1] is True, f"t1.5 E1->N1: {dec} {cnt}"
    # while idle the config follows the live value: after an EOF, switch to O2, send two characters 640 ticks apart
    # (below O2's t3.5 = 672, above N1's 560): the pair stays in one frame
    items = [(b.thresholds()[1] * 1.3, O2[0], O2[1], cfg(*O2)), (640 * tick, O2[0], O2[1], None)]
    dec, cnt, chars = await run_items(b, N1, items, "config follows live value while idle")
    assert dec[0][0] is True and dec[1][0] is False, f"idle config: {dec}"
    # line_cfg parity code 3 means "no parity" (as in uart_rx): 590 ticks is above t3.5 of a 10-bit character (560), below an
    # 11-bit one's (616)
    dec, cnt, chars = await run_items(b, N1, [(590 * tick, N1[0], N1[1], None)], "line_cfg parity code 3", first_cfg=3)
    assert dec[0][0] is True, f"parity code 3 not treated as 'none': {dec}"
    b.set_line(BAUD, PAR_EVEN, 0)


@cocotb.test(skip=not NORMAL or SMOKE)
async def baud_change_between_frames(dut):
    """The baud rate changes right after a frame's last character (the t3.5 silence is still running) and before the next one:
    exactly one EOF for the first frame, no lost or doubled characters, the second frame decodes at the new rate."""
    for baud2 in ([BAUD * 2] if BAUD <= 9600 else [BAUD // 2]):
        b = await new_bench(dut)
        t15, t35, band = b.thresholds()
        b.clear()
        sc1 = Script(b)
        sc1.frame(random_frame(5), gap_bits=0)
        # the second frame at baud2: start it after both silences (old and new t3.5) have certainly passed
        t35_new = b.thresholds(baud=baud2)[1]
        sc1.idle(max(t35, t35_new) * 1.3 + band, side={"baud_inc": baud_inc(CLK_HZ, baud2)})
        await sc1.run(tail_ps=0)
        b.baud = baud2
        sc2 = Script(b)
        sc2.frame(random_frame(6), gap_bits=0)
        await sc2.run()
        compare(b, f"baud {BAUD}->{baud2}", b.events, model_events(b, sc1.chars, final_eof=True) + model_events(b, sc2.chars),
                timing=False)
        b.set_line(BAUD, PAR_EVEN, 0)


# ---- reset and power-up ----------------------------------------------------------------------------------------------
async def after_reset_frame(b, what, ev_start):
    """A fresh frame after a reset: events from index ev_start on are exactly SOF, BYTEs, EOF of that frame."""
    sc = Script(b)
    sc.frame(random_frame(6), gap_bits=0)
    await sc.run()
    compare(b, what, b.events[ev_start:], model_events(b, sc.chars))


@cocotb.test(skip=not NORMAL)
async def reset_mid_frame(dut):
    """Reset in the middle of a character, between characters, in the t3.5 timer, in the clock where valid is high and in the
    clock where SOF is output: nothing comes out after the reset (no EOF, no BYTE, no SOF); the next frame is complete and
    counts from 1."""
    for kind in ("mid_char", "between_chars", "in_timer", "valid_clock", "sof_clock"):
        b = await new_bench(dut)
        t15, t35, band = b.thresholds()
        b.clear()
        sc = Script(b)
        # the script ends where the reset hits, so that no character arrives after it (events 1, 2, 3 = SOF, BYTE c0, BYTE c1)
        sc.char(rb())
        if kind != "sof_clock":
            sc.idle_bits(1).char(rb())
        if kind == "mid_char":      # a third character cut short: start bit and three data bits, then idle
            sc.idle_bits(1)
            sc.segs.extend([(b.bit_ps, 0, "S"), (3 * b.bit_ps, 1, "")])
            sc.t += 4 * b.bit_ps
        tail = 2.5 * t35 + band

        async def trigger():
            if kind == "valid_clock":
                for _ in range(2):
                    await RisingEdge(dut.valid)          # the second character's valid: no BYTE c1 may come out
            elif kind == "sof_clock":
                await b.wait_events(1)                   # SOF is valid in this clock: no BYTE c0 may follow
                await Timer(1, "ps")
            elif kind == "mid_char":
                await b.wait_events(3)
                await Timer(int(3.0 * b.bit_ps), "ps")   # inside the cut-short character (its data bits)
            elif kind == "between_chars":
                await b.wait_events(3)
                await Timer(int(1.0 * b.bit_ps), "ps")   # in the idle bit after the last character
            else:                                        # in_timer: half way through the silence after the last character
                await b.wait_events(3)
                await Timer(int(t35 * 0.5), "ps")
            await b.pulse_reset(3)
            b.t_reset = b.origin_ps

        b.t_reset = None
        task = cocotb.start_soon(trigger())
        await sc.run(tail_ps=tail)
        await task
        assert b.t_reset is not None, f"{kind}: the trigger never fired"
        got_before = [e for e in b.events if e.t_ps <= b.t_reset]
        after = [e for e in b.events if e.t_ps > b.t_reset]
        assert not after, f"{kind}: {len(after)} events after reset: {after[:3]}"
        exp = model_events(b, sc.chars, final_eof=False)
        compare(b, f"reset {kind}", got_before, exp, prefix=True, timing=False)
        assert not [e for e in got_before if e.type == 3], f"{kind}: an EOF came out although the reset cut the frame"
        await after_reset_frame(b, f"after reset {kind}", len(b.events))


@cocotb.test(skip=not NORMAL)
async def power_up_without_reset(dut):
    """FPGA configuration state: every register 0 and NO reset pulse, rxd idle high -> no events, line_low_long low, bus_idle
    low (the cold-start silence has not been seen yet); the first frame is complete (SOF, BYTEs, EOF, count from 1)."""
    regs = {"u_fd": declared_regs("rtl/frame_detector.v"), "u_rx": declared_regs("rtl/uart_rx.v"),
            "u_baud": declared_regs("rtl/baud_gen.v"), "u_ts": declared_regs("rtl/timestamp.v")}
    assert {"in_frame", "count", "ts_start"} <= regs["u_fd"] and {"recv", "rx_s1"} <= regs["u_rx"] and "acc" in regs["u_baud"], regs
    b = Bench(dut)
    await b.setup(do_reset=False)
    zeroed = 0
    for inst, names in regs.items():
        for n in sorted(names):
            if hasattr(getattr(dut, inst), n):      # not the variables local to a function
                getattr(getattr(dut, inst), n).value = 0
                zeroed += 1
    for n in sorted(declared_regs("rtl/crc16_modbus.v")):
        if hasattr(dut.u_fd.u_crc, n):
            getattr(dut.u_fd.u_crc, n).value = 0
            zeroed += 1
    assert zeroed > 45, f"only {zeroed} registers zeroed: register scan broken"
    b.set_line(BAUD, PAR_EVEN, 0)
    b.origin_ps = get_sim_time("ps")          # every counter, the timestamp's included, starts from 0 here
    await ClockCycles(dut.clk, 80)
    assert not b.events and int(dut.line_low_long.value) == 0 and int(dut.bus_idle.value) == 0, \
        f"activity after power-up: {b.events[:2]}, line_low_long {int(dut.line_low_long.value)}, bus_idle {int(dut.bus_idle.value)}"
    await after_reset_frame(b, "first frame after power-up", 0)


@cocotb.test(skip=not NORMAL)
async def line_low_through_reset(dut):
    """rxd held low during and after reset: no character, no event; line_low_long rises after t3.5; when the line goes high
    the flag drops and the next frame is received."""
    b = Bench(dut)
    await b.setup(rxd=0, reset_cycles=5)
    b.set_line(BAUD, PAR_EVEN, 0)
    t15, t35, band = b.thresholds()
    await Timer(int(t35 - band - 4 * PERIOD_PS), "ps")
    assert int(dut.line_low_long.value) == 0, "line_low_long before t3.5 of low line"
    await Timer(int(2 * band + 8 * PERIOD_PS), "ps")
    assert int(dut.line_low_long.value) == 1, "line_low_long not set t3.5 after the line went low (held low through reset)"
    assert int(dut.bus_idle.value) == 0
    await Timer(int(2 * t35), "ps")
    assert not b.events and not b.start_t, f"events with the line held low: {b.events[:2]}"
    dut.rxd.value = 1
    await ClockCycles(dut.clk, 5)
    assert int(dut.line_low_long.value) == 0, "line_low_long still set after the line is high"
    assert int(dut.bus_idle.value) == 0, "bus_idle high right after a line held low through reset went high (t3.5 not yet seen)"
    await Timer(int(3 * b.bit_ps), "ps")
    b.clear()
    await after_reset_frame(b, "frame after a line held low through reset", 0)


# ---- cold start: bus_idle stays low until t3.5 of silence has been seen ------------------------------------------------------
async def cold_bench(dut, par, stop2):
    """Reset with the line config already applied (the cold silence is measured with the live config), activity monitors on."""
    b = Bench(dut)
    await b.setup(do_reset=False)
    dut.rst.value = 1
    b.set_line(BAUD, par, stop2)
    b.idle_r, b.act_end = [], []

    async def watch(sig, val, lst):
        while True:
            await cocotb.triggers.Edge(sig)
            if sig.value.is_resolvable and int(sig.value) == val:
                lst.append(get_sim_time("ps"))

    cocotb.start_soon(watch(dut.bus_idle, 1, b.idle_r))
    cocotb.start_soon(watch(dut.rxd_s, 1, b.act_end))        # the line is high again: the silence counts from here ...
    cocotb.start_soon(watch(dut.busy, 0, b.act_end))         # ... and uart_rx is done with a false start
    b.trace_on()
    await b.reset(3)
    return b


def cold_expected(b):
    """Exact time bus_idle must rise: the T-th tick of the t3.5 unit (tick16 or us) counted from the last activity, plus two clocks
    (counter -> quiet flop -> bus_idle). Ticks visible from the clock where cnt_en is visible count (t_k >= end of activity)."""
    ea = max([b.origin_ps] + b.act_end) + PERIOD_PS             # the registered enable resumes the counters one clock later
    unit, n = b.count_thresholds()[1]
    src = b.t16 if unit == "t16" else b.tus
    i = bisect.bisect_left(src, ea)
    assert i + n <= len(src), f"oracle: only {len(src) - i} ticks after the last activity, need {n}"
    return src[i + n - 1] + 2 * PERIOD_PS


async def cold_wait(b, what, t35, band):
    """Let the silence run out (and a margin), then compare the rise of bus_idle with the oracle."""
    await Timer(int(1.0 * t35 + band + 10 * b.bit_ps), "ps")
    await Timer(int(0.3 * t35), "ps")                         # ticks for the oracle, and time for a late (or early) rise
    rises = [t for t in b.idle_r if t > b.origin_ps]
    want = cold_expected(b)
    assert rises, f"{what}: bus_idle never rose (expected {(want - b.origin_ps) / 1e6:.2f} us after the reset)"
    assert rises[-1] == want, (f"{what}: bus_idle rose {(rises[-1] - want) / PERIOD_PS:+.0f} clocks from the exact "
                               f"t3.5 expectation ({len(rises)} rises)")
    assert len(rises) == 1, f"{what}: bus_idle rose {len(rises)} times: {rises}"
    assert int(b.dut.bus_idle.value) == 1, f"{what}: bus_idle fell again"


@cocotb.test(skip=not NORMAL)
async def cold_start_silence(dut):
    """After a reset bus_idle is low until t3.5 of line-high silence has been seen: exact tick count (character-time, fixed 1750 us and
    override units); glitches restart the silence; a character during the wait postpones bus_idle to its EOF; a reset after the
    bus was quiet clears it again."""
    combos = COMBOS[:1] if (REDUCED or SMOKE) else COMBOS3
    for par, stop2 in combos:
        b = await cold_bench(dut, par, stop2)
        for o35 in ([0] if SMOKE or LOW_BAUD else [0, int(b.thresholds()[1] / 1e6 * 0.6) + 3]):
            b.set_overrides(0, o35)
            await b.pulse_reset(3)
            b.idle_r.clear()
            t15, t35, band = b.thresholds()
            what = f"{name_of(par, stop2)} o35={o35}"
            # 1. plain silence from reset: low right after the reset and until the exact tick
            await ClockCycles(dut.clk, 4)
            assert int(dut.bus_idle.value) == 0, f"{what}: bus_idle high right after reset"
            await cold_wait(b, what + " plain", t35, band)
            # 2. a reset after the bus was quiet clears it, the silence starts again (same exact rise, once)
            await b.pulse_reset(3)
            b.idle_r.clear()
            await ClockCycles(dut.clk, 4)
            assert int(dut.bus_idle.value) == 0, f"{what}: bus_idle still high after a reset"
            # 3. glitches in the silence restart it (also one close to the end)
            for w_bits, frac in ((0.25, 0.5), (0.4, 0.93), (0.25, 0.3), (0.4, 0.8)):
                await Timer(int(frac * t35 + random.uniform(0, PERIOD_PS)), "ps")
                dut.rxd.value = 0
                await Timer(int(max(w_bits * b.bit_ps, 4 * PERIOD_PS)), "ps")
                dut.rxd.value = 1
                await Timer(int(b.bit_ps), "ps")
            await cold_wait(b, what + " glitches", t35, band)
            # 4. a character in the middle of the wait: no bus_idle until its EOF
            await b.pulse_reset(3)
            b.idle_r.clear()
            b.clear()
            await Timer(int(0.9 * t35), "ps")
            sc = Script(b)
            sc.char(rb())
            await sc.run()
            assert b.events and b.events[-1].type == 3, f"{what}: no EOF: {b.events}"
            assert b.idle_r == [b.events[-1].t_ps], f"{what}: bus_idle rises {b.idle_r}, expected exactly one, at the EOF {b.events[-1].t_ps}"
            # 5. on a quiet bus the line goes low: bus_idle follows the synchronized line at once (never high while rxd_s is low)
            await ClockCycles(dut.clk, 5)
            assert int(dut.bus_idle.value) == 1, f"{what}: bus_idle low on a quiet bus"
            await Timer(int(random.uniform(1, PERIOD_PS)), "ps")
            dut.rxd.value = 0
            for _ in range(12):
                await FallingEdge(dut.clk)
                assert not (int(dut.rxd_s.value) == 0 and int(dut.bus_idle.value) == 1), f"{what}: bus_idle high while the synchronized line is low"
            dut.rxd.value = 1
    b.set_overrides(0, 0)


# ---- glitches --------------------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def glitches(dut):
    """Low glitches (< 1/2 bit) between the characters of a frame, in the silence before EOF and on an idle line: no extra
    events, the frame is unchanged, EOF is late by at most the pause the glitch causes."""
    b = await new_bench(dut)
    par, stop2 = PAR_EVEN, 0
    t15, t35, band = b.thresholds()
    bit = b.bit_ps
    for width in ([0.25] if SMOKE or HEAVY else [0.08, 0.25, 0.4]):         # uart_rx rejects glitches up to 0.4 bit for sure
        w = max(width * bit, 4 * PERIOD_PS)
        b.clear()
        sc = Script(b)
        sc.idle_bits(2).glitch(w).idle(0.4 * t35).glitch(w).idle_bits(3)                           # idle line, before the frame
        sc.char(rb()).idle_bits(1.5).glitch(w).idle_bits(1.5).char(rb()).idle_bits(1).char(rb()).idle_bits(0.5).char(rb())
        sc.idle(0.5 * t35).glitch(w).idle(0.2 * t35)                                                # in the t3.5 silence
        idle_seen = []

        async def sample_busy():
            """0.4 bit after a glitch the line is high again, but uart_rx is still deciding about the start bit: not idle."""
            while b.play_t0 is None:
                await RisingEdge(dut.clk)
            await Timer(int(b.play_t0 + sc.glitches[0] + 0.4 * bit - get_sim_time("ps")), "ps")
            idle_seen.append(int(dut.bus_idle.value))

        task = cocotb.start_soon(sample_busy())
        await sc.run()
        await task
        # the glitch in the silence pauses the timers while uart_rx looks at it (about 9 tick16): EOF is later than t3.5 by
        # about half a bit at least, whatever the glitch width
        compare(b, f"glitch {width} bit", b.events, model_events(b, sc.chars), eof_late_ps=2.5 * bit, eof_min_late_ps=0.3 * bit)
        assert idle_seen == [0], f"bus_idle {idle_seen} while uart_rx is still deciding about a glitch"
        assert len(b.start_t) == len(sc.chars) + len(sc.glitches), f"{len(b.start_t)} start_edge for {len(sc.chars)} chars + {len(sc.glitches)} glitches"


@cocotb.test(skip=not NORMAL)
async def violation_then_back_to_back(dut):
    """Gaps between t1.5 and t3.5 flag only the character after them; characters that follow back to back (here from a remote
    2.5 % faster than the local baud, so the next start edge comes before the detector's char_end) are not flagged, however large
    the previous gap was."""
    b = await new_bench(dut)
    t15, t35, band = b.thresholds()
    b.clear()
    sc = Script(b, bit_ps=b.bit_ps * 0.975)
    sc.char(rb())
    for k in range(5):
        sc.idle(0.5 * (t15 + t35) + random.uniform(-0.1, 0.1) * (t35 - t15))
        sc.char(rb())
        sc.char(rb())
        sc.char(rb())
    await sc.run()
    # the EOF stamp is the local char_end: later than the remote's true end by (remote offset) x (character bits), event_format.md
    extra = 0.03 * b.cb * b.bit_ps          # the same term makes EOF itself late: t3.5 is counted from the local char_end
    compare(b, "violation then back to back", b.events, model_events(b, sc.chars), eof_ts_extra_ps=extra, eof_late_ps=extra)
    flags = [bool(e.flags & 8) for e in b.events if e.type == 2]
    assert flags == [False] + [True, False, False] * 5, flags


# ---- own_tx, ev_dropped ----------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def own_tx_latched_at_start_edge(dut):
    """BYTE.own_tx is own_tx as it was at the character's start_edge (inverted one bit later in this test, so a later sample
    would be wrong)."""
    b = await new_bench(dut)
    b.clear()
    t15, t35, band = b.thresholds()
    sc = Script(b)
    pattern = [1, 0, 0, 1, 1, 0, 1, 0]
    for i, own in enumerate(pattern):
        sc.char(rb(), own=bool(own)).idle_bits(random.choice([0, 1.0]))
    sc.idle(t35 + 2 * band + 0.2 * t35)
    sc.frame([rb() for _ in range(5)], gap_bits=0)
    await sc.run()
    compare(b, "own_tx", b.events, model_events(b, sc.chars))
    assert [bool(e.flags & 0x10) for e in b.events if e.type == 2][:8] == [bool(x) for x in pattern]
    assert int(dut.own_tx.value) == 0


@cocotb.test(skip=not NORMAL)
async def overflow_in_frame(dut):
    """ev_dropped (a push the FIFO rejected) sets overflow_in_frame on the EOF of the frame being received: right after SOF,
    in the clock of a later character's valid; not when it arrives between frames; cleared for the next frame."""
    b = await new_bench(dut)
    t15, t35, band = b.thresholds()
    b.clear()
    n = 5
    sc = Script(b)
    for f in range(4):
        if f:
            sc.idle(t35 + band + 0.3 * t35)
        sc.frame([rb() for _ in range(n)], gap_bits=0.5)
    ev_per_frame = n + 2

    async def pulse(trigger):
        await trigger
        dut.ev_dropped.value = 1
        await RisingEdge(dut.clk)
        dut.ev_dropped.value = 0

    async def after_event(k):                       # one clock starting inside the clock where event #k (1-based) is valid
        await b.wait_events(k)
        await Timer(1, "ps")

    async def on_valid(k):                          # one clock starting with the k-th valid of uart_rx
        for _ in range(k):
            await RisingEdge(dut.valid)

    cocotb.start_soon(pulse(after_event(1)))                                # frame 0: right after its SOF -> ovf
    cocotb.start_soon(pulse(after_event(2 * ev_per_frame)))                 # idle gap after frame 1's EOF -> no ovf in frame 2
    cocotb.start_soon(pulse(on_valid(3 * n - 2)))                           # frame 2's 3rd character, in its valid clock -> ovf
    cocotb.start_soon(pulse(on_valid(3 * n + 1)))                           # frame 3's FIRST character, in its valid clock: no frame
    await sc.run()                                                          # is open yet (SOF comes a clock later) -> no ovf
    compare(b, "ev_dropped", b.events, model_events(b, sc.chars, ovf_frames=(0, 2)))
    eofs = [bool(e.flags & 0x40) for e in b.events if e.type == 3]
    assert eofs == [True, False, True, False], eofs


# ---- line_low_long, bus_idle ------------------------------------------------------------------------------------------
@cocotb.test(skip=not NORMAL)
async def line_low_long_flag(dut):
    """line_low_long rises when the synchronized line has been low for >= t3.5 (exact tick count for each low pulse, same
    thresholds, overrides and fixed timings as the frame split) and falls two clocks after the line is high again; bus_idle is
    low while the line is low."""
    b = await new_bench(dut)
    par, stop2 = PAR_EVEN, 0
    for o35 in ([0] if SMOKE or REDUCED else [0, int(b.thresholds()[1] / 1e6 * 0.6) + 3]):
        b.set_overrides(0, o35)
        t15, t35, band = b.thresholds()
        (u15, n15), (u35, n) = b.count_thresholds()
        unit_ps = b.tick_ps if u35 == "t16" else 1e6
        seen = set()
        for rnd in range(1 if SMOKE else 6):
            lows = (probe_gaps(t35 + (0 if u35 == "t16" else -0.5 * b.tick_ps), unit_ps,
                               span=2.0 if SMOKE else 2.5 + (0 if u35 == "t16" else 0.5 * b.tick_ps / 1e6))
                    if rnd == 0 else [random.uniform(t35 - 1.5 * unit_ps - b.tick_ps, t35 + 1.5 * unit_ps) for _ in range(20)])
            b.clear()
            b.trace_on()
            segs, marks = [(4 * b.bit_ps, 1, "")], []
            for L in lows:
                segs.append((L, 0, "L"))
                segs.append((t35 * 0.25 + 6 * b.bit_ps, 1, ""))
            t0 = await b.play(segs, tail_ps=t35 + band + 10 * b.bit_ps)
            b.trace_off()
            # the lows' edges in absolute time
            t, edges = t0 + 4 * b.bit_ps, []
            for L in lows:
                edges.append((round(t), round(t + L)))
                t += L + t35 * 0.25 + 6 * b.bit_ps
            rises = list(b.llow_rises)
            falls = list(b.llow_falls)
            for (fall_t, rise_t), L in zip(edges, lows):
                e1f = clk_edge_after(fall_t, b.phase)
                e1r = clk_edge_after(rise_t, b.phase)
                lo_t, hi_t = e1f + PERIOD_PS, e1r - PERIOD_PS         # ticks whose visible time is in [e2_fall, e1_rise - P]
                src = b.t16 if u35 == "t16" else b.tus
                npred = bisect.bisect_right(src, hi_t) - bisect.bisect_left(src, lo_t)
                # counter: the T-th tick makes lge35 true, the flag follows one clock later and needs the line still low
                expect = npred >= n
                seen.add(npred)
                r = [x for x in rises if fall_t < x <= rise_t + 3 * PERIOD_PS]
                assert bool(r) == expect, (f"low {L / 1e6:.2f} us (count {npred}, T {n}): line_low_long {'rose' if r else 'stayed low'}, "
                                           f"expected {'to rise' if expect else 'to stay low'}")
                if r:
                    f = [x for x in falls if x > r[0] and x <= rise_t + 5 * PERIOD_PS + 2 * PERIOD_PS]
                    assert f and abs((f[0] - e1r) - 2 * PERIOD_PS) <= 0, f"falls at {f} vs line high at {e1r}: expected {e1r + 2 * PERIOD_PS}"
            if {n - 1, n} <= seen:
                break
        assert {n - 1, n} <= seen, f"line_low_long: the low pulses never counted exactly {n - 1} and {n}: saw {sorted(seen)}"
    b.set_overrides(0, 0)


# ---- TS_ROLLOVER collisions ---------------------------------------------------------------------------------------------
@cocotb.test(skip=SCENARIO != "rollover")
async def rollover_collisions(dut):
    """TS_W = 1: a TS_ROLLOVER every 2 us. The detector's events come out unchanged and in order; every rollover event is
    delivered exactly once with the next epoch, some of them delayed by the grant (a detector event in the same clock)."""
    b = await new_bench(dut, PAR_NONE, 0)
    t15, t35, band = b.thresholds()
    rolls = []

    async def count_rollovers():
        while True:
            await RisingEdge(dut.rollover)
            rolls.append(1)

    b.clear()
    cocotb.start_soon(count_rollovers())
    sc = Script(b)
    for f in range(120):
        if f:
            sc.idle(t35 + band + 0.2 * t35)
        sc.frame([rb() for _ in range(random.choice([3, 4, 5, 6]))], gap_bits=0)
    await sc.run()
    det = [e for e in b.events if e.type != 5]
    compare(b, "rollover collisions", det, model_events(b, sc.chars), ts_check=False, timing=False)
    roll = [e for e in b.events if e.type == 5]
    assert not b.width_bad, b.width_bad[:3]
    assert abs(len(roll) - len(rolls)) <= 1, f"{len(roll)} TS_ROLLOVER events for {len(rolls)} rollovers"
    epochs = [e.aux for e in roll]
    assert all(b2 == (a + 1) % 4096 for a, b2 in zip(epochs, epochs[1:])), f"epochs not consecutive: {epochs[:12]}"
    assert all(e.flags == 0 and e.ts == 0 for e in roll)
    delayed = [e for e in det if e.pend]
    assert len(delayed) >= 2, f"only {len(delayed)} detector events coincided with a waiting TS_ROLLOVER: raise the event count"
