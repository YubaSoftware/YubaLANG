"""Source-level line coverage collection for YubaLANG programs and tests."""

from dataclasses import dataclass, field
import html
import json
from pathlib import Path
from typing import Any, Iterable

from .syntax import tokenize_line


COVERAGE_VERSION = 1
COVERAGE_ENVIRONMENT_VARIABLE = "YUBALANG_COVERAGE_FILE"

_STRUCTURAL_COMMANDS = frozenset(
    {
        "elseif", "else", "endif", "catch", "finally", "endfunc", "endloop",
        "endtry", "enddefer", "endmethod", "endconstructor", "endtest",
    }
)


@dataclass
class CoverageCollector:
    """Record executed source lines, selected branches, and invoked functions."""

    hits: dict[str, dict[int, int]] = field(default_factory=dict)
    branches: dict[str, set[int]] = field(default_factory=dict)
    functions: dict[str, dict[str, int]] = field(default_factory=dict)

    def record(self, source_name: str, line_number: int) -> None:
        file_hits = self.hits.setdefault(source_name, {})
        file_hits[line_number] = file_hits.get(line_number, 0) + 1

    def record_branch(self, source_name: str, line_number: int) -> None:
        self.branches.setdefault(source_name, set()).add(line_number)

    def record_function(self, source_name: str, function_name: str) -> None:
        file_functions = self.functions.setdefault(source_name, {})
        file_functions[function_name] = file_functions.get(function_name, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": COVERAGE_VERSION,
            "files": {
                source_name: {
                    str(line_number): count
                    for line_number, count in sorted(file_hits.items())
                }
                for source_name, file_hits in sorted(self.hits.items())
            },
        }
        if self.branches:
            payload["branches"] = {
                source_name: sorted(lines)
                for source_name, lines in sorted(self.branches.items())
            }
        if self.functions:
            payload["functions"] = {
                source_name: {
                    function_name: count
                    for function_name, count in sorted(file_functions.items())
                }
                for source_name, file_functions in sorted(self.functions.items())
            }
        return payload


