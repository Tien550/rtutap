# AG32 peripherals — USB CDC, UART, GPIO, interrupts, DMA, clocks

Paths relative to `<path-to-AgRV_pio-sdk>`. `S` = `packages/framework-agrv_sdk/src`, `T` = `packages/framework-agrv_tinyusb`, `EX` = `platforms/AgRV/examples`. **[V]** read in source, **[I]** inferred, **[U]** unknown. Signatures were copied from the headers; none was compiled.

## 1. USB device CDC (virtual COM port)

### 1.1 What is available

- The USB controller (`USB0`, AHB `0x41001000`, IRQ 35) is driven by **TinyUSB** through an AGM port; there is no separate vendor CDC API [V] `S/AltaRiscv.h:215-218`; `T/hw/mcu/agm/agrv2k.c:7-30`, `agrv2k_dcd.c:4-60`, `agrv2k_hcd.c`. Build flag `CFG_TUSB_MCU=OPT_MCU_AGRV2K` is set by the builder [V] `platforms/AgRV/builder/frameworks/agrv_sdk.py:424`. Enable with `framework = agrv_sdk, agrv_tinyusb` [V] `EX/usb/cdc_msc/platformio.ini:40`.
- The `.ve` must declare the mode: `USB0 device` (or `host` / `otg`). That also forces PLL output 1 = 60 MHz and reserves the D+/D− pins **PIN_71 (DP) and PIN_70 (DM)** on AGRV2KL100 [V] `EX/usb/cdc_msc/tinyusb.ve:8`; `P/etc/gen_vlog:656-657,1018-1021,1188-1190`.
- Speed: full-speed. The shipped USB network example states the rate is "limited by USB FS" (about 700 KB/s) [V] `EX/usb/tinyusb_lwip/readme.md:3`. The controller is EHCI-style (queue heads / transfer descriptors) [V] `S/usb.c:35-48`.
- A 60 MHz clock from the PLL is needed for the PHY (`usb0_xcvr_clk`); an alternative clock source can be given with `USB0_CLK` [V] `gen_vlog:1170-1177,1573-1577`.
- Internal pull-up/down are disabled for USB through `board.asf` (`set_config -loc 0 1 3 CFG_PULLUP_ENB 1'b0`) [V] `platforms/AgRV/boards/agrv2k_103/board.asf:6-10`.

### 1.2 Best starting example → `EX/usb/cdc_msc`

Echo CDC + a RAM-disk MSC. For a CDC-only build set `CFG_TUD_MSC 0` and drop `msc_disk.c`. A CDC-only DFU variant exists in `EX/dfu/src/tusb_cdc` [V].

Init and main loop [V] `EX/usb/cdc_msc/src/main.c:50-70`:
```c
board_init();                                         // SDK board.c: clocks, DMA, interrupts, LEDs (board.c:90-169)
tusb_rhport_init_t dev_init = { .role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO };
tusb_init(BOARD_TUD_RHPORT, &dev_init);               // BOARD_TUD_RHPORT = 0   (tusb_config.h:38-40)
if (board_init_after_tusb) board_init_after_tusb();
while (1) { tud_task(); cdc_task(); }                 // tud_task() = tud_task_ext(UINT32_MAX,false)  (usbd.h:64-69)
```
The USB interrupt handler `USB0_isr()` is provided by the port (weak table entry overridden by `T/hw/mcu/agm/agrv2k.c:7`), so the application only calls `tud_task()` [V]. An RTOS is optional (`CFG_TUSB_OS = OPT_OS_NONE` default, `tusb_config.h:56-58`).

### 1.3 CDC API (TinyUSB, single instance wrappers) [V] `T/src/class/cdc/cdc_device.h`

