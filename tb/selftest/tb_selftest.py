"""cocotb tests for selftest_tick: the tick period must be 1 us at every CLK_HZ."""

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge
from cocotb.utils import get_sim_time

CLK_HZ = int(os.environ["CLK_HZ"])


async def start(dut):
    half_ps = round(0.5e12 / CLK_HZ)  # cocotb Clock needs an even period in ps (12 MHz: 83334, +0.001 %)
    cocotb.start_soon(Clock(dut.clk, 2 * half_ps, unit="ps").start())
    dut.rst.value = 1
    await ClockCycles(dut.clk, 3)
    dut.rst.value = 0


@cocotb.test()
async def tick_period_is_1us(dut):
    await start(dut)
    stamps = []
    for _ in range(6):
        await RisingEdge(dut.tick)
        stamps.append(get_sim_time("ns"))
    for a, b in zip(stamps, stamps[1:]):
        assert abs((b - a) - 1000) <= 2, f"tick spacing {b - a} ns at {CLK_HZ} Hz"


@cocotb.test()
async def tick_is_one_clock_wide(dut):
    await start(dut)
    await RisingEdge(dut.tick)
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.tick.value == 0


@cocotb.test()
async def reset_restarts_count(dut):
    """Reset after a random number of cycles: no tick during reset, spacing correct again."""
    await start(dut)
    await ClockCycles(dut.clk, random.randint(1, 3 * (CLK_HZ // 1_000_000)))
    dut.rst.value = 1
    await ClockCycles(dut.clk, 2)
    assert dut.tick.value == 0
    dut.rst.value = 0
    await RisingEdge(dut.tick)
    t0 = get_sim_time("ns")
    await RisingEdge(dut.tick)
    assert abs((get_sim_time("ns") - t0) - 1000) <= 2
