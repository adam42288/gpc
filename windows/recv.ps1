# pc-recv: receive a base64-encoded .tar.gz on stdin and unpack it into a folder (created if missing).
# Mac:  COPYFILE_DISABLE=1 tar --no-xattrs -czf - -C <src> . | base64 | ssh <host> pc-recv "'C:\dest path'" [sha256]
# For anything over a few MB, scp is faster:  scp file "<host>:C:/path/file"
param([string]$Dest, [string]$Sha256)
. "$PSScriptRoot\common.ps1"
if (-not $Dest) { Fail "usage: pc-recv <destination folder> [sha256-of-tgz]   (archive on stdin, base64)" 2 }
$tmp = New-TempPath 'pc-recv' '.tgz'
try {
  Read-StdinBase64ToFile $tmp
  $h = (Get-FileHash -LiteralPath $tmp).Hash.ToLower()
  if ($Sha256 -and $h -ne $Sha256.ToLower()) { Fail "pc-recv: SHA-256 mismatch: got $h, expected $Sha256" 3 }
  New-Item -ItemType Directory -Force -Path $Dest | Out-Null
  Invoke-Tar @('-xzf', $tmp, '-C', $Dest)
  "received {0:N1} MB, sha256 {1}, {2} files now under {3}" -f ((Get-Item -LiteralPath $tmp).Length / 1MB), $h, (Get-ChildItem -LiteralPath $Dest -Recurse -File).Count, $Dest
} finally { Remove-IfPresent $tmp }
