"""Source-level line coverage collection for YubaLANG programs and tests."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Iterable

from .syntax import tokenize_line


COVERAGE_VERSION = 1
COVERAGE_ENVIRONMENT_VARIABLE = "YUBALANG_COVERAGE_FILE"

_STRUCTURAL_COMMANDS = frozenset(
    {"elseif", "else", "endif", "catch", "finally", "endfunc", "endloop", "endtry"}
)


@dataclass
class CoverageCollector:
    """Record executed source lines and selected branches."""

    hits: dict[str, dict[int, int]] = field(default_factory=dict)
    branches: dict[str, set[int]] = field(default_factory=dict)

    def record(self, source_name: str, line_number: int) -> None:
        file_hits = self.hits.setdefault(source_name, {})
        file_hits[line_number] = file_hits.get(line_number, 0) + 1

    def record_branch(self, source_name: str, line_number: int) -> None:
        self.branches.setdefault(source_name, set()).add(line_number)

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

    paths = set(normalized_coverage)
    paths.update(normalized_branches)
    paths.update(str(Path(path).resolve()) for path in source_paths)

    files = []
    total_lines = 0
    covered_lines = 0
    total_branches = 0
    covered_branches = 0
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
        })

    percent = (covered_lines / total_lines * 100.0) if total_lines else 100.0
    branch_percent = (
        covered_branches / total_branches * 100.0 if total_branches else 100.0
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
    return report
