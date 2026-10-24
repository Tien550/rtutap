"""cocotb tests for uart_tx (SPEC section 5: a UART monitor decodes the output). MODE as in tb_uart_rx."""

import random
import re
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from cocotb.utils import get_sim_time

from txlib import (
    CLK_HZ, COMBOS, MODE, PAR_EVEN, PAR_NONE, PAR_ODD, PERIOD_PS, SMOKE, TxBench, cells, cfg_word, char_bits, combo_name,
    nbytes, random_bytes, single_bauds,
)

TEST_BAUDS = single_bauds()
REPO = Path(__file__).resolve().parents[2]


async def new_bench(dut):
    b = TxBench(dut)
    await b.setup()
    return b


async def run_and_check(b, what, data, par, stop2, gap_ps=None, back_to_back=False):
    cfgs = [(par, stop2)] * len(data)
    b.clear()
    await b.send(data, gap_ps)
    await b.wait_idle()
    got = b.decode(cfgs, what)
    assert [g[0] for g in got] == list(data), f"{what}: sent {list(data)[:6]}..., decoded {[g[0] for g in got][:6]}..."
    starts = [g[1] for g in got]
    if back_to_back:
        b.check_back_to_back(starts, cfgs, what)
    b.check_busy_and_done(starts, cfgs, what)


@cocotb.test()
async def encode_all_combos_back_to_back(dut):
    """Every cell x every parity/stop combo: random bytes (0x00/0xFF/0x55/0xAA mixed in), no idle bit between characters."""
    b = await new_bench(dut)
    for baud in cells():
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            data = random_bytes(nbytes(baud, par, stop2))
            await run_and_check(b, f"{baud} {combo_name(par, stop2)}", data, par, stop2, back_to_back=True)
        dut._log.info("encode_all_combos_back_to_back: %d baud OK", baud)


@cocotb.test()
async def encode_with_idle_gaps(dut):
    """Random idle gaps between characters (0 .. several character times)."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            gap = lambda: random.choice([0, 0, 0.3, 1, 2.5, 7]) * b.bit_ps * char_bits(par, stop2) * random.random()
            data = random_bytes(max(6, nbytes(baud, par, stop2) // 2))
            await run_and_check(b, f"{baud} {combo_name(par, stop2)} gaps", data, par, stop2, gap_ps=gap)


@cocotb.test()
async def line_cfg_latched_at_accept(dut):
    """line_cfg is sampled when a character is accepted: changing it afterwards does not touch that character."""
    b = await new_bench(dut)
    b.set_line(115200, PAR_EVEN, 0)
    seq = [(PAR_EVEN, 0), (PAR_ODD, 1), (PAR_NONE, 1), (PAR_NONE, 0), (PAR_EVEN, 1)]
    data = [random.randrange(256) for _ in seq]
    b.clear()
    for x, (par, stop2) in zip(data, seq):
        dut.line_cfg.value = cfg_word(par, stop2)
        await b.push(x)  # accepted
        dut.line_cfg.value = cfg_word(PAR_ODD, 1) if (par, stop2) != (PAR_ODD, 1) else cfg_word(PAR_NONE, 0)  # scribble
    await b.wait_idle()
    got = b.decode(seq, "latched cfg")
    assert [g[0] for g in got] == data
    b.check_busy_and_done([g[1] for g in got], seq, "latched cfg")


@cocotb.test()
async def zero_baud_inc_holds_then_sends(dut):
    """baud_inc = 0: an accepted character waits (busy high, txd idle); when ticks start it is sent correctly."""
    b = await new_bench(dut)
    b.set_line(115200, PAR_EVEN, 0)
    dut.baud_inc.value = 0
    b.clear()
    byte = random.randrange(256)
    await b.push(byte)
    await Timer(int(30 * b.bit_ps), "ps")
    assert dut.busy.value == 1 and dut.txd.value == 1 and dut.in_ready.value == 0
    assert len(b.edges) == 1, "txd moved without ticks"
    b.set_line(115200, PAR_EVEN, 0)
    await b.wait_idle()
    got = b.decode([(PAR_EVEN, 0)], "after ticks start")
    assert got[0][0] == byte


@cocotb.test()
async def reset_mid_character(dut):
    """Reset in the middle of a character: txd idle at once, busy low, ready; a new character afterwards is sent intact."""
    b = await new_bench(dut)
    for par, stop2 in COMBOS:
        b.set_line(115200, par, stop2)
        await b.push(random.randrange(256))
        await Timer(int((3.3 + random.random()) * b.bit_ps), "ps")
        dut.rst.value = 1
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        assert dut.txd.value == 1 and dut.busy.value == 0 and dut.in_ready.value == 1, "not idle during reset"
        dut.rst.value = 0
        await Timer(int(2 * b.bit_ps), "ps")
        byte = random.randrange(256)
        b.clear()
        await b.push(byte)
        await b.wait_idle()
        got = b.decode([(par, stop2)], f"after reset {combo_name(par, stop2)}")
        assert got[0][0] == byte


def declared_regs(path):
    """Names of every `reg` / `output reg` declared in a Verilog file."""
    text = re.sub(r"//[^\n]*", "", (REPO / path).read_text())
    names = set()
    kw = "output|input|inout|wire|reg|localparam|parameter|integer"
    for m in re.finditer(rf"\breg\b\s*(?:\[[^\]]*\]\s*)?(\w+(?:\s*,\s*(?!(?:{kw})\b)\w+)*)", text):
        names.update(n.strip() for n in m.group(1).split(","))
    return names


@cocotb.test()
async def power_up_without_reset(dut):
    """Every register 0 and no reset pulse (FPGA configuration state): the line is idle high from the start; first byte is fine."""
    tx_regs = declared_regs("rtl/uart_tx.v")
    baud_regs = declared_regs("rtl/baud_gen.v")
    assert {"txd_low", "hold_full", "active", "sr"} <= tx_regs and "acc" in baud_regs, f"register scan broken: {tx_regs}"
    b = TxBench(dut)
    await b.setup(do_reset=False)  # rst stays 0
    for name in sorted(tx_regs):
        getattr(dut.u_tx, name).value = 0
    for name in sorted(baud_regs):
        getattr(dut.u_baud, name).value = 0
    b.set_line(115200, PAR_EVEN, 0)
    await ClockCycles(dut.clk, 3)
    for _ in range(40):
        await FallingEdge(dut.clk)
        assert dut.txd.value == 1 and dut.busy.value == 0 and dut.in_ready.value == 1 and dut.char_done.value == 0
    assert len(b.edges) == 1 and not b.done, "activity after power-up"
    byte = random.randrange(256)
    b.clear()
    await b.push(byte)
    await b.wait_idle()
    got = b.decode([(PAR_EVEN, 0)], "after power-up")
    assert got[0][0] == byte
    b.check_busy_and_done([got[0][1]], [(PAR_EVEN, 0)], "after power-up")
