"""cocotb tests for uart_rx (SPEC section 5). MODE=fast runs the cheap cells, MODE=full the whole 3 x 5 matrix."""

import random
import re
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer

from rxlib import (
    CLK_HZ, COMBOS, MODE, ONLY_BAUD, SMOKE, PAR_EVEN, PAR_NONE, PAR_ODD, PERIOD_PS, Bench, cfg_word, char_bits, char_levels,
    combo_name, cells, nbytes, random_bytes, report_dir, single_bauds,
)

# single-baud tests: the interesting ratios are the extremes, the matrix cells above cover the rest
TEST_BAUDS = single_bauds()


async def new_bench(dut):
    b = Bench(dut)
    await b.setup()
    await ClockCycles(dut.clk, 4)  # reset synchroniser flush
    return b


async def send_and_check(b, what, data, par, stop2, bit_ps, gap):
    b.clear()
    chars = [char_levels(x, par, stop2) for x in data]
    await b.play(b.stream(chars, bit_ps, gap))
    b.expect(what, [(x, 0, 0, 0) for x in data])
    b.check_start_latency(what)
    b.check_clean(what)


@cocotb.test()
async def random_bytes_all_combos(dut):
    """Random bytes (0x00/0xFF/0x55/0xAA mixed in), random idle gaps incl. 0, every parity/stop combo, every cell."""
    b = await new_bench(dut)
    for baud in cells():
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            n = nbytes(baud, par, stop2)
            gap = lambda: random.choice([0, 0, 1, 2, 3])
            await send_and_check(b, f"{baud} {combo_name(par, stop2)}", random_bytes(n), par, stop2, b.bit_ps, gap)
        dut._log.info("random_bytes_all_combos: %d baud OK (%d bytes x 6 combos)", baud, n)


