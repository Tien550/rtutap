"""cocotb tests for regs (docs/registers.md). The testbench plays the rest of the core: it drives the status / event inputs and watches the outputs and pulses.
Bus timing and register contents are checked exactly (clock by clock for the pulses). Environment: CLK_HZ (value of the parameter), MODE (smoke / fast).
"""

import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer

from common.regbus import (
    BAUD_CFG, CLK_HZ as R_CLK_HZ, CTRL, DE_TIMING, DROP_COUNT, EVENT_HI, EVENT_LO, LINE_CFG, RES_0x28, STATUS, TIMING, TS_HI, TS_LO,
    TX_CTRL, TX_FIFO, VERSION, RegBus, ctrl,
)
from common.regs import zero_regs

CLK_HZ = int(os.environ.get("CLK_HZ", "100000000"))
SMOKE = os.environ.get("MODE", "fast") == "smoke"
M32 = 0xFFFFFFFF


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.bus = RegBus(dut)
        self.log = []                    # one dict per clock, see _mon

    async def setup(self, do_reset=True):
        d = self.dut
        self.bus.idle()
        for n in ("ev_nonempty", "ev_dropped", "line_low_long", "bus_idle", "tx_overflow", "tx_wr_rejected", "tx_mode_rejected"):
            getattr(d, n).value = 0
        d.ev_head.value = 0
        d.drop_count.value = 0
        d.ts.value = 0
        d.tx_state.value = 0
        d.tx_fifo_count.value = 0
        d.sw_db.value = 0
        d.mode_applied.value = 0
        d.mode_pending.value = 0
        d.btn_pressed.value = 0
        d.rst.value = 1 if do_reset else 0
        await FallingEdge(d.clk)
        cocotb.start_soon(self._mon())
        if do_reset:
            await ClockCycles(d.clk, 3)
            await FallingEdge(d.clk)
            d.rst.value = 0
            await ClockCycles(d.clk, 2)

    async def _mon(self):
        """One log entry per clock: the signals as they are 1 ns after a falling edge, i.e. after the testbench drove at that edge (inputs: what the next rising
        edge samples) and after the previous rising edge (outputs)."""
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            await Timer(1, "ns")
            self.log.append(dict(re=int(d.re.value), we=int(d.we.value), ev_pop=int(d.ev_pop.value), tx_wr_en=int(d.tx_wr_en.value),
                                 tx_wr_data=int(d.tx_wr_data.value), tx_send=int(d.tx_send.value), tx_append=int(d.tx_append.value),
                                 tx_abort=int(d.tx_abort.value), tx_flush=int(d.tx_flush.value), drop_clr=int(d.drop_clr.value),
                                 ready=int(d.ready.value)))

    def idxs(self, key, start):
        """Log indexes >= start where the signal is high."""
        return [i for i in range(start, len(self.log)) if self.log[i][key]]

    def drive(self, key, start):
        """Log index of the clock in which the testbench drove `key` (re / we) after `start`."""
        i = self.idxs(key, start)
        assert i, f"no {key} drive after {start}"
        return i[0]

    def outs(self):
        d = self.dut
        return dict(run=int(d.run.value), mode=int(d.mode.value), echo_off=int(d.echo_off.value), baud_inc=int(d.baud_inc.value),
                    line_cfg=int(d.line_cfg.value), t15=int(d.t15_ovr.value), t35=int(d.t35_ovr.value), de_lead=int(d.de_lead.value),
                    de_tail=int(d.de_tail.value))


async def new_bench(dut, **kw):
    b = Bench(dut)
    await b.setup(**kw)
    return b


def expect_outs(run=0, mode=0, echo_off=0, baud=0, line=0, t15=0, t35=0, lead=1, tail=0):
    return dict(run=run, mode=mode, echo_off=echo_off, baud_inc=baud, line_cfg=line, t15=t15, t35=t35, de_lead=lead, de_tail=tail)


