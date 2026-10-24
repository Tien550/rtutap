"""cocotb tests for crc16_modbus (SPEC section 5: `01 03 00 00 00 01` -> CRC bytes `84 0A`; random frames vs a Python
reference; residual = 0).

The bench drives the inputs on the falling clock edge and samples the outputs on the next one, i.e. after exactly one
rising edge: `cycle()` returns the state the DUT holds after that clock. Every sampled state is compared with the
reference, and `ok == (crc == 0)` is checked on every cycle.
"""

import os
import random
import re
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge

from common.cocotb_util import reset
from common.crc import INIT, append_crc, crc16, from_bits, to_bits

NFRAMES = int(os.environ["NFRAMES"])    # random frames per random test
NTRIALS = int(os.environ["NTRIALS"])    # random burst trials
REPO = Path(__file__).resolve().parents[2]

# Lengths that matter to the frame detector (SPEC: min 4, max 256 bytes) plus the extremes of the byte counter.
EDGE_LENGTHS = (1, 2, 3, 4, 5, 8, 255, 256)


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.state = None           # (crc, ok) after the last cycle

    async def setup(self, do_reset=True):
        d = self.dut
        d.rst.value = 1 if do_reset else 0
        d.clear.value = 0
        d.valid.value = 0
        d.data.value = 0
        if do_reset:
            await reset(d)
        await FallingEdge(d.clk)
        self.state = self.sample()

    def sample(self):
        crc, ok = int(self.dut.crc.value), int(self.dut.ok.value)
        assert ok == (crc == 0), f"ok={ok} but crc=0x{crc:04X}"
        return crc, ok

    async def cycle(self, *, clear=0, valid=0, data=0, rst=0):
        d = self.dut
        d.rst.value, d.clear.value, d.valid.value, d.data.value = rst, clear, valid, data
        await FallingEdge(d.clk)
        self.state = self.sample()
        return self.state

    async def idle(self, n, *, clear=0):
        """n clocks with valid low and random data on the bus: the register must not move (clear aside)."""
        for _ in range(n):
            before = self.state[0]
            crc, _ = await self.cycle(clear=clear, valid=0, data=random.randrange(256))
            assert crc == (INIT if clear else before), f"crc 0x{before:04X} -> 0x{crc:04X} with valid low, clear={clear}"

    async def feed(self, data, *, exp=INIT, first_clear=True, gap_prob=0.0, tag=""):
        """Fold `data` in, checking the register after every byte. With first_clear the first byte carries clear (the
        frame-start usage); the caller says what the register holds before (exp) when first_clear is False."""
        for i, byte in enumerate(data):
            if gap_prob and random.random() < gap_prob:
                await self.idle(random.randint(1, 4))
            clear = 1 if (first_clear and i == 0) else 0
            crc, _ = await self.cycle(clear=clear, valid=1, data=byte)
            exp = crc16([byte], INIT if clear else exp)
            assert crc == exp, f"{tag} byte {i} (0x{byte:02X}): crc 0x{crc:04X}, expected 0x{exp:04X}"
        return exp

    async def frame(self, data, **kw):
        """One complete frame: clear (combined with the first byte, or alone) + bytes."""
        if random.random() < 0.3:   # separate clear cycle, then the bytes
            crc, _ = await self.cycle(clear=1)
            assert crc == INIT, f"clear alone: crc 0x{crc:04X}"
            return await self.feed(data, first_clear=False, exp=INIT, **kw)
        return await self.feed(data, **kw)


def random_frame(length=None):
    n = length or random.choice(EDGE_LENGTHS + (random.randint(1, 256),) * 4)
    return bytes(random.randrange(256) for _ in range(n))


