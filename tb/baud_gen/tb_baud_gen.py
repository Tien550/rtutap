"""cocotb tests for baud_gen (SPEC section 5: measured tick rate vs ideal, error < 0.5 %).

Spacings are measured in whole clocks from the simulation time of each tick16 rising edge, so the python side does one
iteration per tick, not per clock.
"""

import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, with_timeout
from cocotb.utils import get_sim_time

from common.baud import baud_inc, ideal_tick_clocks
from common.cocotb_util import clock_period_ps, reset, start_clock
from common.matrix import BAUD_LIST

CLK_HZ = int(os.environ["CLK_HZ"])
NTICKS = int(os.environ["NTICKS"])
ACC_W = int(os.environ.get("ACC_W", 32))
PERIOD_PS = clock_period_ps(CLK_HZ)
MAX_ERR = 0.005


async def setup(dut):
    dut.baud_inc.value = 0
    await start_clock(dut, CLK_HZ)
    await reset(dut)


async def spacings(dut, n):
    """Clocks between n+1 consecutive tick16 pulses."""
    await RisingEdge(dut.tick16)
    prev = get_sim_time("ps")
    out = []
    for _ in range(n):
        await RisingEdge(dut.tick16)
        now = get_sim_time("ps")
        out.append(round((now - prev) / PERIOD_PS))
        prev = now
    return out


def spacing_bounds(inc):
    """Spacing between carries of an ACC_W accumulator is floor or ceil of 2^ACC_W / inc."""
    lo = (1 << ACC_W) // inc
    hi = -(-(1 << ACC_W) // inc)
    return lo, hi


@cocotb.test()
async def tick_rate_matrix(dut):
    """Every standard baud: average tick rate within 0.5 % of 16 * baud; spacing exactly floor/ceil of the ideal."""
    await setup(dut)
    bad = []
    dut._log.info("CLK_HZ=%d, %d ticks per baud", CLK_HZ, NTICKS)
    dut._log.info("  baud   inc          avg clk/tick  ideal      error      spacing min..max")
    for baud in BAUD_LIST:  # baud_inc changes on the fly, no reset in between
        inc = baud_inc(CLK_HZ, baud, ACC_W)
        dut.baud_inc.value = inc
        await RisingEdge(dut.tick16)  # let the previous setting flush out
        sp = await spacings(dut, NTICKS)
        avg = sum(sp) / len(sp)
        ideal = ideal_tick_clocks(CLK_HZ, baud)
        err = avg / ideal - 1
        lo, hi = spacing_bounds(inc)
        dut._log.info("  %-6d %-12d %-13.4f %-10.4f %+.5f%%  %d..%d", baud, inc, avg, ideal, err * 100, min(sp), max(sp))
        if abs(err) >= MAX_ERR:
            bad.append(f"{baud} baud: error {err * 100:+.4f} %")
        if min(sp) < lo or max(sp) > hi:
            bad.append(f"{baud} baud: spacing {min(sp)}..{max(sp)} outside {lo}..{hi}")
    assert not bad, "; ".join(bad)


@cocotb.test()
async def random_inc_spacing(dut):
    """Random increments (not just the standard bauds) keep the floor/ceil spacing property."""
    await setup(dut)
    for _ in range(8):
        inc = random.randint((1 << ACC_W) // 400, (1 << ACC_W) // 6)  # 6..400 clocks per tick
        dut.baud_inc.value = inc
        await RisingEdge(dut.tick16)
        sp = await spacings(dut, 64)
        lo, hi = spacing_bounds(inc)
        assert lo <= min(sp) and max(sp) <= hi, f"inc {inc}: spacing {min(sp)}..{max(sp)} outside {lo}..{hi}"


@cocotb.test()
async def tick_is_one_clock_wide(dut):
    await setup(dut)
    for baud in (BAUD_LIST[0], BAUD_LIST[-1]):
        dut.baud_inc.value = baud_inc(CLK_HZ, baud, ACC_W)
        await RisingEdge(dut.tick16)
        t0 = get_sim_time("ps")
        await FallingEdge(dut.tick16)
        assert get_sim_time("ps") - t0 == PERIOD_PS, f"tick16 not one clock wide at {baud} baud"


@cocotb.test()
async def zero_increment_stops_ticks(dut):
    await setup(dut)
    slow = ideal_tick_clocks(CLK_HZ, BAUD_LIST[0])
    dut.baud_inc.value = baud_inc(CLK_HZ, BAUD_LIST[-1], ACC_W)
    await RisingEdge(dut.tick16)
    dut.baud_inc.value = 0
    await ClockCycles(dut.clk, 2)  # a tick already in the pipeline may still appear
    count = 0

    async def watch():
        nonlocal count
        while True:
            await RisingEdge(dut.tick16)
            count += 1

    watcher = cocotb.start_soon(watch())
    await ClockCycles(dut.clk, int(3 * slow) + 10)
    watcher.cancel()
    assert count == 0, f"{count} ticks with baud_inc = 0"
    dut.baud_inc.value = baud_inc(CLK_HZ, BAUD_LIST[-1], ACC_W)
    await with_timeout(RisingEdge(dut.tick16), 100 * PERIOD_PS, "ps")  # ticks resume


@cocotb.test()
async def reset_clears_phase(dut):
    """No tick while in reset; first tick after release comes ceil(2^ACC_W / inc) clocks later (accumulator was cleared)."""
    await setup(dut)
    inc = baud_inc(CLK_HZ, BAUD_LIST[1], ACC_W)
    dut.baud_inc.value = inc
    for _ in range(3):
        await ClockCycles(dut.clk, random.randint(5, 3 * int(ideal_tick_clocks(CLK_HZ, BAUD_LIST[1]))))
        dut.rst.value = 1
        await ClockCycles(dut.clk, 1)
        for _ in range(3):
            await FallingEdge(dut.clk)
            assert dut.tick16.value == 0, "tick16 during reset"
        await RisingEdge(dut.clk)
        dut.rst.value = 0
        t_release = get_sim_time("ps")
        await RisingEdge(dut.tick16)
        clocks = round((get_sim_time("ps") - t_release) / PERIOD_PS)
        assert clocks == spacing_bounds(inc)[1], f"first tick after reset after {clocks} clocks"
