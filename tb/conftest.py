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


def pytest_report_header(config):
    return f"rtutap seed: {SEED}  (repeat with RTUTAP_SEED={SEED} make test)"


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if exitstatus != 0:
        terminalreporter.write_line(f"FAILED with seed {SEED}: repeat with RTUTAP_SEED={SEED} make test")
