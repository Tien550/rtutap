"""pytest wrapper: selftest_tick x {Icarus, Verilator} x {12, 48, 100 MHz}."""

from pathlib import Path

import pytest

from common.matrix import CLK_HZ_LIST, clk_id
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent


@pytest.mark.parametrize("sim", ["icarus", "verilator"])
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_selftest_tick(sim, clk_hz, seed):
    run_cocotb(
        module="selftest",
        toplevel="selftest_tick",
        sources=["tb/selftest/selftest_tick.v"],
        cocotb_module="tb_selftest",
        tb_dir=TB_DIR,
        sim=sim,
        parameters={"CLK_HZ": clk_hz},
        env={"CLK_HZ": clk_hz},
        tag=clk_id(clk_hz),
        seed=seed,
    )
