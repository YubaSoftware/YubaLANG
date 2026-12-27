"""Interactive command loop for the YubaLANG interpreter."""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path

from .interpreter import _split, execute_lines
from .runtime import Runtime


_OPEN_BLOCKS = {
    "if": "endif",
    "func": "endfunc",
    "loop": "endloop",
    "try": "endtry",
    "match": "endmatch",
    "record method": "endmethod",
    "record constructor": "endconstructor",
    "defer": "enddefer",
}
_HELP = (
    ":help                 Show REPL commands.\n"
    ":type <name|expr>     Show a variable or expression type.\n"
    ":doc <name>           Show documentation for a function or command.\n"
    ":load <path>          Execute a YubaLANG source file.\n"
    ":save <path>          Save executed session source to a file.\n"
    ":history              Show recent history entries.\n"
    ":debug on|off         Toggle the interactive debugger.\n"
    ":reset                Reset variables and functions.\n"
    "exit | quit           Leave the REPL."
)


class ReplHistory:
    """A bounded, newline-delimited REPL history file."""

    def __init__(self, path: Path | None, limit: int = 1000) -> None:
        self.path = path
        self.limit = limit
        self.entries: list[str] = []
        if path is not None:
            try:
                self.entries = [
                    line.rstrip("\r\n")
                    for line in path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ][-limit:]
            except (OSError, UnicodeError):
                self.entries = []

    def add(self, line: str) -> None:
        stripped = line.strip()
        if not stripped:
            return
        if self.entries and self.entries[-1] == stripped:
            return
        self.entries.append(stripped)
        self.entries = self.entries[-self.limit:]

    def save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                "\n".join(self.entries) + ("\n" if self.entries else ""),
                encoding="utf-8",
            )
        except OSError:
            pass


def _builtin_docs() -> dict[str, str]:
    from .lsp import _HOVER

    return _HOVER


def repl_completions(runtime: Runtime, text: str) -> list[str]:
    """Return completion candidates for the current REPL input."""
    from .lsp import _COMMANDS
    from .runtime import TYPES

    prefix = text.rsplit(None, 1)[-1] if text.strip() else ""
    if not prefix:
        return sorted(set(_COMMANDS) | set(TYPES))
    candidates = set(_COMMANDS) | set(TYPES)
    candidates.update(
        name for scope in runtime.scopes for name in scope
    )
    candidates.update(name.split(".")[-1] for name in runtime.functions)
    candidates.update(_builtin_docs())
    return sorted(name for name in candidates if name.startswith(prefix))


def _show_type(runtime: Runtime, argument: str, output_fn: Callable[[str], None]) -> None:
    if not argument:
        output_fn("Usage: :type <name|expression>")
        return
    variable = runtime.get_var(argument)
    if variable is not None:
        output_fn(variable["type"])
        return
    from .expressions import evaluate_expression

    try:
        value = evaluate_expression(argument, runtime)
    except Exception as error:  # REPL commands report errors instead of exiting
        output_fn(f"error: {error}")
        return
    output_fn(runtime.type_name(value))


def _show_doc(
    runtime: Runtime,
    argument: str,
    output_fn: Callable[[str], None],
    loaded_sources: dict[str, str],
) -> None:
    if not argument:
        output_fn("Usage: :doc <name>")
        return
    from .doc_comments import declaration_named
    from .docgen import declaration_markdown

    for source in loaded_sources.values():
        declaration = declaration_named(source, argument)
        if declaration is not None:
            output_fn(declaration_markdown(declaration))
            return
    documentation = _builtin_docs().get(argument)
    if documentation is not None:
        output_fn(documentation)
        return
    function = runtime.functions.get(argument)
    if function is not None:
        output_fn(f"func define {argument} {' '.join(function.parameters)}".rstrip())
        return
    output_fn(f"No documentation for '{argument}'.")


def _install_completer(runtime: Runtime) -> None:
    try:
        import readline
    except ImportError:
        return
    readline.set_completer(
        lambda text, state: (
            repl_completions(runtime, text) + [None]
        )[state]
    )
    readline.parse_and_bind("tab: complete")