@cocotb.test()
async def known_vectors(dut):
    """SPEC vector, the standard CRC-16/MODBUS check value, empty frame, and all 256 single-byte frames."""
    b = Bench(dut)
    await b.setup()
    await b.feed(bytes.fromhex("010300000001"))
    crc, ok = b.state
    assert crc == 0x0A84 and (crc & 0xFF, crc >> 8) == (0x84, 0x0A), f"01 03 00 00 00 01 -> 0x{crc:04X}, expected bytes 84 0A"
    assert not ok
    await b.feed(b"123456789")
    assert b.state[0] == 0x4B37, f"check value 0x{b.state[0]:04X}"
    crc, ok = await b.cycle(clear=1)
    assert (crc, ok) == (0xFFFF, 0), "empty frame"
    for value in range(256):
        await b.feed(bytes([value]), tag=f"single byte 0x{value:02X}")
    # the wire order: low byte, then high byte, brings the register to 0 (ok = 1)
    await b.frame(bytes.fromhex("01030000000184" "0A"))
    assert b.state == (0, 1), f"residual of the SPEC frame + CRC: {b.state}"


@cocotb.test()
async def reset_value(dut):
    """rst gives 0xFFFF (ok = 0) and wins over valid and clear."""
    b = Bench(dut)
    await b.setup()
    await b.feed(random_frame(10))
    assert await b.cycle(rst=1, valid=1, data=0x55) == (0xFFFF, 0), "rst with valid"
    assert await b.cycle(rst=1, clear=1, valid=1, data=0xAA) == (0xFFFF, 0), "rst with valid and clear"
    await b.feed(random_frame(10))
    assert await b.cycle(rst=1) == (0xFFFF, 0), "rst mid frame"
    await b.idle(3)
    await b.feed(b"123456789", first_clear=False, exp=0xFFFF)  # a frame after reset needs no clear
    assert b.state[0] == 0x4B37


def declared_regs(path):
    """Names of every module-level `reg` declared in a Verilog file (function-local variables are not registers)."""
    text = re.sub(r"//[^\n]*", "", (REPO / path).read_text())
    text = re.sub(r"\bfunction\b.*?\bendfunction\b", "", text, flags=re.S)
    names = set()
    for m in re.finditer(r"\breg\b\s*(?:\[[^\]]*\]\s*)?(\w+)", text):
        names.add(m.group(1))
    return names


@cocotb.test()
async def power_up_without_reset(dut):
    """FPGA configuration state: every register 0, no reset pulse. crc = 0 and ok = 1 until the first clear."""
    regs = declared_regs("rtl/crc16_modbus.v")
    assert "crc_r" in regs, f"register scan broken: {regs}"
    b = Bench(dut)
    await b.setup(do_reset=False)
    for name in sorted(regs):
        getattr(dut.u_crc, name).value = 0
    await ClockCycles(dut.clk, 2)
    for _ in range(5):
        assert await b.cycle() == (0, 1), "power-up state is not crc = 0, ok = 1"
    assert await b.cycle(clear=1) == (0xFFFF, 0), "first clear"
    await b.feed(b"123456789", first_clear=False, exp=0xFFFF)
    assert b.state[0] == 0x4B37


@cocotb.test()
async def clear_semantics(dut):
    b = Bench(dut)
    await b.setup()
    # clear mid-frame: only the bytes after it count
    await b.feed(random_frame(7))
    tail = random_frame(9)
    await b.feed(tail, first_clear=True, tag="clear mid-frame")
    assert b.state[0] == crc16(tail)
    # clear with valid in the same clock folds the byte into the init value
    for byte in (0x00, 0x01, 0x80, 0xFF, random.randrange(256)):
        crc, _ = await b.cycle(clear=1, valid=1, data=byte)
        assert crc == crc16([byte]), f"clear+valid 0x{byte:02X}: 0x{crc:04X}"
    # clear held for several clocks: every valid byte starts from the init value
    for _ in range(4):
        byte = random.randrange(256)
        crc, _ = await b.cycle(clear=1, valid=1, data=byte)
        assert crc == crc16([byte]), "clear held high"
    # clear alone sets 0xFFFF and holds it; random data on the bus is ignored
    assert await b.cycle(clear=1) == (0xFFFF, 0)
    await b.idle(5)
    assert b.state == (0xFFFF, 0)
    await b.idle(3, clear=1)
    # clear after a frame that ended in the residual state
    await b.frame(append_crc(random_frame(12)))
    assert b.state == (0, 1)
    assert await b.cycle(clear=1) == (0xFFFF, 0), "clear leaves the residual state"


