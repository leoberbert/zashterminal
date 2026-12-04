# zashterminal/terminal/scroll_mode_guard.py

"""Tracks whether the application in a terminal wants the mouse wheel.

VTE does not expose its DEC mouse-tracking state, so it is mirrored from the
PTY output (the same bytes VTE parses). Applications such as tmux with
``mouse on``, ``less --mouse`` or ``fzf --height`` enable tracking on the
normal screen; the terminal must then hand them the wheel instead of scrolling
its own history.
"""

import re

# DECSET modes that make VTE report mouse events: X10 (9) and 1000-1003.
_MOUSE_MODES = frozenset({9, 1000, 1001, 1002, 1003})

# CSI ? Pm ; Pm h|l   ·   RIS (ESC c)   ·   DECSTR (CSI ! p)
_SEQUENCE = re.compile(rb"\x1b\[\?([0-9;]+)([hl])|\x1bc|\x1b\[!p")

_ATTRIBUTE = "_zash_scroll_mode_guard"


class ScrollModeGuard:
    """Mirror of the mouse-tracking modes an application has enabled."""

    def __init__(self) -> None:
        self._active: set[int] = set()

    @classmethod
    def for_terminal(cls, terminal) -> "ScrollModeGuard":
        """The guard of *terminal*; it lives as long as the widget does."""
        guard = getattr(terminal, _ATTRIBUTE, None)
        if guard is None:
            guard = cls()
            setattr(terminal, _ATTRIBUTE, guard)
        return guard

    @classmethod
    def wheel_reaches_application(cls, terminal) -> bool:
        """True when the application in *terminal* asked for mouse events.

        Exact when the PTY output went through this guard (highlighting
        proxy). Terminals VTE reads directly have no tap, so VTE's own state
        is probed instead: it switches its pointer from the text cursor to
        the default arrow while mouse tracking is on. An auto-hidden pointer
        tells nothing and counts as "not tracking".
        """
        if cls.for_terminal(terminal).mouse_tracking:
            return True
        try:
            cursor = terminal.get_cursor()
            return cursor is not None and cursor.get_name() == "default"
        except Exception:
            return False

    @property
    def mouse_tracking(self) -> bool:
        return bool(self._active)

    def feed(self, data: bytes) -> None:
        """Update the state from a chunk of PTY output (complete sequences)."""
        if b"\x1b" not in data:
            return
        for match in _SEQUENCE.finditer(data):
            if match.group(1) is None:  # RIS / DECSTR turn tracking off
                self._active.clear()
                continue
            enable = match.group(2) == b"h"
            for param in match.group(1).split(b";"):
                if param.isdigit() and int(param) in _MOUSE_MODES:
                    (self._active.add if enable else self._active.discard)(int(param))

    def reset(self) -> None:
        """Forget everything, as VTE does on ``reset()``."""
        self._active.clear()
