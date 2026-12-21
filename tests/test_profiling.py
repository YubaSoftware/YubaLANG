import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tracemalloc
import unittest

from lang.interpreter import Runtime, execute_lines
from lang.profiling import ProfileCollector, format_report, profile_file


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPOSITORY_ROOT / "YubaLANG.py"


def run_cli(*arguments):
    environment = os.environ.copy()
    environment.pop("YUBALANG_ENGINE", None)
    environment["YUBALANG_NO_BYTECODE_CACHE"] = "1"
    return subprocess.run(
        [sys.executable, str(ENTRY_POINT), *map(str, arguments)],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )


class ProfilingTests(unittest.TestCase):
    def test_json_report_isolated_from_program_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "program.yl"
            source.write_text(
                'text output "program stdout"\n',
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                report = profile_file(str(source), json_output=True)

        self.assertEqual(stderr.getvalue(), "program stdout\n")
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed["schema_version"], 1)
        self.assertEqual(parsed["status"], "completed")
        self.assertEqual(parsed["engine"], "interpreter")
        self.assertEqual(parsed["program"], str(source))
        self.assertEqual(report, parsed)
        self.assertGreaterEqual(parsed["commands"]["calls"], 1)
        self.assertGreaterEqual(parsed["commands"]["self_seconds"], 0.0)
        self.assertGreaterEqual(parsed["commands"]["total_seconds"], 0.0)
        self.assertGreaterEqual(parsed["allocations"]["peak_traced_bytes"], 0)
        self.assertIn("hot", parsed["commands"])
        self.assertIn("hot", parsed["functions"])
        self.assertIn("by_type", parsed["collections"])

    def test_output_path_keeps_program_stdout_separate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "program.yl"
            output = root / "reports" / "profile.json"
            source.write_text(
                'text output "program stdout"\n',
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                profile_file(
                    str(source),
                    json_output=True,
                    output_path=str(output),
                )
            self.assertEqual(stdout.getvalue(), "program stdout\n")
            report = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual(stderr.getvalue(), "")
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["engine"], "interpreter")

    def test_timing_collection_and_trace_reports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "program.yl"
            target = root / "data.txt"
            source.write_text(
                "\n".join(
                    [
                        "import std.fs as fs",
                        "define var values: list = [1, 2, 3]",
                        "func define double value",
                        "    return value * 2",
                        "endfunc",
                        "func call double 2",
                        f"func call fs.write_text {json.dumps(str(target))} \"hello\"",
                        f'open {json.dumps(str(target))} "w" handle',
                    ]
                ),
                encoding="utf-8",
            )
            stderr = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
                report = profile_file(
                    str(source),
                    json_output=True,
                    trace=True,
                )

        self.assertIn("func call", {
            item["name"] for item in report["commands"]["hot"]
        })
        self.assertIn("import", {
            item["name"] for item in report["commands"]["hot"]
        })
        for item in report["commands"]["hot"]:
            self.assertGreaterEqual(item["calls"], 1)
            self.assertGreaterEqual(item["self_seconds"], 0.0)
            self.assertGreaterEqual(item["total_seconds"], item["self_seconds"])
            self.assertIn("max_seconds", item)
            self.assertIn("max_self_seconds", item)
        self.assertIn("double", {
            item["name"] for item in report["functions"]["hot"]
        })
        self.assertEqual(report["collections"]["by_type"]["list"]["count"], 1)
        self.assertEqual(report["collections"]["by_type"]["list"]["total_size"], 3)
        self.assertEqual(report["collections"]["by_type"]["list"]["max_size"], 3)
        event_kinds = {event["kind"] for event in report["trace"]}
        self.assertIn("call", event_kinds)
        self.assertIn("import", event_kinds)
        self.assertIn("resource_cleanup", event_kinds)
        self.assertTrue(
            any(
                event["kind"] == "import" and event["line"] > 0
                for event in report["trace"]
            )
        )
        text = format_report(report)
        self.assertIn("Engine: interpreter", text)
        self.assertIn("Hot commands (self time first):", text)
        self.assertIn("Hot functions:", text)
        self.assertIn("Collections: 1", text)
        self.assertIn("list: 1 assignments", text)
        self.assertIn("Trace events:", text)
        self.assertIn("resource_cleanup", text)

    def test_async_function_timing_and_task_scheduling_trace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "tasks.yl"
            source.write_text(
                "\n".join(
                    [
                        "async func define add_one value:int -> int",
                        "    return value + 1",
                        "endfunc",
                        "async func define caller -> int",
                        "    func call add_one 2 -> task",
                        "    define var result:int = await task",
                        "    return result",
                        "endfunc",
                        "func call caller -> task",
                        "spawn add_one 5 -> second",
                        "cancel second",
                    ]
                ),
                encoding="utf-8",
            )
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                report = profile_file(
                    str(source),
                    json_output=True,
                    trace=True,
                )

        function_names = {
            item["name"] for item in report["functions"]["hot"]
        }
        self.assertIn("caller", function_names)
        self.assertIn("add_one", function_names)
        task_events = [
            event for event in report["trace"]
            if event["kind"] == "task_scheduling"
        ]
        actions = {event["name"] for event in task_events}
        self.assertIn("submit", actions)
        self.assertIn("await", actions)
        self.assertIn("cancel", actions)
        self.assertTrue(
            any(event["name"] == "cancel" and event.get("detail", {}).get("cancelled")
                for event in task_events)
        )

    def test_scheduler_drain_emits_task_scheduling_event(self) -> None:
        collector = ProfileCollector(trace=True)
        runtime = Runtime(profiler=collector)
        collector.start()
        try:
            execute_lines(
                [
                    "async func define value item:int -> int",
                    "    return item",
                    "endfunc",
                    "spawn value 1 -> first",
                    "spawn value 2 -> second",
                ],
                runtime,
                source_name="schedule.yl",
            )
            tasks = runtime.async_scheduler.drain()
            self.assertEqual(len(tasks), 2)
            collector.finish()
            report = collector.report("schedule.yl")
        finally:
            collector.stop_tracing()

        task_events = [
            event for event in report["trace"]
            if event["kind"] == "task_scheduling"
        ]
        self.assertEqual(
            [event["name"] for event in task_events],
            ["submit", "submit", "drain"],
        )
        self.assertEqual(task_events[-1]["detail"]["count"], 2)

    def test_profile_command_text_json_output_and_trace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "program.yl"
            output = root / "out" / "report.json"
            source.write_text(
                "\n".join(
                    [
                        'text output "program stdout"',
                        "func define double value",
                        "    return value * 2",
                        "endfunc",
                        "func call double 4",
                    ]
                ),
                encoding="utf-8",
            )

            json_result = run_cli("profile", "--json", source)
            self.assertEqual(
                json_result.returncode, 0,
                json_result.stdout + json_result.stderr,
            )
            self.assertEqual(json_result.stderr, "program stdout\n")
            parsed = json.loads(json_result.stdout)
            self.assertEqual(parsed["schema_version"], 1)
            self.assertEqual(parsed["engine"], "interpreter")
            self.assertIn("double", {
                item["name"] for item in parsed["functions"]["hot"]
            })

            file_result = run_cli(
                "profile", "--json", "--output", output, source
            )
            self.assertEqual(
                file_result.returncode, 0,
                file_result.stdout + file_result.stderr,
            )
            self.assertEqual(file_result.stdout, "program stdout\n")
            file_report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(file_report["program"], str(source))

            text_result = run_cli("profile", "--trace", source)
            self.assertEqual(
                text_result.returncode, 0,
                text_result.stdout + text_result.stderr,
            )
            self.assertEqual(text_result.stderr, "program stdout\n")
            self.assertIn("Profile:", text_result.stdout)
            self.assertIn("Hot commands", text_result.stdout)
            self.assertIn("Hot functions", text_result.stdout)
            self.assertIn("Trace events:", text_result.stdout)
            self.assertIn("call", text_result.stdout)

    def test_profile_uses_interpreter_when_bytecode_engine_requested(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "program.yl"
            source.write_text(
                "\n".join(
                    [
                        "define var total: int = 0",
                        "loop for 3",
                        "    set total = total + 1",
                        "endloop",
                        'text output total',
                    ]
                ),
                encoding="utf-8",
            )
            result = run_cli(
                "--engine=bytecode", "profile", "--json", source
            )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "3\n")
        report = json.loads(result.stdout)
        self.assertEqual(report["engine"], "interpreter")
        self.assertIn("loop for", {
            item["name"] for item in report["commands"]["hot"]
        })

    def test_profile_cli_errors_are_clean(self) -> None:
        missing = run_cli("profile", "missing-file.yl")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("profile:", missing.stderr)
        self.assertNotIn("Traceback", missing.stderr)

        usage = run_cli("profile")
        self.assertEqual(usage.returncode, 2)
        self.assertIn("Usage: py YubaLANG.py profile", usage.stderr)

        unknown = run_cli("profile", "--unknown", "program.yl")
        self.assertEqual(unknown.returncode, 2)
        self.assertIn("profile: unknown option", unknown.stderr)

    def test_disabled_runtime_has_no_profiler_or_trace_hooks(self) -> None:
        runtime = Runtime()
        self.assertIsNone(runtime.profiler)
        self.assertIsNone(runtime.async_scheduler.trace)
        self.assertFalse(tracemalloc.is_tracing())
        execute_lines(
            [
                "define var total: int = 0",
                "loop for 3",
                "    set total = total + 1",
                "endloop",
            ],
            runtime,
            source_name="plain.yl",
        )
        self.assertFalse(tracemalloc.is_tracing())

        collector = ProfileCollector()
        runtime.set_profiler(collector)
        self.assertEqual(runtime.async_scheduler.trace, runtime._trace_task)
        runtime.set_profiler(None)
        self.assertIsNone(runtime.async_scheduler.trace)

    def test_disabled_execution_is_import_light_and_keeps_tracing_off(self) -> None:
        environment = os.environ.copy()
        environment.pop("YUBALANG_ENGINE", None)
        environment["YUBALANG_NO_BYTECODE_CACHE"] = "1"
        script = "\n".join(
            [
                "import sys, time, tracemalloc",
                "from lang.interpreter import Runtime, execute_lines",
                "assert 'lang.profiling' not in sys.modules",
                "started = time.perf_counter()",
                "runtime = Runtime()",
                "execute_lines([",
                "    'define var total: int = 0',",
                "    'loop for 20000',",
                "    '    set total = total + 1',",
                "    'endloop',",
                "], runtime, source_name='plain.yl')",
                "elapsed = time.perf_counter() - started",
                "assert runtime.profiler is None",
                "assert runtime.async_scheduler.trace is None",
                "assert 'lang.profiling' not in sys.modules",
                "assert not tracemalloc.is_tracing()",
                "assert runtime.require_var('total')['value'] == 20000",
                "assert elapsed < 5.0, elapsed",
                "print('ok')",
            ]
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
            check=False,
        )
        self.assertEqual(
            result.returncode, 0,
            result.stdout + result.stderr,
        )
        self.assertEqual(result.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
