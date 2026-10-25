"""cocotb tests for tx_path (SPEC section 5 "tx_path" and the Phase 4 bus-safety rules, docs/tx_path.md). One cell = one (CLK_HZ, BAUD, MODE).

The DUT is the whole chain (baud_gen, uart_rx, timestamp, frame_detector, tx_path) on a modelled RS-485 pair (tx_top.v): the tests
check what is on the wire (decoded from txd), the DE pin, the event stream (the transmitted frame comes back through the echo as
SOF / BYTE(own_tx) / EOF, with the TX_DONE in front of the EOF), and the bus-safety rules.
"""

import bisect
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

from common.crc import crc16
from common.regs import zero_regs

from txplib import (
    ADAPTER, BAUD, CLK_HZ, F_ABORTED, F_BACKED_OFF, F_COLLISION, F_ECHO_MISSING, HALF, LOOPBACK, MODE, P, PAR_EVEN, PAR_NONE, PAR_ODD,
    RESERVED, SMOKE, SNIFF, US_PS, Bench, ALL_COMBOS, combo_name, rb, timed, with_crc,
)

HEAVY = CLK_HZ > 12_000_000
SLOW = BAUD < 19200
REDUCED = HEAVY or SLOW
BIG = BAUD >= 115200 and CLK_HZ <= 12_000_000 and MODE != "smoke"      # the 254 / 256-byte frames
COMBOS = [(PAR_NONE, 0)] if (SMOKE or REDUCED) else ALL_COMBOS


async def new_bench(dut, warm=True, **kw):
    b = Bench(dut)
    await b.setup(**kw)
    if warm:
        await b.warm()
    return b


async def send_checked(b, data, append, what, *, crc_ok=None, own=True, flags=0, gap=None):
    """Send one frame in ADAPTER / LOOPBACK mode and check the wire, the DE pin, the event stream and the TX_DONE."""
    t_send, done, i0 = await b.frame(data, append, gap=gap)
    eof = await b.wait_event(3, i0, 3 * b.t35_ps() + (len(data) + 4) * b.char_ps, "EOF of our frame")
    wire = with_crc(data) if append else list(data)
    chars = b.decode_tx(t_send)
    b.check_wire(chars, wire, what)
    evs = b.events[i0:b.events.index(eof) + 1]
    if crc_ok is None:
        crc_ok = crc16(wire) == 0
    b.check_our_frame_events(evs, wire, what, crc_ok=crc_ok, own=own, expect_eof=True)
    b.check_done(done, len(wire), flags, chars, what)
    assert b.events.index(done) < b.events.index(eof), f"{what}: TX_DONE after the EOF of the frame"
    assert abs(eof.ts - done.ts) <= 1 + b.tick_ps / 1e6 + 4 * P / 1e6, f"{what}: EOF {eof.ts} vs TX_DONE {done.ts} timestamps"
    if int(b.dut.mode.value) != LOOPBACK:
        b.check_de_window(chars, t_send, what)
    b.check_pins_continuity(what, t_send)
    await b.drain()
    return chars, done, eof


# ---- frame content -------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def frame_content(dut):
    """Frames of 1..N bytes with and without the CRC append, every parity / stop combo: the bytes on the wire are the FIFO bytes (then
    CRC low, CRC high), one tick16 apart; the echo comes back as SOF / BYTE(own_tx) / TX_DONE / EOF with the right CRC verdict."""
    n_frames = 2 if (SMOKE or REDUCED) else 5
    for par, stop2 in COMBOS:
        b = await new_bench(dut, par=par, stop2=stop2, lead=random.choice([0, 1, 2]), tail=random.choice([0, 1, 2]))
        for k in range(n_frames):
            n = random.choice([1, 2, 3, 4, 5, 8]) if not SMOKE else random.choice([1, 4])
            append = random.random() < 0.6
            data = [rb() for _ in range(n)]
            await send_checked(b, data, append, f"{combo_name(par, stop2)} {n} bytes append={append}")
        # a frame that already ends with its CRC, sent without the append: the receiver sees a valid frame
        data = with_crc([rb() for _ in range(5)])
        await send_checked(b, data, False, f"{combo_name(par, stop2)} own CRC", crc_ok=True)
        # a frame with a bad CRC
        data = [rb() for _ in range(6)]
        if crc16(data) != 0:
            await send_checked(b, data, False, f"{combo_name(par, stop2)} bad CRC", crc_ok=False)


@cocotb.test(skip=not BIG)
async def long_frames(dut):
    """254 bytes + CRC (256 on the wire) and 256 bytes without CRC: nothing lost, EOF counts 256, not too_long."""
    b = await new_bench(dut, lead=1, tail=0)
    for n, append in ((254, True), (256, False)):
        data = [rb() for _ in range(n)]
        t_send, done, i0 = await b.frame(data, append, timeout_ps=(n + 6) * (b.char_ps + b.tick_ps) + 4 * b.t35_ps())
        eof = await b.wait_event(3, i0, 3 * b.t35_ps(), "EOF")
        wire = with_crc(data) if append else data
        chars = b.decode_tx(t_send)
        b.check_wire(chars, wire, f"{n} bytes")
        assert eof.aux == 256 and not (eof.flags & 0x20), f"EOF of the {n}-byte frame: {eof}"
        b.check_done(done, 256, 0, chars, f"{n} bytes")
        await b.drain()


@cocotb.test()
async def crc_append(dut):
    """01 03 00 00 00 01 -> CRC bytes 84 0A on the wire; random frames: the appended CRC equals the reference, low byte first, and the
    echoed frame has a valid CRC (EOF crc_ok)."""
    b = await new_bench(dut, lead=1, tail=0)
    chars, done, eof = await send_checked(b, [1, 3, 0, 0, 0, 1], True, "known vector")
    assert [c.byte for c in chars][-2:] == [0x84, 0x0A], f"CRC bytes {[hex(c.byte) for c in chars][-2:]}"
    for k in range(3 if (SMOKE or REDUCED) else 12):
        n = random.choice([1, 2, 3, 7, 12])
        data = [rb() for _ in range(n)]
        chars, done, eof = await send_checked(b, data, True, f"random frame {k}", crc_ok=True)
        c = crc16(data)
        assert [x.byte for x in chars][-2:] == [c & 0xFF, c >> 8], "CRC byte order"
    # back to back: two frames queued one after the other keep the t3.5 spacing and a fresh CRC
    for k in range(2):
        data = [rb() for _ in range(4)]
        await send_checked(b, data, True, f"fresh CRC {k}", crc_ok=True)


