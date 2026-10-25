# Phase 7b step 2: LED polarity / order check on PIN_25..PIN_28. Sends 'L' to the running rtutap_sniff firmware (UART0/COM17) and prints one line per 3-second step with the
# level of every LED pin. Watch the four LEDs and note which one is lit in each step. Drives only the four LED pins through the wrapper's write-only LED register.
#   .\scripts\led_test.ps1 [-Port COM17]
param([string]$Port = 'COM17')
$sp = New-Object System.IO.Ports.SerialPort $Port, 115200, 'None', 8, 'One'
$sp.ReadTimeout = 200; $sp.DtrEnable = $false; $sp.RtsEnable = $false
try { $sp.Open() } catch { "Cannot open ${Port}: $($_.Exception.Message)"; exit 2 }
try {
  $sp.DiscardInBuffer(); $sp.Write('L')
  $sw = [Diagnostics.Stopwatch]::StartNew(); $acc = ''; $shown = 0
  while ($sw.Elapsed.TotalSeconds -lt 60) {
    try { $acc += $sp.ReadExisting() } catch {}
    $lines = $acc -split "`r?`n"
    while ($shown -lt $lines.Count - 1) { if ($lines[$shown] -match '^LEDTEST') { '{0,5:N1} s  {1}' -f $sw.Elapsed.TotalSeconds, $lines[$shown] }; $shown++ }
    if ($acc -match 'LEDTEST done') { break }
    Start-Sleep -Milliseconds 100
  }
} finally { $sp.Close() }
