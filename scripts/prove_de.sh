#!/bin/bash
# Proof that the DE pin of tx_path is 0 whenever mode is not ADAPTER, for EVERY internal state (reachable or not): `sat -seq 1` leaves
# the flop outputs free (no initial state is set), so the statement does not depend on the FSM being correct. docs/tx_path.md section 1.
#   usage: prove_de.sh [tx_path.v]      (default rtl/tx_path.v; the mutation check passes a damaged copy)
# Modes 00 (SNIFF), 10 (LOOPBACK) and 11 (reserved) must give de == 0; the script also checks that mode 01 CAN give de == 1 (the
# proof is not vacuous). Exit status 0 = proven.
TX=${1:-rtl/tx_path.v}
OUT=${PROVE_OUT:-${RTUTAP_CACHE:-$HOME/.cache/rtutap}/prove}
mkdir -p "$OUT"
status=0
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
