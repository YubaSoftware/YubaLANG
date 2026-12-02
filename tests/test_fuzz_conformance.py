import contextlib
import io
import json
import random
import unittest
from pathlib import Path

from lang.formatter import FormatError, format_source
from lang.interpreter import Runtime, execute_lines
from lang.syntax import parse_program


REGRESSIONS = Path(__file__).parent / "fixtures" / "fuzz" / "regressions.json"
FUZZ_SEED = 14006


def _expression(rng, depth=0):
    if depth >= 3 or rng.random() < 0.35:
        value = rng.randrange(0, 10)
        return str(value), value
    left_source, left_value = _expression(rng, depth + 1)
    right_source, right_value = _expression(rng, depth + 1)
    operator = rng.choice(("+", "-", "*"))
    if operator == "+":
        return f"({left_source} + {right_source})", left_value + right_value
    if operator == "-":
        return f"({left_source} - {right_source})", left_value - right_value
    return f"({left_source} * {right_source})", left_value * right_value


class DeterministicFuzzConformanceTests(unittest.TestCase):
    def test_generated_programs_parse_and_format_idempotently(self):
        rng = random.Random(FUZZ_SEED)
        for case in range(120):
            expression, _ = _expression(rng)
            source = (
                f"define var result: int = {expression}\n"
                "if result >= 0\n"
                "text output result\n"
                "endif\n"
            )
            with self.subTest(seed=FUZZ_SEED, case=case, source=source):
                parse_program(source.splitlines(), source_name=f"fuzz-{case}.yl")
                formatted = format_source(source)
                self.assertEqual(format_source(formatted), formatted)

    def test_generated_evaluations_match_independent_results(self):
        rng = random.Random(FUZZ_SEED)
        for case in range(120):
            expression, expected = _expression(rng)
            runtime = Runtime()
            source = f"define var result: int = {expression}"
            with self.subTest(seed=FUZZ_SEED, case=case, source=source):
                execute_lines([source], runtime)
                self.assertEqual(runtime.require_var("result")["value"], expected)

    def test_generated_formatting_preserves_evaluation_output(self):
        rng = random.Random(FUZZ_SEED)
        for case in range(60):
            expression, _ = _expression(rng)
            source = (
                f"define var result: int = {expression}\n"
                "if result >= 0\n"
                "text output result\n"
                "else\n"
                'text output "negative"\n'
                "endif\n"
            )
            outputs = []
            for program in (source, format_source(source)):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    execute_lines(program.splitlines(), Runtime())
                outputs.append(output.getvalue())
            with self.subTest(seed=FUZZ_SEED, case=case, source=source):
                self.assertEqual(outputs[0], outputs[1])

    def test_minimized_regression_corpus(self):
        cases = json.loads(REGRESSIONS.read_text(encoding="utf-8"))
        for case in cases:
            with self.subTest(kind=case["kind"], source=case["source"]):
                if case["kind"] == "parser":
                    with self.assertRaisesRegex(SyntaxError, case["error"]):
                        parse_program([case["source"]])
                elif case["kind"] == "formatter":
                    with self.assertRaisesRegex(FormatError, case["error"]):
                        format_source(case["source"])
                else:
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                        execute_lines([case["source"]], Runtime())
                    self.assertIn(case["error"], output.getvalue())


if __name__ == "__main__":
    unittest.main()
