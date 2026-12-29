"""Discovery and execution of YubaLANG tests.

The runner supports output-based fixtures (``name.yl`` paired with
``name.expected.txt``) and in-language ``test``/``expect`` blocks. Both forms
share filtering, parallel execution, timeouts, hooks, coverage, and reporting.
"""

from __future__ import annotations

import concurrent.futures
import difflib
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path

from .coverage import (
    COVERAGE_ENVIRONMENT_VARIABLE,
    display_path,
    read_coverage,
    read_coverage_branches,
    read_coverage_functions,
    summarize_coverage,
    write_coverage_html,
)
from .in_language_tests import has_tests, run_in_language_tests


TEST_TIMEOUT_SECONDS = 10.0
_HOOK_NAMES = frozenset({"_setup.yl", "_teardown.yl"})
_HOOK_SUFFIXES = (".setup.yl", ".teardown.yl")


@dataclass
class CaseResult:
    name: str
    status: str
    detail: str = ""
    expected: str = ""
    actual: str = ""
    coverage: dict[str, dict[int, int]] = field(default_factory=dict)
    branches: dict[str, set[int]] = field(default_factory=dict)
    functions: dict[str, dict[str, int]] = field(default_factory=dict)


def _interpreter_command(program: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, str(program)]
    entry_point = Path(__file__).resolve().parent.parent / "YubaLANG.py"
    return [sys.executable, str(entry_point), str(program)]


def _normalize_newlines(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _first_difference(expected: str, actual: str) -> str:
    expected_lines = expected.splitlines()
    actual_lines = actual.splitlines()
    for index, (expected_line, actual_line) in enumerate(
        zip(expected_lines, actual_lines), start=1
    ):
        if expected_line != actual_line:
            return f"line {index}: expected {expected_line!r}, got {actual_line!r}"
    if len(expected_lines) != len(actual_lines):
        index = min(len(expected_lines), len(actual_lines)) + 1
        expected_line = expected_lines[index - 1] if index <= len(expected_lines) else "<end of output>"
        actual_line = actual_lines[index - 1] if index <= len(actual_lines) else "<end of output>"
        return f"line {index}: expected {expected_line!r}, got {actual_line!r}"
    return f"line {max(1, len(expected_lines))}: trailing newline differs"


def _is_hook_file(path: Path) -> bool:
    return path.name in _HOOK_NAMES or path.name.endswith(_HOOK_SUFFIXES)


def _timeout_grace(timeout: float) -> float:
    """Allow the interpreter to start and self-diagnose before the host kills it."""
    return max(20.0, min(30.0, timeout * 0.25))


def _partial_output(stdout: object, stderr: object) -> str:
    pieces: list[str] = []
    for stream in (stdout, stderr):
        if stream is None:
            continue
        if isinstance(stream, bytes):
            text = stream.decode("utf-8", errors="replace")
        else:
            text = str(stream)
        normalized = _normalize_newlines(text)
        if normalized:
            pieces.append(normalized)
    return "".join(pieces).strip()


def _timeout_detail(
    timeout: float, stdout: object, stderr: object, prefix: str = ""
) -> str:
    detail = f"{prefix}timed out after {timeout:g} seconds"
    partial = _partial_output(stdout, stderr)
    if partial:
        return detail + "\npartial output:\n" + partial
    return detail + "\nno partial output or async diagnostics were captured"


def _run_hook(path: Path, timeout: float) -> str | None:
    """Run one setup/teardown hook; return an error message or ``None``."""
    if not path.is_file():
        return None
    environment = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "YUBALANG_TEST_TIMEOUT": f"{timeout:g}",
    }
    try:
        result = subprocess.run(
            _interpreter_command(path),
            cwd=path.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=timeout + _timeout_grace(timeout),
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        return _timeout_detail(
            timeout,
            getattr(error, "stdout", None),
            getattr(error, "stderr", None),
            prefix=f"{path.name}: ",
        )
    except (OSError, UnicodeError) as error:
        return f"{path.name}: {error}"
    if result.returncode != 0:
        detail = _normalize_newlines(result.stdout + result.stderr).strip()
        return f"{path.name} failed: {detail or result.returncode}"
    return None


def _file_hook(program: Path, kind: str) -> Path:
    return program.with_name(f"{program.stem}.{kind}.yl")


def _directory_hook(program: Path, kind: str) -> Path:
    return program.parent / f"_{kind}.yl"


def _hooks_for(program: Path, kind: str) -> list[Path]:
    file_hook = _file_hook(program, kind)
    if file_hook.is_file():
        return [file_hook]
    directory_hook = _directory_hook(program, kind)
    if directory_hook.is_file():
        return [directory_hook]
    return []


def _run_output_case(
    program: Path, coverage: bool, timeout: float, debug_events: str | None = None
) -> CaseResult:
    name = program.name
    expected_file = program.with_suffix(".expected.txt")
    if not expected_file.is_file():
        return CaseResult(
            name, "ERROR", f"missing expected-output file: {expected_file}"
        )

    coverage_path: str | None = None
    coverage_hits: dict[str, dict[int, int]] = {}
    coverage_branches: dict[str, set[int]] = {}
    coverage_functions: dict[str, dict[str, int]] = {}
    environment = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "YUBALANG_TEST_TIMEOUT": f"{timeout:g}",
    }
    if debug_events:
        environment["YUBALANG_DEBUG_EVENTS"] = debug_events
    try:
        with expected_file.open("r", encoding="utf-8", newline="") as source:
            expected = _normalize_newlines(source.read())
        if coverage:
            handle, coverage_path = tempfile.mkstemp(
                prefix="yubalang-coverage-", suffix=".json"
            )
            os.close(handle)
            environment[COVERAGE_ENVIRONMENT_VARIABLE] = coverage_path
        result = subprocess.run(
            _interpreter_command(program),
            cwd=program.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=timeout + _timeout_grace(timeout),
            check=False,
        )
        if coverage_path is not None:
            coverage_hits = read_coverage(coverage_path)
            coverage_branches = read_coverage_branches(coverage_path)
            coverage_functions = read_coverage_functions(coverage_path)
    except (OSError, UnicodeError) as error:
        return CaseResult(name, "ERROR", str(error))
    except subprocess.TimeoutExpired as error:
        return CaseResult(
            name,
            "ERROR",
            _timeout_detail(
                timeout,
                getattr(error, "stdout", None),
                getattr(error, "stderr", None),
            ),
        )
    finally:
        if coverage_path is not None:
            try:
                os.unlink(coverage_path)
            except OSError:
                pass

    actual = _normalize_newlines(result.stdout)
    if result.returncode != 0:
        detail = _normalize_newlines(result.stdout + result.stderr).strip()
        if not detail:
            detail = f"interpreter exited with status {result.returncode}"
        return CaseResult(
            name, "ERROR", detail, expected, actual, coverage_hits,
            coverage_branches, coverage_functions,
        )
    if actual != expected:
        return CaseResult(
            name,
            "FAIL",
            _first_difference(expected, actual),
            expected,
            actual,
            coverage_hits,
            coverage_branches,
            coverage_functions,
        )
    return CaseResult(
        name, "PASS", "", expected, actual, coverage_hits,
        coverage_branches, coverage_functions,
    )