@cocotb.test()
async def back_to_back(dut):
    """Zero idle between characters; start_edge exactly once per character (never on edges inside a character)."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            data = [0x55, 0x00, 0xAA, 0xFF, 0x01, 0x80] * (1 if SMOKE else 3) + ([] if SMOKE else random_bytes(10))
            await send_and_check(b, f"{baud} {combo_name(par, stop2)}", data, par, stop2, b.bit_ps, 0)


@cocotb.test()
async def remote_offset_2p5_percent(dut):
    """+-2.5 % remote baud offset, back-to-back characters: zero errors."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            for off in (-0.025, 0.025):
                data = random_bytes(max(6, nbytes(baud, par, stop2) // 2))
                await send_and_check(b, f"{baud} {combo_name(par, stop2)} offset {off:+.1%}", data, par, stop2,
                                     b.bit_ps * (1 + off), 0)


@cocotb.test()
async def remote_offset_sweep_report(dut):
    """Sweep the remote baud offset in 0.5 % steps and REPORT the first failing offset per direction (no assert beyond 0 %)."""
    if SMOKE:
        return  # too slow in Icarus; the Verilator runs report it
    b = await new_bench(dut)
    lines = [f"uart_rx remote baud offset limit, CLK_HZ={CLK_HZ}, back-to-back traffic, first failing offset per direction"]
    for baud in TEST_BAUDS[:1] if MODE == "fast" else TEST_BAUDS:
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            res = {}
            for sign in (1, -1):
                fail = None
                for step in range(0, 21):
                    off = sign * step * 0.005
                    data = random_bytes(8)
                    await b.play([], tail_bits=2 * char_bits(par, stop2) + 2)  # let a receiver desynchronised by the last point recover
                    b.clear()
                    await b.play(b.stream([char_levels(x, par, stop2) for x in data], b.bit_ps * (1 + off), 0))
                    ok = [r[:4] for r in b.rx] == [(x, 0, 0, 0) for x in data]
                    if step == 0:
                        assert ok, (f"{baud} {combo_name(par, stop2)}: fails at 0 % offset: got {[r[:4] for r in b.rx]}, "
                                    f"expected {[(x, 0, 0, 0) for x in data]}")
                    if not ok:
                        fail = off
                        break
                res[sign] = fail
            fmt = lambda v: "none up to +-10 %" if v is None else f"{v:+.1%}"
            lines.append(f"  {baud:6d} baud {combo_name(par, stop2)}: first failure  fast remote {fmt(res[-1])}   slow remote {fmt(res[1])}")
    text = "\n".join(lines)
    dut._log.info("\n%s", text)
    (report_dir() / f"uart_rx_offset_{CLK_HZ // 1_000_000}MHz_{MODE}{'_' + str(ONLY_BAUD) if ONLY_BAUD else ''}.txt").write_text(text + "\n")


@cocotb.test()
async def glitch_on_idle_rejected(dut):
    """A low glitch < 1/2 bit on an idle line produces no byte, and the next real byte is received."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in ((PAR_EVEN, 0), (PAR_NONE, 1)):
            b.set_line(baud, par, stop2)
            for frac in (0.15, 0.4) if SMOKE else (0.05, 0.15, 0.25, 0.4):
                for _ in range(1 if SMOKE else 4):
                    width = max(3 * PERIOD_PS, frac * b.bit_ps)
                    byte = random.randrange(256)
                    b.clear()
                    segs = [(3 * b.bit_ps, 1, ""), (width, 0, "S"), (b.bit_ps, 1, "")]
                    segs += b.stream([char_levels(byte, par, stop2)], b.bit_ps, 0)
                    await b.play(segs)
                    what = f"{baud} {combo_name(par, stop2)} glitch {frac} bit"
                    b.expect(what, [(byte, 0, 0, 0)])
                    b.check_start_latency(what, expect_count=2)  # the glitch fires start_edge (unqualified), then no valid
                    b.check_clean(what)


@cocotb.test()
async def spike_on_sample_points(dut):
    """A spike shorter than 1/16 bit swept across the centre of every bit (start, data, parity, stop): majority vote wins."""
    b = await new_bench(dut)
    p = CLK_HZ / (16 * 115200)
    for baud in TEST_BAUDS:
        for par, stop2 in COMBOS if MODE == "full" else ((PAR_EVEN, 1),) if SMOKE else ((PAR_EVEN, 1), (PAR_NONE, 0)):
            b.set_line(baud, par, stop2)
            tick_ps = b.bit_ps / 16
            width = max(2, int(CLK_HZ / (16 * baud)) - 1) * PERIOD_PS  # < one tick, so it can hit at most one sample
            assert width < tick_ps
            nb = char_bits(par, stop2)
            for k in range(nb):
                for j in range(-12, 13, 4 if SMOKE else 1):
                    byte = random.randrange(1, 256)
                    base = b.stream([char_levels(byte, par, stop2)], b.bit_ps, 2, jitter=False)
                    t = (2 + k + 0.5) * b.bit_ps + j * tick_ps / 4 - width / 2
                    b.clear()
                    await b.play(b.spike(base, b.bit_ps, t, width))
                    what = f"{baud} {combo_name(par, stop2)} spike bit {k} offset {j / 4:+.2f} tick"
                    b.expect(what, [(byte, 0, 0, 0)])
                    if k < nb - 1 or j <= 0:  # after the last vote the receiver is idle again: a low spike there is a (rejected) start
                        assert len(b.start_t) == 1, f"{what}: {len(b.start_t)} start_edge pulses inside one character"
                    b.check_clean(what)


@cocotb.test()
async def framing_error_stop_low(dut):
    """Stop bit low -> framing_err (data still delivered); the next byte after the line returns to idle is fine."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            for stop_low in ([0], [0, 1], [1]) if stop2 else ([0],):
                for _ in range(1 if SMOKE else 3):
                    bad, good = random.randrange(1, 256), random.randrange(256)
                    b.clear()
                    segs = b.stream([char_levels(bad, par, stop2, stop_low=stop_low)], b.bit_ps, 1)
                    segs += b.stream([char_levels(good, par, stop2)], b.bit_ps, 3)
                    await b.play(segs)
                    b.expect(f"{baud} {combo_name(par, stop2)} stop_low={stop_low}", [(bad, 0, 1, 0), (good, 0, 0, 0)])
                    b.check_clean("framing")


@cocotb.test()
async def parity_error(dut):
    """Wrong parity bit -> parity_err only; correct parity -> no error."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in [c for c in COMBOS if c[0] != PAR_NONE]:
            b.set_line(baud, par, stop2)
            for _ in range(2 if SMOKE else 4):
                d = [random.randrange(256) for _ in range(3)]
                b.clear()
                chars = [char_levels(d[0], par, stop2, bad_parity=True), char_levels(d[1], par, stop2),
                         char_levels(d[2], par, stop2, bad_parity=True)]
                await b.play(b.stream(chars, b.bit_ps, 1))
                b.expect(f"{baud} {combo_name(par, stop2)}", [(d[0], 1, 0, 0), (d[1], 0, 0, 0), (d[2], 1, 0, 0)])


@cocotb.test()
async def break_condition(dut):
    """Line low for >= one character: exactly one char (data 0, framing_err, brk, no parity_err), no ghost chars, then recovery."""
    b = await new_bench(dut)
    for baud in TEST_BAUDS:
        for par, stop2 in COMBOS:
            b.set_line(baud, par, stop2)
            nb = char_bits(par, stop2)
            for mult in (1.0, 3.0) if SMOKE else (1.0, 1.3, 3.0, 8.0):
                good = random.randrange(256)
                b.clear()
                segs = [(2 * b.bit_ps, 1, ""), (nb * mult * b.bit_ps, 0, "S"), (3 * b.bit_ps, 1, "")]
                segs += b.stream([char_levels(good, par, stop2)], b.bit_ps, 0)
                await b.play(segs)
                b.expect(f"{baud} {combo_name(par, stop2)} break x{mult}", [(0, 0, 1, 1), (good, 0, 0, 0)])
                b.check_clean("break")


@cocotb.test()
async def line_cfg_latched_per_character(dut):
    """Changing line_cfg during a character does not affect that character."""
    b = await new_bench(dut)
    b.set_line(115200, PAR_EVEN, 1)
    other = cfg_word(PAR_NONE, 0)

    async def meddle():
        await Timer(int(5.5 * b.bit_ps), "ps")
        dut.line_cfg.value = other
        await Timer(int(8.5 * b.bit_ps), "ps")
        dut.line_cfg.value = cfg_word(PAR_EVEN, 1)

    data = [random.randrange(256) for _ in range(2)]
    b.clear()
    cocotb.start_soon(meddle())
    await b.play(b.stream([char_levels(x, PAR_EVEN, 1) for x in data], b.bit_ps, 2))
    b.expect("line_cfg change mid-character", [(x, 0, 0, 0) for x in data])


@cocotb.test()
async def rxd_low_through_reset(dut):
    """rxd held low during and after reset, then released high: no ghost byte, no start_edge; the next real byte is received."""
    for par, stop2 in ((PAR_NONE, 0), (PAR_ODD, 1)):
        b = Bench(dut)
        await b.setup(rxd=0, reset_cycles=5)
        b.set_line(115200, par, stop2)
        await Timer(int(60 * b.bit_ps), "ps")  # six characters' worth of low line
        assert not b.rx and not b.start_t, f"ghost activity with rxd low after reset: {b.rx[:2]}, {len(b.start_t)} start_edge"
        byte = random.randrange(1, 256)
        b.clear()
        await b.play([(2 * b.bit_ps, 1, "")] + b.stream([char_levels(byte, par, stop2)], b.bit_ps, 0))
        b.expect("first byte after low-through-reset", [(byte, 0, 0, 0)])
        b.check_start_latency("after reset", expect_count=1)
        b.check_clean("reset")
        # reset again in the middle of a low period
        dut.rxd.value = 0
        dut.rst.value = 1
        await ClockCycles(dut.clk, 3)
        dut.rst.value = 0
        n = len(b.rx)
        await Timer(int(25 * b.bit_ps), "ps")
        assert len(b.rx) == n, "ghost byte after a second reset with rxd low"
        dut.rxd.value = 1
        await Timer(int(2 * b.bit_ps), "ps")
        byte = random.randrange(1, 256)
        b.clear()
        await b.play(b.stream([char_levels(byte, par, stop2)], b.bit_ps, 0))
        b.expect("byte after second reset", [(byte, 0, 0, 0)])


@cocotb.test()
async def rxd_s_is_rxd_delayed_two_clocks(dut):
    """rxd_s is exactly rxd after two clock edges (the synchronizer output), also while rst is high and for 1-clock pulses."""
    b = await new_bench(dut)
    b.set_line(115200, PAR_NONE, 0)
    prev = int(dut.rxd.value)           # rxd as read at the previous falling edge = the value the last rising edge sampled
    for n in range(3000):
        await FallingEdge(dut.clk)      # settled; rxd changes only here, so it is stable at every rising edge
        # rxd written at falling edge n-2 was sampled by rising edge n-1 (rx_s1) and moved on by rising edge n (rx_s2)
        if n >= 4:
            assert int(dut.rxd_s.value) == prev, f"clock {n}: rxd_s={int(dut.rxd_s.value)}, rxd two edges ago={prev}"
        prev = int(dut.rxd.value)
        dut.rxd.value = random.choice((0, 1)) if n % 7 else 1 - int(dut.rxd.value)   # includes isolated 1-clock pulses
        dut.rst.value = 1 if 1500 <= n < 1520 else 0
    dut.rxd.value = 1
    dut.rst.value = 0


REPO = Path(__file__).resolve().parents[2]


def declared_regs(path):
    """Names of every `reg` / `output reg` declared in a Verilog file."""
    text = re.sub(r"//[^\n]*", "", (REPO / path).read_text())
    names = set()
    kw = "output|input|inout|wire|reg|localparam|parameter|integer"
    for m in re.finditer(rf"\breg\b\s*(?:\[[^\]]*\]\s*)?(\w+(?:\s*,\s*(?!(?:{kw})\b)\w+)*)", text):
        names.update(n.strip() for n in m.group(1).split(","))
    return names


@cocotb.test()
async def power_up_without_reset(dut):
    """FPGA configuration state: every register 0, NO reset pulse, rxd idle high -> no start_edge, no valid; the next byte is fine."""
    rx_regs = declared_regs("rtl/uart_rx.v")
    baud_regs = declared_regs("rtl/baud_gen.v")
    assert {"recv", "rx_s1", "tc", "data"} <= rx_regs and "acc" in baud_regs, f"register scan broken: {rx_regs} {baud_regs}"
    b = Bench(dut)
    await b.setup(do_reset=False)  # rst stays 0 from time 0 on
    for name in sorted(rx_regs):
        getattr(dut.u_rx, name).value = 0
    for name in sorted(baud_regs):
        getattr(dut.u_baud, name).value = 0
    b.set_line(115200, PAR_EVEN, 0)
    await ClockCycles(dut.clk, 60)
    assert not b.rx and not b.start_t, f"activity after power-up: {b.rx[:2]}, {len(b.start_t)} start_edge"
    assert dut.busy.value == 0
    byte = random.randrange(1, 256)
    b.clear()
    await b.play(b.stream([char_levels(byte, PAR_EVEN, 0)], b.bit_ps, 0))
    b.expect("first byte after power-up", [(byte, 0, 0, 0)])
    b.check_start_latency("power-up", expect_count=1)
    b.check_clean("power-up")
