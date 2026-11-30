"""Terminal color handling shared by the CLI, diagnostics, and reports."""

from __future__ import annotations

import os
import sys
from typing import TextIO

_CODES = {
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "bold": "1",
    "dim": "2",
}
_MODE = "auto"


class ColorChoiceError(ValueError):
    """Raised when an invalid color mode is requested."""


def configure(value: str | None) -> None:
    """Set the global color mode: ``auto``, ``always``, or ``never``."""
    global _MODE
    if value is None:
        return
    normalized = value.casefold()
    if normalized in ("auto", "always", "never"):
        _MODE = normalized
        return
    raise ColorChoiceError(
        f"invalid color mode '{value}'; expected auto, always, or never"
    )


def mode() -> str:
    return _MODE


def enabled(stream: TextIO | None = None) -> bool:
    """Return whether color should be emitted for ``stream``."""
    if _MODE == "always":
        return True
    if _MODE == "never":
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("FORCE_COLOR") is not None:
        return True
    stream = stream if stream is not None else sys.stdout
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def style(text: str, *names: str, stream: TextIO | None = None) -> str:
    """Wrap ``text`` in ANSI codes when color is enabled for the stream."""
    if not names or not enabled(stream):
        return text
    codes = [_CODES[name] for name in names if name in _CODES]
    if not codes:
        return text
    return f"\033[{';'.join(codes)}m{text}\033[0m"


def error(text: str, stream: TextIO | None = None) -> str:
    return style(text, "bold", "red", stream=stream)


def warning(text: str, stream: TextIO | None = None) -> str:
    return style(text, "yellow", stream=stream)


def success(text: str, stream: TextIO | None = None) -> str:
    return style(text, "green", stream=stream)


def info(text: str, stream: TextIO | None = None) -> str:
    return style(text, "cyan", stream=stream)


def strip_control_arguments(arguments: list[str]) -> tuple[list[str], str | None]:
    """Remove ``--color``/``--no-color`` flags and return the requested mode."""
    remaining: list[str] = []
    requested: str | None = None
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--no-color":
            requested = "never"
        elif argument == "--color":
            requested = "always"
        elif argument.startswith("--color="):
            requested = argument.split("=", 1)[1]
        else:
            remaining.append(argument)
        index += 1
    return remaining, requested
