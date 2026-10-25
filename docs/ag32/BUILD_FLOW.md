# AG32 build, flash and debug flow

Paths are relative to `D:\TT\AgRV_pio` (see [SDK_OVERVIEW.md](SDK_OVERVIEW.md) for abbreviations). **[V]** = read in source, **[I]** = inferred, **[U]** = unknown.
No command below was executed. They come from the builder scripts and the docs.

## 1. Project layout PlatformIO expects

- A `platformio.ini` per project with `platform = AgRV`; the examples use a `[setup]` / `[setup_logic]` / `[setup_upload]` / `[setup_monitor]` / `[setup_batch]` set of sections merged by `extends` into `[env]` [V] `platforms/AgRV/examples/ahb_slave/platformio.ini:189-198`.
- **No indented option lines.** The builder aborts with "Remove leading spaces at line N in platformio.ini" if a line starts with whitespace followed by `key =` [V] `platforms/AgRV/builder/main.py:48-62`. Multi-line values (like `extends =`) are the only exception because they have no `=` on the continuation lines.
- Per-project files besides `src/`: a `.ve` file (clocks + pin map), optionally `.asf` / `.sdc` for the logic, and `logic/` for user Verilog [V] `README.txt:37-41,157-175`.

## 2. CPU firmware build

| Step | Command | Source |
|---|---|---|
| Build (default targets = `buildprog` + size) | `pio run -e <env>` e.g. `pio run -e dev -v` | `README.txt:193`; `builder/main.py:1159` [V] |
| Build outputs | `.pio/build/<env>/<program>.{elf,hex,bin,objdump,objexp,readelf}` | `builder/main.py:217-221`; `README.txt:28-29` [V] |
| Size report | target `sizes` | `builder/main.py:232-235` [V] |
| Compiler choice | `toolchain = gnu` (default) or `clang` | `README.txt:67-72`; `main.py:100-120` [V] |
| Optimisation | `debug_build_flags` (default `-g3 -ggdb3 -gdwarf-4`), `release_build_flags` (default `-Os`) | `README.txt:275-279`; `platform.py:163`; `common.py:524-526` [V] |
| Extra flags | `build_flags`, `build_src_flags` (project sources only) | `README.txt:268-273` [V] |
| Always-on GCC flags | `-mstrict-align -Werror=cast-align -fsingle-precision-constant` | `builder/main.py:102-106` [V] |
| ISA / ABI | `march rv32imafc`, `mabi ilp32f`, `mcmodel medlow` (per board JSON) | `boards/agrv2k_103.json:2-5` [V] |
| Frameworks | `framework = agrv_sdk, agrv_tinyusb, …` (`agrv_sdk` always required) | `README.txt:207-208`; `platform.json:17-58` [V] |
| Link address | flash `0x80000000` by default; `board_build.boot_mode = flash\|sram\|flash_sram\|itim\|rom`, `board_build.boot_addr` | `README.txt:75-95`; `common.py:297,394-405` [V] |
| Memory map used by the builder | flash `0x80000000` (256 KB on 103/303, 1 MB on 407), SRAM `0x20000000` (128 KB), ITIM `0x10000000` (12 KB), ROM `0x10000` (8 KB) | `common.py:292,297,302,307`; `boards/agrv2k_407.json` `maximum_size`; `agrv2k_103.json:39-40` [V] |

Stack-size knob: `board_build.stack_size` [V] `common.py:366-367`.

## 3. FPGA (logic) build

The logic bitstream is produced by **Supra** (`af.exe`) through Tcl scripts [V] `platforms/AgRV/builder/main.py:594-809`. Three flows exist, chosen by the keys in `[setup_logic]` [V] `README.txt:43-64`, `builder/common.py:223-256,550-553`:

| Flow | Selected by | What `pio` does |
|---|---|---|
| **A. Board default / pre-built IP** | no `logic_dir`; `ip_name` = a pre-built IP (`.vx`/`.vq`) | `gen_vlog` merges `.ve` + IP netlist into `<design>.vx`+`.hx` header, then `af_cmd.bat -F gen_logic.tcl` does place & route + `bitgen` → `.pio/logic/<design>.bin` |
| **B. Custom Verilog, top-level project** | `logic_dir = <dir>` (no `logic_ip`) → `need_prelogic` | target `prelogic`: `gen_vlog -s` writes top `.v`, `.vex`, `.hx`, then `pre_logic.tcl` creates a Supra project (`.proj`, `.qpf/.qsf`, `af_*.tcl`, `.sdc`, `.asf`) in `logic_dir`. **You then compile in Supra** (Quartus or native Yosys, see below) to get `<design>.bin` |
| **C. Portable IP + top** | IP project: `logic_dir` + `logic_ip = true` → target `preip`; Top project: `ips_dir = <path-to-built-IP>` + `ip_name` | `preip` generates the IP Supra project; compiling it installs `<ip>.vx`, `<ip>.ve`, `<ip>.sdc` into `<logic_dir>/<ip>/` (`pre_logic.tcl:365-397,474-485`). The top project then runs flow A with that IP. Worked example: `EX/custom_ip/{ip,top}` |

