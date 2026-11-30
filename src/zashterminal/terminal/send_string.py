"""Pure helpers for "Send String" style commands (escape sequences and pauses).

Kept free of GTK/VTE so unit tests run without a display.

Recognised escapes: ``\\r`` ``\\n`` ``\\t`` ``\\e`` ``\\b`` ``\\\\`` and ``\\p``
(one-second pause). Any other backslash sequence is sent literally.
"""

from __future__ import annotations

from typing import List, Union

PAUSE_SECONDS = 1.0

_ESCAPES = {
    "r": b"\r",
    "n": b"\n",
    "t": b"\t",
    "e": b"\x1b",
    "b": b"\x08",
    "\\": b"\\",
}

Step = Union[bytes, float]


def parse_send_string(text: str) -> List[Step]:
    """Split ``text`` into byte chunks and pause durations (floats, seconds)."""
    steps: List[Step] = []
    buf = bytearray()

    def flush() -> None:
        if buf:
            steps.append(bytes(buf))
            buf.clear()

    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "p":
                flush()
                steps.append(PAUSE_SECONDS)
                i += 2
                continue
            if nxt in _ESCAPES:
                buf += _ESCAPES[nxt]
                i += 2
                continue
        buf += ch.encode("utf-8")
        i += 1
    flush()
    return steps
