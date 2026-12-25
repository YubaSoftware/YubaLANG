"""Shared line tokenizer and source-located command syntax nodes."""

from dataclasses import dataclass
import shlex
import sys

from .native import get_backend as _get_native_backend


_NATIVE = _get_native_backend()


@dataclass(frozen=True)
class SourceLocation:
    source_name: str
    line: int
    column: int = 1


@dataclass(frozen=True)
class CommandNode:
    tokens: tuple[str, ...]
    location: SourceLocation


def tokenize_line(line: str) -> tuple[str, ...]:
    if _NATIVE is not None:
        native_tokens = _NATIVE.tokenize_line(line)
        if native_tokens is not None:
            return native_tokens
    try:
        tokens = shlex.split(line, posix=False, comments=True)
    except ValueError as error:
        raise SyntaxError(f"Invalid command quoting: {error}") from error
    # Intern identifiers and command words so scope and dispatch lookups reuse
    # one shared string object across tokenizations.
    return tuple(
        sys.intern(token) if token.isidentifier() else token for token in tokens
    )


def parse_line(
    line: str, source_name: str = "<memory>", line_number: int = 1
) -> CommandNode | None:
    tokens = tokenize_line(line)
    if not tokens:
        return None
    column = len(line) - len(line.lstrip()) + 1
    return CommandNode(tokens, SourceLocation(source_name, line_number, column))


def parse_program(
    lines: list[str],
    source_name: str = "<memory>",
    line_numbers: list[int] | None = None,
) -> tuple[CommandNode, ...]:
    if line_numbers is None:
        line_numbers = list(range(1, len(lines) + 1))
    if len(line_numbers) != len(lines):
        raise ValueError("Source line mapping must match the number of program lines.")
    nodes = []
    for line, line_number in zip(lines, line_numbers):
        node = parse_line(line, source_name, line_number)
        if node is not None:
            nodes.append(node)
    return tuple(nodes)