### 3.1 Commands

| Purpose | Command | Source |
|---|---|---|
| Build + program logic (flow A/C-top) | `pio run -e dev -v -t logic` (alias `-t fpga`) | `README.txt:191`; `main.py:800-809` [V] |
| Prepare custom logic project (flow B) | `pio run -e <env> -t prelogic` | `main.py:748-755` [V] |
| Prepare portable IP project (flow C) | `pio run -e <env> -t preip` | `main.py:758-768` [V] |
| Netlist/bitstream only (no upload) | aliases `buildvlog`, `buildgen`, `buildlogic` (use as `-t`) | `main.py:796-799` [V alias exists; `-t` use is [I]] |
| Clean | `-t logic_clean` (not available when `logic_dir` set) | `main.py:1084-1100` [V] |
| Force overwrite of existing prelogic files | append `+` to the dir: `logic_dir = ./my_logic+`; append `-` to skip generation entirely | `README.txt:57-64`; `common.py:223-235` [V] |

Outputs: `.pio/logic/<design>.bin` (+ `.inc` C-array, `.hx` header with clock defines, `logic_db/alta_db/{setup,hold,fmax,xfer}.rpt*`) [V] `README.txt:30`; `common.py:571-578`; `etc/gen_logic.tcl:176-194`. In flow B/C the outputs live in `logic_dir`.

Design/top names [V] `common.py:493-498,513`: logic design name = basename of the `.ve` file (default = board name); IP name = `ip_name`; IP source expected as `<logic_dir>/<ip_name>.v` (flow B, `common.py:357`).

### 3.2 Compiling a custom design in Supra (flows B and C)

Known from the generated scripts:

- Project files written by `pre_logic.tcl:264-283`: `[GuiMigrateQuartusPage] verilogFiles=…`, `device=<AGRV2KL…>`, `flowInline=force`, fitter/effort/skew settings.
- **Quartus route** [V]: `quartus_sh -t af_quartus.tcl` or Quartus GUI → Tools → Tcl Scripts (`L/etc/af_setup_.tcl:125-128`), then `af_run` to place/route/bitgen (`af_run.tcl`, `bin/af_run.bat` = `af.exe --batch`).
- **Native route** [V script exists]: `L/etc/af_map.tcl` is a Yosys script (`yosys -import`, `read_verilog -sv -DALTA_SYN`, `abc -lut 4`, writes `<design>.vqm`) and `bin/af_map.bat` = `yosys.exe %*` (`L/map/bin/yosys.exe`). Then `af_run` with `MODE=NATIVE`.
- **Native command line — VERIFIED by the trial build (see §8):** run in `logic_dir` after `prelogic`:
  `af_map.bat -TQd -v 1 -L map.log -c af_map.tcl` (Yosys 0.61, writes `<design>.vqm`), then `af_run.bat --mode NATIVE` (P&R + `bitgen`, writes `<design>.bin`, `.inc`, `_routed.v`, timing reports). The SDK text never spells this out (only `RELEASE.txt:65` "Updates for NATIVE flow"; the first line of `af_map.tcl` has the comment `#yosys -TQd -v 1 -L map.log -c map.tcl`; `af.exe` prints `--mode <QUARTUS,SYNPLICITY,NATIVE>`). Other `af.exe` switches seen in its strings: `--gen`, `--prg`, `--setup`, `--prepare`, `--gui`, `--quiet`, `--color`, `--license`. Extra args via `logic_arg`, `vlog_arg` (`main.py:334-336`).
