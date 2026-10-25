# Phase 7a: real LUT4 / FF / block RAM / Fmax of the COMPLETE rtutap_sniff design (platform wrapper + bridge + rtutap_core, device AGRV2KL48) in the native AG32 flow (Yosys + Supra).
# BUILD ONLY, never flashes. The rtl/ files are copied into logic/, the ag32-build-flash skill script builds with -Logic and without -Flash.
# Seeds: 666 = the flow's own seed; every other seed in -Seeds re-runs only the Supra place-and-route (af_run --mode NATIVE -X "set SEED n").
#   .\platform\ag32\rtutap_sniff\run_synth.ps1 [-Seeds 666,1,2]
param([int[]]$Seeds = @(666, 1, 2))
$ErrorActionPreference = 'Stop'
$here  = $PSScriptRoot
$root  = (Resolve-Path (Join-Path $here '..\..\..')).Path
$skill = Join-Path $root '.claude\skills\ag32-build-flash\build_flash.ps1'
$afrun = Join-Path $env:USERPROFILE '.platformio\packages\tool-agrv_logic\bin\af_run.bat'
$proj  = 'platform\ag32\rtutap_sniff'
$logic = Join-Path $here 'logic'
$mods  = @('baud_gen', 'uart_rx', 'uart_tx', 'crc16_modbus', 'timestamp', 'frame_detector', 'auto_de', 'tx_path', 'event_fifo', 'regs', 'mode_ctrl', 'rtutap_core')

function PostRouteFmax([string]$log) {
  $t = (Get-Content $log) -join "`n"
  $i = $t.LastIndexOf('Post Routing Timing Report')
  if ($i -lt 0) { return 'n/a' }
  $m = [regex]::Match($t.Substring($i), 'Fmax:\s+([\d.]+)MHz, Clock: pll_inst')
  if ($m.Success) { return $m.Groups[1].Value } else { return 'n/a' }
}

New-Item -ItemType Directory -Force (Join-Path $here 'build_logs') | Out-Null
Push-Location $root
try {
  foreach ($m in $mods) { Copy-Item (Join-Path $root "rtl\$m.v") $logic }
  Remove-Item (Join-Path $logic 'map.log') -ErrorAction SilentlyContinue
  $out = & $skill -Project $proj -Logic *>&1 | Out-String
  $out | Set-Content (Join-Path $here 'build_logs\summary.txt')
  $map = Get-Content (Join-Path $logic 'map.log')
  $lut = ($map | Select-String '^\s+(\d+)\s+cycloneive_lcell_comb' | Select-Object -Last 1).Matches[0].Groups[1].Value
  $ff  = ($map | Select-String '^\s+(\d+)\s+dffeas' | Select-Object -Last 1).Matches[0].Groups[1].Value
  $pnrLog = Join-Path $here 'build_logs\supra_pnr.log'
  $pnr = (Get-Content $pnrLog) -join "`n"
  $sRam = [regex]::Match($pnr, 'Total\s+Block Rams\s*:\s*(\d+)/').Groups[1].Value
  $sLut = [regex]::Match($pnr, 'Total\s+LUTs\s*:\s*(\d+)/').Groups[1].Value
  $sReg = [regex]::Match($pnr, 'Total\s+Registers\s*:\s*(\d+)/').Groups[1].Value
  Copy-Item (Join-Path $logic 'map.log') (Join-Path $here 'build_logs\map_core.log')
  Copy-Item $pnrLog (Join-Path $here 'build_logs\supra_pnr_seed666.log')
  $fmax = @{ 666 = (PostRouteFmax $pnrLog) }
  foreach ($sd in ($Seeds | Where-Object { $_ -ne 666 })) {
    $sl = Join-Path $here "build_logs\supra_pnr_seed$sd.log"
    Push-Location $logic
    cmd /c "`"$afrun`" --mode NATIVE -X `"set SEED $sd`" > `"$sl`" 2>&1"
    Pop-Location
    $fmax[$sd] = PostRouteFmax $sl
  }
  $pr = (($fmax.Keys | Sort-Object | ForEach-Object { "seed $_=" + $fmax[$_] }) -join '; ')
  "core: LUT4=$lut FF=$ff  supra LUT=$sLut Reg=$sReg RAM=$sRam  Fmax(post-route) $pr"
  foreach ($sd in $Seeds) {
    $f = if ($sd -eq 666) { $pnrLog } else { Join-Path $here "build_logs\supra_pnr_seed$sd.log" }
    $t = (Get-Content $f) -join "`n"
    $i = $t.LastIndexOf('Post Routing Timing Report')
    $m = [regex]::Matches($t.Substring($i), 'Setup from (\S+) to (\S+), clock[^\n]*\n\s*Slack:\s+(-?[\d.]+)')
    foreach ($x in $m) { "  seed ${sd}: worst path $($x.Groups[1].Value) -> $($x.Groups[2].Value), slack $($x.Groups[3].Value) ns" }
  }
} finally { Pop-Location }
