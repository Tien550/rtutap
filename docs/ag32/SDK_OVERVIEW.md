# AG32 SDK (AgRV_pio) — overview

Reconnaissance of the AGM AG32 SDK, read-only. Nothing in the SDK was modified or executed.

**Conventions**

- `SDK` = `<path-to-AgRV_pio-sdk>` (WSL: `<sdk-in-WSL>`). Every citation is `path:line` relative to `SDK`.
- `P` = `platforms/AgRV`, `L` = `packages/tool-agrv_logic`, `S` = `packages/framework-agrv_sdk/src`, `EX` = `platforms/AgRV/examples`.
- **[V]** verified (read in source). **[I]** inferred (my interpretation). **[U]** UNKNOWN (listed in [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)).
- No GBK/GB18030 decoding was needed: every file read decoded as UTF-8/ASCII. English comments only so far.

## 1. What the SDK is

- A PlatformIO *development platform* named `AgRV` ("Agm RiscV", vendor Alta Gate) [V] `P/platform.json:2-6`.
- Target: a RISC-V MCU (`march rv32imafc`, `mabi ilp32f`) with an on-chip programmable logic (FPGA) part. The FPGA must be programmed before the MCU can be accessed [V] `README.txt:37-39`.
- Chip family / device strings: MCU `agrv2k`, logic device `AGRV2KL100` (default) [V] `P/boards/agrv2k_103.json:7,52`; other packages `AGRV2KL100H`, `AGRV2KL64`, `AGRV2KL64H`, `AGRV2KL48`, `AGRV2KQ32` [V] `P/etc/gen_vlog:35,120,205,260,323,363`. The SDK docs call the part "AG32" [V] `EX/bl_master/readme.md:1`.
- Two toolchains: GNU `riscv64-unknown-elf-gcc` (default) or clang [V] `P/builder/main.py:75-120`, `README.txt:67-72`.
- Logic tool: **Supra** / `af.exe` (Alta Gate), bundled in `L/bin` [V] `L/bin/af_supra.bat:1-8`.

## 2. Versions

| Item | Value | Source |
|---|---|---|
| Platform `VERSION` file | **1.8.8** | `P/VERSION:1` [V] |
| `platform.json` version | 1.0.0 (conflicts with VERSION) | `P/platform.json:16` [V] |
| Latest `RELEASE.txt` entry | 1.5.0 (NATIVE flow, `logic_embed`, inline framework dir) | `RELEASE.txt:64-71` [V] |
| Every `packages/*/package.json` | 1.0.0 (not informative) | e.g. `packages/framework-agrv_sdk/package.json` [V] |
| PlatformIO Core required by platform | `^5` | `P/platform.json:13-15` [V] |
| PlatformIO Core **installed on this PC** | 6.1.19 | `%USERPROFILE%\.platformio\penv\Lib\site-packages\platformio-6.1.19.dist-info` [V, outside SDK] |
| GCC | 11.1.0 | `packages/toolchain-agrv/lib/gcc/riscv64-unknown-elf/11.1.0` [V] |
| Clang | 16 | `packages/toolchain-agrv-clang/lib/clang/16` [V] |
| OpenOCD (bundled) | 0.12.0+dev-04518-g5dace5105-dirty, built 2026-01-30 | string in `packages/tool-agrv_openocd/bin/openocd.exe` (read-only grep) [V] |
| Python required by builder | >= 3.8 | `P/builder/main.py:40-42` [V] |
| Supra / `af.exe` version | **[U]** (runtime `alta::prog_version`, not readable without executing) | — |
| Supra docs release dates | 2017.03 – 2017.12 | `L/doc/RELEASE.txt` (entries 2017.09, 2017.03, 2017.12) [V] |
| TinyUSB version | **[U]** `version.yml` says `0.0.0` | `packages/framework-agrv_tinyusb/version.yml:3` [V] |
| **Quartus required** | See 2.1 | |

### 2.1 Is Quartus required?

- **[V]** Supra's own install doc says: install "Altera QuartusII 11.1 or newer", with both MaxII/V and Cyclone device libraries: `L/doc/INSTALL.txt:11-12`. That doc is 2017-era and about Supra's *migrate* flow (`L/doc/MANUAL.txt`), so it is not conclusive for the PlatformIO flow.
- **[V]** The PlatformIO flow has *two* synthesis back-ends, selected by `MODE`:
  - `QUARTUS` (default): synthesis happens in Quartus, then Supra reads `<design>.vo` [V] `L/etc/af_run.tcl:66,181-243`; `L/etc/af_quartus.tcl:12,31` calls `quartus_eda` / `quartus_sh`.
  - `NATIVE` / `SYNPLICITY`: Supra reads `<design>.vqm` [V] `L/etc/af_run.tcl:244-312`. The native mapper is **Yosys** (`bin/yosys.exe` in `L/map`) driven by `L/etc/af_map.tcl` (LUT4 mapping, `abc -lut 4`, line 174).
  - `L/etc/af_setup_.tcl:125-130` prints both options: "compile with quartus … Or, proceed to next step to compile using native mapper".
- **[V]** A previous run on **this machine** (2026-03-31) used **Quartus II 32-bit 13.1.0 Build 162, Web Edition** against a *placeholder* device `Cyclone IV E EP4CE75F29C8`: `EX/HyperRAM/rgb/logic/quartus_logs/hram_ip.fit.summary:1-6`. Its numbers (1,182 LE of 75,408) are the placeholder's capacity and **must not** be read as the AG32 capacity.
- **Conclusion [I]:** Quartus is only needed to turn *your own Verilog* into a netlist in the `QUARTUS` mode. With a pre-built `.vx`/`.vq` IP (as in `framework-agrv_ips`) or with the native Yosys mapper, it is not. Version 13.1 is known to work here.