- **Quartus is not needed for the NATIVE flow** [V by trial: built with Quartus not involved]. Not yet tested: `pio run -t logic` consuming the NATIVE-built `.bin` (it uploads `logic_dir/<design>.bin`, `common.py:556-562`).
- Extra compile control files: `<design>.asf` (Tcl for place/route, e.g. `set_instance_assignment -name WEAK_PULLUP -to uart_rxd* true`, `EX/multi_uart/logic/test_uart.asf:15`), `.pre.asf`, `.post.asf`, `.pre_map.asf`, `.post_map.asf`, `.sdc` (`pre_logic.tcl:409-522`).
- Batch/multi-seed runs: `L/etc/af_batch.tcl` (RELEASE 2017.12) [V].
- Seed is fixed (`set_seed_rand 10`, `place_and_route_design -retry 3`) in the PlatformIO flow [V] `gen_logic.tcl:7,173`.

## 4. Combined build and "one-shot" programming

| Item | Detail | Source |
|---|---|---|
| Batch file | `pio run -e <env> -t batch` → `<program>_<env>.bin` in the project dir (logic + program in one file); name override `batch_output` | `main.py:129-135,923-930`; `README.txt:32-34` [V] |
| Upload the batch | `pio run -e <env> -t batch_upload`, or the standalone `Downloader.exe` (production) | `main.py:931-938`; `README.txt:33-34` [V] |
| Embed logic into the MCU program | `logic_embed = true` → bitstream is `#include`d into `board_init()` and loaded through FCB at boot; no separate logic upload and the `logic` target is removed | `README.txt:320-323`; `main.py:194-195,800`; `boards/*/board.c:95-107` [V] |
| Compression / encryption | `board_logic.compress = true` (bitstream 100 KB → <48 KB, +30–50 ms boot); `board_logic.encrypt = true` (batch only) | `EX/ahb_slave/platformio.ini:95-97`; `README.txt:299-306` [V] |
| Logic address | default = last 100 KB of flash (last 48 KB if compressed), e.g. `0x80027000` on 256 KB flash; override `board_upload.logic_address` | `common.py:349-358`; `EX/ahb_slave/platformio.ini:99-101` [V]. For the 1 MB flash of the 407 board the default works out to `0x800E7000` [I] |
| Flash lock | `lock_flash = true` (batch locks device); targets `lock`, `unlock`, `wipe` | `main.py:957-1066` [V] |
| Pre-upload checks | `check_device` (device ID `0x40200001`-style + flash size), `check_logic` 0–3 (logic present / at address / matches bin) | `README.txt:292-297`; `common.py:283-286,532-537`; `agrv2k.cfg:240-349` [V] |

Program/logic overlap guard: the builder refuses an upload that overlaps the logic area or exceeds flash/RAM/ITIM (`main.py:395-435`) [V].

## 5. Upload and debug probes

### 5.1 Supported protocols (board JSON)

`serial`, `cmsis-dap-openocd`, `cmsis-dap-openocd-jtag`, `jlink-openocd`, `jlink-openocd-jtag`, `stlink-dap-openocd-dapdirect_swd`; default `jlink-openocd` [V] `platforms/AgRV/boards/agrv2k_103.json:12-22,41-49`. Same list in all four boards.
Protocol name parsing: `protocol_base = name minus "-openocd|-swd|-jtag|-dapdirect_swd"`, `transport_if = what remains` [V] `platform.py:229-230`, `main.py:289-290`.
Default speeds: J-Link/OpenOCD 10000 kHz, serial 460800 baud [V] `main.py:291-292`, `README.txt:252-253`. OpenOCD wrapper defaults when no speed: 20000 kHz CMSIS-DAP, 12000 kHz JTAG, 15000 kHz otherwise [V] `etc/oo:193`.

| `upload_protocol` | Adapter | Notes |
|---|---|---|
| `jlink-openocd` / `-jtag` | Segger J-Link driven by OpenOCD (`interface/jlink.cfg`) | Needs WinUSB driver on Windows (Zadig) — `README.txt:6-9` [V] |
| `cmsis-dap-openocd` / `-jtag` | any CMSIS-DAP probe | Also has an *offline* mode (`oo -O`, `cmsis-dap-download …`) — `etc/oo:70,109-115` [V] |
| `stlink-dap-openocd-dapdirect_swd` | ST-Link in "DAP direct" SWD mode | See 5.2 |
| `serial` | UART via ROM boot loader + `agrv32flash.exe` | See 5.3 |
| `custom` | user `UPLOADCMD` | `main.py:520-523` [V] |

### 5.1a Vendor DAP-Link (CMSIS-DAP) — settings, OpenOCD config, driver

Decision (2026-10-24): the probe that came with the AG32 board is a CMSIS-DAP probe; **ST-Link is not needed**. Everything below is from the SDK unless tagged *observed* (read from this PC) or [I].

