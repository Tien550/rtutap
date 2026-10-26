# RTUtap — project notes for Claude

RTUtap is an RS-485 Modbus-RTU tap on an AGM **AG32** (board **AG32VF103**; RISC-V MCU + FPGA). The FPGA holds
`rtutap_core` and a register block; the CPU reads/writes it, gets interrupts, and bridges to a PC over USB CDC.

**Source of truth for WHAT to build: [docs/SPEC.md](docs/SPEC.md)** (architecture, RTL requirements, host tool, test strategy,
phases, repo layout). This file keeps HOW to work (process, safety, platform facts). If they conflict, ask the user.

## Layout

```text
CLAUDE.md                          this file (keep short)
docs/SPEC.md                       project specification v1.1 — WHAT to build
rtl/  tb/  host/  scripts/         RTL, cocotb testbenches, Python host package, helpers (full tree: SPEC §7)
Makefile                           lint / test / test-<module> / synth / waves-<module> / check — runs in WSL Ubuntu
.claude/skills/ag32-build-flash/   verified build + flash + UART-check procedure  ← use this skill for any board work
docs/ag32/                         AG32 SDK recon (answers most questions — read before opening the SDK)
platform/ag32/                     AG32 code (PlatformIO projects, FPGA logic)
platform/ag32/trial/ag32_probe/    bring-up trial (FPGA VERSION/COUNTER, CPU prints over UART0)
backups/                           flash dumps from the board — git-ignored, NEVER commit (vendor firmware)
```

## Hard rules

- **Never write option bytes and never change read protection** — no exceptions, except the single narrow one below. Forbidden: `options_write`, `options_erase`, `lock`/`unlock`/`wipe`, `lock_flash`, `pio -t lock|unlock|wipe`, `oo -o/-u/-p/-L`, and anything else that touches option bytes or RP. The `option byte complement error` printed by `agrv options_read` (register `0x3fffffd`) is an **open question — do not try to fix it** (docs/ag32/OPEN_QUESTIONS.md E8).
  - **Only exception: `pio run -e debug -t logic`** (records the FPGA config address in a field that may be part of the option area — **[U]**). Allowed **only if ALL hold**: (1) run through the `ag32-build-flash` skill script (`build_flash.ps1 -Flash`); (2) board = `agrv2k_103` and the FPGA config address is unchanged = `0x80027000` (no `board_upload.logic_address` override); (3) the log shows the same line `agrv wrote fpga configuration at 0x80027000` and **no** option-byte/protection-related text, no new warning or error (the script checks 1–3 and aborts). **If anything differs (address, board, new warning, error): STOP and ask the user.**
- **Flash controller from the firmware — one narrow exception (owner decision 2026-10-26, Phase 7c, docs/phase7c_usb_plan.md "D4"):** the firmware may call `FLASH_Unlock(); FLASH_GetUniqueID(); FLASH_Lock();` **exactly once at boot**, before USB starts, interrupts off, guarded by `rt_flash_uid_guard(CR, SR)` (CR bits PG/SER/MER/BER/OPTPG/OPTER/STRT/OPTWRE/READ/FASTPG and SR.BSY all clear), to read the 128-bit flash unique ID for the USB serial string. `FLASH_Unlock()` only writes the two `KEYR` keys; `FLASH_Lock()` follows immediately. **No other flash-controller access from the firmware** (no erase, program, option-byte unlock `OPTKEYR`, read-protection, no second unlock). Reason: the read with the flash locked returns all zeros (measured 2026-10-26, CR = 0x80). This does not change the rules for the debugger / skill flash procedure above.
- **Flashing policy:** ask the user **once per session** before the first flash. After they approve, re-flashing the trial projects' logic + firmware (`platform/ag32/trial/*`, e.g. `ag32_probe`, `rtutap`) **via the skill** is allowed for the rest of that session. Everything else that writes the board (flash restore from `backups/`, `mass_erase`, any non-skill write) and any Windows driver change still needs a fresh OK.
- **Privilege:** never use `wsl -u root`, or any other way around `sudo` (password prompts, root shells, privilege tricks), without asking the user first — even for an install they already approved.
- **Git:** local commits only; no remote, no push. **Never commit** vendor firmware, flash dumps, bitstreams (`*.bin`, `*.inc`, `*.prg`), `.elf/.hex`, `.pio/`, Supra/Yosys work dirs (see `.gitignore`).
- **The AG32 SDK (`<path-to-AgRV_pio-sdk>`) is read-only** and symlinked into `%USERPROFILE%\.platformio`. Copy examples out before building. Never run `.presetup.ps1`, `setup.py`, `update.py`.
- Facts in docs/ag32 are tagged **[V]** verified, **[I]** inferred, **[U]** unknown. Don't fill gaps from knowledge of other MCUs.

