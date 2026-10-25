"""Bus master for the register block (rtl/regs.v, docs/registers.md) and the reference event decoder helpers (runs inside the cocotb process).

Timing (docs/registers.md): the DUT samples we / re / addr / wdata at a rising clock edge R0. For a read, `ready` is low between R0 and R1, rdata is valid from R1 on
and the master completes at R2; the next transaction may be sampled at R3 at the earliest. The master drives at falling edges, so a transaction occupies
F0 (drive), F1 (release), F2 (sample rdata, ready high), F3 (return; the next transaction may be driven here).
"""

import cocotb
from cocotb.triggers import FallingEdge, Lock

# register word indexes (offset / 4)
VERSION, CLK_HZ, CTRL, BAUD_CFG, LINE_CFG, TIMING, DE_TIMING, STATUS = 0, 1, 2, 3, 4, 5, 6, 7
EVENT_LO, EVENT_HI, RES_0x28, DROP_COUNT, TX_FIFO, TX_CTRL, TS_LO, TS_HI = 8, 9, 10, 11, 12, 13, 14, 15

# CTRL bits
RUN, MODE_SHIFT, ECHO_OFF, IRQ_EV_EN, IRQ_FLT_EN = 1 << 0, 1, 1 << 3, 1 << 4, 1 << 5
MODE_SNIFF, MODE_ADAPTER, MODE_LOOPBACK, MODE_RESERVED = 0, 1, 2, 3
# TX_CTRL bits
TX_SEND, TX_APPEND, TX_ABORT, TX_FLUSH = 1, 2, 4, 8


def ctrl(run=0, mode=MODE_SNIFF, echo_off=0, irq_ev=0, irq_flt=0):
    return run | (mode << MODE_SHIFT) | (ECHO_OFF if echo_off else 0) | (IRQ_EV_EN if irq_ev else 0) | (IRQ_FLT_EN if irq_flt else 0)


class RegBus:
    def __init__(self, dut):
        self.dut = dut
        self.n_reads = 0
        self.lock = Lock()              # several coroutines (an event collector and the test) may use the bus: one transaction at a time

    def idle(self):
        d = self.dut
        d.we.value = 0
        d.re.value = 0
        d.addr.value = 0
        d.wdata.value = 0

    async def write(self, idx, value):
        async with self.lock:
            await self._write(idx, value)

    async def _write(self, idx, value):
        d = self.dut
        await FallingEdge(d.clk)                 # F0
        d.addr.value = idx
        d.wdata.value = value
        d.we.value = 1
        await FallingEdge(d.clk)                 # F1
        d.we.value = 0
        await FallingEdge(d.clk)                 # F2: a write needs no wait, but keep the same 3-clock rhythm as a read

    async def read(self, idx):
        async with self.lock:
            return await self._read(idx)

    async def _read(self, idx):
        d = self.dut
        await FallingEdge(d.clk)                 # F0
        d.addr.value = idx
        d.re.value = 1
        await FallingEdge(d.clk)                 # F1: between R0 and R1: ready must be low
        d.re.value = 0
        assert int(d.ready.value) == 0, f"read of register {idx}: ready not low in the wait cycle"
        await FallingEdge(d.clk)                 # F2: ready high again, rdata valid
        assert int(d.ready.value) == 1, f"read of register {idx}: ready still low after one wait state"
        v = int(d.rdata.value)
        self.n_reads += 1
        return v

    async def read_event(self):
        async with self.lock:
            lo = await self._read(EVENT_LO)
            hi = await self._read(EVENT_HI)
        return (hi << 32) | lo

    async def read_ts(self):
        async with self.lock:
            lo = await self._read(TS_LO)
            hi = await self._read(TS_HI)
        return (hi << 32) | lo

    async def status(self):
        return await self.read(STATUS)

    async def drain_events(self, limit=3000):
        """Read events until STATUS.ev_nonempty is 0. Returns the 64-bit words."""
        out = []
        for _ in range(limit):
            if not (await self.status()) & 1:
                break
            out.append(await self.read_event())
        else:
            raise AssertionError("event FIFO never ran empty")
        return out
