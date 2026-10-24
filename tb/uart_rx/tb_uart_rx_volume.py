"""uart_rx volume run (SPEC section 5): 10k random bytes for every parity/stop combo at 115200 baud, random idle gaps."""

import os
import random

import cocotb
from cocotb.triggers import ClockCycles

from rxlib import Bench, char_levels, combo_name, volume_combos

N = int(os.environ.get("VOL_N", 10_000))
BAUD = 115200


@cocotb.test()
async def volume_random_bytes(dut):
    b = Bench(dut)
    await b.setup()
    await ClockCycles(dut.clk, 4)
    for par, stop2 in volume_combos():
        b.set_line(BAUD, par, stop2)
        data = [random.randrange(256) for _ in range(N)]
        b.clear()
        await b.play(b.stream([char_levels(x, par, stop2) for x in data], b.bit_ps, lambda: random.choice([0, 0, 1, 2, 3])))
        b.expect(f"volume {combo_name(par, stop2)}", [(x, 0, 0, 0) for x in data])
        b.check_start_latency(f"volume {combo_name(par, stop2)}")
        b.check_clean("volume")
        dut._log.info("volume %s: %d bytes OK", combo_name(par, stop2), N)
