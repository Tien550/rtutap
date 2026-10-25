# RTUtap register map (v1, normative)

Source: `rtl/regs.v` (instantiated by `rtl/rtutap_core.v`). Approved 2026-10-25 (Phase 5 plan, E1) with the changes: no read-back of BAUD_CFG / TIMING / DE_TIMING,
DROP_COUNT 16-bit saturating. Firmware (Phase 7) and the host tool use this file. Event words: [event_format.md](event_format.md). Process/plan: [phase5_plan.md](phase5_plan.md).

CPU base address `MMIO_BASE = 0x60000000` (AG32 AHB window); registers are 32-bit, word-aligned, always accessed as 32-bit words. The core decodes `addr[5:2]`
(16 registers, 64 bytes) while `paddr[6] = 0`; **`paddr[6] = 1` is the platform window of the AG32 wrapper (below)**, the core never sees those accesses; higher bits alias and must not be relied on. Reserved bits read 0 and must be written 0.
Reset values are those given by `rst`; **all-zero is the safe state** (core held in reset, mode SNIFF, DE off) — an FPGA that powers up with every register 0 and no reset pulse behaves like a reset core,
except that DE_TIMING then holds lead 0 (firmware writes DE_TIMING anyway).

| Off | Name | Access | Bits | Reset |
|---|---|---|---|---|
| 0x00 | VERSION | RO | `[31:16]` map version = 0x0001, `[15:0]` core version = 0x0001 | const |
| 0x04 | CLK_HZ | RO | the core clock in Hz (parameter `CLK_HZ`, 100 000 000 on the AG32); firmware computes `baud_inc = round(16·baud·2^32 / CLK_HZ)` | const |
| 0x08 | CTRL | RW | `[0] run`: 0 = everything except this register block is held in reset (and the DE gate is closed), 1 = running. `[2:1] mode`: 00 SNIFF, 01 ADAPTER, 10 LOOPBACK, 11 reserved = SNIFF. **Since Phase 7b the mode written here only counts while the hardware mode switches PIN_22:PIN_21 are at `00` (software control); at any other switch position it is ignored (read-back unchanged)** — docs/mode_ctrl.md. `[3] echo_off`: 1 switches the echo check off (boards with /RE tied to DE). `[4] irq_ev_en`, `[5] irq_flt_en` | 0 |
| 0x0C | BAUD_CFG | WO | `[31:0] baud_inc` (reads 0; firmware keeps a shadow copy) | 0 |
| 0x10 | LINE_CFG | RW | `[1:0]` parity: 0 none, 1 even, 2 odd, 3 = none; `[2]` two stop bits | 0 |
| 0x14 | TIMING | WO | `[15:0] T15` µs, `[31:16] T35` µs; 0 = automatic, independent per threshold (reads 0). **Range 1 … 65535 µs** (a longer silence cannot be programmed: at 1200 baud the automatic t3.5 is 32 ms, so an override can reach about 2 × it; no use case needs more) | 0 |
| 0x18 | DE_TIMING | WO | `[7:0] lead`, `[15:8] tail`, in 1/16 bit (docs/auto_de.md) (reads 0) | lead 1, tail 0 |
| 0x1C | STATUS | RO, `[1]` W1C | `[0] ev_nonempty` (events in the FIFO), `[1] ev_overflow` (sticky: an event was dropped; **write 1 to clear**), `[2] line_low_long` (live; the line has been low ≥ t3.5: check A/B polarity / bias), `[3] bus_idle` (docs/frame_detector.md), `[6:4] tx_state` (0 idle, 1 waiting for the bus, 2 lead, 3 sending, 4 tail, 5/6 reporting), `[7] tx_overflow`, `[8] tx_wr_rejected`, `[9] tx_mode_rejected` (TX status, cleared by TX_CTRL.flush / the end of the frame), `[10]` 0, `[19:11] tx_fifo_count` (0 … 256), `[20] run` (mirror of CTRL.run), **Phase 7b:** `[22:21]` debounced hardware mode switch `{PIN_22, PIN_21}` (reset value 11), `[24:23]` applied mode (00 SNIFF, 01 ADAPTER, 10 LOOPBACK; the mode tx_path and the pins use when `run = 1`), `[25]` mode_pending (the applied mode differs from the wanted one, or a switch debounce is running), `[26]` button SW2 pressed (PIN_29 low, synchronized), `[31:27]` 0 | 0 |
| 0x20 | EVENT_LO | RO | `[31:0]` of the head event; no side effect. Reads 0 when the FIFO is empty | 0 |
| 0x24 | EVENT_HI | RO | `[63:32]` of the head event; **the read removes the event from the FIFO**. Empty FIFO: reads 0 (type 0 = invalid) and removes nothing | 0 |
| 0x28 | – | reserved | reads 0 (EVENT_COUNT was cut for LUT budget, 2026-10-25; use `STATUS.ev_nonempty`) | 0 |
| 0x2C | DROP_COUNT | RO, write clears | `[15:0]` events dropped since cleared, **saturating at 65535**; any write clears | 0 |
| 0x30 | TX_FIFO | WO | `[7:0]` one byte appended to the TX FIFO per write (rejected while a frame is pending: STATUS.tx_wr_rejected) | – |
| 0x34 | TX_CTRL | WO pulses | `[0] send` (start the frame in the TX FIFO), `[1] append_crc` (sampled with `send`), `[2] abort` (works in every tx_path state, docs/tx_path.md §6), `[3] flush` (empty the TX FIFO and clear the TX status flags; idle only). Each is a one-clock pulse | – |
| 0x38 | TS_LO | RO | `[31:0]` of the live 40-bit µs counter; **this read latches bits 39:32 into TS_HI** | – |
| 0x3C | TS_HI | RO | `[7:0] = ts[39:32]` as of the last TS_LO read (read LO, then HI, for a coherent 40-bit value) | 0 |