# ---- bus safety ----------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def sniff_mode_never_drives(dut):
    """SNIFF (00) and the reserved mode (11): whatever the CPU does (writes, send with and without CRC, abort, flush, any lead / tail)
    the DE pin stays 0, txd stays 1, the FSM stays idle and no TX_DONE appears; send is only noted in st_mode_rejected. LOOPBACK (10)
    transmits internally but the DE pin stays 0."""
    for mode in (SNIFF, RESERVED, LOOPBACK, SNIFF):
        b = await new_bench(dut, mode=mode, lead=random.choice([0, 3, 255]), tail=random.choice([0, 4, 255]))
        t_start = get_sim_time("ps")
        loop = mode == LOOPBACK
        for k in range(6 if not SMOKE else 3):
            b.set_de(random.choice([0, 1, 7, 255]), random.choice([0, 1, 9, 255]))
            data = [rb() for _ in range(random.choice([1, 3, 9]))]
            await b.write(data)
            if loop:
                i0 = len(b.events)
                await b.send(random.random() < 0.5)
                await b.wait_event(6, i0, b.done_timeout(len(data) + 2) + 3 * b.t35_ps(), "TX_DONE")
                await b.drain()
                continue
            await b.send(random.random() < 0.5)
            await b.abort()
            if random.random() < 0.5:
                await b.flush()
            await ClockCycles(dut.clk, 40)
            assert int(dut.tx_state.value) == 0, f"mode {mode}: FSM left IDLE"
            assert int(dut.st_mode_rejected.value) == 1 or int(dut.fifo_count.value) == 0
            await b.flush()
        await ClockCycles(dut.clk, 20)
        t_end = get_sim_time("ps")
        assert not b.log.times("de", 1), f"mode {mode}: DE pin rose"
        if loop:
            assert b.log.times("de_core", 1) and b.log.times("txd", 0), "LOOPBACK did not transmit internally"
        else:
            assert not b.log.times("de_core", 1) and not b.log.times("txd", 0) and not b.log.times("own_tx", 1), \
                f"mode {mode}: internal DE or txd activity"
            assert not [e for e in b.events if e.type == 6], f"mode {mode}: TX_DONE in a mode that cannot transmit"
        assert t_end > t_start


@cocotb.test()
async def de_gate_fault_injection(dut):
    """Force the internal DE state to 1 while the mode forbids transmitting (a bug, a flipped flop): the DE pin still reads 0. The
    complete proof for every state is `make prove-de`; this is the simulation twin and the mutation check of the gate."""
    b = await new_bench(dut, mode=SNIFF)
    for mode in (SNIFF, RESERVED, LOOPBACK, SNIFF):
        dut.mode.value = mode
        await FallingEdge(dut.clk)
        dut.u_txp.u_de.de_r.value = 1
        await Timer(1000, "ps")
        assert int(dut.de_core.value) == 1, "fault injection did not take (de_r)"
        assert int(dut.de.value) == 0, f"mode {mode}: DE pin follows a forced internal DE"
        await ClockCycles(dut.clk, 3)
        assert int(dut.de.value) == 0 and int(dut.de_core.value) == 0
    dut.mode.value = ADAPTER
    await ClockCycles(dut.clk, 2)
    await FallingEdge(dut.clk)
    dut.u_txp.u_de.de_r.value = 1                              # in ADAPTER the same force does reach the pin (the gate is not stuck)
    await Timer(1000, "ps")
    assert int(dut.de.value) == 1, "the gate does not pass DE in ADAPTER mode"
    await ClockCycles(dut.clk, 3)


@cocotb.test()
async def mode_switch_mid_frame(dut):
    """Mode -> SNIFF while a frame is pending or in progress (waiting for the bus, in the lead, in a character, in the tail): the DE
    pin falls in the same clock as the mode input, txd goes idle, a TX_DONE(aborted) follows, the FIFO is empty and the next frame in
    ADAPTER mode is normal."""
    for where in ("wait", "lead", "char", "tail"):
        b = await new_bench(dut, lead=255 if where == "lead" else 1, tail=255 if where == "tail" else 0)
        data = [0x00 if where == "char" else rb() for _ in range(5)]      # 0x00: a character that keeps running shows as txd low
        i0 = len(b.events)
        if where == "wait":
            rem = cocotb.start_soon(b.remote([rb() for _ in range(6)], gap_bits=0.5))
            await Timer(int(2 * b.char_ps), "ps")
        await b.write(data)
        t_send = await b.send(False)
        if where == "lead":
            await Timer(int(0.5 * 255 * b.tick_ps), "ps")
        elif where == "char":
            await timed(FallingEdge(dut.txd))
            await Timer(int(2.5 * b.char_ps), "ps")
        elif where == "tail":
            await timed(RisingEdge(dut.tx_char_done))
            for _ in range(4):
                await timed(RisingEdge(dut.tx_char_done))
            await Timer(int(20 * b.tick_ps), "ps")
        elif where == "wait":
            await Timer(int(0.3 * b.char_ps), "ps")
        await FallingEdge(dut.clk)
        t_sw = get_sim_time("ps")
        was_on = int(dut.de.value)
        dut.mode.value = SNIFF
        await Timer(100, "ps")
        assert int(dut.de.value) == 0, f"{where}: DE pin still high after the mode input changed"
        if where in ("lead", "char", "tail"):
            assert was_on, f"{where}: DE was not on at the switch (test timing)"
            falls = [t for t in b.log.times("de", 0) if t >= t_sw - P]
            assert falls and falls[0] <= t_sw + 1000, f"{where}: DE pin fell at {falls[:1]}, mode changed at {t_sw}"
        await ClockCycles(dut.clk, 6)
        assert int(dut.txd.value) == 1 and int(dut.tx_state.value) in (5, 6, 0)
        done = await b.wait_event(6, i0, 2 * b.t35_ps(), "TX_DONE after the mode switch")
        assert bool(done.flags & F_ABORTED) == (where != "tail"), f"{where}: {done}"
        await ClockCycles(dut.clk, 10)
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0
        dut.mode.value = ADAPTER
        if where == "wait":
            await rem
        await b.settle()
        await b.drain()
        await send_checked(b, [rb() for _ in range(3)], True, f"frame after a mode switch in {where}")


