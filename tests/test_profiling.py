import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from lang.interpreter import Runtime
from lang.profiling import profile_file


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
        self.assertEqual(parsed["program"], str(source))
        self.assertEqual(report, parsed)
        self.assertGreaterEqual(parsed["commands"]["calls"], 1)
        self.assertGreaterEqual(parsed["allocations"]["peak_traced_bytes"], 0)

    def test_output_path_keeps_program_stdout_separate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "program.yl"
            output = Path(directory) / "profile.json"
            source.write_text(
                'text output "program stdout"\n',
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                profile_file(
                    str(source),
                    json_output=True,
                    output_path=str(output),
                )
            self.assertEqual(stdout.getvalue(), "program stdout\n")
            report = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual(report["schema_version"], 1)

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
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                report = profile_file(
                    str(source),
                    json_output=True,
                    trace=True,
                )

        parsed = json.loads(stdout.getvalue())
        self.assertEqual(report, parsed)
        self.assertIn("double", {
            item["name"] for item in parsed["functions"]["hot"]
        })
        self.assertEqual(parsed["collections"]["by_type"]["list"]["count"], 1)
        event_kinds = {event["kind"] for event in parsed["trace"]}
        self.assertIn("call", event_kinds)
        self.assertIn("import", event_kinds)
        self.assertIn("resource_cleanup", event_kinds)

    def test_disabled_runtime_has_no_profiler(self) -> None:
        runtime = Runtime()
        self.assertIsNone(runtime.profiler)


if __name__ == "__main__":
    unittest.main()
