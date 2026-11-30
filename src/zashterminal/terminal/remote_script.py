"""Run a local script file on an SSH server: scp it over the tab's connection.

Pure command builders (no GTK, no subprocess) so they are unit tested without
a server. The caller runs them and types :func:`remote_run_line` in the tab.
"""

from __future__ import annotations

import re
import shlex
from typing import List, Optional

MAX_SCRIPT_BYTES = 1024 * 1024
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def remote_path_for(basename: str, token: str) -> str:
    """Unique, shell-safe path in /tmp: never overwrites an existing file."""
    safe = _UNSAFE.sub("_", basename).lstrip(".") or "script"
    return f"/tmp/zash-{token}-{safe[-60:]}"


def _target(session) -> str:
    host = session.host or ""
    if not host or host.startswith("-") or not re.fullmatch(r"[A-Za-z0-9_.:\[\]-]+", host):
        raise ValueError(f"invalid host: {host!r}")
    user = session.user or ""
    if user.startswith("-") or not re.fullmatch(r"[A-Za-z0-9_.@-]*", user):
        raise ValueError(f"invalid user: {user!r}")
    return f"{user}@{host}" if user else host


def _common_options(session, control_path: str, port_flag: str) -> List[str]:
    opts = [
        "-o", f"ControlPath={control_path}",
        "-o", "ControlMaster=no",       # reuse the tab's connection, never become master
        "-o", "BatchMode=yes",          # never prompt: fail with a message instead
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    if session.port and int(session.port) != 22:
        opts += [port_flag, str(int(session.port))]
    if session.uses_key_auth() and session.auth_value:
        opts += ["-i", session.auth_value]
    jump = (getattr(session, "proxy_jump", "") or "").strip()
    if jump:
        opts += ["-o", f"ProxyJump={jump}"]
    return opts


def build_scp_command(session, control_path: str, local_path: str, remote_path: str) -> List[str]:
    return [
        "scp", "-q", *_common_options(session, control_path, "-P"),
        "--", local_path, f"{_target(session)}:{remote_path}",
    ]


def build_which_command(session, control_path: str, program: str) -> List[str]:
    """ssh command that exits 0 when ``program`` exists on the server."""
    return [
        "ssh", *_common_options(session, control_path, "-p"),
        "--", _target(session), f"command -v {shlex.quote(program)} >/dev/null 2>&1",
    ]


def remote_run_line(program: str, remote_path: str, shell_quote=shlex.quote) -> str:
    """Line typed in the tab: run the uploaded file, then delete it."""
    quoted = shell_quote(remote_path)
    return f"{program} {quoted}; rm -f {quoted}"