def _run_in_language_case(
    program: Path,
    source: str,
    filter_pattern: str | None,
    coverage: bool,
    debug_events: str | None = None,
    timeout: float | None = None,
) -> list[CaseResult]:
    results = run_in_language_tests(
        source, str(program), filter_pattern, coverage, debug_events, timeout
    )
    cases: list[CaseResult] = []
    for result in results:
        cases.append(
            CaseResult(
                f"{program.name}::{result.name}",
                result.status,
                result.detail,
                "",
                result.output,
                result.coverage,
                result.branches,
                result.functions,
            )
        )
    return cases


def _merge_coverage(
    target: dict[str, dict[int, int]], source: dict[str, dict[int, int]]
) -> None:
    for source_name, file_hits in source.items():
        merged = target.setdefault(source_name, {})
        for line_number, hit_count in file_hits.items():
            merged[line_number] = merged.get(line_number, 0) + hit_count


def _merge_branches(
    target: dict[str, set[int]], source: dict[str, set[int]]
) -> None:
    for source_name, lines in source.items():
        target.setdefault(source_name, set()).update(lines)


def _merge_functions(
    target: dict[str, dict[str, int]], source: dict[str, dict[str, int]]
) -> None:
    for source_name, file_functions in source.items():
        merged = target.setdefault(source_name, {})
        for function_name, hit_count in file_functions.items():
            merged[function_name] = merged.get(function_name, 0) + hit_count


