# Phase 7a: copy the rtl/ modules rtutap_core needs into logic/ and run the ag32-build-flash skill script. NO board access unless -Flash is given.
#   .\platform\ag32\rtutap_sniff\build.ps1 [-Logic] [-Flash]      (-Logic: rebuild the FPGA logic, -Flash: WRITES THE BOARD via the skill, narrow pio -t logic exception)
param([switch]$Logic, [switch]$Flash)
$ErrorActionPreference = 'Stop'
$here  = $PSScriptRoot
$root  = (Resolve-Path (Join-Path $here '..\..\..')).Path
$skill = Join-Path $root '.claude\skills\ag32-build-flash\build_flash.ps1'
$mods  = @('baud_gen', 'uart_rx', 'uart_tx', 'crc16_modbus', 'timestamp', 'frame_detector', 'auto_de', 'tx_path', 'event_fifo', 'regs', 'mode_ctrl', 'rtutap_core')
foreach ($m in $mods) { Copy-Item (Join-Path $root "rtl\$m.v") (Join-Path $here 'logic') }
Push-Location $root
try { & $skill -Project 'platform\ag32\rtutap_sniff' -Logic:$Logic -Flash:$Flash } finally { Pop-Location }
