import tempfile
import unittest

from lang.interpreter import run_file


class ExtendedMilestoneOneTests(unittest.TestCase):
    def run_program(self, source: str) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".yl", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(source)
            filename = handle.name
        try:
            import contextlib
            import io

            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                run_file(filename)
            return output.getvalue()
        finally:
            import os

            os.unlink(filename)

    def test_generic_function_explicit_type_argument(self):
        output = self.run_program(
            "func define identity<T> value:T -> T\n"
            "    return value\n"
            "endfunc\n"
            "func call identity<int> 42 -> result\n"
            "text output result\n"
        )
        self.assertEqual(output, "42\n")

    def test_generic_record_and_record_method(self):
        output = self.run_program(
            "record define Box<T> value:T\n"
            "record method Box add amount:int -> int\n"
            "    return self.value\n"
            "endmethod\n"
            "record create Box<int> box 42\n"
            "text output box.value\n"
            "text output box.add(0)\n"
        )
        self.assertEqual(output, "42\n42\n")

    def test_record_constructor_runs_on_create(self):
        output = self.run_program(
            "record define Person name:string\n"
            "record constructor Person name:string\n"
            "    setattr self name name\n"
            "endconstructor\n"
            "record create Person person Ada\n"
            "text output person.name\n"
        )
        self.assertEqual(output, "Ada\n")

    def test_defer_block_runs_in_reverse_order(self):
        output = self.run_program(
            "func define cleanup\n"
            "    defer\n"
            "        text output \"second\"\n"
            "    enddefer\n"
            "    defer\n"
            "        text output \"first\"\n"
            "    enddefer\n"
            "endfunc\n"
            "func call cleanup\n"
        )
        self.assertEqual(output, "first\nsecond\n")

    def test_generator_yields_values_in_for_loop(self):
        output = self.run_program(
            "func define values -> iterator\n"
            "    loop for item in [1, 2, 3]\n"
            "        yield item\n"
            "    endloop\n"
            "endfunc\n"
            "func call values -> generated\n"
            "loop for item in generated\n"
            "    text output item\n"
            "endloop\n"
        )
        self.assertEqual(output, "1\n2\n3\n")


if __name__ == "__main__":
    unittest.main()
