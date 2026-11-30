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


def quiet_command(command: str, cursor_col: int, columns: int) -> str:
    """Prefix ``command`` so the echoed command line erases itself.

    Typing a command into a shell echoes it. The prefix is the first thing the
    shell runs: it moves back to the start of the echoed line(s) and clears
    from there down, so only the script's output stays on screen. ``cursor_col``
    is the cursor column before typing (the prompt width); ``columns`` is the
    terminal width. The prefix is itself part of the echo, hence the loop.
    """
    columns = max(int(columns), 1)
    rows = 1
    for _ in range(4):
        prefix = f"printf '\\033[{rows}F\\033[J'; "
        needed = (cursor_col + len(prefix) + len(command) - 1) // columns + 1
        if needed == rows:
            break
        rows = needed
    return prefix + command


def command_line_for(path: str) -> str:
    """Shell line that runs ``path`` with its interpreter (path is quoted)."""
    program = interpreter_for(path)
    if program is None:
        raise ValueError(f"not an interpreted script: {path!r}")
    return f"{program} {shlex.quote(path)}"
