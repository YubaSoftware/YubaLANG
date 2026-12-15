"""Measure YubaLANG startup, parse/check, interpreter, and I/O workloads."""

import argparse
import contextlib
import http.server
import io
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parent.parent
INTERPRETER = ROOT / "YubaLANG.py"
sys.path.insert(0, str(ROOT))

from lang.interpreter import run_file


SCHEMA_VERSION = 1

# Conservative interpreter-time ceilings for the fixed 500-iteration CI load.
# Workloads outside this map are measured and reported but do not fail CI.
EXECUTION_LIMITS_SECONDS = {
    "function_calls": 0.15,
    "loops": 0.20,
    "arithmetic": 0.40,
    "collection_construction": 0.30,
    "collection_iteration": 0.30,
    "record_access": 0.25,
    "record_methods": 0.30,
    "string_building": 0.40,
    "module_loading": 0.50,
    "project": 0.50,
    "example_functions": 0.08,
    "example_collections": 0.08,
}

INFORMATIONAL_WORKLOADS = frozenset({
    "startup",
    "parse_check",
    "file_io",
    "process_io",
    "http_request",
})

MEMORY_EXCLUDED_WORKLOADS = frozenset({"http_request"})


@dataclass(frozen=True)
class Workload:
    name: str
    path: Path
    kind: str
    iterations: int
    gated: bool
    description: str


class _QuietHTTPHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _measure_process(command: list[str], runs: int) -> list[float]:
    subprocess.run(command, cwd=ROOT, check=True, capture_output=True, timeout=60)

    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        subprocess.run(command, cwd=ROOT, check=True, capture_output=True, timeout=60)
        samples.append(time.perf_counter() - start)
    return samples


def _measure_execution(source_path: Path, runs: int) -> list[float]:
    def execute() -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            run_file(str(source_path))

    execute()
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        execute()
        samples.append(time.perf_counter() - start)
    return samples


def _measure_check_execution(source_path: Path, runs: int) -> list[float]:
    from lang.lsp import analyze_document

    source = source_path.read_text(encoding="utf-8-sig")
    analyze_document(source)
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        analyze_document(source)
        samples.append(time.perf_counter() - start)
    return samples


def _measure_project_execution(project_root: Path, runs: int) -> list[float]:
    from lang.packages import read_manifest, resolve_entry

    def execute() -> None:
        manifest = read_manifest(project_root)
        entry = resolve_entry(project_root, manifest)
        with contextlib.redirect_stdout(io.StringIO()):
            run_file(str(entry))

    execute()
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        execute()
        samples.append(time.perf_counter() - start)
    return samples


def _memory_driver(kind: str) -> str:
    common = (
        "peak = tracemalloc.get_traced_memory()[1]; "
        "snapshot = tracemalloc.take_snapshot(); "
        "print('__YUBALANG_PEAK__' + str(peak)); "
        "print('__YUBALANG_BLOCKS__' + str("
        "sum(stat.count for stat in snapshot.statistics('lineno'))))"
    )
    if kind == "check":
        return (
            "import sys, tracemalloc; tracemalloc.start(); "
            "from pathlib import Path; from lang.lsp import analyze_document; "
            "analyze_document(Path(sys.argv[1]).read_text(encoding='utf-8-sig')); "
            + common
        )
    if kind == "project":
        return (
            "import sys, tracemalloc; tracemalloc.start(); "
            "from pathlib import Path; "
            "from lang.packages import read_manifest, resolve_entry; "
            "from lang.interpreter import run_file; "
            "root = Path(sys.argv[1]); manifest = read_manifest(root); "
            "entry = resolve_entry(root, manifest); run_file(str(entry)); "
            + common
        )
    return (
        "import sys, tracemalloc; tracemalloc.start(); "
        "from lang.interpreter import run_file; run_file(sys.argv[1]); "
        + common
    )