@cocotb.test()
async def power_up_and_reset(dut):
    """FPGA configuration state: every register of the chain 0 and no reset pulse, mode ADAPTER selected afterwards: DE low, txd high,
    own_tx low, no event; after the cold-start silence the first frame is exact. A reset in the middle of a frame: DE falls at once, txd
    idle, no TX_DONE, the FIFO is empty and the next frame is normal."""
    b = Bench(dut)
    await b.setup(do_reset=False, mode=SNIFF)
    n = 0
    for scope, path in ((dut.u_txp, "rtl/tx_path.v"), (dut.u_txp.u_tx, "rtl/uart_tx.v"), (dut.u_txp.u_de, "rtl/auto_de.v"),
                        (dut.u_txp.u_crc, "rtl/crc16_modbus.v"), (dut.u_rx, "rtl/uart_rx.v"), (dut.u_baud, "rtl/baud_gen.v"),
                        (dut.u_fd, "rtl/frame_detector.v"), (dut.u_fd.u_crc, "rtl/crc16_modbus.v"), (dut.u_ts, "rtl/timestamp.v")):
        n += zero_regs(scope, path)
    assert n > 80, f"only {n} registers zeroed: register scan broken"
    b.origin_ps = get_sim_time("ps")                           # every counter, the timestamp's included, starts from 0 here
    dut.mode.value = ADAPTER
    await ClockCycles(dut.clk, 200)
    assert int(dut.de.value) == 0 and int(dut.txd.value) == 1 and int(dut.own_tx.value) == 0 and int(dut.tx_state.value) == 0
    assert not b.events, f"events at power-up: {b.events[:2]}"
    assert not b.log.times("de", 1) and not b.log.times("txd", 0), "pin activity at power-up"
    await b.warm()
    await send_checked(b, [rb() for _ in range(4)], True, "first frame after power-up")
    # reset in the middle of a frame
    for where in ("lead", "char"):
        b.set_de(200 if where == "lead" else 1, 0)
        await b.write([rb() for _ in range(6)])
        await b.send(True)
        if where == "lead":
            await Timer(int(30 * b.tick_ps), "ps")
        else:
            await timed(FallingEdge(dut.txd))
            await Timer(int(1.5 * b.char_ps), "ps")
        assert int(dut.de.value) == 1
        n_ev = len(b.events)
        await FallingEdge(dut.clk)
        dut.rst.value = 1
        t_rst = get_sim_time("ps") + HALF
        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        dut.rst.value = 0
        b.origin_ps = get_sim_time("ps") + HALF
        falls = [t for t in b.log.times("de", 0) if t >= t_rst - P]
        assert falls and falls[0] == t_rst, f"{where}: DE fell at {falls[:1]}, reset sampled at {t_rst}"
        await ClockCycles(dut.clk, 4)
        assert int(dut.txd.value) == 1 and int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0 and int(dut.own_tx.value) == 0
        assert int(dut.de.value) == 0 and int(dut.de_core.value) == 0, f"{where}: DE on again after the reset"
        await ClockCycles(dut.clk, 60)
        assert not [e for e in b.events[n_ev:] if e.type == 6], f"{where}: TX_DONE after a reset"
        await b.warm()
        await send_checked(b, [rb() for _ in range(3)], True, f"frame after a reset in {where}")


# ---- waiting for the bus -------------------------------------------------------------------------------------------------------
def split_events(evs, what, remote_data):
    """evs: [SOF, BYTE.., EOF] of the remote frame, then SOF, BYTE(own).., TX_DONE, EOF of ours."""
    e1 = next(i for i, e in enumerate(evs) if e.type == 3)
    rem = evs[:e1 + 1]
    assert [e.type for e in rem] == [1] + [2] * len(remote_data) + [3], f"{what}: remote frame events {rem}"
    for e, x in zip(rem[1:-1], remote_data):
        assert e.aux == x and not (e.flags & 0x10), f"{what}: remote BYTE {e} (expected {x:#04x}, own_tx 0)"
    return rem, evs[e1 + 1:]


@cocotb.test()
async def waits_for_idle(dut):
    """A send requested while a remote frame is on the bus (inside a character, in an inter-character gap, in the silence before its
    EOF) or just after it starts only after t3.5 of silence: our first start bit is no earlier than the remote frame's end + t3.5 (minus
    the tick16 quantisation) and no later than a few ticks after that; on a free bus it starts within the lead."""
    b = await new_bench(dut, lead=1, tail=0)
    t35 = b.t35_ps()
    slack_lo = 2.5 * b.tick_ps + 14 * P
    for rnd in range(3 if (SMOKE or REDUCED) else 8):
        rdata = [rb() for _ in range(random.choice([3, 4, 6]))]
        span = len(rdata) * b.char_ps * 1.3 + t35 * 1.1
        req_at = max(60 * P, random.choice([random.uniform(0.0, 0.7), random.uniform(0.0, 1.0)]) * span)
        i0 = len(b.events)
        rtask = cocotb.start_soon(b.remote(rdata, gap_bits=random.choice([0, 0.5, 1.0])))
        await Timer(int(req_at), "ps")
        sdata = [rb() for _ in range(3)]
        t_send, done, _ = await b.frame(sdata, True, timeout_ps=6 * t35 + 20 * b.char_ps)
        rchars = await rtask
        remote_end = rchars[-1][1]
        eof = await b.wait_event(3, b.events.index(done), 3 * t35, "EOF of our frame")
        chars = b.decode_tx(t_send)
        what = f"round {rnd}: req {req_at / b.char_ps:.1f} chars after the remote start"
        b.check_wire(chars, with_crc(sdata), what)
        s = chars[0].start
        assert s >= remote_end + t35 - slack_lo, f"{what}: start bit {(remote_end + t35 - s) / b.tick_ps:.1f} ticks before remote end + t3.5"
        assert s <= max(remote_end + t35, t_send) + (b.lead + 5) * b.tick_ps + 60 * P, \
            f"{what}: start bit {(s - max(remote_end + t35, t_send)) / b.tick_ps:.1f} ticks after the bus became free"
        t_de = b.pin_edges("de", 1, t_send - P)[0]
        assert t_de >= remote_end + t35 - slack_lo or t_send > remote_end + t35, f"{what}: DE rose early"
        evs = b.events[i0:b.events.index(eof) + 1]
        rem, ours = split_events(evs, what, rdata)
        b.check_our_frame_events(ours, with_crc(sdata), what, crc_ok=True, own=True)
        b.check_done(done, 5, 0, chars, what)
        b.check_pins_continuity(what)
        await b.drain()
        b.clear()