## Simulation (WSL Ubuntu; details: docs/ag32/SIM_FLOW.md)

- Run from Windows: `.\scripts\wsl-make.ps1 test` (or `check`, `lint`, `test-<module>`, `synth`). Build output lives in `~/.cache/rtutap` inside WSL, never on `/mnt/d`.
- **`make test` is the everyday gate.** A phase gate runs `make test` plus `make mutate-<module>` / `test-<module>` **only for the modules added or changed in that phase**; the full `make test-full` (all tests + all mutants) runs only **at the end of Phase 5 and before the first push** (CI only runs after the user pushes). Failures print the seed; repeat with `RTUTAP_SEED=<n>`.
  `make prove-de` (Yosys SAT proof that the DE pin of `tx_path` is 0 outside ADAPTER mode for every internal state) is part of `make lint`, `make test` and `make test-full`; **never put logic between `tx_path.de` and the pin**, and re-run it on any change of the DE gate or the mode path.
- **Mutation check, required for every RTL module:** damage the RTL on purpose (wrong polynomial/order/sense, off-by-one tick, ignored flag, state not
  held, ...) and the module's tests must fail on every mutant. Mutants live in `tb/<module>/test_<module>.py` (pytest marker `mutation`, helper
  `tb/common/mutate.py`); run `make mutate` (all) / `make mutate-<module>`; `make test-full` runs them, `make test` does not. A mutant that survives is
  **reported** (and the test strengthened), never weakened or dropped. Keep the mutant → caught-by table in the module's doc under docs/.
- Repo files are LF (`.gitattributes`, `core.autocrlf=false`): don't write CRLF into `*.v *.py *.sh Makefile *.yml`.

## Process speed-ups (user decision, 2026-10-25)

- **Plan approval is only needed** when a plan touches bus safety, changes SPEC or event_format, defines the register map, or reopens a finished module. Otherwise write a short plan in the phase report and proceed.
- **Order after Phase 5:** a *minimal* Phase 7 first (sniff-only, events over UART0/COM17, to see real bus traffic early), then Phase 6 (host package), then the full Phase 7 (USB CDC, adapter mode, pins).

## Records

- **Anything worth keeping must be written to `docs/` in the repo, never only reported in chat** — mutation lists and results, measurements, calibration
  numbers, decisions and their reasons. `/clear` erases the chat context; the repo is the only memory that survives. Put it in the module's doc
  (e.g. docs/uart.md, docs/crc16.md) or the matching docs/ag32 file, in the same commit as the work.

## Token discipline

- Redirect build/test/flash output to log files (e.g. `> build.log 2>&1`) and show only the **summary, errors and warnings** (`Select-String`/`grep` on the log). Don't dump full logs.
- **Don't re-read the SDK** when docs/ag32/ already answers; open the SDK only for a gap that is marked **[U]**.
- Keep phase reports short: what changed, what was verified, what is open.

## AG32 essentials (details: docs/ag32/, procedure: the skill)

