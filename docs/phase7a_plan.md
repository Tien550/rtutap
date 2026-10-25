# Phase 7a plan — minimal sniff-only firmware on the board

Status: **plan, awaiting approval** (it contains the first flash of the new design). Written 2026-10-25 after Phase 5.
Inputs: SPEC §6 (Phase 7), CLAUDE.md (flash policy, hard rules, process order), docs/registers.md, docs/rtutap_core.md, docs/synth_native.md, docs/ag32/ (BOARD, PERIPHERALS, CPU_FPGA_INTERFACE, BUILD_FLOW), skill `ag32-build-flash`.

Goal: see **real RS-485 framing on real hardware as early as possible**: the FPGA core in SNIFF mode, firmware prints one human-readable line per frame over UART0 (COM17 through the DAP-Link), tested with a plain USB-serial adapter as the traffic source. No transceiver, no host tool, no USB CDC yet.

## 1. Safety scope of this phase

- `CTRL.mode` is **SNIFF only**, in the firmware (no code path writes another mode) and by the hardware: the FPGA wrapper of this phase has **no `rs485_txd` and no `rs485_de` pin**: they are not declared in the `.ve`, so no package pin is driven by the core at all and nothing can drive the bus. (The core still contains them; the wrapper leaves them unconnected, the synthesis removes the dead logic.)
  Later phases add the two pins with the DE pull-down on the PCB (docs/tx_path.md §1.5). The pin map for TX / DE is documented now in `docs/ag32/PINMAP.md` with `[U]` placeholders.
- The only new pin is the input `rs485_rxd` (weak pull-up in the `.asf`, so a floating pin idles high instead of producing random characters).
- The adapter must be **3.3 V logic** (OPEN_QUESTIONS B6). Its RX wire stays unconnected. Common GND. The AG32 pin must not be fed 5 V.
- Hard rules unchanged: no option bytes, no read-protection change, local git only, SDK read-only, `backups/` never committed.

## 2. What is built

