"""Pure helpers for the multi-line paste confirmation."""

from __future__ import annotations


def needs_paste_confirmation(text: str) -> bool:
    """True when ``text`` holds more than one line.

    A single trailing newline does not count: it is one command, not several.
    """
    if not text:
        return False
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    body = normalized[:-1] if normalized.endswith("\n") else normalized
    return "\n" in body
