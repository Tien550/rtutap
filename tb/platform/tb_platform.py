"""cocotb tests of the AG32 platform wrapper (rtutap_platform_ip: reference ahb2apb bridge + rtutap_core + reset synchronizer + pins; docs/phase7a_plan.md).
An AHB master model plays the CPU (everything the firmware does goes through 32-bit AHB accesses at 0x60000000 + 4 * register); the pins are checked
independently: rs485_txd is decoded as an 8E1 UART, rs485_de must stay 0 in every clock of every test (the firmware never selects ADAPTER in Phase 7a).
Event words are decoded with the reference decoder (common/evdecode.py).
"""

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


async def start(dut):
    """reset, idle inputs, pin watchdogs. Returns (cpu, txd_bytes)."""
    cpu = Cpu(dut)
    cpu.idle()
    dut.rs485_rxd.value = 1
    dut.resetn.value = 0
    await ClockCycles(dut.clk, 6)
    dut.resetn.value = 1
    await ClockCycles(dut.clk, 6)
    txd = []
    cocotb.start_soon(pin_watchdog(dut))
    cocotb.start_soon(txd_decoder(dut, txd))
    return cpu, txd


async def pin_watchdog(dut):
    while True:
        await RisingEdge(dut.clk)
        assert int(dut.rs485_de.value) == 0, "rs485_de went high (the Phase 7a firmware never selects ADAPTER)"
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
    assert bytes(txd) == append_crc(req) + append_crc(resp) + bad, "rs485_txd carries other bytes than the register writes"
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