**`platformio.ini`**

```ini
[setup_upload]
protocol = cmsis-dap-openocd          ; SWD. Use cmsis-dap-openocd-jtag for JTAG
debug_tool = ${this.protocol}
upload_protocol = ${this.protocol}
; upload_speed = 10000                ; kHz; default for non-J-Link OpenOCD protocols is "10000"
; debug_speed  = 10000                ; kHz; default 10000
; adapter_serial = <USB serial string>; only if several probes are attached (or env AGM_PIO_ADAPTER_SERIAL)
; upload_srst = true                  ; connect under reset, if the chip is unresponsive
```
- Names are the board's own list: `cmsis-dap-openocd`, `cmsis-dap-openocd-jtag` (`platforms/AgRV/boards/agrv2k_103.json:13-14,42-43`); the example `platformio.ini` documents them and uses `debug_tool = ${this.protocol}` (`examples/ahb_slave/platformio.ini:122-132`).
- Parsing: `protocol_base = "cmsis-dap"`, `transport_if = ""` for SWD or `"jtag"` (`platform.py:229-230`, `builder/main.py:289-290`). `upload_speed` default = `"10000"` for OpenOCD protocols (`main.py:291-292`); `debug_speed` default = 10000 (`platform.py:372`; `README.txt:265-266`). `adapter_serial` / `AGM_PIO_ADAPTER_SERIAL` → `-S` (`main.py:257-258,450`).
- Upload command that `pio` builds: `python etc/oo -V -d <openocd>/bin -I agrv2k -A cmsis-dap -s <speed> -g 1 [-R] [-S <serial>] -a <addr> [-J <device-id:flash>] [-K <logic addr>] -w <program.bin>` (`main.py:443-513`). Logic: `... -F <logic_address> -f <logic.bin>` (`main.py:578-592`).
- Check flags: `-J 0X40200001:256KB` compares device ID and flash size; if your chip has 1 MB flash use board `agrv2k_407` or set `check_device = 0` (`main.py:260,468`; `README.txt:292-297`).

**OpenOCD config chain (all in the SDK)**
1. `etc/oo` starts `openocd_cmd.bat` with `-c "variable ADAPTER cmsis-dap" -c "variable ADAPTER_SPEED <kHz>" [-c "variable TRANSPORT jtag"] [-c "variable ADAPTER_SERIAL …"]`, then `-f agrv2k.cfg` (`etc/oo:193-218`). Without `-s`, oo's own default for CMSIS-DAP is 20000 kHz (`oo:193`).
2. `etc/agrv2k.cfg`: `_ADAPTER` defaults to `cmsis-dap`, `_TRANSPORT` to `swd` (`agrv2k.cfg:1-9`); for CMSIS-DAP the low and high speeds are forced equal (`:15-17`); `source [find interface/cmsis-dap.cfg]` (`:31`) = `adapter driver cmsis-dap` (`packages/tool-agrv_openocd/share/openocd/scripts/interface/cmsis-dap.cfg:9`); `transport select swd` (`:38`). JTAG over CMSIS-DAP is configured with `cmsis_dap_jtag_configure … 4 …` (`:32-36`).
3. Target: `swj_newdap … -irlen 4`, `dap create`, `target create cpu riscv -dap`, `riscv set_mem_access sysbus progbuf`, flash banks `agrv 0x80000000` and `0x00010000` (`:73-101`). On examine the CPU is halted and debug-freeze bits are set (`:111-115`).
4. Debug sessions use the same `agrv2k.cfg` via `platform.py:258-281` and a GDB port of `127.0.0.1:3333`.
5. CMSIS-DAP only: *offline* download mode (`oo -O`) and `rtt_on/rtt_off/rtt_stat` targets when `logger_if = RTT` (`oo:70,109-115,233,251`; `main.py:1129-1153`).

**Driver — is Zadig needed?**
- The SDK text says nothing about CMSIS-DAP drivers; its only driver note is J-Link → WinUSB with Zadig (`README.txt:6-9`). The bundled OpenOCD contains both CMSIS-DAP backends (HID: `libhidapi-0.dll`; USB bulk: `libusb-1.0.dll`; strings `cmsis-dap backend`, `cmsis-dap usb interface`) and the SDK sets none explicitly, so it auto-selects.
- *Observed on this PC:* the probe enumerates as `VID_CAFE PID_1001`, product string "AGM CMSIS-DAP", serial `32355041053932375269F50078010656`, a composite device with
  - `MI_00` "CMSIS-DAP v2" — vendor class 0xFF, advertises the `MS_COMP_WINUSB` compatible ID (a **bulk, WinUSB-type** interface, not HID);
  - `MI_01` "USB Serial" — CDC (class 02/02), currently `COM17`.
