import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lang.formatter import FormatError, format_source
from lang.interpreter import execute_lines, run_file
from lang.runtime import Runtime
from lang.syntax import parse_program


FIXTURES = Path(__file__).parent / "formatter"
EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class FormatterTests(unittest.TestCase):
    def test_formats_fixture_and_is_idempotent(self):
        source = (FIXTURES / "style.input.txt").read_text(encoding="utf-8")
        expected = (FIXTURES / "style.expected.yl").read_text(encoding="utf-8")

        formatted = format_source(source)

        self.assertEqual(formatted, expected)
        self.assertEqual(format_source(formatted), formatted)

    def test_formatting_preserves_program_output(self):
        source = (FIXTURES / "style.input.txt").read_text(encoding="utf-8")
        formatted = format_source(source)
        outputs = []

        for program in (source, formatted):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                execute_lines(program.splitlines(), Runtime())
            outputs.append(output.getvalue())

        self.assertEqual(outputs[0], outputs[1])

    def test_reports_unterminated_string(self):
        with self.assertRaisesRegex(FormatError, r"line 1: invalid command quoting"):
            format_source('text output "unfinished\n')

    def test_reports_unclosed_and_mismatched_blocks(self):
        with self.assertRaisesRegex(FormatError, r"line 1: missing endif"):
            format_source("if true\ntext output 'yes'\n")
        with self.assertRaisesRegex(FormatError, r"line 1: endif without a matching block"):
            format_source("endif\n")

    def test_formats_match_blocks(self):
        self.assertEqual(
            format_source(
                'match value\n'
                'case 1\n'
                'text output "one"\n'
                'case 2\n'
                '  text output "two"\n'
                'else\n'
                'text output "other"\n'
                'endmatch\n'
            ),
            'match value\n'
            '    case 1\n'
            '        text output "one"\n'
            '    case 2\n'
            '        text output "two"\n'
            '    else\n'
            '        text output "other"\n'
            'endmatch\n',
        )

    def test_formats_exception_blocks(self):
        self.assertEqual(
            format_source(
                'try\nthrow "problem"\ncatch error\ntext output error\n'
                'finally\ntext output "done"\nendtry\n'
            ),
            'try\n    throw "problem"\ncatch error\n'
            '    text output error\nfinally\n'
            '    text output "done"\nendtry\n',
        )

    def test_formats_module_private_function_blocks(self):
        self.assertEqual(
            format_source(
                "func private define helper\n"
                "text output \"hidden\"\n"
                "endfunc\n"
            ),
            "func private define helper\n"
            "    text output \"hidden\"\n"
            "endfunc\n",
        )

    def test_formats_async_functions_blocks_and_await_idempotently(self):
        source = (
            "async func define load task\n"
            "if task\n"
            "define var value: int = await task\n"
            "return value\n"
            "endif\n"
            "endfunc\n"
            "async func private define hidden\n"
            "loop for 2\n"
            "wait 0\n"
            "endloop\n"
            "return 1\n"
            "endfunc\n"
        )
        expected = (
            "async func define load task\n"
            "    if task\n"
            "        define var value: int = await task\n"
            "        return value\n"
            "    endif\n"
            "endfunc\n"
            "async func private define hidden\n"
            "    loop for 2\n"
            "        wait 0\n"
            "    endloop\n"
            "    return 1\n"
            "endfunc\n"
        )
        formatted = format_source(source)
        self.assertEqual(formatted, expected)
        self.assertEqual(format_source(formatted), formatted)

    def test_formats_defer_method_constructor_and_test_blocks_idempotently(self):
        source = (
            "record define Person name:string\n"
            "record constructor Person name:string\n"
            "setattr self name name\n"
            "endconstructor\n"
            "record method Person greeting -> string\n"
            "if self.name\n"
            "return self.name\n"
            "endif\n"
            "endmethod\n"
            "func define cleanup handle\n"
            "defer close handle\n"
            "defer\n"
            "loop for 2\n"
            'text output "done"\n'
            "endloop\n"
            "enddefer\n"
            "endfunc\n"
            "test addition works\n"
            "expect add(2, 3) == 5\n"
            "if true\n"
            "assert true\n"
            "endif\n"
            "endtest\n"
        )
        expected = (
            "record define Person name:string\n"
            "record constructor Person name:string\n"
            "    setattr self name name\n"
            "endconstructor\n"
            "record method Person greeting -> string\n"
            "    if self.name\n"
            "        return self.name\n"
            "    endif\n"
            "endmethod\n"
            "func define cleanup handle\n"
            "    defer close handle\n"
            "    defer\n"
            "        loop for 2\n"
            '            text output "done"\n'
            "        endloop\n"
            "    enddefer\n"
            "endfunc\n"
            "test addition works\n"
            "    expect add(2, 3) == 5\n"
            "    if true\n"
            "        assert true\n"
            "    endif\n"
            "endtest\n"
        )
        formatted = format_source(source)
        self.assertEqual(formatted, expected)
        self.assertEqual(format_source(formatted), formatted)
        parse_program(formatted.splitlines(), source_name="formatted.yl")

    def test_reports_unclosed_new_block_forms(self):
        cases = (
            ("defer\ntext output 'x'\n", r"line 1: missing enddefer"),
            ("record method A run\nreturn 1\n", r"line 1: missing endmethod"),
            ("record constructor A x\nreturn x\n", r"line 1: missing endconstructor"),
            ("test example\nexpect true\n", r"line 1: missing endtest"),
            ("endmethod\n", r"line 1: endmethod without a matching block"),
        )
        for source, pattern in cases:
            with self.subTest(source=source), self.assertRaisesRegex(FormatError, pattern):
                format_source(source)

    def test_every_example_is_idempotent_and_preserves_output(self):
        examples = sorted(EXAMPLES.glob("*.yl"))
        self.assertGreaterEqual(len(examples), 14)
        previous_directory = os.getcwd()
        os.chdir(EXAMPLES)
        try:
            for example in examples:
                source = example.read_text(encoding="utf-8")
                with self.subTest(example=example.name):
                    formatted = format_source(source)
                    self.assertEqual(format_source(formatted), formatted)
                    parse_program(formatted.splitlines(), source_name=example.name)
                    if not example.with_suffix(".expected.txt").is_file():
                        continue
                    outputs = []
                    for index, program in enumerate((source, formatted)):
                        output = io.StringIO()
                        formatted_path = EXAMPLES / f".fmt-check-{index}-{example.name}"
                        formatted_path.write_text(program, encoding="utf-8")
                        try:
                            with contextlib.redirect_stdout(output):
                                run_file(str(formatted_path), runtime=Runtime(engine="interpreter"))
                        finally:
                            formatted_path.unlink(missing_ok=True)
                        outputs.append(output.getvalue())
                    self.assertEqual(outputs[0], outputs[1])
        finally:
            os.chdir(previous_directory)

    def test_formats_expression_conditions_and_loop_blocks(self):
        self.assertEqual(
            format_source(
                "define var count: int = 1\n"
                "if count + 1 > 1 and not false\n"
                "text output count * 2\n"
                "endif\n"
                "loop for count + 1\n"
                "text output count\n"
                "endloop\n"
            ),
            "define var count: int = 1\n"
            "if count + 1 > 1 and not false\n"
            "    text output count * 2\n"
            "endif\n"
            "loop for count + 1\n"
            "    text output count\n"
            "endloop\n",
        )

    def test_formats_and_parses_extended_language_forms_without_changing_output(self):
        source = (
            "func define greet name greeting=hello\n"
            "text output greeting\n"
            "endfunc\n"
            "func define collect first *rest\n"
            "return rest\n"
            "endfunc\n"
            "define var values: tuple = ()\n"
            "func call collect 1 2 3 -> values\n"
            "record define Point x:int y:int\n"
            "record create Point point 1 2\n"
            "assert true \"valid record\"\n"
            "if values == (2, 3)\n"
            "func call greet name=Ada greeting=welcome\n"
            "endif\n"
            "try\n"
            "throw \"handled\"\n"
            "catch problem\n"
            "text output problem\n"
            "finally\n"
            "text output \"finally\"\n"
            "endtry\n"
        )
        formatted = format_source(source)
        nodes = parse_program(formatted.splitlines(), source_name="formatted.yl")
        self.assertEqual(len(nodes), 21)
        self.assertIn("    func call greet name=Ada greeting=welcome", formatted)

        outputs = []
        for program in (source, formatted):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                execute_lines(program.splitlines(), Runtime())
            outputs.append(output.getvalue())

        self.assertEqual(outputs, ["welcome\nhandled\nfinally\n"] * 2)

    def test_check_accepts_windows_line_endings(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "sample.yl"
            with source.open("w", encoding="utf-8", newline="") as output_file:
                output_file.write("text output 'ok'\r\n")

            result = subprocess.run(
                [sys.executable, "YubaLANG.py", "fmt", "--check", str(source)],
                capture_output=True, text=True, check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("All files are formatted.", result.stdout)

    def test_cli_check_and_write_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "sample.yl"
            source.write_text("if true\ntext output 'ok'\nendif", encoding="utf-8")

            check = subprocess.run(
                [sys.executable, "YubaLANG.py", "fmt", "--check", str(source)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(check.returncode, 1)
            self.assertIn("Would reformat", check.stdout)
            self.assertEqual(source.read_text(encoding="utf-8"), "if true\ntext output 'ok'\nendif")

            write = subprocess.run(
                [sys.executable, "YubaLANG.py", "fmt", "--write", str(source)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(write.returncode, 0, write.stderr)
            self.assertEqual(
                source.read_text(encoding="utf-8"),
                "if true\n    text output 'ok'\nendif\n",
            )

            check_again = subprocess.run(
                [sys.executable, "YubaLANG.py", "fmt", "--check", str(source)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(check_again.returncode, 0, check_again.stderr)


if __name__ == "__main__":
    unittest.main()
