# Phase 1 follow-up: how many block RAMs does Supra report for a given memory shape? BUILD ONLY, never flashes.
# Each row builds bram_probe_ip.v (see gen_ip.ps1) through the ag32-build-flash skill script (-Logic, no -Flash).
#   .\platform\ag32\trial\ag32_bram_probe\run_bram.ps1
$ErrorActionPreference = 'Stop'
$here  = $PSScriptRoot
$root  = (Resolve-Path (Join-Path $here '..\..\..\..')).Path
$skill = Join-Path $root '.claude\skills\ag32-build-flash\build_flash.ps1'
$proj  = 'platform\ag32\trial\ag32_bram_probe'
# name, D1, W1, D2, W2
$cfgs = @(
  @('256 x 36 (planned event store: 128 events as 2 words)', 256, 36, 0, 8),
  @('512 x 36',                                              512, 36, 0, 8),
  @('256 x 64 (one 64-bit event per word)',                  256, 64, 0, 8),
  @('512 x 64',                                              512, 64, 0, 8),
  @('256 x 8 (TX FIFO)',                                     256,  8, 0, 8),
  @('512 x 18',                                              512, 18, 0, 8),
  @('1024 x 9',                                             1024,  9, 0, 8),
  @('2048 x 4',                                             2048,  4, 0, 8),
  @('8192 x 1',                                             8192,  1, 0, 8),
  @('16 x 64 (tiny)',                                         16, 64, 0, 8),
  @('256 x 36 + 256 x 8 (planned: event store + TX FIFO)',   256, 36, 256, 8)
)
$rows = @()
Push-Location $root
try {
  foreach ($c in $cfgs) {
    & (Join-Path $here 'gen_ip.ps1') -D1 $c[1] -W1 $c[2] -D2 $c[3] -W2 $c[4]
    $out = & $skill -Project $proj -Logic *>&1 | Out-String
    $pnr = Get-Content (Join-Path $here 'build_logs\supra_pnr.log')
    $ram = [regex]::Match(($pnr -join "`n"), 'Total\s+Block Rams\s*:\s*(\d+)/\s*(\d+)').Groups[1].Value
    $lut = [regex]::Match(($pnr -join "`n"), 'Total\s+LUTs\s*:\s*(\d+)/').Groups[1].Value
    $reg = [regex]::Match(($pnr -join "`n"), 'Total\s+Registers\s*:\s*(\d+)/').Groups[1].Value
    $rows += [pscustomobject]@{ Memory = $c[0]; BlockRams = [int]$ram; LUTs = [int]$lut; Regs = [int]$reg }
    "{0}: block rams {1}, LUTs {2}, regs {3}" -f $c[0], $ram, $lut, $reg
  }
} finally { Pop-Location }
$rows | Format-Table -AutoSize | Out-String | Set-Content (Join-Path $here 'build_logs\results.txt')
$rows | Format-Table -AutoSize
