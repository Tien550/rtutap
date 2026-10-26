# CPU ↔ FPGA interface (user logic as a memory-mapped peripheral)

Paths relative to `<path-to-AgRV_pio-sdk>`. `P` = `platforms/AgRV`, `S` = `packages/framework-agrv_sdk/src`, `EX` = `P/examples`. **[V]** read in source, **[I]** inferred, **[U]** unknown (see [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)).

## 1. Architecture in one picture

```text
 .ve file ──► gen_vlog ──► <design>.v (generated TOP)  ──►  alta_rv32 rv32  (the hard MCU, instance name "rv32")
                                    │                         ▲ ▲ ▲
                                    │ instance "macro_inst"   │ │ └ ext_int, GPIO shared signals
                                    ▼                         │ └── ext_dma_*, local_int
                         <ip_name>.v  (YOUR LOGIC) ◄──── mem_ahb_*  (CPU is master, your logic = AHB slave)
                                                   ────► slave_ahb_* (your logic = AHB master into the MCU bus)
```

[V] `P/etc/gen_vlog:1775,1828` (instances `macro_inst` and `rv32`), `:1711-1743` (bus wires). The generated top is named after the `.ve` file (`gen_vlog:2061`); your IP module and file must be named `ip_name` (`common.py:357`, `gen_vlog:1774`).

Three independent CPU↔logic channels exist:

1. **AHB memory window** `mem_ahb_*` at `MMIO_BASE = 0x60000000` — CPU reads/writes registers/RAM in your logic (this is the "regs module" path).
2. **AHB master** `slave_ahb_*` — your logic reads/writes MCU memory (SRAM/flash/peripherals) itself.
3. **Side-band signals** — `local_int[3:0]`, 4 external DMA request channels, `EXT_INT0..7`, and any GPIO bit routed to a logic wire.

## 2. Required top-level ports of the user IP

The generated top instantiates the IP **by name with all of these ports**, so the IP module must declare every one (unused outputs may be left undriven; `tri0`/`tri1` give default 0/1). This is the canonical template the tool itself writes [V] `EX/HyperRAM/rgb/logic/hram_ip_tmpl.v:12-50` (from `gen_vlog:1096-1106`):

```verilog
  // ---- your pins and wires from the .ve (see 6) go first ----
  input              sys_clock,              // fast clock, = SYSCLK
  input              bus_clock,              // = BUSCLK if given, else = sys_clock
  input              resetn,                 // active low, from the MCU
  input              stop,                   // MCU "stop" state (low-power)
  // MCU -> logic AHB slave port (CPU is the master)
  input       [1:0]  mem_ahb_htrans,
  input              mem_ahb_hready,
  input              mem_ahb_hwrite,
  input       [31:0] mem_ahb_haddr,
  input       [2:0]  mem_ahb_hsize,
  input       [2:0]  mem_ahb_hburst,
  input       [31:0] mem_ahb_hwdata,
  output tri1        mem_ahb_hreadyout,
  output tri0        mem_ahb_hresp,
  output tri0 [31:0] mem_ahb_hrdata,
  // logic -> MCU AHB master port (your logic is the master)
  output tri0        slave_ahb_hsel,
  output tri1        slave_ahb_hready,
  input              slave_ahb_hreadyout,
  output tri0 [1:0]  slave_ahb_htrans,
  output tri0 [2:0]  slave_ahb_hsize,
  output tri0 [2:0]  slave_ahb_hburst,
  output tri0        slave_ahb_hwrite,
  output tri0 [31:0] slave_ahb_haddr,
  output tri0 [31:0] slave_ahb_hwdata,
  input              slave_ahb_hresp,
  input       [31:0] slave_ahb_hrdata,
  // DMA requests to the MCU DMAC, 4 channels
  output tri0 [3:0]  ext_dma_DMACBREQ,  output tri0 [3:0] ext_dma_DMACLBREQ,
  output tri0 [3:0]  ext_dma_DMACSREQ,  output tri0 [3:0] ext_dma_DMACLSREQ,
  input       [3:0]  ext_dma_DMACCLR,   input       [3:0] ext_dma_DMACTC,
  // interrupts to the CPU
  output tri0 [3:0]  local_int
```

