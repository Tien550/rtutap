"""pytest wrapper: AG32 platform wrapper (platform/ag32/rtutap_sniff/logic/rtutap_platform_ip.v) with the reference ahb2apb bridge and rtutap_core.
fast = Verilator only (the wrapper adds no logic of its own to cross-check on Icarus). Mutation check: marker `mutation`, see MUTANTS."""

import os
from pathlib import Path

import pytest

from common.cocotb_util import clock_period_ps
from common.mutate import check_mutants, mutation_env, run_bench
from common.simrun import run_cocotb

TB_DIR = Path(__file__).resolve().parent
WRAPPER = "platform/ag32/rtutap_sniff/logic/rtutap_platform_ip.v"
CORE_FILES = ["rtl/baud_gen.v", "rtl/uart_rx.v", "rtl/uart_tx.v", "rtl/crc16_modbus.v", "rtl/timestamp.v", "rtl/frame_detector.v",
              "rtl/auto_de.v", "rtl/tx_path.v", "rtl/event_fifo.v", "rtl/regs.v", "rtl/rtutap_core.v"]
RTL_FILES = [WRAPPER, "platform/ag32/rtutap_sniff/logic/ahb2apb.v"]
SOURCES = CORE_FILES + RTL_FILES + ["tb/platform/platform_top.v"]
CLK_HZ = 100_000_000


def _args(sources=SOURCES, extra_env=None):
    return dict(
        toplevel="platform_top",
        sources=sources,
        cocotb_module="tb_platform",
        tb_dir=TB_DIR,
        parameters={"CLK_PERIOD_PS": clock_period_ps(CLK_HZ)},
        env={"CLK_HZ": CLK_HZ, **(extra_env or {})},
        # the unmodified vendor bridge (ahb2apb.v) has two lint warnings (width of a constant, incomplete case); the core files are lint-clean (make lint)
        build_args=["-Wno-WIDTHEXPAND", "-Wno-CASEINCOMPLETE"],
    )


def test_platform(seed):
    run_cocotb(module="platform", sim="verilator", tag="fast", seed=seed, **_args())


def test_firmware_formatter():
    """The firmware's event -> text formatter (platform/ag32/rtutap_sniff/src/rtutap_fmt.c) built for the PC (gcc, ASan/UBSan) against golden lines."""
    import runpy
    mod = runpy.run_path(str(TB_DIR.parents[1] / "platform/ag32/rtutap_sniff/test/test_fmt.py"), run_name="test_fmt")
    mod["main"]()


def _m(name, old, new):
    return (name, WRAPPER, (old, new))


DECL = "wire        core_ready;"
MUTANTS = [
    _m("we_in_access_phase", ".we(apb_psel && !apb_penable &&  apb_pwrite)", ".we(apb_psel && apb_pwrite)"),
    _m("re_in_access_phase", ".re(apb_psel && !apb_penable && !apb_pwrite)", ".re(apb_psel && !apb_pwrite)"),
    _m("we_ignores_pwrite", ".we(apb_psel && !apb_penable &&  apb_pwrite)", ".we(apb_psel && !apb_penable)"),
    _m("addr_shifted", ".addr(apb_paddr[5:2])", ".addr(apb_paddr[6:3])"),
    _m("addr_byte_bits", ".addr(apb_paddr[5:2])", ".addr(apb_paddr[3:0])"),
    _m("wdata_zero", ".wdata(apb_pwdata)", ".wdata(32'd0)"),
    _m("pready_stuck_high", "assign apb_pready  = core_ready;", "assign apb_pready  = 1'b1;"),
    _m("prdata_zero", "assign apb_prdata  = core_rdata;", "assign apb_prdata  = 32'd0;"),
    _m("irq_swapped", "assign local_int   = {2'b00, core_irq};", "assign local_int   = {2'b00, core_irq[0], core_irq[1]};"),
    _m("irq_on_upper_lines", "assign local_int   = {2'b00, core_irq};", "assign local_int   = {core_irq, core_irq};"),
    _m("irq_not_connected", "assign local_int   = {2'b00, core_irq};", "assign local_int   = 4'b0000;"),
    _m("slave_hready_low", "assign slave_ahb_hready = 1'b1;", "assign slave_ahb_hready = 1'b0;"),
    _m("bridge_reset_polarity", ".reset        (!resetn                )", ".reset        (resetn                 )"),
    _m("core_reset_never_asserted", "if (!resetn) rst_sync <= 2'b11;", "if (!resetn) rst_sync <= 2'b00;"),
    _m("core_reset_inverted", "wire rst = rst_sync[1];", "wire rst = ~rst_sync[1];"),
    _m("clk_hz_wrong", ".CLK_HZ(32'd100_000_000)", ".CLK_HZ(32'd50_000_000)"),
    _m("rxd_tied_high", ".rs485_rxd(rs485_rxd), .rs485_txd", ".rs485_rxd(1'b1), .rs485_txd"),
    _m("pslverr_stuck", "assign apb_pslverr = 1'b0;", "assign apb_pslverr = 1'b1;"),
    # a gate between core and pin (CLAUDE.md: never put logic between tx_path.de and the pin) and an inverted TXD
    (  "de_through_logic", WRAPPER,
       [(".rs485_de(rs485_de),", ".rs485_de(rs485_de_x),"), (DECL, DECL + "\nwire rs485_de_x;\nassign rs485_de = rs485_de_x | apb_psel;")]),
    (  "txd_inverted", WRAPPER,
       [(".rs485_txd(rs485_txd),", ".rs485_txd(rs485_txd_n),"), (DECL, DECL + "\nwire rs485_txd_n;\nassign rs485_txd = ~rs485_txd_n;")]),
]


@pytest.mark.mutation
def test_platform_mutants(seed):
    """Every mutant of the wrapper must make a cocotb test fail (tb/common/mutate.py)."""
    def run(overrides, tag):
        sources = [overrides.get(f, f) for f in SOURCES]
        return run_bench("platform_mut", "verilator", tag, seed=seed, **_args(sources=sources, extra_env=mutation_env()))

    mutants = MUTANTS
    only = os.environ.get("RTUTAP_ONLY_MUTANTS")
    if only:
        mutants = [m for m in MUTANTS if m[0] in only.split(",")]
        assert mutants, f"no mutant named {only}"
    check_mutants(module="platform", files=RTL_FILES, mutants=mutants, run=run, workers=6)
