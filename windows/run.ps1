# pc-run: run a PowerShell script that arrives base64-encoded on stdin; extra arguments go to the script.
# Mac:  base64 <<'PS' | ssh <host> pc-run [args]   ...script...   PS
# Exit code: the script's own exit code, or 1 if it threw.
. "$PSScriptRoot\common.ps1"
$tmp = New-TempPath 'pc-run' '.b64'
try {
  Read-StdinBase64ToFile $tmp
  $code = [IO.File]::ReadAllText($tmp, [Text.Encoding]::UTF8)
} finally { Remove-IfPresent $tmp }
$global:LASTEXITCODE = 0
try {
  & ([scriptblock]::Create($code)) @args
  if ($LASTEXITCODE) { exit $LASTEXITCODE }
} catch { [Console]::Error.WriteLine("pc-run: $($_.Exception.Message)"); [Console]::Error.WriteLine($_.ScriptStackTrace); exit 1 }