- **Idle values you must drive yourself:** `mem_ahb_hreadyout = 1` (otherwise the CPU hangs) and `slave_ahb_hready = 1`. The generated *template* contains these two `assign`s (`gen_vlog:1104-1105`), but the `tri1` port type is **not** a safe default: in the native Yosys flow an undriven net becomes 0 and P&R fails with `Slice rv32 pin slave_ahb_hready cannot be assigned to constant low` [V, hit during the trial build, see BUILD_FLOW §8.3]. Always write `assign slave_ahb_hready = 1'b1;` when you do not use the master port.
- Ports/wires you declare in the `.ve` that are **not** MCU function pins appear at the top of the port list (names and directions from the `.ve`) [V] `gen_vlog:1759`; see 6.
- Clock ports: `sys_clock` = `sys_gck` (global-buffered system clock), `bus_clock` = `bus_clk` [V] `gen_vlog:1761-1762`. Both are inputs only; the IP cannot gate the MCU clock.
- `stop` = the MCU's `sys_ctrl_stop` [V] `gen_vlog:1686,1764`. Behaviour while stopped: **[U]**.

## 3. Clock and reset seen by the logic

| Signal | Source | Details |
|---|---|---|
| `sys_clock` | PLL output 0 via clock switch `alta_gclksw` (HSI / HSE / PLL) and a global clock buffer | `SYSCLK <MHz>` in the `.ve` (default 100); HSE default 8 MHz, HSI 10 MHz, OSC 8 MHz [V] `gen_vlog:607-609,1629-1651,1855-1863` |
| `bus_clock` | PLL output 3 if `BUSCLK` given; otherwise the same net as `sys_clock` | `SYSCLK/BUSCLK` must be an integer ratio within 0.1 MHz, else error [V] `gen_vlog:1028-1034,1581-1585` |
| extra clocks | `PLLCLK1..4 <MHz>` (+ `_PHASE`) and `PLL_CLKOUTn <name>` in the `.ve`: the logic receives `<name>_out_data` (clock) and `<name>_out_en` as **inputs** | [V] `EX/HyperRAM/hram_test/hram.ve:5-10`; `EX/HyperRAM/hram_test/logic/hram_ip.v:9-10`. `PLLCLK0` = SYSCLK; `PLLCLK1` forced to 60 MHz if `USB0` used; `PLLCLK2` forced to 25/50 MHz if MAC used (`gen_vlog:1014-1025`) |
| `resetn` | `resetn_out` from the MCU core ("sys_resetn") | Active low. Examples use it async: `ahb2apb(.reset(!resetn))` with `always @(posedge clk or posedge reset)` [V] `EX/ahb_slave/logic/ahb_slave.v:88`; `ahb2apb.v:56`. The generated SDC puts `set_false_path -from rv32|resetn_out` [V] `P/etc/pre_logic.tcl:335` |
| PLL | single PLL `pll_inst`, 5 outputs; PFD 4–30 MHz, VCO 600–1250 MHz, divider ≤ 512 | [V] `gen_vlog:924-928,404,1438-1459` |
| Clock-domain assumption | `sys_clock` ↔ `bus_clock` treated as related; SDC uses 2-cycle multicycle paths between them | [V] `EX/ahb_slave/logic/top.sdc:21-36` |

**Maximum SYSCLK on our chip: [U].** Evidence: board definitions `f_cpu` 100 MHz (103), 200 MHz (303), 240 MHz (407) [V] `boards/agrv2k_*.json:6`; examples run `SYSCLK 240`/`BUSCLK 120` on the 407 board (`EX/ahb_slave/top.ve:1-2`), 200/100 (`EX/multi_uart/test_uart.ve:1-2`), 150 (`EX/HyperRAM/hram_test/hram.ve:1`); PSRAM readme: "SYSCLK … at most 200MHz" (`EX/spi/psram/readme.md:4`); `S/system.h:27-28` still says "100MHz … must not exceed 100MHz" (stale, for another part). Which variant is on our board decides it (device ID read: `agrv2k_103.json:37` = `0x40200001`; see [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md)).

