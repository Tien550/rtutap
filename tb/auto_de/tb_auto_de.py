"""cocotb tests for auto_de (SPEC section 5 "auto_de", docs/auto_de.md). The testbench plays tx_path: it drives req and feeds uart_tx.

Timing convention: signals the testbench drives at a falling clock edge are sampled by the DUT at the next rising edge (half a period
later) and registered outputs change at that edge. Expected times are derived from the observed tick16 pulses, so every check is an
exact equality: the lead-th tick16 pulse at or after the DE rise, the first pulse after the accept, the tail-th pulse after the end
of the last stop bit. Environment: CLK_HZ, BAUD, MODE (smoke = Icarus cross-check, fast, full).
"""

import bisect
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, with_timeout
from cocotb.utils import get_sim_time

from common.baud import baud_inc
from common.edgelog import EdgeLog
from common.regs import zero_regs
from common.uartlib import ALL_COMBOS, CLK_HZ, MODE, PAR_NONE, PERIOD_PS, SMOKE, SPECIAL_BYTES, cfg_word, combo_name

BAUD = int(os.environ.get("BAUD", "115200"))
P = PERIOD_PS
HALF = P // 2
COMBOS = ALL_COMBOS if MODE != "smoke" else ALL_COMBOS[:2]
LEADS = [0, 1, 2, 3, 16, 255] if not SMOKE else [0, 1, 3]
TAILS = [0, 1, 2, 3, 16, 255] if not SMOKE else [0, 2]
TICK_CLK = CLK_HZ / (16 * BAUD)            # clocks per tick16
WATCH = ["de", "lead_done", "txd", "busy", "tick16", "char_done"]
LIMIT = int(40 * 16 * TICK_CLK) + 200      # clocks: a character takes at most 12 bit times


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.log = None
        self.cfg = (PAR_NONE, 0)

    async def setup(self, do_reset=True):
        d = self.dut
        d.rst.value = 1 if do_reset else 0
        for n in ("req", "in_valid", "in_data", "lead", "tail", "baud_inc", "line_cfg"):
            getattr(d, n).value = 0
        await RisingEdge(d.clk)
        self.log = EdgeLog(d, WATCH)
        if do_reset:
            await self.reset()
        self.set_line(BAUD, *self.cfg)

    async def reset(self, cycles=3):
        d = self.dut
        await FallingEdge(d.clk)
        d.rst.value = 1
        await ClockCycles(d.clk, cycles)
        await FallingEdge(d.clk)
        d.rst.value = 0
        await ClockCycles(d.clk, 2)

    def set_line(self, baud, par, stop2):
        self.cfg = (par, stop2)
        self.dut.baud_inc.value = baud_inc(CLK_HZ, baud)
        self.dut.line_cfg.value = cfg_word(par, stop2)

    async def fall(self):
        await FallingEdge(self.dut.clk)
        return get_sim_time("ps")

    async def sync_tick(self, offset):
        """Return `offset` falling edges after a tick16 pulse (a way to sweep the phase of what follows against the tick grid)."""
        await RisingEdge(self.dut.tick16)
        for _ in range(offset + 1):
            await FallingEdge(self.dut.clk)
        return get_sim_time("ps")

    async def play(self, chars, lead, tail, feed="eager", offset=0):
        """One frame as tx_path sends it. Returns the record: sampling edges of req / accepts / req drop."""
        d = self.dut
        rec = dict(chars=list(chars), lead=lead, tail=tail, accepts=[], t_req=None, t_req_drop=None)
        d.lead.value = lead
        d.tail.value = tail
        if offset is not None:
            await self.sync_tick(offset)
        t = await self.fall()
        d.req.value = 1
        rec["t_req"] = t + HALF
        t = await self.wait_high(d.lead_done, int((lead + 8) * TICK_CLK * 2) + 200, "lead_done")
        for i, x in enumerate(chars):
            if i and feed == "lazy":                        # next character when the previous one has ended
                t = await self.wait_high(d.char_done, LIMIT, "char_done")
            elif i and feed == "hiccup":                    # the line goes idle for a while between characters, req stays
                await ClockCycles(d.clk, random.randrange(3, int(8 * TICK_CLK) + 10))
                t = await self.fall()
                t = await self.wait_high(d.in_ready, LIMIT, "in_ready")
            d.in_data.value = x
            d.in_valid.value = 1
            t = await self.wait_high(d.in_ready, LIMIT, "in_ready")      # eager: held until uart_tx takes it
            rec["accepts"].append(t + HALF)
            t = await self.fall()
            d.in_valid.value = 0
        d.req.value = 0                                    # the cycle after the last accept, as tx_path does
        rec["t_req_drop"] = t + HALF
        return rec

    async def wait_high(self, sig, limit_clk, what):
        """At a falling edge: return the time of the first falling edge (now or later) where `sig` is high."""
        if not int(sig.value):
            try:
                await with_timeout(RisingEdge(sig), limit_clk * P, "ps")
            except Exception:
                raise AssertionError(f"{what} never rose within {limit_clk} clocks") from None
            await FallingEdge(self.dut.clk)
        return get_sim_time("ps")

    async def wait_quiet(self, ticks=40):
        """Let the tail run out: DE low and some ticks of margin."""
        if int(self.dut.de.value):
            try:
                await with_timeout(FallingEdge(self.dut.de), LIMIT * 3 * P, "ps")
            except Exception:
                raise AssertionError("DE never fell") from None
        await ClockCycles(self.dut.clk, int(ticks * TICK_CLK) + 5)

    # ---- checking ----------------------------------------------------------------------------------------------------------
    def pulses(self):
        return self.log.times("tick16", 1)

    def check_frame(self, rec, what, de_was_on=False):
        lg = self.log
        pulses = self.pulses()
        lead, tail = rec["lead"], rec["tail"]
        if not de_was_on:
            rises = [t for t in lg.times("de", 1) if t >= rec["t_req"]]
            assert rises and rises[0] == rec["t_req"], f"{what}: DE rose at {rises[:1]}, expected at the sampling edge of req {rec['t_req']}"
            t_de = rises[0]
            if lead == 0:
                q = t_de - P
            else:
                k = bisect.bisect_left(pulses, t_de)
                assert k + lead <= len(pulses), f"{what}: not enough tick16 pulses after DE"
                q = pulses[k + lead - 1]
            assert rec["accepts"][0] == q + 2 * P, (f"{what}: first character accepted {(rec['accepts'][0] - q - 2 * P) / P:+.1f} clocks "
                                                    f"from the exact lead of {lead} ticks")
            starts = [t for t, v in lg.log["txd"][1:] if v == 0 and t > t_de]
            assert starts, f"{what}: no start bit"
            k = bisect.bisect_left(pulses, rec["accepts"][0])
            assert starts[0] == pulses[k] + P, (f"{what}: first start bit {(starts[0] - pulses[k] - P) / P:+.1f} clocks from the tick after the "
                                                f"accept")
        # end of the last character, DE fall
        done = [t for t in lg.times("char_done", 1) if t > rec["accepts"][0]]
        assert len(done) >= len(rec["chars"]), f"{what}: {len(done)} char_done for {len(rec['chars'])} characters"
        t_cd = done[len(rec["chars"]) - 1]
        falls = [t for t in lg.times("de", 0) if t > t_cd - 2 * P]
        assert falls, f"{what}: DE never fell"
        if tail == 0:
            want = t_cd + P
        else:
            k = bisect.bisect_right(pulses, t_cd)
            assert k + tail <= len(pulses), f"{what}: not enough tick16 pulses after the frame (tail {tail})"
            want = pulses[k + tail - 1] + P
        assert falls[0] == want, f"{what}: DE fell {(falls[0] - want) / P:+.1f} clocks from the exact tail of {tail} ticks"
        return t_cd, falls[0]

    def check_continuity(self, what, t0=0):
        """Whenever uart_tx is busy or txd is low, DE is high (checked after every event of busy / txd / de)."""
        lg = self.log
        ts = sorted({t for n in ("busy", "txd", "de") for t, _ in lg.log[n][1:] if t >= t0})
        for t in ts:
            if (lg.at("busy", t) or lg.at("txd", t) == 0) and not lg.at("de", t):
                raise AssertionError(f"{what}: DE low at {t} ps while uart_tx is busy={lg.at('busy', t)} txd={lg.at('txd', t)}")

    def clear(self):
        self.log.clear()


