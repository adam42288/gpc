# gpc

Run scripts on, and copy files to and from, Windows and Linux PCs from a Mac, without nested-quoting headaches.

```sh
gpc desktop run - <<'PS'
Get-Process Starfield | Select-Object Name, CPU
PS
gpc linuxbox run ./check-gpu.sh -- --verbose
gpc desktop put ./my-mod "C:/Games/Starfield/Data/SFSE/Plugins/my-mod"
gpc handheld get "C:/Users/Me/Documents/logs" ./logs
gpc desktop where
```

- **run:** Windows scripts are PowerShell. The script and its arguments travel base64-encoded on stdin to a small helper (`pc-run`), so quotes of any kind and usernames with spaces survive. Linux scripts go to `bash -se`. Output streams as it happens, and the exit code is the remote script's own.
- **put / get:** scp, then the SHA-256 of every file is compared on both ends (exit 3 on any difference). Both refuse an existing destination instead of merging into it.
- **Several addresses per host:** each host lists addresses in order (wired, then Wi-Fi, say). gpc probes them, then pins ssh and scp to the first one that answers.

**Client: macOS only.** gpc and the example config use the macOS `nc -G` and `ping -t` flags (on Linux, `ping -t` sets the TTL and most `nc` builds have no `-G`). Python 3.9+, standard library only.

**Remotes:** Windows needs OpenSSH Server and the built-in `tar` (Windows 10 1803 or later). Linux needs bash and coreutils 8.30+ (`sha256sum --zero`).

## Install

1. Put `gpc.py` on your PATH as `gpc` (e.g. `ln -s "$PWD/gpc.py" ~/.local/bin/gpc`).
2. Copy `ssh-config.example` to `~/.ssh/config.d/gpc`, fill in your hosts, and add `Include config.d/gpc` at the **top** of `~/.ssh/config` (after a `Host` block it would only apply inside that block). Set up key-based SSH.
3. **Windows hosts:**
   - Install OpenSSH Server and make PowerShell its shell (admin PowerShell): `New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell -Value 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -PropertyType String -Force`. The default is cmd.exe, and gpc's remote commands are PowerShell.
   - Copy `windows\*.ps1` to the host and run `powershell -NoProfile -ExecutionPolicy Bypass -File <dir>\install.ps1`. It installs `pc-run`, `pc-recv` and `pc-send` into `%LOCALAPPDATA%\gpc\bin` (or a folder you pass) and adds that folder to the user PATH.

## Config

gpc reads `# gpc-host <host> <windows|linux> <nc|ping> <ip>...` comment lines from the SSH config: the OS, how to probe, and the addresses in order. Plain `ssh`/`scp` use the normal `Match`/`Host` lines beside them. On every run gpc checks that the two agree and stops with the file and line number if they drift. A duplicate or malformed `gpc-host` line, an `Include`, or an invalid address also stops it.

Use `GPC_SSH_CONFIG=<file>` to point gpc (and the ssh/scp it runs, via `-F`) at another config.

Probe with `ping` for hosts whose OpenSSH uses PerSourcePenalties: it penalizes clients that connect without authenticating, which is what `nc -z` does.

## Exit codes

| Code | Meaning |
|---|---|
| the script's own | `run` |
| 2 | usage error, missing path, or destination already exists |
| 3 | checksum mismatch |
| 4 | no address answered (the message lists every address tried) |
| 5 | unexpected output from a remote check |
| 255 | ssh failed, or the script itself exited 255 (gpc says so on stderr) |
| other | ssh's or scp's own exit code (`put`/`get`) |

## Gotchas

- With PowerShell as OpenSSH's DefaultShell, commands run through `powershell -Command`, which only returns 0 or 1. gpc appends `; exit $LASTEXITCODE` to get the real code.
- Remote scripts stop at the first error: `pc-run` sets `$ErrorActionPreference = 'Stop'` (a non-terminating error ends the script with exit 1), and Linux scripts run under `bash -se`. Add `-ErrorAction SilentlyContinue` or `|| true` where a failure is expected.
- Every ssh and scp call re-runs the `Match ... exec` probes. When an earlier address is down, each connection waits for its probe to time out (2 s with `nc -G 2`), and a `put` makes about four connections.
- Windows output ends lines with CRLF: strip `\r` before comparing text. gpc doesn't convert it, since `run` output can be binary.
- Scripts run inside `& { ... }`, so leading `#requires` and `using` lines are moved above the block. `param(...)` works as the script's first statement.
- Use a quoted heredoc (`<<'PS'`) so your Mac shell doesn't touch the script.
- macOS `tar` adds AppleDouble `._*` files unless you use `COPYFILE_DISABLE=1 tar --no-xattrs`. scp doesn't send them.
- `pc-recv`/`pc-send` (base64 tar.gz over stdin/stdout) are kept for setups without scp. gpc itself uses scp.

## License

MIT
