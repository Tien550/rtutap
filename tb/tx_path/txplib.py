"""Driver, monitors and checkers for the tx_path testbenches (runs inside the cocotb process).

Environment: CLK_HZ, BAUD (one baud per cell), MODE (smoke = Icarus cross-check, fast = everyday, full = whole matrix).

The bench drives the CPU side (FIFO writes and commands at falling clock edges, so the DUT samples them at the next rising edge), a
remote node on the modelled bus (asynchronous to the clock, random sub-clock phase) and fault injection on the receive side (echo
flipped or muted). Edge logs (common/edgelog.py) record the pins; characters are decoded from the txd edges by sampling at bit
centres, independently of the DUT's tick grid. Events come from the merged event stream (frame_detector > tx_path).
"""

import bisect
import os
import random

import cocotb
from cocotb.triggers import ClockCycles, Edge, Event, FallingEdge, First, ReadOnly, RisingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time

from common.baud import baud_inc
from common.crc import crc16
from common.edgelog import EdgeLog
from common.uartlib import (  # noqa: F401  (re-exported for the tests)
    ALL_COMBOS, CLK_HZ, MODE, PAR_EVEN, PAR_NONE, PAR_ODD, PERIOD_PS, SMOKE, cfg_word, char_bits, char_levels, combo_name, parity_bit,
)

BAUD = int(os.environ.get("BAUD", "115200"))
P = PERIOD_PS
HALF = P // 2
US_PS = PERIOD_PS * CLK_HZ / 1e6
SNIFF, ADAPTER, LOOPBACK, RESERVED = 0, 1, 2, 3
TYPE_NAMES = {1: "SOF", 2: "BYTE", 3: "EOF", 4: "OVERFLOW", 5: "TS_ROLLOVER", 6: "TX_DONE"}
F_COLLISION, F_ECHO_MISSING, F_ABORTED, F_BACKED_OFF = 1, 2, 4, 8
WATCH = ["de", "de_core", "txd", "own_tx", "bus_idle", "tx_busy", "tx_char_done"]


class Ev:
    def __init__(self, word, t_ps):
        self.word, self.t_ps = word, t_ps
        self.type = word >> 60
        self.flags = (word >> 52) & 0xFF
        self.aux = (word >> 40) & 0xFFF
        self.ts = word & ((1 << 40) - 1)

    def __repr__(self):
        return f"{TYPE_NAMES.get(self.type, self.type)}(flags={self.flags:#04x} aux={self.aux:#x} ts={self.ts} @{self.t_ps / 1e6:.3f}us)"


class Char:
    def __init__(self, byte, start, end, par_ok=True, stop_ok=True):
        self.byte, self.start, self.end, self.par_ok, self.stop_ok = byte, start, end, par_ok, stop_ok

    def __repr__(self):
        return f"Char({self.byte:#04x}@{self.start / 1e6:.2f}us)"


def rb():
    return random.randrange(256)


async def timed(trigger, limit_ps=None, what="edge"):
    """Wait for a trigger with a limit: a mutant that never produces the edge must fail the test, not hang the simulation."""
    limit = limit_ps or int((2000 + 600 * 11) * 1e12 / BAUD)
    try:
        await with_timeout(trigger, limit, "ps")
    except Exception:
        raise AssertionError(f"timeout waiting for {what} ({limit / 1e9:.1f} ms)") from None


