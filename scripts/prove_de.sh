#!/bin/bash
# Proof that the DE pin is 0 whenever the mode does not allow transmitting, for EVERY internal state (reachable or not): `sat -seq 1` leaves the
# flop outputs free (no initial state is set), so the statement does not depend on the FSM being correct. docs/tx_path.md section 1, docs/registers.md.
#   prove_de.sh [tx_path.v]          tx_path alone: `de` = 0 for mode 00 (SNIFF), 10 (LOOPBACK), 11 (reserved); mode 01 CAN drive it (not vacuous)
#   prove_de.sh core [rtutap_core.v] the whole core: `rs485_de` = 0 for CTRL.mode 00 / 10 / 11 with run = 0 or 1, and for mode 01 with run = 0 (the register
#                                    flops u_regs.mode / u_regs.run are the free variables); mode 01 with run = 1 CAN drive it
# The optional file argument is a damaged copy of the RTL (mutation check of the gate). Exit status 0 = proven.
OUT=${PROVE_OUT:-${RTUTAP_CACHE:-$HOME/.cache/rtutap}/prove}
mkdir -p "$OUT"
status=0

if [ "$1" = core ]; then
  TOP=${2:-rtl/rtutap_core.v}
  FILES="rtl/baud_gen.v rtl/uart_rx.v rtl/uart_tx.v rtl/crc16_modbus.v rtl/timestamp.v rtl/frame_detector.v rtl/auto_de.v rtl/tx_path.v rtl/event_fifo.v rtl/regs.v $TOP"
  run() {   # $1 = tag, $2 = "-set" constraints, $3 = "-verify" or ""
    yosys -q -l "$OUT/core_$1.log" -p "read_verilog -sv -I rtl $FILES; hierarchy -top rtutap_core; proc; flatten; memory; memory_map; opt_clean; sat -seq 1 -prove rs485_de 1'b0 $2 $3" >/dev/null 2>"$OUT/core_$1.err"
  }
  for rn in 0 1; do for m in 0 2 3; do
    if run m${m}_run$rn "-set ctrl_mode 2'd$m -set run 1'b$rn" -verify && grep -aq "no model found: SUCCESS" "$OUT/core_m${m}_run$rn.log"; then
      echo "prove-de core: CTRL.mode $m, run $rn: rs485_de == 0 for every state: PROVEN"
    else echo "prove-de core: CTRL.mode $m, run $rn: FAILED (counterexample in $OUT/core_m${m}_run$rn.log)"; status=1; fi
  done; done
  if run m1_run0 "-set ctrl_mode 2'd1 -set run 1'b0" -verify && grep -aq "no model found: SUCCESS" "$OUT/core_m1_run0.log"; then
    echo "prove-de core: CTRL.mode 1, run 0: rs485_de == 0 for every state: PROVEN"
  else echo "prove-de core: CTRL.mode 1, run 0: FAILED (counterexample in $OUT/core_m1_run0.log)"; status=1; fi
  run m1_run1 "-set ctrl_mode 2'd1 -set run 1'b1" ""
  if grep -aq "model found: FAIL" "$OUT/core_m1_run1.log"; then echo "prove-de core: CTRL.mode 1, run 1: rs485_de CAN be 1 (as it must): the proof is not vacuous"
  else echo "prove-de core: CTRL.mode 1, run 1: rs485_de cannot be 1: the proof is vacuous"; status=1; fi
  exit $status
fi

TX=${1:-rtl/tx_path.v}
run() {   # $1 = mode value, $2 = "-verify" (fail on a counterexample) or "" (just report)
  yosys -q -l "$OUT/mode$1.log" -p "read_verilog -sv -I rtl rtl/uart_tx.v rtl/auto_de.v rtl/crc16_modbus.v $TX; hierarchy -top tx_path; proc; flatten; memory; memory_map; opt_clean; sat -seq 1 -prove de 1'b0 -set mode 2'd$1 $2" >/dev/null 2>"$OUT/mode$1.err"
}
for m in 0 2 3; do
  if run $m -verify && grep -aq "no model found: SUCCESS" "$OUT/mode$m.log"; then echo "prove-de: mode $m: de == 0 for every state: PROVEN"
  else echo "prove-de: mode $m: FAILED (counterexample in $OUT/mode$m.log)"; status=1; fi
done
run 1 ""
if grep -aq "model found: FAIL" "$OUT/mode1.log"; then echo "prove-de: mode 1: de CAN be 1 (as it must): the proof is not vacuous"
else echo "prove-de: mode 1: de cannot be 1: the proof is vacuous"; status=1; fi
exit $status