@cocotb.test()
async def cold_start_waits_t35(dut):
    """Right after the reset the bus has not been seen silent: a send requested at once starts only t3.5 after the reset (bus_idle is low
    until then)."""
    b = Bench(dut)
    await b.setup(lead=1, tail=0)
    sdata = [rb() for _ in range(3)]
    assert int(dut.bus_idle.value) == 0
    t_send, done, i0 = await b.frame(sdata, True, timeout_ps=6 * b.t35_ps() + 20 * b.char_ps)
    chars = b.decode_tx(t_send)
    b.check_wire(chars, with_crc(sdata), "cold start")
    s = chars[0].start
    assert b.origin_ps + b.t35_ps() - 2.5 * b.tick_ps - 14 * P <= s <= b.origin_ps + b.t35_ps() + (b.lead + 6) * b.tick_ps + 80 * P, \
        f"cold start: start bit {(s - b.origin_ps) / b.t35_ps():.3f} x t3.5 after the reset"
    await b.drain()
    # free bus: the frame starts within the lead
    t_send, done, i0 = await b.frame(sdata, False)
    chars = b.decode_tx(t_send)
    assert chars[0].start - t_send <= (b.lead + 5) * b.tick_ps + 60 * P, f"free bus: start {(chars[0].start - t_send) / b.tick_ps:.1f} ticks after send"


@cocotb.test()
async def lead_tail_wiring(dut):
    """The lead and tail registers reach auto_de: DE rises lead..lead+1 ticks before the first start bit and falls tail ticks after the end
    of the last stop bit (exact timing is in the auto_de bench)."""
    b = await new_bench(dut, lead=0, tail=0)
    for lead, tail in ((0, 0), (1, 0), (3, 7), (16, 1), (2, 16)):
        b.set_de(lead, tail)
        data = [rb() for _ in range(2)]
        t_send, done, i0 = await b.frame(data, False)
        chars = b.decode_tx(t_send)
        t_r, t_f = b.check_de_window(chars, t_send, f"lead {lead} tail {tail}")
        d_lead = (chars[0].start - t_r) / b.tick_ps
        assert lead - 0.1 <= d_lead <= lead + 1.0 + 6 * P / b.tick_ps, f"lead {lead}: DE rose {d_lead:.2f} ticks before the start bit"
        d_tail = (t_f - chars[-1].end) / b.tick_ps
        assert tail - 2 * P / b.tick_ps <= d_tail <= tail + 1.0 + 3 * P / b.tick_ps, f"tail {tail}: DE fell {d_tail:.2f} ticks after the last stop bit"
        if tail == 0:                                          # exact: the clock after the last char_done
            t_cd = [t for t in b.log.times("tx_char_done", 1) if t >= t_send][-1]
            f_core = [t for t in b.log.times("de_core", 0) if t >= t_cd][0]
            assert f_core == t_cd + P, f"tail 0: DE fell {(f_core - t_cd) / P:.1f} clocks after the last char_done, expected 1"
        await b.drain()


