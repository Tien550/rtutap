# Phase 7b board check of one mode on COM17 (the mode is chosen by the hardware switches PIN_22:PIN_21 — move them first; docs/hw_test.md section 6). Writes nothing to the board.
#   .\scripts\mode_check.ps1 -Mode SNIFF|LOOPBACK|ADAPTER [-Port COM17] [-Log mode.log] [-Seconds 8]
# SNIFF    : 115200 8N1. Resets nothing: reads what the firmware prints, sends '?' (status), then junk bytes that must not change anything; shows the log.
# LOOPBACK : 115200 8N1. Sends 'T' (self-test) and waits for the "SELFTEST PASS|FAIL" verdict; the log goes through scripts/check_selftest.py.
# ADAPTER  : 9600 8E1 raw. Sends a Modbus request (01 03 00 00 00 01 84 0A) in one write and prints every byte that comes back within -Seconds (a slave/bus partner is needed to get a response;
#            with nothing on the bus, silence is the expected result: no text output at all in this mode).
param([Parameter(Mandatory = $true)][ValidateSet('SNIFF', 'LOOPBACK', 'ADAPTER')][string]$Mode, [string]$Port = 'COM17', [string]$Log = '', [int]$Seconds = 8)
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($Mode -eq 'ADAPTER') { $sp = New-Object System.IO.Ports.SerialPort $Port, 9600, 'Even', 8, 'One' } else { $sp = New-Object System.IO.Ports.SerialPort $Port, 115200, 'None', 8, 'One' }
$sp.ReadTimeout = 200; $sp.DtrEnable = $false; $sp.RtsEnable = $false; $sp.ReadBufferSize = 1MB
try { $sp.Open() } catch { "Cannot open ${Port}: $($_.Exception.Message)"; exit 2 }
function Read-For([int]$ms, [string]$stopPattern = '') {
  $sw = [Diagnostics.Stopwatch]::StartNew(); $acc = ''
  while ($sw.ElapsedMilliseconds -lt $ms) { try { $acc += $sp.ReadExisting() } catch {}; if ($stopPattern -and $acc -match $stopPattern) { break }; Start-Sleep -Milliseconds 25 }
  $acc
}
$rc = 0
try {
  $sp.DiscardInBuffer()
  if ($Mode -eq 'SNIFF') {
    $out = Read-For 1500
    $sp.Write('?'); $out += Read-For 1500 'console_dropped_lines'
    $sp.Write([byte[]](0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A), 0, 8); $sp.Write('TBLD'); $out += Read-For 1500
    $out += "`n"
    $out
    if ($out -notmatch 'applied mode=0') { 'FAIL: the status line does not show the SNIFF mode (switch at 11?)'; $rc = 1 }
    if ($out -match 'SELFTEST|LEDTEST|BAUDSWEEP|DLCHECK') { 'FAIL: SNIFF reacted to bytes from the PC'; $rc = 1 }
  } elseif ($Mode -eq 'LOOPBACK') {
    $null = Read-For 800
    $sp.Write('T'); $out = Read-For 15000 'SELFTEST (PASS|FAIL)'
    $out += Read-For 300
    $out
    if ($Log) { "RTUtap AG32 firmware (Phase 7b) log fragment`n" + $out | Set-Content -Encoding utf8 $Log; python (Join-Path $root 'scripts\check_selftest.py') $Log; $rc = $LASTEXITCODE }
    elseif ($out -notmatch 'SELFTEST PASS') { 'FAIL: no SELFTEST PASS'; $rc = 1 }
  } else {
    $junk = Read-For 500
    "bytes before the request: $($junk.Length)"
    $sp.Write([byte[]](0x01, 0x03, 0x00, 0x00, 0x00, 0x01, 0x84, 0x0A), 0, 8)
    $got = New-Object System.Collections.Generic.List[byte]
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($sw.Elapsed.TotalSeconds -lt $Seconds) { $n = $sp.BytesToRead; if ($n -gt 0) { $b = New-Object byte[] $n; $null = $sp.Read($b, 0, $n); $got.AddRange($b) } else { Start-Sleep -Milliseconds 20 } }
    "bytes received after the request ($Seconds s): $($got.Count)"
    if ($got.Count) { ($got | ForEach-Object { '{0:X2}' -f $_ }) -join ' ' }
  }
} finally { $sp.Close() }
exit $rc
