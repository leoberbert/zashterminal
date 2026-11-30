"""SSH host key lookup, scanning and trust (ssh-keygen / ssh-keyscan wrappers).

No GTK here so the logic is unit-testable. All subprocess calls take an
injectable ``run`` for tests.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional


@dataclass(frozen=True)
class HostKey:
    key_type: str
    fingerprint: str
    line: str  # known_hosts line, ready to append


def host_spec(host: str, port: int) -> str:
    """known_hosts spelling of a host: ``host`` for 22, ``[host]:port`` otherwise."""
    return host if int(port) == 22 else "[{}]:{}".format(host, int(port))


def default_known_hosts() -> Path:
    return Path.home() / ".ssh" / "known_hosts"


def is_host_known(
    host: str,
    port: int,
    known_hosts: Optional[Path] = None,
    run: Callable = subprocess.run,
) -> bool:
    cmd = ["ssh-keygen", "-F", host_spec(host, port)]
    if known_hosts is not None:
        cmd += ["-f", str(known_hosts)]
    try:
        result = run(cmd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True  # cannot check: do not block the connection
    return result.returncode == 0 and bool(result.stdout.strip())


_FP_RE = re.compile(r"^\d+\s+(\S+)\s+.*\((\w+)\)\s*$")


def _fingerprint(line: str, run: Callable) -> Optional[HostKey]:
    result = run(
        ["ssh-keygen", "-lf", "-"], input=line + "\n",
        capture_output=True, text=True, timeout=5,
    )
    match = _FP_RE.match((result.stdout or "").strip().splitlines()[0]) if result.stdout.strip() else None
    if result.returncode != 0 or not match:
        return None
    return HostKey(key_type=match.group(2), fingerprint=match.group(1), line=line)


def scan_host_keys(
    host: str, port: int, timeout: int = 5, run: Callable = subprocess.run
) -> List[HostKey]:
    """Fetch the server's host keys. Empty list when unreachable."""
    try:
        result = run(
            ["ssh-keyscan", "-T", str(timeout), "-p", str(int(port)), "--", host],
            capture_output=True, text=True, timeout=timeout + 5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    keys: List[HostKey] = []
    for raw in (result.stdout or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or len(line.split()) < 3:
            continue
        try:
            key = _fingerprint(line, run)
        except (OSError, subprocess.SubprocessError):
            key = None
        if key:
            keys.append(key)
    return keys


def trust_host_keys(keys: List[HostKey], known_hosts: Optional[Path] = None) -> None:
    """Append ``keys`` to known_hosts (0700 dir, 0600 file)."""
    path = known_hosts or default_known_hosts()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(prefix + "".join(k.line + "\n" for k in keys))
    os.chmod(path, 0o600)
