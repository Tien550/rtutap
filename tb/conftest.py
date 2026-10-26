"""pytest setup for the RTL testbenches: one seed per run, printed on failure."""

import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # `import common.simrun`

SEED = int(os.environ.get("RTUTAP_SEED") or random.SystemRandom().randrange(1, 2**31))
random.seed(SEED)
# pytest-xdist workers inherit the environment: every worker uses this seed, so a failing parallel run is reproduced
# serially (and in any order) with RTUTAP_SEED=<n>. Each test cell seeds its own cocotb process from it.
os.environ["RTUTAP_SEED"] = str(SEED)


@pytest.fixture(scope="session")
def seed():
    """Seed for the cocotb process and for any Python-side randomness."""
    return SEED


def pytest_configure(config):
    config.addinivalue_line("markers", "full: volume / full-matrix test, run by `make test-full` only")
    config.addinivalue_line("markers", "mutation: mutation check, run by `make mutate` (and `make test-full`) only")


# --- CI subset (docs/ci.md) -----------------------------------------------------------------------------------------------
# `make test-ci` (RTUTAP_CI=1) keeps these directories whole and, for the three heavy modules, only the listed cheapest cell of each. Measured with 10 parallel workers
# (2026-10-26): the kept set is about 600 CPU-seconds, the three heavy modules together 1900 (frame_detector 643, rtutap_core 824, tx_path 449). Everything else
# (the full clock / baud matrix, volume runs, mutation checks) is local only: `make test`, `make test-full`, `make mutate`.
# The subset runs as two parallel CI jobs (RTUTAP_CI_SHARD=1 or 2, about 300 CPU-seconds each by the same measurement); without RTUTAP_CI_SHARD both shards run (make test-ci locally).
CI_SHARDS = {
    "1": {"dirs": {"rtutap_core", "uart_rx", "uart_tx", "baud_gen"},
          "cells": {"rtutap_core/test_rtutap_core.py::test_rtutap_core[12MHz-38400-p2s1]"}},
    "2": {"dirs": {"auto_de", "platform", "crc16_modbus", "event_fifo", "mode_ctrl", "regs", "selftest", "timestamp"},
          "cells": {"tx_path/test_tx_path.py::test_prove_de",
                    "tx_path/test_tx_path.py::test_tx_path[12MHz-115200]",
                    "frame_detector/test_frame_detector.py::test_frame_detector[12MHz-115200]"}},
}
# rtutap_core is listed as a directory of shard 1 only to name its shard; its tests are selected by CELL, not as a whole directory
CI_CELL_ONLY_DIRS = {"rtutap_core"}


def _ci_selected(nodeid, shards):
    top = nodeid.split("/")[0]
    for sh in shards:
        if nodeid in CI_SHARDS[sh]["cells"]:
            return True
        if top in CI_SHARDS[sh]["dirs"] and top not in CI_CELL_ONLY_DIRS:
            return True
    return False


def pytest_collection_modifyitems(config, items):
    if os.environ.get("RTUTAP_CI") != "1":
        return
    shard = os.environ.get("RTUTAP_CI_SHARD", "")
    shards = [shard] if shard else list(CI_SHARDS)
    assert all(sh in CI_SHARDS for sh in shards), f"RTUTAP_CI_SHARD must be 1 or 2, not {shard!r}"
    keep, drop = [], []
    for item in items:
        (keep if _ci_selected(item.nodeid, shards) else drop).append(item)
    config.hook.pytest_deselected(items=drop)
    items[:] = keep


def pytest_report_header(config):
    return f"rtutap seed: {SEED}  (repeat with RTUTAP_SEED={SEED} make test)"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if exitstatus != 0:
        terminalreporter.write_line(f"FAILED with seed {SEED}: repeat with RTUTAP_SEED={SEED} make test")