## 4. AHB slave window (CPU → registers in the logic)

### 4.1 Address map

| Region | Address | Source |
|---|---|---|
| **User logic window `MMIO_BASE`** | `0x60000000` | [V] `P/boards/agrv2k_103/board.h:24` |
| Window size | **[U]**. At least 32 MB is in use (`ahb2reg` at offsets `0x1000000–0x1ffffff`) | [V] `EX/HyperRAM/rgb/readme.md:49-52` [I] for the size |
| Another logic-related range | `0x70000000` is the target of the RGB DMA trigger (HyperRAM-rgb example) — likely a second window, not documented | [V] `EX/HyperRAM/rgb/readme.md:42`; [U] meaning |
| Logic bitstream in flash (**not a register address**) | `FPGA_ADDR 0x80027000` (name is misleading) | [V] `board.h:20-22` |
| MCU peripherals | APB `0x40010000…` (FCB0, WDOG, SPI0/1, GPIO0-9 @0x40014000+0x1000·n, TIMER, GPTIMER, UART0-4 @0x40025000+0x1000·n, CAN, I2C), AHB `0x41000000` DMAC0, `0x41001000` USB0, `0x41002000` CRC, `0x41040000` MAC0; SYS ctrl `0x03000000`; CLINT `0x02000000`; PLIC `0x0C000000` | [V] `S/AltaRiscv.h:13-227`; `S/system.h:71`; `S/interrupt.h:40,71` |
| SRAM / flash / ITIM / ROM | `0x20000000` / `0x80000000` / `0x10000000` / `0x00010000` | [V] `builder/common.py:292-307` |

Registers inside the window are whatever your logic decodes from `mem_ahb_haddr` (examples use the low `ADDR_BITS`). Example layouts: multi_uart = 4 KB per group, 0x100 per UART instance (`EX/multi_uart/src/main.c:7-9`); analog = peripherals at `0x60000000 + n·0x1000` (`EX/analog/readme.md:7-14`).

### 4.2 Bus protocol and timing

- Plain **AHB(-Lite)**: `htrans[1]` = NONSEQ/SEQ valid, `hwrite`, `haddr[31:0]`, `hsize[2:0]`, `hburst`, `hwdata[31:0]`, `hrdata[31:0]`, `hreadyout`, `hresp`. The CPU is the only master on this port. [V] `ahb2apb.v:1-31,56-71`.
- Data width 32 bit; sub-word writes via `hsize` and `haddr[1:0]` (`ahb2apb.v:52`); the toolchain is built with `-mstrict-align`, so the compiler never emits unaligned accesses [V] `builder/main.py:103`.
- Wait states: drive `hreadyout` low to stall. The generated SDC lets `mem_ahb_hreadyout` arrive one cycle late at the MCU ("it's ok for rv32 to receive mem_ahb_hreadyout 1 cycle late") [V] `EX/ahb_slave/logic/top.sdc:32-34`.
- Reference bridge `ahb2apb.v`: latches the address phase in `sys_clock`, hands over to an APB master in `bus_clock` (idle → setup → access, waits for `pready`), then releases `hreadyout`. `hresp` is raised when `pslverr` is seen [V] `ahb2apb.v:56-162`. Every access costs several `bus_clock` cycles; **measured cycles [U]**. A single-clock AHB→RAM bridge, `ahb2ram.v`, exists in `EX/custom_ip/ip/logic/` (instantiated at `custom_ip.v:63-79`); I did not read its source, so its wait-state behaviour is [U].
- Read data must be valid when `hreadyout` rises; the APB RAM bridge returns data one cycle after the setup-phase read strobe (`apb2ram.v:22-30`) [V].
- Error response: `mem_ahb_hresp` (1 = error) [V].

### 4.3 CPU side (C)

