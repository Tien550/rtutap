"""cocotb integration tests for rtutap_core (docs/rtutap_core.md). The CPU is a register-bus master (common/regbus.py): everything the firmware will do goes through
the registers of docs/registers.md. A Modbus bus model plays the remote node on a modelled RS-485 pair (core_top.v); the event stream is read through EVENT_LO / HI,
dumped to a file and decoded by the reference decoder (common/evdecode.py); the decoded frames must equal what the bus model sent.

Environment: CLK_HZ, BAUD, PAR (0 none, 1 even, 2 odd), STOP2, MODE (smoke = Icarus cross-check, fast, full).
"""

import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, First, RisingEdge, Timer
from cocotb.utils import get_sim_time

from common.baud import baud_inc
from common.cocotb_util import clock_period_ps
from common.crc import append_crc, crc16
from common.edgelog import EdgeLog
from common.evdecode import Ev, decode_stream, events_of, frames_of
from common.regbus import (
    BAUD_CFG, CLK_HZ as R_CLK_HZ, CTRL, DE_TIMING, DROP_COUNT, LINE_CFG, MODE_ADAPTER, MODE_LOOPBACK, MODE_RESERVED, MODE_SNIFF, STATUS, TIMING,
    TS_HI, TS_LO, TX_ABORT, TX_APPEND, TX_FIFO, TX_FLUSH, TX_CTRL, TX_SEND, VERSION, RegBus, ctrl,
)
from common.regs import zero_regs
from common.uartlib import cfg_word, char_bits, char_levels, report_dir

CLK_HZ = int(os.environ["CLK_HZ"])
BAUD = int(os.environ.get("BAUD", "9600"))
PAR = int(os.environ.get("PAR", "1"))
STOP2 = int(os.environ.get("STOP2", "0"))
MODE = os.environ.get("MODE", "fast")
SMOKE = MODE == "smoke"
P = clock_period_ps(CLK_HZ)
US_PS = P * CLK_HZ / 1e6
BIT_PS = CLK_HZ / BAUD * P
CB = char_bits(PAR, STOP2)
FIXED = BAUD > 19200 * 1.0078
T15_PS = 750 * US_PS if FIXED else 1.5 * CB * BIT_PS
T35_PS = 1750 * US_PS if FIXED else 3.5 * CB * BIT_PS
SLOW = BAUD <= 9600 and CLK_HZ >= 48_000_000       # cells that cost a lot of simulated time per character
TICK_US = BIT_PS / 16 / 1e6                         # one tick16 in us (the quantisation of char_end and of the thresholds)
TOL_US = 2 + 6 * P / 1e6                            # timestamp tolerance of a start-bit stamp (1 us counter + synchroniser latency)
EOF_TOL_US = TOL_US + TICK_US + 4 * P / 1e6 + 1     # the EOF stamp is quantised to the tick16 grid and captured a clock later


