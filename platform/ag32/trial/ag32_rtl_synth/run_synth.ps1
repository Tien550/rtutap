# Phase 4: real LUT4 / FF / block RAM of the Phase 1-4 rtl/ modules in the native AG32 flow (Yosys + Supra). BUILD ONLY, never flashes.
# Builds rtl_synth_ip.v for the variants 0 (bridge + registers), 1 (+baud_gen), 3 (+uart_rx), 7 (+timestamp), 15 (+frame_detector), 31 (+tx_path),
# 33 (baud_gen + auto_de alone) through the ag32-build-flash skill script (-Logic, no -Flash) and prints a table. The cost of a module is the
# difference to the previous variant of the chain (tx_path = 31 - 15 includes uart_tx, auto_de, crc16_modbus and the FIFO block RAM; auto_de alone = 33 - 1).
# Seeds: the flow's own seed is 666 (af_run.tcl default). Every other seed in -Seeds re-runs only the Supra place-and-route of the same netlist
# (af_run --mode NATIVE -X "set SEED n"). PostRoute = final (post-routing) Fmax of the pll clock per seed.
#   .\platform\ag32\trial\ag32_rtl_synth\run_synth.ps1 [-Variants 15,31] [-Seeds 666,1,2]
param([int[]]$Variants = @(0, 1, 3, 7, 15, 31, 33), [int[]]$Seeds = @(666))
$ErrorActionPreference = 'Stop'
$here  = $PSScriptRoot
$root  = (Resolve-Path (Join-Path $here '..\..\..\..')).Path
$skill = Join-Path $root '.claude\skills\ag32-build-flash\build_flash.ps1'
$afrun = Join-Path $env:USERPROFILE '.platformio\packages\tool-agrv_logic\bin\af_run.bat'
$proj  = 'platform\ag32\trial\ag32_rtl_synth'
$logic = Join-Path $here 'logic'
$ip    = Join-Path $logic 'rtl_synth_ip.v'
$files = @{ 1 = @('baud_gen'); 2 = @('uart_rx'); 4 = @('timestamp'); 8 = @('frame_detector', 'crc16_modbus'); 16 = @('tx_path', 'uart_tx', 'auto_de', 'crc16_modbus'); 32 = @('auto_de') }
$all   = @('baud_gen', 'uart_rx', 'uart_tx', 'crc16_modbus', 'timestamp', 'frame_detector', 'auto_de', 'tx_path')
$rows  = @()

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
  foreach ($v in $Variants) {
    foreach ($m in $all) { Remove-Item (Join-Path $logic "$m.v") -ErrorAction SilentlyContinue }
    $need = @()
    foreach ($bit in $files.Keys) { if ($v -band $bit) { $need += $files[$bit] } }
    foreach ($m in ($need | Sort-Object -Unique)) { Copy-Item (Join-Path $root "rtl\$m.v") $logic }
    (Get-Content $ip -Raw) -replace 'parameter VARIANT = \d+', "parameter VARIANT = $v" | Set-Content $ip -NoNewline
    Remove-Item (Join-Path $logic 'map.log') -ErrorAction SilentlyContinue
    $out = & $skill -Project $proj -Logic *>&1 | Out-String
    $out | Set-Content (Join-Path $here "build_logs\summary_variant$v.txt")
    $map = Get-Content (Join-Path $logic 'map.log')
    $lut = ($map | Select-String '^\s+(\d+)\s+cycloneive_lcell_comb' | Select-Object -Last 1).Matches[0].Groups[1].Value
    $ff  = ($map | Select-String '^\s+(\d+)\s+dffeas' | Select-Object -Last 1).Matches[0].Groups[1].Value
    $pnrLog = Join-Path $here 'build_logs\supra_pnr.log'
    $pnr = (Get-Content $pnrLog) -join "`n"
    $sRam = [regex]::Match($pnr, 'Total\s+Block Rams\s*:\s*(\d+)/').Groups[1].Value
    $sLut = [regex]::Match($pnr, 'Total\s+LUTs\s*:\s*(\d+)/').Groups[1].Value
    $sReg = [regex]::Match($pnr, 'Total\s+Registers\s*:\s*(\d+)/').Groups[1].Value
    Copy-Item (Join-Path $logic 'map.log') (Join-Path $here "build_logs\map_variant$v.log")
    Copy-Item $pnrLog (Join-Path $here "build_logs\supra_pnr_variant$v.log")
    $fmax = @{ 666 = (PostRouteFmax $pnrLog) }
    foreach ($sd in ($Seeds | Where-Object { $_ -ne 666 })) {
      $sl = Join-Path $here "build_logs\supra_pnr_v${v}_seed$sd.log"
      Push-Location $logic
      cmd /c "`"$afrun`" --mode NATIVE -X `"set SEED $sd`" > `"$sl`" 2>&1"
      Pop-Location
      $fmax[$sd] = PostRouteFmax $sl
    }
    $pr = (($fmax.Keys | Sort-Object | ForEach-Object { "seed $_=" + $fmax[$_] }) -join '; ')
    $rows += [pscustomobject]@{ Variant = $v; LUT4 = [int]$lut; FF = [int]$ff; SupraLUT = $sLut; SupraReg = $sReg; BRAM = $sRam; PostRouteFmaxMHz = $pr }
    "variant $v : LUT4=$lut FF=$ff  supra LUT=$sLut Reg=$sReg RAM=$sRam  Fmax $pr"
  }
} finally {
  (Get-Content $ip -Raw) -replace 'parameter VARIANT = \d+', 'parameter VARIANT = 31' | Set-Content $ip -NoNewline
  Pop-Location
}
$rows | Format-Table -AutoSize | Out-String | Set-Content (Join-Path $here 'build_logs\results.txt')
$rows | Format-Table -AutoSize
