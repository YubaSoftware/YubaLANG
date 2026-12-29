import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import json
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPOSITORY_ROOT / "YubaLANG.py"


def run_cli(*arguments):
    return subprocess.run(
        [sys.executable, str(ENTRY_POINT), *map(str, arguments)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


class TestRunnerTests(unittest.TestCase):
    def test_discovers_and_passes_output_fixture(self):
        result = run_cli("test", REPOSITORY_ROOT / "tests" / "cases")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS:", result.stdout)
        self.assertIn("Results: 1 passed, 0 failed, 0 errored", result.stdout)

    def test_accepts_relative_test_directory(self):
        result = run_cli("test", "tests/cases")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Results: 1 passed, 0 failed, 0 errored", result.stdout)

    def test_getting_started_example_matches_its_expected_output(self):
        example = REPOSITORY_ROOT / "examples" / "getting-started.yl"
        result = run_cli("test", example)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Results: 1 passed, 0 failed, 0 errored", result.stdout)

    def test_reports_output_mismatch_and_nonzero_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "wrong.yl").write_text('text output "actual"\n', encoding="utf-8")
            (folder / "wrong.expected.txt").write_text("expected\n", encoding="utf-8")

            result = run_cli("test", folder)

        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL:", result.stdout)
        self.assertIn("expected 'expected', got 'actual'", result.stdout)
        self.assertIn("Results: 0 passed, 1 failed, 0 errored", result.stdout)

    def test_requires_exact_final_newline(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "newline.yl").write_text('text output "same"\n', encoding="utf-8")
            (folder / "newline.expected.txt").write_text("same", encoding="utf-8")

            result = run_cli("test", folder)

        self.assertEqual(result.returncode, 1)
        self.assertIn("trailing newline differs", result.stdout)

    def test_reports_runtime_error(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "broken.yl").write_text("text output missing\n", encoding="utf-8")
            (folder / "broken.expected.txt").write_text("", encoding="utf-8")

            result = run_cli("test", folder)

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR:", result.stdout)
        self.assertIn("Variable 'missing' is not defined.", result.stdout)

    def test_empty_directory_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_cli("test", directory)

        self.assertEqual(result.returncode, 1)
        self.assertIn("no .yl tests found", result.stderr)

    def test_missing_expected_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "missing-output.yl"
            program.write_text('text output "hello"\n', encoding="utf-8")

            result = run_cli("test", program)

        self.assertEqual(result.returncode, 1)
        self.assertIn("missing expected-output file", result.stdout)

    def test_filter_selects_test_names(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "alpha.yl").write_text('text output "alpha"\n', encoding="utf-8")
            (folder / "alpha.expected.txt").write_text("alpha\n", encoding="utf-8")
            (folder / "beta.yl").write_text('text output "beta"\n', encoding="utf-8")
            (folder / "beta.expected.txt").write_text("beta\n", encoding="utf-8")
            result = run_cli("test", "--filter", "bet", folder)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Results: 1 passed, 0 failed, 0 errored", result.stdout)
        self.assertIn("beta.yl", result.stdout)
        self.assertNotIn("alpha.yl", result.stdout)

    def test_json_output_contains_structured_results(self):
        result = run_cli("test", "--json", REPOSITORY_ROOT / "tests" / "cases")

        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["counts"]["PASS"], 1)
        self.assertEqual(report["tests"][0]["status"], "PASS")

    def test_failure_outputs_unified_diff(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "wrong.yl").write_text('text output "actual"\n', encoding="utf-8")
            (folder / "wrong.expected.txt").write_text("expected\n", encoding="utf-8")
            result = run_cli("test", folder)

        self.assertIn("--- expected", result.stdout)
        self.assertIn("+++ actual", result.stdout)
        self.assertIn("-expected", result.stdout)
        self.assertIn("+actual", result.stdout)

    def test_coverage_reports_executed_and_uncovered_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "branches.yl").write_text(
                "define var flag: bool = true\n"
                "if flag\n"
                '    text output "hit"\n'
                "else\n"
                '    text output "miss"\n'
                "endif\n",
                encoding="utf-8",
            )
            (folder / "branches.expected.txt").write_text("hit\n", encoding="utf-8")
            result = run_cli("test", "--coverage", folder)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Results: 1 passed, 0 failed, 0 errored", result.stdout)
        self.assertIn("Coverage:", result.stdout)
        self.assertIn("branches.yl: 75.0%", result.stdout)

    def test_in_language_timeout_cancels_tasks_and_cleans_resources(self):
        from lang.in_language_tests import run_in_language_tests
        from lang.runtime import Runtime

        with tempfile.TemporaryDirectory() as directory:
            source_path = Path(directory) / "data.txt"
            source_path.write_text("resource", encoding="utf-8")
            source = f"""
import std.time as time
test slow timeout
    open {json.dumps(str(source_path))} "r" handle
    func call time.sleep_async 5 -> timer
    text output "before timeout"
    wait 1
endtest
"""
            runtime = Runtime()
            with mock.patch(
                "lang.in_language_tests.Runtime", return_value=runtime
            ):
                results = run_in_language_tests(
                    source,
                    "slow.yl",
                    timeout=0.05,
                )

        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result.status, "ERROR")
        self.assertIn("timed out after 0.05 seconds", result.detail)
        self.assertIn("tasks=1", result.detail)
        self.assertIn("pending=1", result.detail)
        self.assertIn("partial output:", result.detail)
        self.assertIn("before timeout", result.detail)
        self.assertEqual(result.output, "before timeout\n")
        self.assertEqual(runtime.open_files, [])
        self.assertEqual(runtime.resources, [])
        self.assertTrue(runtime.async_tasks[0].cancelled)

    def test_in_language_unhandled_task_failure_is_reported(self):
        from lang.in_language_tests import run_in_language_tests

        source = """
async func define fail -> int
    return "bad"
endfunc
test leaves failure
    func call fail -> task
endtest
"""
        results = run_in_language_tests(source, "failure.yl")

        self.assertEqual(results[0].status, "FAIL")
        self.assertIn("unhandled async task failure", results[0].detail)

    def test_cli_in_language_timeout_reports_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "slow.yl"
            program.write_text(
                "test slow\n"
                '    text output "before timeout"\n'
                "    wait 5\n"
                "endtest\n",
                encoding="utf-8",
            )
            result = run_cli("test", "--timeout", "0.05", program)

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: slow.yl::slow", result.stdout)
        self.assertIn("timed out after 0.05 seconds", result.stdout)
        self.assertIn("tasks=0", result.stdout)
        self.assertIn("before timeout", result.stdout)

    def test_cli_output_timeout_reports_partial_output_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "slow-output.yl"
            program.write_text(
                'text output "started"\n'
                "wait 5\n",
                encoding="utf-8",
            )
            program.with_suffix(".expected.txt").write_text(
                "started\n", encoding="utf-8"
            )
            result = run_cli("test", "--timeout", "0.05", program)

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: slow-output.yl", result.stdout)
        self.assertIn("started", result.stdout)
        self.assertIn("Runtime timed out", result.stdout)
        self.assertIn("tasks=0", result.stdout)

    def test_cli_setup_hook_timeout_reports_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            program = folder / "case.yl"
            program.write_text('text output "body"\n', encoding="utf-8")
            program.with_suffix(".expected.txt").write_text(
                "body\n", encoding="utf-8"
            )
            (folder / "_setup.yl").write_text(
                'text output "setup-started"\nwait 5\n',
                encoding="utf-8",
            )
            result = run_cli("test", "--timeout", "0.05", program)

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: case.yl", result.stdout)
        self.assertIn("_setup.yl", result.stdout)
        self.assertIn("setup-started", result.stdout)
        self.assertIn("Runtime timed out", result.stdout)

    def test_timeout_grace_leaves_interpreter_startup_headroom(self):
        from lang.test_runner import _timeout_grace

        self.assertGreaterEqual(_timeout_grace(0.05), 20.0)
        self.assertGreaterEqual(_timeout_grace(10.0), 20.0)
        self.assertLessEqual(_timeout_grace(1000.0), 30.0)

    def test_subprocess_timeout_detail_includes_partial_output(self):
        from lang.test_runner import _timeout_detail

        detail = _timeout_detail(
            2.0,
            "partial-out\n",
            "partial-err\n",
            prefix="case.yl: ",
        )
        self.assertTrue(detail.startswith("case.yl: timed out after 2 seconds"))
        self.assertIn("partial output:", detail)
        self.assertIn("partial-out", detail)
        self.assertIn("partial-err", detail)
        empty = _timeout_detail(2.0, None, None)
        self.assertIn("no partial output or async diagnostics", empty)

    def test_json_coverage_is_additive(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "branches.yl").write_text(
                "define var flag: bool = true\n"
                "if flag\n"
                '    text output "hit"\n'
                "else\n"
                '    text output "miss"\n'
                "endif\n",
                encoding="utf-8",
            )
            (folder / "branches.expected.txt").write_text("hit\n", encoding="utf-8")
            with_coverage = run_cli("test", "--json", "--coverage", folder)
            without_coverage = run_cli("test", "--json", folder)

        report = json.loads(with_coverage.stdout)
        self.assertIn("coverage", report)
        self.assertEqual(report["coverage"]["covered"], 3)
        self.assertEqual(report["coverage"]["total"], 4)
        self.assertEqual(
            report["coverage"]["files"][0]["uncovered"], [5]
        )
        self.assertIn("coverage", report["tests"][0])
        self.assertNotIn("coverage", json.loads(without_coverage.stdout))

    def test_function_coverage_and_html_reports(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "functions.yl").write_text(
                "func define used\n"
                '    text output "hit"\n'
                "endfunc\n"
                "func define unused\n"
                '    text output "miss"\n'
                "endfunc\n"
                "func call used\n",
                encoding="utf-8",
            )
            (folder / "functions.expected.txt").write_text("hit\n", encoding="utf-8")
            html_directory = folder / "coverage-html"
            result = run_cli(
                "test",
                "--coverage",
                "--coverage-html",
                str(html_directory),
                folder,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Functions: 50.0% (1/2 functions)", result.stdout)
            self.assertIn("functions 50.0% (1/2)", result.stdout)
            index = (html_directory / "index.html").read_text(encoding="utf-8")
            self.assertIn("functions_yl.html", index)
            page = (html_directory / "functions_yl.html").read_text(encoding="utf-8")
            self.assertIn("unused", page)
            self.assertIn("used", page)

    def test_coverage_html_equals_syntax_and_missing_path(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "case.yl").write_text('text output "ok"\n', encoding="utf-8")
            (folder / "case.expected.txt").write_text("ok\n", encoding="utf-8")
            report = folder / "report"
            result = run_cli(
                "test", f"--coverage-html={report}", folder
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((report / "index.html").is_file())
            missing = run_cli("test", "--coverage-html")
            self.assertEqual(missing.returncode, 2)
            self.assertIn("--coverage-html requires a path", missing.stderr)


if __name__ == "__main__":
    unittest.main()
