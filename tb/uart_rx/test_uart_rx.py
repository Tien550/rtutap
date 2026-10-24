"""pytest wrapper: uart_rx. fast = Verilator x 3 clocks, smoke = Icarus x 3 clocks (reduced), full = whole baud matrix (Verilator)."""

from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST, CLK_HZ_LIST, clk_id
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
SOURCES = ["rtl/baud_gen.v", "rtl/uart_rx.v", "tb/uart_rx/uart_rx_top.v"]


def _run(sim, clk_hz, mode, seed, cocotb_module="tb_uart_rx", only_baud=None, only_combo=None):
    run_cocotb(
        module="uart_rx",
        toplevel="uart_rx_top",
        sources=SOURCES,
        cocotb_module=cocotb_module,
        tb_dir=TB_DIR,
        sim=sim,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "MODE": mode, "ONLY_BAUD": only_baud or "", "ONLY_COMBO": "" if only_combo is None else only_combo},
        tag=f"{clk_id(clk_hz)}_{mode}" + (f"_{only_baud}" if only_baud else "") + (f"_c{only_combo}" if only_combo is not None else ""),
        seed=seed,
    )


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_rx(clk_hz, seed):
    _run("verilator", clk_hz, "fast", seed)


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_rx_icarus_smoke(clk_hz, seed):
    """Icarus is ~15x slower than Verilator: cross-simulator check on a reduced set (115200 baud only)."""
    _run("icarus", clk_hz, "smoke", seed)


@pytest.mark.full
@pytest.mark.parametrize("baud", BAUD_LIST)
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_rx_matrix(clk_hz, baud, seed):
    """One matrix cell per (clock, baud), so the cells run in parallel."""
    _run("verilator", clk_hz, "full", seed, only_baud=baud)


@pytest.mark.full
@pytest.mark.parametrize("combo", range(6))
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_rx_volume(clk_hz, combo, seed):
    """10k random bytes at 115200 baud for one parity/stop combo (index into ALL_COMBOS; SPEC section 5), Verilator."""
    _run("verilator", clk_hz, "volume", seed, cocotb_module="tb_uart_rx_volume", only_combo=combo)
