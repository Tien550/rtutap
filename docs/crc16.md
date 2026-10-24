# crc16_modbus

Source: `rtl/crc16_modbus.v`. Tests: `tb/crc16_modbus/` (reference model: `tb/common/crc.py`).

CRC-16/MODBUS: polynomial 0xA001 (reflected 0x8005), init 0xFFFF, input and output reflected, byte-wise, **one byte per
clock**, no table and no block RAM (an unrolled XOR network).

## Interface

| Port | Meaning |
|---|---|
| `clk`, `rst` | Synchronous, active-high reset. `rst` sets `crc` to 0xFFFF and wins over `valid` and `clear`. |
| `clear` | Re-initialise to 0xFFFF (start of a frame). Held for several clocks it keeps the register at 0xFFFF. |
| `valid`, `data[7:0]` | Fold one byte in on a clock where `valid` is high. With `valid` low the register is held, whatever `data` does. |
| `crc[15:0]` | The register; the result of a byte is visible on the next clock. |
| `ok` | `crc == 0`: the residual check (combinational from the register). |

- **`clear` together with `valid`** folds that byte into the init value (`crc = crc16(byte)`), so the first byte of a frame
  needs no dead cycle: `frame_detector` asserts `clear` with the first byte.
- **Append order** (`tx_path`): low byte first, then high byte: send `crc[7:0]`, then `crc[15:8]`. `01 03 00 00 00 01` gives
  `crc = 0x0A84`, i.e. the wire bytes `84 0A`. A frame is valid when the CRC over the whole frame including those two
  bytes is 0: after the high byte `crc = 0` and `ok = 1`.
- **Power-up:** at FPGA configuration all registers are 0 and no reset pulse is needed or given, so `crc = 0` and `ok = 1`
  **until the first `clear`** (or `rst`). A consumer must only sample `ok` after a cleared frame; `frame_detector` clears at
  every frame start anyway. (The register is not stored inverted: `rst` / `clear` make the init value, and the first
  frame always starts with one of them.)

## Tests

- Known vectors: `01 03 00 00 00 01` → `84 0A`; `"123456789"` → 0x4B37 (the CRC-16/MODBUS check value); empty frame →
  0xFFFF; all 256 single-byte frames.
- Random frames (lengths 1…256, with 1, 2, 3, 4, 5, 8, 255, 256 always among the choices) against the bitwise reference after
  **every byte**, with random gaps (valid low, random data on the bus: value held) and back-to-back bytes; both frame-start
  styles (`clear` + first byte, or `clear` alone). Each frame is then fed again with its CRC appended low byte first:
  `crc = 0`, `ok = 1`. Fast set 300 frames (Icarus and Verilator), `full` 10 000 frames (Verilator).
- `rst` priority, `rst` mid-frame, `clear` mid-frame / alone / held / with `valid`, power-up with all registers 0 and no reset.
- Corruption: every single-bit error and every burst length 2…16 at every start position of one frame, plus random
  frames and bursts (500 fast, 20 000 full). **Only bursts of length ≤ 16 are asserted** (a degree-16 CRC detects all of
  them; longer bursts and random damage are missed with probability about 2⁻¹⁶, so asserting them would be flaky). A burst
  is defined in the CRC's serial bit order: bytes in frame order, LSB first within each byte; it can cross byte
  boundaries and reach into the CRC bytes. The test's docstring has the argument.
- **Mutation check** (`test_crc16_modbus_mutants`): 20 damaged copies of the RTL (wrong polynomial ×3, MSB-first update, 7
  shift steps, wrong init ×2, data bits reversed / dropped / in the wrong byte, `clear` ignored with `valid` / not folded /
  ignored alone, value not held with `valid` low, `valid` inverted, wrong reset value, `rst` losing to `valid`, `ok` on the
  low byte only / inverted, output bytes swapped) are run through the same testbench on Icarus; **20/20 caught**. The
  unmodified RTL goes through the same path first (baseline must pass), and a mutant only counts as caught if cocotb
  tests actually failed (build errors do not). Per-mutant report with the failing tests: `$RTUTAP_CACHE/reports/crc16_modbus_mutation.txt`.
  Run with `make mutate` (not part of `make test`; `make test-full` runs it). Result of the last run:

| Mutant | Caught by |
|---|---|
| `poly_unreflected` | all 6 tests |
| `poly_low_bit_lost` | all 6 tests |
| `poly_high_bit_lost` | all 6 tests |
| `update_msb_first` | all 6 tests |
| `seven_shift_steps` | all 6 tests |
| `init_zero` | all 6 tests |
| `init_one_bit_off` | all 6 tests |
| `data_bits_reversed` | all 6 tests |
| `data_msb_dropped` | known_vectors, reset_value, clear_semantics, random_frames, corruption_detected |
| `data_into_high_byte` | all 6 tests |
| `clear_ignored_with_valid` | known_vectors, clear_semantics, random_frames, corruption_detected |
| `clear_not_folded` | known_vectors, clear_semantics, random_frames, corruption_detected |
| `clear_ignored_alone` | known_vectors, power_up_without_reset, clear_semantics, random_frames |
| `not_held_when_valid_low` | known_vectors, reset_value, power_up_without_reset, clear_semantics, random_frames |
| `valid_inverted` | all 6 tests |
| `reset_value_zero` | reset_value |
| `reset_loses_to_valid` | reset_value |
| `ok_low_byte_only` | random_frames, corruption_detected |
| `ok_inverted` | all 6 tests |
| `output_bytes_swapped` | all 6 tests |

- **One clock only (100 MHz)**, not the SPEC §5 matrix of 3 clocks × 5 bauds: the module is pure synchronous logic with
  no timing, clock or baud dependence, so the other cells would repeat the same cycle-by-cycle comparison.

## Synthesis (generic Yosys `abc -lut 4`, `make synth`)

crc16_modbus: **41 LUT4 / 16 FF**. The native Supra flow was not run (build only, no board; the number is small and the
generic count is conservative, see docs/uart.md).