# ---- tests ---------------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def reset_values(dut):
    """After reset every register reads its documented value, every output has its reset value (DE lead 1), nothing pulses, ready is high."""
    b = await new_bench(dut)
    bus = b.bus
    assert await bus.read(VERSION) == 0x00010001
    assert await bus.read(R_CLK_HZ) == CLK_HZ
    for idx in (CTRL, BAUD_CFG, LINE_CFG, TIMING, DE_TIMING, STATUS, EVENT_LO, EVENT_HI, RES_0x28, DROP_COUNT, TX_FIFO, TX_CTRL, TS_LO, TS_HI):
        assert await bus.read(idx) == 0, f"register {idx} not 0 after reset"
    assert b.outs() == expect_outs()
    assert int(dut.irq.value) == 0 and int(dut.ready.value) == 1
    for k in ("ev_pop", "tx_wr_en", "tx_send", "tx_abort", "tx_flush", "drop_clr"):
        assert not b.idxs(k, 0), f"{k} pulsed after reset"


@cocotb.test()
async def config_registers(dut):
    """CTRL, BAUD_CFG, LINE_CFG, TIMING, DE_TIMING: every bit of every field writes and reaches its output; reserved bits are ignored; the write-only registers
    read 0, CTRL / LINE_CFG read back; one write changes nothing else; writes to read-only and reserved registers change nothing."""
    b = await new_bench(dut)
    bus = b.bus
    exp = expect_outs()
    for _ in range(12 if SMOKE else 40):
        which = random.choice(["ctrl", "baud", "line", "timing", "de"])
        junk = random.getrandbits(32)
        if which == "ctrl":
            await bus.write(CTRL, junk)
            exp.update(run=junk & 1, mode=(junk >> 1) & 3, echo_off=(junk >> 3) & 1)
            irq_ev, irq_flt = (junk >> 4) & 1, (junk >> 5) & 1
            assert await bus.read(CTRL) == junk & 0x3F, "CTRL read-back"
        elif which == "baud":
            await bus.write(BAUD_CFG, junk)
            exp.update(baud_inc=junk)
            assert await bus.read(BAUD_CFG) == 0, "BAUD_CFG must read 0"
        elif which == "line":
            await bus.write(LINE_CFG, junk)
            exp.update(line_cfg=junk & 7)
            assert await bus.read(LINE_CFG) == junk & 7, "LINE_CFG read-back"
        elif which == "timing":
            await bus.write(TIMING, junk)
            exp.update(t15=junk & 0xFFFF, t35=junk >> 16)
            assert await bus.read(TIMING) == 0, "TIMING must read 0"
        else:
            await bus.write(DE_TIMING, junk)
            exp.update(de_lead=junk & 0xFF, de_tail=(junk >> 8) & 0xFF)
            assert await bus.read(DE_TIMING) == 0, "DE_TIMING must read 0"
        assert b.outs() == exp, f"after writing {which} {junk:#x}: {b.outs()} expected {exp}"
        # writes to read-only / reserved registers: no effect
        victim = random.choice([VERSION, R_CLK_HZ, EVENT_LO, EVENT_HI, RES_0x28, TS_LO, TS_HI])
        await bus.write(victim, random.getrandbits(32))
        assert b.outs() == exp, f"write to register {victim} changed an output"
        assert await bus.read(VERSION) == 0x00010001 and await bus.read(R_CLK_HZ) == CLK_HZ
    # single bits of CTRL, one at a time
    for bit in range(6):
        await bus.write(CTRL, 1 << bit)
        o = b.outs()
        assert (o["run"], o["mode"], o["echo_off"]) == (1 if bit == 0 else 0, (1 << bit >> 1) & 3 if 1 <= bit <= 2 else 0, 1 if bit == 3 else 0), \
            f"CTRL bit {bit}: {o}"
        assert await bus.read(CTRL) == 1 << bit
    await bus.write(CTRL, 0)
    # back-to-back writes in consecutive clocks (no wait states for writes)
    d = dut
    vals = [(CTRL, 0x1B), (BAUD_CFG, 0xA5A55A5A), (LINE_CFG, 5), (TIMING, 0x12345678), (DE_TIMING, 0x0302)]
    await FallingEdge(d.clk)
    for idx, v in vals:
        d.addr.value = idx
        d.wdata.value = v
        d.we.value = 1
        await FallingEdge(d.clk)
    d.we.value = 0
    await ClockCycles(d.clk, 3)
    assert b.outs() == expect_outs(run=1, mode=1, echo_off=1, baud=0xA5A55A5A, line=5, t15=0x5678, t35=0x1234, lead=2, tail=3), b.outs()


