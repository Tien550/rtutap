# ADAPTER soak: plays QModMaster on COM17 (9600 8E1) - sends the request 01 03 00 00 00 01 84 0A in one write every -PeriodMs, -Count times - so that the firmware counters (scripts/read_diag.ps1)
# can be compared with the number of frames sent. Reads whatever comes back (nothing, without a slave). Board in ADAPTER (PIN_22 -> GND), COM17 free.
#   .\scripts\adapter_soak.ps1 [-Count 300] [-PeriodMs 250] [-JitterMs 0]
param([int]$Count = 300, [int]$PeriodMs = 250, [int]$JitterMs = 0, [string]$Port = 'COM17')
$sp = New-Object System.IO.Ports.SerialPort $Port, 9600, 'Even', 8, 'One'
$sp.ReadBufferSize = 1MB; $sp.DtrEnable = $false; $sp.RtsEnable = $false
try { $sp.Open() } catch { "Cannot open ${Port}: $($_.Exception.Message)"; exit 2 }
$req = [byte[]](0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A)
$rnd = New-Object System.Random 7; $sw = [Diagnostics.Stopwatch]::StartNew(); $next = 0.0; $sent = 0; $rx = 0
try {
  for ($i = 0; $i -lt $Count; $i++) {
    while ($sw.Elapsed.TotalMilliseconds -lt $next) { Start-Sleep -Milliseconds 1 }
    $sp.Write($req, 0, 8); $sent++
    $next += $PeriodMs + $(if ($JitterMs) { $rnd.Next(0, $JitterMs) } else { 0 })
    $rx += $sp.BytesToRead; $sp.DiscardInBuffer()
  }
  Start-Sleep -Milliseconds 300
} finally { $sp.Close() }
"sent $sent frames of 8 bytes in $([int]$sw.Elapsed.TotalSeconds) s (period $PeriodMs ms), bytes received back from the board: $rx"
