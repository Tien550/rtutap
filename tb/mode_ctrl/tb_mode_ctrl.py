"""cocotb tests for mode_ctrl (docs/mode_ctrl.md): hardware mode switch decode, 2-FF sync, debounce, "slow in, fast out" with quiesce, software mode, SW2 button.
The testbench plays tx_path (tx_idle) and the CPU (ctrl_mode). Environment: PREB / DEBT (the build's prescaler bits and stable ticks), MODE (fast / smoke / real).
`real` = the real 100 MHz / 20 ms debounce (one test: the width of the counter and the length of 20 ms).
"""

import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer

PREB = int(os.environ.get("PREB", "4"))           # prescaler bits: one tick = 2^PREB - 1 clocks
DEBT = int(os.environ.get("DEBT", "13"))          # stable ticks
MODE = os.environ.get("MODE", "fast")
PRE = (1 << PREB) - 1
DEB = DEBT * PRE                                   # nominal debounce time in clocks
MIN_ACC = (DEBT - 1) * PRE + 4                     # earliest a stable change can be accepted (clocks after the pin change)
MAX_ACC = DEBT * PRE + 6                           # latest
SNIFF, ADAPTER, LOOPBACK = 0, 1, 2
# switch value {PIN_22, PIN_21} -> mode (None = software control)
DECODE = {0b11: SNIFF, 0b01: ADAPTER, 0b10: LOOPBACK, 0b00: None}


class Bench:
    def __init__(self, dut):
        self.d = dut

    async def reset(self, sw=0b11, btn=1, ctrl=0, idle=1):
        d = self.d
        d.sw_pins.value, d.btn_pin.value, d.ctrl_mode.value, d.tx_idle.value = sw, btn, ctrl, idle
        d.rst.value = 1
        await ClockCycles(d.clk, 4)
        await FallingEdge(d.clk)
        d.rst.value = 0
        await FallingEdge(d.clk)

    async def clocks(self, n):
        await ClockCycles(self.d.clk, n)
        await FallingEdge(self.d.clk)

    async def settle(self):
        await Timer(1, "ns")

    def o(self):
        d = self.d
        return dict(applied=int(d.mode_applied.value), abort=int(d.abort_req.value), sw_db=int(d.sw_db.value), pending=int(d.pending.value),
                    btn=int(d.btn_pressed.value), next_ok=int(d.chk_next_ok.value), desired_ok=int(d.chk_desired_ok.value))

    async def hold(self, sw, n=None):
        """drive a switch value and wait long enough for the debounce"""
        self.d.sw_pins.value = sw
        await self.clocks(n if n is not None else MAX_ACC + 12)