```c
#include "board.h"                          // brings in alta.h, MMIO_BASE
WR_REG(MMIO_BASE + 0x00, value);            // util.h:54  (volatile 32-bit write)
uint32_t v = RD_REG(MMIO_BASE + 0x04);      // util.h:53
// or struct-style, as the SDK examples do:
#define MUARTx(g,i) ((UART_TypeDef *)(0x60000000 + (g)*0x1000 + (i)*0x100))   // EX/multi_uart/src/main.c:7-9
```

## 5. Logic → CPU: interrupts, DMA, direct access

### 5.1 Interrupts — yes, the logic can interrupt the CPU

| Path | Logic side | CPU side | Source |
|---|---|---|---|
| **`local_int[3:0]`** (recommended, simplest) | drive `local_int[n]` high (level) while pending; clear via your own register | CLINT local interrupts, mie bits **16–19** (`LOCAL_INT0_IRQn…3` = 16–19); enable with `INT_EnableIntLocal(LOCAL_INTn_IRQn)`; handler = `void LOCAL_INTn_isr(void)` (weak default overridden by name) | [V] `S/AltaRiscv.h:324-329,380-383,453-456`; `S/interrupt.h:22`; `S/interrupt.c:46,56-83`; `EX/multi_uart/logic/multi_uart_ip.v:54`; `EX/multi_uart/src/main.c:47-79,136-139` |
| **`EXT_INT0..7`** via PLIC | map in `.ve`: `EXT_INT0 ext_int[0]` → IP gets an output port `ext_int_in[...]`; **active low** (generated top inverts: `ext_int = {…!pin}`) | PLIC IRQ **37–44**; `INT_EnableIRQ(EXT_INT0_IRQn, PLIC_MAX_PRIORITY)`; handler `EXT_INTn_isr`. Priority 1–15 | [V] `gen_vlog:1237,1708`; `multi_uart_ip.v:55`; `S/AltaRiscv.h:308-321`; `S/interrupt.c:4-8`; `multi_uart/src/main.c:81-87,142-145` |
| **Shared GPIO interrupt** | `GPIO3_0 gpio_int[0]:INPUT` in `.ve` → IP drives `gpio_int_in[0]`; use level mode | `GPIO_IntConfig(GPIO3, bits, GPIO_INTMODE_HIGHLEVEL)`, `GPIO_EnableInt`, PLIC `GPIO3_IRQn` (= 10, `S/AltaRiscv.h:56`), handler `GPIO3_isr` reads `GpioMIS` | [V] `multi_uart/test_uart.ve:38-39`; `multi_uart_ip.v:56`; `multi_uart/src/main.c:113-131,148-151` |

Notes:
- Global enables: `board_init()` calls `INT_Init()`, `INT_EnableIntGlobal()`, `INT_EnableIntExternal()` [V] `boards/agrv2k_103/board.c:139-141`. `INT_Init()` disables all PLIC and `mie` bits, so enable yours **after** `board_init()`.
- Default dispatcher `handle_trap_nonest` calls `clint_isr[cause]` for local ints and `plic_isr[irq]` for PLIC, then `INT_CompleteIRQ` [V] `interrupt.c:56-83`. Keep ISRs short; no nesting by default (`AGRV_NESTED_INTERRUPT` selects the nested handler, `interrupt.c:141-145`).
- Interrupt flags are *level* signals: the multi_uart IP computes `interrupts <= (enable & status)…` each cycle and software clears the source through a register write (`uart_regs.v:167-181,208`) [V]. Edge-style `local_int` pulses are **[U]**.

### 5.2 DMA requests (logic → MCU DMAC)