def _measure_memory(source_path: Path, kind: str) -> dict[str, int | None]:
    result = subprocess.run(
        [sys.executable, "-c", _memory_driver(kind), str(source_path)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    peak = None
    blocks = None
    for line in reversed(result.stdout.splitlines()):
        if line.startswith("__YUBALANG_PEAK__"):
            peak = int(line[len("__YUBALANG_PEAK__"):])
        elif line.startswith("__YUBALANG_BLOCKS__"):
            blocks = int(line[len("__YUBALANG_BLOCKS__"):])
    if peak is None or blocks is None:
        raise RuntimeError("Memory benchmark did not report traced allocations.")
    return {"peak_traced_bytes": peak, "retained_blocks": blocks}


def _threshold_failures(results: dict[str, Any]) -> list[str]:
    failures = []
    for workload, limit in EXECUTION_LIMITS_SECONDS.items():
        execution = results["execution_seconds"].get(workload)
        if execution is None:
            continue
        median = execution["median"]
        if median > limit:
            failures.append(
                f"{workload}: {median:.6f}s exceeds {limit:.6f}s"
            )
    return failures


def _change_percent(current: float | None, baseline: float | None) -> float | None:
    if current is None or baseline in (None, 0):
        return None
    return (current - baseline) / baseline * 100.0


def _compare_results(
    current: dict[str, Any], baseline: dict[str, Any], baseline_path: Path
) -> dict[str, Any]:
    current_workloads = set(current["execution_seconds"])
    baseline_workloads = set(baseline.get("execution_seconds", {}))
    comparison: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "baseline": str(baseline_path),
        "workloads": {},
        "missing_workloads": sorted(baseline_workloads - current_workloads),
        "extra_workloads": sorted(current_workloads - baseline_workloads),
    }
    for name in sorted(current_workloads & baseline_workloads):
        current_execution = current["execution_seconds"][name]["median"]
        baseline_execution = baseline["execution_seconds"][name]["median"]
        current_process = current["seconds"].get(name, {}).get("median")
        baseline_process = baseline.get("seconds", {}).get(name, {}).get("median")
        current_bytes = current["peak_traced_bytes"].get(name)
        baseline_bytes = baseline.get("peak_traced_bytes", {}).get(name)
        current_blocks = current["retained_blocks"].get(name)
        baseline_blocks = baseline.get("retained_blocks", {}).get(name)
        comparison["workloads"][name] = {
            "execution_change_percent": _change_percent(
                current_execution, baseline_execution
            ),
            "process_change_percent": _change_percent(
                current_process, baseline_process
            ),
            "peak_traced_bytes_change_percent": _change_percent(
                current_bytes, baseline_bytes
            ),
            "retained_blocks_change_percent": _change_percent(
                current_blocks, baseline_blocks
            ),
        }
    return comparison


def _load_baseline(path: Path) -> dict[str, Any]:
    baseline = json.loads(path.read_text(encoding="utf-8"))
    if baseline.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"baseline schema {baseline.get('schema_version')!r} does not match "
            f"schema {SCHEMA_VERSION}"
        )
    if "execution_seconds" not in baseline or "seconds" not in baseline:
        raise ValueError("baseline is missing timing data")
    return baseline


def _write_workload(
    folder: Path,
    name: str,
    source: str,
    *,
    kind: str = "execute",
    iterations: int,
    description: str,
) -> Workload:
    path = folder / f"{name}.yl"
    path.write_text(source, encoding="utf-8")
    return Workload(
        name=name,
        path=path,
        kind=kind,
        iterations=iterations,
        gated=name in EXECUTION_LIMITS_SECONDS,
        description=description,
    )