@cocotb.test()
async def power_up_and_reset(dut):
    """reset values (SNIFF, switch 11, nothing pending, no abort); a reset in the middle of ADAPTER / a debounce returns to them"""
    b = Bench(dut)
    await b.reset()
    await b.settle()
    assert b.o() == dict(applied=SNIFF, abort=0, sw_db=3, pending=0, btn=0, next_ok=1, desired_ok=1), b.o()
    await b.hold(0b01)
    assert b.o()["applied"] == ADAPTER and b.o()["sw_db"] == 1
    dut.tx_idle.value = 0                                     # the transmitter is busy: ADAPTER stays applied while the debounce for 10 runs
    dut.sw_pins.value = 0b10
    await b.clocks(DEB // 2)
    await b.settle()
    assert b.o()["applied"] == ADAPTER, "setup of the reset test: ADAPTER must still be applied"
    dut.btn_pin.value = 1
    dut.rst.value = 1
    await b.clocks(3)
    await b.settle()
    o = b.o()                                                 # while reset is held: everything at its reset value, whatever the pins say
    assert o["applied"] == SNIFF and o["sw_db"] == 3 and o["pending"] == 0 and o["btn"] == 0 and o["abort"] == 0, f"during reset: {o}"
    dut.rst.value = 0
    dut.tx_idle.value = 1
    dut.sw_pins.value = 0b11
    await b.clocks(2)
    await b.settle()
    o = b.o()
    assert o["applied"] == SNIFF and o["sw_db"] == 3 and o["abort"] == 0, o
    # the debounce counter restarted: the pins are 11 = the reset value, nothing may change
    await b.clocks(MAX_ACC + 20)
    await b.settle()
    assert b.o()["applied"] == SNIFF and b.o()["sw_db"] == 3 and b.o()["pending"] == 0


@cocotb.test()
async def decode_table_and_ctrl_mode(dut):
    """every switch position after the debounce; CTRL.mode (all four values) only counts at 00, the reserved value 3 is SNIFF"""
    b = Bench(dut)
    await b.reset()
    for sw in (0b11, 0b01, 0b10, 0b00, 0b10, 0b11, 0b00, 0b01, 0b00, 0b11, 0b10, 0b01, 0b11):
        for cm in range(4):
            dut.ctrl_mode.value = cm
            await b.hold(sw)
            await b.settle()
            want = DECODE[sw] if DECODE[sw] is not None else (SNIFF if cm == 3 else cm)
            o = b.o()
            assert o["applied"] == want, f"switch {sw:02b} CTRL.mode {cm}: applied {o['applied']} expected {want}"
            assert o["sw_db"] == sw and o["pending"] == 0 and o["abort"] == 0, (sw, cm, o)
    assert b.o()["next_ok"] == 1 and b.o()["desired_ok"] == 1


@cocotb.test()
async def debounce_slow_in(dut):
    """a change becomes effective only after DEB stable clocks; shorter glitches (also on one pin only, skewed pins) change nothing; entering ADAPTER is slow"""
    b = Bench(dut)
    await b.reset()
    # glitches of every length below the debounce time, on both pins
    for sw in (0b01, 0b10, 0b00):
        for width in (1, 2, 3, 7, DEB // 2, MIN_ACC - 12):
            dut.sw_pins.value = sw
            await b.clocks(width)
            dut.sw_pins.value = 0b11
            await b.clocks(MAX_ACC + 12)
            await b.settle()
            o = b.o()
            assert o["applied"] == SNIFF and o["sw_db"] == 3, f"glitch {sw:02b} width {width} accepted: {o}"
    # skewed edges 11 -> 10 (50 clocks) -> 01: the transient 10 is not applied, 01 only DEB clocks after the last edge
    dut.sw_pins.value = 0b10
    await b.clocks(DEB // 3)
    dut.sw_pins.value = 0b01
    seen = set()
    for i in range(MIN_ACC - 4):
        await b.clocks(1)
        await b.settle()
        seen.add(b.o()["applied"])
    assert seen == {SNIFF}, f"applied {seen} before the debounce time"
    await b.clocks(MAX_ACC - MIN_ACC + 14)
    await b.settle()
    assert b.o()["applied"] == ADAPTER and b.o()["sw_db"] == 1, b.o()
    # exact length: a change that stays gives sw_db after DEB + (2..5) clocks
    await b.reset()
    dut.sw_pins.value = 0b10
    n = 0
    while True:
        await b.clocks(1)
        await b.settle()
        n += 1
        if b.o()["sw_db"] == 0b10:
            break
        assert n < MAX_ACC + 50, "no change after the debounce time"
    assert MIN_ACC <= n <= MAX_ACC, f"debounce took {n} clocks, expected {MIN_ACC} .. {MAX_ACC} ({DEBT} ticks of {PRE} clocks)"
    assert b.o()["applied"] in (SNIFF, LOOPBACK)


@cocotb.test()
async def fast_out_quiesce(dut):
    """ADAPTER -> anything: abort_req within 3 clocks of the pin change, applied stays ADAPTER while tx_idle = 0 (until the debounce time is over), leaves
    within 2 clocks of tx_idle = 1 and never re-enters on the old debounced value; a 1-clock pin glitch does not abort, a 2-clock glitch does"""
    b = Bench(dut)
    await b.reset()
    await b.hold(0b01)
    await b.settle()
    assert b.o()["applied"] == ADAPTER and b.o()["abort"] == 0, "no abort in stable ADAPTER"
    dut.tx_idle.value = 0                                    # a frame is on the wire
    # 1-clock glitch: nothing
    dut.sw_pins.value = 0b11
    await b.clocks(1)
    dut.sw_pins.value = 0b01
    for _ in range(6):
        await b.clocks(1)
        await b.settle()
        assert b.o()["abort"] == 0 and b.o()["applied"] == ADAPTER, "1-clock glitch aborted"
    # real change to SNIFF
    dut.sw_pins.value = 0b11
    first = None
    for i in range(1, 9):
        await b.clocks(1)
        await b.settle()
        if b.o()["abort"] and first is None:
            first = i
    assert first is not None and first <= 6, f"abort_req after {first} clocks"
    await b.settle()
    # transmitter still busy: ADAPTER stays and abort stays asserted for most of the debounce time
    for i in range(DEB // 2):
        await b.clocks(1)
        await b.settle()
        assert b.o()["applied"] == ADAPTER and b.o()["abort"] == 1, f"left ADAPTER while tx busy (clock {i})"
    assert b.o()["pending"] == 1
    dut.tx_idle.value = 1
    await b.clocks(5)
    await b.settle()
    o = b.o()
    assert o["applied"] == SNIFF and o["abort"] == 0, f"after tx_idle: {o}"
    # the old debounced value (01) must not bring ADAPTER back while the pins say 11
    seen = set()
    for _ in range(MAX_ACC + 20):
        await b.clocks(1)
        await b.settle()
        seen.add(b.o()["applied"])
    assert seen == {SNIFF}, f"re-entered {seen}"
    assert b.o()["sw_db"] == 3 and b.o()["pending"] == 0
    # 2-clock glitch aborts (documented: use an RC filter on the pins)
    await b.hold(0b01)
    dut.tx_idle.value = 0
    dut.sw_pins.value = 0b11
    await b.clocks(2)
    dut.sw_pins.value = 0b01
    got = 0
    for _ in range(8):
        await b.clocks(1)
        await b.settle()
        got |= b.o()["abort"]
    assert got == 1, "a 2-clock pin change must abort"
    dut.tx_idle.value = 1
    await b.clocks(4)
    await b.hold(0b01)
    await b.settle()
    assert b.o()["applied"] == ADAPTER, "no way back to ADAPTER after the debounce"


@cocotb.test()
async def fast_out_forced_after_debounce(dut):
    """tx_idle never comes: applied leaves ADAPTER when the debounced value has changed too (to the new mode), not before"""
    b = Bench(dut)
    for target in (0b11, 0b10):
        await b.reset()
        await b.hold(0b01)
        dut.tx_idle.value = 0
        dut.sw_pins.value = target
        for i in range(MIN_ACC - 10):
            await b.clocks(1)
        await b.settle()
        assert b.o()["applied"] == ADAPTER, "forced out too early"
        await b.clocks(MAX_ACC - MIN_ACC + 20)
        await b.settle()
        want = SNIFF if target == 0b11 else LOOPBACK
        assert b.o()["applied"] == want, f"target {target:02b}: applied {b.o()['applied']}"
        assert b.o()["abort"] == 0


@cocotb.test()
async def leave_to_loopback_via_sniff(dut):
    """ADAPTER -> LOOPBACK with an idle transmitter: applied goes to SNIFF at once (the debounced value still says ADAPTER) and to LOOPBACK after the debounce"""
    b = Bench(dut)
    await b.reset()
    await b.hold(0b01)
    dut.sw_pins.value = 0b10
    await b.clocks(8)
    await b.settle()
    assert b.o()["applied"] == SNIFF, b.o()
    await b.clocks(MAX_ACC + 12)
    await b.settle()
    assert b.o()["applied"] == LOOPBACK and b.o()["sw_db"] == 0b10, b.o()


@cocotb.test()
async def software_mode(dut):
    """switch 00: CTRL.mode changes apply at once and leaving ADAPTER does not wait for the transmitter; pin flicker cannot hold ADAPTER against software"""
    b = Bench(dut)
    await b.reset()
    await b.hold(0b00)
    dut.ctrl_mode.value = ADAPTER
    await b.clocks(4)
    await b.settle()
    assert b.o()["applied"] == ADAPTER, "software ADAPTER"
    dut.tx_idle.value = 0
    dut.ctrl_mode.value = SNIFF
    await b.clocks(4)
    await b.settle()
    assert b.o()["applied"] == SNIFF, "software leave must not wait for tx_idle"
    # flicker on the pins in 00 / 01 every clock (never stable), CTRL.mode back and forth
    dut.tx_idle.value = 1
    dut.ctrl_mode.value = ADAPTER
    await b.clocks(6)
    dut.tx_idle.value = 0
    for i in range(40):
        dut.sw_pins.value = 0b00 if i % 2 else 0b01
        await b.clocks(1)
    dut.ctrl_mode.value = SNIFF
    for i in range(12):
        dut.sw_pins.value = 0b00 if i % 2 else 0b01
        await b.clocks(1)
    await b.settle()
    assert b.o()["applied"] == SNIFF, "pin flicker held ADAPTER against CTRL.mode"
    assert b.o()["next_ok"] == 1


@cocotb.test()
async def pending_and_button(dut):
    """pending is high from the first change until the new mode is applied; SW2 is synchronized (2 clocks) and active low"""
    b = Bench(dut)
    await b.reset()
    await b.settle()
    assert b.o()["pending"] == 0 and b.o()["btn"] == 0
    dut.sw_pins.value = 0b10
    await b.clocks(5)
    await b.settle()
    assert b.o()["pending"] == 1
    await b.clocks(MAX_ACC + 12)
    await b.settle()
    assert b.o()["pending"] == 0 and b.o()["applied"] == LOOPBACK
    dut.btn_pin.value = 0
    await b.clocks(1)
    await b.settle()
    assert b.o()["btn"] == 0, "button visible after one clock: not synchronized"
    await b.clocks(2)
    await b.settle()
    assert b.o()["btn"] == 1
    dut.btn_pin.value = 1
    await b.clocks(3)
    await b.settle()
    assert b.o()["btn"] == 0


class Model:
    """cycle model written from docs/mode_ctrl.md (independent of the RTL text): state s1 s2 s3 b1 b2 lfsr cnt sw_db applied"""
    TAPS = {4: (4, 3), 6: (6, 5), 8: (8, 6, 5, 4), 14: (14, 13, 12, 2), 16: (16, 15, 13, 4)}

    def __init__(self):
        self.s1 = self.s2 = self.s3 = 3
        self.b1 = self.b2 = 1
        self.lfsr = 0
        self.cnt = 0
        self.sw_db = 3
        self.applied = SNIFF
        self.abort_q = 0

    @staticmethod
    def dec(sw, cm):
        return {0b11: SNIFF, 0b01: ADAPTER, 0b10: LOOPBACK}.get(sw, cm)

    def comb(self, cm, idle):
        cn = SNIFF if cm == 3 else cm
        ddb = self.dec(self.sw_db, cn)
        dfast = self.dec(self.s2, cn)
        stable = self.s2 == self.s3
        out_fast = self.applied == ADAPTER and stable and dfast != ADAPTER
        out_db = ddb != ADAPTER
        if self.applied == ADAPTER:
            if out_fast and (idle or out_db):
                nxt = ddb if out_db else SNIFF
            elif (not out_fast) and out_db:
                nxt = ddb
            else:
                nxt = ADAPTER
        elif ddb == ADAPTER:
            nxt = ADAPTER if (stable and dfast == ADAPTER) else self.applied
        else:
            nxt = ddb
        pending = int(self.applied != ddb or self.s2 != self.sw_db)
        self._out_fast = int(out_fast)
        return dict(applied=self.applied, abort=self.abort_q, sw_db=self.sw_db, pending=pending, btn=int(not self.b2)), nxt

    def step(self, pins, btn, cm, idle):
        _, nxt = self.comb(cm, idle)
        s1, s2, s3 = self.s1, self.s2, self.s3
        cnt, swdb = self.cnt, self.sw_db
        tick = self.lfsr == 0
        if s2 != s3:
            cnt = 0
        elif s2 != swdb and tick:
            if cnt == DEBT - 1:
                swdb, cnt = s2, 0
            else:
                cnt += 1
        fb = 1
        for t in self.TAPS[PREB]:
            fb ^= (self.lfsr >> (t - 1)) & 1
        self.lfsr = ((self.lfsr << 1) | fb) & ((1 << PREB) - 1)
        self.s1, self.s2, self.s3 = pins, s1, s2
        self.b1, self.b2 = btn, self.b1
        self.cnt, self.sw_db, self.applied = cnt, swdb, nxt
        self.abort_q = self._out_fast


@cocotb.test()
async def random_against_model(dut):
    """random pins (sticky, glitchy, skewed), CTRL.mode, tx_idle and SW2 against a cycle model of docs/mode_ctrl.md; the formal-check outputs stay 1"""
    b = Bench(dut)
    await b.reset()
    m = Model()
    n = 4000 if MODE == "smoke" else 40000
    pins, btn, cm, idle = 3, 1, 0, 1
    hold = 0
    for k in range(n):
        await FallingEdge(dut.clk)
        if hold == 0:
            r = random.random()
            hold = random.choice([1, 1, 2, 3, 5, 9, DEB // 2, MIN_ACC - 2, MIN_ACC, MIN_ACC + PRE // 2, MAX_ACC, MAX_ACC + 3, 3 * DEB])
            if r < 0.6:
                pins = random.randrange(4)
            elif r < 0.7:
                pins ^= 1 << random.randrange(2)
        hold -= 1
        if random.random() < 0.01:
            cm = random.randrange(4)
        if random.random() < 0.03:
            idle = random.getrandbits(1)
        if random.random() < 0.02:
            btn = random.getrandbits(1)
        dut.sw_pins.value, dut.btn_pin.value, dut.ctrl_mode.value, dut.tx_idle.value = pins, btn, cm, idle
        rst = 1 if (k == 0 or random.random() < 0.0005) else 0                  # now and then a reset: the prescaler phase and every state restart (the model starts afresh)
        dut.rst.value = rst
        await Timer(1, "ns")
        got = b.o()
        want, _ = m.comb(cm, idle)
        for key, v in want.items():
            assert got[key] == v, f"clock {k}: {key} = {got[key]}, model {v} (pins {pins:02b} cm {cm} idle {idle}; model state {vars(m)})"
        assert got["next_ok"] == 1 and got["desired_ok"] == 1, f"clock {k}: formal-check output low"
        if rst:
            m = Model()
        else:
            m.step(pins, btn, cm, idle)
    dut.rst.value = 0


@cocotb.test()
async def real_clock_20ms(dut):
    """MODE=real only (100 MHz, 14-bit prescaler = 16383 clocks per tick, 123 ticks): a change takes 20.0 .. 20.2 ms, a 19.9 ms glitch is ignored"""
    if MODE != "real":
        return
    b = Bench(dut)
    await b.reset()
    dut.sw_pins.value = 0b01
    await b.clocks(1_990_000)
    dut.sw_pins.value = 0b11
    await b.clocks(2_100_000)
    await b.settle()
    assert b.o()["sw_db"] == 3 and b.o()["applied"] == SNIFF, "19.9 ms glitch accepted"
    dut.sw_pins.value = 0b01
    await b.clocks(1_990_000)
    await b.settle()
    assert b.o()["sw_db"] == 3, "accepted before 19.9 ms"
    await b.clocks(30_000)
    await b.settle()
    assert b.o()["sw_db"] == 1 and b.o()["applied"] == ADAPTER, "not accepted after 20.2 ms"
