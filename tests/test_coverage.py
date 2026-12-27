import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lang.coverage import (
    COVERAGE_ENVIRONMENT_VARIABLE,
    CoverageCollector,
    executable_lines,
    function_definitions,
    read_coverage,
    read_coverage_functions,
    summarize_coverage,
    write_coverage_html,
)
from lang.interpreter import run_file


class CoverageTests(unittest.TestCase):
    def test_executable_lines_skip_comments_blank_lines_and_terminators(self):
        source = (
            "# comment\n"
            "\n"
            "define var count: int = 0\n"
            "if count == 0\n"
            "    text output count\n"
            "else\n"
            '    text output "other"\n'
            "endif\n"
            "endfunc\n"
        )
        self.assertEqual(executable_lines(source), [3, 4, 5, 7])

    def test_collector_counts_repeated_executions(self):
        collector = CoverageCollector()
        collector.record("main.yl", 2)
        collector.record("main.yl", 2)
        collector.record("main.yl", 3)
        self.assertEqual(
            collector.as_dict(),
            {
                "version": 1,
                "files": {"main.yl": {"2": 2, "3": 1}},
            },
        )

    def test_run_file_writes_coverage_to_the_side_channel_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "program.yl"
            coverage_file = root / "coverage.json"
            source.write_text(
                "define var count: int = 0\n"
                "loop for 2\n"
                "    set count = count + 1\n"
                "endloop\n"
                'text output "done"\n',
                encoding="utf-8",
            )
            output = io.StringIO()
            with (
                patch.dict(
                    os.environ,
                    {COVERAGE_ENVIRONMENT_VARIABLE: str(coverage_file)},
                ),
                contextlib.redirect_stdout(output),
            ):
                run_file(str(source))

            self.assertEqual(output.getvalue(), "done\n")
            payload = json.loads(coverage_file.read_text(encoding="utf-8"))
            entries = payload["files"][str(source)]
            self.assertEqual(entries["1"], 1)
            self.assertEqual(entries["3"], 2)

    def test_coverage_file_is_written_when_the_program_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "broken.yl"
            coverage_file = root / "coverage.json"
            source.write_text(
                'define var value: string = "ok"\n'
                "text output missing\n",
                encoding="utf-8",
            )
            output = io.StringIO()
            with (
                patch.dict(
                    os.environ,
                    {COVERAGE_ENVIRONMENT_VARIABLE: str(coverage_file)},
                ),
                contextlib.redirect_stdout(output),
                self.assertRaises(SystemExit),
            ):
                run_file(str(source))
            self.assertTrue(coverage_file.is_file())
            self.assertEqual(
                sorted(read_coverage(coverage_file)[str(source)]),
                [1, 2],
            )

    def test_collector_functions_are_additive(self):
        collector = CoverageCollector()
        collector.record("main.yl", 1)
        self.assertNotIn("functions", collector.as_dict())
        collector.record_function("main.yl", "add")
        collector.record_function("main.yl", "add")
        self.assertEqual(collector.as_dict()["functions"], {"main.yl": {"add": 2}})

    def test_function_definitions_include_functions_and_record_members(self):
        source = (
            "func define add a b\n"
            "    return a + b\n"
            "endfunc\n"
            "async func define fetch -> int\n"
            "    return 1\n"
            "endfunc\n"
            "func private define secret\n"
            "    return 2\n"
            "endfunc\n"
            "record method Point move amount\n"
            "    return amount\n"
            "endmethod\n"
            "record constructor Point x\n"
            "    return x\n"
            "endconstructor\n"
        )
        self.assertEqual(
            function_definitions(source),
            {"add": 1, "fetch": 4, "secret": 7, "Point.move": 10, "Point.__init__": 13},
        )

    def test_summary_reports_function_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "functions.yl"
            source.write_text(
                "func define used\n"
                "    return 1\n"
                "endfunc\n"
                "func define unused\n"
                "    return 2\n"
                "endfunc\n",
                encoding="utf-8",
            )
            summary = summarize_coverage(
                {},
                [source],
                root,
                functions={str(source): {"used": 1}},
            )
            self.assertEqual(
                summary["functions"],
                {"covered": 1, "total": 2, "percent": 50.0},
            )
            self.assertEqual(
                summary["files"][0]["functions"]["uncovered"],
                ["unused"],
            )

    def test_function_coverage_round_trips_through_side_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "main.yl"
            source.write_text(
                "func define add a b\n"
                "    return a + b\n"
                "endfunc\n"
                "func call add 2 3 -> total\n"
                "text output total\n",
                encoding="utf-8",
            )
            coverage_file = root / "coverage.json"
            with (
                patch.dict(
                    os.environ,
                    {COVERAGE_ENVIRONMENT_VARIABLE: str(coverage_file)},
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                run_file(str(source))
            functions = read_coverage_functions(coverage_file)
            self.assertEqual(functions[str(source)]["add"], 1)

    def test_html_report_is_deterministic_and_lists_functions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "sample.yl"
            source.write_text(
                "func define used\n"
                "    return 1\n"
                "endfunc\n"
                "func define unused\n"
                "    return 2\n"
                "endfunc\n"
                "func call used\n",
                encoding="utf-8",
            )
            hits = {str(source): {1: 1, 2: 1, 7: 1}}
            functions = {str(source): {"used": 1}}
            summary = summarize_coverage(hits, [source], root, functions=functions)
            first = write_coverage_html(
                root / "first", summary, hits, root, functions=functions
            )
            second = write_coverage_html(
                root / "second", summary, hits, root, functions=functions
            )
            self.assertEqual(first[0].name, "index.html")
            self.assertEqual(len(first), 2)
            for left, right in zip(first, second):
                self.assertEqual(left.read_bytes(), right.read_bytes())
            index = (root / "first" / "index.html").read_text(encoding="utf-8")
            page = (root / "first" / "sample_yl.html").read_text(encoding="utf-8")
            self.assertIn("sample_yl.html", index)
            self.assertIn("50.0%", index)
            self.assertIn('class="hit function"', page)
            self.assertIn('class="miss function"', page)
            self.assertIn("unused", page)

    def test_summary_reports_uncovered_executable_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.yl"
            source.write_text(
                "define var flag: bool = true\n"
                "if flag\n"
                '    text output "hit"\n'
                "else\n"
                '    text output "miss"\n'
                "endif\n",
                encoding="utf-8",
            )
            summary = summarize_coverage(
                {str(source): {1: 1, 2: 1, 3: 1}},
                [source],
                root,
            )
            self.assertEqual(summary["covered"], 3)
            self.assertEqual(summary["total"], 4)
            self.assertEqual(summary["files"][0]["path"], "source.yl")
            self.assertEqual(summary["files"][0]["uncovered"], [5])


if __name__ == "__main__":
    unittest.main()
