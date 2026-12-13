#!/usr/bin/env -S python3 -I
"""gpc: run scripts on and copy files to/from your Windows and Linux PCs from a Mac.

usage:
  gpc <host> run <script|-> [-- args...]   run a PowerShell (Windows) or bash (Linux) script; '-' reads stdin
  gpc <host> put <local> <remote>          copy a file or folder to the host, then compare SHA-256 of every file
  gpc <host> get <remote> <local>          copy a file or folder from the host, then compare SHA-256 of every file
  gpc <host> where                         show which address answers

Hosts, their OS and their addresses come from `# gpc-host <host> <windows|linux> <nc|ping> <ip>...` lines in the SSH config
(~/.ssh/config.d/gpc, or the file named by GPC_SSH_CONFIG, which ssh and scp then also use via -F).
Windows scripts and their arguments go base64 over stdin to pc-run, so nothing is quoted on a command line; Linux
scripts go to `bash -se`. Files always go by scp, pinned to the probed address.

Exit status: the remote script's own exit code for `run`; 2 = usage, missing path or destination already exists;
3 = checksum mismatch; 4 = no address answered (the message lists every address tried); 5 = unexpected remote output;
otherwise the ssh/scp exit code.
"""
import base64
import enum
import fnmatch
import hashlib
import ipaddress
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

DEFAULT_CONFIG = Path('~/.ssh/config.d/gpc').expanduser()
HOST_LINE = re.compile(r'\s*#\s*gpc-host\b(.*)')
IPV4 = re.compile(r'\b\d{1,3}(?:\.\d{1,3}){3}\b')
PROBE_WORD = {'nc': 'nc', 'ping': 'ping'}  # the command a Match exec probe must run for each probe type


class OS(enum.Enum):
    WINDOWS = 'windows'
    LINUX = 'linux'


class GpcError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


@dataclass
class Host:
    name: str
    os: OS
    probe: str
    addresses: list[str]
    line: int
    ip: Optional[str] = None


def override_config() -> Optional[Path]:
    """The config named by GPC_SSH_CONFIG, or None to use DEFAULT_CONFIG through ~/.ssh/config."""
    value = os.environ.get('GPC_SSH_CONFIG')
    return Path(value).expanduser() if value else None


def config_path() -> Path:
    return override_config() or DEFAULT_CONFIG


def ssh_base() -> list[str]:
    """Options shared by every ssh/scp call: an override config replaces ~/.ssh/config entirely."""
    override = override_config()
    return ['-F', str(override)] if override else []


def read_text(path: Path) -> str:
    try:
        return utf8(path.read_bytes(), str(path), 2)
    except OSError as e:
        raise GpcError(f'cannot read {path}: {e.strerror}', 2)


def utf8(data: bytes, what: str, code: int) -> str:
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError as e:
        raise GpcError(f'{what} is not valid UTF-8: {e}', code)


def is_ipv4(text: str) -> bool:
    try:
        ipaddress.IPv4Address(text)
        return True
    except ValueError:
        return False


def load_hosts() -> dict[str, Host]:
    cfg = config_path()
    lines = read_text(cfg).splitlines()
    hosts: dict[str, Host] = {}
    usage = '"# gpc-host <host> <windows|linux> <nc|ping> <ip>..."'
    for n, line in enumerate(lines, 1):
        m = HOST_LINE.match(line)
        if not m:
            continue
        try:
            fields = shlex.split(m.group(1))
        except ValueError as e:
            raise GpcError(f'{cfg}:{n}: {e}: {line.strip()}', 2)
        if (len(fields) < 4 or fields[1] not in ('windows', 'linux') or fields[2] not in PROBE_WORD
                or not all(is_ipv4(a) for a in fields[3:])):
            raise GpcError(f'{cfg}:{n}: expected {usage}, got: {line.strip()}', 2)
        if fields[0] in hosts:
            raise GpcError(f'{cfg}:{n}: host {fields[0]!r} is defined twice (first on line {hosts[fields[0]].line})', 2)
        hosts[fields[0]] = Host(fields[0], OS(fields[1]), fields[2], fields[3:], n)
    if not hosts:
        raise GpcError(f'no {usage} lines in {cfg}', 2)
    check_ssh_lines(cfg, lines, hosts)
    return hosts


