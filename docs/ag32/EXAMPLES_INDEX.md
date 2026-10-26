# AG32 SDK examples — index

Root: `<path-to-AgRV_pio-sdk>\platforms\AgRV\examples\`. Relevance is for **RTUtap** (RS-485 Modbus-RTU tap: FPGA core + register block + interrupt, USB CDC to PC). "Read" = how deeply I read it during recon (full / partial / listing only). Facts marked **[V]** are from the cited file; descriptions of unread files are **[I]** from file names.

## A. FPGA ↔ CPU (most relevant)

| Path | What it demonstrates | Relevance | Read | Notes |
|---|---|---|---|---|
| `ahb_slave/` | AHB slave window (`mem_ahb_*`) bridged to APB and a 4 KB dual-port M9K RAM; AHB master (`slave_ahb_*`) copying CPU memory via a GPIO trigger/finish handshake; DMA mem-to-mem into the window; `SYSCLK 240`, `BUSCLK 120`; ModelSim testbench in `modelsim/` | **high** | full | Best template for the register bridge (`ahb2apb.v`, `apb2ram.v`). `top.ve`, `top.sdc` (multicycle sys↔bus), `top.pre.asf`. C: `src/main.c`. Board `agrv2k_407` |
| `multi_uart/` | 10 hardware-style UARTs implemented in logic (2 groups × 5), each with FIFO, flags, error regs; interrupts via `local_int[3:0]`, `EXT_INT0..3` (active low) and shared GPIO3 bits; 4 external DMA requests; ≈ 1.8K LUTs; SYSCLK 200 / BUSCLK 100 | **high** | full | The closest analogue of RTUtap's core: `logic/multi_uart_ip.v`, `multi_uart/{uart_rx,uart_tx,uart_regs,baud_gen,sync_fifo}.v`, `apb_mux.v`, C driver reuses the SDK `UART_TypeDef` (`src/main.c`). WEAK_PULLUP on RX in `logic/test_uart.asf` |
| `custom_ip/ip` + `custom_ip/top` | Two-project flow: build a *portable* IP (`logic_ip = true`, `preip` target, Supra/Quartus) then reuse it in a top project (`ips_dir`) | **high** | partial | `ip/logic/{custom_ip,ahb2ram,ram2ahb}.v`; `ip/ip.ve` vs `top/top.ve`; `top/src/main.c` is the same test as `ahb_slave` |
| `analog/` | ADC×3 / DAC×2 / CMP IP at `0x60000000 + n·0x1000`, ModelSim testbench incl. DMA, own board dir (`boards/my_board*`) | medium | readme + header | Shows a custom board definition and a multi-peripheral register map (`src/analog_ip.h`). 230–1200 LE |
| `spi/slave_spi/` | Two SPI slaves in logic: one DMA/AHB-slave, one logic-as-AHB-master with auto-increment target address; RX/TX FIFOs (`dcfifo`); testbench with internal SPI masters | medium | readme | Pattern for byte-stream peripherals with DMA + AHB master (`slave_spi_dma.v`, `slave_spi_ahb.v`) |
| `spi/full_duplex_spi/` | Full-duplex SPI by shift-register in logic, DMA request per word | low-medium | readme | `logic/full_duplex_spi*.v` |
| `spi/fast_spi/` | 100 MHz SCK with 2-stage read pipeline; "internal SPI ~40 MHz direct to pins" | low | readme | IO-timing lesson |
| `spi/i2s_slave/` | I²S slave, interrupts on `EXT_INT0/1` (active low) | low | readme + `board.ve` | `board.ve:8-9` |
| `spi/psram/` | QSPI PSRAM via AHB at `MMIO_BASE`, SYSCLK ≤ 200 MHz, BUSCLK/2..4 for SCK | low | readme | `ahb2qspi.v` |
| `HyperRAM/hram_test`, `HyperRAM/rgb` | HyperBUS RAM, DMA 200 MB/s, RGB LCD + LVGL; **extra PLL clocks** (`PLLCLK3/4`, `PLL_CLKOUT3/4`) delivered to the IP; heavy SDC | low (but the only use of extra PLL outputs) | readme + `hram.ve` | 3,434 files (assets). `rgb/logic/` still holds an earlier Quartus 13.1 run (see [SDK_OVERVIEW.md](SDK_OVERVIEW.md) §2.1) |
| `bl_master/ips/full_duplex_spi/`, `dfu/dfu_ips/*` | Pre-compiled IP netlists (`.vx`) used by the loaders | low | listing | Example of shipping IP as `.vx` |

## B. USB, boot, upload

| Path | What it demonstrates | Relevance | Read | Notes |
|---|---|---|---|---|
| `usb/cdc_msc/` | TinyUSB device: **CDC echo + MSC RAM-disk**, `USB0 device` in `tinyusb.ve`, `framework = agrv_sdk, agrv_tinyusb`, FS buffers 64 B | **high — start here for USB CDC** | full | API list in [PERIPHERALS.md](PERIPHERALS.md) §1. Drop `CFG_TUD_MSC`/`msc_disk.c` for CDC-only. VID `0xCafe` placeholder |
| `usb/otg_host_hid_device_cdc/` | OTG: host HID + device CDC; ID pin `PIN_78` | low | listing | `tinyusb.asf` |
| `usb/host_cdc_msc_hid/` | USB host CDC/MSC/HID | low | listing | |
| `usb/tinyusb_lwip/` | USB network adaptor (TinyUSB + lwIP); ≈ 700 KB/s FS | low | readme | |
| `dfu/` | Boot loaders: UART (ROM-like, `dfu_uart.bin`), USB CDC (`dfu_usb.bin`, `src/tusb_cdc/*`), SPI-slave, I²C-slave; jump-to-app logic via `mscratch` or button; embeds a minimal FPGA config | medium (field update) | partial | `src/boot.c` has the protocol (UART baud measure, `0x7F`, 8E1). `configs` shows build envs `rom` and `usb` |
| `bl_master/`, `uart_master/` | Program an AG32 *from another MCU* through its UART/SPI boot loader (API `bl_init`, `bl_update_logic`, `bl_update_program`, `bl_lock`, …) | low-medium | readme | Documents the UART boot ROM wiring: BOOT0=1, BOOT1=0, NRST, UART0 pins — `readme.md:3,17-24` |

## C. CPU / HAL / RTOS

| Path | What it demonstrates | Relevance | Read | Notes |
|---|---|---|---|---|
| `example/` | One C file per peripheral: `example_uart.c` (UART + DMA, circular DMA), `_dma`, `_gpio`, `_gptimer`, `_timer`, `_rtc`, `_system` (stop mode, EXT_INT0 wake), `_flash`, `_fcb`, `_crc`, `_i2c`, `_spi`, `_can`, `_analog`, `_watchdog` | **high** for HAL usage | `uart`, `dma` full; rest listing | `example_board.ve/.asf/.pre.asf/.post.asf`, `platformio.ini` is the annotated reference of all options |
| `dsp/` | NMSIS DSP (`framework = agrv_nmsis`): sinf 500 K times 101 ms vs 428 ms | low | notes | `notes.md` |
| `freeRTOS/`, `rtthread/`, `uCOS/`, `embOS/`, `lwip/` | RTOS and TCP/IP ports | low (future option) | listing | Frameworks `agrv_freertos`, `agrv_rtthread`, `agrv_ucos`, `agrv_embos`, `agrv_lwip` |

## D. What to copy for RTUtap phases

1. Register bridge + interrupt: `ahb_slave/logic/ahb2apb.v` + `multi_uart/logic/multi_uart_ip.v` (APB mux/regs/interrupt style) + `multi_uart/src/main.c` (ISR pattern).
2. Testbench skeleton: `ahb_slave/modelsim/{tb.v,run.do,wave.do,tb.f}` (ModelSim; the testbench drives the whole AHB bus incl. DMA) [I, not read].
3. USB CDC: `usb/cdc_msc/` minus MSC.
4. Project file: `ahb_slave/platformio.ini` (clean, annotated; sections `[setup]`…`[setup_batch]`).
5. UART boot-loader wiring for field update: `uart_master/readme.md`.