def offsets(n):
    """Phases (clocks after a tick16 pulse) to sweep: the edges of the tick period and random ones."""
    top = max(int(TICK_CLK) - 2, 1)
    base = {0, 1, 2, top, max(top - 1, 0)}
    base |= {random.randrange(0, top + 1) for _ in range(n)}
    return sorted(base)


def rand_data(n):
    return [random.choice(SPECIAL_BYTES + (random.randrange(256),)) for _ in range(n)]


async def new_bench(dut, cfg=None):
    b = Bench(dut)
    if cfg:
        b.cfg = cfg
    await b.setup()
    await ClockCycles(dut.clk, 6)
    return b


# ---- tests ----------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def lead_timing(dut):
    """DE rises at the sampling edge of req; the first character is accepted at the lead-th tick16 after it and its start bit follows
    on the next tick: DE-rise -> start bit is lead..lead+1 ticks, exactly as derived from the tick pulses (phase swept)."""
    b = await new_bench(dut)
    for lead in LEADS:
        seen = set()
        offs = offsets(2 if lead < 255 else 0)
        for off in offs[: (4 if lead < 255 else 2)] + ([offs[-1]] if lead < 255 else []):
            tail = random.choice(TAILS[:3])
            rec = await b.play(rand_data(random.choice([1, 2])), lead, tail, offset=off)
            await b.wait_quiet()
            b.check_frame(rec, f"lead {lead} tail {tail} offset {off}")
            t_de = rec["t_req"]
            starts = [t for t, v in b.log.log["txd"][1:] if v == 0 and t > t_de]
            n = bisect.bisect_right(b.pulses(), starts[0] - P) - bisect.bisect_left(b.pulses(), t_de)
            seen.add(n)
            assert lead <= n <= lead + 2, f"lead {lead}: {n} tick16 between DE and the start bit"
            b.check_continuity(f"lead {lead}", t_de)
            b.clear()
        assert seen & {lead + 1}, f"lead {lead}: tick counts seen {sorted(seen)}"


