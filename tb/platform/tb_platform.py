"""cocotb tests of the AG32 platform wrapper (rtutap_platform_ip: reference ahb2apb bridge + rtutap_core + reset synchronizer + pins; docs/phase7a_plan.md).
An AHB master model plays the CPU (everything the firmware does goes through 32-bit AHB accesses at 0x60000000 + 4 * register); the pins are checked
independently: rs485_txd must idle high (the loop is internal), rs485_de must stay 0 in every clock of every test (the firmware never selects ADAPTER in Phase 7a).
Event words are decoded with the reference decoder (common/evdecode.py).
"""

import os

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

from common.baud import baud_inc
from common.crc import append_crc
from common.evdecode import decode_stream, events_of, frames_of
from common.regbus import (
    BAUD_CFG, CLK_HZ as R_CLK_HZ, CTRL, DE_TIMING, DROP_COUNT, EVENT_HI, EVENT_LO, LINE_CFG, MODE_LOOPBACK, MODE_SNIFF, STATUS, TIMING, TS_LO,
    TX_APPEND, TX_CTRL, TX_FIFO, TX_SEND, VERSION, ctrl,
)
from common.uartlib import char_levels

CLK_HZ = 100_000_000
BAUD = 115200                          # the firmware runs 9600; a faster bus keeps the simulation short, the wrapper does not care
CLKS_PER_BIT = CLK_HZ // BAUD
BASE = 0x60000000


class Cpu:
    """AHB master (one slave, hready = the slave's hreadyout). Drives at falling edges; hwdata is held until the data phase has completed (the bridge passes it to pwdata)."""

    def __init__(self, dut):
        self.dut = dut

    def idle(self):
        d = self.dut
        d.htrans.value = 0
        d.hwrite.value = 0
        d.haddr.value = 0
        d.hsize.value = 2
        d.hburst.value = 0
        d.hwdata.value = 0

    async def _xfer(self, idx, write, wdata=0):
        d = self.dut
        await FallingEdge(d.clk)
        assert int(d.hreadyout.value) == 1, "bridge busy at the start of a transfer"
        d.htrans.value = 2
        d.haddr.value = BASE + 4 * idx
        d.hwrite.value = 1 if write else 0
        await FallingEdge(d.clk)
        d.htrans.value = 0
        d.hwdata.value = wdata
        for _ in range(60):
            if int(d.hreadyout.value) == 1:
                assert int(d.hresp.value) == 0, "AHB error response"
                return int(d.hrdata.value)
            await FallingEdge(d.clk)
        raise AssertionError(f"register {idx}: hreadyout never came back (bridge / pready stuck)")

    async def write(self, idx, value):
        await self._xfer(idx, True, value)

    async def read(self, idx):
        return await self._xfer(idx, False)

    async def read_event(self):
        lo = await self.read(EVENT_LO)
        hi = await self.read(EVENT_HI)
        return (hi << 32) | lo

    async def drain(self, limit=2000):
        out = []
        for _ in range(limit):
            if not (await self.read(STATUS)) & 1:
                return out
            out.append(await self.read_event())
        raise AssertionError("event FIFO never ran empty")


async def start(dut, adapter=False):
    """reset, idle inputs, pin watchdogs (adapter=True: no idle-level watchdog on TXD / DE, the test checks them itself). Returns (cpu, txd_bytes)."""
    cpu = Cpu(dut)
    cpu.idle()
    dut.rs485_rxd.value = 1
    dut.mode_sw.value = 0                     # switch position 00 = software control (CTRL.mode); the pins have their own test
    dut.sw2.value = 1
    dut.resetn.value = 0
    await ClockCycles(dut.clk, 6)
    dut.resetn.value = 1
    await ClockCycles(dut.clk, 6 if os.environ.get("REAL") == "1" else 80)      # the test build debounces 3 ticks of 15 clocks
    txd = []
    if not adapter:
        cocotb.start_soon(pin_watchdog(dut))
    cocotb.start_soon(txd_decoder(dut, txd))
    return cpu, txd


