# Phase 1: real LUT4 / FF of baud_gen, uart_rx, uart_tx in the native AG32 flow (Yosys + Supra). BUILD ONLY, never flashes.
# Builds uart_synth_ip.v for VARIANT 0 (bridge + registers), 1 (+baud_gen), 3 (+rx), 5 (+tx), 7 (all) through the
# ag32-build-flash skill script (-Logic, no -Flash) and prints a table. Cost of a module = variant minus its baseline.
#   .\platform\ag32\trial\ag32_uart_synth\run_synth.ps1
$ErrorActionPreference = 'Stop'
$here  = $PSScriptRoot
$root  = (Resolve-Path (Join-Path $here '..\..\..\..')).Path
$skill = Join-Path $root '.claude\skills\ag32-build-flash\build_flash.ps1'
$proj  = 'platform\ag32\trial\ag32_uart_synth'
$logic = Join-Path $here 'logic'
$ip    = Join-Path $logic 'uart_synth_ip.v'
$mods  = @{ 1 = 'baud_gen'; 2 = 'uart_rx'; 4 = 'uart_tx' }
$rows  = @()
Push-Location $root
try {
  foreach ($v in 0, 1, 3, 5, 7) {
    foreach ($m in $mods.Values) { Remove-Item (Join-Path $logic "$m.v") -ErrorAction SilentlyContinue }
    foreach ($bit in $mods.Keys) { if ($v -band $bit) { Copy-Item (Join-Path $root "rtl\$($mods[$bit]).v") $logic } }
    (Get-Content $ip -Raw) -replace 'parameter VARIANT = \d+', "parameter VARIANT = $v" | Set-Content $ip -NoNewline
    Remove-Item (Join-Path $logic 'map.log') -ErrorAction SilentlyContinue
    $out = & $skill -Project $proj -Logic *>&1 | Out-String
    $out | Set-Content (Join-Path $here "build_logs\summary_variant$v.txt")
    $map = Get-Content (Join-Path $logic 'map.log')
    $lut = ($map | Select-String '^\s+(\d+)\s+cycloneive_lcell_comb' | Select-Object -Last 1).Matches[0].Groups[1].Value
    $ff  = ($map | Select-String '^\s+(\d+)\s+dffeas' | Select-Object -Last 1).Matches[0].Groups[1].Value
    $fm  = ($out -split "`n" | Select-String 'Fmax: ' | Select-Object -First 1)
    Copy-Item (Join-Path $logic 'map.log') (Join-Path $here "build_logs\map_variant$v.log")
    $rows += [pscustomobject]@{ Variant = $v; LUT4 = [int]$lut; FF = [int]$ff; Fmax = if ($fm) { $fm.Line.Trim() } else { '' } }
    "variant $v : LUT4=$lut FF=$ff"
  }
} finally {
  (Get-Content $ip -Raw) -replace 'parameter VARIANT = \d+', 'parameter VARIANT = 7' | Set-Content $ip -NoNewline
  Pop-Location
}
$rows | Format-Table -AutoSize | Out-String | Set-Content (Join-Path $here 'build_logs\results.txt')
$rows | Format-Table -AutoSize