@cocotb.test()
async def tail_timing(dut):
    """DE falls exactly `tail` tick16 after the end of the last stop bit (tail 0: the clock after), for every parity / stop combo."""
    for par, stop2 in COMBOS:
        b = await new_bench(dut, (par, stop2))
        for tail in TAILS:
            rec = await b.play(rand_data(random.choice([1, 2, 3])), random.choice([0, 1, 2]), tail, feed=random.choice(["eager", "lazy"]),
                               offset=random.choice(offsets(1)))
            await b.wait_quiet()
            b.check_frame(rec, f"{combo_name(par, stop2)} tail {tail}")
            b.check_continuity(f"{combo_name(par, stop2)} tail {tail}")
            b.clear()


@cocotb.test()
async def never_low_mid_character(dut):
    """Data 0x00 / 0xFF / 0x55 / 0xAA / random, back-to-back, one tick apart and with gaps between the characters (req held): DE is
    high whenever uart_tx is busy or txd is low, and falls once per frame."""
    for par, stop2 in COMBOS:
        b = await new_bench(dut, (par, stop2))
        nf = 0
        for data in ([0x00, 0xFF], [0x55, 0xAA, 0x00], [0xFF, 0x00, 0xFF, 0x55], rand_data(4), rand_data(5)):
            for feed in ("eager", "lazy", "hiccup"):
                if MODE == "smoke" and feed == "hiccup":
                    continue
                rec = await b.play(data, random.choice([0, 1, 2]), random.choice([0, 1, 3]), feed=feed, offset=random.choice(offsets(1)))
                await b.wait_quiet()
                nf += 1
                b.check_frame(rec, f"{combo_name(par, stop2)} {feed} {[hex(x) for x in data]}")
        b.check_continuity(f"{combo_name(par, stop2)}")
        assert len(b.log.times("de", 1)) == nf and len(b.log.times("de", 0)) == nf, \
            f"DE edges: {len(b.log.times('de', 1))} rises, {len(b.log.times('de', 0))} falls for {nf} frames"


