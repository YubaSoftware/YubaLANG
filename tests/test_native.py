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

from lang import native
from lang.interpreter import Runtime, execute_lines, run_file


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPOSITORY_ROOT / "YubaLANG.py"
EXAMPLES = REPOSITORY_ROOT / "examples"
BUILD_TOOL = REPOSITORY_ROOT / "tools" / "build_native.py"
FULL_SUITE_MARKER = "__YUBALANG_NATIVE_FULL_DIFFERENTIAL_SUMMARY__"

ENV_KEYS = (
    "YUBALANG_NATIVE",
    "YUBALANG_NATIVE_CACHE_DIR",
    "YUBALANG_NATIVE_BUILD",
    "YUBALANG_CC",
)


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


def cleanup_summary(runtime):
    return (
        len(runtime.resources),
        len(runtime.deferred_actions),
        len(runtime.scopes),
        len(runtime.open_files),
        len(runtime.call_stack),
    )


def execute_captured(source, source_name="differential.yl"):
    runtime = Runtime(engine="interpreter")
    output = io.StringIO()
    exit_code = 0
    status = "ok"
    try:
        with contextlib.redirect_stdout(output):
            execute_lines(source.splitlines(), runtime, source_name)
    except SystemExit as error:
        status = "exit"
        exit_code = error.code
    except BaseException as error:  # pragma: no cover - diagnostics
        status = f"raise:{type(error).__name__}:{error}"
    return output.getvalue(), status, exit_code, cleanup_summary(runtime)


def run_example_captured(path):
    runtime = Runtime(engine="interpreter")
    output = io.StringIO()
    exit_code = 0
    status = "ok"
    previous = os.getcwd()
    os.chdir(EXAMPLES)
    try:
        try:
            with contextlib.redirect_stdout(output):
                run_file(str(path), runtime=runtime, engine="interpreter")
        except SystemExit as error:
            status = "exit"
            exit_code = error.code
        except BaseException as error:  # pragma: no cover - diagnostics
            status = f"raise:{type(error).__name__}:{error}"
        cleanup = cleanup_summary(runtime)
    finally:
        os.chdir(previous)
    return output.getvalue(), status, exit_code, cleanup


@contextlib.contextmanager
def native_mode(mode, cache_dir=None):
    saved = {key: os.environ.get(key) for key in ENV_KEYS}
    os.environ["YUBALANG_NATIVE"] = mode
    if cache_dir is not None:
        os.environ["YUBALANG_NATIVE_CACHE_DIR"] = str(cache_dir)
    os.environ.pop("YUBALANG_NATIVE_BUILD", None)
    os.environ.pop("YUBALANG_CC", None)
    try:
        backend = native.reset_backend()
        yield backend
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        native.reset_backend()


class NativeTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._cache = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls._build_error = None
        saved = {key: os.environ.get(key) for key in ENV_KEYS}
        os.environ["YUBALANG_NATIVE_CACHE_DIR"] = cls._cache.name
        os.environ["YUBALANG_NATIVE"] = "on"
        os.environ.pop("YUBALANG_NATIVE_BUILD", None)
        os.environ.pop("YUBALANG_CC", None)
        try:
            cls._native_path = native.build(force=True)
        except Exception as error:
            cls._native_path = None
            cls._build_error = str(error)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            native.reset_backend()

    @classmethod
    def tearDownClass(cls):
        native.reset_backend()
        cls._cache.cleanup()

    def require_native(self):
        if self._native_path is None:
            self.skipTest(
                "Native extension could not be built: "
                f"{self._build_error or 'no compiler available'}"
            )

    def compare_modes(self, source, source_name="differential.yl"):
        self.require_native()
        with native_mode("off", self._cache.name) as disabled:
            self.assertIsNone(disabled)
            reference = execute_captured(source, source_name)
        with native_mode("on", self._cache.name) as enabled:
            self.assertIsNotNone(enabled)
            accelerated = execute_captured(source, source_name)
        self.assertEqual(accelerated, reference)
        return reference