def write_coverage(path: str | Path, collector: CoverageCollector) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(collector.as_dict(), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporary.replace(destination)


def read_coverage(path: str | Path) -> dict[str, dict[int, int]]:
    """Read a coverage side-channel file into source-name to line-count maps."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        return {}
    result: dict[str, dict[int, int]] = {}
    for source_name, file_hits in files.items():
        if not isinstance(source_name, str) or not isinstance(file_hits, dict):
            continue
        counts: dict[int, int] = {}
        for line_number, count in file_hits.items():
            try:
                line = int(line_number)
                hits = int(count)
            except (TypeError, ValueError):
                continue
            if line > 0 and hits > 0:
                counts[line] = hits
        result[source_name] = counts
    return result


def read_coverage_branches(path: str | Path) -> dict[str, set[int]]:
    """Read the selected-branch side channel from a coverage file."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    branches = payload.get("branches") if isinstance(payload, dict) else None
    if not isinstance(branches, dict):
        return {}
    result: dict[str, set[int]] = {}
    for source_name, lines in branches.items():
        if not isinstance(source_name, str) or not isinstance(lines, list):
            continue
        result[source_name] = {
            int(line) for line in lines
            if isinstance(line, int) and line > 0
        }
    return result


def read_coverage_functions(path: str | Path) -> dict[str, dict[str, int]]:
    """Read the invoked-function side channel from a coverage file."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    functions = payload.get("functions") if isinstance(payload, dict) else None
    if not isinstance(functions, dict):
        return {}
    result: dict[str, dict[str, int]] = {}
    for source_name, file_functions in functions.items():
        if not isinstance(source_name, str) or not isinstance(file_functions, dict):
            continue
        counts: dict[str, int] = {}
        for function_name, count in file_functions.items():
            if not isinstance(function_name, str):
                continue
            try:
                hits = int(count)
            except (TypeError, ValueError):
                continue
            if hits > 0:
                counts[function_name] = hits
        result[source_name] = counts
    return result


def function_definitions(source: str) -> dict[str, int]:
    """Return user-defined function and method names mapped to line numbers."""
    result: dict[str, int] = {}
    for line_number, line in enumerate(source.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            parts = tokenize_line(stripped)
        except SyntaxError:
            continue
        if not parts:
            continue
        if parts[0] == "async" and len(parts) >= 2 and parts[1] == "func":
            parts = parts[1:]
        if parts[0] == "func":
            if len(parts) >= 3 and parts[1] == "define":
                name = parts[2]
            elif len(parts) >= 4 and parts[1:3] == ("private", "define"):
                name = parts[3]
            else:
                continue
            name = name.split("<", 1)[0]
            if name:
                result.setdefault(name, line_number)
        elif parts[0] == "record" and len(parts) >= 3:
            if parts[1] == "method" and len(parts) >= 4:
                result.setdefault(f"{parts[2]}.{parts[3]}", line_number)
            elif parts[1] == "constructor":
                result.setdefault(f"{parts[2]}.__init__", line_number)
    return result


_BRANCH_COMMANDS = frozenset({"if", "elseif", "else", "case"})


def branch_lines(source: str) -> list[int]:
    """Return one-based branch-header lines for ``if`` and ``match`` blocks."""
    result: list[int] = []
    for line_number, line in enumerate(source.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            parts = tokenize_line(stripped)
        except SyntaxError:
            continue
        if parts and parts[0] in _BRANCH_COMMANDS:
            result.append(line_number)
    return result


def executable_lines(source: str) -> list[int]:
    """Return one-based line numbers that the interpreter can execute.

    Blank lines, comments, and branch/block terminators are excluded. Branch
    bodies and statements inside function definitions remain executable.
    """
    result: list[int] = []
    for line_number, line in enumerate(source.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            parts = tokenize_line(stripped)
        except SyntaxError:
            parts = ()
        if parts and parts[0] in _STRUCTURAL_COMMANDS:
            continue
        result.append(line_number)
    return result


def display_path(source_name: str, root: Path) -> str:
    path = Path(source_name)
    try:
        relative = path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return str(path)
    return str(relative)


def summarize_coverage(
    coverage: dict[str, dict[int, int]],
    source_paths: Iterable[str | Path],
    root: Path,
    branches: dict[str, set[int]] | None = None,
    functions: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Build a deterministic report from collected hits and source files."""
    normalized_coverage: dict[str, dict[int, int]] = {}
    for source_name, file_hits in coverage.items():
        path = str(Path(source_name).resolve())
        normalized_hits = normalized_coverage.setdefault(path, {})
        for line_number, count in file_hits.items():
            normalized_hits[line_number] = normalized_hits.get(line_number, 0) + count
    normalized_branches: dict[str, set[int]] = {}
    for source_name, lines in (branches or {}).items():
        path = str(Path(source_name).resolve())
        normalized_branches.setdefault(path, set()).update(lines)
    normalized_functions: dict[str, dict[str, int]] = {}
    for source_name, file_functions in (functions or {}).items():
        path = str(Path(source_name).resolve())
        normalized_file = normalized_functions.setdefault(path, {})
        for function_name, count in file_functions.items():
            normalized_file[function_name] = (
                normalized_file.get(function_name, 0) + count
            )

    paths = set(normalized_coverage)
    paths.update(normalized_branches)
    paths.update(normalized_functions)
    paths.update(str(Path(path).resolve()) for path in source_paths)

    files = []
    total_lines = 0
    covered_lines = 0
    total_branches = 0
    covered_branches = 0
    total_functions = 0
    covered_functions = 0
    for path in sorted(paths):
        try:
            source = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
        executable = executable_lines(source)
        hits = normalized_coverage.get(path, {})
        uncovered = [line for line in executable if line not in hits]
        covered = len(executable) - len(uncovered)
        total_lines += len(executable)
        covered_lines += covered
        percent = (covered / len(executable) * 100.0) if executable else 100.0

        branchable = branch_lines(source)
        selected = normalized_branches.get(path, set())
        branch_covered = len([line for line in branchable if line in selected])
        branch_total = len(branchable)
        total_branches += branch_total
        covered_branches += branch_covered
        branch_percent = (
            branch_covered / branch_total * 100.0 if branch_total else 100.0
        )
        definitions = function_definitions(source)
        function_hits = normalized_functions.get(path, {})
        function_uncovered = [
            name for name in definitions if function_hits.get(name, 0) <= 0
        ]
        function_covered = len(definitions) - len(function_uncovered)
        function_total = len(definitions)
        total_functions += function_total
        covered_functions += function_covered
        function_percent = (
            function_covered / function_total * 100.0
            if function_total else 100.0
        )
        files.append({
            "path": display_path(path, root),
            "covered": covered,
            "total": len(executable),
            "percent": round(percent, 1),
            "uncovered": uncovered,
            **(
                {
                    "branches": {
                        "covered": branch_covered,
                        "total": branch_total,
                        "percent": round(branch_percent, 1),
                    }
                }
                if branch_total else {}
            ),
            **(
                {
                    "functions": {
                        "covered": function_covered,
                        "total": function_total,
                        "percent": round(function_percent, 1),
                        "uncovered": function_uncovered,
                    }
                }
                if function_total else {}
            ),
        })

    percent = (covered_lines / total_lines * 100.0) if total_lines else 100.0
    branch_percent = (
        covered_branches / total_branches * 100.0 if total_branches else 100.0
    )
    function_percent = (
        covered_functions / total_functions * 100.0 if total_functions else 100.0
    )
    report: dict[str, Any] = {
        "covered": covered_lines,
        "total": total_lines,
        "percent": round(percent, 1),
        "files": files,
    }
    if total_branches:
        report["branches"] = {
            "covered": covered_branches,
            "total": total_branches,
            "percent": round(branch_percent, 1),
        }
    if total_functions:
        report["functions"] = {
            "covered": covered_functions,
            "total": total_functions,
            "percent": round(function_percent, 1),
        }
    return report


def _html_page(title: str, body: str) -> str:
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"en\">\n"
        "<head>\n"
        "<meta charset=\"utf-8\">\n"
        f"<title>{html.escape(title)}</title>\n"
        "<style>\n"
        "body { font-family: system-ui, sans-serif; margin: 2rem; color: #1f2937; }\n"
        "table { border-collapse: collapse; width: 100%; }\n"
        "th, td { border: 1px solid #d1d5db; padding: 0.35rem 0.6rem; text-align: left; }\n"
        "th { background: #f3f4f6; }\n"
        ".hit { background: #ecfdf5; }\n"
        ".miss { background: #fef2f2; }\n"
        ".branch { outline: 2px solid #f59e0b; }\n"
        ".function { outline: 2px solid #3b82f6; }\n"
        ".lineno { color: #6b7280; text-align: right; user-select: none; }\n"
        "pre { margin: 0; white-space: pre-wrap; }\n"
        "a { color: #1d4ed8; }\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{html.escape(title)}</h1>\n"
        f"{body}"
        "</body>\n"
        "</html>\n"
    )


