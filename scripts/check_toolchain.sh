#!/bin/bash
# Toolchain check for the RTUtap simulation flow (WSL Ubuntu or CI).
# Minimums = the versions verified in docs/ag32/SIM_FLOW.md.   --ci: GTKWave is optional.
# Exit status 1 if a required tool is missing or too old.

VENV="${VENV:-$HOME/.venvs/rtutap}"
PY="python3"
[ -x "$VENV/bin/python" ] && PY="$VENV/bin/python"
CI=0; [ "$1" = "--ci" ] && CI=1

fail=0

ver_ge() { # ver_ge <have> <need>
  [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | sed -n 1p)" = "$2" ]
}
first_ver() { grep -oE '[0-9]+(\.[0-9]+)+' | sed -n 1p; }

report() { # report <name> <have> <need> [optional]
  local name=$1 have=$2 need=$3 opt=$4
  if [ -z "$have" ]; then
    if [ -n "$opt" ]; then printf '%-10s %-10s (optional, missing)\n' "$name" "-"
    else printf '%-10s %-10s FAIL: missing (need >= %s)\n' "$name" "-" "$need"; fail=1; fi
  elif ver_ge "$have" "$need"; then printf '%-10s %-10s ok (>= %s)\n' "$name" "$have" "$need"
  else printf '%-10s %-10s FAIL: need >= %s\n' "$name" "$have" "$need"; fail=1; fi
}

have() { command -v "$1" >/dev/null 2>&1; }

have iverilog  && v=$(iverilog -V 2>&1 | sed -n 1p | first_ver) || v=""; report iverilog  "$v" 12.0
have verilator && v=$(verilator --version | first_ver)            || v=""; report verilator "$v" 5.032
have yosys     && v=$(yosys -V | first_ver)                       || v=""; report yosys     "$v" 0.52
if have gtkwave; then v=$(gtkwave --version 2>&1 | first_ver); else v=""; fi
if [ $CI = 1 ]; then report gtkwave "$v" 3.3 optional; else report gtkwave "$v" 3.3; fi
have make      && v=$(make --version | first_ver)                 || v=""; report make      "$v" 4.0
have g++       && v=$(g++ -dumpfullversion)                       || v=""; report g++       "$v" 11
have "$PY"     && v=$("$PY" -c 'import platform;print(platform.python_version())') || v=""; report python "$v" 3.10
for p in "cocotb 2.0" "pytest 8.0"; do
  set -- $p
  v=$("$PY" -c "import importlib.metadata as m;print(m.version('$1'))" 2>/dev/null)
  report "$1" "$v" "$2"
done

v=$("$PY" -c "import importlib.metadata as m;print(m.version('pytest-xdist'))" 2>/dev/null)
report xdist "$v" 3.0 optional   # parallel test cells (make test / test-full use -n auto when present)

if [ $fail = 0 ]; then echo "toolchain: OK"; else echo "toolchain: FAILED (see docs/ag32/SIM_FLOW.md)"; exit 1; fi
