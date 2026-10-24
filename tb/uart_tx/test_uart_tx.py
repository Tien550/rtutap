"""pytest wrapper: uart_tx and the TX->RX loopback.

fast = Verilator x 3 clocks, smoke = Icarus x 3 clocks (reduced), full = whole baud matrix, volume = 10k-byte loopback.
Every cell has its own `tag`, so its own build directory (parallel-safe with pytest-xdist).
"""

from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST, CLK_HZ_LIST, clk_id
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
TX_SOURCES = ["rtl/baud_gen.v", "rtl/uart_tx.v", "tb/uart_tx/uart_tx_top.v"]
LOOP_SOURCES = ["rtl/baud_gen.v", "rtl/uart_tx.v", "rtl/uart_rx.v", "tb/uart_tx/uart_loop_top.v"]


def _run(module, toplevel, sources, cocotb_module, sim, clk_hz, mode, seed, only_baud=None, only_combo=None):
    run_cocotb(
        module=module,
        toplevel=toplevel,
        sources=sources,
        cocotb_module=cocotb_module,
        tb_dir=TB_DIR,
        sim=sim,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "MODE": mode, "ONLY_BAUD": only_baud or "", "ONLY_COMBO": "" if only_combo is None else only_combo},
        tag=f"{clk_id(clk_hz)}_{mode}" + (f"_{only_baud}" if only_baud else "") + (f"_c{only_combo}" if only_combo is not None else ""),
        seed=seed,
    )


def _tx(sim, clk_hz, mode, seed, **cell):
    _run("uart_tx", "uart_tx_top", TX_SOURCES, "tb_uart_tx", sim, clk_hz, mode, seed, **cell)


def _loop(sim, clk_hz, mode, seed, **cell):
    _run("uart_loop", "uart_loop_top", LOOP_SOURCES, "tb_uart_loop", sim, clk_hz, mode, seed, **cell)


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_tx(clk_hz, seed):
    _tx("verilator", clk_hz, "fast", seed)


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_tx_icarus_smoke(clk_hz, seed):
    _tx("icarus", clk_hz, "smoke", seed)


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_loop(clk_hz, seed):
    _loop("verilator", clk_hz, "fast", seed)


@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_loop_icarus_smoke(clk_hz, seed):
    _loop("icarus", clk_hz, "smoke", seed)


@pytest.mark.full
@pytest.mark.parametrize("baud", BAUD_LIST)
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_tx_matrix(clk_hz, baud, seed):
    _tx("verilator", clk_hz, "full", seed, only_baud=baud)


@pytest.mark.full
@pytest.mark.parametrize("baud", BAUD_LIST)
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_loop_matrix(clk_hz, baud, seed):
    _loop("verilator", clk_hz, "full", seed, only_baud=baud)


@pytest.mark.full
@pytest.mark.parametrize("combo", range(6))
@pytest.mark.parametrize("clk_hz", CLK_HZ_LIST, ids=clk_id)
def test_uart_loop_volume(clk_hz, combo, seed):
    """10k random bytes at 115200 baud for one parity/stop combo through uart_tx -> uart_rx (SPEC section 5)."""
    _loop("verilator", clk_hz, "volume", seed, only_combo=combo)
