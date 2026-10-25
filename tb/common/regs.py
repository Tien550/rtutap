"""Register scan for the power-up-without-reset tests (runs inside the cocotb process)."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def declared_regs(path):
    """Names of every `reg` / `output reg` declared in a Verilog file."""
    text = re.sub(r"//[^\n]*", "", (REPO / path).read_text())
    names = set()
    kw = "output|input|inout|wire|reg|localparam|parameter|integer"
    for m in re.finditer(rf"\breg\b\s*(?:\[[^\]]*\]\s*)?(\w+(?:\s*,\s*(?!(?:{kw})\b)\w+)*)", text):
        names.update(n.strip() for n in m.group(1).split(","))
    return names


def zero_regs(scope, path, skip=()):
    """Deposit 0 into every register of the module in `path` that exists in the simulator scope; returns how many."""
    n = 0
    for name in sorted(declared_regs(path) - set(skip)):
        if hasattr(scope, name):
            try:
                getattr(scope, name).value = 0
                n += 1
            except Exception:       # arrays (memories) cannot be deposited as a whole
                pass
    return n
