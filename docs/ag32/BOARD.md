# AG32 board information (SDK reference board, pins, clocks)

Paths relative to `<path-to-AgRV_pio-sdk>`. `B` = `platforms/AgRV/boards`. **[V]** read in source, **[I]** inferred, **[U]** unknown.

> **Important:** the SDK ships **generic reference boards**, not a schematic of *your* physical board. Everything below about LEDs/buttons/connectors describes the SDK's `agrv2k_*` reference board (`B/agrv2k_103/board.ve`). Whether your RTUtap hardware matches it is **[U]** — check against your schematic.

## 0. The real board (from the chip marking, board photos and the AG32 datasheet 2023-03; user, 2026-10-26) — supersedes the 100-pin assumptions below

- **Chip: AG32VF303CCT6** — variant **303**, package **LQFP-48**, 256 KB flash. (Earlier docs said 103 / LQFP-100: wrong.) **IO absolute maximum is 3.6 V: the pins are NOT 5 V tolerant** — a 5 V signal on any pin can destroy the chip (adapters must be 3.3 V; also in hw_test.md).
- **SDK board definition:** the SDK has `agrv2k_303` (`B/agrv2k_303.json`, `B/agrv2k_303/`). Compared with `agrv2k_103` (file diff 2026-10-26): **only `f_cpu` (200 MHz vs 100 MHz) and `name` differ**; `board.ve` differs only in `SYSCLK` (200 vs 100); flash 256 KB, `device_id 0x40200001` and `AGRV2KL100` logic device are the same in both JSONs. **At SYSCLK 100 MHz the 303 definition changes nothing**, so the verified `agrv2k_103` build at SYSCLK 100 MHz is kept (the part may run faster, but 100 MHz is the project's clock, CLAUDE.md). The *logic device* string is a different matter: see "Pin numbers" below.
- **Pin numbers on the header are chip (LQFP-48) pin numbers.** On the header: **10–19, 21, 22, 25–29, 35, 38, 39**. Not on the header: **30 / 31 UART0** (TX / RX, wired to the DAP-Link virtual COM = COM17), **32 / 33 USB DM / DP**, **34 / 37 JTMS / JTCK** (SWD to the probe), **20 BOOT1**. Pins 38 / 39 are JTDI / JTDO: **avoid them**. NRST = PIN_7, BOOT0 = PIN_44 (SDK `EX/uart_master/readme.md`, L48 column).
- **RTUtap pins (LQFP-48), map of 2026-10-26 (Phase 7b): RS-485 RX = PIN_16 (internal pull-up), TX = PIN_17, DE = PIN_18** — the board owner checked with a multimeter that PIN_16..18 have no on-board loads. The Phase 7a assignment 25 / 26 / 27 is gone: **the board LEDs are on PIN_25, PIN_26, PIN_27, PIN_28 and the button SW2 on PIN_29** (an LED on the DE pin would pull it toward high while the FPGA is unconfigured). **Mode switches: MODE0 = PIN_21, MODE1 = PIN_22**, internal pull-ups, switch/jumper to GND. (`PIN_66` in the Phase 7a plan came from the LQFP-100 reference board and is dropped; guesses about pins 41-46 for the LEDs are void.)
- **LQFP-48 table** — assignable pins of `AGRV2KL48` (`gen_vlog` `CHIP_INFO['AGRV2KL48']`, [V]): `PIN_2, 10–22, 25–35, 37–43, 45, 46` plus the pseudo-pins `PIN_HSE, PIN_HSI, PIN_OSC, CLKLOCAL_RTC`. Roles on this board:

| Pin(s) | Role | On the header |
|---|---|---|
| 16 / 17 / 18 | **rs485_rxd / rs485_txd / rs485_de** (RTUtap; no on-board loads) | yes |
| 21 / 22 | **mode0 / mode1** hardware mode switches (pull-ups) | yes |
| 25 / 26 / 27 / 28 | **on-board LEDs** (`led0..led3`; polarity and order: see "LEDs" below) | yes |
| 29 | **button SW2** (input only, pull-up, never driven) | yes |
| 10-15, 19, 35 | free GPIO / peripheral pins | yes |
| 38 / 39 | JTDI / JTDO — avoid | yes |
| 30 / 31 | UART0 TXD / RXD (DAP-Link COM17, `UART0_UARTTXD PIN_30`, `UART0_UARTRXD PIN_31`) | no |
| 32 / 33 | USB DM / DP (native USB; the second Type-C "USB1" probably goes here — see below) | no |
| 34 / 37 | JTMS / JTCK (SWD) | no |
| 20 | BOOT1 | no |
| 2, 40–43, 45, 46 | assignable on `AGRV2KL48`, not on the header (what the board connects to them is **[U]**) | no |
| 7 / 44 | NRST / BOOT0 (not assignable) | – |
| 1, 3–6, 8, 9, 23, 24, 36, 47, 48 | not in the assignable list: power / ground / crystal / NC (roles not documented in the SDK, **[U]**) | – |

- **Logic device:** the pin numbers in the `.ve` are looked up in the device's table (`agrv2k_pins.h` `AGRV2KL48_PIN_n_ID`, `gen_vlog`): for these pins `board_logic.device` must be **`AGRV2KL48`** (the earlier trials used `AGRV2KL100` with the LQFP-100 reference pins; the probe printed on UART0 anyway because UART0 is a fixed-function pad pair, and no other pin was used). Whether the `AGRV2KL48` resource totals differ from the `AGRV2KL100` ones is recorded in FPGA_RESOURCES.md §1a (Phase 7a build).
- **IO state during reset (owner, bench 2026-10-26, evidence docs/bench/, B7):** during RESET and until the FPGA is configured **every AG32 pin is pulled HIGH internally** (datasheet RPU 30-50 kΩ; the active-low LEDs all go off, TX idles high, PIN_21 / PIN_22 read 11 = SNIFF). Without a pull-down PIN_18 (DE) was high for about 1.64 s around a reset (about 1 s hold + about 0.63 s boot / configuration), no TX activity. **A DE pull-down of 1 k … 5 k to GND is MANDATORY** (5 k tested: DE low through the whole reset window, longest DE-high of the capture 1.36 ms = one byte; 10 k is NOT enough: 3.3 V x 10 / (30 + 10) = 0.83 V, above the MAX3485 VIL of 0.8 V). DE safety therefore has two parts: `make prove-de` (FPGA configured) + the external pull-down (reset / boot window). Never put a pull-down on PIN_21 / PIN_22.
- **LED map (owner, LED test 2026-10-26):** the LEDs are **active-low** (pin low = LED on); `PIN_25 .. PIN_28` = LED1 .. LED4 by the owner's "PIN_27 = LED3" [PIN_27 verified, the others follow the same order, **[I]** until the silkscreen is read]. The LED register resets to 0 = pins low = LEDs on for the few ms between the FPGA configuration and the first firmware write. Firmware (Phase 7b): mode LED SNIFF / ADAPTER / LOOPBACK = PIN_25 / PIN_26 / PIN_27, frame LED = PIN_28 (`LED_ACTIVE_HIGH 0` in `main.c`).
- **LEDs (PIN_25..PIN_28) and SW2 (PIN_29):** the LEDs are driven from the FPGA through the write-only LED register of the platform window (`0x60000040`, docs/registers.md). Polarity and order: to be measured with the firmware key `L` (3 s steps, the pin levels are printed; result recorded below). Earlier today's Phase 7a observation (two LEDs blinking with the old RS-485 pins 26 / 27) is explained by this: the LEDs sat on the TXD / DE pins. SW2 is an input with a pull-up and is never driven; in LOOPBACK a debounced press runs the self-test (Phase 7b firmware).
- **KiCad / carrier board notes (hardware to be designed by the owner):** external pull-ups (and a small RC filter, e.g. 10 k + 100 nF) on the mode switch pins PIN_21 / PIN_22 in addition to the internal ones: the FPGA debounces for 20 ms (leaving ADAPTER reacts after 2 clocks without debounce, so a clean edge is useful); DE needs a pull-down (10 k-47 k) and TXD (DI) a pull-up.
- **RS-485 module in use (owner, 2026-10-26): MAX3485 module with pins EN, VCC, RXD, TXD, GND / A, B, GND.** Wiring: +3.3 V -> VCC, GND -> GND, PIN_17 -> module DI (check what the module calls RXD: the driver input), PIN_16 <- module RO (the module's TXD, the receiver output), PIN_18 -> EN. **Power the module from 3.3 V only** (AG32 IO absolute maximum 3.6 V). **DE and /RE are tied to the single EN pin: the receiver is off while transmitting, so there is no echo: the firmware runs with `echo_check` off** (a build flag turns it on for runs with a PIN_17 -> PIN_16 jumper). Remove the module's 120 ohm termination if the node is not at the end of the bus; EN is pulled HIGH by the AG32 during reset: **add 1 k … 5 k EN -> GND (mandatory, see above)**.
- **Second Type-C "USB1"** has 5.1 kΩ CC resistors. **VERIFIED 2026-10-26 (docs/usb1_feasibility.md): USB1 is wired to PIN_32 (DM) / PIN_33 (DP) of the AG32 USB PHY** - the SDK USB CDC example enumerates on it as VID_CAFE&PID_4001 "USB Serial Device (COM19)" with the built-in `usbser`, full speed, no errors in the echo tests. **USB1's VBUS powers the board (owner: DAP-Link unplugged, USB1 only: +5V header 5.1 V).** How the USB1 / POWER / DAP-Link supplies are combined (diode OR or direct) is unknown; USB1 + DAP-Link on the same PC together is fine. The top Type-C is labelled POWER.

## 1. Board definitions in the SDK

| Board id | `f_cpu` | Flash (`maximum_size`) | SRAM | Logic device | Device ID | Source |
|---|---|---|---|---|---|---|
| `agrv2k_103` | 100 MHz | 256 KB | 128 KB | `AGRV2KL100` | `0x40200001` | `B/agrv2k_103.json:6,38-52` [V] |
| `agrv2k_303` | 200 MHz | 256 KB | 128 KB | `AGRV2KL100` | `0x40200001` | `B/agrv2k_303.json` [V] |
| `agrv2k_407` | 240 MHz | **1 MB** | 128 KB | `AGRV2KL100` | `0x40200001` | `B/agrv2k_407.json` [V] |
| `agrv2k_test` | 100 MHz | 256 KB | 128 KB | `AGRV2KL100` | `0x40200001` | `B/agrv2k_test.json` (identical to 103 except `name`) [V] |

- The four `board.asf/.c/.h` are byte-identical; the `board.ve` differ **only** in `SYSCLK` (100 / 200 / 240 / 100) [V] (file diff).
- All four report the **same** `device_id`; the pre-upload check compares `0X<device_id>:<flash KB>KB`, so only flash size (256 KB vs 1 MB) separates 407 from 103/303 at upload time [V] `builder/common.py:283-286`, `etc/agrv2k.cfg:240-257`. How the 103 / 303 / 407 silicon differs (speed grade? package?) is **[U]**. Pick the board id that matches your part number; to find out, read the device ID / flash size with `oo -i` or the SYS `DEVICE_ID` register at `0x03000100` (`S/system.h:68`) [I].
- For a custom board: copy a board dir, set `boards_dir` and `board` in `[setup]`; the board JSON declares frameworks, debug tools, upload protocols and the logic device [V] `README.txt:97-137`.

**Decision (2026-10-24):** the board is labelled **AG32VF103**; we keep board id `agrv2k_103` and SYSCLK 100 MHz. Chip read over SWD: `DEVICE_ID 0x40200001`, 256 KB flash (BUILD_FLOW §8.5). The chip marking is still to be confirmed by the user.

## 2. Clock configuration

| Clock | Value | Source |
|---|---|---|
| HSE crystal | 8 MHz (`HSECLK 8`) | `B/agrv2k_103/board.ve:3` [V] |
| HSI (internal RC) | 10 MHz | `S/system.h:17-20`; `gen_vlog:1855` [V] |
| OSC (internal oscillator) | 8 MHz | `gen_vlog:1863` [V] |
| PLL / SYSCLK | 100 MHz on 103/test (200 on 303, 240 on 407) via PLL from HSE | `board.ve:1`; `board.c:109-137` [V] |
| BUSCLK | not set → same as SYSCLK | `gen_vlog:1581-1585` [V] |
| RTC clock | 32.768 kHz external LSE by default | `B/agrv2k_103/board.c:13-30` [V] |
| USB | 60 MHz PLL output when `USB0` is enabled | `gen_vlog:1018-1021` [V] |
| Ethernet | 25 MHz (MII) / 50 MHz (RMII) PLL output on `MAC0_CLK_OUT` (PIN_40) when MAC is used | `gen_vlog:1022-1025`, `board.ve:51` [V] |

`board_init()` sequence: DMAC enable; optional embedded-logic load (`FCB`); set PLL freq and switch to PLL with `SYS_SwitchPLLClock(board_hse_source())`; `INT_Init`; enable global+external interrupts; configure LEDs/buttons; optional logger UART; `board_init_mac()` [V] `boards/agrv2k_103/board.c:90-169`. If the `.ve` selects `PLL_CLKIN PIN_OSC`, the internal oscillator is used as PLL input and calibrated from option bytes [V] `board.asf:1-5`; `gen_vlog:1879-1886`; `board.c:119-136`.

## 3. Reference-board pin assignment (AGRV2KL100, LQFP-style numbering)

[V] `B/agrv2k_103/board.ve` — unchanged lines in 303/407/test.

| Function | `.ve` token | Package pin | Comment in file |
|---|---|---|---|
| Button 1 | `GPIO6_2` | PIN_23 | `IO_Button1` |
| Button 2 | `GPIO6_4` | PIN_24 | `IO_Button2` (also the pin for `EXT_INT0`, commented out because `INT_Init()` stalls if the pin isn't weakly pulled up) |
| Switch 1 | `GPIO6_5` | PIN_29 | "must be disabled if DAC0 is used" |
| Switch 2 | `GPIO6_6` | PIN_30 | "must be disabled if DAC1 is used" |
| LED1 | `GPIO4_1` | PIN_34 | `board.h:28` selects `GPIO4` bit 4 (= LED4) for `board_led_write` |
| LED2 | `GPIO4_2` | PIN_33 | |
| LED3 | `GPIO4_3` | PIN_32 | |
| LED4 | `GPIO4_4` | PIN_31 | |
| UART0 RXD / TXD (console, UART boot loader) | `UART0_UARTRXD` / `UART0_UARTTXD` | PIN_69 / PIN_68 | |
| UART1 RXD / TXD | `UART1_UARTRXD` / `UART1_UARTTXD` | PIN_66 / PIN_67 | |
| USB D+ / D− | (fixed, only `USB0_ID`) | PIN_71 / PIN_70 | `USB0_ID PIN_78` is the OTG ID pin |
| CAN0 RX / TX | `CAN0_RX0` / `CAN0_TX0` | PIN_38 / PIN_39 | |
| I²C0 SDA / SCL | `I2C0_SDA` / `I2C0_SCL` | PIN_36 / PIN_35 | |
| SPI0 (QSPI) | `SPI0_SCK`, `_CSN`, `_SI_IO0`, `_SO_IO1`, `_WPN_IO2`, `_HOLDN_IO3` | PIN_98, 5, 2, 4, 3, 97 | external SPI0 pins |
| GPTIMER1 CH0 / GPTIMER4 CH0 | | PIN_7 / PIN_15 | |
| Ethernet RMII | `MAC0_RXD0/1`, `TXD0/1`, `TX_EN`, `CRS`, `RX_ER` | PIN_64, 63, 58, 57, 54, 43, 41 | |
| Ethernet MDC/MDIO, clock out, PHY reset, PHY INTB | | PIN_45, 44, 40, 53 (`GPIO5_5`), 62 | optional MII pins listed commented out |
| Fixed by the boot ROM (not in `.ve`) | NRST **PIN_14**, BOOT0 **PIN_94**, BOOT1 recommended weak pull-down | | `EX/uart_master/readme.md:5-9` [V] |

A DFU/USB example calls its reference hardware "AG32 demo board" and drives its LED/button as `GPIO4_0 PIN_33`, `GPIO4_1 PIN_34`, `GPIO6_2 PIN_23` (`EX/dfu/dfu_usb.ve:5-11`), which does not match `board.ve` (LED on `GPIO4_1…4`) — one of them is not the same board revision [V conflict].

On-board items **stated** by the SDK: 4 LEDs, 2 buttons + 2 switches, USB device/OTG connector (PIN_70/71/78), 2 UARTs, CAN, I²C, Ethernet PHY with RMII (PHY address 3, with a paged register set incl. RMSR/IWL: `board.c:50-87`; PHY part number [U]), 8 MHz crystal, 32.768 kHz RTC crystal. Debug header: **[U]** (the SDK documents the probes but not the connector pinout).

## 4. Which package pins can go to the FPGA logic?

Rule [V] `gen_vlog:34-119,699-735`: any pin in the device's *user assignable* set can be bound to a name in the `.ve` (a function pin, a GPIO bit, or a direct pin of your IP). Dedicated/NC/power pins are not in the set.

**AGRV2KL100 assignable pins (94 + 3 pseudo-pins):**
`PIN_1–5, 7, 15–18, 23–26, 29–48, 51–73, 76–93, 95–98` plus pseudo-pins `PIN_HSE`, `PIN_HSI`, `PIN_OSC`, `CLKLOCAL_RTC`.

**Not assignable (power, ground, crystal, NRST, BOOT0, debug, NC):** `PIN_6, 8–14, 19–22, 27, 28, 49, 50, 74, 75, 94, 99, 100`. Known members: NRST = PIN_14, BOOT0 = PIN_94 (`uart_master/readme.md:7-8`). The role of the others is **[U]** (no package drawing in the SDK).

Restrictions:
- When `USB0` is enabled, **PIN_70 and PIN_71 must stay free** (DM/DP) — generator error otherwise (`gen_vlog:1188-1190`).
- GPIO bits are shared with peripheral functions (e.g. `GPIO6_2` = `UART1_NUARTCTS`): a function and a GPIO on the same bit cannot both be used (`gen_vlog:415-563`). The `.ve` generator warns when the same function/GPIO is assigned to two pins (`:761-763`).
- The HRAM_* pins exist only on the `…H` packages (`AGRV2KL100H`, `AGRV2KL64H`).
- Other packages: `AGRV2KL64`, `AGRV2KL48`, `AGRV2KQ32` have different pin lists and different UART0/NRST/BOOT0 pins (L64: UART0 TX/RX PIN_42/43, NRST PIN_7, BOOT0 PIN_60; L48: 30/31, 7, 44; Q32: 20/21, 4, 30) [V] `EX/uart_master/readme.md:5-9`.
- Which package is on the RTUtap board: **[U]**.

## 5. Mapping RTUtap's RS-485 RX / TX / DE to pins

Any assignable pin can carry them. Two routes:

1. **Through the FPGA logic (`rtutap_core`)** — in the `.ve` give each a free name with a direction (placeholders `PIN_nn`):
   ```text
   rs485_rxd PIN_nn:INPUT
   rs485_txd PIN_nn:OUTPUT
   rs485_de  PIN_nn:OUTPUT
   ```
   The IP module then has ports `rs485_rxd`, `rs485_txd`, `rs485_de` [V] `EX/multi_uart/test_uart.ve:11-31`, `gen_vlog:718-719`. Optional: weak pull-up on RX in the `.asf`: `set_instance_assignment -name WEAK_PULLUP -to rs485_rxd true` [V] `EX/multi_uart/logic/test_uart.asf:15`. Registered IO timing: `@ FAST_INREG:ON:PIN_nn`, `@ FAST_OUTREG:ON:PIN_nn` [V] `RELEASE.txt:24-31`.
2. **Through a hard UART** (CPU or DMA handles bytes): `UARTn_UARTRXD`, `UARTn_UARTTXD` and, for DE, `UARTn_NUARTRTS` driven manually or a free GPIO (table in [PERIPHERALS.md](PERIPHERALS.md) §2.1).

The actual pins connected to the RS-485 transceiver on your PCB: **[U]** → fill from the schematic.
