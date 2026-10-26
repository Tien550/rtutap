# FPGA resources and limits (user logic)

Paths relative to `<path-to-AgRV_pio-sdk>`. `L` = `packages/tool-agrv_logic`, `EX` = `platforms/AgRV/examples`. **[V]** read in source, **[I]** inferred, **[U]** unknown.

## 1. Headline answer — real LUT / FF / RAM budget: not stated in the SDK, **measured in Phase 1 → §1a**

No file in the SDK gives the LUT, flip-flop, block-RAM, multiplier or PLL **count** for AGRV2K parts. The architecture database is inside `L/etc/arch/*.ar` and the binaries (`af.exe`), which I did not decode. What the SDK does show:

| Evidence | Value | Source |
|---|---|---|
| Logic element type | **LUT4** (`abc -lut 4`) + D flip-flops with enable / sync-reset | [V] `L/etc/af_map.tcl:158,174` |
| Largest shipped reference design | "about **1.8K LUTs**" for 10 UARTs with FIFOs + APB muxes, built for SYSCLK 200 / BUSCLK 100 | [V] `EX/multi_uart/readme.md:6-7`; `test_uart.ve:1-2` |
| Other usage figures | Analog IP: 230 LE (tiny), 520 LE (default), 1200 LE (huge) | [V] `EX/analog/readme.md:31-35` |
| Device naming | `AGRV2K…` and "2K" suggests ~2K LEs | [I], low confidence |
| Bitstream size | 100 KB uncompressed, < 48 KB compressed | [V] `EX/ahb_slave/platformio.ini:95-96` |
| RAM primitive | **M9K** (9 Kbit): true-dual-port up to 18-bit width, simple-dual-port up to 36-bit, 9-bit bytes, address 13 bits | [V] `L/map/share/agm/common/brams_m9k.txt:1-45`, `EX/ahb_slave/logic/ahb_slave.v:281` |
| Example RAM use | 4 KB dual-port RAM = M9K; HyperRAM FIFOs "1 block RAM" each | [V] `ahb_slave.v:46,236-282`; `EX/HyperRAM/hram_test/logic/ahb2hbus.v:52,58` |
| M9K **count** | **4** for AGRV2KL100, measured → §1a | [V] Supra packing report |
| Multiplier blocks | primitives `alta_mult`, `alta_multm` exist in the tool; count [U] | [V] `af_map.tcl:103` |
| Other hard blocks in the tool's IP list | `alta_pll*`, `alta_osc`, `alta_boot`, `alta_ufm*` (user flash), `alta_i2c`, `alta_spi`, `alta_irda`, `alta_saradc`, `alta_adc`, `alta_dac`, `alta_cmp`, `alta_mcu` | [V] `af_map.tcl:103`, `af_ip.tcl:3-4` (generic list, not AGRV2K-specific) |
| Package options | AGRV2KL100, L100H, L64, L64H, L48, Q32 (the "H" = with HyperRAM pins) | [V] `P/etc/gen_vlog:35-394` |

**Measured data point (trial build, 2026-10-24) [V]:** a 32-bit counter + 32-bit scratch register + AHB→APB bridge + register read mux = **81 LUT4 + 151 flip-flops, 0 RAM blocks**; post-route Fmax 208 MHz at a 100 MHz constraint (`platform/ag32/trial/ag32_probe`, BUILD_FLOW §8.2). Bundled Yosys is **0.61**. The total device capacity is still unknown, but the per-block cost is now measurable with `map.log` (`Printing statistics`).

**How to get the real number [action]:** (a) run a trial compile of `rtutap_core` and read the utilisation from Supra's report under `.pio/logic/…/alta_db` (`fmax.rpt`, `setup_summary.rpt.gz`, packing stats); (b) ask Alta Gate / AGM for the AGRV2K datasheet; (c) read the Supra GUI device info. None of these was done here.

**Planning budget for RTUtap (superseded by §1a, device total 2112 LUT4):** assumed ≈ 2K LUT4 total, minus the CPU-bridge glue. The multi_uart reference shows a full 10-channel UART bank fits in ≈ 1.8K LUTs, so a single RS-485 RTU core + register file + FIFOs should be a small fraction (hundreds of LUTs). Treat this as a working assumption until measured.

## 1a. Measured device capacity and block RAM (Phase 1, native flow, 2026-10-24) [V]

Source: Supra "Packing Statistics" of a real build for the project's device `AGRV2KL100` (build logs of `platform/ag32/trial/ag32_uart_synth` and `ag32_bram_probe`, `build_logs/supra_pnr.log`). The real chip is an AG32VF303CCT6 in LQFP-48 (BOARD.md §0): its logic device is `AGRV2KL48` (pin numbers of the LQFP-48 package); the Phase 7a build of `AGRV2KL48` reports the same totals (2112 LUT4 / 2112 registers / 4 block RAM / 128 pins, `platform/ag32/rtutap_sniff/build_logs/supra_pnr.log`).