async def pin_watchdog(dut):
    while True:
        await RisingEdge(dut.clk)
        assert int(dut.rs485_de.value) == 0, "rs485_de went high (the Phase 7a firmware never selects ADAPTER)"
        assert int(dut.rs485_txd.value) == 1, "rs485_txd left its idle level (the platform tests never select ADAPTER)"
        assert int(dut.slave_hready.value) == 1, "slave_ahb_hready must be driven 1 (P&R rejects a constant 0)"
        assert int(dut.local_int.value) & 0xC == 0, "local_int[3:2] must stay 0"


async def txd_decoder(dut, out):
    """8E1 UART decoder on rs485_txd at BAUD: appends the byte of every good character."""
    while True:
        await FallingEdge(dut.rs485_txd)
        await ClockCycles(dut.clk, CLKS_PER_BIT + CLKS_PER_BIT // 2)     # centre of data bit 0
        bits = []
        for _ in range(9):                                               # 8 data + parity
            bits.append(int(dut.rs485_txd.value))
            await ClockCycles(dut.clk, CLKS_PER_BIT)
        stop = int(dut.rs485_txd.value)
        b = sum(v << i for i, v in enumerate(bits[:8]))
        assert stop == 1, "stop bit low on rs485_txd"
        assert bits[8] == bin(b).count("1") & 1, "even parity wrong on rs485_txd"
        out.append(b)


async def configure(cpu, mode, irq_ev=0, irq_flt=0):
    await cpu.write(CTRL, 0)
    await cpu.write(BAUD_CFG, baud_inc(CLK_HZ, BAUD))
    await cpu.write(LINE_CFG, 1)                       # 8E1
    await cpu.write(TIMING, 0)
    await cpu.write(DE_TIMING, 0x1010)
    await cpu.write(CTRL, ctrl(run=1, mode=mode, irq_ev=irq_ev, irq_flt=irq_flt))


async def send(cpu, data, append=True):
    for b in data:
        await cpu.write(TX_FIFO, b)
    await cpu.write(TX_CTRL, TX_SEND | (TX_APPEND if append else 0))


async def wait_tx_done(cpu, limit_us=40000):
    """poll like the firmware until a TX_DONE event was seen; returns all event words read"""
    words = []
    for _ in range(limit_us // 50):
        words += await cpu.drain()
        if any(w >> 60 == 6 for w in words):
            return words
        await ClockCycles(cpu.dut.clk, 5000)
    raise AssertionError("no TX_DONE")


async def idle_us(dut, us):
    await ClockCycles(dut.clk, us * CLK_HZ // 1_000_000)


async def drive_frame(dut, data, gap_after_us=0):
    """the remote node on rs485_rxd: 8E1 characters back to back"""
    for b in data:
        for lv in char_levels(b, 1, 0):
            dut.rs485_rxd.value = lv
            await ClockCycles(dut.clk, CLKS_PER_BIT)
    dut.rs485_rxd.value = 1
    await idle_us(dut, gap_after_us)


@cocotb.test()
async def ahb_register_access(dut):
    cpu, _ = await start(dut)
    assert await cpu.read(VERSION) == 0x00010001
    assert await cpu.read(R_CLK_HZ) == CLK_HZ
    assert await cpu.read(CTRL) == 0
    await cpu.write(CTRL, ctrl(run=1, mode=MODE_SNIFF))
    assert await cpu.read(CTRL) == 1
    await cpu.write(LINE_CFG, 5)
    assert await cpu.read(LINE_CFG) == 5
    await cpu.write(LINE_CFG, 1)
    st = await cpu.read(STATUS)
    assert st & (1 << 20), "STATUS.run not set"
    assert st & 1 == 0, "events in the FIFO after reset"
    # the timestamp counter advances (TS_LO read twice, 500 clocks = 5 us apart)
    t0 = await cpu.read(TS_LO)
    await ClockCycles(dut.clk, 500)
    t1 = await cpu.read(TS_LO)
    assert 3 <= (t1 - t0) & 0xFFFFFFFF <= 12, (t0, t1)
    # the asynchronous resetn returns everything to its reset value
    await cpu.write(CTRL, ctrl(run=1, mode=MODE_LOOPBACK, irq_ev=1))
    dut.resetn.value = 0
    await ClockCycles(dut.clk, 4)
    dut.resetn.value = 1
    await ClockCycles(dut.clk, 6)
    assert await cpu.read(CTRL) == 0, "CTRL not cleared by resetn"
    assert await cpu.read(VERSION) == 0x00010001


@cocotb.test()
async def loopback_request_response(dut):
    """what the firmware does (at 115200 here instead of 9600): LOOPBACK, request (+CRC), response (+CRC), a frame with a wrong CRC; the TXD pin is decoded independently"""
    cpu, txd = await start(dut)
    await configure(cpu, MODE_LOOPBACK)
    await idle_us(dut, 3000)                                    # cold-start silence
    req = bytes([1, 3, 0, 0, 0, 1])
    resp = bytes([1, 3, 2, 0x12, 0x34])
    bad = bytes([1, 3, 2, 0x12, 0x34, 0xDE, 0xAD])
    assert append_crc(req).hex() == "010300000001840a"
    words = []
    await send(cpu, req)
    words += await wait_tx_done(cpu)
    await idle_us(dut, 2000)
    await send(cpu, resp)
    words += await wait_tx_done(cpu)
    await idle_us(dut, 2000)
    await send(cpu, bad, append=False)
    words += await wait_tx_done(cpu)
    await idle_us(dut, 3000)
    words += await cpu.drain()
    items, open_frame = decode_stream(words)
    assert open_frame is None
    frames = frames_of(items)
    assert [f.data for f in frames] == [append_crc(req), append_crc(resp), bad]
    assert [f.crc_ok for f in frames] == [True, True, False]
    assert all(f.own for f in frames), "loopback frames must carry own_tx on every character"
    done = events_of(items, 6)
    assert [d.aux for d in done] == [8, 7, 7] and all(d.flags == 0 for d in done)
    assert txd == [], "the TXD pin must idle high in LOOPBACK (the frames stay inside: the own_tx events above carry the bytes)"
    assert 1900 <= frames[1].sof.ts - frames[0].eof.ts <= 5000, "request -> response gap"
    assert await cpu.read(DROP_COUNT) == 0


@cocotb.test()
async def sniff_rx_pin_irq_and_line_low(dut):
    """SNIFF: a frame on the RX pin is received, nothing is transmitted, the interrupts reach local_int[1:0], line_low_long follows the pin"""
    cpu, txd = await start(dut)
    await configure(cpu, MODE_SNIFF, irq_ev=1, irq_flt=1)
    await idle_us(dut, 3000)
    assert int(dut.local_int.value) == 0, "local_int active with an empty FIFO"
    frame = append_crc(bytes([0x11, 0x03, 0x00, 0x6B, 0x00, 0x03]))
    await drive_frame(dut, frame, gap_after_us=3000)
    assert int(dut.local_int.value) == 1, "local_int[0] must follow irq_ev_en & ev_nonempty"
    words = await cpu.drain()
    items, _ = decode_stream(words)
    frames = frames_of(items)
    assert len(frames) == 1 and frames[0].data == frame and frames[0].crc_ok and not frames[0].own
    assert int(dut.local_int.value) == 0
    assert txd == [], "SNIFF must not transmit"
    # RX line held low for > t3.5: line_low_long and irq[1]; released: both cleared
    dut.rs485_rxd.value = 0
    await idle_us(dut, 4000)
    assert (await cpu.read(STATUS)) & 4, "line_low_long not set with the RX pin low"
    assert int(dut.local_int.value) & 2, "local_int[1] (fault) must follow line_low_long"
    dut.rs485_rxd.value = 1
    await idle_us(dut, 1000)
    assert not (await cpu.read(STATUS)) & 4, "line_low_long not cleared after the pin went high"
    assert int(dut.local_int.value) & 2 == 0
    await idle_us(dut, 4000)                                    # the held-low line was one break character: a frame of 0x00 with framing_err + break
    items, _ = decode_stream(await cpu.drain())
    frames = frames_of(items)
    assert len(frames) == 1 and frames[0].data == b"\x00" and frames[0].byte_flags[0] & 0x06 == 0x06, frames
    await idle_us(dut, 5000)                                    # RX idle: no spurious frame
    assert (await cpu.read(STATUS)) & 1 == 0


@cocotb.test()
async def led_register_platform_window(dut):
    """platform window (address bit 6): write-only LED register 0x60000040, [3:0] -> led pins; the core never sees those accesses; reset value 0"""
    cpu, _ = await start(dut)
    assert int(dut.led.value) == 0, "LED pins must be low after reset"
    for v in (0x1, 0x2, 0x4, 0x8, 0x5, 0xA, 0xF, 0x0):
        await cpu.write(16, v)                                  # 0x40
        assert int(dut.led.value) == v, (v, int(dut.led.value))
    await cpu.write(16, 0xFFFFFFF6)                             # only bits [3:0] count
    assert int(dut.led.value) == 0x6
    # the aliases of core registers in the platform window must not reach the core: CTRL (index 2 + 16), BAUD_CFG, TX_FIFO, TX_CTRL
    await cpu.write(18, 0xFFFFFFFF)
    assert await cpu.read(CTRL) == 0, "a write in the platform window reached CTRL"
    await cpu.write(CTRL, ctrl(run=1, mode=MODE_LOOPBACK))
    await cpu.write(16 + 12, 0x55)                              # TX_FIFO alias
    await cpu.write(16 + 13, TX_SEND)                           # TX_CTRL alias
    await idle_us(dut, 500)
    assert (await cpu.read(STATUS)) >> 11 & 0x1FF == 0, "a platform-window write reached the TX FIFO"
    assert int(dut.led.value) == 0x1, "the whole platform window is the LED register: the last write (TX_SEND alias = 1) sets it"
    # a core register write must not touch the LEDs
    await cpu.write(16, 0x9)
    await cpu.write(LINE_CFG, 1)
    assert int(dut.led.value) == 0x9, "a core write changed the LEDs"
    # an asynchronous reset clears the LEDs
    dut.resetn.value = 0
    await ClockCycles(dut.clk, 4)
    dut.resetn.value = 1
    await ClockCycles(dut.clk, 6)
    assert int(dut.led.value) == 0


def st_fields(st):
    return dict(sw_db=(st >> 21) & 3, applied=(st >> 23) & 3, pending=(st >> 25) & 1, btn=(st >> 26) & 1)


@cocotb.test()
async def mode_switch_pins_and_button(dut):
    """PIN_21 / PIN_22 reach mode_ctrl ({PIN_22, PIN_21}: 11 SNIFF, 01 ADAPTER, 10 LOOPBACK, 00 software) and SW2 reaches STATUS[26]; the TX / DE pins stay idle (no send in ADAPTER)"""
    if os.environ.get("REAL") == "1":
        return
    cpu, txd = await start(dut)
    await cpu.write(CTRL, ctrl(run=1, mode=MODE_LOOPBACK))
    await ClockCycles(dut.clk, 120)
    assert st_fields(await cpu.read(STATUS)) == dict(sw_db=0, applied=2, pending=0, btn=0)
    for pins, want in ((0b11, 0), (0b10, 2), (0b01, 1), (0b00, 2), (0b01, 1), (0b10, 2), (0b11, 0)):
        dut.mode_sw.value = pins
        await ClockCycles(dut.clk, 120)
        f = st_fields(await cpu.read(STATUS))
        assert f == dict(sw_db=pins, applied=want, pending=0, btn=0), f"pins {pins:02b}: {f}"
    dut.sw2.value = 0
    await ClockCycles(dut.clk, 8)
    assert st_fields(await cpu.read(STATUS))["btn"] == 1
    dut.sw2.value = 1
    await ClockCycles(dut.clk, 8)
    assert st_fields(await cpu.read(STATUS))["btn"] == 0
    assert int(dut.rs485_txd.value) == 1 and txd == []


@cocotb.test()
async def real_debounce_default(dut):
    """REAL=1 only (the wrapper's own DEBOUNCE_CLKS = 20 ms at 100 MHz): after reset the switch value is 11 and becomes 00 (the pins) after 20 ms (123 ticks of 163.8 us), not before 19.5 ms"""
    if os.environ.get("REAL") != "1":
        return
    cpu, _ = await start(dut)
    assert st_fields(await cpu.read(STATUS))["sw_db"] == 3
    await ClockCycles(dut.clk, 1_950_000)
    assert st_fields(await cpu.read(STATUS))["sw_db"] == 3, "debounce shorter than 19.5 ms"
    await ClockCycles(dut.clk, 100_000)
    assert st_fields(await cpu.read(STATUS))["sw_db"] == 0, "debounce longer than 20.5 ms"


@cocotb.test()
async def debounce_parameters_reach_mode_ctrl(dut):
    """the wrapper's MODE_PRE_BITS / MODE_DEB_TICKS reach mode_ctrl: with 4 prescaler bits (15 clocks) and 3 ticks a switch change is accepted 34 .. 51 clocks after the pin change,
    for every phase of the prescaler (sampled on the debounced value inside the core every clock)"""
    if os.environ.get("REAL") == "1":
        return
    cpu, _ = await start(dut)
    sw_db = dut.dbg_sw_db
    for phase in range(15):
        dut.mode_sw.value = 0b11
        await ClockCycles(dut.clk, 120)
        assert int(sw_db.value) == 0b11
        await ClockCycles(dut.clk, phase)
        dut.mode_sw.value = 0b10
        n = 0
        while int(sw_db.value) != 0b10:
            await RisingEdge(dut.clk)
            n += 1
            assert n < 200, "no change after 200 clocks"
        assert 33 <= n <= 52, f"phase {phase}: the switch was accepted after {n} clocks, expected 34 .. 51 (3 ticks of 15 clocks)"
        dut.mode_sw.value = 0b00
        await ClockCycles(dut.clk, 120)


@cocotb.test()
async def platform_window_reads_do_not_reach_core(dut):
    """a read in the platform window (address bit 6) must not act on the core: the alias of EVENT_HI (0x64) would pop an event"""
    cpu, _ = await start(dut)
    await configure(cpu, MODE_LOOPBACK)
    await idle_us(dut, 3000)
    await send(cpu, bytes([1, 3, 0, 0, 0, 1]))
    for _ in range(200):
        await ClockCycles(dut.clk, 2000)
        if (await cpu.read(STATUS)) & 1 and (await cpu.read(STATUS)) >> 4 & 7 == 0:
            break
    await idle_us(dut, 3000)
    for _ in range(40):
        await cpu.read(16 + 9)                                 # alias of EVENT_HI in the platform window
    assert (await cpu.read(STATUS)) & 1, "reads in the platform window popped the events"
    words = await cpu.drain()
    items, _open = decode_stream(words)
    assert [f.data for f in frames_of(items)] == [append_crc(bytes([1, 3, 0, 0, 0, 1]))] and len(events_of(items, 6)) == 1, items


@cocotb.test()
async def adapter_frame_through_the_window(dut):
    """ADAPTER by the switch pins, the firmware's register sequence through the AHB window (flush, 8 bytes with the real AHB write pace, send without CRC append): the pins show ONE DE pulse and
    the 8 bytes back to back (bench bug of 2026-10-26: 7 pulses of one byte each and the last byte missing); DE_TIMING 1 / 1 tick16"""
    if os.environ.get("REAL") == "1":
        return
    cpu, txd = await start(dut, adapter=True)
    await cpu.write(CTRL, 0)
    await cpu.write(BAUD_CFG, baud_inc(CLK_HZ, BAUD))
    await cpu.write(LINE_CFG, 1)
    await cpu.write(TIMING, 0)
    await cpu.write(DE_TIMING, (1 << 8) | 1)
    dut.mode_sw.value = 0b01
    await ClockCycles(dut.clk, 120)
    await cpu.write(CTRL, ctrl(run=1, mode=MODE_SNIFF) | 8)       # echo_off; CTRL.mode is ignored with a switch at 01
    await idle_us(dut, 3000)
    assert st_fields(await cpu.read(STATUS)) == dict(sw_db=1, applied=1, pending=0, btn=0)
    de_edges, tx_edges = [], []

    async def watch():
        last, last_tx = 0, 1
        while True:
            await RisingEdge(dut.clk)
            v, tv = int(dut.rs485_de.value), int(dut.rs485_txd.value)
            if v != last:
                de_edges.append((cocotb.utils.get_sim_time("ns"), v))
                last = v
            if tv != last_tx:
                tx_edges.append((cocotb.utils.get_sim_time("ns"), tv))
                last_tx = tv
    cocotb.start_soon(watch())
    body = bytes([1, 3, 0, 0, 0, 1, 0x84, 0x0A])
    await cpu.write(TX_CTRL, 8)                                   # flush
    for b in body:
        await cpu.write(TX_FIFO, b)
    await cpu.write(TX_CTRL, TX_SEND)
    words = await wait_tx_done(cpu)
    await idle_us(dut, 1000)
    assert bytes(txd) == body, f"TXD pin carried {bytes(txd).hex()}, written {body.hex()}"
    assert [v for _, v in de_edges] == [1, 0], f"DE edges {de_edges}: one pulse for the whole frame expected"
    items, _ = decode_stream(words)
    done = events_of(items, 6)
    assert len(done) == 1 and done[0].aux == 8 and done[0].flags == 0, done
    # lead: DE rise -> first start bit; tail: end of the last stop bit -> DE fall (1 tick16 = 1/16 bit = 542 ns at 115200 baud; the pins are sampled per clock, 10 ns)
    bit_ns = 1e9 / BAUD
    lead_ns = [t for t, v in tx_edges if v == 0][0] - de_edges[0][0]
    # the last stop bit ends at: the last start edge + 11 bits
    chars_start = []
    prev_end = 0
    for t, v in tx_edges:
        if v == 0 and t >= prev_end:
            chars_start.append(t)
            prev_end = t + 10.5 * bit_ns
    assert len(chars_start) == 8, f"{len(chars_start)} start edges"
    pitch = [b - a for a, b in zip(chars_start, chars_start[1:])]
    assert all(abs(p - 11.0625 * bit_ns) <= 30 for p in pitch), f"start-to-start {[round(p / bit_ns, 4) for p in pitch]} bit times (back to back = 11 bits + one tick16 = 11.0625, docs/tx_path.md)"
    tail_ns = de_edges[1][0] - (chars_start[-1] + 11 * bit_ns)
    assert 0.5 * bit_ns / 16 <= lead_ns <= 3 * bit_ns / 16 + 100, f"DE lead {lead_ns:.0f} ns = {lead_ns / bit_ns * 16:.2f} ticks16, programmed 1"
    assert 0 <= tail_ns <= 3 * bit_ns / 16 + 200, f"DE tail {tail_ns:.0f} ns = {tail_ns / bit_ns * 16:.2f} ticks16, programmed 1"
