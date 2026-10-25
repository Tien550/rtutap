"""Driver, monitors and checkers for the frame_detector testbenches (runs inside the cocotb process).

Environment: CLK_HZ, BAUD (one baud per cell), MODE (smoke = Icarus cross-check, fast = everyday, full = whole matrix / volume).

Two layers of checking (docs/frame_detector.md):
  * stream model (`model_events` + `compare`): the bus model knows every character's true start/end time; the expected SOF /
    BYTE / EOF stream is derived from the SPEC rules with the true gap and compared with tolerance bands (tick16 / us
    quantization, synchronizer latency). A gap inside a threshold's uncertainty band is a test bug and raises.
  * exact oracle (`gap_counts`): from the observed tick16 / tick_us / valid pulses and the driven edge times it computes the
    exact number of ticks the detector must have counted in the gap, hence the exact new-frame / violation decision. This is
    what pins >= vs >, the 24 / 56 factors, the 7-tick char_end offset and the EOF-vs-start-edge race.
"""

import bisect
import os
import random

import cocotb
from cocotb.triggers import Edge, FallingEdge, First, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

from common.baud import baud_inc
from common.cocotb_util import clock_period_ps
from common.crc import crc16
from common.uartlib import ALL_COMBOS, PAR_EVEN, PAR_NONE, PAR_ODD, cfg_word, char_bits, char_levels, combo_name  # noqa: F401

CLK_HZ = int(os.environ["CLK_HZ"])
BAUD = int(os.environ.get("BAUD", "115200"))
MODE = os.environ.get("MODE", "fast")
SMOKE, FULL = MODE == "smoke", MODE == "full"
PERIOD_PS = clock_period_ps(CLK_HZ)
US_PS = PERIOD_PS * CLK_HZ / 1e6       # what one timestamp us lasts in this bench (the clock period is rounded to an even ps)
TS_W = int(os.environ.get("TS_W", "40"))
FIXED = BAUD > 19200 * 1.0078          # fixed 750 / 1750 us timings (rtl: baud_inc > inc(19200) * (1 + 1/128))

# default parity / stop combos: N1, E1, O2 give cb = 10, 11, 12 (all three threshold sets)
COMBOS3 = [(PAR_NONE, 0), (PAR_EVEN, 0), (PAR_ODD, 1)]
COMBOS = [(PAR_EVEN, 0)] if SMOKE else ALL_COMBOS if FULL else COMBOS3

TYPE_NAMES = {1: "SOF", 2: "BYTE", 3: "EOF", 4: "OVERFLOW", 5: "TS_ROLLOVER", 6: "TX_DONE"}


