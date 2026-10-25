"""Edge-event logs for the tx testbenches (runs inside the cocotb process).

Every watched signal gets its own monitor that records (sim time in ps, value) on each change of that signal and reads nothing
else, so a simulator that fires the callback before the other registers of the same clock edge have settled (Icarus) cannot
produce an inconsistent snapshot. Cross-signal checks are done afterwards with `at()` (the value after all events at time <= t).
Clock phase: signals driven from the testbench at a falling edge are sampled by the DUT at the next rising edge, i.e. half a period later.
"""

import bisect

import cocotb
from cocotb.triggers import Edge, FallingEdge, RisingEdge
from cocotb.utils import get_sim_time


class EdgeLog:
    def __init__(self, dut, names):
        self.dut = dut
        self.log = {}
        for n in names:
            sig = getattr(dut, n)
            v = sig.value
            self.log[n] = [(get_sim_time("ps"), int(v) if v.is_resolvable else 0)]
            cocotb.start_soon(self._mon(n, sig))

    async def _mon(self, name, sig):
        while True:
            await Edge(sig)
            v = sig.value
            if v.is_resolvable:
                self.log[name].append((get_sim_time("ps"), int(v)))

    def at(self, name, t):
        """Value of the signal after all events at time <= t."""
        lst = self.log[name]
        i = bisect.bisect_right([e[0] for e in lst], t)
        return lst[i - 1][1] if i else lst[0][1]

    def times(self, name, value):
        """Times of the events that set `name` to `value`."""
        return [t for t, v in self.log[name][1:] if v == value]

    def clear(self):
        for n, lst in self.log.items():
            self.log[n] = [lst[-1]]


async def clock_phase(dut, period_ps):
    """Phase of the rising clock edges: they are at phase + k * period_ps."""
    await RisingEdge(dut.clk)
    return get_sim_time("ps") % period_ps


async def next_fall(dut):
    await FallingEdge(dut.clk)
    return get_sim_time("ps")
