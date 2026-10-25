# Phase 7b step 1: does the DAP-Link virtual COM port pass the PC-side line format (parity) to UART0 and keep a PC write contiguous? (docs/phase7b_plan.md, docs/phase7b_dlcheck.md)
# Talks to the running rtutap_sniff firmware ('D' key). Writes nothing to the board. UART0 runs 9600 8E1 during the check; the PC port is set to Even / None / Odd in turn.
#   .\scripts\dlcheck.ps1 [-Port COM17] [-Out dlcheck_result.txt]
param([string]$Port = 'COM17', [string]$Out = '')
$sp = New-Object System.IO.Ports.SerialPort $Port, 115200, 'None', 8, 'One'
$sp.ReadTimeout = 200; $sp.DtrEnable = $false; $sp.RtsEnable = $false; $sp.ReadBufferSize = 1MB
try { $sp.Open() } catch { "Cannot open ${Port}: $($_.Exception.Message)"; exit 2 }
function Read-Until([string]$pat, [int]$ms) {
  $sw = [Diagnostics.Stopwatch]::StartNew(); $acc = ''
  while ($sw.ElapsedMilliseconds -lt $ms) { try { $acc += $sp.ReadExisting() } catch {}; if ($acc -match $pat) { break }; Start-Sleep -Milliseconds 20 }
  $acc
}
$report = New-Object System.Collections.ArrayList
try {
  $sp.DiscardInBuffer(); $sp.Write('D')
  $s = Read-Until 'DLCHECK start' 30000
  if ($s -notmatch 'DLCHECK start') { 'no DLCHECK start from the firmware (needs the Phase 7b step 1 build; it handles the key between phases, wait up to ~30 s)'; return }
  $sp.BaudRate = 9600; $sp.Parity = 'Even'; $sp.DiscardInBuffer(); Start-Sleep -Milliseconds 400
  # (parity, length, count)
  $plan = @()
  foreach ($par in 'Even', 'None', 'Odd') { foreach ($lc in @(@(8,10), @(25,5), @(64,5), @(65,3), @(128,3), @(256,2))) { $plan += ,@($par, $lc[0], $lc[1]) } }
  $rnd = New-Object System.Random 12345
  $cur = ''
  foreach ($p in $plan) {
    if ($p[0] -ne $cur) { $sp.Parity = $p[0]; $cur = $p[0]; Start-Sleep -Milliseconds 400 }
    for ($i = 0; $i -lt $p[2]; $i++) {
      $b = New-Object byte[] $p[1]; $rnd.NextBytes($b)
      $sp.Write($b, 0, $b.Length)
      Start-Sleep -Milliseconds ([int]($p[1] * 1.2 + 120))
    }
  }
  # bus -> PC direction at 8E1: the firmware sends 2 x 256 bytes 0..255
  $sp.Parity = 'Even'; Start-Sleep -Milliseconds 400; $sp.DiscardInBuffer()
  $sp.Write('P'); $got = New-Object System.Collections.Generic.List[byte]
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.ElapsedMilliseconds -lt 8000 -and $got.Count -lt 512) { $n = $sp.BytesToRead; if ($n -gt 0) { $buf = New-Object byte[] $n; $null = $sp.Read($buf, 0, $n); $got.AddRange($buf) } else { Start-Sleep -Milliseconds 20 } }
  $bad = 0; for ($i = 0; $i -lt [Math]::Min(512, $got.Count); $i++) { if ($got[$i] -ne ($i % 256)) { $bad++ } }
  [void]$report.Add("bus -> PC at 9600 8E1: received $($got.Count) of 512 bytes, $bad wrong")
  Start-Sleep -Milliseconds 300
  $sp.Write('Q'); Start-Sleep -Milliseconds 300
  $sp.BaudRate = 115200; $sp.Parity = 'None'; $sp.DiscardInBuffer()
  $t = Read-Until 'DLCHECK done' 40000
  $rows = @($t -split "`r?`n" | Where-Object { $_ -match '^DL \d+ ' } | ForEach-Object { $f = $_.Trim() -split ' '; [pscustomobject]@{ Idx = [int]$f[1]; N = [int]$f[2]; PE = [int]$f[3]; FE = [int]$f[4]; BE = [int]$f[5]; OE = [int]$f[6]; MaxGapUs = [int]$f[7]; Gap2ms = [int]$f[8]; Gap4ms = [int]$f[9] } })
  if ($rows.Count -ne $plan.Count -and $rows.Count -ne ($plan | ForEach-Object { $_[2] } | Measure-Object -Sum).Sum) { [void]$report.Add("note: $($rows.Count) frame records for $(($plan | ForEach-Object { $_[2] } | Measure-Object -Sum).Sum) frames sent") }
  $k = 0
  foreach ($p in $plan) {
    $sel = @(); for ($i = 0; $i -lt $p[2] -and $k -lt $rows.Count; $i++) { $sel += $rows[$k]; $k++ }
    if ($sel.Count) {
      [void]$report.Add(("PC {0,-4} len {1,3} x{2,2}: bytes ok {3}/{4}, parity err {5}, framing err {6}, overrun {7}, max byte gap {8} us, gaps>2ms {9}, gaps>=4ms {10}" -f $p[0], $p[1], $p[2],
        (($sel | Where-Object { $_.N -eq $p[1] }).Count), $sel.Count, ($sel | Measure-Object PE -Sum).Sum, ($sel | Measure-Object FE -Sum).Sum, ($sel | Measure-Object OE -Sum).Sum,
        ($sel | Measure-Object MaxGapUs -Maximum).Maximum, ($sel | Measure-Object Gap2ms -Sum).Sum, ($sel | Measure-Object Gap4ms -Sum).Sum))
    }
  }
} finally { $sp.BaudRate = 115200; $sp.Parity = 'None'; $sp.Close() }
$txt = $report -join "`n"
$txt
if ($Out) { $txt | Set-Content -Encoding utf8 $Out }