def clk_edge_after(t_ps, phase):
    """First rising clock edge strictly after t_ps (edges at phase + k * PERIOD_PS)."""
    return phase + (int((t_ps - phase) // PERIOD_PS) + 1) * PERIOD_PS


class Ev:
    def __init__(self, word, t_ps, idle=None, pend=None):
        self.word, self.t_ps = word, t_ps
        self.idle = idle          # bus_idle in the clock the event is valid
        self.pend = pend          # a TS_ROLLOVER event was waiting for the grant in that clock (collision)
        self.type = word >> 60
        self.flags = (word >> 52) & 0xFF
        self.aux = (word >> 40) & 0xFFF
        self.ts = word & ((1 << 40) - 1)

    def __repr__(self):
        return f"{TYPE_NAMES.get(self.type, self.type)}(flags={self.flags:#04x} aux={self.aux:#x} ts={self.ts} @{self.t_ps / 1e6:.3f}us)"


class Ch:
    """One character the bus model drove (times in absolute sim ps once the script ran)."""
    def __init__(self, byte, start, end, release, par_err=False, frm_err=False, brk=False, own=False, par=0, stop2=0):
        self.byte, self.start, self.end, self.release = byte, start, end, release
        self.par_err, self.frm_err, self.brk, self.own = par_err, frm_err, brk, own
        self.par, self.stop2 = par, stop2

    @property
    def cb(self):
        return char_bits(self.par, self.stop2)


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.events = []             # Ev, every valid clock of the merged stream
        self.width_bad = []          # events that lasted more than one clock
        self.llow_rises = []         # sim time of every line_low_long rising edge
        self.llow_falls = []
        self.idle_at_valid = []      # bus_idle in the clock where uart_rx's valid is high (must be 0)
        self.start_t = []            # start_edge rising times
        self.t16, self.tus, self.t_valid = [], [], []     # oracle traces (only while tracing)
        self._trace_tasks = []
        self.origin_ps = 0           # sim time the timestamp counter started (reset release)
        self.phase = 0               # a rising clock edge is at phase + k * PERIOD_PS
        self.baud = BAUD
        self.par, self.stop2 = PAR_EVEN, 0
        self.ovr15 = self.ovr35 = 0
        self.play_t0 = None
        self._ev_waiters = []

    # ---- setup -------------------------------------------------------------------------------------------------------
    async def setup(self, do_reset=True, rxd=1, reset_cycles=3):
        d = self.dut
        d.rxd.value = rxd
        d.line_cfg.value = 0
        d.baud_inc.value = 0
        d.t15_ovr.value = 0
        d.t35_ovr.value = 0
        d.own_tx.value = 0
        d.ev_dropped.value = 0
        d.grant_hold.value = 0
        d.rst.value = 1 if do_reset else 0
        cocotb.start_soon(self._mon_events())
        cocotb.start_soon(self._mon_llow())
        cocotb.start_soon(self._mon_start())
        cocotb.start_soon(self._mon_valid_idle())
        await RisingEdge(d.clk)
        self.phase = get_sim_time("ps") % PERIOD_PS
        if do_reset:
            await self.reset(reset_cycles)

    async def reset(self, cycles=3):
        d = self.dut
        d.rst.value = 1
        for _ in range(cycles):
            await RisingEdge(d.clk)
        d.rst.value = 0
        self.origin_ps = get_sim_time("ps")      # the counter starts with the next edge

    async def pulse_reset(self, cycles=3):
        """Assert rst now (any phase), release after `cycles` clocks; the timestamp counter restarts at the release."""
        d = self.dut
        d.rst.value = 1
        for _ in range(cycles):
            await RisingEdge(d.clk)
        d.rst.value = 0
        self.origin_ps = get_sim_time("ps")

    def set_line(self, baud, par, stop2):
        self.baud, self.par, self.stop2 = baud, par, stop2
        self.dut.baud_inc.value = baud_inc(CLK_HZ, baud)
        self.dut.line_cfg.value = cfg_word(par, stop2)

    def set_overrides(self, o15=0, o35=0):
        self.ovr15, self.ovr35 = o15, o35
        self.dut.t15_ovr.value = o15
        self.dut.t35_ovr.value = o35

    @property
    def bit_ps(self):
        return 1e12 / self.baud

    @property
    def tick_ps(self):
        return self.bit_ps / 16

    @property
    def cb(self):
        return char_bits(self.par, self.stop2)

    def fixed(self, baud=None):
        return (baud or self.baud) > 19200 * 1.0078

    def count_thresholds(self, cb=None):
        """The detector's thresholds as counts: ((unit15, T15), (unit35, T35)) with unit "t16" (tick16) or "us"."""
        cb = cb or self.cb
        t15 = ("us", self.ovr15) if self.ovr15 else ("us", 750) if self.fixed() else ("t16", 24 * cb)
        t35 = ("us", self.ovr35) if self.ovr35 else ("us", 1750) if self.fixed() else ("t16", 56 * cb)
        return t15, t35

    def thresholds(self, cb=None, baud=None, o15=None, o35=None):
        """(T15_ps, T35_ps, band_ps): the true thresholds of the SPEC for the current config and the half-width of their
        uncertainty band (quantization to the counting unit plus synchronizer / char_end latency)."""
        cb = cb or self.cb
        baud = baud or self.baud
        o15 = self.ovr15 if o15 is None else o15
        o35 = self.ovr35 if o35 is None else o35
        bit = 1e12 / baud
        unit_char = bit / 16 * 2 + 8 * PERIOD_PS         # tick16 quantization (twice: char_end and edge) + latencies
        unit_us = 2e6 + bit / 16 + 8 * PERIOD_PS           # char_end is on the tick16 grid: the us counters inherit its 1/16 bit
        t15, b15 = ((o15 * 1e6, unit_us) if o15 else (750e6, unit_us) if self.fixed(baud) else (1.5 * cb * bit, unit_char))
        t35, b35 = ((o35 * 1e6, unit_us) if o35 else (1750e6, unit_us) if self.fixed(baud) else (3.5 * cb * bit, unit_char))
        return t15, t35, max(b15, b35)

    # ---- monitors ----------------------------------------------------------------------------------------------------
    async def _mon_events(self):
        d = self.dut
        cur = None                                   # (word, t_start) of the event being valid
        while True:
            await First(RisingEdge(d.ev_valid), FallingEdge(d.ev_valid), Edge(d.ev_word))
            await ReadOnly()
            t = get_sim_time("ps")
            if not (d.ev_valid.value.is_resolvable and d.ev_word.value.is_resolvable):
                continue
            v, w = int(d.ev_valid.value), int(d.ev_word.value)
            if cur is not None and (not v or w != cur[0]):
                if t - cur[1] != PERIOD_PS:
                    self.width_bad.append(f"{Ev(cur[0], cur[1])} valid for {(t - cur[1]) / PERIOD_PS:.1f} clocks")
                cur = None
            if v and cur is None:
                cur = (w, t)
                try:
                    pend = int(d.u_ts.pend.value)
                except Exception:       # a simulator without hierarchical access
                    pend = None
                self.events.append(Ev(w, t, idle=int(d.bus_idle.value), pend=pend))
                for n, ev in list(self._ev_waiters):
                    if len(self.events) >= n:
                        ev.set()
                        self._ev_waiters.remove((n, ev))

    async def _mon_llow(self):
        d = self.dut
        while True:
            await Edge(d.line_low_long)
            if not d.line_low_long.value.is_resolvable:
                continue
            (self.llow_rises if int(d.line_low_long.value) else self.llow_falls).append(get_sim_time("ps"))

    async def _mon_valid_idle(self):
        d = self.dut
        while True:
            await RisingEdge(d.valid)
            await ReadOnly()
            if d.bus_idle.value.is_resolvable:
                self.idle_at_valid.append(int(d.bus_idle.value))

    async def _mon_start(self):
        d = self.dut
        while True:
            await RisingEdge(d.start_edge)
            self.start_t.append(get_sim_time("ps"))

    async def wait_events(self, n, timeout_ps=None):
        """Return when at least n events have been seen since clear(); AssertionError after the timeout (default 60 character
        times: a mutant that suppresses events must fail the test, not hang the simulation)."""
        if len(self.events) >= n:
            return
        ev = cocotb.triggers.Event()
        self._ev_waiters.append((n, ev))
        await First(ev.wait(), Timer(int(timeout_ps or 60 * self.cb * self.bit_ps), "ps"))
        if not ev.is_set():
            self._ev_waiters.remove((n, ev))
            raise AssertionError(f"timeout waiting for event #{n}: {len(self.events)} events seen")

    def clear(self):
        self.events.clear()
        self.width_bad.clear()
        self.idle_at_valid.clear()
        self.llow_rises.clear()
        self.llow_falls.clear()
        self.start_t.clear()
        self.t16.clear()
        self.tus.clear()
        self.t_valid.clear()

    def trace_on(self):
        """Record tick16 / tick_us / valid rising times (for the exact oracle). Costs one Python wake-up per tick."""
        d = self.dut

        async def rec(sig, lst):
            while True:
                await RisingEdge(sig)
                lst.append(get_sim_time("ps"))

        self._trace_tasks = [cocotb.start_soon(rec(d.tick16, self.t16)), cocotb.start_soon(rec(d.tick_us, self.tus)),
                             cocotb.start_soon(rec(d.valid, self.t_valid))]

    def trace_off(self):
        for t in self._trace_tasks:
            t.cancel()
        self._trace_tasks = []

    # ---- exact oracle ------------------------------------------------------------------------------------------------
    def gap_counts(self, valid_t, fall_t, late=False):
        """(g16, gus): the number of tick16 / tick_us the detector counted between the end of the character whose valid became
        visible at valid_t and the next character's falling edge at fall_t.
        char_end = the 7th tick16 visible at or after valid_t (valid is sampled by the edge one clock later, together with a
        tick16 of the same clock, which is tick #1). Counted: ticks visible after that one and up to e1, where e1 is the first
        clock edge after the falling edge (the synchronizer then needs one more edge, rxd_s, to stop the counters).
        late=True: the counters stop one clock later (registered enable, Phase 4.1). That is the count the violation decision (t1.5) sees, because
        it is taken at start_edge, one clock after the EOF decision (t3.5), which needs ~busy and so only sees the count up to e1."""
        i = bisect.bisect_left(self.t16, valid_t)
        assert i + 7 <= len(self.t16), "oracle: not enough tick16 samples after valid (trace started late?)"
        t_k7 = self.t16[i + 6]
        e1 = clk_edge_after(fall_t, self.phase) + (PERIOD_PS if late else 0)
        t_k7 += PERIOD_PS                # registered enable: the counters resume one clock later, a tick visible in the first armed clock is not counted
        g16 = bisect.bisect_right(self.t16, e1) - bisect.bisect_right(self.t16, t_k7)
        gus = bisect.bisect_right(self.tus, e1) - bisect.bisect_right(self.tus, t_k7)
        return g16, max(gus, 0)

    # ---- driving -----------------------------------------------------------------------------------------------------
    async def play(self, segs, tail_ps=0):
        """Drive segments (duration_ps, level, tag[, side]) on rxd. tag "S" marks the falling edge of a character's start bit.
        side = {signal_name: value} is applied at the start of the segment. Returns the absolute start time of the first
        segment; a random sub-clock phase is added (rxd is asynchronous to clk). Ends after tail_ps of idle high."""
        d = self.dut
        await Timer(1 + int(random.uniform(0, PERIOD_PS)), "ps")
        t0 = self.play_t0 = get_sim_time("ps")
        acc, done = 0.0, 0
        for seg in list(segs) + [(tail_ps, 1, "")]:
            dur, level, tag = seg[:3]
            d.rxd.value = level
            if len(seg) > 3 and seg[3]:
                for name, val in seg[3].items():
                    getattr(d, name).value = val
            acc += dur
            n = round(acc) - done
            if n > 0:
                await Timer(n, "ps")
                done += n
        return t0


class Script:
    """Builds a waveform and the list of characters it contains, with true times relative to the play start."""
    def __init__(self, b, bit_ps=None, par=None, stop2=None):
        self.b = b
        self.bit_ps = bit_ps or b.bit_ps
        self.par = b.par if par is None else par
        self.stop2 = b.stop2 if stop2 is None else stop2
        self.segs, self.chars, self.glitches = [], [], []
        self.t = 0.0

    @property
    def cb(self):
        return char_bits(self.par, self.stop2)

    def idle(self, ps, side=None):
        self.segs.append((ps, 1, "", side))
        self.t += ps
        return self

    def idle_bits(self, bits, side=None):
        return self.idle(bits * self.bit_ps, side)

    def char(self, byte, bad_parity=False, stop_low=(), own=None, par=None, stop2=None, side=None, bit_ps=None):
        par = self.par if par is None else par
        stop2 = self.stop2 if stop2 is None else stop2
        bit = bit_ps or self.bit_ps
        lv = char_levels(byte, par, stop2, bad_parity=bad_parity, stop_low=stop_low)
        start = self.t
        for i, level in enumerate(lv):
            s = side if i == 0 else None
            if own is not None:       # own_tx is set with the start bit, inverted one bit later, then back to 0: only its value
                s = (dict(s or {}, own_tx=int(own)) if i == 0 else {"own_tx": 1 - int(own)} if i == 1 else # at start_edge counts
                     {"own_tx": 0} if i == 2 else s)
            self.segs.append((bit, level, "S" if i == 0 else "", s))
        n = len(lv)
        self.t += n * bit
        self.chars.append(Ch(byte, start, start + n * bit, start + n * bit, par_err=bad_parity and par != 0,
                             frm_err=bool(stop_low), own=bool(own), par=par, stop2=stop2))
        return self

    def brk(self, low_ps, side=None):
        """Line held low for low_ps (>= one character): one BYTE 0x00 with framing_err + break; the line is released at the end."""
        start, cb = self.t, self.cb
        assert low_ps >= cb * self.bit_ps
        self.segs.append((low_ps, 0, "S", side))
        self.t += low_ps
        self.chars.append(Ch(0, start, start + cb * self.bit_ps, start + low_ps, frm_err=True, brk=True, par=self.par, stop2=self.stop2))
        return self

    def glitch(self, width_ps):
        self.glitches.append(self.t)
        self.segs.append((width_ps, 0, "G"))
        self.t += width_ps
        return self

    def frame(self, data, gap_bits=lambda: 0, **kw):
        """Characters of `data` separated by gap_bits() idle bits (callable or number)."""
        for i, x in enumerate(data):
            g = gap_bits() if callable(gap_bits) else gap_bits
            if i and g:
                self.idle_bits(g)
            self.char(x, **kw)
        return self

    async def run(self, tail_ps=None):
        """Play it; returns self with absolute times in self.chars. tail_ps default: the silence a final EOF needs."""
        b = self.b
        if tail_ps is None:
            _, t35, band = b.thresholds(cb=self.cb)
            tail_ps = t35 + band + 40 * PERIOD_PS + 2 * self.bit_ps
        b.play_t0 = None
        t0 = await b.play(self.segs, tail_ps)
        for c in self.chars:
            c.start, c.end, c.release = (round(t0 + v) for v in (c.start, c.end, c.release))
        self.glitches = [round(t0 + v) for v in self.glitches]
        self.t0 = t0
        return self


# ---- stream model -------------------------------------------------------------------------------------------------------
class TestBug(AssertionError):
    pass


def model_events(b, chars, final_eof=True, ovf_frames=(), decisions=None):
    """Expected SOF / BYTE / EOF events for the driven characters, derived from the SPEC with true times. The gap before a
    character is judged with the thresholds of the character before it (config is latched per character).
    decisions: optional list, one (new_frame, violation) per character j >= 1 (index j - 1), replacing the judgement by true
    time (used with the exact oracle); the EOF emission time is then not checked.
    Returns a list of dicts: type, flags, aux, ts_ps (true time) and, for EOF, t_emit (expected emission time) and t_band."""
    out, frame = [], None
    nframe = 0
    for j, c in enumerate(chars):
        t15, t35, band = b.thresholds(cb=chars[j - 1].cb if j else c.cb)
        new = frame is None
        viol = False
        if frame is not None:
            prev = chars[j - 1]
            if decisions is not None:
                new, viol = decisions[j - 1]
            else:
                gap = c.start - max(prev.end, prev.release)
                if abs(gap - t35) <= band or (gap < t35 - band and abs(gap - t15) <= band):
                    raise TestBug(f"char {j}: gap {gap / 1e6:.2f} us is inside a threshold uncertainty band (T15 {t15 / 1e6:.2f}, "
                                  f"T35 {t35 / 1e6:.2f}, band {band / 1e6:.2f} us)")
                new = gap >= t35
                viol = (not new) and gap > t15
            if new:
                out.append(_eof(b, frame, chars[j - 1], ovf_frames, nframe, exact=decisions is not None))
                frame = None
                nframe += 1
        if frame is None:
            frame = dict(n=0, par=False, frm=False, gv=False, data=[])
            out.append(dict(type=1, flags=0, aux=0, ts_ps=c.start, tol_ps=0))
        frame["n"] += 1
        frame["par"] |= c.par_err
        frame["frm"] |= c.frm_err
        frame["gv"] |= viol
        frame["data"].append(c.byte)
        flags = int(c.par_err) | int(c.frm_err) << 1 | int(c.brk) << 2 | int(viol) << 3 | int(c.own) << 4
        out.append(dict(type=2, flags=flags, aux=c.byte, ts_ps=c.start, tol_ps=0))
    if frame is not None and final_eof:
        out.append(_eof(b, frame, chars[-1], ovf_frames, nframe, exact=decisions is not None))
    return out


def _eof(b, frame, last, ovf_frames, nframe, exact=False):
    n = frame["n"]
    crc_ok = crc16(frame["data"]) == 0
    flags = (int(crc_ok) | int(frame["par"]) << 1 | int(frame["frm"]) << 2 | int(frame["gv"]) << 3 | int(n < 4) << 4
             | int(n > 256) << 5 | int(nframe in ovf_frames) << 6)
    t15, t35, band = b.thresholds(cb=last.cb)
    return dict(type=3, flags=flags, aux=min(n, 4095), ts_ps=last.end,
                t_emit=None if exact else max(last.end, last.release) + t35, t_band=band)


def compare(b, what, got, exp, ts_check=True, timing=True, prefix=False, eof_late_ps=0, eof_min_late_ps=0, eof_idle=False,
            llow_ok=False, eof_ts_extra_ps=0):
    """Compare the DUT's SOF/BYTE/EOF events with model_events(): types, flags, aux exactly; timestamps within the
    quantization tolerances (ts_check); EOF emission time within its band, up to eof_late_ps later (timing); non-decreasing
    timestamps; bus_idle low on every SOF / BYTE (and high on every EOF if eof_idle); every event one clock wide.
    prefix: the DUT's events are the first len(got) of exp (the test stopped, e.g. by a reset, before the rest)."""
    got = [e for e in got if e.type != 5]
    if prefix:
        exp = exp[:len(got)]
    kinds = lambda xs: [(x.type if isinstance(x, Ev) else x["type"]) for x in xs]
    if kinds(got) != kinds(exp):
        i = next((k for k, (g, e) in enumerate(zip(kinds(got), kinds(exp))) if g != e), min(len(got), len(exp)))
        raise AssertionError(f"{what}: event types differ at #{i}: got {got[max(0, i - 2):i + 3]}, expected "
                             f"{[(TYPE_NAMES[x['type']], hex(x['flags']), x['aux']) for x in exp[max(0, i - 2):i + 3]]}"
                             f" ({len(got)} got, {len(exp)} expected)")
    last_ts = 0
    ts_tol_us = 2 + 6 * PERIOD_PS / 1e6
    for k, (g, e) in enumerate(zip(got, exp)):
        assert g.flags == e["flags"] and g.aux == e["aux"], \
            f"{what}: event #{k} {g}: expected flags {e['flags']:#04x} aux {e['aux']:#x} ({TYPE_NAMES[e['type']]})"
        if g.type != 3:
            assert g.idle == 0, f"{what}: event #{k} {g}: bus_idle high while a frame is being received"
        elif eof_idle:
            assert g.idle == 1, f"{what}: event #{k} {g}: bus_idle low at EOF"
        if ts_check and timing:
            want = (e["ts_ps"] - b.origin_ps) / US_PS
            tol = ts_tol_us + (b.tick_ps + 3 * PERIOD_PS + eof_ts_extra_ps) / 1e6 * (g.type == 3)
            assert abs(g.ts - want) <= tol, f"{what}: event #{k} {g}: timestamp {g.ts} us, expected {want:.2f} +- {tol:.2f} us"
            assert g.ts >= last_ts, f"{what}: event #{k} {g}: timestamp goes backwards ({last_ts} -> {g.ts})"
            last_ts = g.ts
        if timing and g.type == 3 and e["t_emit"] is not None:
            slack = e["t_band"] + 4 * PERIOD_PS
            low = eof_min_late_ps if eof_min_late_ps else -slack
            assert low <= g.t_ps - e["t_emit"] <= slack + eof_late_ps, \
                f"{what}: EOF emitted at {g.t_ps / 1e6:.2f} us, expected {e['t_emit'] / 1e6:.2f} ({low / 1e6:+.2f} .. +{(slack + eof_late_ps) / 1e6:.2f}) us"
    assert not b.width_bad, f"{what}: event valid for more than one clock: {b.width_bad[:3]}"
    assert not any(b.idle_at_valid), f"{what}: bus_idle was high in a clock where uart_rx's valid is high"
    if not llow_ok:
        assert not b.llow_rises, f"{what}: line_low_long rose during normal traffic"


def random_frame(n, good_crc=True):
    body = bytes(random.randrange(256) for _ in range(max(n - 2, 0)))
    if n >= 3 and good_crc:
        c = crc16(body)
        return list(body) + [c & 0xFF, c >> 8]
    return list(body) + [random.randrange(256) for _ in range(n - len(body))]


def declared_regs(path):
    """Names of every `reg` / `output reg` declared in a Verilog file (for the power-up-without-reset test)."""
    import re
    from pathlib import Path
    text = re.sub(r"//[^\n]*", "", (Path(__file__).resolve().parents[2] / path).read_text())
    names = set()
    kw = "output|input|inout|wire|reg|localparam|parameter|integer"
    for m in re.finditer(rf"\breg\b\s*(?:\[[^\]]*\]\s*)?(\w+(?:\s*,\s*(?!(?:{kw})\b)\w+)*)", text):
        names.update(n.strip() for n in m.group(1).split(","))
    return names