| Function | Line | Purpose |
|---|---|---|
| `bool tud_cdc_ready(void)` | 123 | "Check if interface is ready" (header comment, line 64) |
| `bool tud_cdc_connected(void)` | 127 | "Check if terminal is connected to this port" (line 67); the example comment ties it to the DTR bit (`main.c:104-105`) |
| `uint8_t tud_cdc_get_line_state(void)` | 131 | DTR/RTS bits |
| `void tud_cdc_get_line_coding(cdc_line_coding_t *coding)` | 135 | host-requested baud, parity, stop, data bits |
| `void tud_cdc_set_wanted_char(char wanted)` | 139 | trigger `tud_cdc_rx_wanted_cb` on this char |
| `uint32_t tud_cdc_available(void)` | 143 | bytes in RX FIFO |
| `int32_t tud_cdc_read_char(void)` | 147 | one byte or −1 |
| `uint32_t tud_cdc_read(void *buffer, uint32_t bufsize)` | 151 | copy out of RX FIFO |
| `void tud_cdc_read_flush(void)` | 155 | drop RX FIFO |
| `bool tud_cdc_peek(uint8_t *ui8)` | 159 | look at next byte |
| `uint32_t tud_cdc_write_char(char ch)` | 163 | queue one byte |
| `uint32_t tud_cdc_write(void const *buffer, uint32_t bufsize)` | 167 | queue bytes into TX FIFO, returns count accepted |
| `uint32_t tud_cdc_write_str(char const *str)` | 171 | queue string |
| `uint32_t tud_cdc_write_flush(void)` | 175 | start the IN transfer now |
| `uint32_t tud_cdc_write_available(void)` | 179 | free TX FIFO space |
| `bool tud_cdc_write_clear(void)` | 183 | discard TX FIFO |
| `bool tud_cdc_configure_fifo(tud_cdc_configure_fifo_t const *cfg)` | 58 | keep the RX and/or TX FIFO across bus reset / disconnect (`rx_persistent`, `tx_persistent` bits, lines 52-55) |
| `uint32_t tud_cdc_n_*(uint8_t itf, …)` | 65-117 | same set for CDC instance `itf` |

Weak callbacks you may define [V] `cdc_device.h:192-210`: `tud_cdc_rx_cb(uint8_t itf)`, `tud_cdc_rx_wanted_cb(uint8_t itf, char wanted_char)`, `tud_cdc_tx_complete_cb(uint8_t itf)`, `tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts)`, `tud_cdc_line_coding_cb(uint8_t itf, cdc_line_coding_t const *p_line_coding)`, `tud_cdc_send_break_cb(uint8_t itf, uint16_t duration_ms)`.
Device-state callbacks (used by the example): `tud_mount_cb`, `tud_umount_cb`, `tud_suspend_cb(bool)`, `tud_resume_cb` [V] `EX/usb/cdc_msc/src/main.c:77-97`; state queries `tud_connected/mounted/suspended/ready` [V] `T/src/device/usbd.h:87-98`.

### 1.4 Buffers and configuration [V] `EX/usb/cdc_msc/src/tusb_config.h`

| Setting | Value | Line |
|---|---|---|
| `CFG_TUD_CDC` (number of CDC interfaces) | 1 | 94 |
| `CFG_TUD_ENDPOINT0_SIZE` | 64 | 89-91 |
| `CFG_TUD_CDC_RX_BUFSIZE` / `TX_BUFSIZE` | 64 B (FS), 512 B if `TUD_OPT_HIGH_SPEED` | 101-102 |
| `CFG_TUD_CDC_EP_BUFSIZE` | 64 B (FS) | 105 |
| `CFG_TUD_MSC_EP_BUFSIZE` | 512 | 108 |
| `CFG_TUSB_MEM_ALIGN` | 4-byte | 81-83 |
| USB data structures | `usb_data` aligned to 4096 in `.noinit` | `T/hw/mcu/agm/agrv2k.c:5` |

Descriptors: `EX/usb/cdc_msc/src/usb_descriptors.c` (VID `0xCafe`, PID built from class bitmap, manufacturer string "TinyUSB", serial string from `board_usb_get_serial()` — implementation not read) [V] lines 36-39, 62, 230, 252. **For production replace VID/PID/strings.** To support several CDC ports raise `CFG_TUD_CDC` and extend the descriptor (the Alta DFU example shows a one-CDC variant).

### 1.5 CDC ↔ RS-485 bridge pattern [I]
Echo loop → replace with: `n = tud_cdc_read(buf, sizeof buf)` → write to logic FIFO via the AHB window; opposite direction: poll or interrupt (`local_int`) → `tud_cdc_write` + `tud_cdc_write_flush`. `tud_cdc_line_coding_cb` provides the host-set baud/parity for a transparent bridge.

## 2. UART (hard peripherals, 5 instances)

### 2.1 Hardware [V]