def with_crc(data):
    c = crc16(data)
    return list(data) + [c & 0xFF, c >> 8]


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.events = []
        self._waiters = []
        self.origin_ps = 0
        self.par, self.stop2 = PAR_NONE, 0
        self.baud = BAUD
        self.log = None
        self.lead, self.tail = 1, 0

    # ---- setup ----------------------------------------------------------------------------------------------------------------
    async def setup(self, mode=ADAPTER, do_reset=True, par=PAR_NONE, stop2=0, baud=None, lead=1, tail=0, echo_check=1):
        d = self.dut
        for n in ("wr_en", "wr_data", "cmd_send", "cmd_append_crc", "cmd_abort", "cmd_flush", "echo_flip", "echo_mute", "grant_hold",
                  "t15_ovr", "t35_ovr", "baud_inc", "line_cfg"):
            getattr(d, n).value = 0
        d.remote_rxd.value = 1
        d.echo_delay.value = 1
        d.mode.value = mode
        d.echo_check.value = echo_check
        d.rst.value = 1 if do_reset else 0
        await RisingEdge(d.clk)
        self.log = EdgeLog(d, WATCH)
        cocotb.start_soon(self._mon_events())
        self.set_line(baud or BAUD, par, stop2)
        self.set_de(lead, tail)
        if do_reset:
            await self.reset()

    async def reset(self, cycles=3):
        d = self.dut
        await FallingEdge(d.clk)
        d.rst.value = 1
        await ClockCycles(d.clk, cycles)
        await FallingEdge(d.clk)
        d.rst.value = 0
        self.origin_ps = get_sim_time("ps") + HALF
        await ClockCycles(d.clk, 2)

    def set_line(self, baud, par, stop2):
        self.baud, self.par, self.stop2 = baud, par, stop2
        self.dut.baud_inc.value = baud_inc(CLK_HZ, baud)
        self.dut.line_cfg.value = cfg_word(par, stop2)

    def set_de(self, lead, tail):
        self.lead, self.tail = lead, tail
        self.dut.de_lead.value = lead
        self.dut.de_tail.value = tail

    @property
    def bit_ps(self):
        return CLK_HZ / self.baud * P

    @property
    def tick_ps(self):
        return self.bit_ps / 16

    @property
    def cb(self):
        return char_bits(self.par, self.stop2)

    @property
    def char_ps(self):
        return self.cb * self.bit_ps

    def fixed(self):
        return self.baud > 19200 * 1.0078

    def t35_ps(self):
        return 1750 * US_PS if self.fixed() else 3.5 * self.cb * self.bit_ps

    def t15_ps(self):
        return 750 * US_PS if self.fixed() else 1.5 * self.cb * self.bit_ps

    # ---- events ---------------------------------------------------------------------------------------------------------------
    async def _mon_events(self):
        d = self.dut
        cur = None
        while True:
            await First(RisingEdge(d.ev_valid), FallingEdge(d.ev_valid), Edge(d.ev_word))
            await ReadOnly()
            t = get_sim_time("ps")
            if not (d.ev_valid.value.is_resolvable and d.ev_word.value.is_resolvable):
                continue
            v, w = int(d.ev_valid.value), int(d.ev_word.value)
            if cur is not None and (not v or w != cur[0]):
                cur = None
            if v and cur is None:
                cur = (w, t)
                self.events.append(Ev(w, t))
                for pred, ev in list(self._waiters):
                    if pred(self.events):
                        ev.set()
                        self._waiters.remove((pred, ev))

    async def wait_until(self, pred, timeout_ps, what):
        """Wait until pred(self.events) is true (checked now and after every new event)."""
        if pred(self.events):
            return
        ev = Event()
        self._waiters.append((pred, ev))
        await First(ev.wait(), Timer(int(timeout_ps), "ps"))
        if not ev.is_set():
            self._waiters = [w for w in self._waiters if w[1] is not ev]
            raise AssertionError(f"timeout waiting for {what}: events so far {self.events[-6:]}")
        await Timer(1, "ps")                    # the event was set from the ReadOnly phase: leave it before the caller drives anything

    async def wait_event(self, typ, start, timeout_ps, what=None):
        """Wait for the first event of type `typ` at index >= start; returns it."""
        await self.wait_until(lambda evs: any(e.type == typ for e in evs[start:]), timeout_ps,
                              what or f"{TYPE_NAMES[typ]} event after #{start}")
        return next(e for e in self.events[start:] if e.type == typ)

    # ---- CPU side -------------------------------------------------------------------------------------------------------------
    async def fall(self):
        await FallingEdge(self.dut.clk)
        return get_sim_time("ps")

    async def write(self, data, gap=None):
        d = self.dut
        for x in data:
            await FallingEdge(d.clk)
            d.wr_en.value = 1
            d.wr_data.value = x
            if gap:
                n = gap()
                if n:
                    await FallingEdge(d.clk)
                    d.wr_en.value = 0
                    await ClockCycles(d.clk, n)
        await FallingEdge(d.clk)
        d.wr_en.value = 0

    async def pulse(self, name, **extra):
        """Raise `name` (and the extra inputs) for one clock; returns the sampling edge."""
        d = self.dut
        await FallingEdge(d.clk)
        getattr(d, name).value = 1
        for k, v in extra.items():
            getattr(d, k).value = v
        t = get_sim_time("ps") + HALF
        await FallingEdge(d.clk)
        getattr(d, name).value = 0
        for k in extra:
            getattr(d, k).value = 0
        return t

    async def send(self, append=False):
        return await self.pulse("cmd_send", cmd_append_crc=int(append))

    async def abort(self):
        return await self.pulse("cmd_abort")

    async def flush(self):
        return await self.pulse("cmd_flush")

    def done_timeout(self, nbytes):
        return (nbytes + 4) * (self.char_ps + self.tick_ps) + 3 * self.t35_ps() + (self.lead + self.tail) * self.tick_ps + 200 * P

    async def frame(self, data, append=False, gap=None, timeout_ps=None):
        """Write the bytes, send, wait for the TX_DONE. Returns (t_send, done event, index of the first event of this frame)."""
        start = len(self.events)
        await self.write(data, gap)
        t_send = await self.send(append)
        done = await self.wait_event(6, start, timeout_ps or self.done_timeout(len(data) + 2) + 2 * self.t35_ps(), "TX_DONE")
        return t_send, done, start

    async def warm(self):
        """After a reset: wait until bus_idle rises (the cold-start silence of t3.5 has passed)."""
        if not int(self.dut.bus_idle.value):
            await First(RisingEdge(self.dut.bus_idle), Timer(int(3 * self.t35_ps() + 100 * P), "ps"))
        assert int(self.dut.bus_idle.value), "bus_idle never rose after the reset"
        await ClockCycles(self.dut.clk, 4)

    async def settle(self, extra_bits=2.0):
        """Let the detector close the frame: t3.5 plus a margin."""
        await Timer(int(self.t35_ps() + extra_bits * self.bit_ps + 40 * P), "ps")

    async def drain(self):
        """Wait until our own frame has been closed by the detector (bus_idle high again)."""
        if not int(self.dut.bus_idle.value):
            await First(RisingEdge(self.dut.bus_idle), Timer(int(3 * self.t35_ps() + 400 * self.bit_ps), "ps"))
        await ClockCycles(self.dut.clk, 6)

    # ---- the remote node ------------------------------------------------------------------------------------------------------
    async def remote(self, data, gap_bits=0.0, par=None, stop2=None, bad_parity=(), stop_low=(), phase=None):
        """Drive remote_rxd with characters of `data` (idle gap_bits between them; callable or number). Returns
        [(start_ps, end_ps)] in absolute sim time. rxd is asynchronous to the clock: a random sub-clock phase is added."""
        d = self.dut
        par = self.par if par is None else par
        stop2 = self.stop2 if stop2 is None else stop2
        bit = self.bit_ps
        segs, t, chars = [], 0.0, []
        for i, x in enumerate(data):
            g = gap_bits() if callable(gap_bits) else gap_bits
            if i and g:
                segs.append((g * bit, 1))
                t += g * bit
            lv = char_levels(x, par, stop2, bad_parity=i in bad_parity, stop_low=stop_low if i == len(data) - 1 else ())
            chars.append((t, t + len(lv) * bit))
            segs += [(bit, v) for v in lv]
            t += len(lv) * bit
        await Timer(1 + (int(random.uniform(0, P)) if phase is None else phase), "ps")
        t0 = get_sim_time("ps")
        acc, done = 0.0, 0
        for dur, level in segs + [(0, 1)]:
            d.remote_rxd.value = level
            acc += dur
            n = round(acc) - done
            if n > 0:
                await Timer(n, "ps")
                done += n
        return [(round(t0 + a), round(t0 + b)) for a, b in chars]

    async def remote_low(self, ps):
        d = self.dut
        d.remote_rxd.value = 0
        await Timer(int(ps), "ps")
        d.remote_rxd.value = 1

    # ---- decoding -------------------------------------------------------------------------------------------------------------
    def decode_tx(self, t0=0, par=None, stop2=None):
        """Characters on txd with start edge >= t0, decoded by sampling at bit centres from each start edge."""
        par = self.par if par is None else par
        stop2 = self.stop2 if stop2 is None else stop2
        nb = char_bits(par, stop2)
        bit = self.bit_ps
        out, cursor = [], t0 - 1
        for t, v in self.log.log["txd"][1:]:
            if v != 0 or t <= cursor:
                continue
            bits = [self.log.at("txd", t + (k + 0.5) * bit) for k in range(nb)]
            data = sum(bits[1 + i] << i for i in range(8))
            par_ok = (bits[9] == parity_bit(data, par)) if par else True
            stop_ok = all(x == 1 for x in bits[9 + (1 if par else 0):])
            out.append(Char(data, t, t + nb * bit, par_ok, stop_ok))
            cursor = t + (nb - 0.5) * bit
        return out

    def check_wire(self, chars, want, what):
        got = [c.byte for c in chars]
        assert got == list(want), f"{what}: wire bytes {[hex(x) for x in got]}, expected {[hex(x) for x in want]}"
        assert all(c.par_ok and c.stop_ok for c in chars), f"{what}: parity / stop bit errors on the wire"
        for a, c in zip(chars, chars[1:]):
            gap = c.start - a.end
            assert 0.85 * self.tick_ps <= gap <= 1.15 * self.tick_ps + 3 * P, \
                f"{what}: {gap / self.tick_ps:.2f} ticks between consecutive characters (expected one)"

    # ---- checks on the pins ---------------------------------------------------------------------------------------------------
    def pin_edges(self, name, value, t0, t1=None):
        return [t for t in self.log.times(name, value) if t >= t0 and (t1 is None or t <= t1)]

    def check_de_window(self, chars, t_start, what):
        """DE pin high from before the first start bit to after the last character; high for every character; the on-time is bounded."""
        rises = self.pin_edges("de", 1, t_start - P)
        assert rises, f"{what}: DE never rose"
        t_r = rises[0]
        assert t_r < chars[0].start, f"{what}: DE rose at {t_r}, after the first start bit at {chars[0].start}"
        falls = [t for t in self.log.times("de", 0) if t > chars[-1].end - 2 * P]
        assert falls, f"{what}: DE never fell"
        t_f = falls[0]
        assert t_f >= chars[-1].end, f"{what}: DE fell before the end of the last stop bit"
        assert t_f - chars[-1].end <= (self.tail + 1) * self.tick_ps + 4 * P, \
            f"{what}: DE fell {(t_f - chars[-1].end) / self.tick_ps:.2f} ticks after the last character, tail {self.tail}"
        assert not [t for t in self.log.times("de", 0) if t_r < t < t_f], f"{what}: DE glitched low inside the frame"
        bound = len(chars) * (self.char_ps + 1.5 * self.tick_ps) + (self.lead + 3) * self.tick_ps + (self.tail + 1) * self.tick_ps + 20 * P
        assert t_f - t_r <= bound, f"{what}: DE on for {(t_f - t_r) / 1e6:.1f} us, bound {bound / 1e6:.1f} us"
        return t_r, t_f

    def check_pins_continuity(self, what, t0=0):
        """Whenever the character engine is busy or txd is low, the internal DE is high (checked after every event)."""
        lg = self.log
        ts = sorted({t for n in ("tx_busy", "txd", "de_core") for t, _ in lg.log[n][1:] if t >= t0})
        for t in ts:
            if (lg.at("tx_busy", t) or lg.at("txd", t) == 0) and not lg.at("de_core", t):
                raise AssertionError(f"{what}: DE low at {t} ps while busy={lg.at('tx_busy', t)} txd={lg.at('txd', t)}")

    def check_pin_gate(self, what, adapter_windows=()):
        """The DE pin is 0 except inside the given [t0, t1] windows (ADAPTER mode)."""
        for t in self.log.times("de", 1):
            assert any(a <= t <= b for a, b in adapter_windows), f"{what}: DE pin rose at {t} ps outside ADAPTER mode"

    # ---- checks on the event stream -------------------------------------------------------------------------------------------
    def check_our_frame_events(self, evs, wire, what, crc_ok=True, own=True, expect_eof=True):
        """evs = events of one frame we sent: SOF, BYTE(own_tx)..., TX_DONE, EOF."""
        types = [e.type for e in evs]
        n = len(wire)
        want = [1] + [2] * n + [6] + ([3] if expect_eof else [])
        assert types == want, f"{what}: event types {types}, expected {want}: {evs[:5]}"
        for e, x in zip(evs[1:1 + n], wire):
            assert e.aux == x and bool(e.flags & 0x10) == own and not (e.flags & 0x0F), f"{what}: BYTE event {e}, expected data {x:#04x} own_tx={own}"
        if expect_eof:
            eof = evs[-1]
            assert eof.aux == n and bool(eof.flags & 1) == crc_ok, f"{what}: EOF {eof}, expected count {n} crc_ok {crc_ok}"
            bad = eof.flags & ~0x01 & ~(0x10 if n < 4 else 0) & ~(0x20 if n > 256 else 0)
            assert not bad, f"{what}: unexpected EOF flags {eof.flags:#04x}"

    def check_done(self, ev, aux, flags, chars, what):
        assert ev.flags == flags, f"{what}: TX_DONE flags {ev.flags:#04x}, expected {flags:#04x}: {ev}"
        assert ev.aux == aux, f"{what}: TX_DONE aux {ev.aux}, expected {aux}: {ev}"
        if chars:
            want = (chars[-1].end - self.origin_ps) / US_PS
            tol = 1.5 + 4 * P / 1e6
            assert abs(ev.ts - want) <= tol, f"{what}: TX_DONE timestamp {ev.ts} us, end of the last stop bit {want:.2f} us (+- {tol:.2f})"

    def clear(self):
        self.events.clear()
        self.log.clear()


def declared_regs_of(scope_path):
    from common.regs import declared_regs
    return declared_regs(scope_path)
