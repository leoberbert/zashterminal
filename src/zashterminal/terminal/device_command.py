"""Build the client command for Telnet, raw TCP and serial sessions.

Pure helpers (no GTK/VTE) so they can be unit tested without a display.
The terminal runs ``exec <client> ...`` in the user's shell, so closing the
client closes the tab.
"""

from __future__ import annotations

import re
import shlex
import shutil
from typing import Callable, List, Optional

DEVICE_TYPES = ("telnet", "raw", "serial")
SERIAL_BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400]
SERIAL_PARITIES = ("none", "even", "odd")
SERIAL_FLOWS = ("none", "xonxoff", "rtscts")
DEFAULT_PORTS = {"telnet": 23, "raw": 23}

_DEVICE_RE = re.compile(r"^/dev/[A-Za-z0-9_./-]+$")
_HOST_RE = re.compile(r"^[A-Za-z0-9_.:\[\]-]+$")


class DeviceCommandError(ValueError):
    """The session cannot be turned into a client command."""


def _require(which: Callable[[str], Optional[str]], *names: str) -> str:
    for name in names:
        if which(name):
            return name
    raise DeviceCommandError(
        "Required program not found: {}".format(" or ".join(names))
    )


def _check_host(host: str, port: int) -> None:
    if not host or host.startswith("-") or not _HOST_RE.match(host):
        raise DeviceCommandError("Invalid host: {!r}".format(host))
    if not 1 <= int(port) <= 65535:
        raise DeviceCommandError("Port must be between 1 and 65535")


def _serial_argv(session, which: Callable[[str], Optional[str]]) -> List[str]:
    device = session.serial_device
    if not _DEVICE_RE.match(device or "") or ".." in device:
        raise DeviceCommandError("Invalid serial device: {!r}".format(device))
    baud, bits = int(session.serial_baud), int(session.serial_data_bits)
    stop, parity, flow = (
        int(session.serial_stop_bits),
        session.serial_parity,
        session.serial_flow,
    )
    if not 50 <= baud <= 4_000_000:
        raise DeviceCommandError("Invalid baud rate: {}".format(baud))
    if bits not in (5, 6, 7, 8) or stop not in (1, 2):
        raise DeviceCommandError("Invalid data/stop bits")
    if parity not in SERIAL_PARITIES or flow not in SERIAL_FLOWS:
        raise DeviceCommandError("Invalid parity or flow control")

    client = _require(which, "picocom", "screen")
    if client == "picocom":
        return [
            "picocom", "-b", str(baud), "-d", str(bits), "-p", str(stop),
            "-y", {"none": "n", "even": "e", "odd": "o"}[parity],
            "-f", {"none": "n", "xonxoff": "x", "rtscts": "h"}[flow],
            device,
        ]
    opts = [str(baud), "cs{}".format(bits)]
    opts.append({"none": "-parenb", "even": "parenb,-parodd", "odd": "parenb,parodd"}[parity])
    opts.append("cstopb" if stop == 2 else "-cstopb")
    opts.append({"none": "-ixon,-ixoff,-crtscts", "xonxoff": "ixon,ixoff", "rtscts": "crtscts"}[flow])
    return ["screen", device, ",".join(opts)]


def build_device_argv(
    session, which: Callable[[str], Optional[str]] = shutil.which
) -> List[str]:
    """Return the client argv for a telnet/raw/serial session."""
    kind = session.session_type
    if kind == "serial":
        return _serial_argv(session, which)
    if kind not in ("telnet", "raw"):
        raise DeviceCommandError("Not a device session: {}".format(kind))
    _check_host(session.host, session.port)
    client = _require(which, "telnet") if kind == "telnet" else _require(which, "ncat", "nc")
    return [client, session.host, str(int(session.port))]


def startup_command_for(
    session, which: Callable[[str], Optional[str]] = shutil.which
) -> Optional[str]:
    """Shell line a local-type tab must run for ``session`` (None for plain shells)."""
    if session is None:
        return None
    if session.session_type in DEVICE_TYPES:
        try:
            return "exec " + shlex.join(build_device_argv(session, which))
        except DeviceCommandError as exc:
            return "printf '%s\\n' " + shlex.quote(str(exc))
    return getattr(session, "local_startup_command", None) or None