- UART0–UART4 at `0x40025000 + 0x1000·n`, IRQ 24–28; register block is PL011-like with 16-entry FIFO option, fractional baud divider, RTS/CTS, DMA, loop-back [V] `S/AltaRiscv.h:158-191`; `S/uart.h:10-27`.
- Registers `DR, RSR_ECR, FR, IBRD, FBRD, LCR_H, CR, IFLS, IMSC, RIS, MIS, ICR, DMACR` [V] `uart.h:10-27`.
- Baud = `pclk / 16 / (IBRD + FBRD/64)`: `ibrd = pclk/baud/16`, `fbrd = (rem·4 + baud/2)/baud` [V] `S/uart.c:12-17,50-57`. Presets up to 2 Mbaud (`UART_BAUDRATE_2000000`) [V] `uart.h:93-109`. `pclk` = `SYS_GetPclkFreq()` [V] `uart.c:12`.
- **No hardware RS-485 / driver-enable automation** is visible in the register map [V, absence in `uart.h:10-27`]. Direction control must be done by software on a GPIO or by `CR.RTS` as a plain output [I]. `UART_CR_RTS` is a manual bit; `UART_CR_RTS_EN` is hardware flow control (RTS follows RX FIFO level) [V] `uart.h:65-66,191-194`, so the latter must stay **off** if RTS is used as DE.
- Function pins and the GPIO bit each one shares [V] `P/etc/gen_vlog:510-554`:

| UART | RXD | TXD | CTS | RTS |
|---|---|---|---|---|
| 0 | GPIO6_1 | GPIO7_6 | GPIO6_0 | GPIO7_5 |
| 1 | GPIO6_3 | GPIO8_0 | GPIO6_2 | GPIO7_7 |
| 2 | GPIO6_5 | GPIO8_2 | GPIO6_4 | GPIO8_1 |
| 3 | GPIO6_7 | GPIO8_4 | GPIO6_6 | GPIO8_3 |
| 4 | GPIO7_1 | GPIO8_6 | GPIO7_0 | GPIO8_5 |

  (A GPIO bit and its alternate function are the same physical routing: using `GPIO6_2` as a button prevents `UART1_NUARTCTS` on it.) In the `.ve`: `UART1_UARTRXD PIN_66`, `UART1_UARTTXD PIN_67` on the reference board [V] `P/boards/agrv2k_103/board.ve:23-26`.

### 2.2 Driver API [V]

| Function | Where |
|---|---|
| `void UART_Init(UART_TypeDef *uart, UART_BaudRateTypeDef baudrate, UART_LCR_DataBitsTypeDef databits, UART_LCR_StopBitsTypeDef stopbits, UART_LCR_ParityTypeDef parity, UART_LCR_FifoTypeDef fifo)` | `uart.h:216-221`, `uart.c:5-22` (enables TX+RX+UART, clears ints, no DMA) |
| `void UART_InitBaud(UART_TypeDef *, uint32_t ibrd, uint32_t fbrd, …)` | `uart.h:223-229`, `uart.c:24-40` |
| `void UART_DeInit(UART_TypeDef *)` | `uart.h:231` |
| `void UART_SetBaudRateFreq(UART_TypeDef *, UART_BaudRateTypeDef, uint32_t freq)` — for UART-compatible IPs in logic clocked from `BOARD_BUS_FREQUENCY` | `uart.h:232`, `uart.c:50-57` |
| `void UART_SetBaudRate(UART_TypeDef *, UART_BaudRateTypeDef)` — writes only IBRD/FBRD; **the new divisor takes effect only after a write to `LCR_H`** (PL011 behaviour, [V] on the board 2026-10-26: UART0 stayed at 115200 until `LCR_H` was rewritten) | `uart.h:233` |
| `ReturnCodeTypedef UART_SendCh / UART_Send(uart, const unsigned char *p, unsigned num) / UART_SendStr` (blocking) | `uart.h:235-237` |
| `unsigned UART_ReceiveCh(uart, unsigned char *ch, unsigned timeout_ms)`, `UART_Receive(uart, p, num, timeout_ms)` | `uart.h:238-239` |
| inline: `UART_SetParity/StopBits/FifoLevel/DataBits`, `UART_Enable/Disable`, `UART_EnableLoopBack`, `UART_SetRTS/ClearRTS`, `UART_EnableRTS/EnableCTS`, `UART_IsTxBusy`, `UART_IsRxFifoEmpty/Full`, `UART_IsTxFifoEmpty/Full`, `UART_SetTxIntFifoLevel/SetRxIntFifoLevel(UART_INT_FIFO_1_8TH…7_8TH)`, `UART_EnableInt/DisableInt/ClearInt`, `UART_IsRawIntActive/IsMaskedIntActive`, `UART_SetDmaMode(UART_DMA_NONE/RX/TX/RX_TX)`, `UART_EnableDmaOnError`, `UART_IsFramingError/ParityError/BreakError/OverrunError`, `UART_ClearErrors`, `UART_SendBreak/ClearBreak` | `uart.h:157-214` |
| interrupt flags: `UART_INT_RX (1<<4)`, `_TX (1<<5)`, `_RT (1<<6)` rx timeout, `_FE/_PE/_BE/_OE`, `_ALL 0x7ff` | `uart.h:75-84` |
| `extern UART_TypeDef *MSG_UART` — console UART used by `printf` | `uart.h:241` |