@cocotb.test()
async def bus_busy_during_lead(dut):
    """A remote start edge during the lead (DE already on, nothing sent yet): DE falls within a few clocks, txd never moves, the
    frame goes out after the remote frame + t3.5 and the TX_DONE says backed_off. Sweeping the remote edge clock by clock around the
    moment of the first start bit gives either a clean back-off or a transmitted frame (a real collision), never a hang."""
    b = await new_bench(dut, lead=255, tail=0)
    t35 = b.t35_ps()
    sdata = [rb() for _ in range(3)]
    # baseline: time from send to the first start bit
    t_send, done, i0 = await b.frame(sdata, True)
    s0 = b.decode_tx(t_send)[0].start - t_send
    await b.drain()
    b.clear()
    offs = [0.1 * s0, 0.5 * s0, 0.9 * s0]
    sweep = [-12, -6, -3, -1, 0, 1, 3, 8] if REDUCED else list(range(-16, 4)) + [4, 8, 12]
    offs += [s0 + k * P for k in sweep]
    outcomes = {}
    for off in offs:
        rdata = [rb() for _ in range(3)]
        i0 = len(b.events)
        await b.write(sdata)
        t_send = await b.send(True)
        await Timer(int(max(off - 2 * P, P)), "ps")
        rchars = await b.remote(rdata, gap_bits=0.5, phase=P // 2)       # fixed sub-clock phase: consecutive offsets hit consecutive clocks
        done = await b.wait_event(6, i0, 6 * t35 + 40 * b.char_ps, "TX_DONE")
        await b.settle()
        await b.drain()
        what = f"remote edge {off / b.tick_ps:.1f} ticks after send (first start at {s0 / b.tick_ps:.1f})"
        starts = [t for t in b.log.times("txd", 0) if t >= t_send]
        r_start, r_end = rchars[0][0], rchars[-1][1]
        sent_before_remote = bool(starts) and starts[0] < r_end           # we put a character on the bus while the remote frame was on it
        backed = bool(done.flags & F_BACKED_OFF)
        outcomes[off] = "sent" if sent_before_remote else "backed"
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0, f"{what}: not idle afterwards"
        assert len([e for e in b.events[i0:] if e.type == 6]) == 1, f"{what}: not exactly one TX_DONE"
        if not sent_before_remote:
            assert backed, f"{what}: transmitted after the remote frame without a back-off flag: {done}"
            assert not (done.flags & (F_COLLISION | F_ECHO_MISSING | F_ABORTED)), f"{what}: TX_DONE flags {done}"
            falls = [t for t in b.log.times("de", 0) if t > r_start]
            assert falls and falls[0] - r_start <= 14 * P, f"{what}: DE fell {(falls[0] - r_start) / P:.1f} clocks after the remote start edge"
            assert starts[0] >= r_end + t35 - 2.5 * b.tick_ps - 14 * P, f"{what}: our start bit before the remote frame + t3.5"
            chars = b.decode_tx(t_send)
            b.check_wire(chars, with_crc(sdata), what)
            ev_remote = [e for e in b.events[i0:] if e.type == 2 and not (e.flags & 0x10)]
            assert [e.aux for e in ev_remote] == rdata, f"{what}: remote BYTE events {ev_remote}"
        else:
            # the remote edge came too late to be seen: a real collision. A frame that started was never backed off, what is on the wire is a
            # prefix of the frame made of complete characters, and TX_DONE counts exactly those characters.
            chars = b.decode_tx(t_send)
            assert not backed, f"{what}: backed off although a character was sent: {done}"
            b.check_wire(chars, with_crc(sdata)[:len(chars)], what)
            assert done.aux == len(chars), f"{what}: TX_DONE counts {done.aux} characters, {len(chars)} on the wire"
        b.check_pins_continuity(what, t_send)
        b.clear()
    assert outcomes[offs[0]] == "backed" and outcomes[offs[-1]] == "sent", f"sweep outcomes: {outcomes}"


# ---- own_tx, collisions, echo ------------------------------------------------------------------------------------------------
@cocotb.test()
async def own_tx_window(dut):
    """own_tx marks every character of our frame (also for a loop delay of 0..25 clocks) but not a remote character that starts 4 ticks
    after our last stop bit while our DE is still on (tail 16)."""
    b = await new_bench(dut, lead=1, tail=16)
    for delay in ([1, 25] if REDUCED else [0, 1, 2, 7, 25]):
        dut.echo_delay.value = delay
        data = [rb() for _ in range(3)]
        i0 = len(b.events)
        await b.write(data)
        t_send = await b.send(False)
        for _ in range(3):
            await timed(RisingEdge(dut.tx_char_done))
        await Timer(int(4 * b.tick_ps), "ps")
        await b.remote([0xA5])
        done = await b.wait_event(6, i0, 4 * b.t35_ps(), "TX_DONE")
        eof = await b.wait_event(3, i0, 4 * b.t35_ps(), "EOF")
        evs = b.events[i0:b.events.index(eof) + 1]
        assert [e.type for e in evs] == [1, 2, 2, 2, 6, 2, 3], f"delay {delay}: events {evs}"
        assert [bool(e.flags & 0x10) for e in evs[1:4]] == [True] * 3 and evs[5].aux == 0xA5 and not (evs[5].flags & 0x10), \
            f"delay {delay}: own_tx flags {[hex(e.flags) for e in evs]}"
        assert done.flags == 0 and done.aux == 3
        await b.drain()
    dut.echo_delay.value = 1


async def inject(dut, signal, t_on, t_off):
    now = get_sim_time("ps")
    if t_on > now:
        await Timer(int(t_on - now), "ps")
    getattr(dut, signal).value = 1
    await Timer(int(max(t_off - max(t_on, now), P)), "ps")
    getattr(dut, signal).value = 0


@cocotb.test()
async def collision_detect(dut):
    """The echo of every character is compared with the byte sent. A flipped data bit, a flipped stop bit (framing error) or a flipped
    parity bit in character k, a remote character on top of ours: collision flag, the frame stops after character k (aborted unless k was
    the last one), TX_DONE aux = k + 1, the DE tail runs, nothing more is sent, the FIFO is empty. Echo missing: echo_missing at the
    first missing echo. echo_check = 0: nothing is checked and the whole frame goes out. A clean echo with 0..25 clocks of loop delay
    gives no flag."""
    for par in ([PAR_NONE, PAR_EVEN] if not REDUCED else [random.choice([PAR_NONE, PAR_EVEN])]):
        await collision_cases(dut, par)


async def collision_cases(dut, par):
    b = await new_bench(dut, lead=1, tail=random.choice([0, 2]), par=par)
    n = 5
    bit = b.bit_ps
    ch_ps = b.char_ps + b.tick_ps

    async def run(kind, k, echo_check=1):
        dut.echo_check.value = echo_check
        data = [rb() for _ in range(n)]
        await b.write(data)
        i0 = len(b.events)
        t_send = await b.send(False)
        await timed(FallingEdge(dut.txd))
        t0 = get_sim_time("ps")
        ck = t0 + k * ch_ps
        task = None
        if kind == "data":
            task = cocotb.start_soon(inject(dut, "echo_flip", ck + 4.1 * bit, ck + 5.9 * bit))     # two data bits: the parity stays valid
        elif kind == "stop":
            task = cocotb.start_soon(inject(dut, "echo_flip", ck + (b.cb - 0.9) * bit, ck + (b.cb - 0.1) * bit))
        elif kind == "parity":
            task = cocotb.start_soon(inject(dut, "echo_flip", ck + 9.1 * bit, ck + 9.9 * bit))
        elif kind == "remote":
            await Timer(int(ck + 2.2 * bit - t0), "ps")
            task = cocotb.start_soon(b.remote([0x00], par=par))
        elif kind == "mute_all":
            dut.echo_mute.value = 1
        elif kind == "toggle":                                  # echo_check switched off after the first character started, echo muted
            dut.echo_mute.value = 1
            await Timer(int(2 * bit), "ps")
            dut.echo_check.value = 0
        elif kind == "extra":                                   # an echo arrives when none is expected (fault injection on the pending flag)
            await Timer(int(ck + 2 * bit - t0), "ps")
            dut.u_txp.exp_pend.value = 0
        elif kind == "mute_char":
            task = cocotb.start_soon(inject(dut, "echo_mute", ck - 0.3 * bit, ck + (b.cb + 0.5) * bit))
        done = await b.wait_event(6, i0, b.done_timeout(n + 2) + 2 * b.t35_ps(), "TX_DONE")
        if task is not None:
            await task
        dut.echo_mute.value = 0
        dut.echo_flip.value = 0
        await b.settle()
        await b.drain()
        chars = b.decode_tx(t_send)
        return data, done, chars

    cases = [("data", 0), ("data", 2), ("data", n - 1), ("stop", 1), ("remote", 1), ("extra", 1), ("mute_all", 0), ("mute_char", n - 1), ("mute_char", 2)]
    if par:
        cases.append(("parity", 3))
    for kind, k in cases:
        what = f"{kind} in character {k}"
        data, done, chars = await run(kind, k)
        last = k == n - 1
        if kind == "mute_all":
            exp_flags, sent = F_ECHO_MISSING | F_ABORTED, 1
        elif kind.startswith("mute"):
            exp_flags, sent = F_ECHO_MISSING | (0 if last else F_ABORTED), k + 1
        else:
            exp_flags, sent = F_COLLISION | (0 if last else F_ABORTED), k + 1
        assert done.flags == exp_flags and done.aux == sent, f"{what}: {done}, expected flags {exp_flags:#x} aux {sent}"
        b.check_wire(chars, data[:sent], what)
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0, f"{what}: not idle / FIFO not empty"
        if kind != "remote":
            b.check_de_window(chars, 0, what)
        b.check_pins_continuity(what)
        b.clear()
    # echo_check = 0: nothing is checked, the whole frame goes out
    for kind, k in (("data", 1), ("mute_all", 0)):
        data, done, chars = await run(kind, k, echo_check=0)
        assert done.flags == 0 and done.aux == n, f"echo_check 0, {kind}: {done}"
        b.check_wire(chars, data, f"echo_check 0, {kind}")
        b.clear()
    data, done, chars = await run("toggle", 0)
    assert done.flags == 0 and done.aux == n, f"echo_check switched off during the frame: {done}"
    b.check_wire(chars, data, "echo_check switched off during the frame")
    b.clear()
    dut.echo_check.value = 1
    # a clean echo with a loop delay never raises a flag
    for delay in ([0, 12] if REDUCED else [0, 1, 3, 12, 25]):
        dut.echo_delay.value = delay
        data = [rb() for _ in range(4)]
        t_send, done, i0 = await b.frame(data, True)
        assert done.flags == 0 and done.aux == 6, f"loop delay {delay} clocks: {done}"
        await b.drain()
        b.clear()


# ---- TX_DONE ---------------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def tx_done_event(dut):
    """TX_DONE: one per send, type 6, aux = characters sent (CRC included), stamped at the end of the last stop bit; it stays pending while
    the grant is withheld (the frame_detector events go on, a second send is ignored meanwhile) and is delivered once, unchanged,
    in the first granted clock; the FSM only becomes idle after that."""
    b = await new_bench(dut, lead=1, tail=3)
    data = [rb() for _ in range(4)]
    dut.grant_hold.value = 1
    i0 = len(b.events)
    await b.write(data)
    t_send = await b.send(True)
    eof = await b.wait_event(3, i0, 6 * b.t35_ps() + 20 * b.char_ps, "EOF while TX_DONE is withheld")
    assert not [e for e in b.events[i0:] if e.type == 6], "TX_DONE delivered although the grant was withheld"
    await ClockCycles(dut.clk, 20)
    assert int(dut.tx_state.value) == 6, "FSM not waiting for the event"
    await b.write([1, 2, 3])                                    # rejected: a frame is pending
    await b.send(False)                                         # ignored
    await b.abort()                                             # nothing to abort
    await ClockCycles(dut.clk, 20)
    assert int(dut.st_wr_rejected.value) == 1
    await FallingEdge(dut.clk)
    dut.grant_hold.value = 0
    t_rel = get_sim_time("ps") + HALF
    await ClockCycles(dut.clk, 12)
    dones = [e for e in b.events[i0:] if e.type == 6]
    assert len(dones) == 1, f"{len(dones)} TX_DONE after the release"
    assert dones[0].t_ps <= t_rel + 4 * P, f"TX_DONE {(dones[0].t_ps - t_rel) / P:.1f} clocks after the grant came back"
    chars = b.decode_tx(t_send)
    b.check_wire(chars, with_crc(data), "withheld TX_DONE")
    b.check_done(dones[0], 6, 0, chars, "withheld TX_DONE")
    assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0 and int(dut.st_wr_rejected.value) == 0
    await b.settle()
    assert len([e for e in b.events[i0:] if e.type == 6]) == 1
    await b.drain()
    b.clear()
    # a granted event right at the end of the frame: ordering BYTE(last) < TX_DONE < EOF and the stamp
    await send_checked(b, [rb() for _ in range(5)], True, "ordering")
    # a reset while the TX_DONE is pending drops it
    dut.grant_hold.value = 1
    i0 = len(b.events)
    await b.write([rb() for _ in range(3)])
    await b.send(True)
    await b.wait_event(3, i0, 6 * b.t35_ps() + 20 * b.char_ps, "EOF while TX_DONE is withheld")
    await ClockCycles(dut.clk, 20)
    assert int(dut.tx_state.value) == 6
    await FallingEdge(dut.clk)
    dut.rst.value = 1
    await ClockCycles(dut.clk, 3)
    await FallingEdge(dut.clk)
    dut.rst.value = 0
    dut.grant_hold.value = 0
    await ClockCycles(dut.clk, 40)
    assert not [e for e in b.events[i0:] if e.type == 6], "a TX_DONE that was pending at the reset came out afterwards"
    assert int(dut.tx_state.value) == 0


# ---- abort, FIFO and commands, LOOPBACK -----------------------------------------------------------------------------------------
@cocotb.test()
async def abort_everywhere(dut):
    """abort works in every state: idle (nothing happens), waiting for the bus and in the lead (no character is sent, DE withdrawn, no
    tail, TX_DONE aborted with 0 characters), inside the frame (the current character is finished, nothing more is sent, aux = characters
    on the wire, every one of them complete), in the tail (ignored: the frame was complete). Swept clock by clock around a character end."""
    b = await new_bench(dut, lead=1, tail=0)
    t35 = b.t35_ps()

    async def recover(what):
        await b.settle()
        await b.drain()
        b.clear()
        await send_checked(b, [rb() for _ in range(3)], True, what)
        b.clear()

    # idle
    i0 = len(b.events)
    await b.abort()
    await ClockCycles(dut.clk, 40)
    assert not b.events[i0:] and int(dut.tx_state.value) == 0 and not b.log.times("de", 1), "abort in IDLE did something"

    # waiting for the bus
    for frac in (0.15, 0.9):
        rdata = [rb() for _ in range(6)]
        i0 = len(b.events)
        rtask = cocotb.start_soon(b.remote(rdata, gap_bits=0.5))
        await Timer(int(2 * b.char_ps), "ps")
        await b.write([rb() for _ in range(4)])
        t_send = await b.send(True)
        await Timer(int(frac * b.char_ps), "ps")
        t_abort = await b.abort()
        done = await b.wait_event(6, i0, 4 * t35, "TX_DONE")
        await ClockCycles(dut.clk, 3)
        assert done.flags == F_ABORTED and done.aux == 0, f"abort while waiting: {done}"
        await rtask
        await b.settle()
        assert not [t for t in b.log.times("txd", 0) if t >= t_send] and not b.log.times("de", 1), "abort while waiting: bus activity"
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0
        await recover("frame after an abort while waiting")

    # in the lead
    b.set_de(255, 0)
    for frac in (0.1, 0.6, 0.97):
        i0 = len(b.events)
        await b.write([rb() for _ in range(4)])
        t_send = await b.send(True)
        await Timer(int(frac * 255 * b.tick_ps), "ps")
        t_abort = await b.abort()
        done = await b.wait_event(6, i0, 4 * t35, "TX_DONE")
        await ClockCycles(dut.clk, 3)
        assert done.flags == F_ABORTED and done.aux == 0, f"abort in the lead: {done}"
        falls = [t for t in b.log.times("de", 0) if t >= t_abort]
        assert falls and falls[0] - t_abort <= 5 * P, f"abort in the lead: DE fell {(falls[0] - t_abort) / P:.1f} clocks after the abort"
        assert not [t for t in b.log.times("txd", 0) if t >= t_send], "abort in the lead: a character was sent"
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0
        b.clear()
    # the abort lands in the clock where the lead ends and the first character is presented
    b.set_de(255, 0)
    data = [rb() for _ in range(3)]
    t_send, done, i0 = await b.frame(data, True)
    s0 = b.decode_tx(t_send)[0].start - t_send
    await b.drain()
    b.clear()
    for k in range(-7, 3):
        i0 = len(b.events)
        await b.write(data)
        t_send = await b.send(True)
        await Timer(int(s0 - b.tick_ps + k * P - 2 * P), "ps")
        t_abort = await b.abort()
        done = await b.wait_event(6, i0, 4 * t35, "TX_DONE")
        await ClockCycles(dut.clk, 3)
        await b.settle()
        chars = b.decode_tx(t_send)
        what = f"abort at the end of the lead ({k:+d} clocks)"
        assert done.aux == len(chars) and bool(done.flags & F_ABORTED) == (len(chars) < 5), f"{what}: {len(chars)} characters, {done}"
        b.check_wire(chars, with_crc(data)[:len(chars)], what)
        assert int(dut.own_tx.value) == 0, f"{what}: own_tx stuck high after the frame"
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0
        await b.drain()
        b.clear()
    b.set_de(1, 0)
    await recover("frame after an abort in the lead")

    # inside the frame: the abort lands in every phase of the characters, among them the clocks around a character end
    n = 5
    ch = b.char_ps + b.tick_ps
    boundary = ch + b.char_ps                                   # end of character 1
    offsets = [0.3 * b.bit_ps, 4.2 * b.bit_ps, ch + 0.5 * b.bit_ps] + [boundary + k * P for k in range(-5, 6)]
    offsets += [random.uniform(0, n * ch) for _ in range(2 if REDUCED else 8)] + [(n - 1) * ch + 3 * b.bit_ps, n * ch - 3 * P]
    for off in offsets:
        data = [rb() for _ in range(n)]
        i0 = len(b.events)
        await b.write(data)
        t_send = await b.send(False)
        await timed(FallingEdge(dut.txd))
        t0 = get_sim_time("ps")
        await Timer(int(max(off - HALF, P)), "ps")
        t_abort = await b.abort()
        done = await b.wait_event(6, i0, b.done_timeout(n) + 2 * t35, "TX_DONE")
        await ClockCycles(dut.clk, 3)
        await b.settle()
        chars = b.decode_tx(t_send)
        what = f"abort {(t_abort - t0) / b.char_ps:.2f} characters after the first start bit"
        sent = len(chars)
        assert 1 <= sent <= n and done.aux == sent, f"{what}: {sent} characters on the wire, TX_DONE {done}"
        ends = [t for t in b.log.times("tx_char_done", 1) if t >= t_send]
        for i in range(1, sent):               # a character is presented in the clock its predecessor ends: that clock must precede the abort edge
            assert ends[i - 1] + P < t_abort, f"{what}: character {i} was accepted at or after the abort edge (frame not stopped)"
        b.check_wire(chars, data[:sent], what)
        assert bool(done.flags & F_ABORTED) == (sent < n) and not (done.flags & ~F_ABORTED), f"{what}: TX_DONE {done}"
        assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0
        b.check_de_window(chars, t_send, what)
        await b.drain()
        b.clear()

    # in the tail: ignored
    b.set_de(1, 255)
    data = [rb() for _ in range(3)]
    i0 = len(b.events)
    await b.write(data)
    t_send = await b.send(False)
    for _ in range(3):
        await timed(RisingEdge(dut.tx_char_done))
    await Timer(int(40 * b.tick_ps), "ps")
    assert int(dut.de.value) == 1, "tail already over"
    await b.abort()
    done = await b.wait_event(6, i0, 4 * t35, "TX_DONE")
    await ClockCycles(dut.clk, 3)
    chars = b.decode_tx(t_send)
    b.check_done(done, 3, 0, chars, "abort in the tail")
    b.check_de_window(chars, t_send, "abort in the tail")
    b.set_de(1, 0)
    await recover("frame after an abort in the tail")


@cocotb.test()
async def fifo_and_commands(dut):
    """Empty FIFO: send is refused (TX_DONE aborted, 0 characters, nothing on the bus). 257 bytes: the last one is dropped, st_overflow
    is set and send is refused (a truncated frame is never sent); the FIFO is empty afterwards. Writes, a second send and a flush
    while a frame is pending are rejected / ignored and do not change the frame. flush empties the FIFO."""
    b = await new_bench(dut, lead=1, tail=0)
    t35 = b.t35_ps()
    # empty
    i0 = len(b.events)
    await b.send(True)
    done = await b.wait_event(6, i0, 4 * t35, "TX_DONE")
    assert done.flags == F_ABORTED and done.aux == 0, f"empty send: {done}"
    await ClockCycles(dut.clk, 20)
    assert not b.log.times("de", 1) and not b.log.times("txd", 0)
    # overflow
    i0 = len(b.events)
    await b.write([i & 0xFF for i in range(257)])
    await ClockCycles(dut.clk, 4)
    assert int(dut.fifo_count.value) == 256 and int(dut.st_overflow.value) == 1, "FIFO count / overflow flag after 257 writes"
    await b.send(False)
    done = await b.wait_event(6, i0, 4 * t35, "TX_DONE")
    assert done.flags == F_ABORTED and done.aux == 0, f"send after overflow: {done}"
    await ClockCycles(dut.clk, 20)
    assert not b.log.times("de", 1) and not b.log.times("txd", 0), "a frame was sent after a FIFO overflow"
    assert int(dut.fifo_count.value) == 0 and int(dut.st_overflow.value) == 0 and int(dut.tx_state.value) == 0
    # flush
    await b.write([1, 2, 3, 4])
    await b.flush()
    await ClockCycles(dut.clk, 3)
    assert int(dut.fifo_count.value) == 0
    # after the flush the FIFO is empty for the send command too: refused, nothing on the bus
    i0 = len(b.events)
    await b.send(True)
    done = await b.wait_event(6, i0, 4 * t35, "TX_DONE after flush + send")
    assert done.flags == F_ABORTED and done.aux == 0, f"send after flush: {done}"
    await ClockCycles(dut.clk, 20)
    assert not b.log.times("de", 1) and not b.log.times("txd", 0), "a frame was sent after a flush"
    # commands while a frame is pending (waiting for the bus)
    data = [rb() for _ in range(4)]
    rdata = [rb() for _ in range(5)]
    i0 = len(b.events)
    rtask = cocotb.start_soon(b.remote(rdata, gap_bits=0.5))
    await Timer(int(1.5 * b.char_ps), "ps")
    await b.write(data)
    t_send = await b.send(True)
    await ClockCycles(dut.clk, 10)
    await b.write([0xEE, 0xEF])                                  # rejected
    assert int(dut.st_wr_rejected.value) == 1
    await b.send(False)                                          # ignored
    await b.flush()                                              # ignored
    await ClockCycles(dut.clk, 5)
    assert int(dut.fifo_count.value) == 4
    await rtask
    done = await b.wait_event(6, i0, 6 * t35 + 20 * b.char_ps, "TX_DONE")
    await b.settle()
    chars = b.decode_tx(t_send)
    b.check_wire(chars, with_crc(data), "frame with commands while pending")
    assert done.flags == 0 and done.aux == 6
    assert len([e for e in b.events[i0:] if e.type == 6]) == 1, "more than one TX_DONE"
    assert int(dut.tx_state.value) == 0 and int(dut.fifo_count.value) == 0 and int(dut.st_wr_rejected.value) == 0
    await b.drain()


@cocotb.test()
async def loopback_frames(dut):
    """LOOPBACK (10): the transmitter feeds the receiver internally; frames, events, CRC and flags are those of ADAPTER mode but the
    DE pin never rises."""
    b = await new_bench(dut, mode=LOOPBACK, lead=1, tail=2)
    for k in range(2 if REDUCED else 5):
        data = [rb() for _ in range(random.choice([1, 3, 6]))]
        await send_checked(b, data, random.random() < 0.5, f"loopback frame {k}")
    assert not b.log.times("de", 1), "DE pin rose in LOOPBACK mode"
    assert b.log.times("de_core", 1), "internal DE did not run in LOOPBACK mode"
    dut.mode.value = ADAPTER
    await ClockCycles(dut.clk, 4)
    await send_checked(b, [rb() for _ in range(4)], True, "ADAPTER frame after LOOPBACK")
    assert b.log.times("de", 1), "no DE pin activity in ADAPTER mode"


@cocotb.test()
async def short_t35_vs_tail(dut):
    """A t3.5 override (60 us) shorter than the DE tail (200 ticks): the TX_DONE only comes when DE is low again, the next frame is
    requested at once and DE falls between the two frames; the second frame has its own lead."""
    b = await new_bench(dut, lead=20, tail=200)
    dut.t35_ovr.value = 60
    await ClockCycles(dut.clk, 20)
    chars_all = []
    for k in range(2):
        data = [rb() for _ in range(3)]
        t_send, done, i0 = await b.frame(data, True)
        assert int(dut.de.value) == 0, f"frame {k}: TX_DONE while DE is still on"
        chars = b.decode_tx(t_send)
        b.check_wire(chars, with_crc(data), f"frame {k}")
        chars_all.append((t_send, chars))
        await ClockCycles(dut.clk, 4)                          # the FSM returns to IDLE
    rises, falls = b.log.times("de", 1), b.log.times("de", 0)
    assert len(rises) == 2 and len(falls) == 2 and falls[0] < rises[1], f"DE edges: rises {rises}, falls {falls}"
    for (t_send, chars), t_r, t_f in zip(chars_all, rises, falls):
        assert (chars[0].start - t_r) >= 19.9 * b.tick_ps, f"lead of {(chars[0].start - t_r) / b.tick_ps:.1f} ticks"
        assert (t_f - chars[-1].end) >= 199 * b.tick_ps, f"tail of {(t_f - chars[-1].end) / b.tick_ps:.1f} ticks"
    dut.t35_ovr.value = 0
    await b.settle()