def check_ssh_lines(cfg: Path, lines: list[str], hosts: dict[str, Host]):
    """Fail loudly when the Match/Host lines plain ssh uses drift from the gpc-host lines.

    Expected per host: one `Match originalhost <host> exec "<probe> <ip> ..."` + `HostName <ip>` pair for each address
    but the last, in order, then `Host <host>` with `HostName <last address>`.
    """
    seen: dict[str, list[tuple[str, str, int]]] = {h: [] for h in hosts}  # (probe ip, hostname, line)
    exact_match = re.compile(r'\s*Match\s+originalhost\s+(\S+)\s+exec\s+"([^"]*)"\s*$', re.I)
    section = None  # (own host or None, probe ip or None, probe command, line, gpc hosts the block can apply to)
    for n, line in enumerate(lines, 1):
        words = line.split()
        if not words or words[0].startswith('#'):
            continue
        key = words[0].lower()
        if key == 'include':
            raise GpcError(f'{cfg}:{n}: Include is not allowed in this file; gpc cannot check what it adds', 2)
        if key in ('match', 'host'):
            m = exact_match.match(line) if key == 'match' else None
            if m and m.group(1) in hosts:
                ips = IPV4.findall(m.group(2))
                if len(ips) != 1:
                    raise GpcError(f'{cfg}:{n}: Match exec probe for {m.group(1)} must name exactly one address', 2)
                section = (m.group(1), ips[0], m.group(2), n, {m.group(1)})
            elif key == 'host' and len(words) == 2 and words[1] in hosts:
                section = (words[1], None, '', n, {words[1]})
            else:
                section = (None, None, '', n, block_applies_to(cfg, n, line, hosts))
        elif key == 'hostname':
            if section is None:
                raise GpcError(f'{cfg}:{n}: HostName at the top of the file applies to every host', 2)
            own, probe_ip, probe_cmd, start_line, applies = section
            if own is None:
                if applies:
                    raise GpcError(f'{cfg}:{n}: HostName in the block on line {start_line}, which can apply to '
                                   f'{", ".join(sorted(applies))} but is not that host\'s own Match or Host block', 2)
                continue
            seen[own].append((probe_ip, words[1], start_line))
            if probe_ip and shlex.split(probe_cmd)[:1] != [PROBE_WORD[hosts[own].probe]]:
                raise GpcError(f'{cfg}:{start_line}: {own} probes with {hosts[own].probe} on its gpc-host line '
                               f'(line {hosts[own].line}) but this Match exec uses something else', 2)
    for name, host in hosts.items():
        expected = [(ip, ip) for ip in host.addresses[:-1]] + [(None, host.addresses[-1])]
        got = [(probe, hn) for probe, hn, _ in seen[name]]
        if got != expected:
            raise GpcError(f'{cfg}:{host.line}: the ssh lines for {name} don\'t match its gpc-host addresses '
                           f'{" ".join(host.addresses)}: expected Match probes {host.addresses[:-1]} then Host HostName '
                           f'{host.addresses[-1]}, found {got}', 2)


def patterns_match(name: str, patterns: list[str]) -> bool:
    """ssh pattern-list semantics (case-insensitive, as ssh lowercases both): some positive pattern matches and no negated one does."""
    hit = False
    for pat in patterns:
        if pat.startswith('!'):
            if fnmatch.fnmatchcase(name.lower(), pat[1:].lower()):
                return False
        elif fnmatch.fnmatchcase(name.lower(), pat.lower()):
            hit = True
    return hit