@cocotb.test()
async def status_register(dut):
    """Every STATUS field is on its documented bits (each input driven alone, then all random); ev_overflow is sticky, set by a one-clock ev_dropped pulse,
    cleared only by writing 1 to bit 1 (other bits and other values leave it), and a drop in the clearing clock wins."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    inputs = [("ev_nonempty", 0), ("line_low_long", 2), ("bus_idle", 3), ("tx_overflow", 7), ("tx_wr_rejected", 8), ("tx_mode_rejected", 9)]
    for name, bit in inputs:
        getattr(d, name).value = 1
        assert await bus.read(STATUS) == 1 << bit, f"{name}: STATUS {await bus.read(STATUS):#x}"
        getattr(d, name).value = 0
    for st in range(8):
        d.tx_state.value = st
        assert await bus.read(STATUS) == st << 4, f"tx_state {st}"
    d.tx_state.value = 0
    for cnt in (1, 2, 255, 256, 0x155, 0x0AA):
        d.tx_fifo_count.value = cnt
        assert await bus.read(STATUS) == cnt << 11, f"tx_fifo_count {cnt}"
    d.tx_fifo_count.value = 0
    await bus.write(CTRL, 1)
    assert await bus.read(STATUS) == 1 << 20, "run mirror"
    await bus.write(CTRL, 0)
    assert await bus.read(STATUS) == 0
    # hardware mode switch fields (Phase 7b, docs/registers.md): [22:21] debounced switch, [24:23] applied mode, [25] pending, [26] SW2 pressed
    for v in range(4):
        d.sw_db.value = v
        assert await bus.read(STATUS) == v << 21, f"sw_db {v}: {await bus.read(STATUS):#x}"
    d.sw_db.value = 0
    for v in range(4):
        d.mode_applied.value = v
        assert await bus.read(STATUS) == v << 23, f"mode_applied {v}: {await bus.read(STATUS):#x}"
    d.mode_applied.value = 0
    d.mode_pending.value = 1
    assert await bus.read(STATUS) == 1 << 25, "mode_pending"
    d.mode_pending.value = 0
    d.btn_pressed.value = 1
    assert await bus.read(STATUS) == 1 << 26, "btn_pressed"
    d.btn_pressed.value = 0
    # sticky overflow flag
    await FallingEdge(d.clk)
    d.ev_dropped.value = 1
    await FallingEdge(d.clk)
    d.ev_dropped.value = 0
    await ClockCycles(d.clk, 2)
    assert await bus.read(STATUS) == 2, "ev_overflow not set by a one-clock pulse"
    await bus.write(STATUS, 0xFFFFFFFD)                  # every bit but bit 1
    assert await bus.read(STATUS) == 2, "ev_overflow cleared by a write with bit 1 = 0"
    # a drop in the clock where the clear takes effect keeps the flag (set wins): the write is sampled at R0, the clear acts at R1
    await FallingEdge(d.clk)
    d.addr.value = STATUS
    d.wdata.value = 2
    d.we.value = 1
    await FallingEdge(d.clk)
    d.we.value = 0
    d.ev_dropped.value = 1
    await FallingEdge(d.clk)
    d.ev_dropped.value = 0
    await ClockCycles(d.clk, 3)
    assert await bus.read(STATUS) == 2, "set must win over clear"
    await bus.write(STATUS, 2)
    assert await bus.read(STATUS) == 0, "ev_overflow not cleared by writing 1"
    for _ in range(10 if SMOKE else 40):
        v = dict(ev_nonempty=random.getrandbits(1), line_low_long=random.getrandbits(1), bus_idle=random.getrandbits(1),
                 tx_overflow=random.getrandbits(1), tx_wr_rejected=random.getrandbits(1), tx_mode_rejected=random.getrandbits(1))
        st, cnt, run = random.randrange(8), random.randrange(257), random.getrandbits(1)
        swd, mapp, pend, btn = random.randrange(4), random.randrange(4), random.getrandbits(1), random.getrandbits(1)
        for k, x in v.items():
            getattr(d, k).value = x
        d.sw_db.value, d.mode_applied.value, d.mode_pending.value, d.btn_pressed.value = swd, mapp, pend, btn
        d.tx_state.value = st
        d.tx_fifo_count.value = cnt
        await bus.write(CTRL, run)
        want = (v["ev_nonempty"] | v["line_low_long"] << 2 | v["bus_idle"] << 3 | st << 4 | v["tx_overflow"] << 7 | v["tx_wr_rejected"] << 8
                | v["tx_mode_rejected"] << 9 | cnt << 11 | run << 20 | swd << 21 | mapp << 23 | pend << 25 | btn << 26)
        assert await bus.read(STATUS) == want, f"STATUS {await bus.read(STATUS):#x}, expected {want:#x}"


@cocotb.test()
async def event_registers(dut):
    """EVENT_LO / HI: the head word comes from the cycle the read is sampled (a head change one clock later does not reach rdata); LO has no side effect; HI
    pops with exactly one ev_pop pulse in the cycle after the sample; an empty FIFO reads 0 and pops nothing; reads of other registers never pop."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    for _ in range(6 if SMOKE else 20):
        word = random.getrandbits(64) | (1 << 62)
        d.ev_head.value = word
        d.ev_nonempty.value = 1
        n0 = len(b.log)
        assert await bus.read(EVENT_LO) == word & M32, "EVENT_LO"
        assert not b.idxs("ev_pop", n0), "EVENT_LO popped"
        n0 = len(b.log)
        assert await bus.read(EVENT_HI) == word >> 32, "EVENT_HI"
        p = b.idxs("ev_pop", n0)
        assert len(p) == 1, f"EVENT_HI: {len(p)} pop pulses"
        assert p[0] == b.drive("re", n0) + 1, "the pop pulse must be in the cycle after the one the read was sampled in"
    # head changes one clock after the read was sampled: the value read is the old one
    word, other = 0x1111222233334444, 0xAAAABBBBCCCCDDDD
    d.ev_head.value = word
    await FallingEdge(d.clk)
    d.addr.value = EVENT_LO
    d.re.value = 1
    await FallingEdge(d.clk)
    d.re.value = 0
    d.ev_head.value = other
    await FallingEdge(d.clk)
    assert int(d.rdata.value) == word & M32, "rdata followed a head change after the sampling clock"
    await ClockCycles(d.clk, 3)
    assert int(d.rdata.value) == word & M32, "rdata not held"
    # empty FIFO
    d.ev_nonempty.value = 0
    n0 = len(b.log)
    assert await bus.read(EVENT_LO) == 0 and await bus.read(EVENT_HI) == 0, "empty FIFO must read 0"
    assert not b.idxs("ev_pop", n0), "empty FIFO popped"
    d.ev_nonempty.value = 1
    n0 = len(b.log)
    for idx in (VERSION, R_CLK_HZ, CTRL, STATUS, DROP_COUNT, TS_LO, TS_HI, RES_0x28, EVENT_LO):
        await bus.read(idx)
    assert not b.idxs("ev_pop", n0), "a read of another register popped"