| Resource | Total | Note |
|---|---|---|
| Logic cells ("Total Logics") | 2112 | LUT4 and FF are counted separately below; one LUT and one FF can share a cell |
| LUT4 | 2112 | |
| Registers | 2112 | |
| Block RAM | **4** | M9K, 9 Kbit each (9216 bit) |
| PLL | 1 | used by the platform clocking |
| Pins | 128 | |
| Logic clusters (tiles) | 132 | |

**M9K shapes** (`L/map/share/agm/common/brams_m9k.txt`, 13 address bits, byte = 9): true dual port widths 1, 2, 4, 9, 18; simple dual port (one read port + one write port) also 36.

Aspect ratios (depth × width): 8192×1, 4096×2, 2048×4, 1024×9, 512×18, and 256×36 (simple dual port only).

**Allocation measured by inferring `reg [W-1:0] mem [0:D-1]` with registered read (simple dual port):**

| Memory | Block RAMs used |
|---|---|
| 256×36 | 1 |
| 512×18, 1024×9 (8-bit data), 2048×4, 8192×1 | 1 each |
| 256×8 (TX FIFO, 2048 bit) | 1 |
| 512×36 | 2 |
| 256×64 | **2** (a 64-bit word needs two 36-bit-wide blocks, whatever the depth up to 256) |
| 512×64 | **4** (the whole device) |
| 16×64 (tiny) | **2** — small memories are not pushed into LUT/FF by the flow; a block is the smallest unit |
| 256×36 + 256×8 | 2 (the two memories are not merged into one block) |

Rule of thumb: blocks = ⌈width / 36⌉ × ⌈depth / 256⌉ at the widest aspect, or fewer with a narrower aspect for narrow words. Tools: `platform/ag32/trial/ag32_bram_probe/run_bram.ps1` (build only).

## 2. Clocks and PLL available to user logic

| Item | Value | Source |
|---|---|---|
| Sources | HSE crystal (default 8 MHz), HSI internal RC (10 MHz), OSC internal oscillator (8 MHz), plus an optional pin as PLL input | [V] `gen_vlog:607-609,1227,1855-1863`; `EX/dfu/dfu_usb_osc.ve` |
| PLL | 1 PLL, 5 outputs. PFD 4–30 MHz, VCO 600–1250 MHz (half-range with post-divider: 300–600 MHz), output divider ≤ 512 (cascade possible for very low frequencies), phase steps of 1/8 VCO period | [V] `gen_vlog:924-928,404,1044-1078` |
| What the logic receives as ports | `sys_clock` = PLL out 0 (= SYSCLK), `bus_clock` = PLL out 3 (= BUSCLK) or same as `sys_clock` | [V] `gen_vlog:1761-1762,1581-1585` |
| Extra clocks to logic | `PLLCLK1..4` (not 0) in the `.ve` + `PLL_CLKOUTn <name>`; arrive as `<name>_out_data`/`_out_en`, with global-clock buffers | [V] `EX/HyperRAM/hram_test/hram.ve:5-10`; `gen_vlog:1569-1572` |
| Reserved PLL outputs | out 0 = SYSCLK; out 1 = 60 MHz if USB is enabled; out 2 = 25 MHz (MII) / 50 MHz (RMII) if MAC is enabled; out 3 = BUSCLK if given | [V] `gen_vlog:1014-1034` |
| Max frequency on our chip | **[U]**. Shipped boards: 100 / 200 / 240 MHz CPU clock (103 / 303 / 407). 200 MHz and 240 MHz designs exist in the examples. The HyperBUS example uses 200 MHz logic clocks and says "Max: 200MHz" | [V] `boards/agrv2k_*.json:6`; `EX/ahb_slave/top.ve:1`; `EX/HyperRAM/hram_test/readme.md:7-8` |
| Clock-gating / switching | `alta_gclksw` selects HSI/HSE/PLL; `SYS_CLKEN` function pin can gate `sys_clock` | [V] `gen_vlog:1629-1647,1233` |
| SDC | generated base file creates clocks for `PIN_HSI`, `PIN_HSE`, `PIN_OSC` (asynchronous groups), `derive_pll_clocks -create_base_clocks`, false-path from MCU reset | [V] `P/etc/pre_logic.tcl:306-337` |

**For `rtutap_core`:** clocking from `sys_clock` or `bus_clock` is the supported, constraint-ready path. A dedicated lower clock via `PLLCLK1/2/4` is possible. The required frequency is trivially low for RS-485 (even 12 Mbit/s oversampled ×8 is ≈ 100 MHz); the question is only which clock the register bridge shares [I].

## 3. Pins and IO timing