def write_coverage_html(
    destination: str | Path,
    summary: dict[str, Any],
    coverage: dict[str, dict[int, int]],
    root: Path,
    branches: dict[str, set[int]] | None = None,
    functions: dict[str, dict[str, int]] | None = None,
) -> list[Path]:
    """Write a deterministic HTML coverage report and return written paths."""
    output_root = Path(destination)
    output_root.mkdir(parents=True, exist_ok=True)

    def normalized(mapping: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for source_name, value in mapping.items():
            path = str(Path(source_name).resolve())
            existing = result.get(path)
            if isinstance(value, dict) and isinstance(existing, dict):
                for key, count in value.items():
                    existing[key] = existing.get(key, 0) + count
            elif isinstance(value, set):
                result.setdefault(path, set()).update(value)
            else:
                result[path] = value
        return result

    normalized_hits = normalized(coverage)
    normalized_branches = normalized(branches or {})
    normalized_functions = normalized(functions or {})

    used_names: set[str] = set()
    page_names: list[str] = []
    for index, file_report in enumerate(summary.get("files", [])):
        stem = "".join(
            character if character.isalnum() or character in ("-", "_") else "_"
            for character in file_report["path"]
        ).strip("_") or "source"
        candidate = f"{stem}.html"
        if candidate in used_names:
            candidate = f"{stem}_{index}.html"
        used_names.add(candidate)
        page_names.append(candidate)

    rows: list[str] = []
    written: list[Path] = []
    for file_report, page_name in zip(summary.get("files", []), page_names):
        display = file_report["path"]
        candidate = Path(display)
        if not candidate.is_absolute():
            candidate = Path(root) / candidate
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate)
        try:
            source = Path(resolved).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            source = ""
        hits = normalized_hits.get(resolved, {})
        selected_branches = normalized_branches.get(resolved, set())
        function_hits = normalized_functions.get(resolved, {})
        definitions = function_definitions(source)
        branchable = set(branch_lines(source))
        definition_lines = {line for line in definitions.values()}
        lines_html = []
        for line_number, text in enumerate(source.splitlines(), start=1):
            classes = ["hit" if line_number in hits else "miss"]
            if line_number in branchable:
                classes.append("branch")
            if line_number in definition_lines:
                classes.append("function")
            count = hits.get(line_number, 0)
            lines_html.append(
                f"<tr class=\"{' '.join(classes)}\">"
                f"<td class=\"lineno\">{line_number}</td>"
                f"<td class=\"lineno\">{count}</td>"
                f"<td><pre>{html.escape(text)}</pre></td>"
                "</tr>"
            )
        summary_parts = [
            f"Lines: {file_report['percent']:.1f}% "
            f"({file_report['covered']}/{file_report['total']})"
        ]
        branch_report = file_report.get("branches")
        if branch_report:
            summary_parts.append(
                f"Branches: {branch_report['percent']:.1f}% "
                f"({branch_report['covered']}/{branch_report['total']})"
            )
        function_report = file_report.get("functions")
        if function_report:
            summary_parts.append(
                f"Functions: {function_report['percent']:.1f}% "
                f"({function_report['covered']}/{function_report['total']})"
            )
        function_rows = "".join(
            "<tr>"
            f"<td>{html.escape(name)}</td>"
            f"<td>{definitions[name]}</td>"
            f"<td>{function_hits.get(name, 0)}</td>"
            "</tr>"
            for name in sorted(definitions)
        )
        body = (
            f"<p><a href=\"index.html\">All files</a></p>\n"
            f"<p>{html.escape(' | '.join(summary_parts))}</p>\n"
            f"<table><thead><tr><th>Function</th><th>Line</th>"
            f"<th>Invocations</th></tr></thead><tbody>{function_rows}</tbody></table>\n"
            f"<table><thead><tr><th>Line</th><th>Hits</th>"
            f"<th>Source</th></tr></thead><tbody>{''.join(lines_html)}</tbody></table>\n"
        )
        page_path = output_root / page_name
        page_path.write_text(
            _html_page(display, body), encoding="utf-8", newline="\n"
        )
        written.append(page_path)
        rows.append(
            "<tr>"
            f"<td><a href=\"{html.escape(page_name)}\">{html.escape(display)}</a></td>"
            f"<td>{file_report['percent']:.1f}% "
            f"({file_report['covered']}/{file_report['total']})</td>"
            f"<td>{_metric(branch_report)}</td>"
            f"<td>{_metric(function_report)}</td>"
            "</tr>"
        )
    overall = [
        f"Lines: {summary.get('percent', 0.0):.1f}% "
        f"({summary.get('covered', 0)}/{summary.get('total', 0)})"
    ]
    if summary.get("branches"):
        overall.append(
            f"Branches: {summary['branches']['percent']:.1f}% "
            f"({summary['branches']['covered']}/{summary['branches']['total']})"
        )
    if summary.get("functions"):
        overall.append(
            f"Functions: {summary['functions']['percent']:.1f}% "
            f"({summary['functions']['covered']}/{summary['functions']['total']})"
        )
    index_body = (
        f"<p>{html.escape(' | '.join(overall))}</p>\n"
        "<table><thead><tr><th>File</th><th>Lines</th>"
        "<th>Branches</th><th>Functions</th></tr></thead><tbody>"
        f"{''.join(rows)}</tbody></table>\n"
    )
    index_path = output_root / "index.html"
    index_path.write_text(
        _html_page("YubaLANG Coverage", index_body),
        encoding="utf-8",
        newline="\n",
    )
    written.insert(0, index_path)
    return written


def _metric(report: dict[str, Any] | None) -> str:
    if not report or not report.get("total"):
        return "-"
    return (
        f"{report['percent']:.1f}% "
        f"({report['covered']}/{report['total']})"
    )