@cocotb.test()
async def timestamp_coherence(dut):
    """TS_LO returns the live low word and latches bits 39:32; TS_HI returns the latched value, so LO then HI is one 40-bit value even when the counter's
    low word wraps in between. TS_HI without a previous TS_LO read returns the old latch."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    assert await bus.read(TS_HI) == 0
    hist = {}
    state = {"ts": 0, "n": 0}

    async def counter():
        while True:
            await FallingEdge(d.clk)
            state["ts"] = (state["ts"] + 1) & ((1 << 40) - 1)
            d.ts.value = state["ts"]
            state["n"] += 1
            hist[state["n"]] = state["ts"]
    straddle = 0
    for start in range(0xFFFFFFE8, 0x100000000):
        state["ts"] = (0x00 << 32) | (start & M32)
        state["ts"] += 0xAB << 32
        task = cocotb.start_soon(counter())
        lo = await bus.read(TS_LO)
        await bus.read(VERSION)                          # other reads in between must not move the latch
        hi = await bus.read(TS_HI)
        live_hi = state["ts"] >> 32
        task.cancel()
        full = (hi << 32) | lo
        straddle += int(live_hi != hi)
        cands = [v for v in hist.values() if v == full]
        assert cands, f"LO {lo:#x} / HI {hi:#x} does not match any counter value seen: coherence broken"
        assert hi in (0xAB, 0xAC), hi
    assert straddle > 0, "the low word never wrapped between the LO and HI reads: coherence not exercised"
    # the latch only moves on a TS_LO read
    state["ts"] = 0xCC << 32
    d.ts.value = state["ts"]
    assert await bus.read(TS_HI) != 0xCC


@cocotb.test()
async def drop_count_register(dut):
    """DROP_COUNT reads the input; any write gives exactly one drop_clr pulse; no other write does."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    d.drop_count.value = 0xBEEF
    assert await bus.read(DROP_COUNT) == 0xBEEF
    n0 = len(b.log)
    await bus.write(DROP_COUNT, random.getrandbits(32))
    p = b.idxs("drop_clr", n0)
    assert p == [b.drive("we", n0) + 1], f"drop_clr pulses at {[x - b.drive('we', n0) for x in p]}"
    n0 = len(b.log)
    for idx in (CTRL, BAUD_CFG, LINE_CFG, TIMING, DE_TIMING, STATUS, TX_FIFO, TX_CTRL, VERSION, EVENT_HI, RES_0x28):
        await bus.write(idx, 0 if idx in (TX_FIFO, TX_CTRL) else random.getrandbits(32) & ~1 if idx == CTRL else random.getrandbits(32))
    assert not b.idxs("drop_clr", n0), "drop_clr from a write to another register"