DEB = ((CLK_HZ // 50 + 8191) // 16383 + 1) * 16383          # clocks the mode switch debounce needs at most (DEB_TICKS ticks of 16383 clocks, 20 ms)
STATUS_CORE = 0x1FFFFF                      # STATUS bits [20:0] (bits [26:21] are the mode switch fields of Phase 7b)


def rb():
    return random.randrange(256)


class Script:
    """A waveform for the remote node and the characters it contains (times relative to the play start until play() converts them)."""
    def __init__(self):
        self.segs, self.chars, self.t = [], [], 0.0

    def idle(self, ps):
        self.segs.append((ps, 1))
        self.t += ps
        return self

    def idle_bits(self, bits):
        return self.idle(bits * BIT_PS)

    def char(self, byte, bad_parity=False, stop_low=False):
        lv = char_levels(byte, PAR, STOP2, bad_parity=bad_parity, stop_low=(STOP2,) if stop_low else ())
        start = self.t
        self.segs += [(BIT_PS, v) for v in lv]
        self.t += len(lv) * BIT_PS
        self.chars.append(dict(byte=byte, start=start, end=self.t, par=bad_parity and PAR != 0, frm=stop_low))
        return self

    def frame(self, data, gap_bits=0, bad_parity=(), stop_low=()):
        for i, x in enumerate(data):
            if i and gap_bits:
                self.idle_bits(gap_bits() if callable(gap_bits) else gap_bits)
            self.char(x, bad_parity=i in bad_parity, stop_low=i in stop_low)
        return self

    async def play(self, dut):
        """Drive remote_rxd (asynchronous to the clock: random sub-clock phase). Returns self with absolute times in the chars."""
        await Timer(1 + int(random.uniform(0, P)), "ps")
        t0 = get_sim_time("ps")
        acc, done = 0.0, 0
        for dur, level in self.segs:
            dut.remote_rxd.value = level
            acc += dur
            n = round(acc) - done
            if n > 0:
                await Timer(n, "ps")
                done += n
        dut.remote_rxd.value = 1
        for c in self.chars:
            c["start"], c["end"] = round(t0 + c["start"]), round(t0 + c["end"])
        return self


def expected_frames(chars, t15=None, t35=None):
    """Group the driven characters into frames (silence >= t3.5 splits) and derive the expected flags (thresholds default to the automatic ones)."""
    t15 = T15_PS if t15 is None else t15
    t35 = T35_PS if t35 is None else t35
    frames = []
    for c in chars:
        if frames and c["start"] - frames[-1]["chars"][-1]["end"] < t35:
            frames[-1]["chars"].append(c)
        else:
            frames.append(dict(chars=[c]))
    for f in frames:
        cs = f["chars"]
        f["data"] = bytes(c["byte"] for c in cs)
        f["start"], f["end"] = cs[0]["start"], cs[-1]["end"]
        f["crc_ok"] = crc16(f["data"]) == 0
        f["any_par"] = any(c["par"] for c in cs)
        f["any_frm"] = any(c["frm"] for c in cs)
        f["gv"] = [False] + [cs[i]["start"] - cs[i - 1]["end"] > t15 for i in range(1, len(cs))]
    return frames


def modbus_request(slave=None):
    slave = slave or random.randrange(1, 248)
    fc = random.choice([3, 4, 6, 16, 1])
    addr = random.randrange(0, 65536)
    if fc == 16:
        n = random.randrange(1, 3)
        body = [slave, fc, addr >> 8, addr & 255, 0, n, 2 * n] + [rb() for _ in range(2 * n)]
    elif fc == 6:
        body = [slave, fc, addr >> 8, addr & 255, rb(), rb()]
    else:
        body = [slave, fc, addr >> 8, addr & 255, 0, random.randrange(1, 3)]
    return body


def modbus_response(req):
    slave, fc = req[0], req[1]
    if fc in (1, 3, 4):
        n = req[5]
        nb = 2 * n if fc != 1 else 1
        return [slave, fc, nb] + [rb() for _ in range(nb)]
    return list(req[:6])


class Core:
    def __init__(self, dut):
        self.dut = dut
        self.bus = RegBus(dut)
        self.words = []
        self.items = None
        self._collect = False
        self.de_violations = []
        self.log = None

    async def boot(self, do_reset=True):
        d = self.dut
        self.bus.idle()
        d.remote_rxd.value = 1
        d.echo_delay.value = 1
        d.echo_flip.value = 0
        d.echo_mute.value = 0
        d.mode_sw.value = 0                      # switch position 00 = software control: CTRL.mode decides (the hardware switches have their own tests)
        d.sw2_pin.value = 1
        d.rst.value = 1 if do_reset else 0
        await FallingEdge(d.clk)
        self.log = EdgeLog(d, ["rs485_txd", "rs485_de", "line"])
        cocotb.start_soon(self._de_monitor())
        if do_reset:
            await ClockCycles(d.clk, 3)
            await FallingEdge(d.clk)
            d.rst.value = 0
            await ClockCycles(d.clk, DEB + 20)   # the mode switch debounce (20 ms) makes sw_db = 00 (switch position 00 = software control)

    async def _de_monitor(self):
        """The DE pin may only be high when the mode the core sees is ADAPTER (run = 1 and CTRL.mode = 01), at every clock."""
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            if int(d.rs485_de.value) and int(d.u_core.mode_eff.value) != 1:
                self.de_violations.append(get_sim_time("ps"))

    def baud_word(self, baud=None):
        return baud_inc(CLK_HZ, baud or BAUD)

    async def configure(self, par=None, stop2=None, baud=None, t15=0, t35=0, lead=1, tail=0):
        bus = self.bus
        await bus.write(LINE_CFG, cfg_word(PAR if par is None else par, STOP2 if stop2 is None else stop2))
        await bus.write(BAUD_CFG, self.baud_word(baud))
        await bus.write(TIMING, t15 | (t35 << 16))
        await bus.write(DE_TIMING, lead | (tail << 8))

    async def start(self, mode=MODE_SNIFF, echo_off=0, irq_ev=0, irq_flt=0, wait_idle=True, **cfg):
        await self.configure(**cfg)
        await self.bus.write(CTRL, ctrl(run=1, mode=mode, echo_off=echo_off, irq_ev=irq_ev, irq_flt=irq_flt))
        self.t_run = get_sim_time("ps")
        if wait_idle:
            await self.wait_bus_idle()

    async def wait_bus_idle(self, limit_t35=4):
        t0 = get_sim_time("ps")
        while not (await self.bus.status()) & 8:
            assert get_sim_time("ps") - t0 < limit_t35 * T35_PS + 400 * P, "bus_idle never rose after run"
            await ClockCycles(self.dut.clk, 40)
        return get_sim_time("ps") - t0

    # ---- event collection through the register interface ---------------------------------------------------------------------
    async def _collector(self, poll_clocks):
        while self._collect:
            n = 0
            while (await self.bus.status()) & 1:
                self.words.append(await self.bus.read_event())
                n += 1
                assert n < 3000, "the event FIFO never runs empty (pop broken?)"
            await ClockCycles(self.dut.clk, poll_clocks)

    def collect(self, poll_clocks=None):
        self._collect = True
        self._task = cocotb.start_soon(self._collector(poll_clocks or max(int(CLK_HZ / BAUD * 2), 60)))

    async def stop_collect(self):
        self._collect = False
        await self._task
        self.words.extend(await self.bus.drain_events())

    async def settle(self, extra=1.5):
        await Timer(int(T35_PS * extra + 40 * BIT_PS), "ps")

    def decode(self):
        self.items, rest = decode_stream(self.words)
        assert rest is None, f"stream ends inside a frame: {rest}"
        return self.items

    def dump(self, name):
        path = report_dir() / f"core_{name}_{CLK_HZ // 1000}kHz_{BAUD}.txt"
        path.write_text("\n".join(f"{w:016x}" for w in self.words) + "\n")
        return path


async def new_core(dut, do_reset=True):
    c = Core(dut)
    await c.boot(do_reset)
    return c


def compare_frames(items, exp, what, ts_offset=None, own=False):
    """Decoded frames vs the bus model's frames: data, flags, counts, timestamps within the quantisation. Returns the timestamp offset (events - true time)."""
    got = [x for x in frames_of(items) if x.own == own] if own is not None else frames_of(items)
    assert len(got) == len(exp), f"{what}: {len(got)} frames decoded, {len(exp)} sent: {got}"
    for k, (g, e) in enumerate(zip(got, exp)):
        w = f"{what} frame {k}"
        assert g.data == e["data"], f"{w}: data {g.data.hex()}, sent {e['data'].hex()}"
        assert g.crc_ok == e["crc_ok"], f"{w}: crc_ok {g.crc_ok}, expected {e['crc_ok']}"
        fl = g.eof.flags
        assert bool(fl & 2) == e["any_par"] and bool(fl & 4) == e["any_frm"], f"{w}: EOF error flags {fl:#04x}"
        assert bool(fl & 8) == any(e["gv"]), f"{w}: EOF gap_violation flag {fl:#04x}"
        assert bool(fl & 0x10) == (len(e["data"]) < 4) and not fl & 0x20 and not fl & 0x40, f"{w}: EOF flags {fl:#04x}"
        assert g.eof.aux == len(e["data"]), f"{w}: EOF count {g.eof.aux}"
        for i, c in enumerate(e["chars"]):
            bf = g.byte_flags[i]
            assert bool(bf & 1) == c["par"] and bool(bf & 2) == c["frm"] and bool(bf & 8) == e["gv"][i], f"{w} byte {i}: flags {bf:#04x}"
            assert not bf & 0x14 or own, f"{w} byte {i}: break / own_tx flag {bf:#04x}"
        off = g.sof.ts - e["start"] / US_PS
        if ts_offset is None:
            ts_offset = off
        assert abs(off - ts_offset) <= TOL_US, f"{w}: SOF timestamp {g.sof.ts} us, true start {e['start'] / US_PS:.2f} us + offset {ts_offset:.2f} (tolerance {TOL_US:.2f})"
        eof_want = e["end"] / US_PS + ts_offset
        assert abs(g.eof.ts - eof_want) <= EOF_TOL_US, f"{w}: EOF timestamp {g.eof.ts} us, expected {eof_want:.2f} +- {EOF_TOL_US:.2f}"
    return ts_offset


def decoded_ok_order(words):
    """Timestamps of SOF / BYTE / EOF / TX_DONE never go backwards by more than the TX_DONE-EOF difference (1 us + a tick)."""
    last = 0
    for w in words:
        e = Ev(w)
        if e.type in (1, 2, 3, 6, 4):
            assert e.ts >= last - EOF_TOL_US, f"timestamp goes backwards at {e}: {last} -> {e.ts}"
            last = max(last, e.ts)


# ---- tests ---------------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def registers_and_cold_start(dut):
    """Through the bus: VERSION, CLK_HZ; the core is held in reset until CTRL.run (no events, bus_idle 0, timestamp 0); after run the first bus_idle comes
    t3.5 later (cold start, measured with the configuration written before run); configuration read-back; STATUS.run."""
    c = await new_core(dut)
    bus = c.bus
    assert await bus.read(VERSION) == 0x00010001
    assert await bus.read(R_CLK_HZ) == CLK_HZ
    assert await bus.read(CTRL) == 0 and await bus.status() & STATUS_CORE == 0, "core not in its reset state"
    await ClockCycles(dut.clk, 50)
    assert await bus.read(TS_LO) == 0, "the timestamp runs while run = 0"
    await c.configure()
    assert await bus.status() & 8 == 0
    await bus.write(CTRL, ctrl(run=1))
    t_run = get_sim_time("ps")
    st = await bus.status()
    assert st & (1 << 20) and not st & 8, f"STATUS right after run: {st:#x}"
    waited = await c.wait_bus_idle()
    t_idle = get_sim_time("ps") - t_run
    assert T35_PS - 8 * BIT_PS / 16 - 200 * P <= t_idle <= T35_PS + 3 * (3 * P) * 40 + 600 * P, \
        f"bus_idle {t_idle / T35_PS:.3f} x t3.5 after run (waited {waited / T35_PS:.2f})"
    assert (await bus.read(CTRL)) == 1 and (await bus.read(LINE_CFG)) == cfg_word(PAR, STOP2)
    ts = await bus.read_ts()
    assert abs(ts - (get_sim_time("ps") - t_run) / US_PS) < 100 + 20 * P / US_PS * 40, f"timestamp {ts} us does not run from run"
    assert int(dut.rs485_de.value) == 0 and int(dut.rs485_txd.value) == 1
    assert not c.de_violations


@cocotb.test()
async def sniff_modbus_traffic(dut):
    """Realistic request / response transactions (random function codes, turnaround 1.2 .. 3 x t3.5, injected bad CRCs, parity errors, stop-bit errors, short frames
    and a gap violation): the events read through the registers decode to exactly the frames the bus model sent, with data, flags, counts, timestamps; the response
    time (response SOF - request EOF) matches. The event dump is written to the reports directory (docs/rtutap_core.md)."""
    c = await new_core(dut)
    await c.start(mode=MODE_SNIFF)
    c.collect()
    s = Script()
    n_tr = 3 if (SMOKE or SLOW) else 7
    s.idle(0.3 * T35_PS)
    kinds = []
    for k in range(n_tr):
        req = modbus_request()
        resp = modbus_response(req)
        kind = random.choice(["good", "good", "bad_crc", "parity", "framing", "gap", "short"]) if PAR or k % 2 else "good"
        if kind == "parity" and not PAR:
            kind = "bad_crc"
        kinds.append(kind)
        rq = append_crc(bytes(req))
        rs = append_crc(bytes(resp))
        gv_gap = lambda: 0.5 * (T15_PS + T35_PS) / BIT_PS
        if kind == "bad_crc":
            rs = rs[:-1] + bytes([rs[-1] ^ 0x40])
        s.frame(rq, gap_bits=lambda: random.choice([0, 0, 0.5, 1.0]))
        s.idle(T35_PS * random.uniform(1.25, 3.0))
        if kind == "parity":
            s.frame(rs, gap_bits=0, bad_parity=(random.randrange(len(rs)),))
        elif kind == "framing":
            s.frame(rs, gap_bits=0, stop_low=(len(rs) - 1,))
        elif kind == "gap":
            cut = random.randrange(2, len(rs) - 1)
            s.frame(rs[:cut], gap_bits=0)
            s.idle(0.5 * (T15_PS + T35_PS))
            s.frame(rs[cut:], gap_bits=0)
        elif kind == "short":
            s.frame(bytes([rq[0], rq[1], rb()]), gap_bits=0)
        else:
            s.frame(rs, gap_bits=0)
        s.idle(T35_PS * random.uniform(1.3, 3.5))
    await s.play(dut)
    await c.settle()
    await c.stop_collect()
    items = c.decode()
    exp = expected_frames(s.chars)
    off = compare_frames(items, exp, "sniff")
    decoded_ok_order(c.words)
    fr = frames_of(items)
    # response time of the request / response pairs: response SOF - request EOF equals the true turnaround within the quantisation
    for a, b, ea, eb in zip(fr, fr[1:], exp, exp[1:]):
        want = (eb["start"] - ea["end"]) / US_PS
        assert abs((b.sof.ts - a.eof.ts) - want) <= TOL_US + EOF_TOL_US, f"response time {b.sof.ts - a.eof.ts} us, true {want:.1f} us"
    c.dump("sniff")
    assert not events_of(c.items, 4) and not events_of(c.items, 6)
    assert not c.de_violations
    assert not c.log.times("rs485_de", 1) and not c.log.times("rs485_txd", 0), "pin activity in SNIFF mode"
    assert int((await c.bus.read(DROP_COUNT))) == 0
    dut._log.info(f"kinds {kinds}: {len(fr)} frames, {len(c.words)} events")


# ---- helpers for the transmit side ------------------------------------------------------------------------------------------------
def decode_wire(log, t0=0):
    """Characters on the txd pin with start edge >= t0: [(byte, start_ps, end_ps)], sampled at the bit centres (parity / stop bits checked)."""
    out, cursor = [], t0 - 1
    for t, v in log.log["rs485_txd"][1:]:
        if v != 0 or t <= cursor:
            continue
        bits = [log.at("rs485_txd", t + (k + 0.5) * BIT_PS) for k in range(CB)]
        byte = sum(bits[1 + i] << i for i in range(8))
        want = char_levels(byte, PAR, STOP2)
        assert bits == want, f"character {byte:#04x} at {t}: bits {bits}, expected {want}"
        out.append((byte, t, t + CB * BIT_PS))
        cursor = t + (CB - 0.5) * BIT_PS
    return out


async def wait_for(pred, what, timeout_ps, step_ps=None):
    t0 = get_sim_time("ps")
    while not pred():
        assert get_sim_time("ps") - t0 < timeout_ps, f"timeout waiting for {what}"
        await Timer(int(step_ps or 2 * BIT_PS), "ps")


def n_type(words, typ, start=0):
    return sum(1 for w in words[start:] if (w >> 60) == typ)


async def send_frame(c, data, append=True):
    """Fill the TX FIFO and start the frame through the registers."""
    for x in data:
        await c.bus.write(TX_FIFO, x)
    await c.bus.write(TX_CTRL, TX_SEND | (TX_APPEND if append else 0))


TX_TIMEOUT_PS = 60 * T35_PS


@cocotb.test(skip=BAUD < 1200)
async def adapter_send_and_response(dut):
    """ADAPTER mode through the registers: TX_FIFO + TX_CTRL(send, append_crc) puts the frame (CRC low byte first) on the pins with DE around it; the echo comes back as
    SOF / BYTE(own_tx) / TX_DONE / EOF with crc_ok; the remote node's response after the turnaround is decoded as a normal frame; TX_DONE is stamped at the end of the
    last stop bit; STATUS goes back to idle."""
    c = await new_core(dut)
    LEAD, TAIL = 6, 4
    tick = BIT_PS / 16
    await c.start(mode=MODE_ADAPTER, irq_ev=0, lead=LEAD, tail=TAIL)
    c.collect()
    reqs, resps = [], []
    for k in range(2 if (SMOKE or SLOW) else 3):
        req = modbus_request()
        wire = append_crc(bytes(req))
        n_done0 = n_type(c.words, 6)
        t_cmd = get_sim_time("ps")
        use_append = k != 1                              # the second frame carries its own CRC and is sent without the append
        body = req if use_append else list(wire)
        for x in body:
            await c.bus.write(TX_FIFO, x)
        st = await c.bus.status()
        assert (st >> 11) & 0x1FF == len(body) and (st >> 4) & 7 == 0, f"STATUS before send {st:#x}: TX FIFO count {(st >> 11) & 0x1FF}, expected {len(body)}"
        await c.bus.write(TX_CTRL, TX_SEND | (TX_APPEND if use_append else 0))
        st = await c.bus.status()
        assert (st >> 4) & 7 != 0, f"STATUS right after send: tx_state 0 ({st:#x})"
        await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
        sent = decode_wire(c.log, t_cmd)
        assert bytes(x[0] for x in sent) == wire, f"wire bytes {bytes(x[0] for x in sent).hex()}, expected {wire.hex()}"
        t_end = sent[-1][2]
        # DE: one rise before the first start bit, one fall after the last stop bit
        rises = [t for t in c.log.times("rs485_de", 1) if t >= t_cmd]
        falls = [t for t in c.log.times("rs485_de", 0) if t >= t_cmd]
        assert len(rises) == 1 and len(falls) == 1, f"DE edges {rises} {falls}"
        assert LEAD * tick - 3 * P <= sent[0][1] - rises[0] <= (LEAD + 1) * tick + 6 * P, f"DE lead {(sent[0][1] - rises[0]) / tick:.2f} ticks, programmed {LEAD}"
        assert TAIL * tick - 2 * P <= falls[0] - t_end <= (TAIL + 1) * tick + 8 * P, f"DE tail {(falls[0] - t_end) / tick:.2f} ticks, programmed {TAIL}"
        reqs.append(wire)
        # the remote node answers after 1.5 x t3.5
        resp = append_crc(bytes(modbus_response(req)))
        resps.append(resp)
        await Timer(int(max(1.5 * T35_PS - (get_sim_time("ps") - t_end), 10 * BIT_PS)), "ps")
        s = Script().frame(resp, gap_bits=0)
        await s.play(dut)
        await c.settle(2.0)
    await c.stop_collect()
    items = c.decode()
    frames = frames_of(items)
    own = [f for f in frames if f.own]
    rem = [f for f in frames if not f.own]
    assert [f.data for f in own] == reqs and [f.data for f in rem] == resps, f"frames {frames}"
    assert all(f.crc_ok for f in frames)
    for f in own:
        assert all(bf == 0x10 for bf in f.byte_flags), f"own frame byte flags {[hex(x) for x in f.byte_flags]}"
    for f in rem:
        assert all(bf == 0 for bf in f.byte_flags)
    dones = events_of(items, 6)
    assert len(dones) == len(reqs) and all(e.flags == 0 for e in dones), f"TX_DONE events {dones}"
    assert [e.aux for e in dones] == [len(r) for r in reqs]
    assert not events_of(items, 4)
    st = await c.bus.status()
    assert (st >> 4) & 7 == 0 and st >> 11 & 0x1FF == 0, f"STATUS after the frames {st:#x}"
    c.dump("adapter")
    assert not c.de_violations


@cocotb.test()
async def adapter_abort_collision_and_echo(dut):
    """Through the registers: (a) TX_CTRL abort while the bus is busy (frame waiting): TX_DONE aborted, 0 characters, DE never rose, the next frame is normal;
    (b) the echo muted with echo_check on: TX_DONE echo_missing + aborted after the first character; with CTRL.echo_off the same frame goes out complete
    without flags; (c) a remote character on top of our frame: collision, the frame stops at a character boundary."""
    c = await new_core(dut)
    await c.start(mode=MODE_ADAPTER)
    c.collect()
    bus = c.bus
    # (a) abort while waiting for the bus
    long = Script().frame(append_crc(bytes(modbus_request())) + bytes(rb() for _ in range(6)), gap_bits=0)
    task = cocotb.start_soon(long.play(dut))
    await Timer(int(2.2 * CB * BIT_PS), "ps")
    n_done0 = n_type(c.words, 6)
    t_cmd = get_sim_time("ps")
    await send_frame(c, [1, 3, 0, 0, 0, 1])
    await Timer(int(0.7 * CB * BIT_PS), "ps")
    await bus.write(TX_CTRL, TX_ABORT)
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE after abort", TX_TIMEOUT_PS)
    await task
    done = [Ev(w) for w in c.words if w >> 60 == 6][-1]
    assert done.flags == 4 and done.aux == 0, f"abort while waiting: {done}"
    assert not [t for t in c.log.times("rs485_de", 1) if t >= t_cmd] and not [t for t, v in c.log.log["rs485_txd"][1:] if v == 0 and t >= t_cmd], "bus activity after an abort while waiting"
    st = await bus.status()
    assert (st >> 4) & 7 == 0 and (st >> 11) & 0x1FF == 0
    await c.settle(2.0)
    # a normal frame afterwards
    n_done0 = n_type(c.words, 6)
    await send_frame(c, [1, 3, 0, 0, 0, 2])
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
    done = [Ev(w) for w in c.words if w >> 60 == 6][-1]
    assert done.flags == 0 and done.aux == 8, f"frame after the abort: {done}"
    await c.settle(2.0)
    # (b) echo muted, echo_check on
    dut.echo_mute.value = 1
    n_done0 = n_type(c.words, 6)
    await send_frame(c, [2, 3, 0, 0, 0, 1])
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
    done = [Ev(w) for w in c.words if w >> 60 == 6][-1]
    assert done.flags == 2 | 4 and done.aux == 1, f"echo missing: {done}"
    await c.settle(2.0)
    await bus.write(CTRL, ctrl(run=1, mode=MODE_ADAPTER, echo_off=1))
    n_done0 = n_type(c.words, 6)
    await send_frame(c, [2, 3, 0, 0, 0, 1])
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
    done = [Ev(w) for w in c.words if w >> 60 == 6][-1]
    assert done.flags == 0 and done.aux == 8, f"echo_off: {done}"
    dut.echo_mute.value = 0
    await bus.write(CTRL, ctrl(run=1, mode=MODE_ADAPTER))
    await c.settle(2.0)
    # (c) collision: a remote character starts during our second character
    n_done0 = n_type(c.words, 6)
    await send_frame(c, [3, 3, 0, 0, 0, 1], append=True)
    await FallingEdge(dut.rs485_txd)
    await Timer(int(1.0 * CB * BIT_PS + 2.2 * BIT_PS), "ps")
    clash = Script().char(0x00)
    await clash.play(dut)
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
    done = [Ev(w) for w in c.words if w >> 60 == 6][-1]
    assert done.flags & 1 and done.flags & 4 and 1 <= done.aux < 8, f"collision: {done}"
    sent = decode_wire(c.log, t_cmd)
    assert len(sent) >= done.aux
    await c.settle(2.0)
    await c.stop_collect()
    assert not c.de_violations


@cocotb.test()
async def loopback_mode(dut):
    """LOOPBACK through CTRL.mode: a frame sent from the TX FIFO comes back through the internal loop as own_tx events with a valid CRC and a TX_DONE, the
    DE pin never rises, the remote node's traffic is ignored."""
    c = await new_core(dut)
    await c.start(mode=MODE_LOOPBACK)
    c.collect()
    noise = Script()
    for _ in range(30):
        noise.char(rb()).idle_bits(random.choice([0, 1, 2]))
    ntask = cocotb.start_soon(noise.play(dut))
    req = modbus_request()
    wire = append_crc(bytes(req))
    n_done0 = n_type(c.words, 6)
    await send_frame(c, req)
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
    await ntask
    await c.settle(2.0)
    await c.stop_collect()
    items = c.decode()
    frames = frames_of(items)
    assert len(frames) == 1 and frames[0].own and frames[0].data == wire and frames[0].crc_ok, f"frames {frames}"
    dones = events_of(items, 6)
    assert len(dones) == 1 and dones[0].flags == 0 and dones[0].aux == len(wire)
    assert not c.log.times("rs485_de", 1), "DE pin rose in LOOPBACK"
    assert not [1 for t, v in c.log.log["rs485_txd"][1:] if v == 0], "TXD pin moved in LOOPBACK (the pin idles high outside ADAPTER; the loop is internal)"
    assert not c.de_violations


@cocotb.test(skip=BAUD < 19200)
async def overflow_with_slow_reader(dut):
    """The CPU does not read while a 300-byte frame passes: the FIFO fills (256 events), the rest is dropped and counted (DROP_COUNT, STATUS.ev_overflow, irq[1]);
    when the reader resumes, an OVERFLOW event marks the hole (aux = events lost), the events before it are exactly the first ones, the EOF carries
    overflow_in_frame, STATUS.ev_overflow clears with W1C, DROP_COUNT with a write, and the next frame is intact."""
    c = await new_core(dut)
    await c.start(mode=MODE_SNIFF, irq_flt=1)
    bus = c.bus
    n = 300
    data = bytes(rb() for _ in range(n))
    s = Script().frame(data, gap_bits=0)
    task = cocotb.start_soon(s.play(dut))
    t0 = get_sim_time("ps")
    while True:                                    # wait for the first drop
        st = await bus.status()
        if st & 2:
            break
        assert get_sim_time("ps") - t0 < 400 * CB * BIT_PS, "no event was ever dropped"
        await ClockCycles(dut.clk, int(CLK_HZ / BAUD * 3))
    assert int(dut.irq.value) >> 1 & 1, "irq[1] not set with ev_overflow"
    await Timer(int(8 * CB * BIT_PS), "ps")        # let the drops accumulate
    drops_before = await bus.read(DROP_COUNT)
    assert drops_before >= 4
    c.collect()                                     # the reader resumes
    await task
    await c.settle(2.0)
    await c.stop_collect()
    st = await bus.status()
    assert st & 2, "ev_overflow flag lost"
    drops = await bus.read(DROP_COUNT)
    items, rest = decode_stream(c.words)
    assert rest is None
    marks = events_of(items, 4)
    assert marks, "no OVERFLOW event"
    fr = frames_of(items)
    assert len(fr) == 1
    f = fr[0]
    assert f.data[:200] == data[:200], "events before the hole differ"
    lost = sum(m.aux for m in marks)
    assert lost == drops, f"markers report {lost} lost events, DROP_COUNT {drops}"
    assert len(f.bytes) + drops == n, f"{len(f.bytes)} BYTE events + {drops} dropped != {n}"
    assert f.eof.flags & 0x40, f"EOF flags {f.eof.flags:#04x}: overflow_in_frame missing"
    assert f.eof.aux == n and f.sof.ts <= marks[0].ts <= f.eof.ts
    assert f.data[-10:] == data[-10:], "events after the hole differ"
    await bus.write(CTRL, ctrl(run=1, mode=MODE_SNIFF, irq_flt=1))
    assert (await bus.status()) & 2
    await bus.write(7, 2)                           # STATUS W1C
    assert (await bus.status()) & 2 == 0 and not int(dut.irq.value) >> 1 & 1
    await bus.write(DROP_COUNT, 0)
    assert await bus.read(DROP_COUNT) == 0
    # the next frame is intact
    c.words.clear()
    c.collect()
    nxt = append_crc(bytes(modbus_request()))
    s2 = Script().idle(1.5 * T35_PS).frame(nxt, gap_bits=0)
    await s2.play(dut)
    await c.settle(2.0)
    await c.stop_collect()
    items = c.decode()
    assert [x.data for x in frames_of(items)] == [nxt] and not events_of(items, 4)
    c.dump("overflow")


@cocotb.test()
async def interrupts_and_line_low(dut):
    """irq[0] follows STATUS.ev_nonempty (level) with CTRL.irq_ev_en and falls when the FIFO is drained; a bus held low for more than t3.5 sets STATUS.line_low_long
    and irq[1] (CTRL.irq_flt_en), both fall when the line is released; the held-low line is one break character."""
    c = await new_core(dut)
    await c.start(mode=MODE_SNIFF, irq_ev=1, irq_flt=1)
    bus = c.bus
    assert int(dut.irq.value) == 0
    s = Script().frame(append_crc(bytes(modbus_request())), gap_bits=0)
    task = cocotb.start_soon(s.play(dut))
    await wait_for(lambda: int(dut.irq.value) & 1, "irq[0]", 4 * T35_PS)
    assert (await bus.status()) & 1
    await task
    await c.settle(2.0)
    assert int(dut.irq.value) & 1, "irq[0] dropped before the FIFO was read"
    words = await bus.drain_events()
    assert not int(dut.irq.value) & 1 and len(words) >= 6
    items, rest = decode_stream(words)
    assert rest is None and len(frames_of(items)) == 1
    dut.remote_rxd.value = 0
    await Timer(int(0.9 * T35_PS), "ps")
    assert not (await bus.status()) & 4
    await Timer(int(0.6 * T35_PS + 20 * CB * BIT_PS / 16), "ps")
    assert (await bus.status()) & 4 and int(dut.irq.value) >> 1 & 1, "line_low_long / irq[1] not set after t3.5 low"
    dut.remote_rxd.value = 1
    await ClockCycles(dut.clk, 20)
    assert not (await bus.status()) & 4 and not int(dut.irq.value) >> 1 & 1, "line_low_long / irq[1] still set with the line high"
    # the held-low line was one break character (BYTE 0x00 with framing_err + break); its frame closes t3.5 after the release
    await c.settle(1.5)
    words = await bus.drain_events()
    items, rest = decode_stream(words)
    fr = frames_of(items)
    assert rest is None and len(fr) == 1 and fr[0].bytes == [0] and fr[0].byte_flags[0] & 6 == 6, f"break frame {fr}"
    assert not int(dut.irq.value) & 1


@cocotb.test()
async def run_gating_and_reconfiguration(dut):
    """CTRL.run = 0 holds the core in reset: no events from bus traffic, no TX activity even with ADAPTER selected and a send command, the FIFO is emptied; run = 0 in
    the middle of a transmission drops DE within 3 clocks; reconfiguring (other line format) and run = 1 starts clean with the cold-start silence."""
    c = await new_core(dut)
    bus = c.bus
    await c.configure()
    await bus.write(CTRL, ctrl(run=1, mode=MODE_SNIFF))
    await c.wait_bus_idle()
    await Script().frame(append_crc(bytes(modbus_request())), gap_bits=0).play(dut)      # events wait in the FIFO (nobody reads)
    await c.settle(1.5)
    assert (await bus.status()) & 1, "no event in the FIFO"
    await bus.write(CTRL, ctrl(run=0, mode=MODE_ADAPTER))
    await ClockCycles(dut.clk, 20)
    assert (await bus.status()) & STATUS_CORE == 0, "run = 0 must empty the event FIFO"
    s = Script().frame(append_crc(bytes(modbus_request())), gap_bits=0)
    await s.play(dut)
    await send_frame(c, [1, 3, 0, 0, 0, 1])
    await ClockCycles(dut.clk, 200)
    st = await bus.status()
    assert st & STATUS_CORE == 0, f"STATUS with run = 0 and bus traffic / commands: {st:#x}"
    assert not c.log.times("rs485_de", 1) and not [1 for t, v in c.log.log["rs485_txd"][1:] if v == 0]
    # run, send a long frame, then run = 0 in the middle
    await bus.write(CTRL, ctrl(run=1, mode=MODE_ADAPTER))
    await c.wait_bus_idle()
    await send_frame(c, [rb() for _ in range(40)], append=False)
    await wait_for(lambda: int(dut.rs485_de.value), "DE", 20 * T35_PS, step_ps=BIT_PS)
    await Timer(int(2.5 * CB * BIT_PS), "ps")
    assert int(dut.rs485_de.value) == 1
    t_w = get_sim_time("ps")
    await bus.write(CTRL, ctrl(run=0, mode=MODE_ADAPTER))
    fall = [t for t in c.log.times("rs485_de", 0) if t >= t_w - 5 * P]
    assert fall and fall[0] <= t_w + 6 * P, f"DE fell {(fall[0] - t_w) / P if fall else None} clocks after the CTRL write started"
    assert int(dut.rs485_de.value) == 0
    await ClockCycles(dut.clk, 20)
    assert int(dut.rs485_txd.value) == 1 and (await bus.status()) & STATUS_CORE == 0
    # reconfigure to another line format and run again
    other = 0 if PAR else 1
    await c.configure(par=other, stop2=0)
    await bus.write(CTRL, ctrl(run=1, mode=MODE_SNIFF))
    st = await bus.status()
    assert st & (1 << 20) and not st & 8, f"STATUS right after run: {st:#x}"
    await c.wait_bus_idle()
    c.collect()
    sc = Script()
    for byte in append_crc(bytes([5, 3, 0, 0, 0, 1])):
        lv = char_levels(byte, other, 0)
        sc.segs += [(BIT_PS, v) for v in lv]
        sc.t += len(lv) * BIT_PS
    await sc.play(dut)
    await c.settle(2.0)
    await c.stop_collect()
    fr = frames_of(c.decode())
    assert len(fr) == 1 and fr[0].data == append_crc(bytes([5, 3, 0, 0, 0, 1])) and fr[0].crc_ok, f"frames after reconfiguration {fr}"
    assert not c.de_violations


@cocotb.test()
async def mode_safety_through_registers(dut):
    """The DE pin and the txd line stay idle in SNIFF, in the reserved mode and in LOOPBACK (Phase 7b: the TX pin is held high outside ADAPTER) whatever the CPU writes: FIFO bytes, send, abort, flush, CTRL
    changes; a mode change away from ADAPTER in the middle of a frame drops DE within 3 clocks. The per-clock DE monitor (mode_eff) runs in every test."""
    c = await new_core(dut)
    bus = c.bus
    await c.configure(lead=random.choice([0, 1, 8]))
    for mode in (MODE_SNIFF, MODE_RESERVED, MODE_LOOPBACK, MODE_SNIFF):
        await bus.write(CTRL, ctrl(run=1, mode=mode))
        await c.wait_bus_idle()
        t0 = get_sim_time("ps")
        for _ in range(25 if SMOKE else 60):
            op = random.choice(["fifo", "send", "send", "abort", "flush", "ctrl", "ctrl_adapter_run0"])
            if op == "fifo":
                await bus.write(TX_FIFO, rb())
            elif op == "send":
                await bus.write(TX_CTRL, TX_SEND | random.choice([0, TX_APPEND]))
            elif op == "abort":
                await bus.write(TX_CTRL, TX_ABORT)
            elif op == "flush":
                await bus.write(TX_CTRL, TX_FLUSH)
            elif op == "ctrl":
                await bus.write(CTRL, ctrl(run=1, mode=mode, echo_off=random.getrandbits(1)))
            else:
                await bus.write(CTRL, ctrl(run=0, mode=MODE_ADAPTER))      # run = 0 with ADAPTER selected: still no DE
                await ClockCycles(dut.clk, 8)
                assert int(dut.rs485_de.value) == 0
                await bus.write(CTRL, ctrl(run=1, mode=mode))
                await c.wait_bus_idle()
        await ClockCycles(dut.clk, 20)
        assert not [t for t in c.log.times("rs485_de", 1) if t >= t0], f"DE rose in mode {mode}"
        assert not [t for t, v in c.log.log["rs485_txd"][1:] if v == 0 and t >= t0], f"txd moved in mode {mode}"
    assert not c.de_violations


@cocotb.test()
async def timing_override_registers(dut):
    """TIMING (T15 / T35 override) reaches the frame detector: a T35 override of 1.9 x the automatic value keeps two characters 1.3 x t3.5 apart in one frame, 2.66 x apart in
    two; a T15 override of 0.3 x the automatic value flags a gap of 0.7 x t1.5 as a violation (the automatic value would not)."""
    c = await new_core(dut)
    o35 = int(1.9 * T35_PS / US_PS)               # fits the 16-bit register even at 1200 baud (t3.5 = 32 ms)
    o15 = int(0.3 * T15_PS / US_PS) + 1
    await c.start(mode=MODE_SNIFF, t15=o15, t35=o35)
    c.collect()
    t35 = o35 * US_PS
    t15 = o15 * US_PS
    s = Script().idle(0.3 * o35 * US_PS)
    s.frame(append_crc(bytes([7, 3, 0, 0, 0, 1])), gap_bits=0)
    s.idle(0.7 * T15_PS)                                    # a gap > the override t1.5, < the automatic one
    s.frame(bytes([1, 2, 3]), gap_bits=0)
    s.idle(1.3 * T35_PS)                                    # inside the overridden t3.5: no frame split
    s.frame(bytes([4, 5]), gap_bits=0)
    s.idle(t35 * 1.4)                                       # beyond it: new frame
    s.frame(append_crc(bytes([8, 3, 0, 0, 0, 2])), gap_bits=0)
    s.idle(1.0 * T35_PS)
    await s.play(dut)
    await c.settle(2.0 + 1.9)
    await c.stop_collect()
    exp = expected_frames(s.chars, t15=t15, t35=t35)
    assert len(exp) == 2, f"model frames {len(exp)}"
    compare_frames(c.decode(), exp, "override")
    assert any(frames_of(c.items)[0].byte_flags[i] & 8 for i in range(len(frames_of(c.items)[0].bytes))), "no gap violation flagged"


@cocotb.test()
async def event_grant_priority_at_the_core(dut):
    """Events that wait for a grant (TX_DONE, TS_ROLLOVER) never collide with the frame detector's events in the merge: a pending TX_DONE and a pending TS_ROLLOVER are
    forced (testbench deposit into tx_path / timestamp) in the clock where the detector emits SOF / BYTE / EOF; every detector event arrives intact and in order,
    TX_DONE comes first, then TS_ROLLOVER, each exactly once."""
    c = await new_core(dut)
    await c.start(mode=MODE_SNIFF)
    c.collect()
    core = dut.u_core
    s = Script()
    for _ in range(3):
        s.idle(1.5 * T35_PS).frame(append_crc(bytes(modbus_request())), gap_bits=0)
    s.idle(1.0 * T35_PS)
    task = cocotb.start_soon(s.play(dut))
    injected = 0
    t0 = get_sim_time("ps")
    while injected < 3 and get_sim_time("ps") - t0 < 30 * T35_PS + 400 * CB * BIT_PS:
        await FallingEdge(dut.clk)
        if int(core.det_v.value) and not int(core.u_txp.done_pend.value):
            core.u_txp.done_pend.value = 1
            core.u_ts.pend.value = 1
            injected += 1
            await ClockCycles(dut.clk, 40 * 3)
    await task
    await c.settle(2.0)
    await c.stop_collect()
    assert injected == 3, f"only {injected} injections"
    items, rest = decode_stream(c.words)
    assert rest is None and len(frames_of(items)) == 3
    kinds = [w >> 60 for w in c.words]
    assert kinds.count(6) == 3 and kinds.count(5) == 3, f"TX_DONE x{kinds.count(6)}, TS_ROLLOVER x{kinds.count(5)}"
    for i, k in enumerate(kinds):
        if k == 6:
            assert kinds[i + 1] == 5, "TS_ROLLOVER must follow TX_DONE directly"
            assert kinds[i - 1] in (1, 2, 3), "TX_DONE not after a detector event"


@cocotb.test()
async def power_up_without_reset(dut):
    """FPGA configuration state: every register of every module 0 and no reset pulse: DE low, txd high, no event, no irq; configuration and run work and a remote frame is
    received."""
    c = Core(dut)
    await c.boot(do_reset=False)
    core = dut.u_core
    n = 0
    for scope, path, skip in ((core, "rtl/rtutap_core.v", ()), (core.u_baud, "rtl/baud_gen.v", ()), (core.u_rx, "rtl/uart_rx.v", ()),
                              (core.u_ts, "rtl/timestamp.v", ()), (core.u_fd, "rtl/frame_detector.v", ()), (core.u_fd.u_crc, "rtl/crc16_modbus.v", ()),
                              (core.u_txp, "rtl/tx_path.v", ("mem",)), (core.u_txp.u_tx, "rtl/uart_tx.v", ()), (core.u_txp.u_de, "rtl/auto_de.v", ()),
                              (core.u_txp.u_crc, "rtl/crc16_modbus.v", ()), (core.u_evf, "rtl/event_fifo.v", ("mem", "head_r", "pw")),
                              (core.u_regs, "rtl/regs.v", ())):
        n += zero_regs(scope, path, skip)
    assert n > 120, f"only {n} registers zeroed"
    await ClockCycles(dut.clk, 100)
    assert int(dut.rs485_de.value) == 0 and int(dut.rs485_txd.value) == 1 and int(dut.irq.value) == 0
    assert await c.bus.status() & STATUS_CORE == 0 and await c.bus.read(CTRL) == 0
    await c.start(mode=MODE_SNIFF)
    c.collect()
    frame = append_crc(bytes(modbus_request()))
    await Script().idle(0.3 * T35_PS).frame(frame, gap_bits=0).play(dut)
    await c.settle(2.0)
    await c.stop_collect()
    assert [f.data for f in frames_of(c.decode())] == [frame]
    assert not c.log.times("rs485_de", 1) and not c.de_violations


def st_fields(st):
    return dict(sw_db=(st >> 21) & 3, applied=(st >> 23) & 3, pending=(st >> 25) & 1, btn=(st >> 26) & 1)


@cocotb.test(skip=BAUD < 1200)
async def hardware_switch_modes(dut):
    """Phase 7b: the switch pins (PIN_22, PIN_21) decide the mode, CTRL.mode only counts at 00. 11 SNIFF: a send is rejected, pins idle even though CTRL.mode asks for ADAPTER;
    01 ADAPTER: the frame goes out with DE; 10 LOOPBACK: the frame stays inside (TXD pin idle) and comes back as own_tx events; 00: CTRL.mode. STATUS shows switch, applied mode, pending."""
    c = await new_core(dut)
    bus = c.bus
    await c.configure(lead=2, tail=2)
    await bus.write(CTRL, ctrl(run=1, mode=MODE_ADAPTER))          # software asks for ADAPTER ...
    await ClockCycles(dut.clk, 12)
    f = st_fields(await bus.status())
    assert f == dict(sw_db=0, applied=1, pending=0, btn=0), f"position 00: {f}"
    dut.mode_sw.value = 0b11                                        # ... but the switch says SNIFF
    await ClockCycles(dut.clk, DEB + 30)
    f = st_fields(await bus.status())
    assert f == dict(sw_db=3, applied=0, pending=0, btn=0), f"position 11: {f}"
    t0 = get_sim_time("ps")
    await c.wait_bus_idle()
    await send_frame(c, modbus_request())
    await ClockCycles(dut.clk, 40)
    assert (await bus.status()) & (1 << 9), "tx_mode_rejected not set: the send was not refused in switch position 11"
    assert int(dut.rs485_de.value) == 0 and not [1 for t, v in c.log.log["rs485_txd"][1:] if v == 0 and t >= t0]
    await bus.write(TX_CTRL, TX_FLUSH)
    # 01 = ADAPTER
    dut.mode_sw.value = 0b01
    await ClockCycles(dut.clk, 40)
    f = st_fields(await bus.status())
    assert f["pending"] == 1 and f["applied"] == 0 and f["sw_db"] == 3, f"right after the switch moved (debounce running): {f}"
    await ClockCycles(dut.clk, DEB + 30)
    f = st_fields(await bus.status())
    assert f == dict(sw_db=1, applied=1, pending=0, btn=0), f"position 01: {f}"
    c.collect()
    req = modbus_request()
    wire = append_crc(bytes(req))
    t_cmd = get_sim_time("ps")
    n_done0 = n_type(c.words, 6)
    await send_frame(c, req)
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE in ADAPTER by switch", TX_TIMEOUT_PS)
    assert bytes(x[0] for x in decode_wire(c.log, t_cmd)) == wire
    assert len([t for t in c.log.times("rs485_de", 1) if t >= t_cmd]) == 1
    # 10 = LOOPBACK: nothing on the pins
    await c.settle(2.0)
    dut.mode_sw.value = 0b10
    await ClockCycles(dut.clk, DEB + 30)
    f = st_fields(await bus.status())
    assert f == dict(sw_db=2, applied=2, pending=0, btn=0), f"position 10: {f}"
    t_lb = get_sim_time("ps")
    n_done0 = n_type(c.words, 6)
    await send_frame(c, req)
    await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE in LOOPBACK by switch", TX_TIMEOUT_PS)
    await c.settle(2.0)
    assert not [1 for t, v in c.log.log["rs485_txd"][1:] if v == 0 and t >= t_lb], "TXD pin moved in LOOPBACK"
    assert not [t for t in c.log.times("rs485_de", 1) if t >= t_lb], "DE rose in LOOPBACK"
    # 00 with CTRL.mode = SNIFF
    dut.mode_sw.value = 0b00
    await bus.write(CTRL, ctrl(run=1, mode=MODE_SNIFF))
    await ClockCycles(dut.clk, DEB + 30)
    f = st_fields(await bus.status())
    assert f == dict(sw_db=0, applied=0, pending=0, btn=0), f"position 00 SNIFF: {f}"
    await c.stop_collect()
    items = c.decode()
    own = [x for x in frames_of(items) if x.own]
    assert [x.data for x in own] == [wire, wire] and all(x.crc_ok for x in own), f"own frames {own}"
    assert not c.de_violations


@cocotb.test(skip=BAUD < 1200)
async def switch_leaves_adapter_mid_frame(dut):
    """Fast out: the switch moves from ADAPTER to SNIFF in the middle of a long frame: the transmitter stops at a character boundary (every character on the pin is
    complete), DE falls after the tail, TX_DONE is `aborted` with fewer characters than queued, the applied mode follows, the pins idle afterwards."""
    c = await new_core(dut)
    bus = c.bus
    LEAD, TAIL = 2, 4
    tick = BIT_PS / 16
    dut.mode_sw.value = 0b01
    await ClockCycles(dut.clk, DEB + 30)
    await c.start(mode=MODE_SNIFF, lead=LEAD, tail=TAIL)            # CTRL.mode is ignored with the switch at 01
    f = st_fields(await bus.status())
    assert f["applied"] == 1 and f["sw_db"] == 1, f
    c.collect()
    body = [rb() for _ in range(16 if SLOW else 24)]
    t_cmd = get_sim_time("ps")
    await send_frame(c, body, append=False)
    await wait_for(lambda: bool([t for t in c.log.times("rs485_de", 1) if t >= t_cmd]), "DE rising", TX_TIMEOUT_PS, step_ps=BIT_PS)
    await Timer(int(LEAD * tick + 5.5 * CB * BIT_PS), "ps")        # five and a half characters later: in the middle of the sixth
    t_sw = get_sim_time("ps")
    dut.mode_sw.value = 0b11
    await wait_for(lambda: n_type(c.words, 6) > 0, "TX_DONE after the switch", 8 * TX_TIMEOUT_PS)
    await c.settle(2.0)
    sent = decode_wire(c.log, t_cmd)                                # raises when a character is cut (bits differ from the expected levels)
    assert 5 <= len(sent) < len(body), f"{len(sent)} characters sent of {len(body)}"
    assert bytes(x[0] for x in sent) == bytes(body[:len(sent)])
    falls = [t for t in c.log.times("rs485_de", 0) if t >= t_sw]
    assert len(falls) == 1, f"DE falls {falls}"
    assert falls[0] - t_sw <= (CB + 1) * BIT_PS + (TAIL + 3) * tick + 30 * P, f"DE fell {(falls[0] - t_sw) / BIT_PS:.2f} bit times after the switch"
    assert falls[0] - sent[-1][2] >= TAIL * tick - 2 * P, "DE fell before the tail was over"
    await c.stop_collect()
    items = c.decode()
    dones = events_of(items, 6)
    assert len(dones) == 1 and dones[0].flags & 4 and dones[0].aux == len(sent), f"TX_DONE {dones}"
    f = st_fields(await bus.status())
    assert f["applied"] == 0, f                                     # fast out: the applied mode left ADAPTER long before the 20 ms debounce is over
    await ClockCycles(dut.clk, DEB + 30)
    f = st_fields(await bus.status())
    assert f["applied"] == 0 and f["sw_db"] == 3 and f["pending"] == 0, f
    assert int(dut.rs485_de.value) == 0 and int(dut.rs485_txd.value) == 1
    assert not c.de_violations


@cocotb.test()
async def button_in_status(dut):
    """SW2 (sw2_pin, active low) is synchronized and shown in STATUS[26]."""
    c = await new_core(dut)
    assert not (await c.bus.status()) >> 26 & 1
    dut.sw2_pin.value = 0
    await ClockCycles(dut.clk, 6)
    assert (await c.bus.status()) >> 26 & 1
    dut.sw2_pin.value = 1
    await ClockCycles(dut.clk, 6)
    assert not (await c.bus.status()) >> 26 & 1


@cocotb.test(skip=BAUD < 1200)
async def adapter_firmware_frame_is_one_transaction(dut):
    """Regression of the bench bug of 2026-10-26 (docs/phase7b_plan.md): what the ADAPTER firmware does for one PC frame (TX_CTRL flush, N bytes into TX_FIFO, send WITHOUT append_crc, echo
    check off, no echo on the pins as with the MAX3485 module whose /RE is tied to DE) is ONE bus frame: all N bytes back to back (start-to-start = one character time + one tick16, docs/tx_path.md), ONE DE pulse from
    `lead` before the first start bit to `tail` after the last stop bit, no byte lost, one TX_DONE. Swept over the DE_TIMING values (units: 1/16 bit = tick16) the firmware wrote at the time
    (16 / 16, which is one whole bit) and writes now (1 / 1)."""
    tick = BIT_PS / 16
    for lead, tail in ((1, 1), (16, 16)) if not SMOKE else ((16, 16),):
        c = await new_core(dut)
        dut.echo_mute.value = 1
        await c.start(mode=MODE_ADAPTER, echo_off=1, lead=lead, tail=tail)
        c.collect()
        body = [rb() for _ in range(8 if SLOW else 12)]
        t_cmd = get_sim_time("ps")
        n_done0 = n_type(c.words, 6)
        await c.bus.write(TX_CTRL, TX_FLUSH)
        for x in body:
            await c.bus.write(TX_FIFO, x)
        await c.bus.write(TX_CTRL, TX_SEND)
        await wait_for(lambda: n_type(c.words, 6) > n_done0, "TX_DONE", TX_TIMEOUT_PS)
        sent = decode_wire(c.log, t_cmd)
        assert bytes(x[0] for x in sent) == bytes(body), f"lead {lead} tail {tail}: wire {bytes(x[0] for x in sent).hex()}, written {bytes(body).hex()}"
        rises = [t for t in c.log.times("rs485_de", 1) if t >= t_cmd]
        falls = [t for t in c.log.times("rs485_de", 0) if t >= t_cmd]
        assert len(rises) == 1 and len(falls) == 1, f"lead {lead} tail {tail}: DE edges {len(rises)} rises {len(falls)} falls (one pulse for the whole frame expected)"
        starts = [x[1] for x in sent]
        pitch = [b - a for a, b in zip(starts, starts[1:])]
        assert all(abs(p - (CB * BIT_PS + tick)) <= 3 * P + 1 for p in pitch), f"lead {lead} tail {tail}: start-to-start {[round(p / BIT_PS, 4) for p in pitch]} bit times, expected {CB} + 1/16 (one tick16 between characters, docs/tx_path.md)"
        assert lead * tick - 3 * P <= starts[0] - rises[0] <= (lead + 1) * tick + 6 * P, f"DE lead {(starts[0] - rises[0]) / tick:.2f} ticks, programmed {lead}"
        assert tail * tick - 2 * P <= falls[0] - sent[-1][2] <= (tail + 1) * tick + 8 * P, f"DE tail {(falls[0] - sent[-1][2]) / tick:.2f} ticks, programmed {tail}"
        await c.settle(2.0)
        await c.stop_collect()
        dones = events_of(c.decode(), 6)
        assert len(dones) == 1 and dones[0].flags == 0 and dones[0].aux == len(body), f"TX_DONE {dones}"
        assert not c.de_violations