def run_repl(
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    history_path: str | Path | None = None,
    debugger: object | None = None,
) -> None:
    runtime = Runtime()
    lines: list[str] = []
    expected_closers: list[str] = []
    session_lines: list[str] = []
    loaded_sources: dict[str, str] = {}
    interactive = input_fn is input
    if history_path is None and interactive:
        history_path = os.environ.get(
            "YUBALANG_HISTORY", str(Path.home() / ".yubalang_history")
        )
    history = ReplHistory(Path(history_path) if history_path else None)
    if interactive:
        _install_completer(runtime)
    if debugger is not None:
        runtime.debugger = debugger
    try:
        while True:
            prompt = "... " if expected_closers else "yl> "
            try:
                line = input_fn(prompt)
            except EOFError:
                if expected_closers:
                    output_fn(
                        f"Discarding incomplete block; expected {expected_closers[-1]}."
                    )
                return

            stripped = line.strip()
            if not expected_closers and stripped.lower() in ("exit", "quit"):
                return
            if not expected_closers and stripped.lower() == "reset":
                runtime.close_files()
                runtime = Runtime()
                if debugger is not None:
                    runtime.debugger = debugger
                output_fn("Session reset.")
                continue
            if not expected_closers and stripped.startswith(":"):
                history.add(stripped)
                name, _, argument = stripped[1:].partition(" ")
                name = name.casefold()
                argument = argument.strip()
                if name in ("help", "h", "?"):
                    output_fn(_HELP)
                elif name == "type":
                    _show_type(runtime, argument, output_fn)
                elif name in ("doc", "d"):
                    _show_doc(runtime, argument, output_fn, loaded_sources)
                elif name == "load":
                    if not argument:
                        output_fn("Usage: :load <path>")
                        continue
                    try:
                        source = Path(argument).read_text(encoding="utf-8-sig")
                        execute_lines(
                            source.splitlines(), runtime, str(Path(argument))
                        )
                        loaded_sources[argument] = source
                        output_fn(f"Loaded {argument}.")
                    except SystemExit:
                        output_fn(f"Failed to load {argument}.")
                    except (OSError, UnicodeError) as error:
                        output_fn(f"error: {error}")
                elif name == "save":
                    if not argument:
                        output_fn("Usage: :save <path>")
                        continue
                    try:
                        Path(argument).write_text(
                            "\n".join(session_lines)
                            + ("\n" if session_lines else ""),
                            encoding="utf-8",
                        )
                        output_fn(f"Saved {argument}.")
                    except OSError as error:
                        output_fn(f"error: {error}")
                elif name == "history":
                    for entry in history.entries[-20:]:
                        output_fn(f"  {entry}")
                elif name == "debug":
                    if argument.casefold() in ("on", "true", "1"):
                        if debugger is None:
                            output_fn("No debugger is available in this session.")
                        else:
                            runtime.debugger = debugger
                            output_fn("Debugger attached.")
                    elif argument.casefold() in ("off", "false", "0"):
                        runtime.debugger = None
                        output_fn("Debugger detached.")
                    else:
                        output_fn("Usage: :debug on|off")
                elif name == "reset":
                    runtime.close_files()
                    runtime = Runtime()
                    if debugger is not None:
                        runtime.debugger = debugger
                    output_fn("Session reset.")
                else:
                    output_fn(f"Unknown REPL command ':{name}'. Type :help for commands.")
                continue

            lines.append(line)
            history.add(line)
            try:
                parts = _split(line.strip())
            except SyntaxError:
                parts = []
            command = parts[0] if parts else ""
            if command == "func" and len(parts) >= 2 and parts[1] == "define":
                expected_closers.append(_OPEN_BLOCKS["func"])
            elif command == "func" and len(parts) >= 3 and parts[1:3] == ["private", "define"]:
                expected_closers.append(_OPEN_BLOCKS["func"])
            elif (
                command == "async"
                and len(parts) >= 3
                and parts[1] == "func"
                and (
                    parts[2] == "define"
                    or (len(parts) >= 4 and parts[2:4] == ["private", "define"])
                )
            ):
                expected_closers.append(_OPEN_BLOCKS["func"])
            elif (
                command == "record"
                and len(parts) >= 2
                and parts[1] == "method"
            ):
                expected_closers.append(_OPEN_BLOCKS["record method"])
            elif (
                command == "record"
                and len(parts) >= 2
                and parts[1] == "constructor"
            ):
                expected_closers.append(_OPEN_BLOCKS["record constructor"])
            elif command == "defer" and len(parts) == 1:
                expected_closers.append(_OPEN_BLOCKS["defer"])
            elif command == "if":
                expected_closers.append(_OPEN_BLOCKS["if"])
            elif command == "loop":
                expected_closers.append(_OPEN_BLOCKS["loop"])
            elif command == "try":
                expected_closers.append(_OPEN_BLOCKS["try"])
            elif command == "match":
                expected_closers.append(_OPEN_BLOCKS["match"])
            elif expected_closers and command == expected_closers[-1]:
                expected_closers.pop()

            if expected_closers:
                continue
            try:
                execute_lines(lines, runtime, "<repl>")
                session_lines.extend(lines)
            except SystemExit:
                pass
            finally:
                lines.clear()
    finally:
        history.save()
        runtime.close_files()