@cocotb.test()
async def tx_command_registers(dut):
    """TX_FIFO: one tx_wr_en pulse with the byte; TX_CTRL: send / abort / flush pulse for their bits only, append_crc is the level of bit 1 with them, one clock;
    no pulse from a write to any other register."""
    b = await new_bench(dut)
    bus = b.bus
    for _ in range(8 if SMOKE else 24):
        byte = random.randrange(256)
        n0 = len(b.log)
        await bus.write(TX_FIFO, (random.getrandbits(24) << 8) | byte)
        p = b.idxs("tx_wr_en", n0)
        assert len(p) == 1 and b.log[p[0]]["tx_wr_data"] == byte and p[0] == b.drive("we", n0) + 1, f"TX_FIFO pulses {p}"
    for v in range(16):
        word = (random.getrandbits(28) << 4) | v
        n0 = len(b.log)
        await bus.write(TX_CTRL, word)
        dr = b.drive("we", n0)
        for key, bit in (("tx_send", 0), ("tx_abort", 2), ("tx_flush", 3)):
            p = b.idxs(key, n0)
            if (v >> bit) & 1:
                assert p == [dr + 1], f"TX_CTRL {v:#x}: {key} pulses {[x - dr for x in p]}"
            else:
                assert not p, f"TX_CTRL {v:#x}: unexpected {key}"
        if v & 1:
            assert b.log[dr + 1]["tx_append"] == (v >> 1) & 1, f"append_crc {b.log[dr + 1]['tx_append']} for {v:#x}"
    n0 = len(b.log)
    for idx in (CTRL, BAUD_CFG, LINE_CFG, TIMING, DE_TIMING, STATUS, DROP_COUNT, VERSION, EVENT_LO, EVENT_HI, RES_0x28, TS_LO, TS_HI, R_CLK_HZ):
        await bus.write(idx, 0xFFFFFFFF if idx != CTRL else 0xFFFFFFC0)
    for key in ("tx_wr_en", "tx_send", "tx_abort", "tx_flush"):
        assert not b.idxs(key, n0), f"{key} pulsed from a write to another register"


