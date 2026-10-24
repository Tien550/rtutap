"""Helpers shared by the uart_rx / uart_tx testbenches (import only inside the cocotb process; needs CLK_HZ in the environment).

MODE: smoke = Icarus cross-check (reduced), fast = everyday Verilator set, full = whole baud matrix, volume = 10k-byte runs.
"""

import os
import random
from pathlib import Path

from common.cocotb_util import clock_period_ps
from common.matrix import BAUD_LIST

MODE = os.environ.get("MODE", "fast")
SMOKE = MODE == "smoke"
# parallel cells: a full-matrix / volume cell may be restricted to one baud / one parity-stop combo (index into ALL_COMBOS)
ONLY_BAUD = int(os.environ["ONLY_BAUD"]) if os.environ.get("ONLY_BAUD") else None
ONLY_COMBO = int(os.environ["ONLY_COMBO"]) if os.environ.get("ONLY_COMBO") else None
CLK_HZ = int(os.environ["CLK_HZ"])
PERIOD_PS = clock_period_ps(CLK_HZ)

PAR_NONE, PAR_EVEN, PAR_ODD = 0, 1, 2
ALL_COMBOS = [(p, s2) for s2 in (0, 1) for p in (PAR_NONE, PAR_EVEN, PAR_ODD)]  # (parity, two stop bits)
COMBOS = [(PAR_NONE, 1), (PAR_EVEN, 0)] if SMOKE else ALL_COMBOS  # smoke (Icarus) = N2 and E1 only
SPECIAL_BYTES = (0x00, 0xFF, 0x55, 0xAA, 0x01, 0x80)


def volume_combos():
    return [ALL_COMBOS[ONLY_COMBO]] if ONLY_COMBO is not None else ALL_COMBOS


def single_bauds():
    """Bauds for the single-baud tests (framing, break, offset sweep, ...): fast/smoke 115200; full 115200/38400/9600,
    restricted to ONLY_BAUD when that is one of them (other matrix cells only run the random-byte tests)."""
    full = [115200, 38400, 9600]
    return [b for b in full if ONLY_BAUD in (None, b)] if MODE == "full" else [115200]


def cfg_word(par, stop2):
    return par | (stop2 << 2)


def combo_name(par, stop2):
    return f"{'NEO'[par]}{2 if stop2 else 1}"


def char_bits(par, stop2):
    return 1 + 8 + (1 if par else 0) + 1 + stop2


def parity_bit(byte, par):
    ones = bin(byte).count("1") & 1
    return ones if par == PAR_EVEN else ones ^ 1


def char_levels(byte, par, stop2, bad_parity=False, stop_low=()):
    """Bit levels of one character: start, 8 data LSB first, optional parity, stop bit(s). stop_low = indices of stops held low."""
    lv = [0] + [(byte >> i) & 1 for i in range(8)]
    if par:
        lv.append(parity_bit(byte, par) ^ (1 if bad_parity else 0))
    stops = [0 if i in stop_low else 1 for i in range(1 + stop2)]
    return lv + stops


def cells():
    """Baud rates to run at this CLK_HZ: fast = cells that are cheap to simulate, full = the whole matrix."""
    if MODE == "full":
        return [ONLY_BAUD] if ONLY_BAUD else list(BAUD_LIST)
    if SMOKE:
        return [115200]
    return [b for b in BAUD_LIST if CLK_HZ // b <= 5300 or (CLK_HZ == 12_000_000 and b == 1200)]


def nbytes(baud, par, stop2):
    """Bytes per (cell, combo): bounded by a simulated-clock budget."""
    budget, nmax = (4_000_000, 200) if MODE == "full" else (500_000, 40)
    per_char = char_bits(par, stop2) * CLK_HZ / baud
    return int(max(6, min(nmax, budget // per_char)))


def random_bytes(n):
    out = [random.choice(SPECIAL_BYTES) for _ in range(min(n // 4, len(SPECIAL_BYTES)))]
    out += [random.randrange(256) for _ in range(n - len(out))]
    random.shuffle(out)
    return out




def report_dir():
    d = Path(os.environ.get("RTUTAP_CACHE", Path.home() / ".cache" / "rtutap")) / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d
