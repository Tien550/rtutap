# Generates logic/bram_probe_ip.v for one memory configuration (build-only trial, see run_bram.ps1).
# usage: gen_ip.ps1 -D1 256 -W1 36 [-D2 256 -W2 8]      (D2 = 0: no second memory)
param([int]$D1 = 256, [int]$W1 = 36, [int]$D2 = 0, [int]$W2 = 8)
$ip = Join-Path $PSScriptRoot 'logic\bram_probe_ip.v'
$tpl = Get-Content (Join-Path $PSScriptRoot 'bram_probe_ip.v.tpl') -Raw
$tpl = $tpl -replace '@D1@', $D1 -replace '@W1@', $W1 -replace '@D2@', $D2 -replace '@W2@', $W2
$tpl | Set-Content $ip -NoNewline
