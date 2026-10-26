# USB1 feasibility test (docs/usb1_feasibility.md): finds the trial's CDC port (VID_CAFE&PID_4001), reads the "alive" lines, checks the echo of random data and measures the echo throughput.
# Needs the trial firmware (platform/ag32/trial/ag32_usb_cdc) running and USB1 plugged in. Does not touch drivers or the board.
#   .\scripts\usb1_test.ps1 [-Bytes 262144] [-Block 64]
param([int]$Bytes = 262144, [int]$Block = 64)
$dev = Get-CimInstance Win32_PnPEntity | Where-Object { $_.PNPDeviceID -like 'USB\VID_CAFE&PID_4001*' -and $_.Name -match 'COM\d+' } | Select-Object -First 1
if (-not $dev) { 'trial CDC port (VID_CAFE&PID_4001) not found'; exit 2 }
$null = $dev.Name -match '\((COM\d+)\)'; $port = $Matches[1]
"found: $($dev.Name)  [$($dev.PNPDeviceID)]  driver service: $($dev.Service)  status: $($dev.Status)"
$sp = New-Object System.IO.Ports.SerialPort $port, 115200, 'None', 8, 'One'
$sp.ReadBufferSize = 1MB; $sp.WriteBufferSize = 64KB; $sp.DtrEnable = $true; $sp.RtsEnable = $true; $sp.ReadTimeout = 500
try { $sp.Open() } catch { "cannot open ${port}: $($_.Exception.Message)"; exit 2 }
try {
  # 1) the board's once-per-second line (proves board -> PC)
  $sw = [Diagnostics.Stopwatch]::StartNew(); $acc = ''
  while ($sw.Elapsed.TotalSeconds -lt 3.5) { try { $acc += $sp.ReadExisting() } catch {}; Start-Sleep -Milliseconds 50 }
  $alive = [regex]::Matches($acc, 'RTUtap USB trial alive (\d+)').Count
  "board -> PC: $alive 'alive' lines in 3.5 s (DTR/RTS set by the port open)"
  # 2) echo of random data, block by block (PC -> board -> PC), compared byte by byte
  $rnd = New-Object System.Random 42; $bad = 0; $total = 0
  $sp.DiscardInBuffer()
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $buf = New-Object byte[] $Block; $back = New-Object byte[] $Block
  while ($total -lt $Bytes) {
    $rnd.NextBytes($buf); $sp.Write($buf, 0, $Block)
    $got = 0; $t = [Diagnostics.Stopwatch]::StartNew()
    while ($got -lt $Block -and $t.ElapsedMilliseconds -lt 2000) { $n = $sp.BytesToRead; if ($n -gt 0) { $n = [Math]::Min($n, $Block - $got); $null = $sp.Read($back, $got, $n); $got += $n } }
    if ($got -ne $Block) { "timeout after $total bytes (got $got of $Block)"; $bad++; break }
    for ($i = 0; $i -lt $Block; $i++) { if ($back[$i] -ne $buf[$i]) { $bad++ } }
    $total += $Block
  }
  $sec = $sw.Elapsed.TotalSeconds
  "echo test: $total bytes in $([Math]::Round($sec,2)) s with $Block-byte round trips = $([Math]::Round($total / $sec / 1000,1)) kB/s each way, byte errors/timeouts: $bad"
  # 3) streaming: write 64 KB in chunks WITHOUT waiting for each echo, but read whatever has come back between the chunks (a blocking write of everything with nobody reading the echo deadlocks:
  #    the board stops reading when its echo FIFO is full)
  $big = New-Object byte[] 65536; $rnd.NextBytes($big)
  $sp.DiscardInBuffer(); $sw = [Diagnostics.Stopwatch]::StartNew()
  $rx = New-Object byte[] $big.Length; $got = 0; $sent = 0; $chunk = 512
  while (($got -lt $big.Length) -and $sw.ElapsedMilliseconds -lt 20000) {
    if ($sent -lt $big.Length) { $sp.Write($big, $sent, $chunk); $sent += $chunk }
    $n = $sp.BytesToRead; if ($n -gt 0) { $n = [Math]::Min($n, $big.Length - $got); $null = $sp.Read($rx, $got, $n); $got += $n }
  }
  $mis = 0; for ($i = 0; $i -lt $got; $i++) { if ($rx[$i] -ne $big[$i]) { $mis++ } }
  "streaming echo: wrote $sent bytes in 512-byte chunks, got back $got in $([Math]::Round($sw.Elapsed.TotalSeconds,2)) s ($([Math]::Round($got / $sw.Elapsed.TotalSeconds / 1000,1)) kB/s each way), mismatches $mis"} finally { $sp.Close() }
