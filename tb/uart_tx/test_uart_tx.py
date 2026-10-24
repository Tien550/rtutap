"""pytest wrapper: uart_tx and the TX->RX loopback.

fast = Verilator x 3 clocks, smoke = Icarus x 3 clocks (reduced), full = whole baud matrix, volume = 10k-byte loopback.
Every cell has its own `tag`, so its own build directory (parallel-safe with pytest-xdist).
"""

from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST, CLK_HZ_LIST, clk_id
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
TX_SOURCES = ["rtl/baud_gen.v", "rtl/uart_tx.v", "tb/uart_tx/uart_tx_top.v"]
LOOP_SOURCES = ["rtl/baud_gen.v", "rtl/uart_tx.v", "rtl/uart_rx.v", "tb/uart_tx/uart_loop_top.v"]
RTL = "rtl/uart_tx.v"

# name, edits in rtl/uart_tx.v (each text must occur exactly once): (old, new) or a list of them.
# The first six are mutants of the original manual check; the last four were added when it was automated.
MUTANTS = [
    ("parity_sense_swapped",    ("(^hold_data) ^ par_odd;", "~((^hold_data) ^ par_odd);")),
    ("second_stop_bit_ignored", ("{3'b000, hold_cfg[2]};", "4'd0;")),
    ("busy_only_while_active",  ("assign busy     = active | hold_full;", "assign busy     = active;")),
    ("gap_before_next_char",    ("if (hold_full) begin                // next character without a gap", "if (1'b0) begin")),
    ("bits_of_15_ticks",        ("tc == 4'd15", "tc == 4'd14")),
    ("line_cfg_not_latched",    [("reg  [2:0] hold_cfg;", "wire [2:0] hold_cfg = line_cfg;"), ("hold_cfg  <= line_cfg;", "")]),
    ("data_not_latched",        [("reg  [7:0] hold_data;", "wire [7:0] hold_data = in_data;"), ("hold_data <= in_data;", "")]),
    ("data_msb_first",          ("par_en ? par_bit : 1'b1, hold_data, 1'b0};",
                                 "par_en ? par_bit : 1'b1, {hold_data[0], hold_data[1], hold_data[2], hold_data[3], hold_data[4], hold_data[5], hold_data[6], hold_data[7]}, 1'b0};")),
    ("char_done_never",         ("char_done <= 1'b1;", "char_done <= 1'b0;")),
    ("in_ready_only_when_idle", ("assign in_ready = ~hold_full;", "assign in_ready = ~busy;")),
]


def _args(toplevel, sources, cocotb_module, clk_hz, mode, only_baud=None, only_combo=None, extra_env=None):
    return dict(
        toplevel=toplevel,
        sources=sources,
        cocotb_module=cocotb_module,
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "MODE": mode, "ONLY_BAUD": only_baud or "", "ONLY_COMBO": "" if only_combo is None else only_combo,
             **(extra_env or {})},
    )


def _run(module, toplevel, sources, cocotb_module, sim, clk_hz, mode, seed, only_baud=None, only_combo=None):
    run_cocotb(
        module=module,
        sim=sim,
        tag=f"{clk_id(clk_hz)}_{mode}" + (f"_{only_baud}" if only_baud else "") + (f"_c{only_combo}" if only_combo is not None else ""),
        seed=seed,
        **_args(toplevel, sources, cocotb_module, clk_hz, mode, only_baud, only_combo),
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


@pytest.mark.mutation
def test_uart_tx_mutants(seed):
    """Every mutant must make at least one cocotb test fail (tb/common/mutate.py): the uart_tx bench (monitor decode, edge
    grid, busy / char_done) and the TX -> RX loopback both run on every mutant. Verilator, 48 MHz, the fast set."""
    def run(overrides, tag):
        failed, ran = [], []
        for module, top, sources, cocotb_module in (
            ("uart_tx_mut", "uart_tx_top", TX_SOURCES, "tb_uart_tx"),
            ("uart_loop_mut", "uart_loop_top", LOOP_SOURCES, "tb_uart_loop"),
        ):
            f, r = run_bench(module, "verilator", tag, seed=seed,
                             **_args(top, [overrides.get(x, x) for x in sources], cocotb_module, 48_000_000, "fast",
                                     extra_env=mutation_env()))
            failed += f
            ran += r
        return failed, ran

    check_mutants(module="uart_tx", files=[RTL], mutants=[(n, RTL, e) for n, e in MUTANTS], run=run)
