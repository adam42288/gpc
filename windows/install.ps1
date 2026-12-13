# Installs pc-run / pc-recv / pc-send from the files placed next to this script.
# Run on the Windows host:  powershell -NoProfile -ExecutionPolicy Bypass -File <dir>\install.ps1 [install folder]
param([string]$bin = "$env:LOCALAPPDATA\gpc\bin")
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $bin | Out-Null
foreach ($f in 'common.ps1', 'run.ps1', 'recv.ps1', 'send.ps1') { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination (Join-Path $bin $f) -Force }
foreach ($n in 'run', 'recv', 'send') {
  Set-Content -LiteralPath (Join-Path $bin "pc-$n.cmd") -Value "@powershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0$n.ps1`" %*" -Encoding ASCII
}
$cur = [string][Environment]::GetEnvironmentVariable('Path', 'User')  # null when the user has no PATH of their own
if (($cur -split ';') -notcontains $bin) { [Environment]::SetEnvironmentVariable('Path', (@($cur.TrimEnd(';'), $bin) | Where-Object { $_ }) -join ';', 'User'); "added $bin to the user PATH (new SSH sessions pick it up)" } else { "$bin already on the user PATH" }
Get-ChildItem -LiteralPath $bin | Select-Object Name, Length | Format-Table -AutoSize | Out-String
