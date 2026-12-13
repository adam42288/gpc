# Shared by pc-run / pc-recv / pc-send. Dot-sourced: sets UTF-8 console output, stop-on-error and no progress records.
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # stops CLIXML progress records leaking into SSH stderr

function Fail([string]$Message, [int]$Code = 1) { [Console]::Error.WriteLine($Message); exit $Code }

# Decode base64 arriving on stdin straight into a file (streamed; whitespace/newlines are ignored).
function Read-StdinBase64ToFile([string]$Path) {
  $transform = New-Object Security.Cryptography.FromBase64Transform([Security.Cryptography.FromBase64TransformMode]::IgnoreWhiteSpaces)
  $in = New-Object Security.Cryptography.CryptoStream([Console]::OpenStandardInput(), $transform, [Security.Cryptography.CryptoStreamMode]::Read)
  $out = [IO.File]::Create($Path)
  try { $in.CopyTo($out) } finally { $out.Dispose(); $in.Dispose() }
}

function New-TempPath([string]$Prefix, [string]$Ext) { Join-Path $env:TEMP ("$Prefix-" + [guid]::NewGuid().ToString('N') + $Ext) }

function Remove-IfPresent([string]$Path) { if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path } }

function Invoke-Tar([string[]]$TarArgs) {
  & tar @TarArgs
  if ($LASTEXITCODE) { Fail "tar $($TarArgs -join ' ') failed with exit code $LASTEXITCODE" $LASTEXITCODE }
}
