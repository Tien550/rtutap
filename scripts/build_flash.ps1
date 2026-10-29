# Build (and optionally flash) an AG32 PlatformIO project with the native Yosys+Supra flow.
# Output of every step goes to <Project>\build_logs\<step>.log; only a short summary is printed.
#   -Logic : rebuild the FPGA logic (prelogic -> Yosys -> Supra P&R). Needs logic_dir in platformio.ini.
#   -Flash : write logic (pio -t logic, only if -Logic or logic\<design>.bin exists) and firmware (pio -t upload). WRITES THE BOARD.
param(
  [string]$Project = 'platform\ag32\trial\ag32_probe',
  [string]$Env     = 'debug',
  [switch]$Logic,
  [switch]$Flash
)
$ErrorActionPreference = 'Stop'
$root   = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$proj   = (Resolve-Path (Join-Path $root $Project)).Path
$pio    = Join-Path $env:USERPROFILE '.platformio\penv\Scripts\pio.exe'
$bin    = Join-Path $env:USERPROFILE '.platformio\packages\tool-agrv_logic\bin'
$logdir = Join-Path $proj 'build_logs'; New-Item -ItemType Directory -Force $logdir | Out-Null

function Step([string]$name, [string]$cmdline, [string]$cwd) {
  $log = Join-Path $logdir "$name.log"
  Push-Location $cwd
  cmd /c "$cmdline > `"$log`" 2>&1"; $rc = $LASTEXITCODE
  Pop-Location
  $txt = Get-Content $log -ErrorAction SilentlyContinue
  $benign = 'implicitly declared|limited support for tri-state|already exist in logic|Wire [^ ]+.(slave_ahb_|ext_dma_|local_int)|0 (fatals|errors|warnings)'
  $clean = @(foreach ($ln in $txt) { if (($ln -notmatch $benign) -and ($ln -notmatch '^\s*Total \d+ fatals')) { $ln } })
  $err  = @($clean | Select-String -Pattern '(?i)error|fatal|FAILED|cannot be|unable to' | Select-Object -First 8)
  $warn = @($clean | Select-String -Pattern '(?i)warn' | Select-Object -First 5)
  $info = @($clean | Select-String -Pattern 'wrote \d+ bytes|verified \d+ bytes|Fmax: .*pll_inst|\[SUCCESS\]|RAM: |Flash: |^\s+\d+\s+(cycloneive_lcell_comb|dffeas)|agrv wrote' | Select-Object -First 8)
  "[{0}] exit={1}  log={2}" -f $name, $rc, $log
  $info | ForEach-Object { "   " + $_.Line.Trim() }
  $warn | ForEach-Object { "   WARN: " + $_.Line.Trim() }
  $err  | ForEach-Object { "   ERR : " + $_.Line.Trim() }
  if ($rc -ne 0) { throw "step '$name' failed (exit $rc) - see $log" }
}

# Guard 2 text check (self-tested by scripts\test_flash_guard.ps1): the `pio -t logic` log must contain the expected line and nothing option-byte / protection
# related, no Warn/Error other than 'Adding extra erase range'. The ONLY exempt line is PlatformIO's own banner, matched in full after trimming (it contains the word "option").
function Test-LogicFlashLog([string[]]$Lines) {
  $banner = 'Verbose mode can be enabled via `-v, --verbose` option'
  $ok  = $Lines | Select-String -SimpleMatch 'agrv wrote fpga configuration at 0x80027000'
  $odd = @($Lines | Where-Object { $_.Trim() -cne $banner } | Where-Object {
      ($_ -match '(?i)\b(option|options|protect|protection|complement|unlock)\b') -or
      (($_ -match '^\s*(Warn|Error)\s*:') -and ($_ -notmatch 'Adding extra erase range')) })
  [pscustomobject]@{ OkLine = $ok; Odd = $odd }
}

if ($Logic) {
  Step 'prelogic'  "`"$pio`" run -e $Env -t prelogic" $proj
  $ld = Join-Path $proj 'logic'
  Step 'yosys'      "`"$bin\af_map.bat`" -TQd -v 1 -L map.log -c af_map.tcl" $ld
  Step 'supra_pnr'  "`"$bin\af_run.bat`" --mode NATIVE" $ld
}
Step 'firmware' "`"$pio`" run -e $Env" $proj
if ($Flash) {
  # ---- Guard 1 (CLAUDE.md): `pio -t logic` may only run for board agrv2k_103 with the FPGA config address unchanged (0x80027000)
  $ini    = Get-Content (Join-Path $proj 'platformio.ini')
  $board  = ($ini | Where-Object { $_ -match '^\s*board\s*=\s*\S+' } | Select-Object -First 1) -replace '^\s*board\s*=\s*(\S+).*$', '$1'
  $laLine = $ini | Where-Object { $_ -match '^\s*board_upload\.logic_address\s*=' } | Select-Object -First 1
  if ($board -ne 'agrv2k_103') { throw "STOP and ask the user: board is '$board', the flash rule only covers agrv2k_103." }
  if ($laLine -and ($laLine -notmatch '=\s*0x80027000\s*$')) { throw "STOP and ask the user: logic address changed ($laLine); only 0x80027000 is allowed." }

  if ($Logic -or (Get-ChildItem (Join-Path $proj 'logic') -Filter *.bin -ErrorAction SilentlyContinue)) {
    Step 'flash_logic' "`"$pio`" run -e $Env -t logic" $proj
    # ---- Guard 2: the log must contain the expected line and no option-byte / protection related text, no other Warn/Error
    $g = Test-LogicFlashLog (Get-Content (Join-Path $logdir 'flash_logic.log'))
    $okLine = $g.OkLine; $odd = @($g.Odd)
    if (-not $okLine -or $odd.Count -gt 0) {
      $odd | Select-Object -First 5 | ForEach-Object { "   UNEXPECTED: " + $_.Trim() }
      throw "STOP and ask the user: flash_logic log differs from the approved pattern (expected line present: $([bool]$okLine), unexpected lines: $($odd.Count)). Firmware was NOT flashed."
    }
    "   guard OK: 'wrote fpga configuration at 0x80027000', no option-byte/protection text, no new warnings"
  }
  Step 'flash_firmware' "`"$pio`" run -e $Env -t upload" $proj
  "NOTE: pio leaves the CPU halted. Run reset_run_uart.ps1 to start it and read the UART."
}