@cocotb.test()
async def rerequest_during_tail(dut):
    """A new req while the tail of the previous frame runs: DE stays high (one rise, one fall for two frames), the lead is skipped
    (lead 255 programmed) and the tail of the second frame applies."""
    b = await new_bench(dut)
    tail = 200 if not SMOKE else 100
    await b.play([0x5A], 0, tail, offset=2)
    await RisingEdge(dut.char_done)
    for _ in range(int(60 * TICK_CLK)):                       # 60 ticks into the tail
        await FallingEdge(dut.clk)
    assert int(dut.de.value) == 1, "DE already low inside the tail"
    t_req = get_sim_time("ps") + HALF
    rec2 = await b.play([0xA5, 0x00], 255, 3, offset=None)
    await b.wait_quiet()
    t_st = [t for t, v in b.log.log["txd"][1:] if v == 0 and t > t_req][0]
    assert t_st - t_req <= (3 + 2) * TICK_CLK * P + 6 * P, f"second frame started {(t_st - t_req) / P:.0f} clocks after req: the lead was not skipped"
    assert len(b.log.times("de", 1)) == 1 and len(b.log.times("de", 0)) == 1, \
        f"DE edges: {len(b.log.times('de', 1))} rises {len(b.log.times('de', 0))} falls over two frames"
    pulses = b.pulses()
    done = b.log.times("char_done", 1)
    t_cd = done[-1]
    k = bisect.bisect_right(pulses, t_cd)
    fall = b.log.times("de", 0)[0]
    assert fall == pulses[k + 3 - 1] + P, f"DE fell {(fall - pulses[k + 2] - P) / P:+.1f} clocks from the exact tail of the second frame"
    b.check_continuity("rerequest")
    assert rec2["accepts"]


@cocotb.test()
async def withdraw_before_character(dut):
    """req withdrawn before any character was sent (in the lead, or after it): DE falls at the sampling edge of the withdrawal,
    no tail, txd stays high; the next frame is normal."""
    b = await new_bench(dut)
    for lead, ticks in ((100, 30), (100, 90), (4, 12), (0, 6), (2, 20)):      # withdrawn inside the lead, or after it elapsed
        for tail in (0, 50):
            b.clear()
            dut.lead.value = lead
            dut.tail.value = tail
            await b.sync_tick(random.choice(offsets(1)))
            t = await b.fall()
            dut.req.value = 1
            t_req = t + HALF
            for _ in range(int(ticks * TICK_CLK) + random.randrange(0, 4)):
                t = await b.fall()
            dut.req.value = 0
            t_drop = t + HALF
            await ClockCycles(dut.clk, int(8 * TICK_CLK) + 20)
            falls = [x for x in b.log.times("de", 0) if x > t_req]
            assert falls and falls[0] == t_drop, f"lead {lead} after {ticks} ticks: DE fell at {falls[:1]}, expected at the withdrawal edge {t_drop}"
            assert not [x for x in b.log.times("txd", 0) if x > t_req], "txd fell although no character was sent"
        rec = await b.play(rand_data(2), random.choice([0, 1, 3]), random.choice([0, 2]), offset=random.choice(offsets(1)))
        await b.wait_quiet()
        b.check_frame(rec, f"frame after a withdrawn request (lead {lead})")


