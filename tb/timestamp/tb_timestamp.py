"""cocotb tests for timestamp. PROFILE=main: TS_W=40, TS_INIT=2^40-5, CLK_HZ from the environment (tick period, 40-bit wrap, first
rollover). PROFILE=small: CLK_HZ=1 MHz (one tick per clock), TS_W=2 (a rollover every 4 clocks): epoch counting and wrapping,
pending/grant behaviour. All sampling is at the falling clock edge (settled values)."""

import math
import os
import random

import cocotb
from cocotb.triggers import FallingEdge, Timer

PROFILE = os.environ["PROFILE"]
CLK_HZ = int(os.environ["CLK_HZ"])
TS_W = int(os.environ["TS_W"])
TS_INIT = int(os.environ["TS_INIT"])
TICK_HZ = 1_000_000
G = math.gcd(CLK_HZ, TICK_HZ)
INC, MOD = TICK_HZ // G, CLK_HZ // G
US_CLOCKS = -(-CLK_HZ // TICK_HZ)          # clocks in one microsecond, rounded up
# first tick_us, as a sample index counted from the first falling clock edge after rst goes low: the accumulator holds j*INC
# before rising edge j, so the wrap is computed at j = ceil(MOD / INC) and tick_us shows it at falling edge j (index j - 1)
FIRST_TICK = -(-MOD // INC) - 1
ROLL_WORD = lambda epoch: (5 << 60) | (epoch << 40)


async def do_reset(dut, cycles=3):
    dut.ev_grant.value = 1
    dut.rst.value = 1
    for _ in range(cycles):
        await FallingEdge(dut.clk)
    dut.rst.value = 0


class Sampler:
    """Per-clock trace of the outputs, filled while running."""
    def __init__(self, dut):
        self.dut = dut
        self.tick, self.ts, self.roll, self.epoch, self.vld, self.word = [], [], [], [], [], []

    async def run(self, n, each=None):
        d = self.dut
        for i in range(n):
            await FallingEdge(d.clk)
            self.tick.append(int(d.tick_us.value))
            self.ts.append(int(d.ts.value))
            self.roll.append(int(d.rollover.value))
            self.epoch.append(int(d.epoch.value))
            self.vld.append(int(d.ev_valid.value))
            self.word.append(int(d.ev_word.value))
            if each:
                each(i)


@cocotb.test()
async def tick_period_exact(dut):
    """tick_us is one clock wide; spacing is floor/ceil of CLK_HZ/1e6; any MOD consecutive clocks hold exactly INC ticks."""
    if PROFILE != "main":
        return
    await do_reset(dut)
    n = min(40 * MOD, 120_000)
    s = Sampler(dut)
    await s.run(n)
    t = s.tick
    pos = [i for i, v in enumerate(t) if v]
    assert pos, "no tick_us at all"
    assert pos[0] == FIRST_TICK, f"first tick_us at sample {pos[0]} after reset, expected {FIRST_TICK} (accumulator starts at 0)"
    lo, hi = CLK_HZ // TICK_HZ, -(-CLK_HZ // TICK_HZ)
    for a, b in zip(pos, pos[1:]):
        assert lo <= b - a <= hi, f"tick spacing {b - a} clocks, expected {lo}..{hi} (CLK_HZ {CLK_HZ})"
    if MOD <= 20_000:  # a whole period fits: the count in every window of MOD clocks is exactly INC (no drift at all)
        run = sum(t[:MOD])
        for i in range(len(t) - MOD):
            assert run == INC, f"window at clock {i}: {run} ticks in {MOD} clocks, expected {INC}"
            run += t[i + MOD] - t[i]
    else:  # e.g. 33.333333 MHz: cumulative ticks follow n * INC / MOD within one
        for k, p in enumerate(pos):
            assert abs((k + 1) - (p + 1) * INC / MOD) < 2, f"tick #{k} at clock {p}: drift against {INC}/{MOD}"


@cocotb.test()
async def counts_from_init_and_wraps_at_40_bits(dut):
    """ts = TS_INIT after reset, +1 per tick_us; at 2^TS_W - 1 -> 0 ts wraps over all 40 bits; rollover is one clock wide, exactly
    when ts shows 0; the TS_ROLLOVER word is type 5, flags 0, aux = epoch (1 for the first), timestamp 0."""
    if PROFILE != "main":
        return
    await do_reset(dut)
    assert int(dut.ts.value) == TS_INIT, f"ts after reset {int(dut.ts.value):#x}, expected TS_INIT {TS_INIT:#x}"
    assert int(dut.epoch.value) == 0
    s = Sampler(dut)
    await s.run(9 * US_CLOCKS + 40)         # about 9 us: 5 ticks to the wrap plus a few more
    ticks_seen, prev = 0, TS_INIT
    for i in range(len(s.ts)):
        if s.ts[i] != prev:
            ticks_seen += 1
            assert s.ts[i] == (prev + 1) % (1 << TS_W), f"clock {i}: ts {prev:#x} -> {s.ts[i]:#x}"
            assert s.tick[i - 1] == 1, f"clock {i}: ts changed without tick_us in the clock before"
            prev = s.ts[i]
    assert ticks_seen >= 7, f"only {ticks_seen} ticks"
    wrap = (1 << TS_W) - TS_INIT          # ticks until ts shows 0
    rolls = [i for i, r in enumerate(s.roll) if r]
    assert len(rolls) == 1, f"{len(rolls)} rollover pulses, expected 1 (ts from {TS_INIT:#x}, {wrap} ticks to 0)"
    i = rolls[0]
    assert s.ts[i] == 0, f"rollover pulse while ts={s.ts[i]:#x}"
    assert s.epoch[i] == 1 and all(e == 0 for e in s.epoch[:i]), "epoch must become 1 together with the rollover pulse"
    assert s.vld[i] == 1 and s.word[i] == ROLL_WORD(1), f"TS_ROLLOVER word {s.word[i]:#018x}, expected {ROLL_WORD(1):#018x}"
    assert sum(s.vld) == 1, "TS_ROLLOVER event must be valid exactly once (grant held high)"


@cocotb.test()
async def reset_restores_everything(dut):
    """rst mid-run: ts -> TS_INIT, epoch -> 0, pending event dropped, no rollover pulse, tick phase restarts."""
    s = Sampler(dut)
    await do_reset(dut)
    dut.ev_grant.value = 0
    await s.run(8 * US_CLOCKS + 30 if PROFILE == "main" else 40)
    if PROFILE == "small":
        assert int(dut.epoch.value) > 0
    pend_before = int(dut.ev_valid.value) == 0 and any(s.roll)     # grant is low: a rollover has left an event pending
    await do_reset(dut, cycles=2)
    assert int(dut.ts.value) == TS_INIT and int(dut.epoch.value) == 0
    assert int(dut.tick_us.value) == 0 and int(dut.rollover.value) == 0
    dut.ev_grant.value = 1
    await Timer(1, "ps")                    # the clock right after reset is where a stale pending event would be consumed
    assert int(dut.ev_valid.value) == 0, f"stale TS_ROLLOVER event valid right after reset (pending before reset: {pend_before})"
    s2 = Sampler(dut)
    await s2.run(2 * US_CLOCKS + 3)
    assert s2.vld == s2.roll, f"a pending TS_ROLLOVER survived reset (ev_valid {s2.vld}, rollover {s2.roll})"
    first = next(i for i, t in enumerate(s2.tick) if t)
    assert first == FIRST_TICK, f"first tick_us {first} samples after reset, expected {FIRST_TICK}: accumulator not reset?"


@cocotb.test()
async def epoch_counts_and_wraps(dut):
    """Every rollover increments the 12-bit epoch (and the event carries it); after 4095 it wraps to 0 and goes on."""
    if PROFILE != "small":
        return
    await do_reset(dut)
    s = Sampler(dut)
    nroll = 4200
    await s.run(nroll * (1 << TS_W) + 8)
    rolls = [i for i, r in enumerate(s.roll) if r]
    assert len(rolls) >= nroll, f"{len(rolls)} rollovers"
    for k, i in enumerate(rolls[:nroll]):
        assert s.epoch[i] == (k + 1) % 4096, f"rollover #{k + 1}: epoch {s.epoch[i]}"
        assert s.vld[i] == 1 and s.word[i] == ROLL_WORD((k + 1) % 4096), f"rollover #{k + 1}: word {s.word[i]:#018x}"
    assert sum(s.vld) == len(rolls)
    assert all(b - a == (1 << TS_W) for a, b in zip(rolls, rolls[1:])), "rollover spacing != 2^TS_W ticks"


@cocotb.test()
async def pending_event_waits_for_grant(dut):
    """With the grant low the TS_ROLLOVER event is held (ev_valid low), merges with later rollovers, and is delivered exactly
    once, with the newest epoch, in the first clock the grant comes back; then nothing more until the next rollover."""
    if PROFILE != "small":
        return
    random.seed(int(os.environ.get("RTUTAP_SEED", "1")))
    await do_reset(dut)
    for trial in range(30):
        hold = random.randrange(1, 30)
        dut.ev_grant.value = 0
        s = Sampler(dut)
        await s.run(hold)
        pend_expected = any(s.roll)
        assert sum(s.vld) == 0, "ev_valid while the grant is low"
        dut.ev_grant.value = 1
        await Timer(1, "ps")                # ev_valid is combinational in ev_grant: this is the clock the consumer samples
        got_valid, got_word, ep = int(dut.ev_valid.value), int(dut.ev_word.value), int(dut.epoch.value)
        if pend_expected:
            assert got_valid == 1 and got_word == ROLL_WORD(ep), f"trial {trial}: held event not delivered ({got_valid}, {got_word:#x})"
        # then: with the grant high every event is valid in the clock of its rollover and only then (the held one was consumed)
        s3 = Sampler(dut)
        await s3.run(9)
        for i in range(9):
            assert s3.vld[i] == s3.roll[i], f"trial {trial}: ev_valid {s3.vld[i]} vs rollover {s3.roll[i]} at +{i}"
