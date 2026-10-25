# RTUtap architecture

Summary of [SPEC.md](SPEC.md) §1 and §3 plus the design decisions taken in Phase 0. SPEC wins on conflict.
Tags: **[V]** verified, **[I]** inferred, **[U]** unknown.

## Block diagram

```text
 PC host tool ◄──USB CDC──► AG32 CPU (firmware) ◄──APB 0x60000000──► rtutap_core (FPGA) ──► MAX3485 ──► RS-485 A/B
 host/ (Python)             platform/ag32/                           rtl/
 COBS, decode, Modbus       moves event words and commands only      all RS-485-side timing
```

Inside `rtutap_core` (single clock domain `clk`, synchronous active-high `rst`):

```text
 rs485_rx ─► 2-FF sync ─► uart_rx ─► frame_detector ─► event_fifo ─► regs (EVENT_FIFO lo/hi) ─► CPU
                              ▲  ▲        ▲   │ crc16_modbus (on the fly)      ▲
                  baud_gen ───┘  │   timestamp (40-bit µs) ─────────────────┘ (SOF/BYTE/EOF/ROLLOVER stamps)
                                 │
 CPU ─► regs (TX_FIFO, TX_CTRL) ─► tx_path ─► uart_tx ─► rs485_tx            echo (/RE enabled): rs485_rx ─► uart_rx ─► frame_detector (own_tx)
                                       │  └─ bus_idle (t3.5) from frame_detector
                                       └─ auto_de ─► de_core ─AND mode==ADAPTER─► rs485_de   (proof: make prove-de)
```

| Module | Role | Phase |
|---|---|---|
| baud_gen | fractional 16× baud tick | 1 |
| uart_rx / uart_tx | 16× oversampling receiver / transmitter, N/E/O parity, 1–2 stop bits | 1 |
| crc16_modbus | byte-wise CRC, residual check | 2 |
| timestamp | 40-bit µs counter, rollover event | 3 |
| frame_detector | t1.5 / t3.5, gap violation, CRC, length check → SOF/BYTE/EOF | 3 |
| auto_de | DE before the first start bit (lead) until after the last stop bit (tail), never low mid-character; docs/auto_de.md | 4 |
| tx_path | TX FIFO (1 block RAM), CRC append, wait for a silent bus, echo check, abort, TX_DONE, the gated DE pin; docs/tx_path.md | 4 |
| event_fifo | 64-bit events, drop counting, OVERFLOW event | 5 |
| regs | vendor-neutral register interface (`docs/registers.md`, written in Phase 5) | 5 |
| rtutap_core | top level | 5 |

Event words: [event_format.md](event_format.md). Link protocol (`docs/host_protocol.md`) and register map
(`docs/registers.md`) are written in the phases that define them (6 and 5).

## Clock and reset

- `CLK_HZ` is a parameter on every module that derives timing (default 100 MHz). Tests run at 12, 48 and 100 MHz
  so the core stays portable. 100 MHz = AG32 `bus_clock` **[V]** (measured); the chip's maximum FPGA clock is **[U]**
  (OPEN_QUESTIONS A2).
- `rtl/` uses **synchronous active-high `rst`** and no vendor primitives. The AG32 side has active-low `resetn`;
  the wrapper in `platform/ag32/` inverts it and synchronizes it if it is asynchronous.
- The only asynchronous input is `rs485_rx`: 2-FF synchronizer in `rtutap_core`.

## Platform boundary (Phase 7)

- `rtl/` knows nothing about AHB/APB: `regs` exposes `(addr, wdata, we, re, rdata, ready)`.
- `platform/ag32/` adapts it: reference `ahb2apb.v` + an APB shim, `resetn` → `rst`, pin names in the `.ve`,
  `local_int[3:0]` as the event-available interrupt. Every AHB slave drives `mem_ahb_hreadyout` and
  `slave_ahb_hready = 1'b1` explicitly (CLAUDE.md "hready rule"). Start from `platform/ag32/trial/ag32_probe`.
- Window size and access latency are **[U]** (OPEN_QUESTIONS D1, D2): the register map must not depend on them.

## Resource budget

`rtutap_core`: **1500 LUT4 hard target, 1000 = early warning.** `make synth` reports a generic Yosys `abc -lut 4`
estimate per module; the real number comes from the Supra flow and is measured at the Phase 7 gate (device totals
**[U]**, OPEN_QUESTIONS A3). The 100 MHz timing target is checked there too (trial design: Fmax ≈ 208 MHz **[V]**).

## Test layout and conventions

- `rtl/<module>.v` — one module per file, file name = module name (the lint and synth targets rely on it).
- `tb/<module>/tb_<module>.py` — cocotb tests; `tb/<module>/test_<module>.py` — pytest wrapper that builds the RTL
  with `common.simrun.run_cocotb` for each simulator / `CLK_HZ` / baud of the matrix (`common.matrix`).
- `tb/selftest/` — Phase 0 flow check (1 µs tick generator on Icarus + Verilator × 12/48/100 MHz); keep it.
- Seeded randomness: one seed per run, printed on failure, `RTUTAP_SEED=<n>` repeats it.
- Waveforms: `WAVES=1` or `make waves-<module>`.

## Open points carried forward

- Host link on this board: native USB CDC vs the DAP-Link UART0 fallback — decided in Phase 7 once the schematic
  shows whether USB D+/D− reach a connector (OPEN_QUESTIONS B3).
- RS-485 RX/TX/DE pins are **[U]** until the schematic is checked (OPEN_QUESTIONS B1).
- Gate-level simulation would need a trimmed vendor cell library (`alta_sim.v` loads in neither Icarus nor
  Verilator; SIM_FLOW.md). RTL simulation + Yosys estimate + the on-board test are the planned checks.
