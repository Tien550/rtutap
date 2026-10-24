#!/bin/bash
# Yosys generic LUT4 estimate per module.   usage: synth_report.sh <outdir> <module>...
# RTL_DIR (default: rtl) is read as a whole for every top. rtutap_core budget: warn > 1000, fail > 1500 LUT4.
# The number is a generic `abc -lut 4` estimate, NOT the Supra/Yosys-0.61 AG32 result (measure that in Phase 7).

out="$1"; shift
RTL_DIR="${RTL_DIR:-rtl}"
WARN=1000; FAIL=1500

if [ $# -eq 0 ]; then echo "synth: no RTL modules yet"; exit 0; fi
mkdir -p "$out"
status=0
printf '%-16s %8s %8s\n' module LUT4 FF
for m in "$@"; do
  rpt="$out/$m.rpt"
  if ! yosys -q -l "$rpt" -p "read_verilog -I $RTL_DIR $RTL_DIR/*.v; synth -top $m -flatten; abc -lut 4; opt_clean; stat" >/dev/null 2>"$out/$m.err"; then
    echo "synth $m: yosys failed, see $out/$m.err"; status=1; continue
  fi
  # the log holds several `stat` blocks (synth's own, then ours): count only the last one; the count is the last column
  lut=$(awk '/Number of cells/ {s=0} /\$lut/ {s+=$NF} END {print s+0}' "$rpt")
  ff=$(awk '/Number of cells/ {s=0} /\$_.*DFF/ {s+=$NF} END {print s+0}' "$rpt")
  note=""
  if [ "$m" = "rtutap_core" ]; then
    if   [ "$lut" -gt $FAIL ]; then note="FAIL: > $FAIL LUT4"; status=1
    elif [ "$lut" -gt $WARN ]; then note="WARN: > $WARN LUT4 (early warning)"; fi
  fi
  printf '%-16s %8s %8s  %s\n' "$m" "$lut" "$ff" "$note"
done
exit $status