## Interrupts

`irq[0]` = `CTRL.irq_ev_en & STATUS.ev_nonempty` (level; the ISR drains EVENT_LO/HI until `ev_nonempty` is 0).
`irq[1]` = `CTRL.irq_flt_en & (STATUS.ev_overflow | line_low_long | tx_overflow | tx_wr_rejected | tx_mode_rejected)` (level; cleared at the source). The platform wires them to `local_int[1:0]`
(ISR names `LOCAL_INT0_isr` / `LOCAL_INT1_isr`).

## Bus protocol of the register block (vendor-neutral) and how APB maps to it

Signals: `addr[3:0]` (= offset / 4), `wdata`, `we`, `re`, `rdata`, `ready`. One transaction at a time.
- **Write:** `we` with `addr` and `wdata` valid in one clock (cycle T). The value is registered; it takes effect in T+2 (decode and data are registered first). `ready` stays 1.
- **Read:** `re` with `addr` valid in one clock (cycle T). `ready` is low in T+1; `rdata` is valid and held from T+2 (the first clock where `ready` is 1 again) until the next read completes.
  EVENT_LO/HI: the head word half is captured into a 32-bit hold register in cycle T itself (block-RAM output → one 2:1 mux → flops, so the RAM output does not go through the read mux); EVENT_HI issues the pop pulse in T+1.
  The next head is valid from T+3, so **a new read must start at T+3 or later** (the APB protocol guarantees it: the next setup phase follows the completion cycle T+2).
