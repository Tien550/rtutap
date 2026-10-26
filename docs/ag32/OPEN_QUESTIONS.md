# AG32 recon — open questions, unknowns and conflicts

Paths relative to `D:\TT\AgRV_pio`. Priority: **P1** blocks a design decision for RTUtap, **P2** needed before hardware bring-up, **P3** nice to know.
"Resolve by": **bench** = test on the physical board, **vendor** = ask Alta Gate / AGM, **trial** = run a build (needs your go-ahead; builds write into the SDK/PlatformIO dirs), **schematic** = read your PCB docs.

## A. Chip identity and limits

| ID | Pri | Question | What the SDK says | Resolve by |
|---|---|---|---|---|
| A1 | P1 | **Which chip variant/package is on the RTUtap board?** (103 / 303 / 407 board ids; AGRV2KL100 / L64 / L48 / Q32) | Board JSONs differ only in `f_cpu` (100/200/240 MHz) and flash (256 KB, 256 KB, 1 MB); all share `device_id 0x40200001` (`platforms/AgRV/boards/*.json`). Package selection is the `board_logic.device` string (`EX/ahb_slave/platformio.ini:88-93`) | schematic + part marking; read `SYS->DEVICE_ID` at `0x03000100` and flash size with the OpenOCD wrapper (`oo -i`) |
| A1a | P2 | *2026-10-24:* chip read = `DEVICE_ID 0x40200001`, 256 KB flash. *Resolved 2026-10-26 (user, from the chip marking, photos and the datasheet 2023-03):* the chip is an **AG32VF303CCT6, LQFP-48, 256 KB** (not 103 / LQFP-100). The SDK `agrv2k_303` board differs from `agrv2k_103` only in `f_cpu` / `SYSCLK` (200 vs 100 MHz): **the verified `agrv2k_103` build at SYSCLK 100 MHz is kept**, nothing changes at 100 MHz. Consequences: pin numbers are LQFP-48 numbers (docs/ag32/BOARD.md §0), the logic device is `AGRV2KL48`, IO max 3.6 V (not 5 V tolerant). The max-clock question A2 stays open (datasheet value to be read) | – |
| A2 | P1 | **Max SYSCLK / FPGA clock for our variant** | Boards say 100/200/240; `packages/framework-agrv_sdk/src/system.h:27-28` says "maximum frequency of AGM106 … must not exceed 100MHz"; PSRAM readme says "at most 200MHz" | vendor datasheet; trial: Supra `fmax.rpt` |
| A3 | P1 | **LUT / FF / M9K / multiplier / PLL counts** | Not stated (only LUT4, M9K geometry, "≈1.8K LUTs" for the 10-UART design, `EX/multi_uart/readme.md:6-7`). "2K" in the name is only a hint | vendor datasheet; trial: utilisation report of a real compile. *Partial data (2026-10-24): a 32-bit counter + registers + AHB/APB bridge = 81 LUT4 + 151 FF, 0 RAM blocks, Fmax 208 MHz (BUILD_FLOW §8.2)* *Resolved 2026-10-24 (Phase 1): Supra packing report for AGRV2KL100 = 2112 LUT4 / 2112 FF / 4 block RAM / 1 PLL / 128 pins (FPGA_RESOURCES §1a); multiplier count still [U].* |
| A4 | P2 | Number of PLLs usable from user logic | Generated top instantiates exactly one `alta_pllve pll_inst` with 5 outputs (`P/etc/gen_vlog:1438`). A second PLL instance by the user: not documented | vendor |
| A5 | P2 | DMAC channel count and request semantics (`BREQ/LBREQ/SREQ/LSREQ`) for logic-driven DMA | Channels 0–7 used in examples; no doc | vendor / SVD (`misc/svd/AgRV2K.svd`, not read) |
| A6 | P3 | What do "103/303/407" mean (speed grade? different silicon?) | Nothing | vendor |

## B. Board / hardware (cannot be answered from the SDK)

