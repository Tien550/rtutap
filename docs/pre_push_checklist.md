# Pre-push checklist

CI only runs after the first push, so everything below is **unverified until then**. Work through this list before
the user pushes (and again when something in it changes).

## CI (`.github/workflows/ci.yml`)

- [ ] **Update ci.yml to the current test flow** (it still describes the Phase 0 skeleton):
  - install `pytest-xdist` next to cocotb/pytest (the Makefile uses `-n auto` only if it is importable; without it the
    suite still runs, just serially);
  - the testbench tops now generate their own clock, so Verilator is built with `--timing`
    (`tb/common/simrun.py` adds it; `make lint` passes it too) — check the runner's Verilator accepts it;
  - the gate commands: `make lint`, `make test` (fast set), and decide whether CI should also run `make test-full`
    (about the length of a phase gate; see the wall-clock number in the Phase 1 report);
  - **decision (user): CI also runs `make mutate`** (new step after `make test-rtl`; the `rtl` job runs `test-rtl`, which skips mutation checks).
    Implement it in ci.yml together with the other updates in this list;
  - the `rtl` job runs `make test-rtl`; tests are now under `tb/<module>/` with pytest marker `full`.
- [ ] **Verify the pinned OSS CAD Suite release** (`version: "2026-10-23"`): the tag exists upstream, but its tool
  versions were never compared with the minimums in `scripts/check_toolchain.sh` (Icarus ≥ 12.0, Verilator ≥ 5.032,
  Yosys ≥ 0.52, cocotb ≥ 2.0). The `check_toolchain.sh --ci` step prints them: read that output on the first run and
  bump the pin deliberately if a minimum is not met. Also confirm that cocotb's Icarus/Verilator runners work with the
  suite's binaries (the venv cocotb is pip-installed, the simulators come from the suite).
- [ ] CI uses `ubuntu-latest` with Python 3.12; local WSL uses 3.14 — expect to fix at most small compatibility issues.
- [ ] `make synth` in CI uses the suite's Yosys, local runs use 0.52: the LUT4 numbers can differ slightly.

## Repository

- [ ] `git status` clean, nothing from `backups/`, `*.bin *.inc *.prg *.elf *.hex .pio/` staged (see `.gitignore`).
- [ ] No CRLF in `*.v *.py *.sh Makefile *.yml` (`git ls-files --eol`).
- [ ] `make mutate` green (it is part of `make test-full`).
- [ ] `make prove-de` green (Yosys SAT proof that the DE pin of `tx_path` is 0 for every internal state unless `mode == ADAPTER`; part of
  `make lint`, `make test` and `make test-full`). **CI: add it as its own step** next to `make lint` (needs `yosys` in the CI image: the
  OSS CAD Suite has it) and keep it in the `make test-full` job; check that the suite's Yosys accepts `sat -seq 1 -prove` the same way as
  the local 0.52 (`scripts/prove_de.sh` prints PROVEN / FAILED per mode and checks that mode 01 *can* drive DE, so a vacuous proof fails).
- [ ] `make test-full` green with the seed printed in the log (a failing run prints `RTUTAP_SEED=<n>`).

## USB identity (before any push / release of the USB firmware)

- [ ] **Request a PID under VID 0x1209 from pid.codes** -- the request is drafted in [pid_codes_request.md](pid_codes_request.md) (requirements, the two files of the pull request, the places to change afterwards); it needs a PUBLIC repository, so it is **not due for the first push of a private repository**, only before the repository is made public or the firmware is handed to third parties.
- [ ] USB serial string = the flash unique ID (or the documented fallback); product / manufacturer strings final.

## Licences

- [x] `LICENSE` (MIT), `THIRD_PARTY.md`, `LICENSES/`, Apache-2.0 notice on `ahb2apb.v`.
- [ ] Open, on hold (owner, 2026-10-26): confirm the copyright holder line, and the vendor's terms for the example files (evidence and options: [vendor_licence_question.md](vendor_licence_question.md)).

## Open items to re-check

- [ ] Facts tagged **[U]** in `docs/ag32/` that a phase depended on (device LUT/FF totals, FPGA max clock, USB wiring).