- **Problem found:** `MI_00` is currently bound to Microsoft's **`usbser`** serial driver through a libwdi-generated INF (`oem152.inf`, section `UsbSer_Install`, dated 2026-02-27), so Windows shows it as a COM port (`COM18`). A probe-only OpenOCD run (`-f interface/cmsis-dap.cfg -c "transport select swd" -c init`, no target) fails with `Error: unable to find a matching CMSIS-DAP device`.
- **Observed after a Zadig run (2026-10-24):** ~40 libwdi packages for this probe are in the driver store, many of them WinUSB (class `USBDevice`, driver date 2012-06-02), yet `MI_00` stayed bound to the `usbser` package `oem152.inf` (class `Ports`, driver date 2026-02-27). Windows ranks the newer driver date higher, so the 2012-dated WinUSB packages do not replace it, and re-running Zadig piles up more packages without changing the binding [I]. OpenOCD still fails with `unable to find a matching CMSIS-DAP device`.
- **Reliable fix [I]:** in an *elevated* shell remove the `usbser` package, then replug the probe: `pnputil /delete-driver oem152.inf /uninstall /force` (only that INF; leave `oem136.inf`, the one for `MI_01`/COM17). Windows then picks a WinUSB package or the inbox WinUSB via the device's `MS_COMP_WINUSB` compatible ID. Alternative: Device Manager → *CMSIS-DAP v2 (Interface 0)* → Uninstall device, tick *Delete the driver software*, replug.
- **Fix [I, pending your approval]:** `MI_00` needs the **WinUSB** driver, i.e. yes, use Zadig (the SDK ships `zadig-2.9.exe`, `zadig.ini` has `list_all = true`): pick *CMSIS-DAP v2 (Interface 0)* → driver *WinUSB* → Replace Driver. Do **not** change `MI_01` (that is the virtual COM port). Equivalent without Zadig: uninstall `MI_00` in Device Manager with "delete the driver software" so Windows re-binds via the WinUSB compatible ID.
- **Virtual COM port:** yes, the probe exposes one (`MI_01`, `COM17`). Whether its other end is wired to the AG32's UART0 (`PIN_68/69`) is not knowable from the SDK — to be tested on hardware (§8.3).

### 5.2 Is ST-Link supported? — answer (kept for reference; not needed — the DAP-Link is used)

- **Listed as supported: YES [V].** `stlink-dap-openocd-dapdirect_swd` is in `onboard_tools` and `protocols` of every board JSON (`agrv2k_103.json:18,47`), and in the example `platformio.ini` option list (`EX/ahb_slave/platformio.ini:128`). The code path: `protocol_base = "stlink-dap"` → OpenOCD loads `interface/stlink-dap.cfg` [V] `etc/agrv2k.cfg:31`; that file only forwards to `interface/stlink.cfg` (`adapter driver st-link`, VID/PID list 0x0483:0x3744/3748/374b/374d/374e/374f/3752/3753/3754/3755/3757) [V] `packages/tool-agrv_openocd/share/openocd/scripts/interface/stlink-dap.cfg:1-4`, `stlink.cfg`. Transport `dapdirect_swd` is selected at `agrv2k.cfg:19-38`.
- **Constraint [V]:** `stlink.cfg` header: "Old ST-LINK/V1 and ST-LINK/V2 pre version V2J24 don't support dapdirect". SWD only (no JTAG on ST-Link in this mode).
- **Stale doc [V]:** `README.txt:6` says only the Segger J-Link is supported. The board JSON and examples are newer than that sentence.
- **Not verified on silicon [U]:** whether *your* ST-Link (genuine or clone, firmware version) halts/flashes this RISC-V debug module over a DAP. The SDK shows the debug target is a RISC-V Debug Module behind an ARM-style DAP (`target create cpu riscv … -dap`, `dap apreg`) [V] `agrv2k.cfg:73-83,121-126`. Needs a bench test. ST-Link driver requirement on Windows (stock ST driver vs WinUSB) is also [U].
- Physical SWD/JTAG pins on the package: **[U]** (only the `SWJ_CNTL` enable bits `JTCK/JTMS/JTDI/JTDO/NJTRST` are visible, `S/system.h:103-112`).

### 5.3 UART / serial upload (no debug)

