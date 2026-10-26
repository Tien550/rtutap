# CI: a fast gate, not the full verification

`.github/workflows/ci.yml` runs on every push to `main` and on pull requests. It is a **fast gate (target: a few minutes, hard limit 20 minutes per job)**. The full verification stays local (CLAUDE.md: phase gates and the pre-push gate).

## What CI covers

| Job | Step | What it checks | Local equivalent |
|---|---|---|---|
| `rtl` | `scripts/check_toolchain.sh --ci` | tool minimums: Icarus 12.0, Verilator 5.032, Yosys 0.52, cocotb 2.0, pytest 8.0, xdist 3.0 | `make check` |
| `rtl` (matrix job "lint + SAT proofs") | `make lint` | `verilator --lint-only -Wall` on every RTL module, the self-test DUT and the AG32 wrapper with the vendor bridge; then the **SAT proofs** (`make prove-de`: DE pin 0 and TXD pin 1 outside ADAPTER, and the mode update rule) | `make lint` |
| `rtl` (matrix jobs "reduced tests 1/2" and "2/2") | `make test-ci` with `RTUTAP_CI_SHARD=1` / `2` | a **reduced RTL test subset** (below) | `make test` (superset) |
| `host` | `make test-host` | host tool pytest (`host/tests`, 56 tests: decoders, CRC, COBS, pairing, CLI, reconnect with a fake transport, analyze, simulator) | `make test-host` |

### The reduced RTL subset (`make test-ci`, defined in `tb/conftest.py`: `CI_WHOLE_DIRS`, `CI_CELLS`)
- **Whole test directories:** `baud_gen`, `crc16_modbus`, `event_fifo`, `mode_ctrl`, `regs`, `selftest`, `timestamp`, `uart_rx`, `uart_tx`, `auto_de`, `platform` (the AG32 wrapper and the firmware logic: formatter, ADAPTER, self-test judge, USB link logic with ASan / UBSan).
- **One cheapest cell of each heavy module:** `tx_path` (`test_prove_de`, `test_tx_path[12MHz-115200]`), `frame_detector` (`test_frame_detector[12MHz-115200]`), `rtutap_core` (`test_rtutap_core[12MHz-38400-p2s1]`).
- Measured with 10 parallel workers on 2026-10-26: the kept set is about 600 CPU-seconds; the three heavy modules together cost about 1900 CPU-seconds (frame_detector 643, rtutap_core 824, tx_path 449) and are mostly dropped. Timing on 2 CPUs: see the end of this file.

## What CI does NOT cover (local only)

- **The full RTL matrix** (all clock / baud / parity / stop cells) and **volume tests**: `make test-full`.
- **Mutation checks** (591 mutants: 491 RTL + 34 platform wrapper + 66 firmware): `make mutate`. About 55 minutes with 3 parallel workers on a 10-core PC. This is the claim in the README ("591/591 caught"); CI does not reproduce it.
- **Synthesis estimates** (`make synth`) and the **real FPGA flow** (Yosys + Supra, `run_synth.ps1`: LUT4 / Fmax gates): needs the AG32 toolchain, Windows.
- **Firmware build** (needs the AG32 SDK and PlatformIO) and **everything that touches the board** (flash, bench, logic-analyzer captures, ESP32 generator).
- **The ESP32 simulator unit tests** (`make -C tools/esp32_modbus_slave/test run`, plain g++): not in CI yet.

A green CI therefore means: the RTL lints cleanly, the DE-pin safety proofs hold, the core modules pass their basic tests, and the host tool works. It does **not** mean the project passed the pre-push gate. Run `make test-full` (includes `make mutate` and `make prove-de`) and `make lint` before every push that changes RTL, as CLAUDE.md requires.

## Design of the workflow (why it looks like this)

The first version stayed "in progress" for 40+ minutes. Causes found by reading it against the local numbers:
1. `make test-rtl` runs 93 tests; the CI venv installed only `cocotb pytest`, **no `pytest-xdist`**, so the Makefile ran them one after the other. Locally they take 7 min 44 s with 10 workers; serially it is an hour or more on a 2-core runner.
2. The OSS CAD Suite (about 0.7 GB, 2+ GB extracted) was fetched again in every run.
3. No `timeout-minutes` anywhere, so a stuck step ran until the 6-hour default.

Changes: `timeout-minutes` on every job (20 for `rtl`, 10 for `host`, 8 for the download step); the extracted suite is cached with `actions/cache` under the pinned release tag (`2026-10-23`, asset `oss-cad-suite-linux-x64-20261023.tgz`, downloaded with `curl --retry` only on a cache miss); Python packages are pinned in `requirements-ci.txt` (cocotb 2.1.0, pytest 9.1.1, pytest-xdist 3.8.0, pyserial 3.5 = what the project is tested with); `JOBS=2` for the 2-core runner; `concurrency` cancels a superseded run; `make synth` was removed from CI.
If a CI step is red, the log's step timings show whether it is the download, the lint, the proofs or the tests.

