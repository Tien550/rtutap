# RTUtap — project notes for Claude

RTUtap is an RS-485 Modbus-RTU tap on an AGM **AG32** (RISC-V MCU + FPGA). The FPGA holds `rtutap_core`
and a register block; the CPU reads/writes it, gets interrupts, and bridges to a PC over USB CDC.

## Repository layout

```text
CLAUDE.md                     this file
docs/ag32/                    AG32 SDK reconnaissance (read these before touching the platform)
platform/ag32/                AG32 platform code (PlatformIO projects, FPGA logic)
platform/ag32/trial/ag32_probe/   bring-up trial: FPGA VERSION + COUNTER registers, CPU prints them over UART0
backups/                      flash dumps from the board — git-ignored, NEVER commit (vendor firmware)
```

## Rules

- **Git:** local commits only. No remote, no push, unless the user says so.
- **Never commit** vendor firmware, flash dumps, bitstreams (`*.bin`, `*.inc`, `*.prg`), `.elf/.hex`, `.pio/`, Supra/Yosys work dirs (see `.gitignore`).
- **The AG32 SDK (`D:\TT\AgRV_pio`) is read-only.** It is symlinked into `C:\Users\User\.platformio`. Copy examples out before building. Never run `.presetup.ps1`, `setup.py`, `update.py` without asking.
- **Ask before** writing anything to the board (flash/option bytes/lock/wipe) and before changing Windows drivers.
- Facts in docs/ag32 are tagged **[V]** verified in SDK source, **[I]** inferred, **[U]** unknown. Do not fill gaps from knowledge of other MCUs.

## AG32 platform facts (details and sources: docs/ag32/*.md)

- **Toolchain:** PlatformIO platform `AgRV` (PIO 6.1.19 at `C:\Users\User\.platformio\penv\Scripts\pio.exe`), GCC 11.1 `rv32imafc/ilp32f`. Logic tool Supra (`af.exe`) + bundled Yosys 0.61.
- **Logic build — native flow, no Quartus needed [V, built here]:** in the project run `pio run -e debug -t prelogic`; then in `logic/`:
  `af_map.bat -TQd -v 1 -L map.log -c af_map.tcl` and `af_run.bat --mode NATIVE` (scripts in `packages\tool-agrv_logic\bin`) → `<design>.bin`. Firmware: `pio run -e debug`.
- **Upload/debug probe: the vendor DAP-Link (CMSIS-DAP, SWD).** `upload_protocol = debug_tool = cmsis-dap-openocd`. ST-Link is not used. The probe's virtual COM port (COM17, 115200) is wired to the chip's **UART0** (verified). Its CMSIS-DAP interface (MI_00) must use the **WinUSB** driver — already fixed on this PC; if OpenOCD says "unable to find a matching CMSIS-DAP device", `usbser` got re-bound (BUILD_FLOW §5.1a, §8.4). Flash: `pio run -e debug -t logic` then `-t upload` (both verified); `pio` leaves the CPU halted — run with OpenOCD `reset run` or power-cycle.
- **FPGA clocks:** `sys_clock` = SYSCLK from the `.ve`; `bus_clock` = BUSCLK or the same net. Max for our chip is **[U]** (boards: 100/200/240 MHz) — keep the core clock a parameter, never hard-code it.
- **Budget:** device LUT/FF/RAM totals are **[U]**; LUT4 logic, M9K RAM. Measured: counter + 3 registers + AHB/APB bridge = 81 LUT4 + 151 FF, Fmax 208 MHz. Planning assumption ≈ 2K LUT4; keep `rtutap_core` + regs well below 1K LUT until measured.
- **Verilog:** plain Verilog-2005 that is legal for both Yosys (`read_verilog -sv`) and Quartus 13.1. No internal tri-states (tri-state only at top pins). Infer RAM as arrays (M9K); guard Altera megafunctions with `ifdef ALTA_SYN`. `resetn` from the MCU is active low.
- **Register interface:** user IP implements the standard port list (docs/ag32/CPU_FPGA_INTERFACE.md §2). CPU reaches it at `MMIO_BASE = 0x60000000` through the AHB slave `mem_ahb_*`; use the reference `ahb2apb.v` + an APB register block (32-bit, word-aligned). Window size and access latency are **[U]**.
- **hready rule (found by the trial build):** the flow ties every **undriven net to 0**, and `tri1`/`tri0` defaults do **not** apply. Every AHB slave IP must therefore **explicitly drive** `mem_ahb_hreadyout` (the bridge does this) **and `slave_ahb_hready = 1'b1`** (when the AHB-master port is unused). Otherwise place-and-route fails with `Slice rv32 pin slave_ahb_hready cannot be assigned to constant low`.
- **Interrupts:** `local_int[3:0]` (CPU interrupt bits 16–19, handlers `LOCAL_INTn_isr`) are the simplest path; also `EXT_INT0..7` (PLIC 37–44, active low) and shared GPIO interrupts. Level semantics: clear the source in the IP via a register write.
- **Pins:** RS-485 RX/TX/DE are declared in the `.ve` as `name PIN_nn:INPUT/OUTPUT`; the real PCB pins are **[U]** until the schematic is checked. USB D+/D− are PIN_70/71 (reserved when `USB0` is on) on the 100-pin package.
- **USB CDC:** start from `examples/usb/cdc_msc` (TinyUSB, full-speed, 64-byte buffers).
- **Board variant (read from the chip):** `DEVICE_ID 0x40200001`, **256 KB flash**, read-protection off, `AGRV2KL100` bitstream accepted. Use board id `agrv2k_103` (100 MHz, safe); 103 vs 303 cannot be told apart by ID (OPEN_QUESTIONS A1a). A full flash backup is in `backups/` (git-ignored, vendor firmware).

### Constraint changes for RTUtap
1. No fixed FPGA clock assumption — make it a parameter.
2. Treat the LUT/RAM budget as unverified; add a "measure utilisation" gate before Phase 7 sign-off.
3. The regs module is an AHB slave via `ahb2apb`, not a custom bus.
4. An interrupt to the CPU is allowed (4 local lines) — design the event/status register for it.
