"""pytest wrapper: baud_gen. Fast set on {Icarus, Verilator} x 3 clocks; `full` = 16x longer measurement (Verilator)."""

from pathlib import Path

import pytest

from common.baud import baud_inc, ideal_tick_clocks
from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST, CLK_HZ_LIST, clk_id
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
ACC_W = 32
RTL = "rtl/baud_gen.v"

# name, text in rtl/baud_gen.v (must occur exactly once), replacement
MUTANTS = [
    ("acc_loses_remainder",    "acc    <= sum[ACC_W-1:0];", "acc    <= sum[ACC_W] ? {ACC_W{1'b0}} : sum[ACC_W-1:0];"),
    ("tick_on_wrong_bit",      "tick16 <= sum[ACC_W];", "tick16 <= sum[ACC_W-1];"),
    ("zero_increment_ticks",   "tick16 <= sum[ACC_W];", "tick16 <= sum[ACC_W] | (baud_inc == {ACC_W{1'b0}});"),
    ("reset_keeps_phase",      "acc    <= {ACC_W{1'b0}};", "acc    <= acc;"),
    ("reset_leaves_tick",      "tick16 <= 1'b0;", "tick16 <= tick16;"),
]


def _args(clk_hz, nticks, rtl=RTL, extra_env=None):
    return dict(
        toplevel="baud_gen_top",
        sources=[rtl, "tb/baud_gen/baud_gen_top.v"],
        cocotb_module="tb_baud_gen",
        tb_dir=TB_DIR,
        parameters={"ACC_W": ACC_W, "CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "NTICKS": nticks, "ACC_W": ACC_W, **(extra_env or {})},
    )


def _run(sim, clk_hz, nticks, seed, tag):
    run_cocotb(module="baud_gen", sim=sim, tag=tag, seed=seed, **_args(clk_hz, nticks))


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


@pytest.mark.mutation
def test_baud_gen_mutants(seed):
    """Every mutant must make at least one cocotb test fail (tb/common/mutate.py). Icarus, 48 MHz, fast measurement."""
    def run(overrides, tag):
        return run_bench("baud_gen_mut", "icarus", tag, seed=seed, **_args(48_000_000, 256, overrides[RTL], mutation_env()))

    check_mutants(module="baud_gen", files=[RTL], mutants=[(n, RTL, (o, w)) for n, o, w in MUTANTS], run=run)
