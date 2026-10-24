# Run a Makefile target in WSL Ubuntu from Windows:  .\scripts\wsl-make.ps1 test
param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $MakeArgs)
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path -replace '\\', '/'
$wslRepo = (wsl -d Ubuntu -- wslpath -a $repo).Trim()
wsl -d Ubuntu -- bash -lc "cd '$wslRepo' && make $($MakeArgs -join ' ')"
exit $LASTEXITCODE
