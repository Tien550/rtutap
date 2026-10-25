#!/bin/bash
# Proof that the DE pin is 0 whenever the mode does not allow transmitting, for EVERY internal state (reachable or not): `sat -seq 1` leaves the
# flop outputs free (no initial state is set), so the statement does not depend on the FSM being correct. docs/tx_path.md section 1, docs/registers.md.
#   prove_de.sh [tx_path.v]          tx_path alone: `de` = 0 for mode 00 (SNIFF), 10 (LOOPBACK), 11 (reserved); mode 01 CAN drive it (not vacuous)
#   prove_de.sh core [rtutap_core.v] the whole core (Phase 7b): `rs485_de` = 0 AND `rs485_txd` = 1 whenever the effective mode is not ADAPTER, i.e. for the applied mode
#                                    (mode_ctrl flops) 00 / 10 / 11 with run = 0 or 1, and for applied mode 01 with run = 0; applied mode 01 with run = 1 CAN drive
#                                    DE high and TXD low (non-vacuity). Every flop output is a free variable, so this holds for every CTRL register value, every
#                                    switch value and every internal state.
#   prove_de.sh mode [mode_ctrl.v]   the update rule of the applied mode (every state): it can become ADAPTER only if it already is or the debounced desired mode
#                                    is ADAPTER, and the desired mode is ADAPTER only for switch 01 or (switch 00 and CTRL.mode ADAPTER) (chk_next_ok, chk_desired_ok)
# The optional file argument is a damaged copy of the RTL (mutation check of the gate). Exit status 0 = proven.
OUT=${PROVE_OUT:-${RTUTAP_CACHE:-$HOME/.cache/rtutap}/prove}
mkdir -p "$OUT"
status=0

if [ "$1" = mode ]; then
  TOP=${2:-rtl/mode_ctrl.v}
  yosys -q -l "$OUT/mode_ctrl.log" -p "read_verilog -sv -I rtl $TOP; hierarchy -top mode_ctrl; proc; flatten; opt_clean; sat -seq 1 -prove chk_next_ok 1'b1 -prove chk_desired_ok 1'b1 -verify" >/dev/null 2>"$OUT/mode_ctrl.err"
  if grep -aq "no model found: SUCCESS" "$OUT/mode_ctrl.log"; then echo "prove-de mode: applied mode becomes ADAPTER only through the debounced desired mode, for every state: PROVEN"
  else echo "prove-de mode: FAILED (counterexample in $OUT/mode_ctrl.log)"; status=1; fi
  exit $status
fi

if [ "$1" = core ]; then
  TOP=${2:-rtl/rtutap_core.v}
  FILES="rtl/baud_gen.v rtl/uart_rx.v rtl/uart_tx.v rtl/crc16_modbus.v rtl/timestamp.v rtl/frame_detector.v rtl/auto_de.v rtl/tx_path.v rtl/event_fifo.v rtl/regs.v rtl/mode_ctrl.v $TOP"
  run() {   # $1 = tag, $2 = "-set" constraints, $3 = "-verify" or "", $4 = what to prove
    yosys -q -l "$OUT/core_$1.log" -p "read_verilog -sv -I rtl $FILES; hierarchy -top rtutap_core; proc; flatten; memory; memory_map; opt_clean; sat -seq 1 $4 $2 $3" >/dev/null 2>"$OUT/core_$1.err"
  }
  for rn in 0 1; do for m in 0 2 3; do
    if run m${m}_run$rn "-set mode_applied 2'd$m -set run 1'b$rn" -verify "-prove rs485_de 1'b0 -prove rs485_txd 1'b1" && grep -aq "no model found: SUCCESS" "$OUT/core_m${m}_run$rn.log"; then
      echo "prove-de core: applied mode $m, run $rn: rs485_de == 0 and rs485_txd == 1 for every state: PROVEN"
    else echo "prove-de core: applied mode $m, run $rn: FAILED (counterexample in $OUT/core_m${m}_run$rn.log)"; status=1; fi
  done; done
  if run m1_run0 "-set mode_applied 2'd1 -set run 1'b0" -verify "-prove rs485_de 1'b0 -prove rs485_txd 1'b1" && grep -aq "no model found: SUCCESS" "$OUT/core_m1_run0.log"; then
    echo "prove-de core: applied mode 1, run 0: rs485_de == 0 and rs485_txd == 1 for every state: PROVEN"
  else echo "prove-de core: applied mode 1, run 0: FAILED (counterexample in $OUT/core_m1_run0.log)"; status=1; fi
  # non-vacuity: with ADAPTER applied and run = 1 each pin CAN leave its idle level
  run m1_run1_de "-set mode_applied 2'd1 -set run 1'b1" "" "-prove rs485_de 1'b0"
  if grep -aq "model found: FAIL" "$OUT/core_m1_run1_de.log"; then echo "prove-de core: applied mode 1, run 1: rs485_de CAN be 1 (as it must): the proof is not vacuous"
  else echo "prove-de core: applied mode 1, run 1: rs485_de cannot be 1: the proof is vacuous"; status=1; fi
  run m1_run1_tx "-set mode_applied 2'd1 -set run 1'b1" "" "-prove rs485_txd 1'b1"
  if grep -aq "model found: FAIL" "$OUT/core_m1_run1_tx.log"; then echo "prove-de core: applied mode 1, run 1: rs485_txd CAN be 0 (as it must): the proof is not vacuous"
  else echo "prove-de core: applied mode 1, run 1: rs485_txd cannot be 0: the proof is vacuous"; status=1; fi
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
