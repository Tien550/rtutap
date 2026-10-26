# Reads the self-test verdict state (vd_state, vd_t0) and the LED shadow (led_shadow = pin levels, active-low) of the RUNNING board through the debugger (halts the CPU for a few ms, writes nothing).
#   .\scripts\vd_probe.ps1 [-Count 1] [-IntervalMs 0]        (needs the ELF of the flashed firmware)
param([int]$Count = 1, [int]$IntervalMs = 0)
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$elf  = Join-Path $root 'platform\ag32\rtutap_sniff\.pio\build\debug\rtutap_sniff.elf'
$pioDir = Join-Path $env:USERPROFILE '.platformio'
$nm  = Join-Path $pioDir 'packages\toolchain-agrv\bin\riscv64-unknown-elf-nm.exe'
$oo  = Join-Path $pioDir 'packages\tool-agrv_openocd'
$etc = Join-Path $pioDir 'platforms\AgRV\etc'
$syms = & $nm $elf
function Addr([string]$name) { ('0x' + (($syms | Where-Object { $_ -match " $name$" } | Select-Object -First 1) -split ' ')[0]) }
$aVd = Addr 'vd_state'; $aT0 = Addr 'vd_t0'; $aLed = Addr 'led_shadow'
$cmds = @('-s',$etc,'-s',"$oo\share\openocd\scripts",'-c','variable ADAPTER cmsis-dap','-c','variable ADAPTER_SPEED 4000','-c','variable AGRV_PROGRESS 0','-f','agrv2k.cfg')
for ($i = 0; $i -lt $Count; $i++) {
  $a = $cmds + @('-c','halt','-c',"mdw $aVd 1",'-c',"mdw $aT0 1",'-c',"mdb $aLed 1",'-c','resume','-c','shutdown')
  $out = & "$oo\bin\openocd.exe" @a 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -match '^0x[0-9a-fA-F]+:' }
  "{0}: {1}" -f $i, ($out -join ' | ')
  if ($IntervalMs) { Start-Sleep -Milliseconds $IntervalMs }
}
