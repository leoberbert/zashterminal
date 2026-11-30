"""Which script files "Run Script" accepts and how each one is started.

Pure helpers (no GTK) so they are unit tested without a display.
"""

from __future__ import annotations

import os
import shlex
from typing import Optional

ZASH_SUFFIX = ".zs"
# Other languages run as `<interpreter> <file>` typed into the local terminal,
# so they can read input and show output like any program.
INTERPRETERS = {".sh": "bash", ".py": "python3", ".pl": "perl"}
SUPPORTED_SUFFIXES = (ZASH_SUFFIX, *INTERPRETERS)


def suffix_of(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def is_supported(path: str) -> bool:
    return suffix_of(path) in SUPPORTED_SUFFIXES


def interpreter_for(path: str) -> Optional[str]:
    """Interpreter program for a .sh/.py/.pl file, None for .zs or unsupported."""
    return INTERPRETERS.get(suffix_of(path))


def command_line_for(path: str) -> str:
    """Shell line that runs ``path`` with its interpreter (path is quoted)."""
    program = interpreter_for(path)
    if program is None:
        raise ValueError(f"not an interpreted script: {path!r}")
    return f"{program} {shlex.quote(path)}"
