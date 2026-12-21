"""Runtime profiling for YubaLANG programs."""

from __future__ import annotations

from contextlib import contextmanager, redirect_stdout
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import time
import tracemalloc
from typing import Any, Iterator


@dataclass
class _Timing:
    calls: int = 0
    total_seconds: float = 0.0
    self_seconds: float = 0.0
    max_seconds: float = 0.0
    max_self_seconds: float = 0.0

    def record(self, seconds: float, self_seconds: float | None = None) -> None:
        if self_seconds is None:
            self_seconds = seconds
        self.calls += 1
        self.total_seconds += seconds
        self.self_seconds += self_seconds
        self.max_seconds = max(self.max_seconds, seconds)
        self.max_self_seconds = max(self.max_self_seconds, self_seconds)


@dataclass
class _Collection:
    count: int = 0
    total_size: int = 0
    max_size: int = 0

    def record(self, size: int) -> None:
        self.count += 1
        self.total_size += size
        self.max_size = max(self.max_size, size)


@dataclass
class ProfileCollector:
    """Collect timing and allocation data without changing program behavior.

    Command timings are inclusive, matching how a source line is executed. The
    collector also tracks nested command time so reports can show self time,
    which is usually the first place to look for a bottleneck. A disabled
    runtime never creates this object, so the normal execution path only pays a
    single ``None`` check where a hook could be installed.
    """

    trace: bool = False
    started_at: float = field(default_factory=time.perf_counter)
    command_timings: dict[str, _Timing] = field(default_factory=dict)
    function_timings: dict[str, _Timing] = field(default_factory=dict)
    collection_sizes: dict[str, _Collection] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    _command_stack: list[dict[str, float]] = field(
        default_factory=list, repr=False
    )
    _tracemalloc_started: bool = False
    _finished_at: float | None = None

    def start(self) -> None:
        self.started_at = time.perf_counter()
        if not tracemalloc.is_tracing():
            tracemalloc.start()
            self._tracemalloc_started = True

    def finish(self) -> None:
        self._finished_at = time.perf_counter()

    def start_command(self) -> dict[str, float]:
        frame = {
            "started": time.perf_counter(),
            "child_seconds": 0.0,
        }
        self._command_stack.append(frame)
        return frame

    def finish_command(
        self,
        frame: dict[str, float],
        name: str,
    ) -> None:
        elapsed = time.perf_counter() - frame["started"]
        self_seconds = max(0.0, elapsed - frame["child_seconds"])
        self.command_timings.setdefault(name, _Timing()).record(
            elapsed, self_seconds
        )
        if self._command_stack and self._command_stack[-1] is frame:
            self._command_stack.pop()
            if self._command_stack:
                self._command_stack[-1]["child_seconds"] += elapsed

    @contextmanager
    def function(
        self,
        name: str,
        source_name: str = "",
        line_number: int = 0,
    ) -> Iterator[None]:
        started = time.perf_counter()
        if self.trace:
            self.record_event("call", name, source_name, line_number)
        try:
            yield
        finally:
            self.function_timings.setdefault(name, _Timing()).record(
                time.perf_counter() - started
            )

    def record_event(
        self,
        kind: str,
        name: str,
        source_name: str = "",
        line_number: int = 0,
        detail: Any = None,
    ) -> None:
        if not self.trace:
            return
        event = {
            "kind": kind,
            "name": name,
            "source": source_name,
            "line": line_number,
            "seconds": time.perf_counter() - self.started_at,
        }
        if detail is not None:
            event["detail"] = detail
        self.events.append(event)

    def record_collection(self, value: Any) -> None:
        kind = (
            "list"
            if isinstance(value, list)
            else "dict"
            if isinstance(value, dict)
            else "set"
            if isinstance(value, set)
            else "tuple"
            if isinstance(value, tuple)
            else None
        )
        if kind is not None:
            self.collection_sizes.setdefault(kind, _Collection()).record(
                len(value)
            )

    def _timing_report(self, timings: dict[str, _Timing]) -> list[dict[str, Any]]:
        return sorted(
            (
                {
                    "name": name,
                    "calls": timing.calls,
                    "total_seconds": timing.total_seconds,
                    "self_seconds": timing.self_seconds,
                    "max_seconds": timing.max_seconds,
                    "max_self_seconds": timing.max_self_seconds,
                }
                for name, timing in timings.items()
            ),
            key=lambda item: (
                -item["self_seconds"],
                -item["total_seconds"],
                item["name"],
            ),
        )

    def report(self, program: str, engine: str = "interpreter") -> dict[str, Any]:
        current_bytes, peak_bytes = tracemalloc.get_traced_memory()
        allocation_count = 0
        if tracemalloc.is_tracing():
            snapshot = tracemalloc.take_snapshot()
            # This is the number of currently live traced blocks, not a count
            # of every allocation made since the process started.
            allocation_count = sum(
                statistic.count
                for statistic in snapshot.statistics("lineno")
            )
        elapsed = (self._finished_at or time.perf_counter()) - self.started_at
        commands = self._timing_report(self.command_timings)
        functions = self._timing_report(self.function_timings)
        collections = {
            kind: {
                "count": collection.count,
                "total_size": collection.total_size,
                "max_size": collection.max_size,
            }
            for kind, collection in sorted(self.collection_sizes.items())
        }
        report: dict[str, Any] = {
            "schema_version": 1,
            "program": str(Path(program)),
            "engine": engine,
            "status": "completed",
            "elapsed_seconds": elapsed,
            "commands": {
                "calls": sum(item["calls"] for item in commands),
                "total_seconds": sum(
                    item["total_seconds"] for item in commands
                ),
                "self_seconds": sum(item["self_seconds"] for item in commands),
                "hot": commands,
            },
            "functions": {
                "calls": sum(item["calls"] for item in functions),
                "total_seconds": sum(
                    item["total_seconds"] for item in functions
                ),
                "hot": functions,
            },
            "allocations": {
                "current_traced_bytes": current_bytes,
                "peak_traced_bytes": peak_bytes,
                "allocation_count": allocation_count,
            },
            "collections": {
                "count": sum(item["count"] for item in collections.values()),
                "by_type": collections,
            },
        }
        if self.trace:
            report["trace"] = list(self.events)
        return report

    def stop_tracing(self) -> None:
        if self._tracemalloc_started:
            tracemalloc.stop()
            self._tracemalloc_started = False