| ID | Pri | Question | Resolve by |
|---|---|---|---|
| B1 | P1 | Package pins wired to the RS-485 transceiver: RX, TX, DE/RE; transceiver type (manual vs auto-direction); termination/bias | schematic |
| B2 | P1 | Debug connector pinout (SWD/JTAG pins are not listed anywhere in the SDK text) and NRST/BOOT0 access (needed for UART boot) | schematic |
| B3 | P2 | **ANSWERED 2026-10-26 (docs/usb1_feasibility.md): USB1 = PIN_32 / PIN_33, enumerates with the SDK CDC example; USB1 VBUS powers the board; supply ORing with POWER / DAP-Link still unknown.** *(Original: LQFP-100 numbers; the real chip is LQFP-48: DM / DP = PIN_32 / PIN_33, BOARD.md §0; second Type-C "USB1" is the likely connector, 5.1 kΩ CC resistors, verify by enumeration in Phase 7)* USB: is the D+/D− pair on PIN_70/71 and is there a 1.5 kΩ pull-up or does the chip provide it (`board.asf:6-10` disables internal pull-up/down on pad `0 1 3`) | schematic |
| B4 | P2 | Does the board's LED/button map match `agrv2k_*/board.ve` (LED `GPIO4_1..4` = PIN_34..31)? `EX/dfu/dfu_usb.ve:5-11` uses different bits for the "AG32 demo board" | schematic |
| B4a | P2 | **ANSWERED 2026-10-26 (owner, LED test):** the board LEDs are on PIN_25..PIN_28 (PIN_27 = LED3), **active-low** (pin low = LED on); SW2 on PIN_29. B4's PIN_31..34 are the 100-pin reference board and do not apply (BOARD.md §0) | closed |
| B5 | P2 | Crystal frequency really 8 MHz (HSECLK) and RTC 32.768 kHz LSE fitted? | schematic |
| B6 | P2 | 3.3 V logic level of the USB-serial adapter you own, and whether it exposes DTR/RTS to drive NRST/BOOT0 | bench |
| B7 | P1 | **State of the AG32 pins mapped to FPGA outputs (RS-485 DE, TX) while the FPGA is unconfigured, during the CPU boot / configuration load and in reset** (floating? weak pull? driven?). The RTL guarantees DE = 0 only once configured (every register 0, pin gated by the mode register, `make prove-de`). **ANSWERED 2026-10-26 (bench, docs/bench/*.csv, docs/phase7b_plan.md): all AG32 pins are pulled HIGH internally (30–50 kΩ per the datasheet) during reset and until the FPGA is configured; without an external pull-down PIN_18 (DE) was high for about 1.64 s around a reset (about 1 s reset hold + about 0.63 s boot / configuration; this is also the 631 ms DE pulse seen earlier); with 5 k PIN_18 -> GND DE stayed low, TX high, RX high through the whole reset window, PIN_21 / PIN_22 read 11 = SNIFF (never put a pull-down on them).** Mitigation (mandatory, PCB): **DE pull-down 1 k … 5 k** (10 k is not enough: about 0.83 V with a 30 k internal pull-up, above the MAX3485 VIL 0.8 V), DI idles high by itself (docs/SPEC.md section 2, docs/tx_path.md section 1). Phase 7 firmware: enable the DE output pad only after the FPGA is configured | schematic + bench: scope on DE through power-on / reset / flashing (docs/hw_test.md section 1); pad defaults in the SDK are not documented in docs/ag32 |
| B8 | P2 | **DATASHEET LOOKED UP 2026-10-26, bench verification waits for the modules.** MAX3485 (Maxim MAX3483/MAX3485/MAX3486/MAX3488/MAX3490/MAX3491 datasheet, VCC = 3.3 V, TA = +25 C, RL = 110 ohm, "Driver Switching Characteristics - MAX3485, MAX3490 and MAX3491"): driver output **enable** time to low / high level **tPZL / tPZH = 45 ns typ, 90 ns max**; driver output **disable** time from high / low level **tPHZ / tPLZ = 40 ns typ, 80 ns max** (the copy of the table available here has two numbers per row; read as typ / max); shutdown enable tPSL / tPSH 650 / 900 ns (applies only when driver AND receiver are both disabled: with DE and /RE tied to one EN pin that state never occurs); driver differential output delay tDD 1-35 ns; receiver output enable 20-50 ns. Second-source parts sold as MAX3485 list up to 120 ns (enable) and 80-120 ns (disable). **Comparison:** lead = 1 tick16 = 6.51 us at 9600 baud (72 x the 90 ns maximum), 0.54 us at 115200 (6 x), 62.5 ns at 1 Mbaud (NOT enough: below 90 ns). Tail = 1 tick16 is always above the 80 ns disable time up to 115200; the last bit is a stop bit (mark) so a late disable cannot distort data; a too early disable is impossible with tail >= 0. **Rule (implemented as `rt_de_lead_ticks()` in the firmware, host-tested): lead = max(1, ceil(150 ns / tick16)) ticks, i.e. 1 up to 115200, 2 at 460800, 3 at 921600 and 1 Mbaud, 6 at 2.5 Mbaud** (150 ns = 1.66 x the datasheet maximum, 1.25 x the slowest clone, plus the cable); lead 1 (the reset default) follows from the rule up to 230400 baud (tick16 >= 150 ns up to 416 kbaud); against the bare 90 ns maximum one tick would still suffice at 460800 (135 ns). Open for the bench (modules not yet here): look at the first start bit of a frame on A / B and at the DE rise at the highest baud rate in use; raise the constant if the first bit is shortened | datasheet [done] + logic analyzer on A/B (owner, when the modules are here) |

## C. Flow and tools

| ID | Pri | Question | What the SDK says | Resolve by |
|---|---|---|---|---|
| C1 | ~~P1~~ **RESOLVED 2026-10-24** | ~~Exact command line for the NATIVE (Yosys) synthesis + P&R flow~~ | In the logic dir after `prelogic`: `af_map.bat -TQd -v 1 -L map.log -c af_map.tcl` then `af_run.bat --mode NATIVE` → `<design>.bin`. Built `platform/ag32/trial/ag32_probe` successfully in ~10 s | done — BUILD_FLOW §3.2, §8 |
| C2 | ~~P1~~ **RESOLVED** | ~~Is Quartus mandatory for custom Verilog?~~ **No**: the NATIVE flow built bitstream + firmware without Quartus. Quartus (13.1 Web, seen in an older log) is only needed for `MODE=QUARTUS` | done — BUILD_FLOW §8 |
| C3 | P2 | Supra/`af.exe` version and licence validity | Node-locked licence file with expiry string 2036-02-07 (`packages/tool-agrv_logic/license/license.txt:1`); `af_*_license.bat` exist; Supra "requires a license" (`doc/INSTALL.txt:33-34`) | trial (`pio run -t logic` on an example); vendor if rejected |
| C4 | P2 | Yosys **version = 0.61** (resolved). SystemVerilog subset still not documented; the trial design used plain Verilog-2005 only | trial: small test designs when needed |
| C5 | ~~P2~~ **RESOLVED 2026-10-24** (RTL sim); gate-level open | ~~Simulation flow for our own testbench~~ RTL simulation: WSL Ubuntu, Icarus 12.0 / Verilator 5.032 + cocotb 2.1.0 (venv) — **verified**. `alta_sim.v` does **not** load whole in Icarus (SV syntax, line 3942) or Verilator (`cmos` primitives); gate-level sim would need a trimmed copy | done — SIM_FLOW.md |
| C6 | P3 | `.vq` (VQM) IP import and `logic_ip` details | `common.py:258-274` supports `.vx` and `.vq`; not exercised | trial |
| C7 | P3 | Does the SDK folder get modified by building examples in place (PlatformIO `.pio`, `logic/` outputs)? Earlier runs left Quartus databases in `EX/HyperRAM/rgb/logic` (dated 2026-03-31) | Copy examples to the RTUtap repo before building; keep the SDK read-only |

## D. CPU↔FPGA interface details

| ID | Pri | Question | Resolve by |
|---|---|---|---|
| D1 | P1 | Size of the `0x60000000` window and any other mapped region (`0x70000000` is a DMA trigger target in `EX/HyperRAM/rgb/readme.md:42`) | vendor / SVD / bench (probe with the `ahb_slave` pattern) |
| D2 | P1 | Access latency (CPU cycles) of a register read/write at SYSCLK:BUSCLK ratios 1:1, 2:1; are back-to-back/burst accesses allowed | bench (use `UTIL_GetMcycle()` as in `ahb_slave/src/main.c:29-38`) |
| D3 | P1 | `local_int` semantics: level or edge, minimum pulse width, behaviour with `mie` bit set while already high | bench; examples only show level + register clear (`uart_regs.v:167-181`) |
| D4 | P2 | Behaviour of the `stop` input on the IP (what the CPU's stop mode does to `sys_clock`) | vendor / bench (`system.h` low-power API) |
| D5 | P2 | Cross-domain rules when `BUSCLK ≠ SYSCLK`: only the multicycle SDC in `ahb_slave/logic/top.sdc:21-36` is shown | trial (timing report) |
| D6 | P3 | Whether sub-word (8/16-bit) CPU reads of a 32-bit register are returned in the right byte lane by `ahb2apb.v` (read data is not shifted; `prdata` returns the whole word) | bench |

## E. Probes, upload, drivers

| ID | Pri | Question | What the SDK says | Resolve by |
|---|---|---|---|---|
| E1 | ~~P1~~ **RESOLVED (decision, 2026-10-24)** | ~~Does your ST-Link work…?~~ **How to flash/debug: use the vendor DAP-Link (CMSIS-DAP, SWD) that came with the board — `upload_protocol = debug_tool = cmsis-dap-openocd`. ST-Link is not needed.** Settings, OpenOCD chain and driver notes are in BUILD_FLOW §5.1a. *Not yet verified on the board* — see E7 | BUILD_FLOW §5.1a |
| E2 | ~~P1~~ **RESOLVED 2026-10-24** | ~~Driver for the DAP-Link~~ `MI_00` now on WinUSB after removing the `usbser` package `oem152.inf` (elevated `pnputil /delete-driver … /force`) + replug; `MI_01` (COM17) untouched. OpenOCD opens the probe | BUILD_FLOW §5.1a, §8.4 |
| E7 | ~~P1~~ **RESOLVED 2026-10-24** | ~~First flash + hardware check~~ Flashed logic (0x80027000) + firmware (0x80000000) with `pio -t logic` / `-t upload` over the DAP-Link; VERSION, SCRATCH and COUNTER verified over UART0; the probe's COM17 **is** wired to UART0 | BUILD_FLOW §8.7 |
| E8 | P2 | **`option byte complement error`** printed by `agrv options_read` (option-byte register `0x3fffffd`; the other fields look sane: RP off, FPGA address `0x80027000`). **Stays open — hard rule: never write option bytes or change read protection** (CLAUDE.md). Open: vendor quirk or real inconsistency? Does `pio -t logic` (which records the FPGA config address) touch the option area? | vendor |
| E3 | P2 | Does `agrv32flash` support USB-DFU upload from the PC, or only UART/I²C? | Usage string `Usage: %s [-bvngfhc] [-[rw] filename] [tty_device | i2c_device]` (strings in `agrv32flash.exe`); no `usb` protocol in the board JSON | vendor |
| E4 | P2 | Does serial upload at 460800 Bd work through typical USB-UART bridges (CH340/CP210x/FT232) with 8E1 and the ROM's baud-measure handshake? | `main.py:454-478`; `EX/dfu/src/boot.c:54-118` | bench |
| E5 | P3 | Production batch: `Downloader.exe` usage and licence | not read | vendor |
| E6 | P3 | Native J-Link GDB server (`jlink` without `-openocd`) is coded in `platform.py:232-253` but not listed in the board JSONs | — | ignore unless needed |

## F. Conflicts and stale information found in the SDK

| ID | Conflict | Where |
|---|---|---|
| F1 | Probe support: `README.txt:6` "supports Segger J-Link" vs board JSONs and example `platformio.ini` listing CMSIS-DAP and ST-Link | `README.txt:6`; `boards/agrv2k_103.json:41-49` |
| F2 | Versions: platform `VERSION` 1.8.8 vs `platform.json` 1.0.0 vs `RELEASE.txt` last entry 1.5.0 | `platforms/AgRV/VERSION:1`; `platform.json:16`; `RELEASE.txt:64` |
| F3 | PlatformIO engine `^5` in `platform.json:13-15` vs PlatformIO 6.1.19 installed here | install dir |
| F4 | `system.h:27-28` says max 100 MHz; boards go to 240 MHz | `packages/framework-agrv_sdk/src/system.h:27-28` |
| F5 | `README.txt:9` says `zadig-2.7.exe` is included; the folder has 2.8 and 2.9 | SDK root |
| F6 | `README.txt:18-20` names environments `dev, release, rtt, serial`; examples define `debug`/`release` with `setup_*` blocks | `EX/ahb_slave/platformio.ini:200-210` |
| F7 | `README.txt:248-250` lists `upload_protocol` as `jlink-openocd` or `serial` only; code supports six | `boards/agrv2k_103.json:41-49` |
| F8 | `board.h:28` `LED_GPIO_BITS (1 << 4)` selects only LED4 although four LEDs exist | `boards/agrv2k_103/board.h:26-28` |
| F9 | `FPGA_ADDR 0x80027000` is the *flash address of the bitstream*, not a register address | `board.h:20-22` |
| F10 | Supra `doc/INSTALL.txt` targets Windows XP–7 and Quartus 11.1; observed environment is Windows 11 and Quartus 13.1 | `packages/tool-agrv_logic/doc/INSTALL.txt:6-12` |
| F11 | LED/button mapping differs between `board.ve` and the DFU "AG32 demo board" `.ve` | `board.ve:12-15,62-65` vs `EX/dfu/dfu_usb.ve:5-11` |
| F12 | `framework-agrv_tinyusb/version.yml` says `repo.version: 0.0.0` | TinyUSB version unknown |

## G. Safety notes for later phases

- Do **not** run `.presetup.ps1` (deletes `AgRV_pio` in the current dir), `setup.py` (admin, creates links) or `update.py` (network, upgrades PlatformIO) without a decision; the install on this PC is already in place (SDK_OVERVIEW §4).
- PlatformIO on this PC is linked to the SDK by symlinks (`C:\Users\User\.platformio\packages\… → D:\TT\AgRV_pio\packages\…`), so edits/builds that write into those packages affect the shared SDK.
- Paths with non-ASCII characters break PlatformIO/the SDK (`INSTALL.txt:18-19`); keep the RTUtap repo path ASCII (it is: `D:\TT\Project_AGM\RS485`).
- Repo has no `CLAUDE.md`/git yet (checked at recon start), so Step 4's proposal is a new-file proposal.