- ROM UART boot loader is active "after reset when BOOT0 = 1 and BOOT1 = 0" [V] `EX/bl_master/readme.md:3`. Wiring for the 100-pin part: UART0 TX `PIN_68`, UART0 RX `PIN_69`, NRST `PIN_14`, BOOT0 `PIN_94`; BOOT1 "recommended to be weakly pulled down" [V] `EX/uart_master/readme.md:5-9`.
- `pio` uses `agrv32flash` with `-m 8e1` (8 data bits, even parity, 1 stop), boot address `0x20010000`, boot version `0x10`, baud default 460800 [V] `main.py:454-478,259,292`; `common.py:346`. The ROM measures baud from a handshake on RX (`EX/dfu/src/boot.c:54-118`, command byte `0x7F` at `:172`) [V].
- "No debug is available" in serial mode [V] `EX/ahb_slave/platformio.ini:142`.
- `upload_port = COM*` is auto-detected; `monitor_port`/`monitor_speed` are for printf over UART (`logger_if = UART0`) [V] `EX/ahb_slave/platformio.ini:143-166`.
- Serial mode also supports the `logic` target (`main.py:559-577`) and batch upload (`main.py:892-907`) [V], so a USB-serial adapter can program both bitstream and firmware (flash, persistent).

### 5.4 USB DFU

- A USB DFU boot loader exists as an *example* (`EX/dfu`, built as `dfu_usb.bin`, needs `USB0 device` in the `.ve`) and a ready binary ships in `packages/tool-agrv_flashloader/bin/dfu_usb.bin` [V] `EX/dfu/dfu_usb.ve:5`; `EX/dfu/configs:11-15`.
- It must itself be programmed to flash first, so it only suits *updates*, not first programming [V] `EX/bl_master/readme.md:4`.
- The PlatformIO `upload_protocol` list has **no USB-DFU entry** [V]. Whether `agrv32flash.exe` can talk USB (it ships `libusb-1.0.dll`) is **[U]**. Driver/Zadig need for USB DFU: **[U]**.

### 5.5 Drivers

- J-Link on Windows: swap driver to WinUSB with Zadig — `README.txt:6-9` says "zadig-2.7.exe is included"; the package actually ships `zadig-2.8.exe` and `zadig-2.9.exe` plus `zadig.ini` (`list_all = true`, `trim_whitespaces = true`) [V] (`SDK/zadig.ini:1-5`).
- CMSIS-DAP (HID/bulk) and ST-Link: no driver instruction in the SDK [U].

### 5.6 Debugging

- Tool: `debug_tool = ${protocol}`; GDB server = OpenOCD on `127.0.0.1:3333` (port is mandatory) [V] `README.txt:256-260`; `platform.py:335`. The init sequence does `thbreak main` (`debug_init`), compares sections before reload (`debug_verify`) [V] `platform.py:287-298`.
- GDB: `riscv64-unknown-elf-gdb` from the toolchain [V] `main.py:85`. SVD: `AgRV2K.svd` [V] `agrv2k_103.json:11`.
- Speed: `debug_speed` kHz, default 10000 [V] `README.txt:265-266`; `platform.py:372`.
- Printf channels: UART (`logger_if = UART0`, `monitor_port = COM*`) or **Segger RTT** (`logger_if = RTT`, `monitor_port = socket://localhost:19021`, only while a debug session runs) [V] `README.txt:230-241`; `agrv2k.cfg:198-203`. Custom targets `rtt_on/rtt_off/rtt_stat` only for `cmsis-dap-openocd` + RTT [V] `main.py:1129-1153`.
- Connect-under-reset exists in `agrv2k.cfg:117-127` (`CONNECT_UNDER_RESET`) and `upload_srst = true` [V] `main.py:442-450`.
- Reset the DBG_CNTL on examine so IWDG/STOP/STANDBY don't kill the session [V] `agrv2k.cfg:111-115`.

### 5.7 Other helper targets

`unlock`, `wipe` (erase option bytes, clear read protection), `lock`, `gc` (kill stuck `platformio`/`openocd`/`JLinkGDBServerCL` processes) [V] `main.py:1050-1082`.

## 6. Wrapper scripts in `packages/tool-agrv_logic/bin`