@cocotb.test()
async def read_timing(dut):
    """A read: ready is high before, low in exactly one cycle after the sampling edge, high again with the data; rdata holds until the next read; ready stays high
    for writes; consecutive reads of different registers do not mix data."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    d.drop_count.value = 0x1234
    n0 = len(b.log)
    assert await bus.read(R_CLK_HZ) == CLK_HZ
    dr = b.drive("re", n0)
    low = [i - dr for i in range(dr - 1, len(b.log)) if not b.log[i]["ready"]]
    assert low == [1], f"ready low at {low} (relative to the clock the read was sampled in), expected only the wait cycle"
    await ClockCycles(d.clk, 6)
    assert int(d.rdata.value) == CLK_HZ, "rdata not held after the read"
    n0 = len(b.log)
    await bus.write(CTRL, 0)
    assert all(e["ready"] for e in b.log[n0:]), "ready dropped during a write"
    seq = [VERSION, DROP_COUNT, R_CLK_HZ, DROP_COUNT, VERSION, LINE_CFG, DROP_COUNT]
    want = {VERSION: 0x00010001, DROP_COUNT: 0x1234, R_CLK_HZ: CLK_HZ, LINE_CFG: 0}
    for idx in seq:
        assert await bus.read(idx) == want[idx]


@cocotb.test()
async def interrupts(dut):
    """irq[0] = irq_ev_en & ev_nonempty; irq[1] = irq_flt_en & (ev_overflow | line_low_long | tx_overflow | tx_wr_rejected | tx_mode_rejected); levels, no
    interrupt with the enable off."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    faults = ["line_low_long", "tx_overflow", "tx_wr_rejected", "tx_mode_rejected"]
    for ev_en in (0, 1):
        for flt_en in (0, 1):
            await bus.write(CTRL, ctrl(irq_ev=ev_en, irq_flt=flt_en))
            for ne in (0, 1):
                d.ev_nonempty.value = ne
                await ClockCycles(d.clk, 2)
                assert (int(d.irq.value) & 1) == (ev_en & ne), f"irq0 with en {ev_en} nonempty {ne}"
            d.ev_nonempty.value = 0
            for f in faults:
                getattr(d, f).value = 1
                await ClockCycles(d.clk, 2)
                assert ((int(d.irq.value) >> 1) & 1) == flt_en, f"irq1 with en {flt_en} fault {f}"
                getattr(d, f).value = 0
            await FallingEdge(d.clk)
            d.ev_dropped.value = 1
            await FallingEdge(d.clk)
            d.ev_dropped.value = 0
            await ClockCycles(d.clk, 2)
            assert ((int(d.irq.value) >> 1) & 1) == flt_en, "irq1 for the sticky overflow"
            await bus.write(STATUS, 2)
            await ClockCycles(d.clk, 2)
            assert (int(d.irq.value) >> 1) == 0, "irq1 not cleared with the overflow flag"
    await bus.write(CTRL, 0)
    d.ev_nonempty.value = 1
    d.line_low_long.value = 1
    await ClockCycles(d.clk, 2)
    assert int(d.irq.value) == 0, "irq with both enables off"