def block_applies_to(cfg: Path, n: int, line: str, hosts: dict[str, Host]) -> set[str]:
    """The gpc hosts a non-own Host or Match block could apply to (other Match criteria are assumed to pass)."""
    try:
        words = shlex.split(line)
    except ValueError as e:
        raise GpcError(f'{cfg}:{n}: {e}: {line.strip()}', 2)
    if words[0].lower() == 'host':
        pats = [p for w in words[1:] for p in w.split(',') if p]
        return {h for h in hosts if patterns_match(h, pats)}
    applies, i = set(hosts), 1
    while i < len(words):
        crit = words[i].lower()
        if crit in ('all', 'canonical', 'final'):
            i += 1
            continue
        if i + 1 >= len(words):
            raise GpcError(f'{cfg}:{n}: Match criterion {words[i]!r} has no value', 2)
        if crit in ('host', 'originalhost'):
            pats = [p for p in words[i + 1].split(',') if p]
            applies = {h for h in applies if patterns_match(h, pats)}
        i += 2
    return applies


def probe_ok(host: Host, ip: str) -> bool:
    # Subprocesses, not Python sockets: some sandboxes (e.g. AI coding agents) block Python's own sockets but allow nc/ping.
    # ping for hosts whose sshd penalizes unauthenticated connections (OpenSSH PerSourcePenalties); nc tests port 22.
    cmd = ['ping', '-c', '1', '-t', '1', ip] if host.probe == 'ping' else ['nc', '-z', '-G', '2', ip, '22']
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def resolve(host: Host) -> Host:
    for ip in host.addresses:
        if probe_ok(host, ip):
            host.ip = ip
            return host
    raise GpcError(f'{host.name}: no address answered (tried {", ".join(host.addresses)})', 4)


def ps_quote(arg: str) -> str:
    return "'" + arg.replace("'", "''") + "'"


HOISTED = re.compile(r'\s*(#requires\b|using\s)', re.I)


def wrap_powershell(script: str, args: list[str]) -> str:
    """`& { script } 'arg'...`, with leading #requires/using lines hoisted above the block (they must open a script)."""
    lines = script.splitlines()
    head, i, in_block = [], 0, False
    while i < len(lines):
        text = lines[i].strip()
        if in_block or text.startswith('<#'):
            in_block = '#>' not in text
        elif HOISTED.match(text):
            head.append(i)
        elif text and not text.startswith('#'):
            break
        i += 1
    if not head:
        return '\n'.join(['& {', script, '} ' + ' '.join(ps_quote(a) for a in args)])
    body = '\n'.join(l for k, l in enumerate(lines) if k not in head)
    return '\n'.join([lines[k] for k in head] + ['& {', body, '} ' + ' '.join(ps_quote(a) for a in args)])


def remote_command(host: Host, script: str, args: list[str]) -> tuple[str, bytes]:
    """(remote command line, stdin bytes) that run `script` with `args` on the host."""
    if host.os is OS.WINDOWS:
        return 'pc-run; exit $LASTEXITCODE', base64.b64encode(wrap_powershell(script, args).encode('utf-8'))
    return 'bash -se -- ' + ' '.join(shlex.quote(a) for a in args), script.encode('utf-8')


def decode_remote(data: bytes, what: str) -> str:
    return utf8(data, what, 5)


def ssh_argv(host: Host, remote: str) -> list:
    return ['ssh'] + ssh_base() + ['-o', f'HostName={host.ip}', host.name, remote]


def run_streaming(host: Host, script: str, args: list) -> int:
    remote, payload = remote_command(host, script, args)
    rc = subprocess.run(ssh_argv(host, remote), input=payload).returncode
    if rc == 255:
        sys.stderr.write(f'gpc: exit 255: ssh to {host.name} ({host.ip}) failed, or the script itself exited 255\n')
    return rc


def run_captured(host: Host, what: str, scripts: dict, args: list) -> bytes:
    """Run one of the internal helper scripts below; raise with its stderr on failure."""
    remote, payload = remote_command(host, scripts[host.os], args)
    proc = subprocess.run(ssh_argv(host, remote), input=payload, capture_output=True)
    if proc.returncode:
        err = proc.stderr.decode('utf-8', errors='replace').strip()
        raise GpcError(f'{host.name}: {what} failed (exit {proc.returncode}): {err}', proc.returncode)
    return proc.stdout