| File | Runs | Use |
|---|---|---|
| `af_supra.bat` | `Supra.exe %*` | Supra GUI/CLI |
| `af_cmd.bat` | `af.exe %*` | what `pio` calls for `gen_logic.tcl` / `pre_logic.tcl` (`main.py:333`) |
| `af_setup.bat` | `af.exe --setup` | project setup |
| `af_prepare.bat` | `af.exe --prepare` | prepare |
| `af_run.bat` | `af.exe --batch` | P&R + bitgen |
| `af_gen.bat` | `af.exe --gen` | programming-file generation |
| `af_program.bat` | `af.exe --progress 1000 --prg` | program via cable |
| `af_downloader.bat` | `Downloader.exe` | batch-bin downloader |
| `af_flashloader.bat` | `agrv32flash.exe` | UART flasher |
| `af_map.bat` | `yosys.exe` | native synthesis |
| `af_openocd.bat` | `openocd.exe` | OpenOCD |
| `urjtag.bat` | `jtag.exe` via UrJTAG | SVF programming over FT2232/USB-Blaster/J-Link cables |
| `af_request_license.bat`, `af_import_license.bat`, `af_append_license.bat`, `af_export_license.bat` | `af.exe` | licensing |

[V] `L/bin/*.bat`.

## 7. Quick recipes (derived, not run)

```text
# one-time per logic change
pio run -e dev -v -t logic          # build bitstream + program it   (README.txt:191)
# every firmware change
pio run -e dev -v                   # build                          (README.txt:193)
pio run -e dev -v -t upload         # program MCU flash              (README.txt:194)
pio device monitor                  # printf over UART/RTT           (README.txt:196)
# production
pio run -e release -t batch         # <program>_<env>.bin            (main.py:923)
pio run -e release -t batch_upload
```

For a **custom-Verilog** project: `pio run -t prelogic`, then compile the generated project in Supra (Quartus or native), then `pio run -t logic` to program `logic_dir/<design>.bin`. The README states the order (`README.txt:50-55`).

> The verified procedure is packaged as the project skill `.claude/skills/ag32-build-flash/` (scripts `build_flash.ps1`, `reset_run_uart.ps1`); use it instead of retyping these commands.

## 8. Trial build record (2026-10-24) — `platform/ag32/trial/ag32_probe`

Project: `D:\TT\Project_AGM\RS485\trial\ag32_probe` (outside the SDK). FPGA IP `probe_ip` = APB register block behind the reference `ahb2apb.v`: `0x60000000 VERSION` (RO, `0x00010000`), `+4 COUNTER` (RO, +1 per `bus_clock`), `+8 SCRATCH` (RW). CPU prints DEVICE_ID, SYSCLK, VERSION, scratch read-back and counter deltas over UART0 (`logger_if = UART0`, 115200). Board id `agrv2k_103` (100 MHz) **as a trial value — real variant not yet confirmed**.

### 8.1 Commands that worked (all exit 0), PlatformIO 6.1.19 from `C:\Users\User\.platformio\penv\Scripts`

```text
cd platform/ag32/trial/ag32_probe
pio run -e debug -t prelogic                       # 3 s  -> logic/probe.v (top), probe.vex, probe.hx, probe.sdc, af_*.tcl, probe.proj
cd logic
af_map.bat -TQd -v 1 -L map.log -c af_map.tcl      # Yosys 0.61 -> probe.vqm
af_run.bat --mode NATIVE                           # 8 s  P&R + bitgen -> probe.bin (99,944 B), probe.inc, probe_routed.v
cd ..
pio run -e debug                                   # 7 s  -> .pio/build/debug/ag32_probe.{elf,bin,hex}  (bin 11,888 B)
```
(`af_map.bat` / `af_run.bat` are in `packages/tool-agrv_logic/bin`.)

### 8.2 Results [V — measured]

| Item | Value |
|---|---|
| Logic after Yosys | 81 `cycloneive_lcell_comb` (LUT4) + 151 `dffeas` (flip-flops) for: 32-bit counter, 32-bit scratch, 32-bit read register, AHB→APB bridge. 0 RAM blocks |
| Timing (Supra) | all constraints met; `Fmax 207.987 MHz` for the 100 MHz `pll_inst|clkout0`; worst setup slack 5.192 ns (path `counter[0]` → `counter[31]`); hold slack 0.603 ns |
| Bitstream | `probe.bin` 99,944 B (uncompressed, matches the "100 KB" in the SDK docs) |
| Firmware | text 11,604 B, data 284 B, bss 4 B; flash 4.5 % of 256 KB, RAM 1.1 % of 128 KB |
| Logic address in flash | default `0x80027000` for 256 KB flash |
| Quartus | not used / not needed |

### 8.3 Gotcha found while building (important for RTUtap)

