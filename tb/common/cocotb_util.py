"""cocotb helpers shared by the testbenches (import only inside the cocotb process)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles


def clock_period_ps(clk_hz):
    """Even period in ps, as cocotb's Clock needs (12 MHz: 83334 ps half period, +0.001 %)."""
    return 2 * round(0.5e12 / clk_hz)


async def start_clock(dut, clk_hz):
    cocotb.start_soon(Clock(dut.clk, clock_period_ps(clk_hz), unit="ps").start())


async def reset(dut, cycles=3):
    dut.rst.value = 1
    await ClockCycles(dut.clk, cycles)
    dut.rst.value = 0