@cocotb.test()
async def random_transactions(dut):
    """Random reads and writes of all 16 registers with random status inputs, against a Python model of the register file."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    st = dict(ctrl=0, line=0)
    n = 150 if SMOKE else 1500
    for k in range(n):
        idx = random.randrange(16)
        if random.random() < 0.5:
            v = random.getrandbits(32)
            await bus.write(idx, v)
            if idx == CTRL:
                st["ctrl"] = v & 0x3F
            elif idx == LINE_CFG:
                st["line"] = v & 7
        else:
            d.drop_count.value = random.getrandbits(16)
            d.ev_head.value = random.getrandbits(64)
            d.ev_nonempty.value = random.getrandbits(1)
            d.ts.value = random.getrandbits(40)
            got = await bus.read(idx)
            if idx == VERSION:
                want = 0x00010001
            elif idx == R_CLK_HZ:
                want = CLK_HZ
            elif idx == CTRL:
                want = st["ctrl"]
            elif idx == LINE_CFG:
                want = st["line"]
            elif idx == DROP_COUNT:
                want = int(d.drop_count.value)
            elif idx == EVENT_LO:
                want = int(d.ev_head.value) & M32 if int(d.ev_nonempty.value) else 0
            elif idx == EVENT_HI:
                want = int(d.ev_head.value) >> 32 if int(d.ev_nonempty.value) else 0
            elif idx == TS_LO:
                want = int(d.ts.value) & M32
            elif idx in (BAUD_CFG, TIMING, DE_TIMING, RES_0x28, TX_FIFO, TX_CTRL):
                want = 0
            else:
                want = None
            if want is not None:
                assert got == want, f"transaction {k}: read of register {idx} = {got:#x}, expected {want:#x}"
            if idx == STATUS:
                assert got >> 27 == 0 and (got >> 20) & 1 == st["ctrl"] & 1 and (got >> 10) & 1 == 0, f"STATUS reserved bits {got:#x}"


@cocotb.test()
async def power_up_without_reset(dut):
    """Every register 0 and no reset pulse (FPGA configuration): run 0, mode SNIFF, the bus works; only DE lead differs from the reset value (0, not 1)."""
    b = Bench(dut)
    await b.setup(do_reset=False)
    n = zero_regs(dut.u, "rtl/regs.v")
    assert n >= 18, f"only {n} registers zeroed"
    await ClockCycles(dut.clk, 4)
    assert b.outs() == expect_outs(lead=0)
    assert int(dut.irq.value) == 0
    assert await b.bus.read(VERSION) == 0x00010001
    await b.bus.write(CTRL, ctrl(run=1, mode=1))
    assert b.outs()["run"] == 1 and b.outs()["mode"] == 1


@cocotb.test()
async def reset_clears_everything(dut):
    """A reset after every register held a non-default value: outputs, read-backs, the sticky overflow flag, the timestamp latch and the pulses are back to
    their reset values."""
    b = await new_bench(dut)
    bus, d = b.bus, dut
    await bus.write(CTRL, 0x3F)
    await bus.write(BAUD_CFG, 0xFFFFFFFF)
    await bus.write(LINE_CFG, 7)
    await bus.write(TIMING, 0xFFFFFFFF)
    await bus.write(DE_TIMING, 0xFFFF)
    d.ts.value = 0x77_0000_0001
    await bus.read(TS_LO)
    d.ev_nonempty.value = 1
    await FallingEdge(d.clk)
    d.ev_dropped.value = 1
    await FallingEdge(d.clk)
    d.ev_dropped.value = 0
    assert (await bus.read(STATUS)) & 2 and await bus.read(TS_HI) == 0x77
    d.rst.value = 1
    await ClockCycles(d.clk, 3)
    d.rst.value = 0
    d.ev_nonempty.value = 0
    d.ts.value = 0
    await ClockCycles(d.clk, 3)
    assert b.outs() == expect_outs(), b.outs()
    assert await bus.read(CTRL) == 0 and await bus.read(LINE_CFG) == 0 and await bus.read(STATUS) == 0 and await bus.read(TS_HI) == 0
    assert int(d.irq.value) == 0