def _format_seconds(value: float) -> str:
    return f"{value:.6f} s"


def format_report(report: dict[str, Any]) -> str:
    lines = [
        f"Profile: {report['program']}",
        f"Engine: {report.get('engine', 'interpreter')}",
        f"Elapsed: {_format_seconds(report['elapsed_seconds'])}",
        "",
        "Hot commands (self time first):",
    ]
    command_items = report["commands"]["hot"]
    if command_items:
        for item in command_items[:10]:
            lines.append(
                f"  {item['name']}: {item['calls']} calls, "
                f"self {_format_seconds(item['self_seconds'])}, "
                f"total {_format_seconds(item['total_seconds'])}, "
                f"max {_format_seconds(item['max_seconds'])}"
            )
    else:
        lines.append("  (none)")
    lines.extend(["", "Hot functions:"])
    function_items = report["functions"]["hot"]
    if function_items:
        for item in function_items[:10]:
            lines.append(
                f"  {item['name']}: {item['calls']} calls, "
                f"total {_format_seconds(item['total_seconds'])}, "
                f"max {_format_seconds(item['max_seconds'])}"
            )
    else:
        lines.append("  (none)")
    allocations = report["allocations"]
    lines.extend(
        [
            "",
            "Allocations:",
            f"  Current traced: {allocations['current_traced_bytes']} bytes",
            f"  Peak traced: {allocations['peak_traced_bytes']} bytes",
            "  Live traced blocks: "
            f"{allocations['allocation_count']}",
            "",
            f"Collections: {report['collections']['count']}",
        ]
    )
    for kind, collection in report["collections"]["by_type"].items():
        lines.append(
            f"  {kind}: {collection['count']} assignments, "
            f"total size {collection['total_size']}, "
            f"max size {collection['max_size']}"
        )
    trace_events = report.get("trace")
    if trace_events:
        lines.extend(["", f"Trace events: {len(trace_events)}"])
        for event in trace_events[-50:]:
            location = ""
            if event.get("source"):
                location = f" at {event['source']}:{event.get('line', 0)}"
            detail = event.get("detail")
            detail_text = (
                f" {json.dumps(detail, sort_keys=True)}"
                if detail is not None else ""
            )
            lines.append(
                f"  {event['seconds']:.6f}s "
                f"{event['kind']} {event['name']}{location}{detail_text}"
            )
        if len(trace_events) > 50:
            lines.append(
                f"  ... {len(trace_events) - 50} earlier event(s) omitted"
            )
    return "\n".join(lines)


def write_report(
    report: dict[str, Any],
    output_path: str | None,
    json_output: bool,
) -> None:
    text = (
        json.dumps(report, indent=2, sort_keys=True)
        if json_output
        else format_report(report)
    )
    if output_path:
        destination = Path(output_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def profile_file(
    filename: str,
    *,
    json_output: bool = False,
    output_path: str | None = None,
    trace: bool = False,
) -> dict[str, Any]:
    from .interpreter import Runtime, run_file

    collector = ProfileCollector(trace=trace)
    runtime = Runtime(profiler=collector)
    collector.start()
    try:
        if output_path is None:
            # Keep program output away from the report on stdout. With
            # --output, program stdout stays on stdout and the report goes to
            # the requested file.
            with redirect_stdout(sys.stderr):
                run_file(filename, runtime=runtime)
        else:
            run_file(filename, runtime=runtime)
    finally:
        collector.finish()
        try:
            report = collector.report(filename)
        finally:
            collector.stop_tracing()
    write_report(report, output_path, json_output)
    return report