Enable clock + pins in one call: `PERIPHERAL_ENABLE(UART, 1)` → `SYS_EnableAPBClock(APB_MASK_UART1)` + `GPIO_AF_ENABLE(UART1_UARTRXD/TXD)`; `PERIPHERAL_ENABLE_ALL(UART, 1)` also enables CTS/RTS [V] `S/peripherals.h:67-79,155,159`.

Minimal 8E1 / 115200 on UART1 [derived, not compiled]:
```c
PERIPHERAL_ENABLE(UART, 1);
UART_Init(UART1, UART_BAUDRATE_115200, UART_LCR_DATABITS_8, UART_LCR_STOPBITS_1, UART_LCR_PARITY_EVEN, UART_LCR_FIFO_16);
UART_SendStr(UART1, "hello\n");
```
Console: define `LOGGER_UART` (via `logger_if = UART0` in `platformio.ini`); `board_init()` then enables UART RX/TX pins, `UART_Init(…, BAUD_RATE, 8N1, FIFO16)` and `printf` goes to `MSG_UART` [V] `boards/agrv2k_103/board.c:158-165`; `README.txt:230-233`.

### 2.3 UART DMA [V] `EX/example/src/example_uart.c:33-58`
`SYS_EnableAHBClock(AHB_MASK_DMAC0); DMAC_Init(); UART_SetDmaMode(uart, UART_DMA_RX_TX); DMAC_Config(ch, src, dst, …, flowctrl, src_req, dst_req)` with `UARTx_TX_DMA_REQ(i)`, `UARTx_RX_DMA_REQ(i)` (`AltaRiscv.h:161-191,273-274`). UART0 TX/RX = DMA request 13/14, UART1 15/0, UART2 1/2, UART3 3/4, UART4 5/6.

## 3. GPIO [V]

- 10 banks `GPIO0…GPIO9`, 8 bits each, base `0x40014000 + 0x1000·n`, IRQ 7–16 [V] `S/AltaRiscv.h:38-86,247-250`.
- Register layout: `GpioDATA[256]` (the address bits are the bit mask), `GpioDIR`, `GpioIS/IBE/IEV/IE/RIS/MIS/IC`, `GpioAFSEL` (bit=1 → peripheral function) [V] `S/gpio.h:11-23`.
- API: `GPIO_SetOutput/SetInput(gpio, bits)`, `GPIO_SetHigh/SetLow/SetValue/GetValue/Toggle`, `GPIO_SetHardwareMode/SetSoftwareMode`, `GPIO_EnableInt/DisableInt/ClearInt`, `GPIO_IsRawIntActive/IsMaskedIntActive`, `GPIO_GetRawIntStatus/GetMaskedIntStatus`, `void GPIO_IntConfig(GPIO_TypeDef *, uint8_t bits, GPIO_IntModeTypeDef)` with modes LOWLEVEL/HIGHLEVEL/FALLEDGE/RISEEDGE/BOTHEDGE; macros `GPIO_AF_ENABLE(pin)`, `GPIO_AF_DISABLE(pin)`, `GPIO_AF_PIN(per,id,pin)` [V] `gpio.h:44-86`.
- Clock: `SYS_EnableAPBClock(APB_MASK_GPIOn)` or `PERIPHERAL_ENABLE(GPIO, n)` [V] `peripherals.h:40-42`.
- Pin mapping: a GPIO bit appears on a package pin only if the `.ve` has `GPIOx_y PIN_n` (or, for the FPGA, a wire via `GPIOx_y name:INPUT/OUTPUT`) [V] `gen_vlog:704-707,1786-1825`. Package pin ids used by the SDK are in `S/agrv2k_pins.h` (`AGRV2KL100_PIN_<n>_ID`) [V].