## 3. Folder map

Sizes and file counts were taken at inventory time (SDK total ≈ 1.74 GB).

| Folder | Class | What is in it |
|---|---|---|
| `README.txt`, `INSTALL.txt`, `RELEASE.txt` | (a) docs | User options, install, release notes |
| `setup.py`, `update.py`, `misc.py`, `.setup.ps1`, `.presetup.ps1`, `zadig-2.8.exe`, `zadig-2.9.exe`, `zadig.ini` | (f) install | Not executed. See 4. |
| `Supra.exe`, `Downloader.exe` | (d) | Symlinks → `packages\tool-agrv_logic\bin\{Supra,Downloader}.exe` (targets exist) [V] |
| `platforms/AgRV/platform.json,platform.py,VERSION` | (e) | Platform definition |
| `platforms/AgRV/boards/` | (e) | `agrv2k_103/303/407/test` `.json` + `board.ve/.asf/.c/.h` |
| `platforms/AgRV/builder/` | (e) | SCons builder: `main.py`, `common.py`, `building.py`, `frameworks/*.py` |
| `platforms/AgRV/etc/` | (d) | `gen_vlog` (`.ve`→Verilog), `gen_logic.tcl`, `pre_logic.tcl`, `gen_batch`, `oo` (OpenOCD wrapper), `jc` (J-Link wrapper), `agrv2k.cfg`, `agrv2k_debugger.cfg`, `dfu_usb.bin`, `jlink/` |
| `platforms/AgRV/examples/` | (b) | 17 example groups (3,683 files; HyperRAM is 3,434 of them). See [EXAMPLES_INDEX.md](EXAMPLES_INDEX.md) |
| `platforms/AgRV/misc/svd/AgRV2K.svd` | (c) | CMSIS-SVD register description |
| `packages/framework-agrv_sdk/` | (c) HAL | `src/*.h/.c` drivers, `misc/` linker scripts, `crt.S`, RTT |
| `packages/framework-agrv_ips/` | (c)/(d) | Pre-built `analog_ip` (`.vx`, `.asf`, `.sdc`, `.h`) |
| `packages/framework-agrv_tinyusb/` | (c) | TinyUSB + AGM port in `hw/mcu/agm/` |
| `packages/framework-agrv_{lwip,freertos,rtthread,ucos,embos,nmsis,tflite_micro}` | (c) | Third-party stacks; not needed for RTUtap |
| `packages/tool-agrv_logic/` | (d) | Supra: `bin/` (`af.exe`, `Supra.exe`, `Downloader.exe`, `af_*.bat`), `etc/*.tcl`, `*.pinmap`, `AGRV2K_templ.qsf`, `map/` (Yosys), `doc/`, `urjtag/`, `license/` |
| `packages/tool-agrv_openocd/` | (f)/(e) | OpenOCD 0.12 + scripts |
| `packages/tool-agrv_jlink/` | (f) | Segger J-Link software (162 MB); `Devices/AGM` flash loader |
| `packages/tool-agrv_flashloader/` | (f) | `agrv32flash.exe` (UART/I2C loader) + `dfu_uart.bin`, `dfu_usb.bin` |
| `packages/toolchain-agrv*`, `tool-scons`, `tool-cppcheck`, `tool-clangtidy`, `tool-pvs-studio`, `contrib-piohome` | (f) | Skipped |
| `python_dist/`, `__pycache__/`, `lib/` | (f) | Skipped (`lib` empty) |

## 4. Install / state on this PC

- **[V]** `INSTALL.txt:1-16`: install VSCode + PlatformIO IDE, then run the AgRV installer. Paths with Chinese characters break PlatformIO / the SDK (`INSTALL.txt:18-19`).
- **[V]** `setup.py` (not run): needs Windows admin (`misc.py:34-40`, `setup.py:15`), creates symlinks from `~/.platformio/{lib,packages,platforms}` to the SDK dirs (`setup.py:93-113,151-155`), links `Supra.exe`/`Downloader.exe` (`setup.py:159-164`), then calls `update.py`.
- **[V]** `update.py:24-30` runs `pip install -U pip platformio` through the Aliyun mirror (`mirrors.aliyun.com`) — network access, and it upgrades PlatformIO.
- **[V]** `.presetup.ps1:11-26` **deletes** a folder `AgRV_pio` in the current directory (`Remove-Item -Recurse -Force`). Never run it from a directory that contains the SDK.
- **[V]** `.setup.ps1:12` hard-codes `<path-to-AgRV_pio-sdk>\python_dist\python.exe setup.py <path-to-AgRV_pio-sdk>` and elevates.
- **[V]** The install was already done on this PC: `%USERPROFILE%\.platformio\packages\{framework-agrv_*,tool-agrv_*,toolchain-agrv*}` are symlinks to `<path-to-AgRV_pio-sdk>\packages\…` (links dated 2026-03-13). Logs inside the SDK show `C:/Users/User/.platformio/packages/tool-agrv_logic/etc/AGRV2K_templ.qsf` (`EX/HyperRAM/rgb/logic/logic_ip_log.txt:531`).
- **[V]** The SDK folder has been written to by earlier builds (e.g. `EX/HyperRAM/rgb/logic/{db,quartus_logs,simulation}`, dated 2026-03-31), so it is not pristine.
- **[V]** `L/license/license.txt:1` holds a node-locked license (expiry string 2036-02-07); Supra "requires a license" (`L/doc/INSTALL.txt:33-34`). Whether it works for `af.exe` on another PC is **[U]**.
