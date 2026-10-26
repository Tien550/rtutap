# Reads the firmware's diagnostic counters `rt_diag` (main.c) from the RUNNING board through the debugger: halts the CPU for a few ms, reads RAM, resumes. Writes nothing to flash or option bytes.
# Works in every mode, in particular in ADAPTER (which prints nothing) without touching the switches. Needs the ELF of the flashed firmware (.pio\build\debug\rtutap_sniff.elf).
#   .\scripts\read_diag.ps1 [-Json]
param([switch]$Json)
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$elf  = Join-Path $root 'platform\ag32\rtutap_sniff\.pio\build\debug\rtutap_sniff.elf'
$pioDir = Join-Path $env:USERPROFILE '.platformio'
$nm  = Join-Path $pioDir 'packages\toolchain-agrv\bin\riscv64-unknown-elf-nm.exe'
$oo  = Join-Path $pioDir 'packages\tool-agrv_openocd'
$etc = Join-Path $pioDir 'platforms\AgRV\etc'
$line = & $nm $elf | Where-Object { $_ -match ' rt_diag$' } | Select-Object -First 1
if (-not $line) { 'rt_diag not found in the ELF'; exit 2 }
$addr = '0x' + ($line -split ' ')[0]
$names = 'magic','pc_bytes','pc_frames','frames_tx','frames_dropped','bytes_dropped','tx_done','tx_done_bad','last_tx_done_flags','bytes_to_pc','uart_pe','uart_fe','uart_be','uart_oe','st_tx_overflow','st_tx_wr_rejected','st_tx_mode_rejected','st_ev_overflow','mode_changes','loops','lc_changes','lc_rejected_events','usb_refused_bytes','uf_frames','uf_stalls','uf_discarded_frames','usb_mounts','usb_umounts','usb_opens','console_dropped','cfg_changes','log_dropped'
$a = @('-s',$etc,'-s',"$oo\share\openocd\scripts",'-c','variable ADAPTER cmsis-dap','-c','variable ADAPTER_SPEED 4000','-c','variable AGRV_PROGRESS 0','-f','agrv2k.cfg',
       '-c','halt','-c',"mdw $addr $($names.Count)",'-c','resume','-c','shutdown')
$out = & "$oo\bin\openocd.exe" @a 2>&1 | ForEach-Object { "$_" }
$vals = @()
foreach ($l in $out) { if ($l -match '^0x[0-9a-fA-F]+:\s+((?:[0-9a-fA-F]{8}\s*)+)$') { $vals += ($Matches[1].Trim() -split '\s+') | ForEach-Object { [Convert]::ToUInt32($_, 16) } } }
if ($vals.Count -lt $names.Count) { $out | Select-Object -Last 8; 'could not read rt_diag'; exit 1 }
if ($vals[0] -ne 0x44494147) { "magic mismatch: $('{0:X8}' -f $vals[0]) (ELF and flashed firmware differ?)"; exit 1 }
$o = [ordered]@{}; for ($i = 1; $i -lt $names.Count; $i++) { $o[$names[$i]] = $vals[$i] }
if ($Json) { $o | ConvertTo-Json } else { $o.GetEnumerator() | ForEach-Object { '{0,-22} {1}' -f $_.Key, $_.Value } }
