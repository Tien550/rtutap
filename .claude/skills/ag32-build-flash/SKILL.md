---
name: ag32-build-flash
description: Build the AG32 (AG32VF103, agrv2k_103) FPGA logic and CPU firmware with the native Yosys+Supra flow, flash both through the vendor DAP-Link (CMSIS-DAP/SWD), run the CPU with OpenOCD `reset run`, read UART0 on COM17 at 115200, and restore the flash from backups/. Use for any build/flash/board-check task in this repo (platform/ag32/...).
---

# AG32 build → flash → UART check (verified on hardware 2026-10-24)

Sources and background: `docs/ag32/BUILD_FLOW.md` (§3, §5.1a, §8). Don't re-read the SDK; this procedure is complete.
**Hard rules (CLAUDE.md):** never write option bytes / change read protection; local git only; never commit `backups/`, bitstreams, `.pio`; log to files and show only summary/errors/warnings.
**Flash policy:** ask the user once per session before the first `-Flash`; after approval, re-flashing `platform/ag32/trial/*` logic + firmware with this skill is allowed for the rest of that session. Anything else that writes the board (restore, `mass_erase`) needs a fresh OK.
**Narrow option-area exception (`pio -t logic`):** `build_flash.ps1 -Flash` enforces it — before flashing it requires `board = agrv2k_103` and no `board_upload.logic_address` other than `0x80027000`; after `flash_logic` it requires the line `agrv wrote fpga configuration at 0x80027000` and **no** option/protection/complement/unlock text and no `Warn`/`Error` other than `Adding extra erase range`. If a guard fails the script throws `STOP and ask the user` (firmware is not flashed) — **stop and report to the user; do not retry, do not work around it.** Never run `pio -t logic` outside this script.

Variables: `$P` = project dir (default `platform\ag32\trial\ag32_probe`), env `debug`, SDK tools via `%USERPROFILE%\.platformio` (symlinks to `<path-to-AgRV_pio-sdk>`, read-only).

## 0. Preconditions (check only if something fails)
- Probe present: `Get-PnpDevice -PresentOnly | ? InstanceId -like 'USB\VID_CAFE&PID_1001*'` → `MI_00` service **WinUSB**, `MI_01` = COM17 (`usbser`). If OpenOCD says `unable to find a matching CMSIS-DAP device`, `MI_00` is on `usbser` again: elevated `pnputil /delete-driver <oemNN.inf> /uninstall /force` for the usbser package of MI_00, replug (BUILD_FLOW §8.4). Ask the user before touching drivers.
- Board: `board = agrv2k_103` (100 MHz), `upload_protocol = debug_tool = cmsis-dap-openocd`, `logger_if = UART0`, `monitor_speed = 115200`, `board_logic.device = AGRV2KL100`.
- `platformio.ini` option lines must not start with spaces.

## 1. Build + flash (scripts, summary-only output; `-Flash` writes the board — see flash policy above)
```powershell
# build logic + firmware, NO board access
.\.claude\skills\ag32-build-flash\build_flash.ps1 -Project platform\ag32\trial\ag32_probe -Logic
# firmware only (logic unchanged)
.\.claude\skills\ag32-build-flash\build_flash.ps1 -Project <P>
# build + WRITE the board (only when the user asked for a flash)
.\.claude\skills\ag32-build-flash\build_flash.ps1 -Project <P> -Logic -Flash
```
Logs: `<P>\build_logs\{prelogic,yosys,supra_pnr,firmware,flash_logic,flash_firmware}.log` (git-ignored). The script prints per step: exit code, cell counts / Fmax / sizes / `wrote … verified …`, plus WARN/ERR lines.

What the steps do (manual equivalent):
| Step | Command (cwd) | Result |
|---|---|---|
| prelogic | `pio run -e debug -t prelogic` (`$P`) | generates `logic\<design>.v` (top), `.vex`, `.hx`, `.sdc`, `af_*.tcl`, `.proj` from `<design>.ve` + `logic\<ip_name>.v` |
| Yosys | `af_map.bat -TQd -v 1 -L map.log -c af_map.tcl` (`$P\logic`) | `<design>.vqm`; stats in `map.log` ("Printing statistics": LUT4 = `cycloneive_lcell_comb`, FF = `dffeas`) |
| Supra P&R | `af_run.bat --mode NATIVE` (`$P\logic`) | `<design>.bin` (~100 KB), `.inc`, `_routed.v`; timing in the log ("Fmax", slack) |
| firmware | `pio run -e debug` (`$P`) | `.pio\build\debug\<program>.{elf,bin,hex}` |
| flash logic | `pio run -e debug -t logic` | erases/writes/verifies `logic\<design>.bin` at `0x80027000`; "agrv wrote fpga configuration" |
| flash firmware | `pio run -e debug -t upload` | writes/verifies `.bin` at `0x80000000`; runs `check_device 0X40200001:256KB` + `check_logic` first |