# Internal helper scripts. Each gets the remote path as its first argument.
MANIFEST = {
    # NUL-terminated "sha256  relative/path" records; relative paths use '/'.
    OS.WINDOWS: r'''
$p = $args[0]
if (-not (Test-Path -LiteralPath $p)) { [Console]::Error.WriteLine("not found: $p"); exit 2 }
$item = Get-Item -LiteralPath $p
$out = [Console]::Out
if ($item.PSIsContainer) {
  $root = $item.FullName.TrimEnd('\')
  foreach ($f in Get-ChildItem -LiteralPath $root -Recurse -File -Force) {
    $out.Write((Get-FileHash -LiteralPath $f.FullName -Algorithm SHA256).Hash.ToLower() + '  ' + $f.FullName.Substring($root.Length + 1).Replace('\', '/') + [char]0)
  }
} else { $out.Write((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLower() + '  ' + $item.Name + [char]0) }
''',
    OS.LINUX: r'''
p="$1"
if [ -d "$p" ]; then cd -- "$p" && find . -type f -print0 | sort -z | xargs -0 -r sha256sum --zero
elif [ -f "$p" ]; then sha256sum --zero -- "$p"
else echo "not found: $p" >&2; exit 2; fi
''',
}
EXISTS = {
    OS.WINDOWS: 'if (Test-Path -LiteralPath $args[0]) { "yes" } else { "no" }',
    OS.LINUX: 'if [ -e "$1" ]; then echo yes; else echo no; fi',
}
ISDIR = {
    OS.WINDOWS: 'if (Test-Path -LiteralPath $args[0] -PathType Container) { "yes" } else { "no" }',
    OS.LINUX: 'if [ -d "$1" ]; then echo yes; else echo no; fi',
}
MKPARENT = {
    OS.WINDOWS: '$d = Split-Path -Parent $args[0]; if ($d) { New-Item -ItemType Directory -Force -Path $d | Out-Null }',
    OS.LINUX: 'mkdir -p -- "$(dirname -- "$1")"',
}


def parse_manifest(data: bytes, single: bool) -> dict:
    text = decode_remote(data, 'checksum listing')
    result = {}
    for record in text.split('\0'):
        record = record.strip('\r\n')
        if not record:
            continue
        digest, sep, name = record.partition('  ')
        if not sep or not re.fullmatch(r'[0-9a-fA-F]{64}', digest):
            raise GpcError(f'unexpected checksum record: {record!r}', 5)
        name = name[2:] if name.startswith('./') else name
        result[os.path.basename(name) if single else name] = digest.lower()
    return result


def remote_manifest(host: Host, path: str, single: bool) -> dict:
    return parse_manifest(run_captured(host, f'checksum listing of {path}', MANIFEST, [path]), single)


def remote_yes_no(host: Host, what: str, scripts: dict, path: str) -> bool:
    lines = [l.strip() for l in decode_remote(run_captured(host, f'{what} of {path}', scripts, [path]), f'answer to the {what} of {path}').splitlines() if l.strip()]
    if not lines or lines[-1] not in ('yes', 'no'):
        raise GpcError(f'{host.name}: unexpected answer to the {what} of {path}: {lines!r}', 5)
    return lines[-1] == 'yes'


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def local_manifest(path: Path) -> dict:
    if path.is_dir():
        return {p.relative_to(path).as_posix(): sha256_file(p) for p in path.rglob('*') if p.is_file()}
    if path.is_file():
        return {path.name: sha256_file(path)}
    raise GpcError(f'not found: {path}', 2)


def as_single(manifest: dict, what: str) -> str:
    if len(manifest) != 1:
        raise GpcError(f'{what}: expected exactly one file, found {len(manifest)}', 5)
    return next(iter(manifest.values()))


