# Phase 7a baud sweep of the DAP-Link virtual COM port (docs/phase7a_plan.md, OPEN_QUESTIONS E6). Does not touch the board's flash or option bytes: it only talks to the running
# rtutap_sniff firmware over UART0/COM17. Protocol: send 'B' at 115200; for every "BAUDTEST <b> start" line switch the PC port to <b>, read the 200 numbered lines
# "BT nnnn <64 chars>" the firmware sends at <b>, switch back to 115200 and wait for "BAUDTEST <b> end".
# Usage: .\scripts\baud_sweep.ps1 [-Port COM17] [-Out sweep.log]      The firmware must be running (reset_run_uart.ps1 or a power-cycle).
param([string]$Port = 'COM17', [string]$Out = '')
$sp = New-Object System.IO.Ports.SerialPort $Port, 115200, 'None', 8, 'One'
$sp.ReadTimeout = 200; $sp.DtrEnable = $false; $sp.RtsEnable = $false; $sp.ReadBufferSize = 1MB
try { $sp.Open() } catch { "Cannot open ${Port}: $($_.Exception.Message)"; exit 2 }
$results = @()
$carry = ''
function Read-Text([int]$maxMs, [scriptblock]$stop, [int]$silenceMs) {
  $sw = [Diagnostics.Stopwatch]::StartNew(); $last = 0; $acc = ''
  while ($sw.ElapsedMilliseconds -lt $maxMs) {
    $s = ''; try { $s = $sp.ReadExisting() } catch {}
    if ($s.Length -gt 0) { $acc += $s; $last = $sw.ElapsedMilliseconds; if (& $stop $acc) { break } }
    elseif ($silenceMs -gt 0 -and $acc.Length -gt 0 -and ($sw.ElapsedMilliseconds - $last) -gt $silenceMs) { break }
    Start-Sleep -Milliseconds 20
  }
  $acc
}
try {
  $sp.DiscardInBuffer(); $sp.Write('B')
  $go = $true
  while ($go) {
    $t = $carry
    if ($t -notmatch 'BAUDTEST (\d+) start' -and $t -notmatch 'BAUDSWEEP done') { $t += Read-Text 20000 { param($a) $a -match 'BAUDTEST (\d+) start' -or $a -match 'BAUDSWEEP done' } 0 }
    if ($t -match 'BAUDSWEEP done') { break }
    if ($t -notmatch 'BAUDTEST (\d+) start') { 'no BAUDTEST line from the firmware (is it running the Phase 7a build?)'; break }
    $b = [int]$Matches[1]
    $sp.BaudRate = $b; $sp.DiscardInBuffer()
    $data = Read-Text 8000 { param($a) $a -match 'BT 0199 [A-Z]{64}\r?\n' } 1500
    $lines = $data -split "`r?`n"
    $good = 0; $bad = 0; $seen = @{}
    foreach ($l in $lines) {
      if ($l -match '^BT (\d{4}) ([A-Z]{64})$') {
        $seq = [int]$Matches[1]; $exp = -join (0..63 | ForEach-Object { [char](65 + (($seq + $_) % 26)) })
        if ($Matches[2] -ceq $exp -and -not $seen.ContainsKey($seq)) { $good++; $seen[$seq] = 1 } else { $bad++ }
      } elseif ($l.Length -gt 3) { $bad++ }
    }
    $sp.BaudRate = 115200; $sp.DiscardInBuffer()
    $e = Read-Text 4000 { param($a) $a -match "BAUDTEST $b end\r?\n" -or $a -match 'BAUDSWEEP done' } 0
    $carry = ''   # the next "start" line often arrives in the same read as this "end" line: keep what follows it
    if ($e -match "BAUDTEST $b end\r?\n([\s\S]*)") { $carry = $Matches[1] } elseif ($e -match 'BAUDSWEEP done') { $carry = $e }
    $results += [pscustomobject]@{ Baud = $b; Good = $good; Bad = $bad; Missing = 200 - $good; Verdict = $(if ($good -eq 200 -and $bad -eq 0) { 'OK' } else { 'FAIL' }) }
  }
} finally { $sp.BaudRate = 115200; $sp.Close() }
$txt = ($results | Format-Table -AutoSize | Out-String)
$txt
if ($Out) { $txt | Set-Content -Encoding utf8 $Out }