- **APB (Phase 7 wrapper):** setup phase (`psel & !penable`) = T: `we = pwrite`, `re = !pwrite`, `addr = paddr[5:2]`; `pready = ready`, `prdata = rdata`. A read is setup (T) + one wait state (T+1,
  `pready` low) + completion (T+2): 3 APB clocks (30 ns at 100 MHz); a write is setup + access (2 clocks). The registered read data therefore costs exactly one wait state and needs no change of the APB
  protocol; the AHB side stalls through `hreadyout` of the reference `ahb2apb` bridge (which already supports `pready`). Measured/checked on the real board in Phase 7 (OPEN_QUESTIONS A-series: the window's access latency).

## Firmware sequences

- **Start:** with `run = 0` write BAUD_CFG, LINE_CFG, TIMING, DE_TIMING; then write CTRL (`run = 1`, mode, echo_off, interrupt enables). While `run = 0` the detector, `tx_path`, UART and FIFOs are in reset and `bus_idle` is 0; the
  cold-start t3.5 of silence (docs/frame_detector.md) is measured with the configuration just written, after `run` rises. To change the baud or the line format: `run = 0`, write, `run = 1` (events in the FIFO are cleared).
- **Read an event:** `lo = EVENT_LO; hi = EVENT_HI` (the HI read pops). Check `STATUS.ev_nonempty` / `irq[0]` first; an empty FIFO reads 0 (type 0). Read EVENT_LO before EVENT_HI (HI pops).
- **Send a frame (ADAPTER):** write the bytes to TX_FIFO, write TX_CTRL `send | append_crc`; the result is a TX_DONE event (flags: docs/event_format.md). `abort` cancels in any state.
- **Timestamp:** `lo = TS_LO; hi = TS_HI`.

## Bus safety (CTRL)

`rs485_de = tx_path.de = de_core & (mode_eff == ADAPTER)` with `mode_eff = run ? CTRL.mode : SNIFF` — a combinational AND of register flops, proved for every internal state by `make prove-de` (also with `run = 0`).
SNIFF, LOOPBACK, the reserved mode and `run = 0` keep the pin at 0; `run = 0` also resets `tx_path` one clock later. CTRL resets to 0.

## Tests (`make test-regs`, stand-alone `regs` in `tb/regs/`; the whole map is also exercised through the core, docs/rtutap_core.md)

| Test | What it checks |
|---|---|
| `reset_values` | every register's reset value, every output's reset value (DE lead 1), no pulse, `ready` high |
| `config_registers` | CTRL / BAUD / LINE / TIMING / DE_TIMING: every field on its bits, reserved bits ignored, write-only registers read 0, CTRL / LINE read back, one write changes nothing else, writes to RO / reserved registers ignored, five writes in consecutive clocks |
| `status_register` | every STATUS field on its bit (inputs one at a time, then random), `tx_state` 0…7, FIFO count patterns, `run` mirror; `ev_overflow` sticky, set by a one-clock pulse, cleared only by writing 1 to bit 1, a drop in the clearing clock wins |
| `event_registers` | head word captured in the sampling clock (a later change does not reach `rdata`), LO has no side effect, HI pops with exactly one `ev_pop` pulse in the next clock, empty FIFO reads 0 and pops nothing, other reads never pop |
| `timestamp_coherence` | TS_LO latches TS_HI (also across other reads in between), LO then HI is one coherent value even when the low word wraps in between |
| `drop_count_register`, `tx_command_registers` | read of the input, one `drop_clr` pulse per write; TX_FIFO byte pulse, TX_CTRL send / abort / flush pulses for their bits only, `append_crc` level with `send`, no pulse from other writes |
| `read_timing` | `ready` low in exactly the one wait cycle, `rdata` held, `ready` high during writes, no mixing of consecutive reads |
| `interrupts` | irq[0] / irq[1] levels with their enables and every fault source |
| `random_transactions` | 1500 random reads / writes with random inputs against a model |
| `power_up_without_reset`, `reset_clears_everything` | all registers 0 without reset; a reset after every register held a non-default value |

## Mutation check (`make mutate-regs`)

**74/74 caught (wall 133 s, 6 workers)** (Phase 7b added the 8 STATUS-field mutants for the mode switch bits).

| Mutant | Caught by |
|---|---|
| `version_wrong` | reset_values, config_registers, read_timing, random_transactions, power_up_without_reset |
| `clk_hz_not_read` | reset_values, config_registers, read_timing, random_transactions |
| `ctrl_run_wrong_bit` | config_registers, status_register, random_transactions |
| `ctrl_mode_bits_swapped` | config_registers, random_transactions, power_up_without_reset |
| `ctrl_echo_off_wrong_bit` | config_registers, random_transactions |
| `ctrl_irq_ev_en_wrong_bit` | config_registers, interrupts, random_transactions |
| `ctrl_irq_flt_en_wrong_bit` | config_registers, interrupts, random_transactions |
| `ctrl_readback_swapped` | config_registers, random_transactions |
| `ctrl_write_decoded_at_line_cfg` | config_registers, status_register, interrupts, random_transactions, power_up_without_reset |
| `baud_cfg_upper_half_lost` | config_registers |
| `baud_cfg_written_by_timing` | config_registers |
| `line_cfg_stop_bit_lost` | config_registers, random_transactions |
| `line_cfg_not_readable` | config_registers, random_transactions |
| `timing_halves_swapped` | config_registers |
| `de_timing_swapped` | config_registers |
| `de_lead_reset_zero` | reset_values, config_registers, reset_clears_everything |
| `de_tail_reset_one` | reset_values, config_registers, reset_clears_everything |
| `write_decode_aliases` | config_registers, drop_count_register, tx_command_registers, random_transactions |
| `status_nonempty_bit` | status_register |
| `status_line_low_and_idle_swapped` | status_register |
| `status_tx_state_bits_rotated` | status_register |
| `status_tx_flags_swapped` | status_register |
| `status_run_mirror_missing` | status_register, random_transactions |
| `status_sw_db_missing` | status_register |
| `status_sw_db_swapped` | status_register |
| `status_applied_missing` | status_register |
| `status_applied_swapped` | status_register |
| `status_pending_missing` | status_register |
| `status_btn_missing` | status_register |
| `status_btn_inverted` | reset_values, status_register, reset_clears_everything |
| `status_btn_wrong_bit` | status_register |
| `status_fifo_count_shifted` | status_register |
| `ev_overflow_not_sticky` | status_register, interrupts, reset_clears_everything |
| `ev_overflow_cleared_by_any_write` | status_register |
| `ev_overflow_clear_wrong_bit` | status_register, interrupts |
| `ev_overflow_never_cleared` | status_register, interrupts |
| `ev_overflow_clear_wins` | status_register |
| `event_halves_swapped` | event_registers, random_transactions |
| `event_always_low_half` | event_registers, random_transactions |
| `event_captured_a_clock_late` | event_registers, random_transactions |
| `event_high_not_selected` | event_registers, random_transactions |
| `event_empty_not_gated` | event_registers, random_transactions |
| `pop_on_low_read` | event_registers |
| `pop_when_empty` | reset_values, event_registers |
| `pop_on_wrong_register` | event_registers |
| `pop_never` | event_registers |
| `ts_hi_latched_by_every_read` | timestamp_coherence |
| `ts_hi_live` | timestamp_coherence |
| `ts_hi_never_latched` | timestamp_coherence, reset_clears_everything |
| `ts_lo_shifted` | timestamp_coherence, random_transactions |
| `drop_count_bytes_swapped` | drop_count_register, read_timing, random_transactions |
| `drop_clr_on_read` | reset_values |
| `drop_clr_wrong_register` | drop_count_register |
| `tx_fifo_write_wrong_register` | tx_command_registers |
| `tx_fifo_data_msb_lost` | tx_command_registers |
| `tx_send_ignores_bit0` | tx_command_registers |
| `tx_append_wrong_bit` | tx_command_registers |
| `tx_abort_wrong_bit` | tx_command_registers |
| `tx_flush_wrong_bit` | tx_command_registers |
| `tx_abort_ignores_bit` | tx_command_registers |
| `ready_always_high` | reset_values, config_registers, status_register, event_registers, timestamp_coherence, drop_count_register, read_timing, random_transactions, power_up_without_reset, reset_clears_everything |
| `rdata_not_held` | event_registers, read_timing |
| `read_decode_aliases` | reset_values, event_registers, timestamp_coherence, drop_count_register, read_timing, random_transactions, reset_clears_everything |
| `irq_outputs_swapped` | interrupts |
| `irq_ignores_enable` | interrupts |
| `fault_misses_line_low` | interrupts |
| `fault_misses_tx_overflow` | interrupts |
| `fault_misses_mode_rejected` | interrupts |
| `fault_misses_ev_overflow` | interrupts |
| `run_not_reset` | status_register, reset_clears_everything |
| `mode_not_reset` | reset_clears_everything |
| `ev_overflow_not_reset` | reset_clears_everything |
| `ts_hi_not_reset` | reset_clears_everything |
| `baud_not_reset` | reset_clears_everything |

## Platform window (AG32 wrapper `rtutap_platform_ip.v`, Phase 7b; not part of `rtutap_core`)

Accesses with address bit 6 set (`0x60000040 … 0x6000007F`, every word is the same register) go to the wrapper, not to the core.

| Off | Name | Access | Bits | Reset |
|---|---|---|---|---|
| 0x40 | LED | WO | `[3:0]` pin levels of `led3 … led0` = PIN_28 … PIN_25 (1 = pin high; the LED polarity is a board property, BOARD.md); a read returns undefined data and must not be used | 0 |

SW2 (PIN_29) is read through `STATUS[26]`.