| Part | Content | Where |
|---|---|---|
| FPGA platform wrapper | `rtutap_platform_ip.v`: the reference `ahb2apb` bridge → `rtutap_core` register bus (APB setup = `we`/`re`, `pready = ready`, `prdata = rdata`, docs/registers.md), reset synchronizer (`resetn` async → `rst`), `irq[0]` → `local_int[0]`, `irq[1]` → `local_int[1]`, `slave_ahb_hready = 1`; `rs485_rxd` as the only pin. `CLK_HZ = 100 MHz`. | `platform/ag32/rtutap_sniff/logic/` (new PlatformIO project, copy of `ag32_probe`) |
| `.ve` | `SYSCLK 100`, `HSECLK 8`, `UART0` pins (PIN_69 / PIN_68), `rs485_rxd PIN_xx:INPUT` | `rtutap_sniff.ve` |
| Firmware | `main.c` (init, event drain, formatting), `rtutap_regs.h` (the register map as C constants, from docs/registers.md) | `platform/ag32/rtutap_sniff/src/` |
| PC-side tools | `scripts/uart_baud_test.py` (E6), `scripts/modbus_source.py` (frame generator for the adapter), `scripts/check_sniff_log.py` (compares the firmware log with the frames sent) — Python from `%USERPROFILE%\.platformio\penv` (has pyserial) | `scripts/` |
| Docs | `docs/ag32/PINMAP.md` (pins), `docs/hw_test.md` §5 (this phase's checklist + results), results of the baud test | `docs/` |

**Firmware behaviour** (one `main` loop + one interrupt):
1. Read VERSION and CLK_HZ and check them (print a banner: version, `DEVICE_ID`, `SYSCLK`, `CLK_HZ`). Compute `baud_inc = round(16 · baud · 2^32 / CLK_HZ)` (64-bit integer math), write LINE_CFG (default 8E1 as Modbus RTU, compile-time option for 8N2 / 8N1), BAUD_CFG (default 9600), TIMING 0, DE_TIMING (unused), then `CTRL = run | SNIFF | irq_ev_en | irq_flt_en`.
2. `LOCAL_INT0_isr` drains EVENT_LO / EVENT_HI into a **RAM ring** (4096 events = 32 KB, as in the SPEC's buffer plan) until `STATUS.ev_nonempty` is 0; it only moves words (no formatting, no printf).
3. The main loop turns events into text: it assembles SOF / BYTE / EOF into a frame buffer (up to 256 bytes) and prints, **per frame**, one line at the EOF:
   `[12.345678] len=8 CRC=OK  +0.231ms  01 03 00 00 00 01 84 0A`
   `[12.346912] len=5 CRC=BAD ERR=par,gap  01 03 02 00`   — timestamp = SOF time in seconds (µs resolution, 40-bit counter, TS_ROLLOVER events extend it), `+x.xxxms` = gap since the previous frame's EOF, `ERR=` lists parity / framing / gap-violation / too_short / too_long / overflow_in_frame, `CRC=OK|BAD` from `EOF.crc_ok`.
   Plus: `[t] LINE LOW (bus held low > t3.5: check wiring / bias)` and `[t] LINE OK` on the edges of `STATUS.line_low_long`; `[t] OVERFLOW lost=N` for each OVERFLOW event and `[t] FIFO DROPS=N (DROP_COUNT)` when the sticky flag is seen (then W1C + clear); `[t] RING FULL, dropped N events` if the CPU ring overflows.
   Long frames print their bytes in lines of 32. Printing uses `printf` over UART0 (baud = `monitor_speed`, default 115200).
4. Every 10 s (and on request) a status line: frames, bad CRCs, events, drops, ring high-water mark.

No protocol logic in firmware (SPEC §1): the firmware formats, the FPGA decides frames, flags and times.

## 3. Test setup (no transceiver)

```text
 PC ─USB─► USB-serial adapter (3.3 V) ── TX ─────► AG32 rs485_rxd pin (PIN_xx)          PC ─USB─► DAP-Link ─► SWD (flash) + COM17 ◄─ UART0 (log)
                                       └─ GND ────► AG32 GND (common)                    adapter RX: not connected
```
- The adapter's COM port (name to be told) is opened by `modbus_source.py` / QModMaster / pymodbus at **9600 baud, 8E1** (Modbus default; the same script can do 8N2 / 8N1). A master-only source: the AG32 sees the *requests* (there is no slave; for responses the script also emits raw "response" frames on the same wire, which is what a tap sees from a real slave).
- `modbus_source.py` sends a **deterministic list of frames** with known gaps: valid FC03 / FC06 / FC16 requests (CRC good), one with a flipped CRC bit, one with a parity error (adapter set to the wrong parity for one character is not possible in hardware, so it uses mark/space parity trick: send that frame with a flipped bit using `serial.PARITY_MARK/SPACE` when the adapter supports it, else the case is covered in simulation only and noted), a 3-byte frame (too short), a gap between t1.5 and t3.5 inside a frame (usable at 9600 baud with a software-timed inter-byte pause of ~ 2.5 ms — Windows timing jitter makes this approximate: the check only requires the flag), a 200-byte frame. It writes `source.log` with the bytes and the host time of each frame.
- `QModMaster` / `pymodbus` (poll interval 200 ms, FC03) is the "real master" case: the byte-for-byte check is done on what it sends, the timing check against its poll interval.
- `check_sniff_log.py` reads `source.log` and the log captured from COM17 (host time stamps added by the capture script), and compares frame by frame: bytes, CRC verdict (computed independently), error flags, and **inter-frame times** (firmware `+gap` vs the source's intended gap; poll interval ± Windows jitter for QModMaster).

## 4. UART0 / DAP-Link baud-rate measurement (answers E6)

The DAP-Link's virtual COM port limits how fast the event log can be carried. Measured with a test build of the same project (`-DBAUDTEST`):
- Boot at 115200. The PC sends the line `BAUD <n>`; the firmware answers `OK <n>` at the old rate, switches UART0 (`UART_Init` with the new divider) and **reverts to 115200 by itself after 3 s without a valid `PING`** (so a rate that does not work never locks the log channel).
- At the new rate the PC sends `PING`; the firmware streams 64 KB of a known sequence (LFSR bytes in lines with a sequence number and checksum); the PC counts framing errors, lost / corrupt lines and the achieved throughput. Rates tried: 115200, 230400, 460800, 921600, 1 M, 1.5 M, 2 M, 3 M (and the closest divider error is printed: `ibrd = pclk / baud / 16`, 6-bit fraction; pclk = SYSCLK / (PBUS_DIVIDER + 1), the real `PBUS_DIVIDER` is read and printed).
- Result = the highest rate with **zero errors in three consecutive 64 KB runs**, in `docs/hw_test.md` and `docs/ag32/OPEN_QUESTIONS.md` (E6 closed). Also recorded: whether UART0 **RX** works through the DAP-Link (the command channel needs it; fallback if not: one test build per baud rate, selected by the compile-time macro).
- The firmware's normal log rate afterwards = that rate if > 115200 (a `monitor_speed` setting), otherwise 115200 with the numbers in §6 as the limit for a 9600-baud bus.

## 5. Order of work

1. **Build only** (no board access): project `platform/ag32/rtutap_sniff` from `ag32_probe`; wrapper IP; `.ve` with `rs485_rxd` on the pin we agree on; native build via the skill script **without** `-Flash`: resources, 3-seed Fmax of the real wrapper (expected ≈ the `ag32_core_synth` numbers: ~1430 LUT4, ≥ 105 MHz) — **if the sign-off rule fails, stop and report**.
2. Simulation-side check of the wrapper (the APB mapping is the only new RTL): a small cocotb test of `rtutap_platform_ip` with an AHB/APB master model (reads VERSION, writes CTRL, reads an event) before any board time; its mutants (APB `we`/`re` wiring, `pready` wiring, reset synchronizer, `irq` → `local_int`). This is the one new RTL module of the phase.
3. Firmware + PC scripts written and run against the simulation where possible (the C formatting code is compiled for the PC and fed with an event dump from the Phase 5 simulation: `tb` dumps → `host-side build of the formatter` → text compared with the expected lines; this catches formatting errors without the board).
4. **Ask once, then flash** (this plan's approval = the OK for the first flash, see §7): `build_flash.ps1 -Logic -Flash` through the skill; the guards (board `agrv2k_103`, config address `0x80027000`, expected log line, no option-byte text) stay; `reset_run_uart.ps1` shows the banner. No traffic yet: VERSION / CLK_HZ / `bus_idle` after t3.5 / counters check.
5. Traffic from the adapter, §3 tests; baud test, §4. Record everything in `docs/hw_test.md` and `docs/ag32/`.
6. Commit locally.

## 6. Pass criteria

1. **Byte for byte:** every frame the source sent appears once in the log with identical bytes, in order, no extra / missing frames, at 9600 baud for ≥ 10 minutes of QModMaster / pymodbus polling and for the deterministic list (≥ 100 frames).
2. **CRC flags:** `CRC=OK` for all valid frames, `CRC=BAD` for the corrupted ones; error flags (`too_short`, `gap`, `par`) as injected where the source can inject them.
3. **Timing plausible:** the firmware gap between consecutive frames matches the source's intended gap within the host's jitter (poll interval ± a few ms) and the frame duration matches `len × 11 bits / 9600`; timestamps never go backwards; `t3.5` at 9600 baud (E1: 4.0 ms) separates frames.
4. **No loss:** no `OVERFLOW`, `DROPS` or `RING FULL` line in a normal run; a deliberate stall test (stop printing for 1 s) shows the ring absorbing it.
5. **Stuck-low:** unplugging / grounding the adapter wire for > t3.5 gives the `LINE LOW` line and `LINE OK` after the release.
6. **Safety:** DE and TX pins absent from the design; `CTRL.mode` read back = SNIFF in the status line.
7. **E6 answered** (§4) and recorded.

## 7. Flash policy and restore

- **Approval of this plan = the one OK for the first flash of the new design in this session** (CLAUDE.md: "ask once per session"). Flashing uses only `build_flash.ps1 -Logic -Flash` (the narrow `pio -t logic` exception with its guards); `-Flash` happens after the build passes and I report the build numbers. If a guard prints `STOP and ask the user`, I stop.
- **Restore path (needs a fresh OK, unchanged):** `backups/ag32_flash_256KB_*_a.flashdump.bin` (vendor firmware, SHA-256 in the skill) written back with the OpenOCD `flash write_image erase … 0x80000000` command of the skill's §3, never an option-byte command. **The restore procedure has not been tested on this hardware yet** (SKILL §3); I will run `flash probe` / `verify_image` of the dump against the flash *read-only* (no write) as part of step 4 so the file and the path are known good before the first write.
- Anything else that writes the board (restore, `mass_erase`, any non-skill write) and any Windows driver change still needs a fresh OK.

## 8. Risks and open points (the first three need your answer)

1. **Which AG32 pin takes the adapter's TX?** The RS-485 pins of your PCB are still **[U]** (OPEN_QUESTIONS B1). I propose **PIN_66 (`UART1_UARTRXD` on the SDK reference board)** if it is accessible on your board, otherwise any assignable pin you can reach on a header (assignable set: BOARD.md §4; avoid PIN_68/69 = UART0 to the DAP-Link, PIN_70/71 = USB, 14 / 94 = NRST / BOOT0). Tell me the pin (schematic or silkscreen) and I put it in the `.ve` and PINMAP.md.
2. **Adapter:** COM port name, confirm 3.3 V logic, and which Modbus serial settings you want on QModMaster (8E1 is the Modbus default; 8N2 also valid).
3. **UART0 RX through the DAP-Link:** I assume the command channel for the baud test works; if the probe passes only TX, the baud test uses one build per rate.
4. The weak pull-up on `rs485_rxd` makes a floating wire idle high; with the adapter connected and powered down (adapter TX tri-stated) the line stays high too.
5. The wrapper adds only wiring (+0 … 10 LUT4 beyond `ag32_core_synth`, docs/synth_native.md); Fmax is re-measured on the real wrapper (3 seeds) before flashing.
6. At 9600 baud the log rate (≈ 60 characters per frame line) fits easily in 115200 baud; for high bus baud rates it does not (92 kB/s of events vs 11.5 kB/s): that is the Phase 6 compact-record TODO, not part of 7a.
7. Windows timing jitter limits what the adapter can do for gap tests (t1.5 / t3.5 at 9600 baud are 1.7 / 4.0 ms); the check there is "flag present", not an exact gap.

## 9. Decisions I need from you

| # | Decision | Recommendation |
|---|---|---|
| P1 | The RX pin (§8.1) and the adapter details (§8.2) | tell me, then I proceed |
| P2 | Approve the plan = the OK for the first flash via the skill (build first, numbers reported before the flash) | yes |
| P3 | Test-first order: wrapper simulation test + host build of the formatter before the board (§5 steps 2–3) | yes |
| P4 | Log line format of §2 (add `+gap`, `ERR=` list) | yes |
