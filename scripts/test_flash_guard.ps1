# Self-check of the option-byte guard of the ag32-build-flash skill (Test-LogicFlashLog in build_flash.ps1). Does not touch the board.
#   .\scripts\test_flash_guard.ps1 [-Log platform\ag32\rtutap_sniff\build_logs\flash_logic.log]
# Expected: the real log PASSES; copies with an injected option-byte line, a Warn line, a near-miss banner, or without the 'wrote' line FAIL.
param([string]$Log = 'platform\ag32\rtutap_sniff\build_logs\flash_logic.log')
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$ast  = [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $root '.claude\skills\ag32-build-flash\build_flash.ps1'), [ref]$null, [ref]$null)
$fn   = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-LogicFlashLog' }, $true)
if (-not $fn) { throw 'Test-LogicFlashLog not found in build_flash.ps1' }
. ([scriptblock]::Create($fn.Extent.Text))
$lines = Get-Content (Join-Path $root $Log)
$fail = 0
function Check([string]$name, [string[]]$l, [bool]$expectPass) {
  $g = Test-LogicFlashLog $l
  $pass = [bool]$g.OkLine -and @($g.Odd).Count -eq 0
  $res = if ($pass -eq $expectPass) { 'OK  ' } else { $script:fail++; 'BAD ' }
  "{0} {1}: guard {2} (expected {3}){4}" -f $res, $name, $(if ($pass) { 'PASSES' } else { 'FAILS' }), $(if ($expectPass) { 'PASS' } else { 'FAIL' }), $(if (-not $pass -and @($g.Odd).Count) { "  [" + (@($g.Odd)[0]).Trim() + "]" } else { '' })
}
Check 'existing flash_logic.log'                       $lines $true
Check 'injected "option byte complement error"'        ($lines + 'option byte complement error') $false
Check 'injected "Warn : something new"'                ($lines + 'Warn : something new') $false
Check 'banner with a suffix (not the exact line)'      ($lines | ForEach-Object { if ($_ -like 'Verbose mode*') { $_ + ' please unlock' } else { $_ } }) $false
Check 'banner-like line starting with "Verbose mode"'  ($lines + 'Verbose mode: option bytes written') $false
Check 'log without the "wrote fpga configuration" line' ($lines | Where-Object { $_ -notmatch 'agrv wrote fpga configuration' }) $false
if ($fail) { "guard self-check FAILED ($fail)"; exit 1 } else { 'guard self-check: all cases as expected' }