## 4. Interrupts [V]

| Item | Value | Source |
|---|---|---|
| Core | RISC-V machine mode, PLIC (`0x0C000000`, priorities 1–15, 44 sources) + CLINT (`0x02000000`; `mtime`, `mtimecmp`, `msip`) | `S/interrupt.h:32-92`; `AltaRiscv.h:318-321` |
| PLIC IRQs | FLASH 1, RTC 2, FCB 3, WDOG 4, SPI0/1 5/6, GPIO0–9 7–16, TIMER0/1 17/18, GPTIMER0–4 19–23, UART0–4 24–28, CAN 29, I2C0/1 30/31, DMAC INTR/INTTC/INTERR 32/33/34, USB 35, MAC 36, EXT_INT0–7 37–44 | `AltaRiscv.h:4-5,13-227,308-316` |
| CLINT local | `LOCAL_INT0…3` = bits 16–19 of `mie` | `AltaRiscv.h:324-329` |
| ISR naming | weak default handlers named `<PERIPH>_isr` (e.g. `UART1_isr`, `GPIO3_isr`, `USB0_isr`, `LOCAL_INT0_isr`, `EXT_INT0_isr`); define the function with that exact name | `AltaRiscv.h:333-383`; `interrupt.c:46-47` |
| Enable | `INT_EnableIRQ(irq, priority)`, `INT_DisableIRQ(irq)`, `INT_EnableIntLocal(irq)`, `INT_EnableIntGlobal/External/Timer`, `INT_SetIRQThreshold` | `interrupt.h:12-56`, `interrupt.c:4-13` |
| Timer tick | `clint_isr[IRQ_M_TIMER] = fn; INT_SetMtimeCmp(…); INT_EnableIntTimer()` | `EX/ahb_slave/src/main.c:4-17` |
| Dispatcher | `handle_trap_nonest` (default) or `handle_trap_nested` (`-DAGRV_NESTED_INTERRUPT`) | `interrupt.c:56-145` |

## 5. DMA controller [V]
- DMAC0 at `0x41000000`, AHB clock `AHB_MASK_DMAC0`, IRQ 32/33/34; `DMAC_Init()`, `DMAC_Config(channel, src, dst, srcIncr, dstIncr, srcWidth, dstWidth, srcBurst, dstBurst, size, flowCtrl, srcReq, dstReq)`, `DMAC_ConfigLLI`, `DMAC_ConfigCircular`, `DMAC_AutoTransfer`, `DMAC_WaitedTransfer`, `DMAC_WaitChannel`, `DMAC_HaltChannel`, `DMAC_GetTransferSize` [V] `S/dmac.h:175-252`. Request ids: flash 0, EXT_DMA0–3 = 1–4, FCB 5, SPI0 6/7, SPI1 8/9, GPTIMER/UART per `AltaRiscv.h:6-191`.
- Channels `DMAC_CHANNEL0…7` appear in the examples; total count [U].

## 6. System clocks and timing helpers [V]
- `SYS_GetSysClkFreq()`, `SYS_GetPclkFreq()`, `SYS_SetSclkDivider()`, `SYS_SetPclkDivider()`, `SYS_SwitchHSIClock/HSEClock/PLLClock()`; defaults HSI 10 MHz, HSE 8 MHz, PLL 100 MHz, RTC 32768 Hz [V] `S/system.h:17-37,165-199`.
- `UTIL_GetMcycle()`, `UTIL_McycleToUs()`, `UTIL_GetTick()` (ms), `UTIL_IdleUs/IdleMs()` [V] `S/util.h:91-104`; `board_millis()` wraps `UTIL_GetTick` [V] `board.c:193-196`.
- Boot-mode register `SYS->BOOT_MODE` (BOOT0/BOOT1 pins): FLASH 0, LOADER 1, SRAM 3 [V] `system.h:42,126-131,163`.
- Reset flags, watchdog, IWDG, RTC, CRC, FCB (logic config bus), flash controller: headers `S/{watchdog,iwdg,rtc,crc,fcb,flash}.h` — not read in detail.

## 7. Other peripherals present (for completeness)
SPI×2 (quad, phases API in `spi.h`), I²C×2, CAN×1, GPTIMER×5, TIMER×2, Ethernet MAC (MII/RMII with PHY helper `board_init_phy`), ADC/DAC/CMP via the `analog_ip` logic IP [V] `S/AltaRiscv.h`; `analog/readme.md`.
