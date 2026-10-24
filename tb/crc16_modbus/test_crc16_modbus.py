"""pytest wrapper: crc16_modbus. Fast set on {Icarus, Verilator} at 100 MHz; `full` = 10k random frames (Verilator).

The CRC has no clock or baud dependence (pure synchronous logic, one byte per clock), so the SPEC's CLK_HZ x baud matrix
adds nothing here: one clock, the 100 MHz default. The sim clock only has to exist.

test_crc16_modbus_mutants (marker `mutation`: `make mutate`, not `make test`) is the mutation check: the RTL is damaged in a number of ways (wrong polynomial, wrong
bit order, wrong init, clear ignored, value not held, ...) and the testbench must fail on every one of them.
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.simrun import CACHE, REPO, run_cocotb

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


def _run(sim, nframes, ntrials, seed, tag, *, module="crc16_modbus", rtl=RTL):
    run_cocotb(
        module=module,
        toplevel="crc16_top",
        sources=[rtl, TOP],
        cocotb_module="tb_crc16_modbus",
        tb_dir=TB_DIR,
        sim=sim,
        parameters={"CLK_PERIOD_PS": clock_period_ps(CLK_HZ)},
        env={"NFRAMES": nframes, "NTRIALS": ntrials},
        tag=tag,
        seed=seed,
    )


@pytest.mark.parametrize("sim", ["icarus", "verilator"])
def test_crc16_modbus(sim, seed):
    _run(sim, 300, 500, seed, "fast")


@pytest.mark.full
def test_crc16_modbus_volume(seed):
    """SPEC: 10k random frames vs the Python reference, residual = 0 on each."""
    _run("verilator", 10_000, 20_000, seed, "volume")


def _failed_tests(build_dir):
    root = ET.parse(build_dir / "results.xml").getroot()
    return [tc.get("name") for tc in root.iter("testcase") if tc.find("failure") is not None or tc.find("error") is not None]


@pytest.mark.mutation
def test_crc16_modbus_mutants(seed):
    """Every mutant must make at least one cocotb test fail (a build error or a harness error does not count)."""
    src = (REPO / RTL).read_text()
    names = [m[0] for m in MUTANTS]
    assert len(set(names)) == len(names)
    work = CACHE / "mutants" / "crc16_modbus"
    work.mkdir(parents=True, exist_ok=True)

    # baseline through the very same path: the unmodified RTL must pass, or "caught" would mean nothing
    base = work / "baseline"
    base.mkdir(exist_ok=True)
    (base / "crc16_modbus.v").write_text(src)
    _run("icarus", 20, 40, seed, "baseline", module="crc16_modbus_mut", rtl=str(base / "crc16_modbus.v"))

    caught, escaped, report = [], [], []
    for name, old, new in MUTANTS:
        assert src.count(old) == 1, f"mutant {name}: pattern {old!r} occurs {src.count(old)}x in {RTL}"
        d = work / name
        d.mkdir(exist_ok=True)
        (d / "crc16_modbus.v").write_text(src.replace(old, new))
        try:
            _run("icarus", 20, 40, seed, name, module="crc16_modbus_mut", rtl=str(d / "crc16_modbus.v"))
        except (AssertionError, SystemExit):             # the cocotb runner exits when a test fails
            # a caught mutant leaves a results.xml with failing test cases; a build error / crash does not (it raises)
            by = _failed_tests(CACHE / "sim" / "crc16_modbus_mut" / f"icarus_{name}")
            assert by, f"mutant {name}: the run failed but no cocotb test failed (harness problem)"
            caught.append(name)
            report.append(f"caught   {name:28s} by {', '.join(by)}")
        else:
            escaped.append(name)
            report.append(f"ESCAPED  {name}")
    summary = f"mutation: {len(caught)}/{len(MUTANTS)} caught" + (f", ESCAPED: {', '.join(escaped)}" if escaped else "")
    out = CACHE / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / "crc16_modbus_mutation.txt").write_text(summary + "\n" + "\n".join(report) + "\n")
    print("\n" + summary + "\n" + "\n".join(report))
    assert not escaped, summary