def _junit_xml(cases: list[CaseResult], elapsed: float) -> str:
    suite = ElementTree.Element(
        "testsuite",
        {
            "name": "YubaLANG",
            "tests": str(len(cases)),
            "failures": str(sum(case.status == "FAIL" for case in cases)),
            "errors": str(sum(case.status == "ERROR" for case in cases)),
            "time": f"{elapsed:.3f}",
        },
    )
    for case in cases:
        file_name, _, test_name = case.name.partition("::")
        element = ElementTree.SubElement(
            suite,
            "testcase",
            {
                "classname": file_name,
                "name": test_name or file_name,
                "time": "0",
            },
        )
        if case.status == "FAIL":
            failure = ElementTree.SubElement(
                element, "failure", {"message": case.detail}
            )
            failure.text = case.detail
        elif case.status == "ERROR":
            error = ElementTree.SubElement(
                element, "error", {"message": case.detail}
            )
            error.text = case.detail
    return ElementTree.tostring(suite, encoding="unicode")


def _tap(cases: list[CaseResult]) -> str:
    lines = ["TAP version 13", f"1..{len(cases)}"]
    for index, case in enumerate(cases, start=1):
        status = "ok" if case.status == "PASS" else "not ok"
        lines.append(f"{status} {index} - {case.name}")
        if case.status != "PASS":
            lines.append("  ---")
            lines.append(
                "  message: " + json.dumps(case.detail, ensure_ascii=False)
            )
            lines.append(f"  status: {case.status}")
            lines.append("  ...")
    return "\n".join(lines)


def _print_case(case: CaseResult, coverage: bool) -> None:
    print(f"{case.status}: {case.name}")
    if case.detail:
        print(f"  {case.detail}")
    if case.status == "FAIL":
        print("\n".join(difflib.unified_diff(
            case.expected.splitlines(), case.actual.splitlines(),
            fromfile="expected", tofile="actual", lineterm="",
        )))


