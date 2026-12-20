import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lang.bytecode import (
    BYTECODE_SCHEMA_VERSION,
    BYTECODE_VERSION,
    CACHE_FORMAT_VERSION,
    Op,
    _Compiler,
    cache_enabled,
    cache_file_for,
    clear_compile_cache,
    compile_program,
    default_cache_dir,
    load_cached_program,
    save_cached_program,
    select_engine,
    should_use_bytecode,
    validate_engine,
)
from lang.interpreter import (
    Runtime,
    execute_lines,
    interpret,
    run_file,
)


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPOSITORY_ROOT / "YubaLANG.py"
EXAMPLES = REPOSITORY_ROOT / "examples"
FULL_SUITE_MARKER = "__YUBALANG_FULL_DIFFERENTIAL_SUMMARY__"

LOOP_SOURCE = [
    "define var total: int = 0",
    "loop for 3",
    "    set total = total + 1",
    "endloop",
    "text output total",
]


def run_cli(*arguments, env=None, cwd=REPOSITORY_ROOT):
    return subprocess.run(
        [sys.executable, str(ENTRY_POINT), *map(str, arguments)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def execute_captured(source, engine, source_name="differential.yl"):
    runtime = Runtime(engine=engine)
    output = io.StringIO()
    exit_code = 0
    status = "ok"
    try:
        with contextlib.redirect_stdout(output):
            execute_lines(
                source.splitlines(),
                runtime,
                source_name,
            )
    except SystemExit as error:
        status = "exit"
        exit_code = error.code
    except BaseException as error:  # pragma: no cover - failure diagnostics
        status = f"raise:{type(error).__name__}:{error}"
    cleanup = cleanup_summary(runtime)
    return output.getvalue(), status, exit_code, cleanup


def cleanup_summary(runtime):
    return (
        len(runtime.resources),
        len(runtime.deferred_actions),
        len(runtime.scopes),
        len(runtime.open_files),
        len(runtime.call_stack),
    )


def run_example_captured(path, engine):
    runtime = Runtime(engine=engine)
    output = io.StringIO()
    exit_code = 0
    status = "ok"
    previous = os.getcwd()
    os.chdir(EXAMPLES)
    try:
        try:
            with contextlib.redirect_stdout(output):
                run_file(str(path), runtime=runtime, engine=engine)
        except SystemExit as error:
            status = "exit"
            exit_code = error.code
        except BaseException as error:  # pragma: no cover - failure diagnostics
            status = f"raise:{type(error).__name__}:{error}"
        cleanup = cleanup_summary(runtime)
    finally:
        os.chdir(previous)
    return output.getvalue(), status, exit_code, cleanup


class BytecodeTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_environment = {
            key: os.environ.get(key)
            for key in (
                "YUBALANG_CACHE_DIR",
                "YUBALANG_NO_BYTECODE_CACHE",
                "YUBALANG_ENGINE",
            )
        }
        self._cache_directory = tempfile.TemporaryDirectory()
        os.environ["YUBALANG_CACHE_DIR"] = self._cache_directory.name
        os.environ.pop("YUBALANG_NO_BYTECODE_CACHE", None)
        os.environ.pop("YUBALANG_ENGINE", None)
        clear_compile_cache()

    def tearDown(self):
        clear_compile_cache()
        for key, value in self._saved_environment.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._cache_directory.cleanup()

    @property
    def cache_directory(self):
        return Path(self._cache_directory.name)

    def run_source(self, lines, engine):
        runtime = Runtime(engine=engine)
        output = io.StringIO()
        exit_code = 0
        status = "ok"
        try:
            with contextlib.redirect_stdout(output):
                execute_lines(lines, runtime, "cache-test.yl")
        except SystemExit as error:
            status = "exit"
            exit_code = error.code
        return output.getvalue(), status, exit_code, runtime

    def cache_files(self):
        return sorted(self.cache_directory.rglob("*.json"))

    def write_loop_artifact(self):
        output, status, code, _ = self.run_source(LOOP_SOURCE, "bytecode")
        self.assertEqual((output, status, code), ("3\n", "ok", 0))
        files = self.cache_files()
        self.assertEqual(len(files), 1)
        return files[0]


class EngineSelectionTests(BytecodeTestCase):
    def test_should_use_bytecode_only_when_a_loop_amortizes_compilation(self):
        self.assertFalse(should_use_bytecode([]))
        self.assertFalse(should_use_bytecode(["# comment", ""]))
        self.assertFalse(
            should_use_bytecode([
                "define var total: int = 0",
                "set total = total + 1",
                "text output total",
            ])
        )
        self.assertFalse(should_use_bytecode(["loop for 3"]))
        self.assertFalse(
            should_use_bytecode([
                'text output "loop for 5 is just text"',
                "define var total: int = 0",
            ])
        )
        self.assertTrue(
            should_use_bytecode(["loop for 3", "    text output 1", "endloop"])
        )
        self.assertTrue(
            should_use_bytecode([
                "define var value: int = 0",
                "loop while value < 2",
                "    set value = value + 1",
                "endloop",
            ])
        )

    def test_runtime_and_select_engine_validate_overrides(self):
        runtime = Runtime(engine="auto")
        self.assertEqual(select_engine(runtime, LOOP_SOURCE, "x.yl"), "bytecode")
        self.assertEqual(
            select_engine(runtime, ["text output 1"], "x.yl"), "interpreter"
        )
        self.assertEqual(
            select_engine(runtime, ["text output 1"], "x.yl", engine_override="bytecode"),
            "bytecode",
        )
        self.assertEqual(
            select_engine(runtime, LOOP_SOURCE, "x.yl", engine_override="interpreter"),
            "interpreter",
        )
        with self.assertRaisesRegex(ValueError, "Unknown engine 'bogus'"):
            validate_engine("bogus")
        with self.assertRaisesRegex(ValueError, "Unknown engine 'bogus'"):
            Runtime(engine="bogus")
        with self.assertRaisesRegex(ValueError, "Unknown engine 'bogus'"):
            select_engine(runtime, LOOP_SOURCE, "x.yl", engine_override="bogus")

    def test_environment_default_engine_is_validated(self):
        os.environ["YUBALANG_ENGINE"] = "bytecode"
        self.assertEqual(Runtime().engine, "bytecode")
        os.environ["YUBALANG_ENGINE"] = "auto"
        self.assertEqual(Runtime().engine, "auto")
        os.environ["YUBALANG_ENGINE"] = "invalid"
        with self.assertRaisesRegex(ValueError, "Unknown engine 'invalid'"):
            Runtime()

    def test_programmatic_engine_switches_update_runtime_and_fall_back(self):
        runtime = Runtime(engine="interpreter")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            execute_lines(LOOP_SOURCE, runtime, "programmatic.yl", engine="bytecode")
        self.assertEqual(output.getvalue(), "3\n")
        self.assertEqual(runtime.engine, "bytecode")
        self.assertEqual(runtime.require_var("total")["value"], 3)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            interpret("text output 7", runtime, "programmatic.yl", engine="interpreter")
        self.assertEqual(output.getvalue(), "7\n")
        self.assertEqual(runtime.engine, "interpreter")

        with self.assertRaisesRegex(ValueError, "Unknown engine 'bad'"):
            execute_lines(["text output 1"], Runtime(), engine="bad")
        with self.assertRaisesRegex(ValueError, "Unknown engine 'bad'"):
            interpret("text output 1", Runtime(), engine="bad")

        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / "switch.yl"
            filename.write_text("text output 11\n", encoding="utf-8")
            runtime = Runtime(engine="interpreter")
            with contextlib.redirect_stdout(io.StringIO()):
                run_file(str(filename), runtime=runtime, engine="bytecode")
            self.assertEqual(runtime.engine, "bytecode")
            with self.assertRaisesRegex(ValueError, "Unknown engine 'bad'"):
                run_file(str(filename), runtime=runtime, engine="bad")

    def test_auto_selects_interpreter_for_straight_line_and_bytecode_for_loops(self):
        straight = [
            "define var value: int = 2",
            "set value = value + 3",
            "text output value",
        ]
        output, status, code, _ = self.run_source(straight, "auto")
        self.assertEqual((output, status, code), ("5\n", "ok", 0))
        self.assertEqual(self.cache_files(), [])

        clear_compile_cache()
        output, status, code, _ = self.run_source(LOOP_SOURCE, "auto")
        self.assertEqual((output, status, code), ("3\n", "ok", 0))
        self.assertEqual(len(self.cache_files()), 1)

        for path in self.cache_files():
            path.unlink()
        clear_compile_cache()
        self.run_source(straight, "bytecode")
        self.assertEqual(len(self.cache_files()), 1)

    def test_compiler_falls_back_for_unclosed_blocks_without_changing_diagnostics(self):
        source = ["loop for 3", "    text output 1"]
        self.assertIsNone(compile_program(source, "broken.yl"))
        reference = execute_captured("\n".join(source), "interpreter", "broken.yl")
        bytecode = execute_captured("\n".join(source), "bytecode", "broken.yl")
        self.assertEqual(bytecode, reference)
        self.assertEqual(bytecode[1], "exit")
        self.assertIn("Missing endloop", bytecode[0])


class DifferentialSemanticsTests(BytecodeTestCase):
    CONFORMANCE_CASES = {
        "arithmetic_and_conditions": """
define var value: int = 7
define var total: int = 0
if value > 5 and value < 10
    set total = (value + 3) * 4 - 2
elseif value == 5 or value == 6
    set total = -1
else
    set total = 0
endif
text output total
""",
        "loops_break_continue_and_scopes": """
define var numbers: list[int] = [1, 2, 3, 4, 5]
define var total: int = 0
loop for number in numbers
    define var temporary: int = number
    if temporary == 2
        continue
    endif
    if temporary == 5
        break
    endif
    set total = total + temporary
endloop
loop for 3
    set total = total + 1
endloop
define var countdown: int = 2
loop while countdown > 0
    set total = total + countdown
    set countdown = countdown - 1
endloop
text output total
""",
        "collections_indexing_and_mutation": """
define var values: list = [8, 3, 5, 2]
define var ordered: list = []
sorted values ordered
define var middle: list = ordered[1:3]
define var mapping: dict = {'name': 'Ada', 'score': 7}
define var mapping_name: string = ""
dict get mapping 'name' mapping_name
text output middle
text output mapping_name
text output mapping.score
values.append(9)
text output values
""",
        "functions_closures_generics": """
func define identity<T> value:T -> T
    return value
endfunc
func define make_counter -> () -> int
    define var count: int = 0
    func define increment -> int
        set count = count + 1
        return count
    endfunc
    return increment
endfunc
func call identity<int> 42 -> answer
func call make_counter -> counter
define var first: int = 0
define var second: int = 0
func call counter -> first
func call counter -> second
text output answer
text output first
text output second
""",
        "records_methods_and_constructors": """
record define Person name:string age:int
record constructor Person name:string age:int
setattr self name name
setattr self age age
endconstructor
record method Person greeting -> string
return f'{self.name}:{self.age}'
endmethod
record create Person person Ada 37
text output person.greeting()
text output person.name
setattr person age 38
text output person.greeting()
""",
        "enums_and_match": """
enum define Color red green blue
enum value Color.red color
match color
    case Color.red
        text output "red"
    case Color.green
        text output "green"
    else
        text output "blue"
endmatch
""",
        "errors_try_catch_finally": """
define var log: list = []
try
    try
        throw "problem"
    finally
        list append log "inner"
    endtry
catch problem
    list append log problem
finally
    list append log "outer"
endtry
text output log
""",
        "defer_and_generators": """
func define cleanup
    defer
        text output "second"
    enddefer
    defer
        text output "first"
    enddefer
    return 1
endfunc
func define values -> iterator
    loop for item in [1, 2, 3]
        yield item * 2
    endloop
endfunc
define var ignored: int = 0
func call cleanup -> ignored
func call values -> generated
loop for item in generated
    text output item
endloop
""",
        "lambdas_formatting_and_coalescing": """
define var offset: int = 1
define var increment: (int) -> int = lambda value: value + offset
text output increment(4)
define var missing: string | none = none
text output missing?.upper() ?: "fallback"
text output f'value={increment(5):d}'
""",
        "resource_and_file_cleanup": """
define var file_name: string = ""
define var text: string = ""
open "fixtures/message.txt" "r" input_file
file read input_file text
text output text
close input_file
text output file_name
""",
    }

    def test_conformance_cases_match_output_diagnostics_and_cleanup(self):
        for name, source in self.CONFORMANCE_CASES.items():
            with self.subTest(case=name):
                previous = os.getcwd()
                if name == "resource_and_file_cleanup":
                    os.chdir(EXAMPLES)
                try:
                    reference = execute_captured(source, "interpreter", f"{name}.yl")
                    bytecode = execute_captured(source, "bytecode", f"{name}.yl")
                finally:
                    os.chdir(previous)
                self.assertEqual(bytecode, reference)
                self.assertEqual(reference[1], "ok", reference[0])
                self.assertEqual(sum(reference[3]), 1)
                compile_errors = []
                if compile_program(source.strip().splitlines(), f"{name}.yl") is None:
                    compile_errors.append(name)
                self.assertEqual(compile_errors, [])

    def test_dictionary_and_sequence_evaluation_order_matches(self):
        source = """
func define emit value -> int
    text output value
    return value
endfunc
define var mapping: dict = {emit(1): emit(2), emit(3): emit(4)}
define var values: list = [emit(5), emit(6)]
define var pair: tuple = (emit(7), emit(8))
define var distinct: set = {emit(9), emit(10)}
text output mapping
text output values
text output pair
text output distinct
"""
        reference = execute_captured(source, "interpreter", "order.yl")
        bytecode = execute_captured(source, "bytecode", "order.yl")
        self.assertEqual(bytecode, reference)
        self.assertEqual(reference[1], "ok", reference[0])
        self.assertIn("2\n1\n4\n3", reference[0])

    def test_diagnostics_and_error_locations_match(self):
        cases = {
            "division": "define var result: int = 1 / 0",
            "undefined": "define var result: int = missing + 1",
            "condition": "if 1\n    text output 1\nendif",
            "index": "define var values: list = [1]\nset values = values[5]",
            "mutation": (
                "define var values: list[int] = []\n"
                "loop for 4\n"
                "    list append values \"wrong\"\n"
                "endloop"
            ),
            "loop_iterable": "loop for item in 5\nendloop",
            "yield": "yield 1",
            "argument_type": (
                "func define takes value:int\n"
                "endfunc\n"
                "func call takes \"wrong\""
            ),
            "raw_block_syntax": (
                "define var value: int = 1\n"
                "loop for 2\n"
                "    try\n"
                "        set value = value / 0\n"
                "    finally\n"
                "        text output value\n"
                "    endtry\n"
                "endloop"
            ),
        }
        for name, source in cases.items():
            with self.subTest(case=name):
                reference = execute_captured(source, "interpreter", f"{name}.yl")
                bytecode = execute_captured(source, "bytecode", f"{name}.yl")
                self.assertEqual(bytecode, reference)
                self.assertNotEqual(reference[1], "ok", name)

    def test_fuzz_regression_corpus_matches_across_engines(self):
        corpus = json.loads(
            (
                Path(__file__).resolve().parent
                / "fixtures"
                / "fuzz"
                / "regressions.json"
            ).read_text(encoding="utf-8")
        )
        evaluator_cases = [
            case["source"] for case in corpus if case["kind"] == "evaluator"
        ]
        self.assertTrue(evaluator_cases)
        for source in evaluator_cases:
            with self.subTest(source=source):
                reference = execute_captured(source, "interpreter", "fuzz.yl")
                bytecode = execute_captured(source, "bytecode", "fuzz.yl")
                self.assertEqual(bytecode, reference)

    def test_compiled_program_contains_vm_instructions_not_only_raw_lines(self):
        source = [
            "define var values: list = [1, 2, 3]",
            "define var total: int = 0",
            "loop for value in values",
            "    if value > 1",
            "        set total = total + value",
            "    endif",
            "endloop",
            "text output total",
        ]
        program = compile_program(source, "compiled.yl")
        self.assertIsNotNone(program)
        ops = [instruction.op for instruction in program.instructions]
        self.assertIn(Op.FOR_ITER_NEXT, ops)
        self.assertIn(Op.CHECK_BOOL, ops)
        self.assertIn(Op.JUMP_IF_FALSE, ops)
        self.assertIn(Op.BINARY, ops)
        self.assertIn(Op.STORE_ASSIGN, ops)
        self.assertLess(ops.count(Op.RAW_LINES), len(ops))
        self.assertEqual(
            [entry.instruction for entry in program.source_map],
            list(range(len(program.instructions))),
        )
        self.assertEqual(
            [entry.line for entry in program.source_map],
            [instruction.line for instruction in program.instructions],
        )
        reference = execute_captured("\n".join(source), "interpreter", "compiled.yl")
        bytecode = execute_captured("\n".join(source), "bytecode", "compiled.yl")
        self.assertEqual(bytecode, reference)
        self.assertEqual(reference[0], "5\n")

    def test_examples_match_output_diagnostics_and_cleanup(self):
        entries = sorted(
            path
            for path in EXAMPLES.rglob("*.yl")
            if path.with_suffix(".expected.txt").exists()
        )
        self.assertGreaterEqual(len(entries), 16)
        for entry in entries:
            with self.subTest(example=entry.relative_to(EXAMPLES)):
                reference = run_example_captured(entry, "interpreter")
                bytecode = run_example_captured(entry, "bytecode")
                self.assertEqual(bytecode, reference)
                self.assertEqual(reference[1], "ok", reference[0])
                self.assertEqual(sum(reference[3]), 1)

    def test_full_suite_passes_under_both_engines(self):
        script = (
            "import sys, unittest\n"
            "from pathlib import Path\n"
            "root = Path(sys.argv[1])\n"
            "sys.path.insert(0, str(root))\n"
            "loader = unittest.TestLoader()\n"
            "suite = unittest.TestSuite()\n"
            "for path in sorted((root / 'tests').glob('test_*.py')):\n"
            "    if path.name == 'test_milestone2_bytecode.py':\n"
            "        continue\n"
            "    suite.addTests(loader.discover(str(root / 'tests'), pattern=path.name))\n"
            "result = unittest.TextTestRunner(verbosity=1).run(suite)\n"
            "print('" + FULL_SUITE_MARKER + "' + ' '.join(str(value) for value in "
            "(result.testsRun, len(result.failures), len(result.errors), len(result.skipped))))\n"
            "sys.exit(0 if result.wasSuccessful() else 1)\n"
        )
        summaries = {}
        for engine in ("interpreter", "bytecode"):
            environment = os.environ.copy()
            environment["YUBALANG_ENGINE"] = engine
            environment["YUBALANG_NO_BYTECODE_CACHE"] = "1"
            result = subprocess.run(
                [sys.executable, "-c", script, str(REPOSITORY_ROOT)],
                cwd=REPOSITORY_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(
                result.returncode,
                0,
                f"{engine} suite failed:\n{result.stdout}\n{result.stderr}",
            )
            match = re.search(
                re.escape(FULL_SUITE_MARKER) + r"(\d+) (\d+) (\d+) (\d+)",
                result.stdout,
            )
            self.assertIsNotNone(match, result.stdout[-2000:])
            summaries[engine] = tuple(int(group) for group in match.groups())
        self.assertEqual(summaries["interpreter"], summaries["bytecode"])
        self.assertEqual(summaries["interpreter"][1:], (0, 0, summaries["interpreter"][3]))
        self.assertGreater(summaries["interpreter"][0], 0)


class BytecodeCacheTests(BytecodeTestCase):
    def test_artifact_is_versioned_json_with_valid_source_map_and_reuses_disk_cache(self):
        path = self.write_loop_artifact()
        self.assertEqual(path.parent, self.cache_directory / f"v{BYTECODE_VERSION}")
        artifact = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(artifact["schema_version"], BYTECODE_SCHEMA_VERSION)
        self.assertEqual(artifact["cache_format_version"], CACHE_FORMAT_VERSION)
        self.assertEqual(artifact["bytecode_version"], BYTECODE_VERSION)
        self.assertTrue(artifact["runtime_version"])
        self.assertTrue(artifact["language_version"])
        self.assertTrue(artifact["source_hash"])
        self.assertTrue(artifact["program_hash"])
        self.assertIsInstance(artifact["constants"], list)
        self.assertIsInstance(artifact["instructions"], list)
        self.assertIsInstance(artifact["source_map"], list)
        self.assertEqual(
            len(artifact["source_map"]), len(artifact["instructions"])
        )
        self.assertEqual(
            [entry[0] for entry in artifact["source_map"]],
            list(range(len(artifact["instructions"]))),
        )
        self.assertEqual(
            [entry[1] for entry in artifact["source_map"]],
            [instruction[2] for instruction in artifact["instructions"]],
        )
        self.assertNotIn("pickle", path.read_text(encoding="utf-8"))

        clear_compile_cache()
        with mock.patch.object(
            _Compiler, "compile", side_effect=AssertionError("compiler should not run")
        ):
            output, status, code, runtime = self.run_source(LOOP_SOURCE, "bytecode")
        self.assertEqual((output, status, code), ("3\n", "ok", 0))
        self.assertEqual(runtime.require_var("total")["value"], 3)

    def test_corrupt_and_tampered_caches_are_ignored_safely(self):
        path = self.write_loop_artifact()
        valid = json.loads(path.read_text(encoding="utf-8"))

        path.write_text("{not valid json", encoding="utf-8")
        clear_compile_cache()
        self.assertIsNone(load_cached_program(LOOP_SOURCE, "cache-test.yl"))
        output, status, code, _ = self.run_source(LOOP_SOURCE, "bytecode")
        self.assertEqual((output, status, code), ("3\n", "ok", 0))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schema_version"], 1)

        variants = {
            "schema_version": 999,
            "cache_format_version": 999,
            "bytecode_version": 999,
            "runtime_version": "0.0.0",
            "language_version": "0.0",
            "source_hash": "0" * 64,
            "program_hash": "1" * 64,
        }
        for field, value in variants.items():
            with self.subTest(field=field):
                artifact = json.loads(json.dumps(valid))
                artifact[field] = value
                path.write_text(json.dumps(artifact), encoding="utf-8")
                self.assertIsNone(load_cached_program(LOOP_SOURCE, "cache-test.yl"))
                clear_compile_cache()
                output, status, code, _ = self.run_source(LOOP_SOURCE, "bytecode")
                self.assertEqual((output, status, code), ("3\n", "ok", 0))

        structurally_invalid = [
            {"constants": [{"nested": 1}]},
            {"instructions": [[999, None, 1]]},
            {"instructions": [[True, None, 1]]},
            {"source_map": []},
            {"constants": ["wrong"], "instructions": [[int(Op.LOAD_CONST), 0, 1]]},
            {"instructions": [[int(Op.LOAD_NAME), 5, 1]]},
            {"instructions": [[int(Op.LINE), None, 0]]},
        ]
        for index, override in enumerate(structurally_invalid):
            with self.subTest(invalid=index):
                artifact = json.loads(json.dumps(valid))
                artifact.update(override)
                if "source_map" not in override:
                    artifact["source_map"] = [
                        [position, item[2]]
                        for position, item in enumerate(artifact["instructions"])
                    ]
                path.write_text(json.dumps(artifact), encoding="utf-8")
                self.assertIsNone(load_cached_program(LOOP_SOURCE, "cache-test.yl"))

    def test_stale_source_content_at_a_matching_path_is_rejected(self):
        path = self.write_loop_artifact()
        artifact = path.read_text(encoding="utf-8")
        changed = [
            line.replace("= 0", "= 10") if "total: int" in line else line
            for line in LOOP_SOURCE
        ]
        changed_path = cache_file_for(changed)
        changed_path.parent.mkdir(parents=True, exist_ok=True)
        changed_path.write_text(artifact, encoding="utf-8")
        clear_compile_cache()
        output, status, code, _ = self.run_source(changed, "bytecode")
        self.assertEqual((output, status, code), ("13\n", "ok", 0))
        self.assertNotEqual(str(changed_path), str(path))

    def test_atomic_save_preserves_existing_artifact_and_cleans_temporary_files(self):
        path = self.write_loop_artifact()
        original = path.read_text(encoding="utf-8")
        program = compile_program(LOOP_SOURCE, "cache-test.yl")
        self.assertIsNotNone(program)

        with mock.patch(
            "lang.bytecode.os.replace", side_effect=OSError("disk full")
        ):
            save_cached_program(program)
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual([item.name for item in path.parent.iterdir()], [path.name])

        with mock.patch(
            "lang.bytecode.json.dump", side_effect=TypeError("not serializable")
        ):
            save_cached_program(program)
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual([item.name for item in path.parent.iterdir()], [path.name])

    def test_cache_disable_variable_prevents_reads_and_writes(self):
        self.write_loop_artifact()
        for path in self.cache_files():
            path.unlink()
        os.environ["YUBALANG_NO_BYTECODE_CACHE"] = "1"
        self.assertFalse(cache_enabled())
        clear_compile_cache()
        output, status, code, _ = self.run_source(LOOP_SOURCE, "bytecode")
        self.assertEqual((output, status, code), ("3\n", "ok", 0))
        self.assertEqual(self.cache_files(), [])
        self.assertIsNone(load_cached_program(LOOP_SOURCE, "cache-test.yl"))
        program = compile_program(LOOP_SOURCE, "cache-test.yl")
        save_cached_program(program)
        self.assertEqual(self.cache_files(), [])

    def test_custom_line_mapping_skips_disk_cache_and_preserves_locations(self):
        lines = ["set value = missing + 1"]
        clear_compile_cache()
        runtime = Runtime(engine="bytecode")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as raised:
            execute_lines(lines, runtime, "mapped.yl", line_numbers=[42])
        self.assertEqual(raised.exception.code, 1)
        self.assertIn("mapped.yl:42", output.getvalue())
        self.assertEqual(list(self.cache_directory.rglob("*.json")), [])
        self.assertIsNone(
            load_cached_program(lines, "mapped.yl", line_numbers=[42])
        )

    def test_cache_directory_and_file_path_use_environment_override(self):
        os.environ["YUBALANG_CACHE_DIR"] = str(self.cache_directory / "configured")
        self.assertEqual(default_cache_dir(), self.cache_directory / "configured")
        path = cache_file_for(LOOP_SOURCE)
        self.assertEqual(path.parent, self.cache_directory / "configured" / "v1")
        self.assertTrue(path.name.endswith(".json"))
        self.assertEqual(len(path.stem), 64)


class CliEngineTests(BytecodeTestCase):
    def _script(self, directory):
        path = Path(directory) / "main.yl"
        path.write_text(
            "func define double value:int -> int\n"
            "    return value * 2\n"
            "endfunc\n"
            "define var total: int = 0\n"
            "loop for 3\n"
            "    func call double total -> total\n"
            "    set total = total + 1\n"
            "endloop\n"
            "text output total\n",
            encoding="utf-8",
        )
        return path

    def test_cli_engine_switch_and_default_auto_behavior(self):
        with tempfile.TemporaryDirectory() as directory:
            script = self._script(directory)
            for engine, writes_cache in (
                ("auto", True),
                ("interpreter", False),
                ("bytecode", True),
            ):
                with self.subTest(engine=engine):
                    for path in self.cache_files():
                        path.unlink()
                    clear_compile_cache()
                    result = run_cli(f"--engine={engine}", script)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(result.stdout, "7\n")
                    self.assertEqual(bool(self.cache_files()), writes_cache)

            clear_compile_cache()
            for path in self.cache_files():
                path.unlink()
            result = run_cli("--engine", "bytecode", script)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, "7\n")
            self.assertEqual(len(self.cache_files()), 1)

    def test_cli_rejects_invalid_or_missing_engine_values(self):
        with tempfile.TemporaryDirectory() as directory:
            script = self._script(directory)
            invalid = run_cli("--engine=bogus", script)
            self.assertEqual(invalid.returncode, 2)
            self.assertIn(
                "--engine must be auto, interpreter, or bytecode",
                invalid.stderr,
            )
            missing = run_cli("--engine")
            self.assertEqual(missing.returncode, 2)
            self.assertIn(
                "--engine requires auto, interpreter, or bytecode",
                missing.stderr,
            )
            environment = os.environ.copy()
            environment["YUBALANG_ENGINE"] = "invalid"
            invalid_environment = run_cli(script, env=environment)
            self.assertEqual(invalid_environment.returncode, 2)
            self.assertIn(
                "YUBALANG_ENGINE must be auto, interpreter, or bytecode",
                invalid_environment.stderr,
            )

    def test_cli_engine_switch_applies_to_run_project_and_env_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "project"
            project.mkdir()
            (project / "yuba.json").write_text(
                json.dumps({
                    "name": "engine-project",
                    "version": "0.1.0",
                    "entry": "main.yl",
                    "yubalang": "1.4",
                    "dependencies": {},
                }),
                encoding="utf-8",
            )
            (project / "main.yl").write_text(
                "define var total: int = 0\n"
                "loop for 2\n"
                "    set total = total + 1\n"
                "endloop\n"
                "text output total\n",
                encoding="utf-8",
            )
            outputs = []
            for engine in ("interpreter", "bytecode"):
                result = run_cli(f"--engine={engine}", "run", project)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                outputs.append(result.stdout)
            self.assertEqual(outputs, ["2\n", "2\n"])

            environment = os.environ.copy()
            environment["YUBALANG_ENGINE"] = "interpreter"
            for path in self.cache_files():
                path.unlink()
            result = run_cli(project / "main.yl", env=environment)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, "2\n")
            self.assertEqual(self.cache_files(), [])

            environment["YUBALANG_ENGINE"] = "bytecode"
            result = run_cli(project / "main.yl", env=environment)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout, "2\n")
            self.assertEqual(len(self.cache_files()), 1)


if __name__ == "__main__":
    unittest.main()