def _build_workloads(
    folder: Path, options: argparse.Namespace, http_port: int | None
) -> dict[str, Workload]:
    iterations = options.iterations
    file_iterations = min(iterations, 50)
    io_iterations = min(iterations, 10)
    workloads: dict[str, Workload] = {}

    workloads["startup"] = _write_workload(
        folder,
        "startup",
        "",
        iterations=0,
        description="Empty program startup.",
    )
    workloads["parse_check"] = _write_workload(
        folder,
        "parse_check",
        (
            "record define Point x:int y:int\n"
            "func define add a:int b:int -> int\n"
            "    return a + b\n"
            "endfunc\n"
            "record create Point point 1 2\n"
            "define var total: int = 0\n"
            "loop for value in range(10)\n"
            "    if value > 4\n"
            "        set total = total + add(value, point.x + point.y)\n"
            "    else\n"
            "        set total = total + value\n"
            "    endif\n"
            "endloop\n"
        ),
        kind="check",
        iterations=iterations,
        description="Parse and static-check a mixed program without executing it.",
    )
    workloads["function_calls"] = _write_workload(
        folder,
        "function_calls",
        (
            "func define noop\n"
            "endfunc\n"
            f"loop for {iterations}\n"
            "    func call noop\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="Repeated no-op function calls.",
    )
    workloads["loops"] = _write_workload(
        folder,
        "loops",
        (
            "define var total: int = 0\n"
            f"loop for {iterations}\n"
            "    set total = total + 1\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="Loop overhead with a simple assignment.",
    )
    workloads["arithmetic"] = _write_workload(
        folder,
        "arithmetic",
        (
            "define var total: int = 0\n"
            f"loop for {iterations}\n"
            "    set total = total + 3\n"
            "    set total = total * 2\n"
            "    set total = total - 1\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="Repeated arithmetic without output.",
    )
    workloads["collection_construction"] = _write_workload(
        folder,
        "collection_construction",
        (
            "define var values: list = []\n"
            f"loop for {iterations}\n"
            "    list append values 1\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="List construction by repeated append.",
    )
    workloads["collection_iteration"] = _write_workload(
        folder,
        "collection_iteration",
        (
            "define var total: int = 0\n"
            f"loop for value in range({iterations})\n"
            "    set total = total + value\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="Iterating a generated range and accumulating values.",
    )
    workloads["record_access"] = _write_workload(
        folder,
        "record_access",
        (
            "record define Point x:int y:int\n"
            "record create Point point 1 2\n"
            "define var total: int = 0\n"
            f"loop for {iterations}\n"
            "    set total = total + point.x + point.y\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="Repeated record field access.",
    )
    workloads["record_methods"] = _write_workload(
        folder,
        "record_methods",
        (
            "record define Point x:int y:int\n"
            "record method Point sum -> int\n"
            "    return self.x + self.y\n"
            "endmethod\n"
            "record create Point point 1 2\n"
            "define var total: int = 0\n"
            f"loop for {iterations}\n"
            "    set total = total + point.sum()\n"
            "endloop\n"
        ),
        iterations=iterations,
        description="Repeated record method calls.",
    )
    workloads["string_building"] = _write_workload(
        folder,
        "string_building",
        (
            'define var text: string = ""\n'
            f"loop for {iterations}\n"
            '    set text = f"{text}x"\n'
            "endloop\n"
        ),
        iterations=iterations,
        description="Incremental f-string construction.",
    )

    module_count = 8
    for index in range(module_count):
        (folder / f"module_{index}.yl").write_text(
            f"func define value -> int\n    return {index + 1}\nendfunc\n",
            encoding="utf-8",
        )
    imports = "".join(f"import module_{index}\n" for index in range(module_count))
    calls = " + ".join(
        f"module_{index}.value()" for index in range(module_count)
    )
    workloads["module_loading"] = _write_workload(
        folder,
        "module_loading",
        imports + f"define var total: int = 0\nset total = {calls}\n",
        iterations=1,
        description="Importing and calling eight local modules.",
    )

    project_root = folder / "project"
    project_root.mkdir(exist_ok=True)
    for index in range(module_count):
        (project_root / f"module_{index}.yl").write_text(
            f"func define value -> int\n    return {index + 1}\nendfunc\n",
            encoding="utf-8",
        )
    (project_root / "yuba.json").write_text(
        json.dumps({
            "name": "benchmark-project",
            "version": "0.1.0",
            "entry": "main.yl",
            "yubalang": "1.4",
            "features": [],
            "dependencies": {},
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    (project_root / "main.yl").write_text(
        imports + f"define var total: int = 0\nset total = {calls}\n",
        encoding="utf-8",
    )
    workloads["project"] = Workload(
        name="project",
        path=project_root,
        kind="project",
        iterations=1,
        gated=True,
        description="Manifest loading, entry resolution, and eight module imports.",
    )

    file_target = folder / "benchmark-file.txt"
    workloads["file_io"] = _write_workload(
        folder,
        "file_io",
        (
            "import std.fs as fs\n"
            'define var contents: string = ""\n'
            f"loop for {file_iterations}\n"
            f"    func call fs.write_text {json.dumps(str(file_target))} "
            '"payload" overwrite=true\n'
            f"    func call fs.read_text {json.dumps(str(file_target))} "
            "-> contents\n"
            "endloop\n"
        ),
        iterations=file_iterations,
        description="Repeated text-file write and read.",
    )

    process_command = json.dumps([sys.executable, "-c", "pass"])
    workloads["process_io"] = _write_workload(
        folder,
        "process_io",
        (
            "import std.process as process\n"
            f"define var command: list = {process_command}\n"
            "define var result: dict = {}\n"
            f"loop for {io_iterations}\n"
            "    func call process.run command -> result\n"
            "endloop\n"
        ),
        iterations=io_iterations,
        description="Repeated subprocess creation and collection.",
    )

    if http_port is not None:
        url = f"http://127.0.0.1:{http_port}/"
        workloads["http_request"] = _write_workload(
            folder,
            "http_request",
            (
                "import std.http as http\n"
                "define var response: dict = {}\n"
                f"loop for {io_iterations}\n"
                f"    func call http.request {json.dumps(url)} -> response\n"
                "endloop\n"
            ),
            iterations=io_iterations,
            description="Repeated HTTP requests to a local server.",
        )

    workloads["example_functions"] = Workload(
        name="example_functions",
        path=ROOT / "examples" / "functions.yl",
        kind="execute",
        iterations=1,
        gated=True,
        description="The runnable functions example.",
    )
    workloads["example_collections"] = Workload(
        name="example_collections",
        path=ROOT / "examples" / "collections.yl",
        kind="execute",
        iterations=1,
        gated=True,
        description="The runnable collections example.",
    )
    return workloads


def _start_http_server() -> tuple[http.server.ThreadingHTTPServer, threading.Thread]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHTTPHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _run_workloads(
    workloads: dict[str, Workload], options: argparse.Namespace
) -> dict[str, Any]:
    process_samples = {}
    execution_samples = {}
    memory = {}
    for name, workload in workloads.items():
        if workload.kind == "check":
            command = [
                sys.executable,
                str(INTERPRETER),
                "check",
                str(workload.path),
            ]
        elif workload.kind == "project":
            command = [
                sys.executable,
                str(INTERPRETER),
                "run",
                str(workload.path),
            ]
        else:
            command = [sys.executable, str(INTERPRETER), str(workload.path)]
        process_samples[name] = _measure_process(command, options.runs)
        if workload.kind == "check":
            execution_samples[name] = _measure_check_execution(
                workload.path, options.runs
            )
        elif workload.kind == "project":
            execution_samples[name] = _measure_project_execution(
                workload.path, options.runs
            )
        else:
            execution_samples[name] = _measure_execution(
                workload.path, options.runs
            )
        if name in MEMORY_EXCLUDED_WORKLOADS:
            memory[name] = {"peak_traced_bytes": None, "retained_blocks": None}
        else:
            memory[name] = _measure_memory(workload.path, workload.kind)

    return {
        "schema_version": SCHEMA_VERSION,
        "python": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "runs": options.runs,
        "iterations": options.iterations,
        "workloads": {
            name: {
                "kind": workload.kind,
                "iterations": workload.iterations,
                "gated": workload.gated,
                "description": workload.description,
            }
            for name, workload in workloads.items()
        },
        "peak_traced_bytes": {
            name: values["peak_traced_bytes"] for name, values in memory.items()
        },
        "retained_blocks": {
            name: values["retained_blocks"] for name, values in memory.items()
        },
        "seconds": {
            name: {
                "median": statistics.median(values),
                "minimum": min(values),
                "maximum": max(values),
                "samples": values,
            }
            for name, values in process_samples.items()
        },
        "execution_seconds": {
            name: {
                "median": statistics.median(values),
                "minimum": min(values),
                "maximum": max(values),
                "samples": values,
            }
            for name, values in execution_samples.items()
        },
    }


def _format_change(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.1f}%"


def _print_report(results: dict[str, Any], comparison: dict[str, Any] | None) -> None:
    print(
        f"YubaLANG benchmark | Python {results['python']} | "
        f"{results['platform']} | {results['runs']} runs"
    )
    print(f"Workload size: {results['iterations']} iterations")
    for name, result in results["seconds"].items():
        execution = results["execution_seconds"][name]
        memory = results["peak_traced_bytes"][name]
        blocks = results["retained_blocks"][name]
        workload = results["workloads"][name]
        gate = "gated" if workload["gated"] else "informational"
        memory_text = (
            "not measured"
            if memory is None
            else f"{memory} bytes, {blocks} retained blocks"
        )
        print(
            f"{name} ({gate}, {workload['iterations']} iterations): "
            f"process median {result['median']:.6f}s "
            f"(min {result['minimum']:.6f}s, max {result['maximum']:.6f}s), "
            f"execution median {execution['median']:.6f}s, "
            f"peak traced {memory_text}"
        )
    if comparison is not None:
        print(f"Baseline comparison: {comparison['baseline']}")
        if comparison["missing_workloads"]:
            print(
                "  Missing from current run: "
                + ", ".join(comparison["missing_workloads"])
            )
        if comparison["extra_workloads"]:
            print(
                "  New in current run: "
                + ", ".join(comparison["extra_workloads"])
            )
        for name, values in comparison["workloads"].items():
            print(
                f"  {name}: execution "
                f"{_format_change(values['execution_change_percent'])}, process "
                f"{_format_change(values['process_change_percent'])}, peak "
                f"{_format_change(values['peak_traced_bytes_change_percent'])}, "
                f"blocks "
                f"{_format_change(values['retained_blocks_change_percent'])}"
            )


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=_positive_int, default=5)
    parser.add_argument("--iterations", type=_positive_int, default=1000)
    parser.add_argument("--json", action="store_true", help="print machine-readable results")
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail when interpreter-time medians exceed the CI regression limits",
    )
    parser.add_argument(
        "--save-baseline",
        type=Path,
        help="write the machine-readable results to this path",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help="compare results against a previously saved baseline",
    )
    options = parser.parse_args(arguments)
    if options.check and options.iterations != 500:
        parser.error("--check requires --iterations 500")

    baseline = None
    if options.baseline is not None:
        try:
            baseline = _load_baseline(options.baseline)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            parser.error(f"cannot read baseline '{options.baseline}': {error}")

    server = None
    thread = None
    http_port = None
    try:
        try:
            server, thread = _start_http_server()
            http_port = server.server_port
        except OSError as error:
            print(
                f"warning: skipping http_request workload: {error}",
                file=sys.stderr,
            )

        with tempfile.TemporaryDirectory(prefix="yubalang-benchmark-") as directory:
            folder = Path(directory)
            workloads = _build_workloads(folder, options, http_port)
            results = _run_workloads(workloads, options)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=2)

    comparison = None
    if baseline is not None:
        comparison = _compare_results(results, baseline, options.baseline)
        results["comparison"] = comparison
    threshold_failures = _threshold_failures(results) if options.check else []
    if options.check:
        results["threshold_failures"] = threshold_failures
    if options.save_baseline is not None:
        try:
            options.save_baseline.parent.mkdir(parents=True, exist_ok=True)
            options.save_baseline.write_text(
                json.dumps(results, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as error:
            print(
                f"benchmark: cannot write baseline '{options.save_baseline}': {error}",
                file=sys.stderr,
            )
            return 2
    if options.json:
        print(json.dumps(results, indent=2))
    else:
        _print_report(results, comparison)
        if options.save_baseline is not None:
            print(f"Saved baseline to {options.save_baseline}")
        if options.check:
            for failure in threshold_failures:
                print(f"Benchmark threshold exceeded: {failure}", file=sys.stderr)
            if not threshold_failures:
                print("Benchmark regression thresholds passed.")
    return 1 if threshold_failures else 0


if __name__ == "__main__":
    sys.exit(main())