class NativeBuildAndModeTests(NativeTestCase):
    def test_pure_python_mode_and_auto_do_not_build(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            env = os.environ.copy()
            env["YUBALANG_ENGINE"] = "interpreter"
            env["YUBALANG_NO_BYTECODE_CACHE"] = "1"
            env["YUBALANG_NATIVE_CACHE_DIR"] = directory
            env.pop("YUBALANG_NATIVE_BUILD", None)
            env.pop("YUBALANG_CC", None)
            for mode in ("off", "auto"):
                env["YUBALANG_NATIVE"] = mode
                result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import json; from lang import native; "
                        "print(json.dumps(native.status()))",
                    ],
                    cwd=REPOSITORY_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                status = json.loads(result.stdout)
                self.assertFalse(status["loaded"])
                self.assertFalse(status["enabled"])
                self.assertIsNone(status["error"])
                self.assertEqual(status["mode"], mode)

            program = Path(directory) / "program.yl"
            program.write_text('text output "pure python"\n', encoding="utf-8")
            env["YUBALANG_NATIVE"] = "off"
            result = run_cli(program, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "pure python\n")

    def test_build_tool_and_on_demand_loading(self):
        self.require_native()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            env = os.environ.copy()
            env["YUBALANG_NATIVE_CACHE_DIR"] = directory
            env["YUBALANG_NATIVE"] = "on"
            env.pop("YUBALANG_NATIVE_BUILD", None)
            env.pop("YUBALANG_CC", None)
            result = subprocess.run(
                [sys.executable, str(BUILD_TOOL), "--force", "--json"],
                cwd=REPOSITORY_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertTrue(payload["built"])
            built = Path(payload["path"])
            self.assertTrue(built.is_file())
            self.assertTrue(
                built.resolve().is_relative_to(Path(directory).resolve())
            )

            check = subprocess.run(
                [sys.executable, str(BUILD_TOOL), "--check", "--json"],
                cwd=REPOSITORY_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertTrue(json.loads(check.stdout)["available"])

            for mode, expected_loaded in (("auto", True), ("on", True), ("off", False)):
                env["YUBALANG_NATIVE"] = mode
                status_result = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import json; from lang import native; "
                        "print(json.dumps(native.status()))",
                    ],
                    cwd=REPOSITORY_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(status_result.returncode, 0, status_result.stderr)
                status = json.loads(status_result.stdout)
                self.assertEqual(status["loaded"], expected_loaded)
                self.assertEqual(status["enabled"], expected_loaded)
                if expected_loaded:
                    self.assertEqual(Path(status["path"]).resolve(), built.resolve())

    def test_missing_compiler_and_corrupt_cache_fall_back_cleanly(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            env = os.environ.copy()
            env["YUBALANG_ENGINE"] = "interpreter"
            env["YUBALANG_NO_BYTECODE_CACHE"] = "1"
            env["YUBALANG_NATIVE"] = "on"
            env["YUBALANG_NATIVE_CACHE_DIR"] = directory
            env.pop("YUBALANG_NATIVE_BUILD", None)
            env["YUBALANG_CC"] = str(Path(directory) / "missing-compiler")
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import json; from lang import native; "
                    "print(json.dumps(native.status()))",
                ],
                cwd=REPOSITORY_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            status = json.loads(result.stdout)
            self.assertEqual(status["mode"], "on")
            self.assertFalse(status["loaded"])
            self.assertFalse(status["enabled"])
            self.assertIsNotNone(status["error"])

            program = Path(directory) / "program.yl"
            program.write_text("define var total: int = 0\nloop for 4\n    set total = total + 2\nendloop\ntext output total\n", encoding="utf-8")
            run = run_cli(program, env=env)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout, "8\n")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            env = os.environ.copy()
            env["YUBALANG_ENGINE"] = "interpreter"
            env["YUBALANG_NO_BYTECODE_CACHE"] = "1"
            env["YUBALANG_NATIVE_CACHE_DIR"] = directory
            env["YUBALANG_NATIVE"] = "auto"
            env.pop("YUBALANG_NATIVE_BUILD", None)
            env.pop("YUBALANG_CC", None)
            create = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import pathlib; from lang import native; "
                    "path = pathlib.Path(native.extension_path()); "
                    "path.parent.mkdir(parents=True, exist_ok=True); "
                    "path.write_bytes(b'not a native extension'); print(path)",
                ],
                cwd=REPOSITORY_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(create.returncode, 0, create.stderr)
            status_result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import json; from lang import native; "
                    "print(json.dumps(native.status()))",
                ],
                cwd=REPOSITORY_ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(status_result.returncode, 0, status_result.stderr)
            status = json.loads(status_result.stdout)
            self.assertFalse(status["loaded"])
            self.assertIsNotNone(status["error"])

            program = Path(directory) / "program.yl"
            program.write_text('text output "fallback"\n', encoding="utf-8")
            run = run_cli(program, env=env)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout, "fallback\n")

    def test_native_helpers_fall_back_for_unsupported_inputs(self):
        self.require_native()
        with native_mode("on", self._cache.name) as backend:
            self.assertIsNotNone(backend)
            self.assertEqual(
                backend.tokenize_line("set total = total + 1"),
                ("set", "total", "=", "total", "+", "1"),
            )
            self.assertEqual(backend.tokenize_line(""), ())
            self.assertIsNone(backend.tokenize_line('set x = "quoted"'))
            self.assertIsNone(backend.tokenize_line("set x = 1 # comment"))
            self.assertIsNone(backend.tokenize_line("set x = a\\ b"))
            self.assertIsNotNone(backend.compile_expression("total + 1"))
            self.assertIsNone(backend.compile_expression("(total + 1)"))
            self.assertIsNone(backend.compile_expression("total + other * 2"))
            self.assertIsNone(backend.compile_expression("total ** 2"))

            runtime = Runtime()
            runtime.define_var("total", "int", 4)
            runtime.define_var("ratio", "float", 1.5)
            plan = backend.compile_expression("total + 1")
            self.assertEqual(backend.eval_expression(plan, runtime), 5)
            self.assertIs(
                backend.eval_expression(
                    backend.compile_expression("missing + 1"), runtime
                ),
                backend.FALLBACK,
            )
            self.assertIs(backend.get_index([1, 2, 3], 5), backend.FALLBACK)
            self.assertIs(backend.get_index([1, 2, 3], True), backend.FALLBACK)
            self.assertIs(backend.get_index([1, 2, 3], slice(0, 1)), backend.FALLBACK)
            self.assertIs(backend.get_index({"a": 1}, "a"), backend.FALLBACK)
            self.assertEqual(backend.get_index([1, 2, 3], -1), 3)
            self.assertEqual(backend.get_index("abc", 1), "b")
            self.assertEqual(backend.get_index(b"abc", 0), 97)

            self.assertIs(backend.assign_variable(runtime, "ratio", 2), backend.FALLBACK)
            self.assertIs(backend.assign_variable(runtime, "missing", 2), backend.FALLBACK)
            runtime.define_const("fixed", "int", 7)
            self.assertIs(backend.assign_variable(runtime, "fixed", 8), backend.FALLBACK)
            self.assertTrue(backend.assign_variable(runtime, "total", 9))
            self.assertEqual(runtime.require_var("total")["value"], 9)

            values = []
            self.assertTrue(backend.append_collection(runtime, values, 1))
            self.assertEqual(values, [1])
            self.assertIs(backend.append_collection(runtime, (1, 2), 3), backend.FALLBACK)
            runtime.define_var("typed", "list<int>", [])
            typed = runtime.require_var("typed")["value"]
            self.assertIs(backend.append_collection(runtime, typed, "wrong"), backend.FALLBACK)
            self.assertEqual(typed, [])

            self.assertEqual(backend.loop_count(5), 5)
            self.assertIs(backend.loop_count(True), backend.FALLBACK)
            self.assertIs(backend.loop_count(1.5), backend.FALLBACK)