- 4 external request channels, each with `DMACBREQ/LBREQ/SREQ/LSREQ` (burst, last burst, single, last single) as logic outputs and `DMACCLR` / `DMACTC` (clear, terminal count) as logic inputs [V] `gen_vlog:1736-1742`.
- On the CPU side the request numbers are `EXT_DMA0_REQ…EXT_DMA3_REQ` = 1…4 [V] `S/AltaRiscv.h:6-11`; they go into the source/destination request fields of `DMAC_Config(...)` [V] `EX/multi_uart/src/main.c:32-45,52-53,167` (`DMAC_Config(ch, src, dst, incr, incr, width, width, burst, burst, size, flowctrl, src_req, dst_req)`, `S/dmac.h:177`).
- Multi-UART example: only 4 DMA requests exist; `ext_dma_DMACBREQ = { tx_dma_req[1:0], rx_dma_req[1:0] }` (`multi_uart_ip.v:59-60`) [V].
- Number of DMAC channels / channel limits: **[U]** (examples use channels 0–4 and 7).
- Memory-to-memory DMA against the logic window works: `DMAC_WaitedTransfer(DMAC_CHANNEL7, src, MMIO_BASE, …)` [V] `EX/ahb_slave/src/main.c:31-37`.

### 5.3 Logic as AHB master (`slave_ahb_*`)

The logic can read/write any MCU address (SRAM, peripherals). Example: CPU writes the source pointer into the logic (`WR_REG(MMIO_BASE, data_buf)`), toggles a GPIO bit shared with the logic as a trigger, and the logic copies the block with its own AHB master, then signals completion on the same GPIO as an input [V] `EX/ahb_slave/src/main.c:49-75`, `EX/ahb_slave/logic/ahb_slave.v:135-184`. Master drives `slave_ahb_hsel/htrans/haddr/…` and honours `slave_ahb_hreadyout`, `slave_ahb_hresp`.

### 5.4 CPU GPIO ↔ logic (no bus, lowest latency)

`.ve` lines like `GPIO0_0 ip_pin:INPUT` + `GPIO0_0 ip_pin:OUTPUT` give the IP the ports `ip_pin_out_data`, `ip_pin_out_en` (what the CPU GPIO drives) and `ip_pin_in` (what the logic feeds back) [V] `EX/ahb_slave/top.ve:10-12`, `ahb_slave.v:9-12`; CPU side uses ordinary `GPIO_*` calls (`S/gpio.h:44-66`). Naming rule `<name>_in`, `<name>_out_data`, `<name>_out_en` [V] `gen_vlog:845-853,1753-1758`.

## 6. `.ve` file syntax (clocks and pins)

One statement per line, `#` starts a comment, spaces around `:` are ignored [V] `gen_vlog:861-922`.

```text
SYSCLK 100               # MHz, float. Default 100.                         (gen_vlog:900,608)
BUSCLK 50                # optional; integer divider of SYSCLK              (:904,1028)
HSECLK 8                 # external crystal MHz. Default 8.                  (:898,607)
PLLINCLK 8               # PLL input MHz (default = HSECLK)                  (:906,1036)
PLL_CLKIN PIN_OSC:INPUT  # choose PIN_HSE (default) / PIN_HSI / PIN_OSC / pin (:1227; EX/dfu/dfu_usb_osc.ve)
PLLCLK3 200              # extra PLL outputs 1-4 (0 = SYSCLK)                (:911)
PLLCLK4_PHASE 90         # degrees                                           (:913)
USB0 device              # host | device | otg; reserves PIN_70/PIN_71 (DM/DP) (:902,1188-1190,656-657)
@ SLOW_SLEW_RATE:ON:GPIO2_1   # pin assignment pass-through (RELEASE.txt:24-31; gen_vlog:896-897)

# pin assignments:   <function-pin | GPIOx_y | ip-name>  <PIN_n | const | ip-wire>  [:INPUT|:OUTPUT|:INOUT[:oe]]
UART0_UARTRXD PIN_69     # MCU function pin to package pin
GPIO4_1 PIN_34           # GPIO bit to package pin
rs485_rxd PIN_20:INPUT   # name that is neither function nor GPIO => direct pin of YOUR IP (port "rs485_rxd")
uart_rxd[0] PIN_1 :INPUT # buses are formed from name[i]                      (:786-831)
EXT_INT0 ext_int[0]      # function pin to an IP wire (no device pin) => IP port ext_int_in[]
GPIO0_0 ip_pin:INPUT     # GPIO to IP wire; ":INPUT" = IP drives it, ":OUTPUT" = CPU drives it
```

