# Open the probe's virtual COM port FIRST (so the first lines are not lost), run the CPU with OpenOCD `reset run`,
# then print what arrives on the UART. Does not write flash or option bytes.
param(
  [string]$Port = 'COM17',
  [int]$Baud = 115200,
  [int]$Seconds = 8,
  [int]$SpeedKHz = 4000,
  [switch]$NoReset          # only listen (e.g. after a power-cycle)
)
$pioDir = Join-Path $env:USERPROFILE '.platformio'
$oo     = Join-Path $pioDir 'packages\tool-agrv_openocd'
$etc    = Join-Path $pioDir 'platforms\AgRV\etc'
$sp = New-Object System.IO.Ports.SerialPort $Port, $Baud, 'None', 8, 'One'
$sp.ReadTimeout = 500; $sp.DtrEnable = $false; $sp.RtsEnable = $false
try { $sp.Open() } catch { "Cannot open ${Port}: $($_.Exception.Message)"; exit 2 }
if (-not $NoReset) {
  $a = @('-s',$etc,'-s',"$oo\share\openocd\scripts",
         '-c','variable ADAPTER cmsis-dap','-c',"variable ADAPTER_SPEED $SpeedKHz",'-c','variable AGRV_PROGRESS 0',
         '-f','agrv2k.cfg','-c','reset run','-c','shutdown')
  $out = & "$oo\bin\openocd.exe" @a 2>&1 | ForEach-Object { "$_" }
  if ($LASTEXITCODE -ne 0) { $out | Select-String -Pattern 'Error|error' | Select-Object -First 5; $sp.Close(); "openocd failed (exit $LASTEXITCODE)"; exit 1 }
  "openocd: reset run OK"
}
$sw = [Diagnostics.Stopwatch]::StartNew(); $buf = New-Object System.Text.StringBuilder
while ($sw.Elapsed.TotalSeconds -lt $Seconds) { try { $null = $buf.Append($sp.ReadExisting()) } catch {}; Start-Sleep -Milliseconds 200 }
$sp.Close()
"--- {0} chars from {1} @ {2}:" -f $buf.Length, $Port, $Baud
$buf.ToString()
