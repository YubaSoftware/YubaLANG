"""Discovery and execution of in-language ``test``/``expect`` blocks."""

from __future__ import annotations

from dataclasses import dataclass, field
import contextlib
import io
from typing import Any

from .interpreter import execute_lines
from .runtime import Runtime
from .syntax import tokenize_line


@dataclass
class TestBlock:
    """One ``test``/``endtest`` block extracted from a source file."""

    name: str
    line: int
    body: list[str] = field(default_factory=list)
    line_numbers: list[int] = field(default_factory=list)


@dataclass
class InLanguageTestResult:
    name: str
    status: str
    detail: str = ""
    output: str = ""
    line: int = 0
    coverage: dict[str, dict[int, int]] = field(default_factory=dict)
    branches: dict[str, set[int]] = field(default_factory=dict)
    functions: dict[str, dict[str, int]] = field(default_factory=dict)


def _command(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return []
    try:
        return tokenize_line(stripped)
    except SyntaxError:
        return []


def split_tests(source: str) -> tuple[list[str], list[TestBlock]]:
    """Return source with test blocks blanked, plus the extracted blocks."""
    lines = source.splitlines()
    main = list(lines)
    tests: list[TestBlock] = []
    index = 0
    while index < len(lines):
        parts = _command(lines[index])
        if not parts or parts[0] != "test":
            index += 1
            continue
        if len(parts) < 2:
            raise SyntaxError(
                f"line {index + 1}: Usage: test <name>"
            )
        name = " ".join(parts[1:]).strip().strip("'\"")
        start = index
        depth = 1
        index += 1
        block = TestBlock(name=name, line=start + 1)
        while index < len(lines):
            nested = _command(lines[index])
            command = nested[0] if nested else ""
            if command == "test":
                depth += 1
            elif command == "endtest":
                depth -= 1
                if depth == 0:
                    break
            block.body.append(lines[index])
            block.line_numbers.append(index + 1)
            index += 1
        if depth != 0:
            raise SyntaxError(
                f"line {start + 1}: missing endtest for test '{name}'"
            )
        tests.append(block)
        for blank in range(start, index + 1):
            main[blank] = ""
        index += 1
    return main, tests


def has_tests(source: str) -> bool:
    """Return whether the source contains at least one test block."""
    try:
        _, tests = split_tests(source)
    except SyntaxError:
        return False
    return bool(tests)


def _cancel_pending_tasks(runtime: Runtime, start_index: int) -> None:
    for task in runtime.async_tasks[start_index:]:
        if task.pending and not task.cancelled:
            try:
                task.cancel()
            except Exception:
                pass


def _cleanup_new_resources(
    runtime: Runtime, previous_ids: set[int]
) -> BaseException | None:
    first_error: BaseException | None = None
    resources = [
        resource for resource in runtime.resources
        if id(resource) not in previous_ids
    ]
    for resource in reversed(resources):
        if not any(tracked is resource for tracked in runtime.resources):
            continue
        try:
            runtime.close_resource(resource)
        except BaseException as error:
            if first_error is None:
                first_error = error
    return first_error


def run_in_language_tests(
    source: str,
    source_name: str,
    filter_pattern: str | None = None,
    coverage: bool = False,
    debug_events: str | None = None,
    timeout: float | None = None,
) -> list[InLanguageTestResult]:
    """Execute every test block in ``source`` and return structured results."""
    source = source.lstrip("\ufeff")
    try:
        main, tests = split_tests(source)
    except SyntaxError as error:
        return [InLanguageTestResult("<parse>", "ERROR", str(error), line=1)]
    if not tests:
        return []

    pattern = filter_pattern.casefold() if filter_pattern else None
    selected = [
        test for test in tests
        if pattern is None or pattern in test.name.casefold()
    ]
    if not selected:
        return []

    runtime = Runtime()
    if coverage:
        from .coverage import CoverageCollector

        runtime.coverage = CoverageCollector()
    if debug_events:
        from .debugger import Debugger, open_event_stream

        sink = open_event_stream(debug_events, append=True)
        runtime.debugger = Debugger(
            lambda event: None, event_sink=sink.write
        )
    setup_error: str | None = None
    try:
        try:
            if timeout is not None:
                runtime.set_timeout(timeout)
            execute_lines(main, runtime, source_name)
        except SystemExit as error:
            setup_error = f"setup failed: {error}"
        except TimeoutError as error:
            if timeout is not None and str(error).startswith("Runtime timed out"):
                setup_error = (
                    f"setup timed out after {timeout:g} seconds; "
                    f"{runtime.async_diagnostics()}"
                )
            else:
                setup_error = f"setup failed: {error}"
        except Exception as error:  # setup failures become test errors
            setup_error = f"setup failed: {error}"
        finally:
            runtime.set_timeout(None)

        results: list[InLanguageTestResult] = []
        for test in selected:
            if setup_error is not None:
                results.append(
                    InLanguageTestResult(
                        test.name, "ERROR", setup_error, line=test.line
                    )
                )
                continue
            output = io.StringIO()
            status = "PASS"
            detail = ""
            timed_out = False
            runtime.in_test = True
            runtime.test_name = test.name
            task_start = len(runtime.async_tasks)
            previous_resource_ids = {
                id(resource) for resource in runtime.resources
            }
            cleanup_error: BaseException | None = None
            try:
                if timeout is not None:
                    runtime.set_timeout(timeout)
                with contextlib.redirect_stdout(output):
                    with runtime.scope():
                        execute_lines(
                            test.body,
                            runtime,
                            source_name,
                            test.line_numbers,
                        )
            except SystemExit as error:
                status = "ERROR"
                detail = f"test aborted: {error}"
            except TimeoutError as error:
                if timeout is not None and str(error).startswith("Runtime timed out"):
                    status = "ERROR"
                    timed_out = True
                    detail = (
                        f"timed out after {timeout:g} seconds; "
                        f"{runtime.async_diagnostics()}"
                    )
                else:
                    status = "FAIL"
                    detail = str(error)
            except Exception as error:  # user test failures are data
                status = "FAIL"
                detail = str(error)
            finally:
                runtime.set_timeout(None)
                runtime.in_test = False
                runtime.test_name = None
                _cancel_pending_tasks(runtime, task_start)
                cleanup_error = _cleanup_new_resources(
                    runtime, previous_resource_ids
                )
            if cleanup_error is not None and status == "PASS":
                status = "ERROR"
                detail = f"cleanup failed: {cleanup_error}"
            if status == "PASS":
                unhandled = next(
                    (
                        task for task in runtime.async_tasks[task_start:]
                        if task.error is not None
                        and not task.awaited
                        and not task.cancelled
                    ),
                    None,
                )
                if unhandled is not None:
                    status = "FAIL"
                    detail = f"unhandled async task failure: {unhandled.error}"
            partial_output = output.getvalue()
            if timed_out and partial_output:
                detail += "\npartial output:\n" + partial_output.rstrip()
            results.append(
                InLanguageTestResult(
                    test.name,
                    status,
                    detail,
                    partial_output,
                    test.line,
                )
            )
        if runtime.coverage is not None:
            hits = getattr(runtime.coverage, "hits", {})
            branches = getattr(runtime.coverage, "branches", {})
            functions = getattr(runtime.coverage, "functions", {})
            for result in results:
                result.coverage = {
                    name: dict(file_hits)
                    for name, file_hits in hits.items()
                }
                result.branches = {
                    name: set(lines)
                    for name, lines in branches.items()
                }
                result.functions = {
                    name: dict(function_counts)
                    for name, function_counts in functions.items()
                }
        return results
    finally:
        runtime.in_test = False
        runtime.test_name = None
        try:
            runtime.close_resources()
        except Exception:  # cleanup errors must not hide test results
            pass
