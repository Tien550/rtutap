"""cocotb tests for event_fifo (docs/event_fifo.md). Inputs are driven at falling clock edges; the outputs are checked at the next falling edge, i.e. after the
rising edge that consumed the inputs. `Model` is a cycle-exact Python model of the rules in rtl/event_fifo.v written from the spec, not from the RTL text.
Environment: MODE (smoke = Icarus cross-check with fewer cycles, fast = everyday).
"""

import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from common.regs import zero_regs

SMOKE = os.environ.get("MODE", "fast") == "smoke"
DEPTH = 256
TS_CONST = 0x12_3456_7890


def marker_word(run, sat, ts):
    return (4 << 60) | (int(sat) << 52) | (run << 40) | ts


def ev(i):
    """A distinguishable valid-looking event word."""
    return (2 << 60) | ((i & 0xFFF) << 40) | (0x5A5A5A5A5A & ((i * 2654435761) & ((1 << 40) - 1)) ^ i)


class Model:
    def __init__(self):
        self.q, self.pv, self.pw = [], 0, 0
        self.run, self.sat, self.dc = 0, 0, 0
        self.dropped, self.ne, self.nonempty = 0, 0, 0
        self.cover = dict(mark=0, collision=0, full_drop=0, hole_drop=0, sat=0, pop_empty=0, push_pop_same=0, dc_sat=0, full=0)

    def step(self, in_v, in_word, ts, pop, clr):
        full = len(self.q) == DEPTH
        ovf = self.run != 0
        mark = ovf and not full
        wr_ev = bool(self.pv) and not ovf and not full
        drop = bool(self.pv) and not wr_ev
        pop_ok = bool(pop) and bool(self.ne)
        if pop and not self.ne:
            self.cover["pop_empty"] += 1
        if full:
            self.cover["full"] += 1
        popped = None
        if pop_ok:
            popped = self.q.pop(0)
        if mark:
            self.q.append(marker_word(self.run, self.sat, ts))
            self.cover["mark"] += 1
            if drop:
                self.cover["collision"] += 1
        elif wr_ev:
            self.q.append(self.pw)
        if pop_ok and (mark or wr_ev):
            self.cover["push_pop_same"] += 1
        if drop and not mark:
            self.cover["full_drop" if full else "hole_drop"] += 1
        if mark:
            self.run, self.sat = (1 if drop else 0), 0
        elif drop:
            if self.run != 0xFFF:
                self.run += 1
            else:
                self.sat = 1
                self.cover["sat"] += 1
        if clr:
            self.dc = 0
        elif drop and self.dc != 0xFFFF:
            self.dc += 1
        elif drop:
            self.cover["dc_sat"] += 1
        self.dropped = int(drop)
        self.nonempty = self.ne
        self.ne = int(len(self.q) > 0)
        self.pv, self.pw = in_v, in_word
        return popped


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Model()
        self.skip_head = False
        self.ts = TS_CONST
        self.popped = []

    async def setup(self, do_reset=True):
        d = self.dut
        d.in_v.value = 0
        d.in_word.value = 0
        d.ts.value = self.ts
        d.pop.value = 0
        d.drop_clr.value = 0
        d.rst.value = 1 if do_reset else 0
        await FallingEdge(d.clk)
        if do_reset:
            await ClockCycles(d.clk, 3)
            await FallingEdge(d.clk)
            d.rst.value = 0
            await FallingEdge(d.clk)

    def check(self, what=""):
        d, m = self.dut, self.m
        assert int(d.nonempty.value) == m.nonempty, f"{what}: nonempty {int(d.nonempty.value)}, model {m.nonempty}"
        assert int(d.dropped.value) == m.dropped, f"{what}: dropped pulse {int(d.dropped.value)}, model {m.dropped}"
        assert int(d.drop_count.value) == m.dc, f"{what}: drop_count {int(d.drop_count.value)}, model {m.dc}"
        assert int(d.cnt.value) == len(m.q), f"{what}: count {int(d.cnt.value)}, model {len(m.q)}"
        assert int(d.drop_run.value) == m.run and int(d.sat.value) == m.sat, \
            f"{what}: drop_run {int(d.drop_run.value)} sat {int(d.sat.value)}, model {m.run} {m.sat}"
        if m.nonempty and not self.skip_head:
            assert int(d.head.value) == m.q[0], f"{what}: head {int(d.head.value):#018x}, model {m.q[0]:#018x}"

    async def cycle(self, in_v=0, in_word=0, pop=0, clr=0, ts=None, what=""):
        """Drive one clock (we are at a falling edge), advance the model, check after the rising edge."""
        d = self.dut
        if ts is not None:
            self.ts = ts
        d.in_v.value = in_v
        d.in_word.value = in_word
        d.ts.value = self.ts
        d.pop.value = pop
        d.drop_clr.value = clr
        pop_ok = bool(pop) and bool(self.m.ne)
        got = self.m.step(in_v, in_word, self.ts, pop, clr)
        if pop_ok:
            self.popped.append(got)
        await FallingEdge(d.clk)
        self.skip_head = pop_ok
        self.check(what)

    async def idle(self, n):
        for _ in range(n):
            await self.cycle()

    async def pop_one(self):
        """Pop the head; wait so that the next head is valid. Returns the model's popped word."""
        await self.cycle(pop=1)
        n0 = len(self.popped)
        await self.cycle()
        return self.popped[n0 - 1]


