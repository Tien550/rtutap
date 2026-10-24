# Simulation flow (WSL Ubuntu) — Phase 0 result

Decision (2026-10-24): **simulation runs in WSL Ubuntu; build/flash stays on native Windows** (`ag32-build-flash` skill).
Sources, testbenches and git stay in the Windows repo (`D:\TT\Project_AGM\RS485` = `/mnt/d/TT/Project_AGM/RS485`).
Tags: **[V]** verified, **[I]** inferred, **[U]** unknown.

## Installed toolchain [V]

| Tool | Version | Source |
|---|---|---|
| Ubuntu | 26.04.1 LTS (WSL2) | — |
| Icarus Verilog | 12.0 | apt `iverilog` |
| Verilator | 5.032 | apt `verilator` |
| Yosys | 0.52 | apt `yosys` (the AG32 flow bundles its own **0.61**; the two are independent) |
| GTKWave | 3.3.126 | apt `gtkwave` |
| make / g++ / Python | 4.4.1 / 15.2.0 / 3.14.4 | apt |
| cocotb / pytest | 2.1.0 / 9.1.1 | venv `~/.venvs/rtutap` (pip) |
| pytest-xdist | 3.8.0 | venv `~/.venvs/rtutap` (pip), added in Phase 1; `make test` / `test-full` use `-n auto` when it is importable |

apt packages were installed with `wsl -u root` (no `sudo` password available to the agent).
OSS CAD Suite is **not needed**: cocotb 2.1.0 passes a counter smoke test on both Icarus 12.0 and Verilator 5.032.

## Rules learned [V]

- **Build dirs go in `~` (WSL ext4), not `/mnt/d`.** 500 small files: `/mnt/d` 4.57 s vs `~` 0.03 s (≈150×). Keep only sources and results on `/mnt/d`.
- **Icarus + cocotb needs a timescale**: pass `timescale=("1ns","1ps")` to `runner.build()`, otherwise precision is 1 s and `Clock(10, unit="ns")` raises `Bad period`.
- Run cocotb with the venv first on `PATH` (`PATH=~/.venvs/rtutap/bin:$PATH`).
- LF endings are forced by `.gitattributes` for `*.v *.sv *.py *.sh Makefile *.yml`.

## Project RTL [V]

`platform/ag32/trial/ag32_probe/logic/{ahb2apb.v,probe_ip.v}`: `iverilog -g2005` compiles clean; `verilator --lint-only -Wall` gives warnings only (unused/undriven AHB-slave-port signals, missing timescale).

## Vendor cell library `alta_sim.v` (open question C5) [V]

`packages/tool-agrv_logic/etc/arch/rodinia/alta_sim.v` (70 modules) **does not load whole**:

- Icarus: SystemVerilog syntax at line 3942 onward, fails even with `-g2012`.
- Verilator: `cmos`/`rcmos` gate primitives (lines 263–267) unsupported.

Impact: RTL (pre-synthesis) simulation is unaffected. Post-synthesis simulation would need the needed cells extracted into a trimmed copy (not done; do it only if a gate-level check is required). `altsyncram`/`altpll` are not in this library [I] — infer RAM as arrays, keep PLLs out of the core.