## Measured cost of the CI subset (2026-10-26)
`taskset -c 0,1 make test-ci JOBS=2` (two CPUs, like a GitHub runner of a private repository): **76 tests passed in 212 s** (3 min 32 s), selected from 220 collected (144 deselected). The lint plus the three proof scripts take about 2 minutes more on the same machine (full `make lint` was about 3 minutes with the proofs). Expected total with the cached CAD suite: 8 to 10 minutes; the first run after a cache miss adds the 0.7 GB download. The 20-minute job limit leaves a margin of about two.

## First red run and its cause (2026-10-26)
The `rtl` job passed; the `host` job failed in 4 s at `make test-host`. Reproduced locally (clean checkout of the pushed commit, a venv with only `requirements-ci.txt`, one CPU shared with two busy loops): the host tests are **flaky under CPU load**, about 4 % of the runs, in the new `tests/test_sim.py` (`test_device_simulator_protocol`, `test_end_to_end_sniff`). Cause: the device simulator pushed its banner / initial frame lines the instant the TCP connection was accepted, while pyserial's `Serial.open()` was still finishing; `open()` ends by draining the input buffer, so the data was discarded. Fixes: the simulator waits `connect_delay_s` (0.25 s, like the firmware's banner delay) before its first bytes; the tests wait for data with a deadline instead of reading once, and the sniff test stops the CLI when its output shows the last simulated line instead of after a fixed time. After the fix: 0 failures in 60 runs under the same load.

## Run times seen on GitHub (private repository, 2-core runner)
| Run | Commit | `rtl` job | `host` job | Note |
|---|---|---|---|---|
| #4 | `6068a29` | about 12 min (green) | red after 4 s | first run of the fast gate; host tests flaky (fixed in #5) |
| #5 | `03ac789` | 18 min 31 s | 13 s | green |
| #6 | `ab0f2e7` | 13 min 47 s | 16 s | green, total 13 min 51 s |
The old workflow (no xdist, no timeouts) needed 31 to 45 minutes and was cancelled. Since run #7 the `rtl` job is split into two parallel matrix jobs (lint + SAT proofs, reduced tests), each with the 20-minute limit, so that the wall time is the longer of the two; the CAD suite setup is paid by both (cached after the first run). The split keeps every test of the subset.

### Run #7 (`93a0657`, the matrix split), all green, total 10 min 29 s
| Job | Time |
|---|---|
| RTL lint + SAT proofs | 1 min 07 s |
| RTL reduced tests | 10 min 25 s |
| Host tool pytest | 14 s |
The wall time is the longest job (`reduced tests`): `make test-ci` takes about 9 minutes on the runner against 3.5 minutes on the development PC with two CPUs (about 2.5 times slower); the CAD suite setup from the cache is short (the lint job needs only 1 min 07 s in total). Margin to the 20-minute job limit: about 10 minutes.

## Test shards (since the run after #7)
`make test-ci` is split into two parallel jobs by `RTUTAP_CI_SHARD` (`tb/conftest.py`, `CI_SHARDS`), balanced by the measured CPU time (about 300 s each):
- **Shard 1 (40 tests):** `rtutap_core` (the one cell `test_rtutap_core[12MHz-38400-p2s1]`), `uart_rx`, `uart_tx`, `baud_gen`.
- **Shard 2 (36 tests):** `auto_de`, `platform`, `crc16_modbus`, `event_fifo`, `mode_ctrl`, `regs`, `selftest`, `timestamp`, and the cells of `tx_path` (`test_prove_de`, `test_tx_path[12MHz-115200]`) and `frame_detector` (`test_frame_detector[12MHz-115200]`).
- Checked locally: 40 + 36 = 76 = the subset, no test in both shards, the union is identical to the unsharded list; `RTUTAP_CI_SHARD=3` stops with an error. Without `RTUTAP_CI_SHARD`, `make test-ci` runs both shards (local use).
- Expected wall time: the longer shard, about half of the 10 minutes of run #7 plus the setup, roughly 6 minutes (an estimate until the first run is seen).

### Run #8 (`c722c1f`, the test shards), all green, total 9 min 08 s
| Job | Time |
|---|---|
| RTL lint + SAT proofs | 1 min 07 s |
| RTL reduced tests 1/2 | 7 min 01 s |
| RTL reduced tests 2/2 | 9 min 03 s |
| Host tool pytest | 11 s |
The estimate of about 6 minutes was wrong: the shards are not balanced on the runner (shard 2 carries `platform`, whose Verilator builds and firmware tests cost more than the CPU-time measurement on the development PC suggested), and the gain over run #7 (10 min 29 s) is only 1.3 minutes. Decision (owner, 2026-10-26): CI is fast enough (all jobs green, 9 minutes against the 20-minute limit); no further tuning.
