"""Tiny terminal script language (send / sendln / waitfor / sleep).

Pure logic with injected I/O, so it runs and is tested without GTK or VTE.

    # comment
    waitfor "login:" 20      # wait for NEW output containing the text (default 30 s)
    sendln "admin"           # text + Enter
    waitfor "Password:"
    send "secret\\r"          # text only; escapes \\r \\n \\t \\e \\b \\\\ and \\p (1 s pause)
    sleep 2                  # seconds

``waitfor`` only matches output that appears after it starts, never text that
was already on screen. The match is a plain, case-sensitive substring of the
terminal buffer (scrollback included); trailing spaces in the pattern are ignored.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .send_string import parse_send_string

DEFAULT_WAIT_SECONDS = 30.0
MAX_SLEEP_SECONDS = 3600.0


@dataclass(frozen=True)
class Command:
    line: int
    op: str  # send | sendln | waitfor | sleep
    text: str = ""
    seconds: float = 0.0


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


def _number(token: str, what: str, maximum: float) -> float:
    try:
        value = float(token)
    except ValueError:
        raise ValueError(f"{what} must be a number, got {token!r}") from None
    if not 0 <= value <= maximum:
        raise ValueError(f"{what} must be between 0 and {int(maximum)}")
    return value


def parse_script(source: str) -> Tuple[List[Command], List[str]]:
    """Return ``(commands, errors)``; errors are ``"line N: message"``."""
    commands: List[Command] = []
    errors: List[str] = []
    for number, raw in enumerate(source.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            lexer = shlex.shlex(line, posix=False)
            lexer.whitespace_split = True
            lexer.commenters = "#"
            tokens = list(lexer)
        except ValueError as exc:
            errors.append(f"line {number}: {exc}")
            continue
        op, args = tokens[0].lower(), tokens[1:]
        try:
            if op in ("send", "sendln"):
                if len(args) != 1:
                    raise ValueError(f'{op} needs one quoted text, e.g. {op} "ls"')
                commands.append(Command(number, op, _unquote(args[0])))
            elif op == "waitfor":
                if not 1 <= len(args) <= 2:
                    raise ValueError('waitfor needs a quoted text and optional seconds')
                text = _unquote(args[0]).rstrip()
                if not text:
                    raise ValueError("waitfor text cannot be empty")
                seconds = (
                    _number(args[1], "timeout", MAX_SLEEP_SECONDS)
                    if len(args) == 2
                    else DEFAULT_WAIT_SECONDS
                )
                commands.append(Command(number, op, text, seconds))
            elif op == "sleep":
                if len(args) != 1:
                    raise ValueError("sleep needs the number of seconds")
                commands.append(
                    Command(number, op, seconds=_number(args[0], "seconds", MAX_SLEEP_SECONDS))
                )
            else:
                raise ValueError(f"unknown command {tokens[0]!r}")
        except ValueError as exc:
            errors.append(f"line {number}: {exc}")
    return commands, errors


class ScriptRunner:
    """Runs parsed commands step by step without blocking the UI loop."""

    def __init__(
        self,
        commands: List[Command],
        send: Callable[[bytes], None],
        read_text: Callable[[], str],
        schedule: Callable[[float, Callable[[], None]], object],
        cancel: Callable[[object], None],
        on_done: Callable[[Optional[str]], None],
        clock: Callable[[], float],
        poll_seconds: float = 0.1,
    ):
        self._commands = commands
        self._send = send
        self._read = read_text
        self._schedule = schedule
        self._cancel = cancel
        self._on_done = on_done
        self._clock = clock
        self._poll = poll_seconds
        self._index = 0
        self._pending: Optional[object] = None
        self._finished = False

    @property
    def running(self) -> bool:
        return not self._finished

    def start(self) -> None:
        self._advance()

    def stop(self) -> None:
        if self._pending is not None:
            self._cancel(self._pending)
            self._pending = None
        self._finish("stopped")

    def _finish(self, error: Optional[str]) -> None:
        if not self._finished:
            self._finished = True
            self._on_done(error)

    def _later(self, seconds: float, fn: Callable[[], None]) -> None:
        def fire() -> None:
            self._pending = None
            if not self._finished:
                fn()

        self._pending = self._schedule(seconds, fire)

    def _advance(self) -> None:
        while not self._finished and self._index < len(self._commands):
            command = self._commands[self._index]
            self._index += 1
            if command.op in ("send", "sendln"):
                steps = parse_send_string(command.text)
                if command.op == "sendln":
                    steps.append(b"\r")
                if self._run_steps(steps):
                    return
            elif command.op == "sleep":
                self._later(command.seconds, self._advance)
                return
            else:  # waitfor
                self._wait(command)
                return
        self._finish(None)

    def _run_steps(self, steps: list) -> bool:
        """Send chunks; True when a pause was scheduled (continues by itself)."""
        for position, step in enumerate(steps):
            if isinstance(step, float):
                rest = steps[position + 1 :]
                self._later(step, lambda: self._after_pause(rest))
                return True
            self._send(step)
        return False

    def _after_pause(self, rest: list) -> None:
        if not self._run_steps(rest):
            self._advance()

    def _count(self, text: str) -> int:
        return self._read().count(text)

    def _wait(self, command: Command) -> None:
        baseline = self._count(command.text)
        deadline = self._clock() + command.seconds

        def poll() -> None:
            if self._count(command.text) > baseline:
                self._advance()
            elif self._clock() >= deadline:
                self._finish(
                    f'line {command.line}: timed out waiting for "{command.text}"'
                )
            else:
                self._later(self._poll, poll)

        poll()
