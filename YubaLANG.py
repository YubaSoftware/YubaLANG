# YubaLANG Executable
# Copyleft 🄯 2026 YubaLANG Tecnhologies\

import os
import sys
from pathlib import Path

from lang import console
from lang.version import VERSION, format_json as version_json

# Tool-specific modules (LSP, test runner, REPL, formatter, package commands,
# debugger) are imported only in the branches that need them so plain script
# execution does not pay for their imports.


def _check_file(
    filename: str,
    strict: bool = False,
    deny_warnings: bool = False,
    json_output: bool = False,
) -> int:
    try:
        source = Path(filename).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        print(f"check: {filename}: {error}", file=sys.stderr)
        return 1

    from lang.lsp import analyze_document

    lines = source.splitlines()
    diagnostics = analyze_document(source, strict=strict)
    errors = [item for item in diagnostics if item.get("severity", 1) == 1]
    warnings = [item for item in diagnostics if item.get("severity", 1) == 2]

    if json_output:
        import json

        payload = {
            "schemaVersion": 1,
            "tool": "YubaLANG",
            "file": filename,
            "diagnostics": [
                {
                    "code": item.get("code", "runtime-error"),
                    "severity": (
                        "warning" if item.get("severity", 1) == 2 else "error"
                    ),
                    "message": item["message"],
                    "line": item["range"]["start"]["line"] + 1,
                    "column": item["range"]["start"]["character"] + 1,
                    "endLine": item["range"]["end"]["line"] + 1,
                    "endColumn": item["range"]["end"]["character"] + 1,
                }
                for item in diagnostics
            ],
            "summary": {
                "errors": len(errors),
                "warnings": len(warnings),
            },
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 1 if errors or ((deny_warnings or strict) and warnings) else 0

    for diagnostic in diagnostics:
        line_number = diagnostic["range"]["start"]["line"]
        line = lines[line_number] if line_number < len(lines) else ""
        column = diagnostic["range"]["start"]["character"]
        severity = "warning" if diagnostic.get("severity", 1) == 2 else "error"
        label = (
            console.warning("warning")
            if severity == "warning"
            else console.error("error")
        )
        code = diagnostic.get("code", "runtime-error")
        print(
            f"{filename}:{line_number + 1}:{column + 1}: "
            f"{label}: {diagnostic['message']} [{code}]"
        )
        print(f"  line {line_number + 1}: {line}")
        print(f"           {' ' * column}{'^' * max(1, len(line) - column)}")
    if diagnostics:
        return 1 if errors or ((deny_warnings or strict) and warnings) else 0
    print(f"No issues found in {filename}.")
    return 0


def _run_project(
    path: str = ".", program_args: list[str] | None = None, engine: str | None = None
) -> int:
    from lang.interpreter import run_file
    from lang.packages import (
        PackageError,
        check as check_project,
        find_project_root,
        read_manifest,
        resolve_entry,
    )

    root = find_project_root(Path(path))
    if root is None:
        print(f"run: no yuba.json found from {path}", file=sys.stderr)
        return 1
    try:
        manifest = read_manifest(root)
        if manifest["dependencies"]:
            check_project(root)
        entry = resolve_entry(root, manifest)
    except PackageError as error:
        print(f"run: {error}", file=sys.stderr)
        return 1
    run_file(str(entry), program_args, engine=engine)
    return 0


def _format_paths(
    paths: list[str],
    check: bool,
    config_path: str | None = None,
) -> int:
    from lang.formatter import FormatError, format_source, load_config

    files: list[Path] = []
    for value in paths:
        path = Path(value)
        if path.is_dir():
            files.extend(
                candidate for candidate in path.rglob("*.yl")
                if not any(part.startswith(".") for part in candidate.relative_to(path).parts[:-1])
            )
        elif path.is_file() and path.suffix == ".yl":
            files.append(path)
        else:
            print(f"fmt: not a .yl file or directory: {path}", file=sys.stderr)
            return 1

    files = sorted(set(files))
    if not files:
        print("fmt: no .yl files found", file=sys.stderr)
        return 1

    changed = False
    for path in files:
        try:
            config = load_config(config_path, start=path.parent)
            with path.open("r", encoding="utf-8", newline="") as source_file:
                source = source_file.read()
            formatted = format_source(source, config)
        except (OSError, UnicodeError, FormatError) as error:
            print(f"fmt: {path}: {error}", file=sys.stderr)
            return 1

        normalized_source = source.replace("\r\n", "\n").replace("\r", "\n")
        if normalized_source != formatted:
            changed = True
            if check:
                print(f"Would reformat {path}")
            else:
                try:
                    with path.open("w", encoding="utf-8", newline="\n") as output_file:
                        output_file.write(formatted)
                except (OSError, UnicodeError) as error:
                    print(f"fmt: {path}: {error}", file=sys.stderr)
                    return 1
                print(f"Formatted {path}")

    if check and changed:
        return 1
    if not changed:
        print("All files are formatted.")
    return 0


def _debug_input(prompt: str) -> str:
    print(prompt, end="", file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if line == "":
        raise EOFError
    return line.rstrip("\r\n")


def _init_project(directory: str | None) -> int:
    from lang.packages import run_package_command

    arguments = ["init"]
    if directory is not None:
        arguments.append(directory)
    return run_package_command(arguments)


def _document_path(
    path_value: str,
    output_format: str,
    output: str | None,
    title: str,
) -> int:
    from lang.docgen import discover_sources, render

    path = Path(path_value)
    sources = discover_sources(path)
    if not sources:
        print(f"doc: no .yl files found in {path}", file=sys.stderr)
        return 1
    base = path.resolve() if path.is_dir() else path.resolve().parent
    files: dict[str, str] = {}
    for source_path in sources:
        try:
            files[str(source_path.relative_to(base))] = source_path.read_text(
                encoding="utf-8-sig"
            )
        except (OSError, UnicodeError) as error:
            print(f"doc: {source_path}: {error}", file=sys.stderr)
            return 1
    rendered = render(files, output_format, title)
    if output is None:
        print(rendered, end="")
        return 0
    destination = Path(output)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered, encoding="utf-8")
    except OSError as error:
        print(f"doc: {destination}: {error}", file=sys.stderr)
        return 1
    print(f"Wrote {destination}")
    return 0


def _debug_file(
    filename: str, breakpoints: list[str], engine: str | None = None
) -> int:
    from lang.debugger import Debugger
    from lang.debugger_frontend import DebuggerExit, DebuggerFrontend
    from lang.interpreter import run_file

    def load_source(source_name: str) -> list[str] | None:
        try:
            return Path(source_name).read_text(
                encoding="utf-8-sig"
            ).splitlines()
        except (OSError, UnicodeError):
            return None

    debugger = Debugger(lambda event: frontend.on_stop(event))
    frontend = DebuggerFrontend(
        debugger,
        input_fn=_debug_input,
        output_fn=lambda text: print(text, file=sys.stderr),
        source_loader=load_source,
    )
    for specification in breakpoints:
        source_name, separator, line_source = specification.rpartition(":")
        if not separator:
            source_name, line_source = filename, specification
        try:
            line_number = int(line_source)
        except ValueError:
            print(
                f"debug: invalid breakpoint '{specification}'",
                file=sys.stderr,
            )
            return 2
        if line_number < 1:
            print(
                f"debug: invalid breakpoint '{specification}'",
                file=sys.stderr,
            )
            return 2
        debugger.add_breakpoint(line_number, source_name)
    try:
        run_file(filename, debugger=debugger, engine=engine)
    except DebuggerExit:
        print("Debug session ended.", file=sys.stderr)
    except OSError as error:
        print(f"debug: {error}", file=sys.stderr)
        return 1
    return 0


def main():
    arguments, requested_color = console.strip_control_arguments(sys.argv[1:])
    try:
        console.configure(requested_color)
    except console.ColorChoiceError as error:
        print(f"YubaLANG: {error}", file=sys.stderr)
        sys.exit(2)
    sys.argv = [sys.argv[0], *arguments]

    engine_override: str | None = None
    arguments = sys.argv[1:]
    while arguments:
        argument = arguments[0]
        if argument == "--engine":
            if len(arguments) < 2:
                print(
                    "YubaLANG: --engine requires auto, interpreter, or bytecode",
                    file=sys.stderr,
                )
                sys.exit(2)
            engine_override = arguments[1]
            arguments = arguments[2:]
            continue
        if argument.startswith("--engine="):
            engine_override = argument.split("=", 1)[1]
            arguments = arguments[1:]
            continue
        break
    if engine_override is not None and engine_override not in (
        "auto", "interpreter", "bytecode",
    ):
        print(
            "YubaLANG: --engine must be auto, interpreter, or bytecode",
            file=sys.stderr,
        )
        sys.exit(2)
    if engine_override is not None:
        os.environ["YUBALANG_ENGINE"] = engine_override
    elif os.environ.get("YUBALANG_ENGINE") not in (
        None, "auto", "interpreter", "bytecode",
    ):
        print(
            "YubaLANG: YUBALANG_ENGINE must be auto, interpreter, or bytecode",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.argv = [sys.argv[0], *arguments]

    if len(sys.argv) == 2 and sys.argv[1] in ("--version", "-V", "version"):
        print(f"YubaLANG {VERSION}")
        return

    if len(sys.argv) == 3 and sys.argv[1] == "version" and sys.argv[2] == "--json":
        print(version_json())
        return

    if len(sys.argv) == 2 and sys.argv[1] == "--lsp":
        from lang.lsp import serve

        serve()
        return

    if len(sys.argv) >= 2 and sys.argv[1] == "init":
        if len(sys.argv) > 3:
            print("Usage: py YubaLANG.py init [directory]", file=sys.stderr)
            sys.exit(2)
        sys.exit(_init_project(sys.argv[2] if len(sys.argv) == 3 else None))

    if len(sys.argv) >= 2 and sys.argv[1] == "doc":
        arguments = sys.argv[2:]
        output_format = "markdown"
        output: str | None = None
        title = "YubaLANG API"
        positional: list[str] = []
        while arguments:
            argument = arguments.pop(0)
            if argument in ("--format", "-f"):
                if not arguments:
                    print("doc: --format requires markdown or html", file=sys.stderr)
                    sys.exit(2)
                output_format = arguments.pop(0)
            elif argument.startswith("--format="):
                output_format = argument.split("=", 1)[1]
            elif argument in ("--output", "-o"):
                if not arguments:
                    print("doc: --output requires a path", file=sys.stderr)
                    sys.exit(2)
                output = arguments.pop(0)
            elif argument.startswith("--output="):
                output = argument.split("=", 1)[1]
            elif argument in ("--title", "-t"):
                if not arguments:
                    print("doc: --title requires text", file=sys.stderr)
                    sys.exit(2)
                title = arguments.pop(0)
            elif argument.startswith("--title="):
                title = argument.split("=", 1)[1]
            elif argument.startswith("-"):
                print(f"doc: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
            else:
                positional.append(argument)
        if output_format not in ("markdown", "html"):
            print("doc: --format must be markdown or html", file=sys.stderr)
            sys.exit(2)
        if len(positional) > 1:
            print(
                "Usage: py YubaLANG.py doc [--format markdown|html] "
                "[--output PATH] [--title TEXT] [file.yl|directory]",
                file=sys.stderr,
            )
            sys.exit(2)
        sys.exit(
            _document_path(
                positional[0] if positional else ".",
                output_format,
                output,
                title,
            )
        )

    if len(sys.argv) >= 2 and sys.argv[1] == "profile":
        arguments = sys.argv[2:]
        json_output = False
        output: str | None = None
        trace = False
        positional: list[str] = []
        while arguments:
            argument = arguments.pop(0)
            if argument == "--json":
                json_output = True
            elif argument == "--trace":
                trace = True
            elif argument in ("--output", "-o"):
                if not arguments:
                    print("profile: --output requires a path", file=sys.stderr)
                    sys.exit(2)
                output = arguments.pop(0)
            elif argument.startswith("--output="):
                output = argument.split("=", 1)[1]
            elif argument.startswith("-"):
                print(f"profile: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
            else:
                positional.append(argument)
        if len(positional) != 1:
            print(
                "Usage: py YubaLANG.py profile [--json] [--trace] "
                "[--output PATH] <file.yl>",
                file=sys.stderr,
            )
            sys.exit(2)
        from lang.profiling import profile_file

        try:
            profile_file(
                positional[0],
                json_output=json_output,
                output_path=output,
                trace=trace,
            )
        except (OSError, UnicodeError) as error:
            print(f"profile: {error}", file=sys.stderr)
            sys.exit(1)
        return

    if len(sys.argv) >= 2 and sys.argv[1] == "repl":
        arguments = sys.argv[2:]
        debug = False
        while arguments:
            argument = arguments.pop(0)
            if argument == "--debug":
                debug = True
            else:
                print(f"repl: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
        debugger = None
        if debug:
            from lang.debugger import Debugger
            from lang.debugger_frontend import DebuggerFrontend

            def load_source(source_name: str) -> list[str] | None:
                try:
                    return Path(source_name).read_text(
                        encoding="utf-8-sig"
                    ).splitlines()
                except (OSError, UnicodeError):
                    return None

            frontend = DebuggerFrontend(
                Debugger(lambda event: frontend.on_stop(event)),
                input_fn=_debug_input,
                output_fn=lambda text: print(text, file=sys.stderr),
                source_loader=load_source,
            )
            debugger = frontend.debugger
        from lang.repl import run_repl

        run_repl(debugger=debugger)
        return

    if len(sys.argv) >= 2 and sys.argv[1] == "run":
        arguments = sys.argv[2:]
        program_args = []
        if "--" in arguments:
            separator = arguments.index("--")
            program_args = arguments[separator + 1:]
            arguments = arguments[:separator]
        if len(arguments) > 1:
            print(
                "Usage: py YubaLANG.py run [project-directory] [-- arguments...]",
                file=sys.stderr,
            )
            sys.exit(2)
        project_path = arguments[0] if arguments else "."
        sys.exit(_run_project(project_path, program_args, engine=engine_override))

    if len(sys.argv) >= 2 and sys.argv[1] in ("package", "pkg"):
        from lang.packages import run_package_command

        sys.exit(run_package_command(sys.argv[2:]))

    if len(sys.argv) >= 2 and sys.argv[1] == "check":
        arguments = sys.argv[2:]
        strict = False
        deny_warnings = False
        json_output = False
        positional: list[str] = []
        while arguments:
            argument = arguments.pop(0)
            if argument == "--strict":
                strict = True
            elif argument == "--deny-warnings":
                deny_warnings = True
            elif argument == "--json":
                json_output = True
            elif argument.startswith("-"):
                print(f"check: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
            else:
                positional.append(argument)
        if len(positional) != 1:
            print(
                "Usage: py YubaLANG.py check [--strict] [--deny-warnings] "
                "[--json] <file.yl>",
                file=sys.stderr,
            )
            sys.exit(2)
        sys.exit(
            _check_file(
                positional[0],
                strict=strict,
                deny_warnings=deny_warnings,
                json_output=json_output,
            )
        )

    if len(sys.argv) >= 2 and sys.argv[1] == "explain":
        if len(sys.argv) != 3:
            print("Usage: py YubaLANG.py explain <diagnostic-code>", file=sys.stderr)
            sys.exit(2)
        from lang.diagnostic_codes import explain_diagnostic

        explanation = explain_diagnostic(sys.argv[2])
        if explanation is None:
            print(f"explain: unknown diagnostic code: {sys.argv[2]}", file=sys.stderr)
            sys.exit(1)
        print(explanation)
        sys.exit(0)

    if len(sys.argv) >= 2 and sys.argv[1] == "debug":
        arguments = sys.argv[2:]
        breakpoints: list[str] = []
        positional: list[str] = []
        dap_mode = False
        while arguments:
            argument = arguments.pop(0)
            if argument in ("--break", "-b"):
                if not arguments:
                    print("debug: --break requires [file:]line", file=sys.stderr)
                    sys.exit(2)
                breakpoints.append(arguments.pop(0))
            elif argument == "--dap":
                dap_mode = True
            elif argument.startswith("-"):
                print(f"debug: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
            else:
                positional.append(argument)
        if dap_mode:
            if len(positional) > 1:
                print(
                    "Usage: py YubaLANG.py debug --dap [--break [file:]line]... "
                    "[file.yl]",
                    file=sys.stderr,
                )
                sys.exit(2)
            if breakpoints:
                print(
                    "debug: --break is supplied by the DAP client in --dap mode",
                    file=sys.stderr,
                )
                sys.exit(2)
            from lang.dap import serve as serve_dap

            serve_dap(
                default_program=positional[0] if positional else None,
                engine=engine_override,
            )
            return
        if len(positional) != 1:
            print(
                "Usage: py YubaLANG.py debug [--dap] [--break [file:]line]... <file.yl>",
                file=sys.stderr,
            )
            sys.exit(2)
        sys.exit(_debug_file(positional[0], breakpoints, engine=engine_override))

    if len(sys.argv) >= 2 and sys.argv[1] == "fmt":
        arguments = sys.argv[2:]
        check = False
        config_path: str | None = None
        positional: list[str] = []
        while arguments:
            argument = arguments.pop(0)
            if argument in ("--check", "--write"):
                check = argument == "--check"
            elif argument in ("--config", "-c"):
                if not arguments:
                    print("fmt: --config requires a path", file=sys.stderr)
                    sys.exit(2)
                config_path = arguments.pop(0)
            elif argument.startswith("--config="):
                config_path = argument.split("=", 1)[1]
            elif argument.startswith("-"):
                print(f"fmt: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
            else:
                positional.append(argument)
        if not positional:
            print(
                "Usage: py YubaLANG.py fmt [--check|--write] [--config PATH] "
                "<file.yl|directory>...",
                file=sys.stderr,
            )
            sys.exit(2)
        sys.exit(_format_paths(positional, check, config_path))

    if len(sys.argv) >= 2 and sys.argv[1] == "test":
        arguments = sys.argv[2:]
        filter_pattern = None
        output_format = "text"
        coverage = False
        jobs = 1
        timeout = 10.0
        junit_path = None
        min_coverage = None
        coverage_html = None
        debug_events = None
        path = Path("tests/cases")
        positional = []
        while arguments:
            argument = arguments.pop(0)
            if argument in ("--filter", "-k"):
                if not arguments:
                    print("test: --filter requires a pattern", file=sys.stderr)
                    sys.exit(2)
                filter_pattern = arguments.pop(0)
            elif argument == "--json":
                output_format = "json"
            elif argument == "--tap":
                output_format = "tap"
            elif argument == "--coverage":
                coverage = True
            elif argument in ("--jobs", "-j"):
                if not arguments:
                    print("test: --jobs requires a number", file=sys.stderr)
                    sys.exit(2)
                try:
                    jobs = int(arguments.pop(0))
                except ValueError:
                    print("test: --jobs requires a number", file=sys.stderr)
                    sys.exit(2)
                if jobs < 1:
                    print("test: --jobs must be at least 1", file=sys.stderr)
                    sys.exit(2)
            elif argument == "--timeout":
                if not arguments:
                    print("test: --timeout requires seconds", file=sys.stderr)
                    sys.exit(2)
                try:
                    timeout = float(arguments.pop(0))
                except ValueError:
                    print("test: --timeout requires seconds", file=sys.stderr)
                    sys.exit(2)
                if timeout <= 0:
                    print("test: --timeout must be positive", file=sys.stderr)
                    sys.exit(2)
            elif argument == "--junit":
                if not arguments:
                    print("test: --junit requires a path", file=sys.stderr)
                    sys.exit(2)
                junit_path = arguments.pop(0)
            elif argument.startswith("--junit="):
                junit_path = argument.split("=", 1)[1]
            elif argument == "--debug-events":
                if not arguments:
                    print("test: --debug-events requires a path", file=sys.stderr)
                    sys.exit(2)
                debug_events = arguments.pop(0)
            elif argument.startswith("--debug-events="):
                debug_events = argument.split("=", 1)[1]
            elif argument == "--min-coverage":
                if not arguments:
                    print("test: --min-coverage requires a percentage", file=sys.stderr)
                    sys.exit(2)
                try:
                    min_coverage = float(arguments.pop(0))
                except ValueError:
                    print("test: --min-coverage requires a percentage", file=sys.stderr)
                    sys.exit(2)
                if not 0 <= min_coverage <= 100:
                    print("test: --min-coverage must be between 0 and 100", file=sys.stderr)
                    sys.exit(2)
            elif argument == "--coverage-html":
                if not arguments:
                    print("test: --coverage-html requires a path", file=sys.stderr)
                    sys.exit(2)
                coverage_html = arguments.pop(0)
            elif argument.startswith("--coverage-html="):
                coverage_html = argument.split("=", 1)[1]
            elif argument.startswith("-"):
                print(f"test: unknown option: {argument}", file=sys.stderr)
                sys.exit(2)
            else:
                positional.append(argument)
        if len(positional) > 1:
            print(
                "Usage: py YubaLANG.py test [--filter PATTERN] "
                "[--json|--tap] [--coverage] [--jobs N] [--timeout SECONDS] "
                "[--junit PATH] [--min-coverage PERCENT] [--coverage-html DIR] "
                "[--debug-events PATH] "
                "[test-file.yl|test-directory]",
                file=sys.stderr,
            )
            sys.exit(2)
        if positional:
            path = Path(positional[0])
        from lang.test_runner import run_tests

        sys.exit(
            run_tests(
                path,
                filter_pattern,
                output_format,
                coverage,
                jobs,
                timeout,
                junit_path,
                min_coverage,
                debug_events,
                coverage_html,
            )
        )

    if len(sys.argv) < 2:
        print(
            "Usage: py YubaLANG.py [--engine=auto|interpreter|bytecode] <file.yl> "
            "[arguments...] | "
            "run [project-directory] [-- arguments...] | repl | --lsp | "
            "init [directory] | version [--json] | "
            "doc [--format markdown|html] [--output PATH] [path] | "
            "profile [--json] [--trace] [--output PATH] <file.yl> | "
            "check [--strict] [--deny-warnings] [--json] <file.yl> | "
            "explain <diagnostic-code> | "
            "debug [--dap] [--break [file:]line]... <file.yl> | "
            "fmt [--check|--write] <file.yl|directory>... | "
            "test [--filter PATTERN] [--json] [--coverage] [test-file.yl|test-directory] | "
            "package <init|add|remove|install|update|list|check>"
        )
        sys.exit(1)

    filename = sys.argv[1]

    from lang.interpreter import run_file

    run_file(filename, sys.argv[2:], engine=engine_override)


if __name__ == "__main__":
    main()