The first `af_run` failed with `Error: Slice rv32 pin slave_ahb_hready cannot be assigned to constant low.` The IP declared `output tri1 slave_ahb_hready` and left it undriven; the Yosys flow turns undriven nets into **0** (`setundef -undriven -zero`, `af_map.tcl:152,163`), so the `tri1` default does **not** apply. Fix: always write `assign slave_ahb_hready = 1'b1;` (as `multi_uart_ip.v:159` does). `mem_ahb_hreadyout` must be driven too (here by `ahb2apb`).

### 8.4 Probe driver — resolved (2026-10-24)
After `pnputil /delete-driver oem152.inf /uninstall /force` (elevated) and a replug, `MI_00` is bound to **WinUSB** (`oem189.inf`) and `MI_01` stays `usbser` (`oem136.inf`, COM17). OpenOCD then reports `Using CMSIS-DAPv2 interface with VID:PID=0xcafe:0x1001`, `FW Version = 2.1.0`, SWD+JTAG supported, SWD DPIDR `0x2ba01477`.

### 8.5 Chip identification (read-only, SWD 1 MHz) [V]
`DEVICE_ID=0x40200001`; flash 256 KB at `0x80000000` (64 × 4 KB sectors, not protected); `read protection: off`; boot mode 0 (flash); RISC-V RV32 `misa=0x40801125`, `progbufsize=16`; a vendor FPGA configuration already sat at `0x80027000` (non-compressed, non-encrypted); `CLK_CNTL=0x1176` (PLL selected). 256 KB rules out the `agrv2k_407` board id; 103 and 303 share ID and flash size, so the id cannot tell them apart — the 100 MHz build (`agrv2k_103`) is safe on both. `agrv options_read` printed `option byte complement error` with register `0x3fffffd` (cosmetic or a vendor option-byte quirk: **[U]**).

### 8.6 Backup (before writing) [V]
Two full 256 KB reads (`dump_image` via OpenOCD, 3.1 s each) are byte-identical (SHA-256 `EE50558777A0D206993E2E6A748D2AE0474D57137C4BE5B44867AC8A2998F36B`); bytes at `0x27000` are `40 20 00 01` (= device ID, valid logic header). Files in `backups/` (git-ignored, vendor firmware — never commit). Restore: `flash write_image erase backups/<file> 0x80000000 bin` through the same OpenOCD setup.

### 8.7 Flash and verification on hardware [V]
```text
pio run -e debug -t logic     # 2.3 s: erase 0x80027000, wrote+verified 99,944 B, "agrv wrote fpga configuration at 0x80027000"
pio run -e debug -t upload    # 3.8 s: wrote+verified 11,888 B at 0x80000000 (check_device 0X40200001:256KB passed, check_logic passed)
```
Both used `cmsis-dap-openocd` at the default 10 000 kHz SWD — stable. `pio` ends each step with `reset halt`, so the CPU stays halted afterwards; to run it: OpenOCD `reset run` (or power-cycle).
UART0 output on the probe's virtual COM port (COM17, 115200 8N1 — **the VCP is wired to the chip's UART0**):
```text
Init done. CLK: 100.000MHz, RTC: 32768Hz
AG32 probe: DEVICE_ID=0x40200001 SYSCLK=100000000 Hz
VERSION=0x00010000 OK
SCRATCH write/read 0xa5a5c3c3 OK
[0] COUNTER 1212335 -> 11212783  delta=10000448 (expect ~10000000 for 100 ms)
[1] COUNTER 101741936 -> 111742075  delta=10000139 ...
```
So: AHB→APB window at `0x60000000` works for reads and writes from the CPU; the FPGA counter runs at exactly `bus_clock` = 100 MHz. Not measured yet: register access latency in CPU cycles, interrupt path.

## 9. Pin numbers and the logic device (2026-10-26)

The chip on the board is LQFP-48 (docs/ag32/BOARD.md §0). The `.ve` pin numbers are looked up in the table of `board_logic.device`: the Phase 7a project uses **`AGRV2KL48`** with LQFP-48 pins (`UART0_UARTRXD PIN_31`, `UART0_UARTTXD PIN_30`, `rs485_rxd PIN_25`, `rs485_txd PIN_26`, `rs485_de PIN_27`). The earlier trials (`ag32_probe` and the synthesis-only trials) use `AGRV2KL100` with the 100-pin reference numbers (`PIN_68/69`); `ag32_probe` printed on UART0 anyway (UART0 is a fixed-function pad pair) and no other pin is used. Their `.ve` files are left unchanged (verified build).
