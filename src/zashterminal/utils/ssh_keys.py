"""SSH key helpers built on ssh-keygen, ssh-add and openssl (no GTK).

Inspect a key, list/remove agent identities, build the commands used to
generate or convert keys, and turn a certificate into an OpenSSH public key.
Every subprocess call goes through an injectable ``run`` so the parsing and
decisions are unit tested; the real tools are used by the dialog.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import stat
import struct
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .translation_utils import _

KEY_TYPES = {  # label -> ssh-keygen arguments
    "ed25519": ["-t", "ed25519"],
    "rsa": ["-t", "rsa", "-b", "4096"],
    "ecdsa": ["-t", "ecdsa", "-b", "384"],
}
_FINGERPRINT = re.compile(r"^(\d+)\s+(\S+)\s*(.*?)\s*\((\w[\w-]*)\)\s*$")
_ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")


class KeyToolError(Exception):
    """A user-facing problem (message is shown as is)."""


@dataclass
class KeyInfo:
    path: str
    key_type: str
    bits: int
    fingerprint: str
    comment: str
    is_private: bool
    encrypted: bool = False
    public_line: Optional[str] = None
    warnings: List[str] = field(default_factory=list)


@dataclass
class AgentKey:
    key_type: str
    bits: int
    fingerprint: str
    comment: str

    @property
    def file_path(self) -> Optional[str]:
        """The identity file when the agent's comment is an existing path."""
        return self.comment if self.comment.startswith("/") and os.path.isfile(self.comment) else None


def _run(run: Callable, cmd: List[str], **kwargs) -> "subprocess.CompletedProcess":
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("timeout", 15)
    try:
        return run(cmd, **kwargs)
    except FileNotFoundError:
        raise KeyToolError(_("{tool} is not installed.").format(tool=cmd[0])) from None
    except subprocess.TimeoutExpired:
        raise KeyToolError(_("{tool} timed out.").format(tool=cmd[0])) from None


def _text(value) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else (value or "")


def parse_fingerprint_line(line: str) -> Optional[Tuple[int, str, str, str]]:
    match = _FINGERPRINT.match(line.strip())
    if not match:
        return None
    comment = match.group(3)
    if comment == "no comment":  # ssh-keygen's placeholder for an empty comment
        comment = ""
    return int(match.group(1)), match.group(2), comment, match.group(4)


def inspect_key(path: str, run: Callable = subprocess.run) -> KeyInfo:
    """Describe a private or public key file without ever asking for a passphrase."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise KeyToolError(_("The file does not exist."))
    head = p.read_bytes()[:4096].decode("utf-8", "replace")
    first = head.lstrip().splitlines()[0] if head.strip() else ""
    if first.startswith("PuTTY-User-Key-File"):
        raise KeyToolError(_("PuTTY .ppk keys are not supported: convert it with puttygen first."))
    is_private = first.startswith("-----BEGIN")
    is_public = re.match(r"^(ssh-|ecdsa-|sk-)", first) is not None
    if not (is_private or is_public):
        raise KeyToolError(_("This does not look like an SSH key file."))

    result = _run(run, ["ssh-keygen", "-lf", str(p)])
    parsed = parse_fingerprint_line(_text(result.stdout).splitlines()[0]) if _text(result.stdout).strip() else None
    if result.returncode != 0 or not parsed:
        raise KeyToolError(_text(result.stderr).strip() or _("ssh-keygen could not read this key."))
    bits, fingerprint, comment, key_type = parsed
    info = KeyInfo(str(p), key_type, bits, fingerprint, comment, is_private)

    if is_public:
        info.public_line = first.strip()
        return info
    sibling = Path(str(p) + ".pub")
    probe = _run(run, ["ssh-keygen", "-y", "-P", "", "-f", str(p)])
    if probe.returncode == 0:
        info.public_line = _text(probe.stdout).strip() or None
    elif "passphrase" in _text(probe.stderr).lower():
        info.encrypted = True
    if info.public_line is None and sibling.is_file():
        line = sibling.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        info.public_line = line[0] if line else None
    if p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        info.warnings.append("permissions")
    return info


def parse_agent_list(output: str) -> List[AgentKey]:
    keys = []
    for line in output.splitlines():
        parsed = parse_fingerprint_line(line)
        if parsed:
            bits, fingerprint, comment, key_type = parsed
            keys.append(AgentKey(key_type, bits, fingerprint, comment))
    return keys


def list_agent_keys(run: Callable = subprocess.run) -> List[AgentKey]:
    """Identities loaded in the agent. Raises KeyToolError when there is no agent."""
    if not os.environ.get("SSH_AUTH_SOCK"):
        raise KeyToolError(_("No SSH agent is running (SSH_AUTH_SOCK is not set)."))
    result = _run(run, ["ssh-add", "-l", "-E", "sha256"])
    if result.returncode == 0:
        return parse_agent_list(_text(result.stdout))
    if result.returncode == 1:  # "The agent has no identities."
        return []
    raise KeyToolError(_text(result.stderr).strip() or _("Could not talk to the SSH agent."))


def fingerprint_map(ssh_dir: Optional[Path] = None, run: Callable = subprocess.run) -> dict:
    """Map SHA256 fingerprint -> key file for the keys found in ~/.ssh.

    ``ssh-add -d`` needs a key file, but the agent only reports fingerprints and
    comments, so this lets the UI remove a key whose comment is not a path.
    Public (.pub) files are preferred over private keys.
    """
    ssh_dir = ssh_dir or Path.home() / ".ssh"
    found: dict = {}
    if not ssh_dir.is_dir():
        return found
    candidates = sorted(
        (f for f in ssh_dir.iterdir() if f.is_file() and f.stat().st_size < 16384),
        key=lambda f: (f.suffix != ".pub", f.name),
    )[:300]
    for file in candidates:
        if file.name in ("known_hosts", "known_hosts.old", "config", "authorized_keys"):
            continue
        try:
            first = file.read_bytes()[:40]
            if not (first.startswith(b"-----BEGIN") or first.startswith((b"ssh-", b"ecdsa-", b"sk-"))):
                continue
            result = run(["ssh-keygen", "-lf", str(file)], capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        parsed = parse_fingerprint_line(_text(result.stdout).splitlines()[0]) if result.returncode == 0 and _text(result.stdout).strip() else None
        if parsed:
            found.setdefault(parsed[1], str(file))
    return found


def remove_agent_key(path: str, run: Callable = subprocess.run) -> None:
    result = _run(run, ["ssh-add", "-d", path])
    if result.returncode != 0:
        raise KeyToolError(_text(result.stderr).strip() or _("ssh-add could not remove the key."))


def remove_all_agent_keys(run: Callable = subprocess.run) -> None:
    result = _run(run, ["ssh-add", "-D"])
    if result.returncode != 0:
        raise KeyToolError(_text(result.stderr).strip() or _("ssh-add could not remove the keys."))


def suggest_key_path(key_type: str, ssh_dir: Optional[Path] = None) -> str:
    """First free ~/.ssh/id_<type>[_N] path (never an existing file)."""
    ssh_dir = ssh_dir or Path.home() / ".ssh"
    base = f"id_{key_type}"
    candidate, n = ssh_dir / base, 1
    while candidate.exists() or Path(str(candidate) + ".pub").exists():
        n += 1
        candidate = ssh_dir / f"{base}_{n}"
    return str(candidate)


def generate_command(key_type: str, path: str, comment: str) -> List[str]:
    """ssh-keygen command for a new key; refuses to overwrite and bad input."""
    if key_type not in KEY_TYPES:
        raise KeyToolError(_("Unknown key type."))
    target = Path(path).expanduser()
    if not target.is_absolute():
        raise KeyToolError(_("Use an absolute file path."))
    if target.exists() or Path(str(target) + ".pub").exists():
        raise KeyToolError(_("A key with this name already exists; choose another file."))
    if not target.parent.is_dir():
        raise KeyToolError(_("The folder does not exist."))
    comment = re.sub(r"[\x00-\x1f\x7f]", " ", comment or "").strip()
    return ["ssh-keygen", *KEY_TYPES[key_type], "-f", str(target), "-C", comment]


def backup_key(path: str) -> str:
    """Copy ``path`` next to itself (0600) before it is changed in place."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise KeyToolError(_("The file does not exist."))
    backup = Path(f"{source}.zash-backup-{time.strftime('%Y%m%d%H%M%S')}")
    shutil.copy2(source, backup)
    os.chmod(backup, 0o600)
    return str(backup)