`af_map.bat`/`af_run.bat` live in `%USERPROFILE%\.platformio\packages\tool-agrv_logic\bin`. Re-run `prelogic` after changing the `.ve` or the IP port list; it does not overwrite existing project files except the generated top (use `logic_dir = logic+` to force). Order is always: logic first, firmware second.
Gotchas: every IP must drive `slave_ahb_hready = 1'b1` (and `mem_ahb_hreadyout`) — undriven nets become 0 and P&R fails; `pio` ends each flash step with `reset halt`, so the CPU is **halted** afterwards.

## 2. Run the CPU and read UART0 (COM17, 115200 8N1)
```powershell
.\.claude\skills\ag32-build-flash\reset_run_uart.ps1               # opens COM17 first, OpenOCD `reset run`, prints 8 s of UART
.\.claude\skills\ag32-build-flash\reset_run_uart.ps1 -NoReset      # only listen (after a power-cycle)
```
Manual OpenOCD form (SWD 4 MHz): `openocd -s %USERPROFILE%\.platformio\platforms\AgRV\etc -s <tool-agrv_openocd>\share\openocd\scripts -c "variable ADAPTER cmsis-dap" -c "variable ADAPTER_SPEED 4000" -c "variable AGRV_PROGRESS 0" -f agrv2k.cfg -c "reset run" -c shutdown`.
Expected output of the trial: `AG32 probe: DEVICE_ID=0x40200001 SYSCLK=100000000 Hz`, `VERSION=0x00010000 OK`, `SCRATCH … OK`, `COUNTER … delta=10000139` per 100 ms. The probe's COM17 is wired to chip UART0 (close any terminal holding the port first).

## 3. Restore from backup (ASK THE USER FIRST — overwrites the whole flash incl. FPGA config)
Backups: `backups\ag32_flash_256KB_<ts>_{a,b}.flashdump.bin` (two identical full 256 KB reads, SHA-256 `EE505587…F36B`; vendor firmware, git-ignored) and `ag32_options_<ts>.flashdump.txt`.
```text
openocd … -f agrv2k.cfg -c "flash probe 0" -c "flash write_image erase backups/<file>.flashdump.bin 0x80000000 bin" -c "verify_image backups/<file>.flashdump.bin 0x80000000 bin" -c "reset run" -c shutdown
```
**Not yet tested on hardware** (the procedure uses the same OpenOCD/`agrv` flash driver as the verified `pio` flashing). Verify the file hash first; do NOT use any option-byte command. After a restore the board runs the vendor firmware again.

## 4. Quick diagnosis
| Symptom | Cause / action |
|---|---|
| `unable to find a matching CMSIS-DAP device` | MI_00 not on WinUSB → §0 |
| P&R `Slice rv32 pin slave_ahb_hready cannot be assigned to constant low` | add `assign slave_ahb_hready = 1'b1;` |
| `Remove leading spaces at line N in platformio.ini` | option line indented |
| `Device ID does not match` | wrong board id / flash size (here must be `0X40200001:256KB`) |
| No UART text, but flash OK | CPU still halted → `reset_run_uart.ps1`; or port busy; or wrong baud |
| SWD errors at 10 MHz | lower with `upload_speed = 4000` / `debug_speed = 4000` in `platformio.ini` |

## 5. When SWD or COM17 stop answering (owner rule 2026-10-26: do not destroy the evidence)
`Error connecting DP: cannot read IDR`, no text on COM17 or `could not read rt_diag` usually means the PROBE LINK (DAP-Link / SWD wiring) failed, not the AG32 (seen on 2026-10-26: the ADAPTER kept forwarding frames while the debugger and UART0 were dead).
A power cycle resets the counters and the state you want to look at. Order:
1. **Check the AG32 through an independent path first:** the USB data port (Phase 7c firmware, `scripts/usb_bench.py ports`; send a known frame and watch the analyzer / the ADAPTER LED, or in SNIFF / LOOPBACK send `?` on COM-USB), or the mode LEDs. Record what you saw.
2. **Then replug the DAP-Link only** (and reseat the SWD cable); retry `read_diag.ps1` / `reset_run_uart.ps1 -NoReset` (does not reset the CPU).
3. **Only then a full power cycle** (all USB cables), and say that the state was lost.
