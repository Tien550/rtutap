"""Mutation checks (pytest side): damage the RTL on purpose and require the testbench to fail on every mutant.

A module's test file lists its mutants as (name, rtl_path, edits). `edits` is one (old, new) pair or a list of them; each
`old` must occur exactly once in the file, so a mutant can never silently become a no-op when the RTL changes. The
mutated copy is written to $RTUTAP_CACHE/mutants/<module>/<name>/ and the module's fast testbench is built against it.

A mutant counts as caught only if cocotb ran and at least one test case FAILED. A build error, a crash or a run without
results is an error of the harness, not a caught mutant. The unmodified RTL goes through the same path first (baseline
must pass). A surviving mutant fails the check: the mutant is never weakened to make it pass, the survivor is reported.

Mutation runs are slow and are not part of `make test`: they carry the pytest marker `mutation` (`make mutate`,
`make mutate-<module>`; `make test-full` runs them). The report (markdown table: mutant, caught by) goes to
$RTUTAP_CACHE/reports/<module>_mutation.md and is copied into docs/ by hand when it changes.
"""

import multiprocessing
import os
import signal
import time
import warnings
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from common.simrun import CACHE, REPO, run_cocotb

# Mutants run in parallel from a thread pool and each one forks a watchdog-supervised child. The children only start a
# simulator build/run (subprocesses) and never touch state of the other threads, so Python 3.12+'s generic
# "multi-threaded fork" warning is noise here.
warnings.filterwarnings("ignore", message=".*multi-threaded, use of fork.*", category=DeprecationWarning)

# Mutated builds must not touch the real reports (some testbenches write measurements): they get a scratch cache dir.
SCRATCH_CACHE = CACHE / "mutants" / "scratch"
RUN_TIMEOUT_S = 900     # one build + simulation; a mutant that hangs the simulation is a testbench bug (missing timeout)


def mutation_env():
    SCRATCH_CACHE.mkdir(parents=True, exist_ok=True)
    return {"RTUTAP_CACHE": str(SCRATCH_CACHE)}


def _cases(sim_module, sim, tag):
    root = ET.parse(CACHE / "sim" / sim_module / f"{sim}_{tag}" / "results.xml").getroot()
    ran, failed = [], []
    for tc in root.iter("testcase"):
        ran.append(tc.get("name"))
        if tc.find("failure") is not None or tc.find("error") is not None:
            failed.append(tc.get("name"))
    return failed, ran


def _child(conn, kwargs):
    os.setsid()                                         # own process group: the watchdog can kill the simulator too
    try:
        run_cocotb(**kwargs)
        conn.send("ok")
    except (AssertionError, SystemExit):                # the cocotb runner exits when a test fails
        conn.send("failed")
    except BaseException as e:                          # build error, crash: reported by the parent
        conn.send(f"error: {e!r}")


def _run_watched(**kwargs):
    """run_cocotb in a child process with a wall-clock limit. Returns True if all tests passed, False if some failed."""
    ctx = multiprocessing.get_context("fork")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(child, kwargs))
    proc.start()
    proc.join(RUN_TIMEOUT_S)
    if proc.is_alive():
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.join()
        raise TimeoutError(f"{kwargs['module']}/{kwargs['tag']}: still running after {RUN_TIMEOUT_S} s, killed: "
                           f"the testbench hangs on this RTL, give its waits a timeout")
    msg = parent.recv() if parent.poll() else f"error: child exited with {proc.exitcode} without a result"
    assert msg in ("ok", "failed"), f"{kwargs['module']}/{kwargs['tag']}: {msg}"
    return msg == "ok"


def run_bench(sim_module, sim, tag, **kwargs):
    """run_cocotb(...) and return (failed test names, all test names). Raises if the run broke in any other way."""
    (CACHE / "sim" / sim_module / f"{sim}_{tag}" / "results.xml").unlink(missing_ok=True)   # never read a stale one
    if not _run_watched(module=sim_module, sim=sim, tag=tag, **kwargs):
        failed, ran = _cases(sim_module, sim, tag)      # no results.xml (build error, crash): raises here
        assert failed, f"{sim_module}/{tag}: the run failed but no cocotb test failed (harness problem)"
        return failed, ran
    return _cases(sim_module, sim, tag)


def _apply(text, edits, what):
    if isinstance(edits, tuple):
        edits = [edits]
    for old, new in edits:
        assert text.count(old) == 1, f"mutant {what}: {old!r} occurs {text.count(old)}x"
        text = text.replace(old, new)
    return text


def check_mutants(*, module, files, mutants, run, report=None, workers=None, profiles=()):
    """Run the baseline and every mutant. `files`: every RTL file the testbench builds (repo-relative paths);
    `run(overrides, tag)` builds the testbench with {rtl_path: replacement_path} substituted and returns
    (failed test names, all test names).

    A mutant is (name, rtl_path, edits) or (name, rtl_path, edits, profile). A profile selects a targeted fast subset
    (cell and tests) for that mutant: `run(overrides, tag, profile)` is then called, and the baseline is run once per
    profile in `profiles` so that every profile is proven to pass on the unmodified RTL.

    Mutants run `workers` at a time (default $RTUTAP_MUT_WORKERS or 4); each has its own build directory (its tag).
    The report ends with the wall-clock time of the whole check."""
    names = [m[0] for m in mutants]
    assert len(set(names)) == len(names)
    work = CACHE / "mutants" / module
    workers = workers or int(os.environ.get("RTUTAP_MUT_WORKERS", "4"))
    t_start = time.monotonic()

    def materialize(name, per_file):
        d = work / name
        d.mkdir(parents=True, exist_ok=True)
        out = {}
        for f, edits in per_file.items():
            text = _apply((REPO / f).read_text(), edits, name) if edits else (REPO / f).read_text()
            (d / f.replace("/", "_")).write_text(text)
            out[f] = str(d / f.replace("/", "_"))
        return out

    baseline_dir = materialize("baseline", {f: None for f in files})
    for prof in (list(profiles) or [None]):
        failed, ran = run(baseline_dir, "baseline" + (f"_{prof}" if prof else ""), *([prof] if prof else []))
        assert not failed, f"{module}: the unmodified RTL fails through the mutation path{f' (profile {prof})' if prof else ''}: {failed}"

    def one(m):
        name, f, edits, *rest = m
        prof = rest[0] if rest else None
        failed, ran = run(materialize(name, {f: edits}), name, *([prof] if prof else []))
        return name, failed, ran

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, mutants))          # keeps the order of `mutants`; a harness error re-raises here
    rows, escaped = [], []
    for name, failed, ran in results:
        if failed:
            rows.append((name, "all %d tests" % len(ran) if len(failed) == len(ran) else ", ".join(failed)))
        else:
            escaped.append(name)
            rows.append((name, "**SURVIVED**"))
    caught = len(mutants) - len(escaped)
    elapsed = time.monotonic() - t_start
    summary = (f"mutation {module}: {caught}/{len(mutants)} caught" + (f", SURVIVED: {', '.join(escaped)}" if escaped else "")
               + f" (wall {elapsed:.0f} s, {workers} workers)")
    table = ["| Mutant | Caught by |", "|---|---|"] + [f"| `{n}` | {c} |" for n, c in rows]
    out = CACHE / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{report or module}_mutation.md").write_text(summary + "\n\n" + "\n".join(table) + "\n")
    print("\n" + summary + "\n" + "\n".join(table))
    assert not escaped, summary
