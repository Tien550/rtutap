"""TX -> RX loopback (SPEC section 5: loopback of random bytes through uart_tx and uart_rx on one baud_gen).

MODE=volume: 10k random bytes for every parity/stop combo at 115200 baud. Otherwise the usual cells / byte budget.
"""

import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer, with_timeout

from common.baud import baud_inc
from common.cocotb_util import reset
from txlib import CLK_HZ, COMBOS, MODE, cells, cfg_word, char_bits, combo_name, nbytes, random_bytes, volume_combos


def plan():
    if MODE == "volume":
        return [(115200, 10_000)]
    return [(b, None) for b in cells()]


@cocotb.test()
async def loopback_random_bytes(dut):
    rx = []

    async def mon():
        while True:
            await RisingEdge(dut.rx_valid)
            await ReadOnly()
            rx.append((int(dut.rx_data.value), int(dut.rx_parity_err.value), int(dut.rx_framing_err.value), int(dut.rx_brk.value)))

    dut.in_valid.value = 0
    dut.in_data.value = 0
    dut.line_cfg.value = 0
    dut.baud_inc.value = 0
    dut.rst.value = 1
    await reset(dut)
    await ClockCycles(dut.clk, 4)
    cocotb.start_soon(mon())

    for baud, n_fixed in plan():
        for par, stop2 in (volume_combos() if MODE == "volume" else COMBOS):
            n = n_fixed or nbytes(baud, par, stop2)
            dut.baud_inc.value = baud_inc(CLK_HZ, baud)
            dut.line_cfg.value = cfg_word(par, stop2)
            bit_ps = 1e12 / baud
            data = [random.randrange(256) for _ in range(n)] if MODE == "volume" else random_bytes(n)
            rx.clear()
            for i, x in enumerate(data):
                if random.random() < 0.3:  # idle gap
                    await Timer(int(random.random() * 3 * char_bits(par, stop2) * bit_ps), "ps")
                dut.in_data.value = x
                dut.in_valid.value = 1
                await with_timeout(FallingEdge(dut.in_ready), int(100 * bit_ps), "ps")  # taken at this clock edge; see TxBench.push for why we wait one more edge
                await RisingEdge(dut.clk)
                dut.in_valid.value = 0
            for _ in range(1000):   # a busy that never falls must fail the test, not hang it
                if not int(dut.busy.value):
                    break
                await Timer(int(bit_ps), "ps")
            assert not int(dut.busy.value), "busy never fell"
            await Timer(int(2 * bit_ps), "ps")
            what = f"{baud} {combo_name(par, stop2)}"
            assert [r[0] for r in rx] == data, f"{what}: {len(rx)} bytes received, {len(data)} sent"
            assert all(r[1:] == (0, 0, 0) for r in rx), f"{what}: rx reported an error flag"
        dut._log.info("loopback: %d baud OK (%d bytes per combo)", baud, n)

