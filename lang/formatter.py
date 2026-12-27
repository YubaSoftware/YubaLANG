"""Formatting utilities for YubaLANG source files."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from .syntax import tokenize_line


CONFIG_NAMES = (".yubalang-format.json", "yubalang-format.json")


class FormatError(ValueError):
    """Raised when source structure cannot be formatted safely."""


@dataclass(frozen=True)
class FormatterConfig:
    """Formatting options loaded from a project configuration file."""

    indent: int = 4
    line_width: int = 100
    comment_handling: str = "preserve"

    def indent_text(self) -> str:
        return " " * self.indent


def load_config(
    path: str | Path | None = None, start: str | Path | None = None
) -> FormatterConfig:
    """Load a formatter configuration, searching parents of ``start``."""
    if path is not None:
        config_path = Path(path)
        if not config_path.is_file():
            raise FormatError(f"formatter config not found: {config_path}")
    else:
        directory = Path(start).resolve() if start is not None else Path.cwd().resolve()
        if directory.is_file():
            directory = directory.parent
        config_path = None
        for candidate in (directory, *directory.parents):
            for name in CONFIG_NAMES:
                if (candidate / name).is_file():
                    config_path = candidate / name
                    break
            if config_path is not None:
                break
        if config_path is None:
            return FormatterConfig()
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        raise FormatError(f"cannot read formatter config '{config_path}': {error}") from error
    except json.JSONDecodeError as error:
        raise FormatError(
            f"invalid JSON in formatter config '{config_path}' at line "
            f"{error.lineno}, column {error.colno}: {error.msg}"
        ) from error
    if not isinstance(data, dict):
        raise FormatError(f"formatter config '{config_path}' must be an object")
    allowed = {"indent", "line_width", "comment_handling"}
    unknown = set(data) - allowed
    if unknown:
        raise FormatError(
            f"formatter config '{config_path}' has unknown field(s): "
            f"{', '.join(sorted(unknown))}"
        )
    indent = data.get("indent", 4)
    line_width = data.get("line_width", 100)
    comment_handling = data.get("comment_handling", "preserve")
    if isinstance(indent, bool) or not isinstance(indent, int) or not 0 <= indent <= 16:
        raise FormatError("formatter 'indent' must be an integer from 0 through 16")
    if (
        isinstance(line_width, bool)
        or not isinstance(line_width, int)
        or not 20 <= line_width <= 1000
    ):
        raise FormatError("formatter 'line_width' must be an integer from 20 through 1000")
    if comment_handling not in ("preserve", "wrap"):
        raise FormatError("formatter 'comment_handling' must be 'preserve' or 'wrap'")
    return FormatterConfig(indent, line_width, comment_handling)


def _wrap_comment(content: str, prefix_width: int, config: FormatterConfig) -> list[str]:
    if config.comment_handling != "wrap":
        return [content]
    if content.startswith("###"):
        prefix = "### "
    elif content.startswith("#"):
        prefix = "# "
    else:
        return [content]
    text = content[len(prefix):]
    if len(" " * prefix_width + content) <= config.line_width:
        return [content]
    words = text.split()
    if not words:
        return [content]
    lines: list[str] = []
    current = ""
    available = max(1, config.line_width - prefix_width - len(prefix))
    for word in words:
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > available:
            lines.append(prefix + current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(prefix + current)
    return lines


def format_source(
    source: str, config: FormatterConfig | None = None
) -> str:
    """Return source formatted with stable block indentation and one final newline."""
    config = config or FormatterConfig()
    indent_unit = config.indent_text()
    blocks: list[tuple[str, int]] = []
    formatted: list[str] = []

    for line_number, line in enumerate(source.splitlines(), start=1):
        content = line.strip()
        if not content:
            formatted.append("")
            continue

        try:
            parts = tokenize_line(content)
        except SyntaxError as error:
            raise FormatError(f"line {line_number}: invalid command quoting: {error}") from error

        command = parts[0] if parts else ""
        is_exact_end = content in (
            "endfunc", "endloop", "endtry", "endmatch", "enddefer",
            "endmethod", "endconstructor", "endtest",
        )
        closing = command if command == "endif" or is_exact_end else ""

        if content.startswith("#"):
            comment_indent = len(blocks)
            wrapped = _wrap_comment(content, comment_indent * config.indent, config)
            formatted.extend(indent_unit * comment_indent + item for item in wrapped)
            continue

        if command in ("else", "elseif", "catch", "finally"):
            if command == "else" and blocks and blocks[-1][0] == "case":
                blocks.pop()
                if not blocks or blocks[-1][0] != "match":
                    raise FormatError(
                        f"line {line_number}: else without a matching block"
                    )
                indent = len(blocks)
                formatted.append(indent_unit * indent + content)
                blocks.append(("case", line_number))
                continue
            expected = "try" if command in ("catch", "finally") else "if"
            if not blocks or blocks[-1][0] != expected:
                raise FormatError(f"line {line_number}: {command} without a matching {expected}")

        if command == "case":
            if blocks and blocks[-1][0] == "case":
                blocks.pop()
            if not blocks or blocks[-1][0] != "match":
                raise FormatError(
                    f"line {line_number}: case without a matching match"
                )
            formatted.append(indent_unit * len(blocks) + content)
            blocks.append(("case", line_number))
            continue

        if closing:
            if closing == "endmatch" and blocks and blocks[-1][0] == "case":
                blocks.pop()
            expected = {
                "endif": "if", "endfunc": "func", "endloop": "loop",
                "endtry": "try", "endmatch": "match", "enddefer": "defer",
                "endmethod": "method", "endconstructor": "constructor",
                "endtest": "test",
            }[closing]
            if not blocks or blocks[-1][0] != expected:
                raise FormatError(f"line {line_number}: {closing} without a matching block")
            blocks.pop()

        indent = len(blocks) - int(command in ("else", "elseif", "catch", "finally"))
        formatted.append(indent_unit * max(indent, 0) + content)

        if command == "if":
            blocks.append(("if", line_number))
        elif command == "match":
            blocks.append(("match", line_number))
        elif command == "func" and (
            (len(parts) >= 3 and parts[1] == "define")
            or (
                len(parts) >= 4
                and parts[1:3] == ("private", "define")
            )
        ):
            blocks.append(("func", line_number))
        elif command == "async" and (
            len(parts) >= 4
            and parts[1:3] == ("func", "define")
        ):
            blocks.append(("func", line_number))
        elif command == "async" and (
            len(parts) >= 5
            and parts[1:4] == ("func", "private", "define")
        ):
            blocks.append(("func", line_number))
        elif command == "loop" and len(parts) >= 3 and parts[1] in ("for", "while"):
            blocks.append(("loop", line_number))
        elif command == "try":
            blocks.append(("try", line_number))
        elif command == "defer" and len(parts) == 1:
            blocks.append(("defer", line_number))
        elif command == "record" and len(parts) >= 4 and parts[1] in (
            "method", "constructor"
        ):
            blocks.append((parts[1], line_number))
        elif command == "test" and len(parts) >= 2:
            blocks.append(("test", line_number))

    if blocks:
        block, line_number = blocks[-1]
        ending = {
            "if": "endif", "func": "endfunc", "loop": "endloop",
            "try": "endtry", "match": "endmatch", "case": "endmatch",
            "defer": "enddefer", "method": "endmethod",
            "constructor": "endconstructor", "test": "endtest",
        }[block]
        raise FormatError(f"line {line_number}: missing {ending}")

    return "\n".join(formatted).rstrip("\n") + "\n"