def convert_command(path: str) -> List[str]:
    """Re-save a private key in the modern OpenSSH format (asks for its passphrase)."""
    p = Path(path).expanduser()
    if not p.is_file() or not p.read_bytes()[:64].lstrip().startswith(b"-----BEGIN"):
        raise KeyToolError(_("Choose a private key file."))
    return ["ssh-keygen", "-p", "-o", "-f", str(p)]


def _ed25519_line(spki_der: bytes) -> str:
    if not spki_der.startswith(_ED25519_SPKI_PREFIX) or len(spki_der) != 44:
        raise KeyToolError(_("Unsupported public key type in this certificate."))
    raw = spki_der[-32:]
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + raw
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


def certificate_public_key(path: str, run: Callable = subprocess.run) -> Tuple[str, str]:
    """OpenSSH public key line and fingerprint from a PEM/DER certificate or a
    password-less PKCS#12 bundle. Returns ``(line, fingerprint)``."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise KeyToolError(_("The file does not exist."))
    data = p.read_bytes()
    if p.suffix.lower() in (".p12", ".pfx"):
        out = _run(run, ["openssl", "pkcs12", "-in", str(p), "-nokeys", "-clcerts", "-passin", "pass:"])
        if out.returncode != 0:
            raise KeyToolError(_("Could not read the PKCS#12 file (password-protected bundles are not supported)."))
        pem, inform = out.stdout, "PEM"
    else:
        pem, inform = data, ("PEM" if b"-----BEGIN" in data[:200] else "DER")
    pub = _run(run, ["openssl", "x509", "-inform", inform, "-noout", "-pubkey"], input=pem)
    if pub.returncode != 0 or not pub.stdout.strip():
        raise KeyToolError(_("This does not look like a certificate."))
    conv = _run(run, ["ssh-keygen", "-i", "-m", "PKCS8", "-f", "/dev/stdin"], input=pub.stdout)
    if conv.returncode == 0 and _text(conv.stdout).strip():
        line = _text(conv.stdout).strip()
    else:  # ssh-keygen cannot read Ed25519 PKCS#8: build the line ourselves
        der = _run(run, ["openssl", "pkey", "-pubin", "-outform", "DER"], input=pub.stdout)
        if der.returncode != 0:
            raise KeyToolError(_("Unsupported public key type in this certificate."))
        line = _ed25519_line(der.stdout)
    shown = _run(run, ["ssh-keygen", "-lf", "-"], input=(line + "\n").encode())
    parsed = parse_fingerprint_line(_text(shown.stdout).splitlines()[0]) if shown.returncode == 0 and _text(shown.stdout).strip() else None
    return line, parsed[1] if parsed else ""