- **Board:** the chip is an **AG32VF303CCT6, LQFP-48, 256 KB flash** (user, from the marking / datasheet, 2026-10-26; not 103 / LQFP-100). Build board id stays the verified `agrv2k_103` at **SYSCLK 100 MHz** (keep; the SDK `agrv2k_303` differs only in SYSCLK 200 MHz, so nothing changes at 100 MHz). Chip read: `DEVICE_ID 0x40200001`, 256 KB flash, RP off. **Pin numbers are LQFP-48 numbers and the logic device is `AGRV2KL48`** (docs/ag32/BOARD.md §0). **IO absolute maximum 3.6 V: pins are NOT 5 V tolerant.**
- **Probe:** vendor DAP-Link (CMSIS-DAP, SWD), `upload_protocol = debug_tool = cmsis-dap-openocd`; its virtual COM (COM17, 115200 8N1) is wired to chip **UART0**. Interface `MI_00` must stay on **WinUSB** (if OpenOCD says "unable to find a matching CMSIS-DAP device", `usbser` was re-bound: docs BUILD_FLOW §5.1a/§8.4).
- **Build:** native Yosys + Supra flow, **no Quartus**. Toolchain: PlatformIO 6.1.19 (`%USERPROFILE%\.platformio\penv\Scripts\pio.exe`), GCC 11.1 rv32imafc.
- **FPGA clock:** `sys_clock` = SYSCLK from the `.ve`, `bus_clock` = BUSCLK or the same net. Max for the chip is **[U]** — make the core clock a parameter, never hard-code it.
- **Budget [V]:** device AGRV2KL100 (Supra packing report; the LQFP-48 device `AGRV2KL48` is checked in the Phase 7a build, FPGA_RESOURCES.md §1a) = **2112 LUT4, 2112 FF, 4 block RAM (M9K, 9 Kbit), 1 PLL, 128 pins**; block-RAM shapes and allocation: docs/ag32/FPGA_RESOURCES.md §1a. Measured: the complete Phase 7b design (wrapper + core + mode switches) = 1449 LUT4 / 988 FF / 3 M9K, Fmax 107.3 / 111.1 / 115.7 MHz on the 3 seeds (docs/synth_native.md); AHB/APB bridge + register file = 69 LUT4 + 132 FF; Phase 1 (baud_gen + uart_rx + uart_tx) ≈ 135 LUT4 / 108 FF. **Generic gates (`make synth`, Yosys `abc -lut 4`, not the Supra result): `rtutap_core` 1500 LUT4 hard target, 1000 = early warning (report it).** The generic number over-counts carry arithmetic (baud_gen 83 generic vs 35 real) and is about equal for control logic, so it is conservative; the gates stay. **Real-flow sign-off gates for Phase 7 (native Supra report of the complete design incl. the platform wrapper):** LUT4 ≤ 70 % of 2112 (≤ 1478) and **timing: all 3 seeds (`run_synth.ps1 -Seeds 666,1,2`, post-routing) meet the 100 MHz constraint and the minimum Fmax is ≥ 105 MHz** (user decision 2026-10-25, replaces the earlier 110 MHz rule). Once that holds, stop optimizing timing. **Fallback if it cannot be met cheaply: lower the AG32 system clock (e.g. 80 or 50 MHz: `SYSCLK` in the `.ve`, `CLK_HZ` parameter of the RTL) instead of more RTL optimization.** Check first what the lower SYSCLK changes (docs/synth_native.md, "Fallback: lower SYSCLK"): UART0 baud is computed in software from `SYS_GetPclkFreq()` (re-check the 115200 error and the DAP-Link COM rates), the USB PHY clock is a separate 60 MHz PLL output (PLL feasibility to be checked by the tool), the CPU runs slower, and the 50 / 80 MHz test cells must be added to the matrix.
- **Reset/clock in `rtl/`:** synchronous active-high `rst`, `CLK_HZ` parameter (default 100 MHz; tests 12/48/100 MHz). The `platform/ag32` wrapper inverts `resetn` (and synchronizes it if it is asynchronous).
- **Verilog:** plain Verilog-2005 legal for Yosys `read_verilog -sv` (and Quartus 13.1); no internal tri-states; infer RAM as arrays (M9K); `resetn` is active low.
- **Register interface:** CPU reaches the IP at `MMIO_BASE = 0x60000000` via the AHB slave `mem_ahb_*`; use the reference `ahb2apb.v` + APB register block (32-bit, word-aligned). Window size and access latency are **[U]**. Interrupt to CPU: `local_int[3:0]` (level, clear via register; ISR name `LOCAL_INTn_isr`), or `EXT_INT0..7` (active low).
- **hready rule:** the flow ties every **undriven net to 0**; `tri1`/`tri0` defaults do **not** apply. Every AHB slave IP must **explicitly drive** `mem_ahb_hreadyout` (the bridge does) **and `slave_ahb_hready = 1'b1`** when the AHB-master port is unused. Otherwise P&R fails: `Slice rv32 pin slave_ahb_hready cannot be assigned to constant low`.
- **Pins (LQFP-48, BOARD.md §0; map changed 2026-10-26 because the board LEDs sit on PIN_25..28 and SW2 on PIN_29):** `rs485_rxd PIN_16:INPUT` (pull-up), `rs485_txd PIN_17:OUTPUT`, `rs485_de PIN_18:OUTPUT` (no on-board loads, checked with a multimeter); mode switches `mode0 PIN_21`, `mode1 PIN_22` (pull-ups; {22,21}: 11 SNIFF, 01 ADAPTER, 10 LOOPBACK, 00 software); LEDs `led0..3 PIN_25..28` (outputs, polarity/order: docs/ag32/BOARD.md), button `sw2 PIN_29` (input only, never driven); header pins 10–19, 21, 22, 25–29, 35, 38, 39 (avoid 38 / 39 = JTDI / JTDO); UART0 = PIN_30 (TX) / PIN_31 (RX) to the DAP-Link COM17, USB DM / DP = PIN_32 / PIN_33, SWD = PIN_34 / PIN_37, BOOT1 = PIN_20. The 100-pin numbers in older docs (PIN_68/69, 70/71, 66) are from the SDK reference board and do not apply.
- **USB CDC:** start from `examples/usb/cdc_msc` (TinyUSB, full-speed, 64-byte buffers).