Rules enforced by the generator [V] `gen_vlog:699-771`: the device pin must be in the package's pin list; at most one output driver per device pin; an input function pin can be assigned to only one device pin; function pins have fixed directions (e.g. `UARTx_UARTRXD` input, `UARTx_UARTTXD` output). `-y`/`logic_toppin` uses physical pin names for the top ports instead of function names (`common.py:514`, `gen_vlog:1315-1322`).

Header `.hx` generated from the same file carries `BOARD_PLL_FREQUENCY`, `BOARD_BUS_FREQUENCY`, `BOARD_HSE_FREQUENCY`, `USB0_MODE` etc. for the C side [V] `gen_vlog:1849-1895`; use `BOARD_BUS_FREQUENCY` for baud-rate dividers in logic-clocked peripherals (`EX/multi_uart/src/main.c:159`).

## 7. Minimal example — both sides

> **Status: derived, NOT synthesized or compiled.** (A *different*, simpler design — VERSION/COUNTER/SCRATCH registers behind the same `ahb2apb.v` — **was** built successfully with the native flow: `platform/ag32/trial/ag32_probe`, BUILD_FLOW §8. It is the better copy-paste starting point; this section's example adds the interrupt.) It is assembled from verified building blocks: the port list from the generated template (§2), `ahb2apb.v` copied from `EX/ahb_slave/logic/` (unchanged), APB timing as in `apb2ram.v`/`uart_regs.v`, interrupt wiring as in `multi_uart_ip.v`, and the C access style of `EX/multi_uart/src/main.c`. Pin numbers are placeholders.

`rtutap.ve`
```text
SYSCLK 100
BUSCLK 50
HSECLK 8
UART0_UARTRXD PIN_69
UART0_UARTTXD PIN_68
rs485_rxd PIN_20:INPUT       # placeholder pins
rs485_txd PIN_21:OUTPUT
rs485_de  PIN_22:OUTPUT
```

`platformio.ini` (relevant keys; others as in `EX/ahb_slave/platformio.ini`)
```ini
[setup]
board = agrv2k_103
framework = agrv_sdk
[setup_logic]
board_logic.ve = rtutap.ve
board_logic.device = AGRV2KL100
ip_name = rtutap_ip
logic_dir = logic
```
Files in `logic/`: `rtutap_ip.v` (below), `ahb2apb.v` (copy from the example), `rtutap.sdc` (copy/adapt `EX/ahb_slave/logic/top.sdc`).

`logic/rtutap_ip.v`
```verilog
`timescale 1ns/1ps
module rtutap_ip (
  input         rs485_rxd,  output rs485_txd,  output rs485_de,       // from the .ve
  input         sys_clock,  input bus_clock,   input resetn, input stop,
  input  [1:0]  mem_ahb_htrans,  input mem_ahb_hready,  input mem_ahb_hwrite,
  input  [31:0] mem_ahb_haddr,   input [2:0] mem_ahb_hsize, input [2:0] mem_ahb_hburst,
  input  [31:0] mem_ahb_hwdata,
  output tri1   mem_ahb_hreadyout, output tri0 mem_ahb_hresp, output tri0 [31:0] mem_ahb_hrdata,
  output tri0   slave_ahb_hsel,  output tri1 slave_ahb_hready, input slave_ahb_hreadyout,
  output tri0 [1:0] slave_ahb_htrans, output tri0 [2:0] slave_ahb_hsize, output tri0 [2:0] slave_ahb_hburst,
  output tri0   slave_ahb_hwrite, output tri0 [31:0] slave_ahb_haddr, output tri0 [31:0] slave_ahb_hwdata,
  input         slave_ahb_hresp, input [31:0] slave_ahb_hrdata,
  output tri0 [3:0] ext_dma_DMACBREQ, output tri0 [3:0] ext_dma_DMACLBREQ,
  output tri0 [3:0] ext_dma_DMACSREQ, output tri0 [3:0] ext_dma_DMACLSREQ,
  input       [3:0] ext_dma_DMACCLR,  input       [3:0] ext_dma_DMACTC,
  output tri0 [3:0] local_int
);
  // AHB (sys_clock) -> APB (bus_clock): unchanged reference bridge from the ahb_slave example
  wire        apb_psel, apb_penable, apb_pwrite, apb_pready, apb_pslverr;
  wire [11:0] apb_paddr;  wire [31:0] apb_pwdata, apb_prdata;  wire [3:0] apb_pstrb;  wire [2:0] apb_pprot;
  ahb2apb #(12) u_ahb2apb (
    .reset(!resetn), .ahb_clock(sys_clock), .ahb_hmastlock(1'b0), .ahb_htrans(mem_ahb_htrans),
    .ahb_hsel(1'b1), .ahb_hready(mem_ahb_hready), .ahb_hwrite(mem_ahb_hwrite),
    .ahb_haddr(mem_ahb_haddr[11:0]), .ahb_hsize(mem_ahb_hsize), .ahb_hburst(mem_ahb_hburst),
    .ahb_hprot(4'b0011), .ahb_hwdata(mem_ahb_hwdata), .ahb_hrdata(mem_ahb_hrdata),
    .ahb_hreadyout(mem_ahb_hreadyout), .ahb_hresp(mem_ahb_hresp),
    .apb_clock(bus_clock), .apb_psel(apb_psel), .apb_penable(apb_penable), .apb_pwrite(apb_pwrite),
    .apb_paddr(apb_paddr), .apb_pwdata(apb_pwdata), .apb_pstrb(apb_pstrb), .apb_pprot(apb_pprot),
    .apb_pready(apb_pready), .apb_pslverr(apb_pslverr), .apb_prdata(apb_prdata));

  // Register block: 0x00 CTRL (R/W), 0x04 STATUS (R, bit0 = event pending), 0x08 ACK (W1C of STATUS)
  reg  [31:0] ctrl;  reg status0;  reg [31:0] rdata;
  wire wr = apb_psel && !apb_penable &&  apb_pwrite;      // same strobes as apb2ram.v:29-30
  wire rd = apb_psel && !apb_penable && !apb_pwrite;
  always @(posedge bus_clock or negedge resetn)
    if (!resetn) begin ctrl <= 32'b0; status0 <= 1'b0; end
    else begin
      if (wr && apb_paddr[7:2] == 6'd0) ctrl <= apb_pwdata;
      if (wr && apb_paddr[7:2] == 6'd2 && apb_pwdata[0]) status0 <= 1'b0;
      // if (<rx frame done>) status0 <= 1'b1;   // set from the real rtutap_core
    end
  always @(posedge bus_clock)
    if (rd) rdata <= (apb_paddr[7:2] == 6'd0) ? ctrl : (apb_paddr[7:2] == 6'd1) ? {31'b0, status0} : 32'b0;
  assign apb_prdata  = rdata;
  assign apb_pready  = 1'b1;
  assign apb_pslverr = 1'b0;

  assign slave_ahb_hready = 1'b1;                          // REQUIRED idle value (native flow ties undriven nets to 0)
  assign local_int = {3'b000, status0 & ctrl[8]};          // level interrupt, enable = CTRL[8]
  assign rs485_txd = 1'b1;  assign rs485_de = 1'b0;        // placeholders for rtutap_core
endmodule
```

`src/main.c`
```c
#include "board.h"
#define RT_CTRL    (MMIO_BASE + 0x00)
#define RT_STATUS  (MMIO_BASE + 0x04)
#define RT_ACK     (MMIO_BASE + 0x08)
void LOCAL_INT0_isr(void)                     // overrides the weak default (interrupt.c:46)
{
  WR_REG(RT_ACK, 1);                          // clear the pending flag inside the logic
  /* handle event */
}
int main(void)
{
  board_init();                               // clocks, INT_Init, global enables (board.c:90-169)
  WR_REG(RT_CTRL, 1u << 8);                   // enable the interrupt in the logic
  INT_EnableIntLocal(LOCAL_INT0_IRQn);        // mie bit 16 (interrupt.h:22)
  while (1) { UTIL_IdleMs(100); }
}
```