@cocotb.test()
async def config_latched_per_frame(dut):
    """lead and tail changed right after req rises (or during the frame) do not affect the running frame; the next frame uses them."""
    b = await new_bench(dut)
    for lead, tail, lead2, tail2 in ((3, 4, 200, 200), (20, 2, 1, 150), (1, 40, 0, 0)):
        result = {}

        async def run():
            result["rec"] = await b.play(rand_data(2), lead, tail, offset=random.choice(offsets(1)))
        task = cocotb.start_soon(run())
        await RisingEdge(dut.req)
        await FallingEdge(dut.clk)
        await FallingEdge(dut.clk)
        dut.lead.value = lead2                        # changes while the lead counts, and later while the frame is on the line
        dut.tail.value = tail2
        await task
        dut.lead.value = lead2
        dut.tail.value = tail2
        await b.wait_quiet()
        b.check_frame(result["rec"], f"frame with ({lead},{tail}) while the registers change to ({lead2},{tail2})")
        rec = await b.play(rand_data(2), lead2, tail2, offset=random.choice(offsets(1)))
        await b.wait_quiet()
        b.check_frame(rec, f"next frame with ({lead2},{tail2})")
        b.clear()


@cocotb.test()
async def reset_mid_frame(dut):
    """rst in the lead, in a character, in the tail: DE and txd are idle after it (DE low at the sampling edge of the reset) and
    the next frame is exact."""
    for kind in ("lead", "char", "tail"):
        b = await new_bench(dut)
        b.clear()
        lead, tail = (60, 3) if kind == "lead" else (1, 3) if kind == "char" else (0, 150)
        task = cocotb.start_soon(b.play(rand_data(2), lead, tail, feed="eager", offset=1))
        await RisingEdge(dut.req)
        if kind == "lead":
            for _ in range(int(20 * TICK_CLK)):
                await FallingEdge(dut.clk)
        elif kind == "char":
            await RisingEdge(dut.busy)
            for _ in range(int(40 * TICK_CLK)):
                await FallingEdge(dut.clk)
        else:
            await RisingEdge(dut.char_done)                # first character ends; wait for the second
            await RisingEdge(dut.char_done)
            for _ in range(int(40 * TICK_CLK)):
                await FallingEdge(dut.clk)
        assert int(dut.de.value) == 1, f"{kind}: DE low before the reset"
        task.cancel()
        dut.in_valid.value = 0
        dut.req.value = 0
        dut.rst.value = 1
        t_rst = get_sim_time("ps") + HALF
        await ClockCycles(dut.clk, 3)
        dut.rst.value = 0
        await ClockCycles(dut.clk, 2)
        falls = [x for x in b.log.times("de", 0) if x > t_rst - P]
        assert falls and falls[0] <= t_rst + P, f"{kind}: DE fell at {falls[:1]}, reset sampled at {t_rst}"
        assert int(dut.txd.value) == 1 and int(dut.busy.value) == 0 and int(dut.de.value) == 0, f"{kind}: not idle after reset"
        b.clear()
        rec = await b.play(rand_data(2), 2, 2, offset=0)
        await b.wait_quiet()
        b.check_frame(rec, f"frame after reset in {kind}")


@cocotb.test()
async def power_up_without_reset(dut):
    """FPGA configuration state: every register 0, no reset pulse: DE low, txd high, and the first frame is exact."""
    b = Bench(dut)
    await b.setup(do_reset=False)
    n = 0
    for scope, path in ((dut.u_de, "rtl/auto_de.v"), (dut.u_tx, "rtl/uart_tx.v"), (dut.u_baud, "rtl/baud_gen.v")):
        n += zero_regs(scope, path)
    assert n >= 15, f"only {n} registers zeroed: register scan broken"
    await ClockCycles(dut.clk, 40)
    assert int(dut.de.value) == 0 and int(dut.txd.value) == 1 and int(dut.busy.value) == 0, "not idle at power-up"
    rec = await b.play(rand_data(2), 1, 2, offset=2)
    await b.wait_quiet()
    b.check_frame(rec, "first frame after power-up")
