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
    max_seconds: float = 0.0

    def record(self, seconds: float) -> None:
        self.calls += 1
        self.total_seconds += seconds
        self.max_seconds = max(self.max_seconds, seconds)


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
    """Collect timing and allocation data without changing program behavior."""

    trace: bool = False
    started_at: float = field(default_factory=time.perf_counter)
    command_timings: dict[str, _Timing] = field(default_factory=dict)
    function_timings: dict[str, _Timing] = field(default_factory=dict)
    collection_sizes: dict[str, _Collection] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    _tracemalloc_started: bool = False
    _finished_at: float | None = None

    def start(self) -> None:
        self.started_at = time.perf_counter()
        if not tracemalloc.is_tracing():
            tracemalloc.start()
            self._tracemalloc_started = True

    def finish(self) -> None:
        self._finished_at = time.perf_counter()

    def start_command(self) -> float:
        return time.perf_counter()

    def finish_command(
        self,
        started: float,
        name: str,
    ) -> None:
        self.command_timings.setdefault(name, _Timing()).record(
            time.perf_counter() - started
        )

    @contextmanager
    def function(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        if self.trace:
            self.record_event("call", name)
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
    ) -> None:
        if not self.trace:
            return
        self.events.append(
            {
                "kind": kind,
                "name": name,
                "source": source_name,
                "line": line_number,
                "seconds": time.perf_counter() - self.started_at,
            }
        )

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
                    "max_seconds": timing.max_seconds,
                }
                for name, timing in timings.items()
            ),
            key=lambda item: (-item["total_seconds"], item["name"]),
        )

    def report(self, program: str) -> dict[str, Any]:
        current_bytes, peak_bytes = tracemalloc.get_traced_memory()
        allocation_count = 0
        if tracemalloc.is_tracing():
            snapshot = tracemalloc.take_snapshot()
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
            "status": "completed",
            "elapsed_seconds": elapsed,
            "commands": {
                "calls": sum(item["calls"] for item in commands),
                "total_seconds": sum(
                    item["total_seconds"] for item in commands
                ),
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


def format_report(report: dict[str, Any]) -> str:
    lines = [
        f"Profile: {report['program']}",
        f"Elapsed: {report['elapsed_seconds']:.6f} seconds",
        "",
        "Hot commands:",
    ]
    for item in report["commands"]["hot"][:10]:
        lines.append(
            f"  {item['name']}: {item['calls']} calls, "
            f"{item['total_seconds']:.6f} seconds"
        )
    lines.extend(["", "Hot functions:"])
    for item in report["functions"]["hot"][:10]:
        lines.append(
            f"  {item['name']}: {item['calls']} calls, "
            f"{item['total_seconds']:.6f} seconds"
        )
    allocations = report["allocations"]
    lines.extend(
        [
            "",
            "Allocations:",
            f"  Peak traced: {allocations['peak_traced_bytes']} bytes",
            f"  Current traced: {allocations['current_traced_bytes']} bytes",
            f"  Allocation count: {allocations['allocation_count']}",
            "",
            f"Collections: {report['collections']['count']}",
        ]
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
        Path(output_path).write_text(text + "\n", encoding="utf-8")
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