@cocotb.test()
async def random_frames(dut):
    """Random frames vs the reference: gaps with valid low (value held), back-to-back valid, both clear styles; every
    frame is also run again with its CRC appended low byte first: residual 0, ok = 1."""
    b = Bench(dut)
    await b.setup()
    for n in range(NFRAMES):
        data = random_frame()
        gap_prob = random.choice((0.0, 0.0, 0.1, 0.5))
        crc = await b.frame(data, gap_prob=gap_prob, tag=f"frame {n}")
        assert crc == crc16(data)
        low, high = crc & 0xFF, crc >> 8
        await b.feed(bytes([low]), first_clear=False, exp=crc, gap_prob=gap_prob, tag=f"frame {n} CRC low")
        await b.feed(bytes([high]), first_clear=False, exp=crc16([low], crc), gap_prob=gap_prob, tag=f"frame {n} CRC high")
        assert b.state == (0, 1), f"frame {n}: residual {b.state} for {data.hex()}"
        if random.random() < 0.3:
            await b.idle(random.randint(1, 20))     # the residual state holds while idle
            assert b.state == (0, 1)


def flip_burst(frame, start, length, middle):
    """Flip a burst of `length` consecutive bits, in the CRC's serial bit order (LSB first within a byte, bytes in
    frame order), starting at bit `start`: the first and the last bit of the burst are flipped, `middle` (length - 2
    bits) says which of the bits in between are flipped. A burst crosses byte boundaries like any other bits."""
    bits = to_bits(frame)
    mask = [1] + list(middle) + [1] if length > 1 else [1]
    assert len(mask) == length and start + length <= len(bits)
    for k, flip in enumerate(mask):
        bits[start + k] ^= flip
    return from_bits(bits)


async def check_detected(b, frame, what):
    await b.feed(frame, first_clear=True, tag=what)
    assert b.state[1] == 0 and b.state[0] != 0, f"{what}: corrupted frame {frame.hex()} not detected (crc 0x{b.state[0]:04X})"


@cocotb.test()
async def corruption_detected(dut):
    """A CRC-16 detects EVERY burst error of length <= 16, so these are asserted and nothing else is.

    Why: viewed as polynomials in the serial bit order (LSB first within a byte, bytes in frame order, which is the
    order this CRC shifts them in), an error burst of length L is x^k * B(x) with B of degree L - 1 (first and last bit
    set). A frame is accepted only if its error polynomial is a multiple of the degree-16 generator; for L <= 16 the
    factor B has degree <= 15 and a non-zero constant term, so it cannot be divisible by the generator, and x^k is
    coprime to it. The init value does not matter (it adds the same constant to every frame of a given length). A burst
    of length 17 or more IS missed with probability about 2^-16, and random multi-byte damage likewise, so asserting
    those would make the test flaky; they are deliberately not tested. Bursts are defined in the CRC's own bit order:
    16 adjacent bits in another order (e.g. MSB first within a byte) are not a burst for this CRC.
    """
    b = Bench(dut)
    await b.setup()
    # (1) every single bit and every burst length 2..16 at every start position of one short frame
    frame = append_crc(random_frame(6))
    nbits = 8 * len(frame)
    assert (await b.frame(frame)) == 0
    for pos in range(nbits):
        await check_detected(b, flip_burst(frame, pos, 1, ()), f"single bit {pos}")
    for length in range(2, 17):
        for start in range(nbits - length + 1):
            middle = [random.getrandbits(1) for _ in range(length - 2)]
            await check_detected(b, flip_burst(frame, start, length, middle), f"burst L={length} at {start}")
    # (2) random frames and random bursts, including ones that cross byte boundaries and reach into the CRC bytes
    for n in range(NTRIALS):
        frame = append_crc(random_frame(random.choice((1, 2, 3, 4, random.randint(1, 40)))))
        nbits = 8 * len(frame)
        length = random.randint(1, min(16, nbits))
        start = random.randint(0, nbits - length)
        middle = [random.getrandbits(1) for _ in range(max(0, length - 2))]
        await check_detected(b, flip_burst(frame, start, length, middle), f"trial {n} burst L={length} at {start}")
    # sanity of the test itself: an undamaged frame is still accepted afterwards
    await b.frame(frame)
    assert b.state == (0, 1)