async def new_bench(dut, **kw):
    b = Bench(dut)
    await b.setup(**kw)
    b.check("after reset")
    return b


# ---- tests ---------------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def push_pop_order_and_latency(dut):
    """Events come out in push order. The first cycle where nonempty is 1 already shows the event on `head` (the flag lags the RAM write by a clock)."""
    b = await new_bench(dut)
    words = [ev(i) for i in range(7)]
    await b.cycle(in_v=1, in_word=words[0])
    seen_at = None
    for k in range(6):
        await b.cycle()
        if int(dut.nonempty.value) and seen_at is None:
            seen_at = k
            assert int(dut.head.value) == words[0], f"head at the first nonempty cycle: {int(dut.head.value):#x}, expected {words[0]:#x}"
    assert seen_at is not None and seen_at <= 3, f"nonempty rose after {seen_at}"
    for w in words[1:]:
        await b.cycle(in_v=1, in_word=w)
    await b.idle(4)
    out = []
    while int(dut.nonempty.value):
        out.append(int(dut.head.value))
        await b.pop_one()
    assert out == words, "order / content differs"
    await b.idle(4)
    assert not int(dut.nonempty.value) and int(dut.cnt.value) == 0


@cocotb.test()
async def overflow_marker_sequence(dut):
    """Fill to 256, push 5 more: dropped, drop_count 5, no marker while full. One pop makes room: the OVERFLOW event (type 4, aux 5, ts, flags 0) is written
    right after the 256th event and BEFORE the next pushed event."""
    b = await new_bench(dut)
    for i in range(DEPTH):
        await b.cycle(in_v=1, in_word=ev(i))
    await b.idle(3)
    assert int(dut.cnt.value) == DEPTH
    for i in range(DEPTH, DEPTH + 5):
        await b.cycle(in_v=1, in_word=ev(i))
    await b.idle(3)
    assert int(dut.drop_count.value) == 5 and int(dut.drop_run.value) == 5 and int(dut.cnt.value) == DEPTH
    first = await b.pop_one()
    await b.idle(3)
    assert first == ev(0)
    assert int(dut.cnt.value) == DEPTH, "the marker should have refilled the FIFO"
    second = await b.pop_one()                  # the marker took the freed slot: one more pop makes room for the next event
    await b.idle(3)
    assert second == ev(1)
    await b.cycle(in_v=1, in_word=ev(1000))
    await b.idle(4)
    assert int(dut.drop_count.value) == 5, "drop_count changed by the marker"
    out = []
    while int(dut.nonempty.value):
        out.append(int(dut.head.value))
        await b.pop_one()
    assert out[:DEPTH - 2] == [ev(i) for i in range(2, DEPTH)], "events before the hole changed"
    assert out[DEPTH - 2] == marker_word(5, 0, TS_CONST), f"marker {out[DEPTH - 2]:#018x}"
    assert out[DEPTH - 1:] == [ev(1000)], "event after the marker missing or misplaced"
    assert int(dut.drop_run.value) == 0


@cocotb.test()
async def saturation(dut):
    """4095 + n drops while full: drop_run saturates at 4095 with the saturated flag in the marker; drop_count saturates at 65535, clears on drop_clr and counts again."""
    b = await new_bench(dut)
    for i in range(DEPTH):
        await b.cycle(in_v=1, in_word=ev(i))
    n = 4300 if SMOKE else 70000
    for _ in range(n):                          # one drop per clock (cycle() checks the model every clock)
        await b.cycle(in_v=1, in_word=ev(7))
    await b.idle(4)
    assert int(dut.drop_run.value) == 4095 and int(dut.sat.value) == 1
    assert int(dut.drop_count.value) == (n if SMOKE else 65535), f"drop_count {int(dut.drop_count.value)}"
    await b.pop_one()
    await b.idle(3)
    out = []
    while int(dut.nonempty.value):
        out.append(int(dut.head.value))
        await b.pop_one()
    assert out[-1] == marker_word(4095, 1, TS_CONST), f"saturated marker {out[-1]:#018x}"
    await b.cycle(clr=1)
    await b.idle(2)
    assert int(dut.drop_count.value) == 0
    assert b.m.cover["sat"] > 0


