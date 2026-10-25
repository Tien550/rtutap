# Native synthesis (Yosys + Supra) of the Phase 1–4 RTL — real LUT4 / FF / block RAM

Measured 2026-10-25 (end of Phase 4), **build only, nothing was flashed**, with the project's flow: `platform/ag32/trial/ag32_rtl_synth/run_synth.ps1` (derived from the Phase 1
trial `ag32_uart_synth`): the `rtl/` modules are copied into `logic/`, wrapped by `logic/rtl_synth_ip.v` (probe AHB/APB bridge + a register file that keeps every module output
observable), built through the `ag32-build-flash` skill script with `-Logic` and **without** `-Flash` (`pio run -t prelogic`, Yosys `af_map`, Supra P&R `af_run --mode NATIVE`, firmware build). Device
AGRV2KL100 (2112 LUT4, 2112 FF, 4 M9K, FPGA_RESOURCES §1a), 100 MHz constraint on `bus_clock`. Logs: `build_logs/` of the trial (git-ignored); the table below is the record.

## Results

Variants add one module at a time; a module's cost is the difference to the previous variant. LUT4 / FF are the Yosys map counts (`map.log`), "Supra" the packing statistics of the P&R step.

| Variant | Contents | LUT4 | FF | Supra LUT / Reg | M9K | Fmax (100 MHz constraint) |
|---|---|---|---|---|---|---|
| 0 | bridge + register file (baseline) | 64 | 145 | 68 / 145 | 0 | 174.7 MHz |
| 1 | + baud_gen | 64 | 145 | 68 / 145 | 0 | 183.7 MHz — *baud_gen was pruned: nothing in this variant observes `tick16`* |
| 3 | + uart_rx | 137 | 196 | 142 / 196 | 0 | 158.0 MHz |
| 7 | + timestamp | 243 | 259 | 248 / 259 | 0 | 144.0 MHz |
| 15 | + frame_detector (incl. its crc16_modbus) | 680 | 465 | 686 / 465 | 0 | 116.7 MHz |
| 31 | + tx_path (incl. uart_tx, auto_de, crc16_modbus, FIFO) | **1079** | **685** | **1086 / 685** | **1** | **99.95 MHz** |
| 33 | baud_gen + auto_de alone (request / busy from registers) | 153 | 200 | 157 / 200 | 0 | 169.9 MHz |

Per module (differences; they include the observers in the wrapper: ≈ 21 LUT4 for the XOR fold of the event words, ≈ 14 for the timestamp parity):

| Module | LUT4 | FF | M9K | Generic Yosys estimate (`make synth`) |
|---|---|---|---|---|
| baud_gen + uart_rx | 73 | 51 | 0 | 86 + 47 (+ uart_tx 55 inside tx_path) |
| timestamp (with its rollover event path) | 106 | 63 | 0 | 85 / 62 |
| frame_detector (with crc16_modbus) | 437 | 206 | 0 | 376 / 215 |
| tx_path (uart_tx, auto_de, crc, FIFO control, echo check, TX_DONE, 12 FF of write / command registers) | 399 | 220 | **1** (256 × 8 TX FIFO) | 471 / 206 + 1 memory (the generic number is noisy: 353 before the last timing change, the native one moved by 4) |
| auto_de alone (33 − 0, includes a baud_gen of ≈ 35 LUT4 / 33 FF) | ≈ 54 | ≈ 22 | 0 | 54 / 20 |
| **Whole design, Phases 1–4 (31 − 0)** | **1015** | **540** | **1** | ≈ 1065 (86 + 47 + 471 + 376 + 85) |

The native numbers are *higher* than the generic ones for the two big modules because they include the wrapper's observers and register interfaces; for planning use the native column.

## Headroom for Phase 5 and the Phase 7 gates

- **LUT4:** variant 31 uses 1079 / 2112 = **51.1 %** (Supra: 1086 = 51.4 %). Gate ≤ 70 % = 1478: **399 LUT4 left** for `event_fifo` (small: the storage is block RAM), `regs`, the platform wrapper (bridge + register file are already in the 64 of the baseline) and growth. Hard limit 2112: 1033 left.
- **FF:** 685 / 2112 (32 %).
- **M9K:** 1 of 4 used (TX FIFO, confirmed as one block in the real flow); Phase 5 event FIFO option B (256 × 64) takes 2 → 3 of 4, option A (256 × 36) 1 → 2 of 4. The block-RAM budget plan stands.
- **Fmax — NOT met yet:** the complete Phase 1–4 design reaches **99.95 MHz** (slack −0.005 ns) against the 100 MHz constraint and the Phase 7 sign-off gate is ≥ 110 MHz. History: the first run of variant 31 gave **71.8 MHz**; the critical path was `exp_pend` → `echo_bad` (8-bit compare) → `halt` → `feed` → `accept` → CRC XOR network. Fixed in the RTL: the CRC folds from a registered strobe / byte (`fold_*`, +10 FF) and `echo_bad` is no longer in `halt` (the echo arrives ≥ 5 tick16 before the character ends, `abort_p` is registered from it). The remaining worst path is `uart_rx.rx_s2` → the clock-enable of the frame_detector gap counters (the Phase 3 `cnt_en` logic plus the cold-start clear). Placement noise between variants is ±10 MHz (variant 15 alone: 110.9 MHz before, 116.7 MHz after an unrelated change). **Open item for Phase 7 / the integration:** register `rxd_s & ~busy` for the counter enable (or pipeline the gap-counter compare) and re-measure on the complete design incl. regs and event FIFO; do not count on the 110 MHz gate being met without it. The simulation does not model timing.

## Notes

- The wrapper keeps the same register file in every variant, so the baseline (64 LUT4 / 145 FF) is common; baud_gen is only alive from variant 3 on (`uart_rx` needs `tick16`).
- Phase 1 numbers for comparison (docs/uart.md): baud_gen + uart_rx + uart_tx ≈ 135 LUT4 / 108 FF.
- To repeat: `.\platform\ag32\trial\ag32_rtl_synth\run_synth.ps1` (all variants, ~8 min) or `-Variants 15,31`. The script restores `VARIANT = 31` in the wrapper when it ends.
