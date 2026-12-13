# pc-send: write a base64-encoded .tar.gz of a file or folder to stdout.
# Mac:  ssh <host> pc-send "'C:\some path'" | base64 -d | tar -xzf - -C <dest>
param([string]$Path)
. "$PSScriptRoot\common.ps1"
if (-not $Path) { Fail "usage: pc-send <file or folder>" 2 }
if (-not (Test-Path -LiteralPath $Path)) { Fail "pc-send: not found: $Path" 2 }
$item = Get-Item -LiteralPath $Path
$tmp = New-TempPath 'pc-send' '.tgz'
try {
  if ($item.PSIsContainer) { Invoke-Tar @('-czf', $tmp, '-C', $item.FullName, '.') } else { Invoke-Tar @('-czf', $tmp, '-C', $item.DirectoryName, $item.Name) }
  $stdout = [Console]::OpenStandardOutput()
  $enc = New-Object Security.Cryptography.CryptoStream($stdout, (New-Object Security.Cryptography.ToBase64Transform), [Security.Cryptography.CryptoStreamMode]::Write)
  $src = [IO.File]::OpenRead($tmp)
  try { $src.CopyTo($enc); $enc.FlushFinalBlock() } finally { $src.Dispose(); $enc.Dispose() }
} finally { Remove-IfPresent $tmp }