class NativeDifferentialTests(NativeTestCase):
    TARGETED_CASES = {
        "tokenization_and_quotes": """
define var quoted: string = "a # not a comment"
define var single: string = 'single quoted'
text output quoted # real comment
text output single
""",
        "expressions_and_overflow": """
define var total: int = 0
loop for 25
    set total = total + 3
    set total = total * 2
    set total = total - 1
endloop
define var huge: int = 123456789012345678901234567890
set huge = huge + 1
text output total
text output huge
""",
        "loops_and_assignment": """
define var total: int = 0
define var count: int = 0
loop while count < 5
    set total = total + count
    set count = count + 1
endloop
loop for 0
    set total = total + 100
endloop
text output total
""",
        "collections_indexing_and_append": """
define var values: list = [1, 2, 3]
define var pair: tuple = (4, 5)
define var text_value: string = "yuba"
define var bytes_value: bytes = b"abc"
define var observed: int = 0
list append values 4
list get values -1 observed
text output observed
list get values 0 observed
text output observed
text output pair[-1]
text output values[-1]
text output text_value[1]
text output bytes_value[1]
""",
        "typed_collections_validate": """
define var values: list[int] = []
loop for 3
    list append values 7
endloop
try
    list append values "wrong"
catch type as error
    getattr error "message" message
    text output message
endtry
text output values
""",
        "scopes_and_functions": """
define var total: int = 1
func define update amount:int -> int
    define var total: int = 10
    if amount > 0
        set total = total + amount
    endif
    return total
endfunc
func define update_global amount:int
    set total = total + amount
endfunc
define var result: int = 0
func call update 5 -> result
func call update_global 4
text output result
text output total
""",
        "assignment_diagnostics": """
define var total: int = 1
set total = "wrong"
""",
        "constant_diagnostics": """
define const fixed: int = 1
set fixed = 2
""",
        "loop_count_diagnostics": """
loop for true
    text output "never"
endloop
""",
        "index_diagnostics": """
define var values: list = [1]
define var value: int = 0
list get values 5 value
""",
        "cleanup_order": """
define var log: list = []
func define cleanup
    defer
        list append log "second"
    enddefer
    defer
        list append log "first"
    enddefer
    return 1
endfunc
try
    func define ignored -> int
        func call cleanup -> ignored
    endfunc
finally
    list append log "finally"
endtry
text output log
""",
    }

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
    }

    def test_targeted_programs_match_across_native_modes(self):
        for name, source in self.TARGETED_CASES.items():
            with self.subTest(case=name):
                self.compare_modes(source, f"{name}.yl")

    def test_conformance_cases_match_output_diagnostics_and_cleanup(self):
        for name, source in self.CONFORMANCE_CASES.items():
            with self.subTest(case=name):
                reference = self.compare_modes(source, f"{name}.yl")
                self.assertEqual(reference[1], "ok", reference[0])
                self.assertEqual(sum(reference[3]), 1)

    def test_fuzz_regression_corpus_matches(self):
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
                self.compare_modes(source, "fuzz.yl")

    def test_examples_match_output_diagnostics_and_cleanup(self):
        self.require_native()
        entries = sorted(
            path
            for path in EXAMPLES.rglob("*.yl")
            if path.with_suffix(".expected.txt").exists()
        )
        self.assertGreaterEqual(len(entries), 16)
        for entry in entries:
            with self.subTest(example=entry.relative_to(EXAMPLES)):
                with native_mode("off", self._cache.name) as disabled:
                    self.assertIsNone(disabled)
                    reference = run_example_captured(entry)
                with native_mode("on", self._cache.name) as enabled:
                    self.assertIsNotNone(enabled)
                    accelerated = run_example_captured(entry)
                self.assertEqual(accelerated, reference)
                self.assertEqual(reference[1], "ok", reference[0])
                self.assertEqual(sum(reference[3]), 1)

    def test_full_suite_passes_with_native_enabled_and_disabled(self):
        self.require_native()
        script = (
            "import sys, unittest\n"
            "from pathlib import Path\n"
            "root = Path(sys.argv[1])\n"
            "sys.path.insert(0, str(root))\n"
            "loader = unittest.TestLoader()\n"
            "suite = unittest.TestSuite()\n"
            "excluded = {'test_milestone2_bytecode.py', 'test_native.py'}\n"
            "for path in sorted((root / 'tests').glob('test_*.py')):\n"
            "    if path.name in excluded:\n"
            "        continue\n"
            "    suite.addTests(loader.discover(str(root / 'tests'), pattern=path.name))\n"
            "result = unittest.TextTestRunner(verbosity=1).run(suite)\n"
            "print('" + FULL_SUITE_MARKER + "' + ' '.join(str(value) for value in "
            "(result.testsRun, len(result.failures), len(result.errors), len(result.skipped))))\n"
            "sys.exit(0 if result.wasSuccessful() else 1)\n"
        )
        summaries = {}
        for mode in ("off", "on"):
            environment = os.environ.copy()
            environment["YUBALANG_NATIVE"] = mode
            environment["YUBALANG_NATIVE_CACHE_DIR"] = self._cache.name
            environment["YUBALANG_NO_BYTECODE_CACHE"] = "1"
            environment.pop("YUBALANG_NATIVE_BUILD", None)
            environment.pop("YUBALANG_CC", None)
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
                f"native={mode} suite failed:\n{result.stdout}\n{result.stderr}",
            )
            match = re.search(
                re.escape(FULL_SUITE_MARKER) + r"(\d+) (\d+) (\d+) (\d+)",
                result.stdout,
            )
            self.assertIsNotNone(match, result.stdout[-2000:])
            summaries[mode] = tuple(int(group) for group in match.groups())
        self.assertEqual(summaries["off"], summaries["on"])
        self.assertEqual(summaries["off"][1:], (0, 0, summaries["off"][3]))


if __name__ == "__main__":
    unittest.main()