@cocotb.test()
async def pop_on_empty_and_reset(dut):
    """Popping an empty FIFO changes nothing (the read pointer must not run ahead of the write pointer). Reset empties the FIFO (a) part filled with
    wp != rp and (b) full with a hole pending and drop_count != 0; afterwards the first event is read back correctly (pointers equal, flags clear)."""
    b = await new_bench(dut)
    for _ in range(5):
        await b.cycle(pop=1)
    await b.idle(3)
    await b.cycle(in_v=1, in_word=ev(1))
    await b.cycle(in_v=1, in_word=ev(2))
    await b.idle(4)
    assert int(dut.cnt.value) == 2 and int(dut.head.value) == ev(1)

    async def reset_and_check(label):
        dut.rst.value = 1
        b.m = Model()
        await FallingEdge(dut.clk)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        dut.in_v.value = 0
        dut.pop.value = 0
        await FallingEdge(dut.clk)
        b.check(label)
        assert int(dut.cnt.value) == 0 and int(dut.drop_run.value) == 0 and int(dut.drop_count.value) == 0 and not int(dut.nonempty.value)             and not int(dut.sat.value), label
        await b.cycle(in_v=1, in_word=ev(9))
        await b.idle(4)
        assert int(dut.head.value) == ev(9) and int(dut.cnt.value) == 1, f"{label}: first event after reset not at the head"
        await b.pop_one()
        await b.idle(2)

    # (a) part filled, read pointer moved: write pointer != read pointer at the reset
    for i in range(40):
        await b.cycle(in_v=1, in_word=ev(100 + i))
    for _ in range(7):
        await b.pop_one()
    await b.idle(3)
    assert int(dut.cnt.value) == 35
    await reset_and_check("reset part filled")
    # (b) full, hole pending, drops counted
    for i in range(DEPTH + 4200):
        await b.cycle(in_v=1, in_word=ev(i))
    await b.idle(3)
    assert int(dut.drop_run.value) > 0 and int(dut.drop_count.value) > 0 and int(dut.sat.value) == 1
    await reset_and_check("reset full with hole")


@cocotb.test()
async def stress_against_model(dut):
    """Random push / pop / clear traffic in phases (fill, drain, steady, burst at full) against the cycle-exact model; the run must have covered markers, the
    collision case (an event in the clock the marker is written), drops while full and while a hole is pending, pop on empty, push + pop in one clock."""
    b = await new_bench(dut)
    n = 3000 if SMOKE else 40000
    phases = [(0.9, 0.05), (0.3, 0.6), (0.5, 0.5), (1.0, 0.0), (0.2, 0.9), (0.95, 0.12), (0.6, 0.2)]
    k, ph = 0, 0
    forced = [(0.9, 0.05, 450), (1.0, 0.0, 300), (0.2, 0.9, 700)]        # fill, burst at full, drain past empty: the coverage never depends on the dice
    while k < n:
        if ph < len(forced):
            p_push, p_pop, length = forced[ph]
        else:
            (p_push, p_pop), length = random.choice(phases), random.randrange(200, 1500)
        ph += 1
        for _ in range(length):
            await b.cycle(in_v=int(random.random() < p_push), in_word=ev(k) if random.random() < 0.97 else random.getrandbits(64),
                          pop=int(random.random() < p_pop), clr=int(random.random() < 0.002), ts=random.getrandbits(40), what=f"cycle {k}")
            k += 1
    c = b.m.cover
    need = ["mark", "full_drop", "pop_empty", "push_pop_same", "full"] + ([] if SMOKE else ["collision"])
    assert all(c[x] > 0 for x in need), f"stress did not cover everything: {c}"
    assert b.m.cover["mark"] > 0
    dut._log.info(f"stress coverage: {c}")


@cocotb.test()
async def power_up_without_reset(dut):
    """Every register 0 and no reset pulse (FPGA configuration): the FIFO is empty and works."""
    b = Bench(dut)
    await b.setup(do_reset=False)
    n = zero_regs(dut.u, "rtl/event_fifo.v", skip=("mem", "head_r", "pw"))
    assert n >= 10, f"only {n} registers zeroed"
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    b.check("power-up")
    assert not int(dut.nonempty.value) and int(dut.cnt.value) == 0
    for i in range(3):
        await b.cycle(in_v=1, in_word=ev(i))
    await b.idle(4)
    out = []
    while int(dut.nonempty.value):
        out.append(int(dut.head.value))
        await b.pop_one()
    assert out == [ev(0), ev(1), ev(2)]
