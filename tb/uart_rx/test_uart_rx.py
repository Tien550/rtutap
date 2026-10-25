"""pytest wrapper: uart_rx. fast = Verilator x 3 clocks, smoke = Icarus x 3 clocks (reduced), full = whole baud matrix (Verilator)."""

from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST, CLK_HZ_LIST, clk_id
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
SOURCES = ["rtl/baud_gen.v", "rtl/uart_rx.v", "tb/uart_rx/uart_rx_top.v"]
RTL = "rtl/uart_rx.v"

# name, text in rtl/uart_rx.v (must occur exactly once), replacement.
# The first eight are the mutants of the original manual check; the last two were added when it was automated.
MUTANTS = [
    ("single_sample_vote",           "(s7 & s8) | (s7 & rx_s2) | (s8 & rx_s2);", "s8;"),
    ("synchronizer_reset_to_1",
     "        rx_s1 <= rxd;\n        rx_s2 <= rx_s1;\n        rx_q  <= rx_s2;\n",
     "        if (rst) begin rx_s1 <= 1'b1; rx_s2 <= 1'b1; rx_q <= 1'b1; end\n"
     "        else begin rx_s1 <= rxd; rx_s2 <= rx_s1; rx_q <= rx_s2; end\n"),
    ("start_edge_inside_character",
     "start_edge <= 1'b0;\n            valid      <= 1'b0;",
     "start_edge <= recv & falling;\n            valid      <= 1'b0;"),
    ("level_triggered_start",        "rx_q & ~rx_s2;", "~rx_s2;"),
    ("parity_sense_swapped",         "par_odd ? ~(^sh) : (^sh);", "par_odd ? (^sh) : ~(^sh);"),
    ("second_stop_bit_unchecked",    "frm | ~vote;", "frm | (~vote & ~(stop2 & (bc == last_bc)));"),
    ("false_start_accepted",         "if (vote) recv <= 1'b0;", "if (vote) recv <= 1'b1;"),
    ("parity_err_set_on_break",      "(pbit != exp_par) & ~brk_n;", "(pbit != exp_par);"),
    ("data_msb_first",               "sh <= {vote, sh[7:1]};", "sh <= {sh[6:0], vote};"),
    ("framing_err_never_reported",   "framing_err <= frm_n;", "framing_err <= 1'b0;"),
    ("rxd_s_one_clock_late",         "assign rxd_s = rx_s2;", "assign rxd_s = rx_s1;"),
    ("rxd_s_three_clocks_late",      "assign rxd_s = rx_s2;", "assign rxd_s = rx_q;"),
    ("rxd_s_inverted",               "assign rxd_s = rx_s2;", "assign rxd_s = ~rx_s2;"),
]


def _args(clk_hz, mode, cocotb_module="tb_uart_rx", only_baud=None, only_combo=None, sources=SOURCES, extra_env=None):
    return dict(
        toplevel="uart_rx_top",
        sources=sources,
        cocotb_module=cocotb_module,
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(clk_hz)},
        env={"CLK_HZ": clk_hz, "MODE": mode, "ONLY_BAUD": only_baud or "", "ONLY_COMBO": "" if only_combo is None else only_combo,
             **(extra_env or {})},
    )


def _run(sim, clk_hz, mode, seed, cocotb_module="tb_uart_rx", only_baud=None, only_combo=None):
    run_cocotb(
        module="uart_rx",
        sim=sim,
        tag=f"{clk_id(clk_hz)}_{mode}" + (f"_{only_baud}" if only_baud else "") + (f"_c{only_combo}" if only_combo is not None else ""),
        seed=seed,
        **_args(clk_hz, mode, cocotb_module, only_baud, only_combo),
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


@pytest.mark.mutation
def test_uart_rx_mutants(seed):
    """Every mutant must make at least one cocotb test fail (tb/common/mutate.py). Verilator, 48 MHz, the fast set."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("uart_rx_mut", "verilator", tag, seed=seed, **_args(48_000_000, "fast", sources=sources, extra_env=mutation_env()))

    check_mutants(module="uart_rx", files=[RTL], mutants=[(n, RTL, (o, w)) for n, o, w in MUTANTS], run=run)