def run_tests(
    path: Path,
    filter_pattern: str | None = None,
    output_format: str = "text",
    coverage: bool = False,
    jobs: int = 1,
    timeout: float = TEST_TIMEOUT_SECONDS,
    junit_path: str | None = None,
    min_coverage: float | None = None,
    debug_events: str | None = None,
    coverage_html: str | None = None,
) -> int:
    """Run all tests under a directory, or one test file."""
    path = path.resolve()
    if min_coverage is not None or coverage_html is not None:
        coverage = True

    if path.is_file() and path.suffix == ".yl":
        programs = [path]
    elif path.is_dir():
        programs = sorted(
            candidate for candidate in path.rglob("*.yl")
            if not _is_hook_file(candidate)
        )
    else:
        print(f"test: not a .yl file or directory: {path}", file=sys.stderr)
        return 2

    root = path if path.is_dir() else path.parent
    sources: dict[Path, str] = {}
    selected: list[Path] = []
    for program in programs:
        try:
            source = program.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            source = ""
        sources[program] = source
        relative = str(program.relative_to(root)) if root in program.parents else program.name
        pattern = filter_pattern.casefold() if filter_pattern else None
        if pattern is None or pattern in relative.casefold():
            selected.append(program)
            continue
        if has_tests(source) and pattern in source.casefold():
            selected.append(program)
    programs = selected

    if not programs:
        if output_format == "json":
            print(json.dumps({
                "path": str(path), "filter": filter_pattern,
                "counts": {"PASS": 0, "FAIL": 0, "ERROR": 0}, "tests": [],
            }, indent=2))
        else:
            message = "no .yl tests matched" if filter_pattern else "no .yl tests found"
            print(f"test: {message} in {path}", file=sys.stderr)
        return 1

    started = time.perf_counter()
    indexed: dict[int, list[CaseResult]] = {}
    pending: list[tuple[int, Path]] = []
    coverage_hits: dict[str, dict[int, int]] = {}
    coverage_branches: dict[str, set[int]] = {}
    coverage_functions: dict[str, dict[str, int]] = {}

    for index, program in enumerate(programs):
        source = sources[program]
        if has_tests(source):
            hook_error = None
            for hook in _hooks_for(program, "setup"):
                hook_error = _run_hook(hook, timeout)
                if hook_error:
                    break
            if hook_error:
                indexed[index] = [CaseResult(program.name, "ERROR", hook_error)]
                continue
            indexed[index] = _run_in_language_case(
                program, source, filter_pattern, coverage, debug_events, timeout
            )
            for hook in _hooks_for(program, "teardown"):
                hook_error = _run_hook(hook, timeout)
                if hook_error:
                    indexed[index].append(
                        CaseResult(program.name, "ERROR", hook_error)
                    )
        else:
            pending.append((index, program))

    def run_output(index_program: tuple[int, Path]) -> tuple[int, CaseResult]:
        index, program = index_program
        hook_error = None
        for hook in _hooks_for(program, "setup"):
            hook_error = _run_hook(hook, timeout)
            if hook_error:
                break
        if hook_error:
            return index, CaseResult(program.name, "ERROR", hook_error)
        result = _run_output_case(program, coverage, timeout, debug_events)
        for hook in _hooks_for(program, "teardown"):
            teardown_error = _run_hook(hook, timeout)
            if teardown_error:
                result = CaseResult(
                    program.name, "ERROR", teardown_error,
                    result.expected, result.actual,
                    result.coverage, result.branches, result.functions,
                )
        return index, result

    if jobs > 1 and len(pending) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as executor:
            for index, result in executor.map(run_output, pending):
                indexed[index] = [result]
    else:
        for item in pending:
            index, result = run_output(item)
            indexed[index] = [result]

    cases: list[CaseResult] = []
    for index in sorted(indexed):
        for case in indexed[index]:
            cases.append(case)
            _merge_coverage(coverage_hits, case.coverage)
            _merge_branches(coverage_branches, case.branches)
            _merge_functions(coverage_functions, case.functions)

    counts = {"PASS": 0, "FAIL": 0, "ERROR": 0}
    for case in cases:
        counts[case.status] += 1

    elapsed = time.perf_counter() - started
    summary = (
        summarize_coverage(
            coverage_hits, programs, root, coverage_branches,
            coverage_functions,
        )
        if coverage else None
    )

    if output_format == "tap":
        print(_tap(cases))
    elif output_format == "json":
        report = {
            "path": str(path),
            "filter": filter_pattern,
            "counts": counts,
            "tests": [
                {
                    "name": case.name,
                    "status": case.status,
                    "detail": case.detail,
                    "expected": case.expected,
                    "actual": case.actual,
                    **(
                        {
                            "coverage": {
                                display_path(source_name, root): sorted(file_hits)
                                for source_name, file_hits in sorted(
                                    case.coverage.items()
                                )
                            }
                        }
                        if coverage else {}
                    ),
                }
                for case in cases
            ],
        }
        if summary is not None:
            report["coverage"] = summary
        print(json.dumps(report, indent=2))
    else:
        for case in cases:
            _print_case(case, coverage)
        print(
            f"Results: {counts['PASS']} passed, {counts['FAIL']} failed, "
            f"{counts['ERROR']} errored"
        )
        if summary is not None:
            print(
                f"Coverage: {summary['percent']:.1f}% "
                f"({summary['covered']}/{summary['total']} executable lines)"
            )
            branches = summary.get("branches", {})
            if branches.get("total"):
                print(
                    f"Branches: {branches['percent']:.1f}% "
                    f"({branches['covered']}/{branches['total']} branches)"
                )
            functions = summary.get("functions", {})
            if functions.get("total"):
                print(
                    f"Functions: {functions['percent']:.1f}% "
                    f"({functions['covered']}/{functions['total']} functions)"
                )
            for file_report in summary["files"]:
                line = (
                    f"  {file_report['path']}: "
                    f"{file_report['percent']:.1f}% "
                    f"({file_report['covered']}/{file_report['total']})"
                )
                branch_report = file_report.get("branches", {})
                if branch_report.get("total"):
                    line += (
                        f", branches {branch_report['percent']:.1f}% "
                        f"({branch_report['covered']}/{branch_report['total']})"
                    )
                function_report = file_report.get("functions", {})
                if function_report.get("total"):
                    line += (
                        f", functions {function_report['percent']:.1f}% "
                        f"({function_report['covered']}/{function_report['total']})"
                    )
                print(line)

    if junit_path:
        try:
            destination = Path(junit_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(_junit_xml(cases, elapsed), encoding="utf-8")
        except OSError as error:
            print(f"test: cannot write JUnit report: {error}", file=sys.stderr)
            return 1

    if coverage_html and summary is not None:
        try:
            write_coverage_html(
                coverage_html,
                summary,
                coverage_hits,
                root,
                coverage_branches,
                coverage_functions,
            )
        except OSError as error:
            print(f"test: cannot write HTML coverage report: {error}", file=sys.stderr)
            return 1

    failed = bool(counts["FAIL"] or counts["ERROR"])
    if min_coverage is not None and summary is not None:
        if summary["percent"] < min_coverage:
            print(
                f"Coverage {summary['percent']:.1f}% is below the required "
                f"{min_coverage:.1f}%.",
                file=sys.stderr,
            )
            failed = True
    return 1 if failed else 0
