# ADAPTER stress: sends the 8-byte request -Count times at each period of -Periods (ms) and prints, per step, the DELTA of the firmware counters (scripts/read_diag.ps1) against the number sent.
# Board in ADAPTER (PIN_22 -> GND), COM17 free. Real Modbus masters wait for a response and never get near these rates (docs/hw_test.md 6.3).
#   .\scripts\adapter_stress.ps1 [-Periods 50,30,20,15,12,10,9,8] [-Count 100]
param([int[]]$Periods = @(50, 30, 20, 15, 12, 10, 9, 8), [int]$Count = 100)
$here = $PSScriptRoot
function Diag { (& (Join-Path $here 'read_diag.ps1') -Json | ConvertFrom-Json) }
$rows = @()
foreach ($p in $Periods) {
  $a = Diag
  $msg = & (Join-Path $here 'adapter_soak.ps1') -Count $Count -PeriodMs $p
  Start-Sleep -Milliseconds 500
  $b = Diag
  $rows += [pscustomobject]@{
    PeriodMs = $p; Sent = $Count; PcFrames = $b.pc_frames - $a.pc_frames; OnBus = $b.frames_tx - $a.frames_tx; Dropped = $b.frames_dropped - $a.frames_dropped
    BytesIn = $b.pc_bytes - $a.pc_bytes; TxDoneBad = $b.tx_done_bad - $a.tx_done_bad; UartErr = ($b.uart_pe + $b.uart_fe + $b.uart_oe + $b.uart_be) - ($a.uart_pe + $a.uart_fe + $a.uart_oe + $a.uart_be)
  }
  $rows[-1] | Format-Table -AutoSize -HideTableHeaders | Out-Null
}
$rows | Format-Table -AutoSize | Out-String
