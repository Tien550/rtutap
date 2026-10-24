"""Run one cocotb test module against one RTL top-level (pytest helper).

Build output goes to $RTUTAP_CACHE/sim/<module>/<sim>[_<tag>]/ (WSL ext4, never /mnt/d).
Set WAVES=1 to dump waveforms; `make waves-<module>` opens the newest dump in GTKWave.
"""

import fcntl
import os
from pathlib import Path

from cocotb_tools.runner import get_results, get_runner

REPO = Path(__file__).resolve().parents[2]
CACHE = Path(os.environ.get("RTUTAP_CACHE", Path.home() / ".cache" / "rtutap"))
TIMESCALE = ("1ns", "1ps")  # Icarus defaults to 1 s precision without it


def run_cocotb(*, module, toplevel, sources, cocotb_module, tb_dir,
               sim="icarus", parameters=None, env=None, tag="", seed=None, build_args=None):
    """Build `sources` with `sim`, run `cocotb_module`, raise AssertionError on any failure.

    sources are paths relative to the repo root; `parameters` are top-level HDL
    parameters; `env` is extra environment for the cocotb process (e.g. BAUD).
    """
    waves = os.environ.get("WAVES") == "1"
    build_dir = CACHE / "sim" / module / (f"{sim}_{tag}" if tag else sim)
    build_dir.mkdir(parents=True, exist_ok=True)
    lock = open(build_dir / ".lock", "w")  # parallel workers must never share a build directory: fail loudly
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError(f"{build_dir} is used by another test cell: give every cell its own `tag`") from None
    try:
        return _build_and_run(module, toplevel, sources, cocotb_module, tb_dir, sim, parameters, env, seed, build_args,
                              build_dir, waves)
    finally:
        lock.close()


def _build_and_run(module, toplevel, sources, cocotb_module, tb_dir, sim, parameters, env, seed, build_args, build_dir, waves):
    runner = get_runner(sim)
    runner.build(
        sources=[REPO / s for s in sources],
        hdl_toplevel=toplevel,
        parameters=parameters or {},
        build_dir=build_dir,
        always=True,
        timescale=TIMESCALE,
        waves=waves,
        build_args=(["--timing"] if sim == "verilator" else []) + list(build_args or []),
        log_file=build_dir / "build.log",
    )
    extra_env = {"PYTHONPATH": os.pathsep.join([str(tb_dir), str(REPO / "tb")])}
    extra_env.update({k: str(v) for k, v in (env or {}).items()})
    results = runner.test(
        hdl_toplevel=toplevel,
        test_module=cocotb_module,
        build_dir=build_dir,
        test_dir=build_dir,
        seed=seed,
        waves=waves,
        extra_env=extra_env,
        timescale=TIMESCALE,
        results_xml=str(build_dir / "results.xml"),
        log_file=build_dir / "sim.log",
    )
    total, failed = get_results(Path(results))
    assert total > 0, f"{module}/{sim}: no cocotb tests ran (see {build_dir / 'sim.log'})"
    assert failed == 0, f"{module}/{sim}: {failed}/{total} cocotb tests failed (see {build_dir / 'sim.log'})"
    return total