- Assignable pins on AGRV2KL100: 94 pins + 3 clock pseudo-pins; see [BOARD.md](BOARD.md) [V] `gen_vlog:35-119`.
- IO timing helpers in `.ve`: `@ FAST_INREG:ON:<pin>`, `@ FAST_OUTREG:ON:<pin>`, `@ SLOW_SLEW_RATE:ON:<pin>`, `@ SECURITY_BIT:ON` [V] `RELEASE.txt:24-31`. Pull-ups via ASF: `set_instance_assignment -name WEAK_PULLUP -to <port> true` [V] `EX/multi_uart/logic/test_uart.asf:15`.
- The internal SPI works to ~40 MHz straight to pins; faster needs registered IO and pipelining [V] `EX/spi/fast_spi/readme.md:2-3`.
- LED guide (2017): use DDIO for PHY clocks, pipeline SDRAM inputs, `FAST_INPUT_REGISTER`; PLL lock can already be high in user mode, so do not use it directly as reset [V] `L/doc/LED_GUIDE.txt:1-48`.

## 4. Verilog support in this flow

There are **two** front-ends. Which one you use decides what is legal.

| | `QUARTUS` mode | `NATIVE` mode |
|---|---|---|
| Synthesis | Altera Quartus II (13.1 seen here) → `<design>.vo`, then Supra `read_design` | **Yosys** inside `L/map` → `<design>.vqm` → `read_design_and_pack -type vqm` |
| Source | `L/etc/af_run.tcl:181-243` | `L/etc/af_run.tcl:244-312`; `L/etc/af_map.tcl` |
| Macro defined | none of `ALTA_SYN` | `-DALTA_SYN` |
| Mapping | Cyclone IV E megafunctions are accepted (`altsyncram`, `dcfifo`, `altpll`, `cycloneive_clkctrl`) | RAM inferred from arrays (`reg [31:0] u_ram [1024]`) via `memory_libmap brams_m9k.txt`; or instantiate `dpram` under `ALTA_RAM` |

[V] `EX/ahb_slave/logic/ahb_slave.v:186-282`, `L/etc/af_map.tcl:88-199`, `P/etc/gen_vlog:1108-1139,1515-1566`.

What is **proven to be accepted** by at least one flow (shipped examples): `$clog2`, parameters, instance arrays (`multi_uart … u_uart[UART_GROUP-1:0](…)`, `EX/multi_uart/logic/multi_uart_ip.v:140`), `tri0`/`tri1` port types, tri-state only at pins (`assign x = oe ? d : 1'bz`, `ahb_slave.v:285`), unpacked-array memories, `` `ifdef ALTA_SYN ``, `defparam`. The native front-end is Yosys `read_verilog -sv` (SystemVerilog flag) [V] `af_map.tcl:88`.

Native-flow transformations [V] `af_map.tcl:112-194`: `flatten`, `proc`, `tribuf -logic`, `deminout`, `fsm`, `alumacc`, `memory` → M9K, `techmap` for arithmetic (`rodina/arith_map.v`), `dfflegalize` to DFFE / sync-reset (`-mince 5 -minsrst 5`), retiming `abc -dff -D 100`, `abc -lut 4`, IO pad mapping.

**Limitations visible in the sources**
- Tri-state / `inout` only at top-level pins (the generated top handles pin buffers; `deminout` + `tribuf -logic`), so keep internal buses non-tristate [I from `af_map.tcl:114-115`].
- Latches: `dfflegalize … -cell $_DLATCH_?_ x` allows latches but they are not recommended [V] `af_map.tcl:158`; avoid.
- Async reset flops with enable and reset together are legalised by the tool; `-cell $_ALDFFE_???_ 0` also allowed [V] same line.
- Unconnected/unspecified outputs are tied by `setundef -zero` [V] `af_map.tcl:152,163`.
- The exact Yosys version and the supported SystemVerilog subset: **[U]**.
- Only one `ALTA_SYN` branch should be written per memory; both branches appear in shipped IPs.
- Timing closure requires an `.sdc`; the generated one covers only the base clocks. Copy the multicycle section from `EX/ahb_slave/logic/top.sdc:21-36` when `BUSCLK ≠ SYSCLK` [V].
- IP pin directions in `.ve` and in the IP module must match; mismatch is a hard error (`gen_vlog:1944-1957`) [V].

## 5. Hard peripherals that need no LUTs

These sit in the MCU, are muxed to package pins through the fabric's IO ring, and need only `.ve` lines (see [PERIPHERALS.md](PERIPHERALS.md)): UART×5 (each with TX/RX/RTS/CTS function pins), SPI×2 (quad capable), I²C×2, CAN×1, GPTIMER×5, TIMER×2, GPIO×10 banks of 8, USB OTG FS, Ethernet MAC (MII/RMII), ADC×3, DAC×2, CMP×1, RTC, watchdogs, DMAC, CRC [V] `S/AltaRiscv.h:13-305`; `analog/readme.md:4`. For a simple RS-485 slave, the **hard UART with its RTS pin** is a possible alternative to a logic UART [I].