def compare(src: dict, dst: dict) -> int:
    missing, extra = sorted(set(src) - set(dst)), sorted(set(dst) - set(src))
    wrong = sorted(k for k in set(src) & set(dst) if src[k] != dst[k])
    if missing or extra or wrong:
        parts = [f'{label}: {", ".join(items[:10])}' + (f' (+{len(items) - 10} more)' if len(items) > 10 else '') for label, items in
                 (('missing at destination', missing), ('unexpected at destination', extra), ('SHA-256 differs', wrong)) if items]
        raise GpcError('checksum check failed: ' + '; '.join(parts), 3)
    return len(src)


def scp(host: Host, args: list):
    proc = subprocess.run(['scp', '-q'] + ssh_base() + ['-o', f'HostName={host.ip}'] + args, capture_output=True)
    if proc.returncode:
        raise GpcError(f'scp failed (exit {proc.returncode}): {proc.stderr.decode("utf-8", errors="replace").strip()}', proc.returncode)


def put(host: Host, local: Path, remote: str):
    src = local_manifest(local)
    if remote_yes_no(host, 'existence check', EXISTS, remote):
        raise GpcError(f'{host.name}: {remote} already exists; refusing to overwrite or merge into it', 2)
    run_captured(host, f'creating the parent folder of {remote}', MKPARENT, [remote])
    scp(host, (['-r'] if local.is_dir() else []) + [str(local), f'{host.name}:{remote}'])
    if local.is_dir():
        n = compare(src, remote_manifest(host, remote, single=False))
    else:
        n = compare({'file': as_single(src, str(local))}, {'file': as_single(remote_manifest(host, remote, single=True), f'{host.name}:{remote}')})
    print(f'put {local} -> {host.name}:{remote}: {n} file(s), SHA-256 verified')


def get(host: Host, remote: str, local: Path):
    if local.exists():
        raise GpcError(f'{local} already exists; refusing to overwrite or merge into it', 2)
    src = remote_manifest(host, remote, single=False)
    is_file = not remote_yes_no(host, 'folder check', ISDIR, remote)
    local.parent.mkdir(parents=True, exist_ok=True)
    scp(host, ['-r', f'{host.name}:{remote}', str(local)])
    if is_file:
        n = compare({'file': as_single(src, f'{host.name}:{remote}')}, {'file': as_single(local_manifest(local), str(local))})
    else:
        n = compare(src, local_manifest(local))
    print(f'get {host.name}:{remote} -> {local}: {n} file(s), SHA-256 verified')


def main(argv: list) -> int:
    if len(argv) < 2 or argv[0] in ('-h', '--help'):
        sys.stderr.write(__doc__)
        return 2
    try:
        hosts = load_hosts()
        if len(argv) < 2 or argv[0] not in hosts or argv[1] not in ('run', 'put', 'get', 'where'):
            sys.stderr.write(__doc__ + f'\nhosts: {", ".join(hosts)}\n')
            return 2
        host, verb, rest = resolve(hosts[argv[0]]), argv[1], argv[2:]
        if verb == 'where':
            print(f'{host.name} -> {host.ip} ({host.os.value})')
            return 0
        if verb == 'run':
            if not rest:
                raise GpcError(f'usage: gpc {host.name} run <script|-> [-- args...]', 2)
            args = rest[1:]
            if args[:1] == ['--']:
                args = args[1:]
            script = utf8(sys.stdin.buffer.read(), 'stdin', 2) if rest[0] == '-' else read_text(Path(rest[0]))
            return run_streaming(host, script, args)
        if len(rest) != 2:
            raise GpcError(f'usage: gpc {host.name} {verb} <src> <dst>', 2)
        if verb == 'put':
            put(host, Path(rest[0]), rest[1])
        else:
            get(host, rest[0], Path(rest[1]))
        return 0
    except GpcError as e:
        sys.stderr.write(f'gpc: {e}\n')
        return e.code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
