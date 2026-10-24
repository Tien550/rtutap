"""pytest wrapper: crc16_modbus. Fast set on {Icarus, Verilator} at 100 MHz; `full` = 10k random frames (Verilator).

The CRC has no clock or baud dependence (pure synchronous logic, one byte per clock), so the SPEC's CLK_HZ x baud matrix
adds nothing here: one clock, the 100 MHz default. The sim clock only has to exist.

test_crc16_modbus_mutants (marker `mutation`: `make mutate`, not `make test`) is the mutation check: the RTL is damaged
in a number of ways (wrong polynomial, wrong bit order, wrong init, clear ignored, value not held, ...) and the testbench
must fail on every one of them (tb/common/mutate.py).
"""

from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
CLK_HZ = 100_000_000
RTL = "rtl/crc16_modbus.v"
TOP = "tb/crc16_modbus/crc16_top.v"

# name, text in rtl/crc16_modbus.v (must occur exactly once), replacement
MUTANTS = [
    ("poly_unreflected",         "POLY = 16'hA001;", "POLY = 16'h8005;"),
    ("poly_low_bit_lost",        "POLY = 16'hA001;", "POLY = 16'hA000;"),
    ("poly_high_bit_lost",       "POLY = 16'hA001;", "POLY = 16'h2001;"),
    ("update_msb_first",         "r = r[0] ? (r >> 1) ^ POLY : r >> 1;", "r = r[15] ? (r << 1) ^ POLY : r << 1;"),
    ("seven_shift_steps",        "i < 8", "i < 7"),
    ("init_zero",                "INIT = 16'hFFFF;", "INIT = 16'h0000;"),
    ("init_one_bit_off",         "INIT = 16'hFFFF;", "INIT = 16'h7FFF;"),
    ("data_bits_reversed",       "r = c ^ {8'h00, d};", "r = c ^ {8'h00, d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7]};"),
    ("data_msb_dropped",         "r = c ^ {8'h00, d};", "r = c ^ {8'h00, 1'b0, d[6:0]};"),
    ("data_into_high_byte",      "r = c ^ {8'h00, d};", "r = c ^ {d, 8'h00};"),
    ("clear_ignored_with_valid", "wire [15:0] base = clear ? INIT : crc_r;",
                                 "wire [15:0] base = (clear && !valid) ? INIT : crc_r;"),
    ("clear_not_folded",         "crc_r <= step(base, data);", "crc_r <= step(crc_r, data);"),
    ("clear_ignored_alone",      "crc_r <= base;", "crc_r <= crc_r;"),
    ("not_held_when_valid_low",  "crc_r <= base;", "crc_r <= step(base, data);"),
    ("valid_inverted",           "else if (valid)", "else if (!valid)"),
    ("reset_value_zero",         "crc_r <= INIT;", "crc_r <= 16'h0000;"),
    ("reset_loses_to_valid",     "if (rst)", "if (rst && !valid)"),
    ("ok_low_byte_only",         "(crc_r == 16'h0000)", "(crc_r[7:0] == 8'h00)"),
    ("ok_inverted",              "(crc_r == 16'h0000)", "(crc_r != 16'h0000)"),
    ("output_bytes_swapped",     "assign crc = crc_r;", "assign crc = {crc_r[7:0], crc_r[15:8]};"),
]


def _args(nframes, ntrials, rtl=RTL, extra_env=None):
    return dict(
        toplevel="crc16_top",
        sources=[rtl, TOP],
        cocotb_module="tb_crc16_modbus",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(CLK_HZ)},
        env={"NFRAMES": nframes, "NTRIALS": ntrials, **(extra_env or {})},
    )


def _run(sim, nframes, ntrials, seed, tag):
    run_cocotb(module="crc16_modbus", sim=sim, tag=tag, seed=seed, **_args(nframes, ntrials))


@pytest.mark.parametrize("sim", ["icarus", "verilator"])
def test_crc16_modbus(sim, seed):
    _run(sim, 300, 500, seed, "fast")


@pytest.mark.full
def test_crc16_modbus_volume(seed):
    """SPEC: 10k random frames vs the Python reference, residual = 0 on each."""
    _run("verilator", 10_000, 20_000, seed, "volume")


@pytest.mark.mutation
def test_crc16_modbus_mutants(seed):
    """Every mutant must make at least one cocotb test fail (see common/mutate.py)."""
    def run(overrides, tag):
        return run_bench("crc16_modbus_mut", "icarus", tag, seed=seed, **_args(20, 40, overrides[RTL], mutation_env()))

    check_mutants(module="crc16_modbus", files=[RTL], mutants=[(n, RTL, (o, w)) for n, o, w in MUTANTS], run=run)
