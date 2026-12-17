import contextlib
import io
import sys
import unittest

from lang.expressions import evaluate_expression, parse_expression
from lang.interpreter import Runtime, execute_lines
from lang.lsp import analyze_document
from lang.syntax import parse_program, tokenize_line
from lang.type_system import parse_type
from lang.typecheck import check_types


class ExpressionTests(unittest.TestCase):
    def test_precedence_parentheses_and_associativity(self):
        runtime = Runtime()
        self.assertEqual(evaluate_expression("1 + 2 * 3", runtime), 7)
        self.assertEqual(evaluate_expression("(1 + 2) * 3", runtime), 9)
        self.assertEqual(evaluate_expression("2 ** 3 ** 2", runtime), 512)
        self.assertEqual(evaluate_expression("-2 ** 2", runtime), -4)

    def test_boolean_operators_short_circuit_and_require_booleans(self):
        runtime = Runtime()
        self.assertFalse(evaluate_expression("false and missing", runtime))
        self.assertTrue(evaluate_expression("true or missing", runtime))
        with self.assertRaisesRegex(TypeError, "boolean operands"):
            evaluate_expression("1 and true", runtime)

    def test_only_supported_expression_syntax_is_accepted(self):
        for source in (
            "1 if true else 0",
            "(f() for x in values)",
            "range()",
            "range(1, 2, 3, 4)",
            "range(start=1)",
        ):
            with self.subTest(source=source), self.assertRaises(SyntaxError):
                parse_expression(source)

    def test_attribute_index_slice_and_method_access(self):
        from lang.runtime import RecordValue

        runtime = Runtime()
        runtime.define_var("values", "list[int]", [1, 2, 3])
        runtime.define_var("mapping", "dict[string, int]", {"a": 1})
        runtime.define_var(
            "point", "Point", RecordValue("Point", {"x": 4, "y": 5})
        )
        self.assertEqual(evaluate_expression("values[0] + values[-1]", runtime), 4)
        self.assertEqual(evaluate_expression("values[1:3]", runtime), [2, 3])
        self.assertEqual(evaluate_expression("mapping['a']", runtime), 1)
        self.assertEqual(evaluate_expression("mapping.a", runtime), 1)
        self.assertEqual(evaluate_expression("point.x + point.y", runtime), 9)
        self.assertEqual(
            evaluate_expression("' Ada '.strip().upper()", runtime), "ADA"
        )
        self.assertEqual(
            evaluate_expression("'a,b'.split(',')", runtime), ["a", "b"]
        )
        self.assertEqual(
            evaluate_expression("'Ada'.startswith('A')", runtime), True
        )
        runtime.define_var("mutable", "list[int]", [1])
        evaluate_expression("mutable.append(2)", runtime)
        self.assertEqual(evaluate_expression("mutable.pop()", runtime), 2)
        self.assertEqual(
            evaluate_expression("mapping.keys()", runtime), ["a"]
        )

    def test_argument_and_literal_unpacking(self):
        runtime = Runtime()
        runtime.define_var("values", "list[int]", [1, 2])
        runtime.define_var("extra", "dict[string, int]", {"c": 3})
        self.assertEqual(
            evaluate_expression("[*values, 3]", runtime), [1, 2, 3]
        )
        self.assertEqual(
            evaluate_expression("(*values, 3)", runtime), (1, 2, 3)
        )
        self.assertEqual(
            evaluate_expression("{**extra, 'd': 4}", runtime),
            {"c": 3, "d": 4},
        )
        from lang.runtime import UserFunction

        runtime.functions["sum3"] = UserFunction(
            ["a", "b", "c"], ["return a + b + c"]
        )
        self.assertEqual(
            evaluate_expression("sum3(*values, c=3)", runtime), 6
        )

    def test_invalid_access_and_methods_report_source_located_errors(self):
        from lang.runtime import RecordValue

        runtime = Runtime()
        runtime.define_var(
            "point", "Point", RecordValue("Point", {"x": 1})
        )
        with self.assertRaisesRegex(AttributeError, "no field named 'y'"):
            evaluate_expression("point.y", runtime)
        with self.assertRaisesRegex(AttributeError, "no supported method"):
            evaluate_expression("'text'.missing()", runtime)
        with self.assertRaisesRegex(TypeError, "cannot be indexed"):
            evaluate_expression("5[0]", runtime)

    def test_function_calls_are_supported_in_expressions(self):
        output = io.StringIO()
        source = [
            "func define double value:int -> int",
            "    return value * 2",
            "endfunc",
            "define var total: int = double(3) + double(4)",
            "define var named: int = double(value=5)",
            "text output double(total)",
            "define var squares: list[int] = [double(x) for x in range(3)]",
            "text output squares",
        ]
        with contextlib.redirect_stdout(output):
            execute_lines(source, source_name="calls.yl")

        self.assertEqual(output.getvalue(), "28\n[0, 2, 4]\n")

    def test_expression_calls_report_missing_functions_and_arguments(self):
        runtime = Runtime()
        with self.assertRaisesRegex(ValueError, "is not defined"):
            evaluate_expression("missing(1)", runtime)
        execute_lines(
            [
                "func define greet name",
                "    return name",
                "endfunc",
            ],
            runtime,
        )
        with self.assertRaisesRegex(TypeError, "expects 1 argument"):
            evaluate_expression("greet()", runtime)

    def test_static_checker_infers_expression_call_results(self):
        self.assertEqual(
            check_types(
                [
                    "func define double value:int -> int",
                    "    return value * 2",
                    "endfunc",
                    'define var invalid: string = ""',
                    "set invalid = double(2)",
                ]
            ),
            [(4, "Type mismatch: assignment has type 'int' but variable "
                 "'invalid' has type 'string'.")],
        )

    def test_f_strings_and_list_comprehensions(self):
        runtime = Runtime()
        runtime.define_var("name", "string", "Terps")
        runtime.define_var("numbers", "list", [1, 2, 3, 4])
        runtime.define_var("count", "int", 7)
        self.assertEqual(
            evaluate_expression('f"Hello, {name}!"', runtime),
            "Hello, Terps!",
        )
        self.assertEqual(
            evaluate_expression('f"{name!r}: {count:02d}"', runtime),
            "'Terps': 07",
        )
        self.assertEqual(
            evaluate_expression("[number * number for number in range(5)]", runtime),
            [0, 1, 4, 9, 16],
        )
        self.assertEqual(
            evaluate_expression(
                "[number for number in numbers if number % 2 == 0]", runtime
            ),
            [2, 4],
        )
        self.assertIsNone(runtime.get_var("number"))

    def test_f_strings_and_comprehensions_work_in_programs(self):
        output = io.StringIO()
        source = [
            'define var name: string = "Terps"',
            "define var squares: list[int] = [x * x for x in range(4)]",
            'text output f"Hello, {name}!"',
            "text output squares",
        ]
        with contextlib.redirect_stdout(output):
            execute_lines(source, source_name="expressions.yl")
        self.assertEqual(output.getvalue(), "Hello, Terps!\n[0, 1, 4, 9]\n")

    def test_command_parser_keeps_source_locations(self):
        nodes = parse_program(
            ["", "    text output value # comment"],
            source_name="sample.yl",
            line_numbers=[10, 11],
        )
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0].tokens, ("text", "output", "value"))
        self.assertEqual(nodes[0].location.source_name, "sample.yl")
        self.assertEqual(nodes[0].location.line, 11)
        self.assertEqual(nodes[0].location.column, 5)

    def test_declarations_assignment_output_comparisons_and_returns(self):
        output = io.StringIO()
        source = [
            "define var base: int = 2",
            "define var result: int = base * 3 + 1",
            "set result = (result - 1) ** 2",
            "text output result",
            "define var passed: bool = false",
            "compare result >= 36 and not false passed",
            "if passed",
            "    text output 'passed'",
            "endif",
            "func define calculate value:int -> int",
            "    return value * value",
            "endfunc",
            "define var square: int = 0",
            "func call calculate 5 -> square",
            "text output square",
        ]
        with contextlib.redirect_stdout(output):
            execute_lines(source, source_name="expressions.yl")

        self.assertEqual(output.getvalue(), "36\npassed\n25\n")

    def test_assignment_enforces_declared_type_and_existing_target(self):
        for source, message in (
            (["define var count: int = 1", "set count = true"], "Cannot assign"),
            (["set count = 1"], "is not defined"),
        ):
            output = io.StringIO()
            with self.subTest(source=source):
                with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                    execute_lines(source, source_name="assignment.yl")
            self.assertIn(message, output.getvalue())

    def test_control_conditions_must_be_boolean(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            execute_lines(["if 1", "endif"], source_name="condition.yl")
        self.assertIn("Condition must evaluate to a boolean.", output.getvalue())

    def test_language_server_parses_new_expression_forms(self):
        self.assertEqual(
            analyze_document(
                "define var value: int = 0\n"
                "set value = (2 + 3) * 4\n"
                "define var squares: list[int] = [x * x for x in range(5)]\n"
                'define var greeting: string = f"Value: {value}"\n'
                "if value >= 20 and not false\n"
                "    text output value\n"
                "endif\n"
            ),
            [],
        )
        diagnostics = analyze_document(
            "define var value: int = 0\n"
            "set value = 1 if true else 0\n"
        )
        self.assertTrue(any("Unsupported syntax" in item["message"] for item in diagnostics))
        self.assertEqual(
            analyze_document(
                "func define double value:int -> int\n"
                "    return value * 2\n"
                "endfunc\n"
                "define var total: int = double(2) + 1\n"
            ),
            [],
        )

    def test_static_checker_infers_expression_results(self):
        diagnostics = analyze_document(
            "define var count: int = 1\n"
            "set count = count + 2\n"
            "define var label: string = ''\n"
            "set label = count * 2\n"
            "if count\n"
            "endif\n"
        )
        messages = [item["message"] for item in diagnostics]
        self.assertEqual(len(messages), 2)
        self.assertTrue(any("assignment has type 'int'" in item for item in messages))
        self.assertTrue(any("condition has type 'int'" in item for item in messages))


class InterpreterCacheTests(unittest.TestCase):
    def setUp(self):
        parse_expression.cache_clear()

    def test_identical_expression_source_reuses_the_parsed_tree(self):
        first = parse_expression("1 + 2 * 3")
        second = parse_expression("1 + 2 * 3")
        self.assertIs(first, second)
        self.assertGreaterEqual(parse_expression.cache_info().hits, 1)

    def test_cached_tree_is_reevaluated_against_each_runtime(self):
        source = "value + 1"
        first = Runtime()
        first.define_var("value", "int", 1)
        second = Runtime()
        second.define_var("value", "int", 41)
        self.assertEqual(evaluate_expression(source, first), 2)
        self.assertEqual(evaluate_expression(source, second), 42)

    def test_invalid_expressions_still_raise_when_cached(self):
        for _ in range(2):
            with self.assertRaises(SyntaxError):
                parse_expression("1 if true else 0")

    def test_repeated_loop_body_preserves_diagnostics(self):
        source = [
            "loop for 2",
            "    text output missing_variable",
            "endloop",
        ]
        outputs = []
        for _ in range(2):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                execute_lines(source, source_name="loop-error.yl")
            outputs.append(output.getvalue())
        self.assertEqual(outputs[0], outputs[1])
        self.assertIn("loop-error.yl:2:17", outputs[0])
        self.assertIn(
            "Variable 'missing_variable' is not defined.", outputs[0]
        )

    def test_repeated_loop_execution_is_deterministic(self):
        source = [
            "define var total: int = 0",
            "loop for 3",
            "    set total = total + 2",
            "endloop",
            "text output total",
        ]
        outputs = []
        for _ in range(2):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                execute_lines(source, source_name="loop.yl")
            outputs.append(output.getvalue())
        self.assertEqual(outputs, ["6\n", "6\n"])


class InterpreterOptimizationTests(unittest.TestCase):
    def test_plain_call_fast_path_matches_typed_and_float_semantics(self):
        runtime = Runtime()
        source = [
            "func define scaled value:int factor:float -> float",
            "    return value * factor",
            "endfunc",
            "define var result: float = 0.0",
            "func call scaled 3 2.5 -> result",
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            execute_lines(source, runtime, "calls.yl")
        self.assertEqual(runtime.require_var("result")["value"], 7.5)

    def test_call_fast_path_keeps_diagnostics_and_locations(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            execute_lines(
                [
                    "func define takes value:int",
                    "    return value",
                    "endfunc",
                    "func call takes \"wrong\"",
                ],
                Runtime(),
                "call-error.yl",
            )
        self.assertIn("call-error.yl:4:1", output.getvalue())
        self.assertIn(
            "parameter 'value' requires type 'int', got 'string'.",
            output.getvalue(),
        )

    def test_generic_variadic_and_keyword_calls_still_use_general_path(self):
        runtime = Runtime()
        source = [
            "func define identity<T> value:T -> T",
            "    return value",
            "endfunc",
            "func define collect *values:int",
            "    return values",
            "endfunc",
            "func define add a:int b:int -> int",
            "    return a + b",
            "endfunc",
            "define var generic: int = 0",
            "define var variadic: tuple = ()",
            "define var keyword: int = 0",
            "func call identity<int> 7 -> generic",
            "func call collect 1 2 3 -> variadic",
            "func call add 2 b=5 -> keyword",
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            execute_lines(source, runtime, "general-calls.yl")
        self.assertEqual(runtime.require_var("generic")["value"], 7)
        self.assertEqual(runtime.require_var("variadic")["value"], (1, 2, 3))
        self.assertEqual(runtime.require_var("keyword")["value"], 7)

    def test_dispatch_table_routes_set_and_type_commands(self):
        runtime = Runtime()
        source = [
            "type define Count = int",
            "define var values: set = {1, 2}",
            "define var total: Count = 4",
            "define var kind: string = \"\"",
            "set add values 3",
            "set total = total + 1",
            "type values kind",
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            execute_lines(source, runtime, "dispatch.yl")
        self.assertEqual(runtime.require_var("values")["value"], {1, 2, 3})
        self.assertEqual(runtime.require_var("total")["value"], 5)
        self.assertEqual(runtime.require_var("kind")["value"], "set")

    def test_unknown_command_preserves_diagnostic_location(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            execute_lines(["unknown thing"], Runtime(), "dispatch-error.yl")
        self.assertIn("dispatch-error.yl:1:1", output.getvalue())
        self.assertIn("Unknown command: unknown", output.getvalue())

    def test_identifier_tokens_are_interned_and_parse_types_are_cached(self):
        first = tokenize_line("set value = 1")
        second = tokenize_line("set value = 1")
        self.assertIs(first[1], second[1])
        self.assertIs(first[1], sys.intern("value"))
        self.assertIs(first[0], sys.intern("set"))
        self.assertIs(
            tokenize_line("define var value: int = 1")[3],
            sys.intern("int"),
        )

        parse_type.cache_clear()
        one = parse_type("dict[string, list[int]]")
        two = parse_type("dict[string, list[int]]")
        self.assertIs(one, two)
        self.assertGreaterEqual(parse_type.cache_info().hits, 1)
        for _ in range(2):
            with self.assertRaises(ValueError):
                parse_type("list[")

    def test_scope_lookup_handles_locals_closures_blocks_and_globals(self):
        runtime = Runtime()
        source = [
            "define var base: int = 10",
            "func define compute value:int -> int",
            "    define var local: int = value + base",
            "    if true",
            "        define var local: int = local + 5",
            "        define var inside: int = local",
            "    endif",
            "    return local + base",
            "endfunc",
            "define var result: int = 0",
            "func call compute 2 -> result",
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            execute_lines(source, runtime, "scope.yl")
        self.assertEqual(runtime.require_var("result")["value"], 22)
        source = [
            "func define placeholder -> int",
            "    return 0",
            "endfunc",
            "func define make_counter -> () -> int",
            "    define var count: int = 0",
            "    func define increment -> int",
            "        set count = count + 1",
            "        return count",
            "    endfunc",
            "    return increment",
            "endfunc",
            "define var counter: ()->int = placeholder",
            "func call make_counter -> counter",
            "define var first: int = 0",
            "func call counter -> first",
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            execute_lines(source, runtime, "closure.yl")
        self.assertEqual(runtime.require_var("first")["value"], 1)

    def test_typed_assignment_fast_paths_and_alias_fallback(self):
        runtime = Runtime()
        runtime.define_var("count", "int", 1)
        runtime.assign_var("count", 8)
        self.assertEqual(runtime.require_var("count")["value"], 8)
        with self.assertRaisesRegex(TypeError, "Cannot assign a bool value .* 'int'"):
            runtime.assign_var("count", True)

        runtime.define_var("ratio", "float", 0.0)
        runtime.assign_var("ratio", 3)
        self.assertEqual(runtime.require_var("ratio")["value"], 3.0)
        self.assertEqual(runtime.require_var("ratio")["type"], "float")
        with self.assertRaisesRegex(TypeError, "Cannot assign a bool value"):
            runtime.assign_var("ratio", False)

        runtime.define_var("label", "string", "old")
        runtime.assign_var("label", "new")
        self.assertEqual(runtime.require_var("label")["value"], "new")
        runtime.define_var("flag", "bool", False)
        runtime.assign_var("flag", True)
        self.assertTrue(runtime.require_var("flag")["value"])

        runtime.type_aliases["int"] = parse_type("string")
        runtime.define_var("aliased", "int", "old")
        runtime.assign_var("aliased", "alias wins")
        self.assertEqual(runtime.require_var("aliased")["value"], "alias wins")

        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            execute_lines(
                ["define var total: int = 1", "set total = true"],
                Runtime(),
                "assign-error.yl",
            )
        self.assertIn("assign-error.yl:2:1", output.getvalue())
        self.assertIn("Cannot assign a bool value", output.getvalue())

    def test_integer_arithmetic_and_comparison_fast_paths(self):
        runtime = Runtime()
        cases = {
            "7 + 3": 10,
            "7 - 3": 4,
            "7 * 3": 21,
            "7 / 2": 3.5,
            "7 // 2": 3,
            "7 % 2": 1,
            "2 ** 9": 512,
            "2 + 3 < 6": True,
            "2 + 3 <= 5": True,
            "2 + 3 > 6": False,
            "2 + 3 >= 5": True,
            "2 + 3 == 5": True,
            "2 + 3 != 5": False,
            "true == 1": True,
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                result = evaluate_expression(source, runtime)
                self.assertEqual(result, expected)
        with self.assertRaisesRegex(TypeError, "Arithmetic operators require numeric"):
            evaluate_expression("true + 1", runtime)
        with self.assertRaises(TypeError):
            evaluate_expression("1 < 'x'", runtime)
        with self.assertRaises(ZeroDivisionError):
            evaluate_expression("1 // 0", runtime)

        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            execute_lines(
                ["define var bad: bool = false", "set bad = 1 < 'x'"],
                Runtime(),
                "compare-error.yl",
            )
        self.assertIn("compare-error.yl:2:1", output.getvalue())

    def test_collection_mutation_fast_paths_preserve_validation(self):
        runtime = Runtime()
        runtime.define_var("values", "list[int]", [1])
        evaluate_expression("values.append(2)", runtime)
        self.assertEqual(runtime.require_var("values")["value"], [1, 2])
        with self.assertRaisesRegex(TypeError, "Mutation would violate"):
            evaluate_expression("values.append('bad')", runtime)
        self.assertEqual(runtime.require_var("values")["value"], [1, 2])

        runtime.define_var("mapping", "dict[string, list[int]]", {"a": [1]})
        with self.assertRaisesRegex(TypeError, "Mutation would violate"):
            evaluate_expression("mapping['a'].append('bad')", runtime)
        evaluate_expression("mapping['a'].append(2)", runtime)
        self.assertEqual(runtime.require_var("mapping")["value"], {"a": [1, 2]})

        runtime.define_var("tags", "set[string]", {"a"})
        evaluate_expression("tags.add('b')", runtime)
        self.assertEqual(runtime.require_var("tags")["value"], {"a", "b"})
        with self.assertRaisesRegex(TypeError, "Mutation would violate"):
            evaluate_expression("tags.add(3)", runtime)

        limited = Runtime(max_collection_size=2)
        limited.define_var("items", "list[int]", [1])
        execute_lines(["list append items 2"], limited)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            execute_lines(
                ["list append items 3"],
                limited,
                "mutation-error.yl",
            )
        self.assertIn("mutation-error.yl:1:1", output.getvalue())
        self.assertIn("exceeds the maximum of 2", output.getvalue())
        self.assertEqual(limited.require_var("items")["value"], [1, 2])


if __name__ == "__main__":
    unittest.main()
