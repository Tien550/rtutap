"""pytest wrapper: baud_gen. Fast set on {Icarus, Verilator} x 3 clocks; `full` = 16x longer measurement (Verilator)."""

from pathlib import Path

import pytest

from common.baud import baud_inc, ideal_tick_clocks
from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST, CLK_HZ_LIST, clk_id
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
ACC_W = 32


def _run(sim, clk_hz, nticks, seed, tag):
    run_cocotb(
        module="baud_gen",
        toplevel="baud_gen_top",
        sources=["rtl/baud_gen.v", "tb/baud_gen/baud_gen_top.v"],
        cocotb_module="tb_baud_gen",
        tb_dir=TB_DIR,
        sim=sim,
        parameters={"ACC_W": ACC_W, "CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "NTICKS": nticks, "ACC_W": ACC_W},
        tag=tag,
        seed=seed,
    )


@pytest.mark.parametrize("sim", ["icarus", "verilator"])
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_baud_gen(sim, clk_hz, seed):
    _run(sim, clk_hz, 256, seed, clk_id(clk_hz))


@pytest.mark.full
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_baud_gen_long(clk_hz, seed):
    _run("verilator", clk_hz, 4096, seed, f"{clk_id(clk_hz)}_long")


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
@pytest.mark.parametrize("baud", BAUD_LIST)
def test_baud_inc_quantisation(clk_hz, baud):
    """The 32-bit increment itself is far inside the 0.5 % budget (worst case: lowest baud, highest clock)."""
    inc = baud_inc(clk_hz, baud, ACC_W)
    actual_clocks = (1 << ACC_W) / inc
    err = actual_clocks / ideal_tick_clocks(clk_hz, baud) - 1
    assert abs(err) < 1e-5, f"quantisation error {err:.2e}"
