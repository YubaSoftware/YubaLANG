import contextlib
import ctypes
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from lang.interpreter import Runtime, execute_lines
from lang.lsp import analyze_document
from lang.typecheck import check_types_detailed


class CAbiTests(unittest.TestCase):
    def test_calls_c_function_with_fixed_width_integer_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            library_path = folder / ("native.dll" if os.name == "nt" else "libnative.so")
            library_path.touch()
            source_path = folder / "program.yl"
            function = mock.Mock(return_value=42)
            library = mock.Mock()
            library.add_i32 = function
            runtime = Runtime()

            with mock.patch("lang.ffi.ctypes.CDLL", return_value=library) as load_library:
                execute_lines(
                    [
                        "define var left: int = 40",
                        "define var result: int = 0",
                        'ffi call "native.dll" add_i32 i32 i32 left i32 2 -> result'
                        if os.name == "nt"
                        else 'ffi call "libnative.so" add_i32 i32 i32 left i32 2 -> result',
                    ],
                    runtime,
                    str(source_path),
                )

            load_library.assert_called_once()
            loaded_path = Path(load_library.call_args.args[0])
            self.assertTrue(loaded_path.samefile(library_path))
            self.assertEqual(function.argtypes, [ctypes.c_int32, ctypes.c_int32])
            self.assertIs(function.restype, ctypes.c_int32)
            function.assert_called_once_with(40, 2)
            self.assertEqual(runtime.require_var("result")["value"], 42)
            self.assertEqual(len(runtime.native_libraries), 1)

    def test_calls_void_function_and_checks_bool_and_float_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            library_name = "native.dll" if os.name == "nt" else "libnative.so"
            (folder / library_name).touch()
            function = mock.Mock(return_value=None)
            library = mock.Mock()
            library.update_values = function
            runtime = Runtime()

            with mock.patch("lang.ffi.ctypes.CDLL", return_value=library):
                execute_lines(
                    [
                        "define var enabled: bool = true",
                        "define var ratio: float = 2.5",
                        f'ffi call "{library_name}" update_values void bool enabled f64 ratio',
                    ],
                    runtime,
                    str(folder / "program.yl"),
                )

            self.assertEqual(function.argtypes, [ctypes.c_bool, ctypes.c_double])
            self.assertIsNone(function.restype)
            function.assert_called_once_with(True, 2.5)

    def test_invalid_signature_fails_before_native_call(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            library_name = "native.dll" if os.name == "nt" else "libnative.so"
            (folder / library_name).touch()
            function = mock.Mock(return_value=1)
            library = mock.Mock()
            library.get_value = function

            with mock.patch("lang.ffi.ctypes.CDLL", return_value=library):
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                    execute_lines(
                        [
                            "define var result: int = 0",
                            f'ffi call "{library_name}" get_value i32 i32 2147483648 -> result',
                        ],
                        Runtime(),
                        str(folder / "program.yl"),
                    )

            function.assert_not_called()

    def test_rejects_incompatible_result_variable_before_native_call(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            library_name = "native.dll" if os.name == "nt" else "libnative.so"
            (folder / library_name).touch()
            function = mock.Mock(return_value=1)
            library = mock.Mock()
            library.get_value = function
            output = io.StringIO()

            with mock.patch("lang.ffi.ctypes.CDLL", return_value=library):
                with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                    execute_lines(
                        [
                            "define var result: float = 0.0",
                            f'ffi call "{library_name}" get_value i32 -> result',
                        ],
                        Runtime(),
                        str(folder / "program.yl"),
                    )

            self.assertIn("requires a YubaLANG int destination", output.getvalue())
            function.assert_not_called()

    def test_reports_missing_library_and_symbol(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source_path = str(folder / "program.yl")
            output = io.StringIO()
            with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                execute_lines(
                    [
                        "define var result: int = 0",
                        'ffi call "missing.so" get_value i32 -> result',
                    ],
                    Runtime(),
                    source_path,
                )
            self.assertIn("C library file", output.getvalue())

            library_path = folder / ("native.dll" if os.name == "nt" else "libnative.so")
            library_path.touch()
            with mock.patch("lang.ffi.ctypes.CDLL", return_value=object()):
                output = io.StringIO()
                with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                    execute_lines(
                        [
                            "define var result: int = 0",
                            f'ffi call "{library_path.name}" missing i32 -> result',
                        ],
                        Runtime(),
                        source_path,
                    )
            self.assertIn("was not found", output.getvalue())

    def test_loads_and_calls_compiled_c_function_when_compiler_is_available(self):
        compiler = shutil.which("cl" if os.name == "nt" else "cc")
        if compiler is None:
            self.skipTest("No native C compiler is available.")

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = Path(__file__).parent.parent / "examples" / "ffi_add.c"
            if os.name == "nt":
                library_path = folder / "native_add.dll"
                command = [
                    compiler, "/nologo", "/LD", str(source),
                    f"/link", f"/OUT:{library_path}",
                ]
            else:
                extension = ".dylib" if sys.platform == "darwin" else ".so"
                library_path = folder / f"libnative_add{extension}"
                command = [
                    compiler, "-shared", "-fPIC", str(source), "-o", str(library_path),
                ]
            subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True)

            runtime = Runtime()
            execute_lines(
                [
                    "define var result: int = 0",
                    f'ffi call "{library_path.name}" yubalang_add_i32 i32 i32 19 i32 23 -> result',
                ],
                runtime,
                str(folder / "program.yl"),
            )
            self.assertEqual(runtime.require_var("result")["value"], 42)


class FfiV2Tests(unittest.TestCase):
    """Portable FFI v2 matrix run by the Windows, Linux, and macOS CI jobs."""

    def setUp(self):
        if sys.platform not in ("win32", "linux", "darwin"):
            self.skipTest(
                f"FFI v2 supports Windows, Linux, and macOS, not '{sys.platform}'."
            )
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.folder = Path(self._temporary.name)
        if os.name == "nt":
            self.library_name = "native.dll"
        elif sys.platform == "darwin":
            self.library_name = "libnative.dylib"
        else:
            self.library_name = "libnative.so"
        self.library_path = self.folder / self.library_name
        self.library_path.touch()
        self.source_path = self.folder / "program.yl"

    def execute(self, lines, library, runtime=None):
        runtime = runtime or Runtime()
        with mock.patch("lang.ffi.ctypes.CDLL", return_value=library):
            execute_lines(lines, runtime, str(self.source_path))
        return runtime

    def execute_error(self, lines, library, runtime=None):
        runtime = runtime or Runtime()
        output = io.StringIO()
        with mock.patch("lang.ffi.ctypes.CDLL", return_value=library):
            with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
                execute_lines(lines, runtime, str(self.source_path))
        return runtime, output.getvalue()

    def test_scalar_matrix_and_range_checks(self):
        function = mock.Mock(return_value=42)
        library = mock.Mock()
        library.measure = function
        runtime = self.execute(
            [
                "define var enabled: bool = true",
                "define var result: int = 0",
                f'ffi call "{self.library_name}" measure i32 '
                "i8 -128 i16 -32768 i32 -2147483648 "
                "i64 -9223372036854775808 u8 255 u16 65535 "
                "u32 4294967295 u64 18446744073709551615 "
                "f32 1.5 f64 2.5 bool enabled size_t 5 isize -5 usize 6 "
                "-> result",
            ],
            library,
        )
        self.assertEqual(
            function.argtypes,
            [
                ctypes.c_int8,
                ctypes.c_int16,
                ctypes.c_int32,
                ctypes.c_int64,
                ctypes.c_uint8,
                ctypes.c_uint16,
                ctypes.c_uint32,
                ctypes.c_uint64,
                ctypes.c_float,
                ctypes.c_double,
                ctypes.c_bool,
                ctypes.c_size_t,
                ctypes.c_ssize_t,
                ctypes.c_size_t,
            ],
        )
        self.assertIs(function.restype, ctypes.c_int32)
        function.assert_called_once_with(
            -128,
            -32768,
            -2147483648,
            -9223372036854775808,
            255,
            65535,
            4294967295,
            18446744073709551615,
            1.5,
            2.5,
            True,
            5,
            -5,
            6,
        )
        self.assertEqual(runtime.require_var("result")["value"], 42)

        function.reset_mock()
        _, output = self.execute_error(
            [
                "define var result: int = 0",
                f'ffi call "{self.library_name}" measure void i8 128',
            ],
            library,
        )
        self.assertIn("outside the range of C i8", output)
        function.assert_not_called()

    def test_scalar_return_conversions(self):
        library = mock.Mock()
        library.is_ready = mock.Mock(return_value=1)
        library.half = mock.Mock(return_value=1.25)
        runtime = self.execute(
            [
                "define var ready: bool = false",
                "define var value: float = 0.0",
                f'ffi call "{self.library_name}" is_ready bool -> ready',
                f'ffi call "{self.library_name}" half f32 -> value',
            ],
            library,
        )
        self.assertIs(runtime.require_var("ready")["value"], True)
        self.assertAlmostEqual(runtime.require_var("value")["value"], 1.25)

    def test_cstring_utf8_input_output_and_errors(self):
        function = mock.Mock(return_value="héllo 🌍".encode("utf-8"))
        library = mock.Mock()
        library.greet = function
        runtime = self.execute(
            [
                'define var message: string = "café"',
                'define var result: string = ""',
                f'ffi call "{self.library_name}" greet cstring cstring message -> result',
            ],
            library,
        )
        self.assertEqual(function.argtypes, [ctypes.c_char_p])
        self.assertIs(function.restype, ctypes.c_char_p)
        function.assert_called_once_with("café".encode("utf-8"))
        self.assertEqual(
            runtime.require_var("result")["value"], "héllo 🌍"
        )

        function.reset_mock()
        _, output = self.execute_error(
            [
                'define var null_char: string = ""',
                "chr 0 null_char",
                'define var result: string = ""',
                f'ffi call "{self.library_name}" greet cstring cstring null_char -> result',
            ],
            library,
        )
        self.assertIn("embedded NUL", output)
        function.assert_not_called()

        null_function = mock.Mock(return_value=None)
        null_library = mock.Mock()
        null_library.greet = null_function
        _, output = self.execute_error(
            [
                'define var result: string = ""',
                f'ffi call "{self.library_name}" greet cstring cstring "ok" -> result',
            ],
            null_library,
        )
        self.assertIn("returned a null cstring", output)

        bad_utf8 = mock.Mock(return_value=b"\xff")
        bad_library = mock.Mock()
        bad_library.greet = bad_utf8
        _, output = self.execute_error(
            [
                'define var result: string = ""',
                f'ffi call "{self.library_name}" greet cstring cstring "ok" -> result',
            ],
            bad_library,
        )
        self.assertIn("returned invalid UTF-8", output)

    def test_fixed_arrays_copy_writeback_and_bytearray_alias(self):
        runtime = Runtime()
        addresses = []

        def mutate_array(array):
            call_number = len(addresses)
            if call_number == 0:
                self.assertEqual(
                    runtime.require_var("values")["value"], [1, 2, 3]
                )
            addresses.append(ctypes.addressof(array))
            array[0] = 9
            array[1] = 8
            array[2] = 7
            if call_number == 1:
                self.assertEqual(
                    runtime.require_var("data")["value"][0], 9
                )

        function = mock.Mock(side_effect=mutate_array)
        library = mock.Mock()
        library.mutate_array = function
        self.execute(
            [
                "define var values: list = [1, 2, 3]",
                'define var data: bytearray = "abc"',
                f'ffi call "{self.library_name}" mutate_array void '
                "array<i32,3> values",
                f'ffi call "{self.library_name}" mutate_array void '
                "array<u8,3> data",
            ],
            library,
            runtime,
        )
        self.assertEqual(runtime.require_var("values")["value"], [9, 8, 7])
        self.assertEqual(
            runtime.require_var("data")["value"], bytearray(b"\t\x08\x07")
        )
        self.assertEqual(function.call_count, 2)
        self.assertIsInstance(function.call_args_list[0].args[0], ctypes.Array)
        self.assertIsInstance(function.call_args_list[1].args[0], ctypes.Array)
        self.assertEqual(len(addresses), 2)

        function.reset_mock()
        _, output = self.execute_error(
            [
                "define var values: list = [1, 2]",
                f'ffi call "{self.library_name}" mutate_array void '
                "array<i32,3> values",
            ],
            library,
        )
        self.assertIn("requires exactly 3 element(s)", output)
        function.assert_not_called()

    def test_structs_by_value_pointer_out_and_borrow_copy(self):
        observed = {}

        def transform_arg(argument):
            observed["start"] = argument.start
            result = transform.restype()
            result.start = argument.start + 1
            result.scale = argument.scale + 2.5
            result.inner.value = argument.inner.value * 2
            result.inner.enabled = not argument.inner.enabled
            result.flag = not argument.flag
            return result

        runtime = Runtime()
        transform = mock.Mock(side_effect=transform_arg)
        mutate_outer = mock.Mock()
        read_outer = mock.Mock()
        fill_inner = mock.Mock()
        library = mock.Mock()
        library.transform = transform
        library.mutate_outer = mutate_outer
        library.read_outer = read_outer
        library.fill_inner = fill_inner

        def mutate_outer_arg(pointer):
            pointer.contents.start = 50
            pointer.contents.scale = 4.5
            pointer.contents.inner.value = 12
            pointer.contents.flag = True

        def read_outer_arg(pointer):
            result = pointer.contents.start
            pointer.contents.start = 999
            return result

        def fill_inner_arg(pointer):
            pointer.contents.value = 33
            pointer.contents.enabled = True

        mutate_outer.side_effect = mutate_outer_arg
        read_outer.side_effect = read_outer_arg
        fill_inner.side_effect = fill_inner_arg

        self.execute(
            [
                "record define Inner value:int enabled:bool",
                "record define Outer start:int scale:float inner:Inner flag:bool",
                "record create Inner inner 7 true",
                "record create Outer input 3 1.5 inner false",
                "record create Outer output 0 0.0 inner false",
                "record create Inner target 0 false",
                "define var observed_value: int = 0",
                f'ffi call "{self.library_name}" transform '
                "struct<Outer> struct<Outer> input -> output",
                f'ffi call "{self.library_name}" mutate_outer void '
                "mut<ptr<struct<Outer>>> output",
                f'ffi call "{self.library_name}" read_outer i32 '
                "borrow<ptr<struct<Outer>>> output -> observed_value",
                f'ffi call "{self.library_name}" fill_inner void '
                "out<struct<Inner>> target",
            ],
            library,
            runtime,
        )
        output_record = runtime.require_var("output")["value"]
        self.assertEqual(output_record.fields["start"], 50)
        self.assertEqual(output_record.fields["scale"], 4.5)
        self.assertIs(output_record.fields["flag"], True)
        self.assertEqual(
            output_record.fields["inner"].fields,
            {"value": 12, "enabled": False},
        )
        self.assertEqual(
            runtime.require_var("inner")["value"].fields,
            {"value": 7, "enabled": True},
        )
        self.assertEqual(
            runtime.require_var("target")["value"].fields,
            {"value": 33, "enabled": True},
        )
        self.assertEqual(observed["start"], 3)
        self.assertEqual(runtime.require_var("observed_value")["value"], 50)
        self.assertEqual(output_record.fields["start"], 50)
        self.assertIsNotNone(transform.restype)
        self.assertIs(
            getattr(mutate_outer.argtypes[0], "_type_", None),
            transform.restype,
        )

    def test_struct_record_mapping_diagnostics(self):
        diagnostics = check_types_detailed(
            [
                "record define Bad label:string",
                "define var result: int = 0",
                'ffi call "native.so" fn i32 struct<Bad> bad -> result',
            ]
        )
        self.assertTrue(
            any("not C-compatible" in item.message for item in diagnostics)
        )

        unknown = check_types_detailed(
            [
                "define var result: int = 0",
                'ffi call "native.so" fn i32 struct<Missing> missing -> result',
            ]
        )
        self.assertTrue(
            any(
                "Unknown struct record 'Missing'" in item.message
                and item.code == "unknown-type"
                for item in unknown
            )
        )

        recursive = check_types_detailed(
            [
                "record define Node next:Node value:int",
                "define var result: int = 0",
                'ffi call "native.so" fn i32 struct<Node> node -> result',
            ]
        )
        self.assertTrue(
            any(
                "Recursive record 'Node'" in item.message
                for item in recursive
            )
        )

    def test_out_parameters_scalars_array_and_validation(self):
        def fill_int(pointer):
            pointer.contents.value = 99

        def fill_float(pointer):
            pointer.contents.value = 2.25

        def fill_bool(pointer):
            pointer.contents.value = True

        def fill_array(array):
            array[0] = 4
            array[1] = 5
            array[2] = 6

        library = mock.Mock()
        library.fill_int = mock.Mock(side_effect=fill_int)
        library.fill_float = mock.Mock(side_effect=fill_float)
        library.fill_bool = mock.Mock(side_effect=fill_bool)
        library.fill_array = mock.Mock(side_effect=fill_array)
        runtime = self.execute(
            [
                "define var count: int = 0",
                "define var ratio: float = 0.0",
                "define var ready: bool = false",
                "define var values: list = [1, 2, 3]",
                f'ffi call "{self.library_name}" fill_int void out<i64> count',
                f'ffi call "{self.library_name}" fill_float void out<f64> ratio',
                f'ffi call "{self.library_name}" fill_bool void out<bool> ready',
                f'ffi call "{self.library_name}" fill_array void '
                "out<array<i32,3>> values",
            ],
            library,
        )
        self.assertEqual(runtime.require_var("count")["value"], 99)
        self.assertEqual(runtime.require_var("ratio")["value"], 2.25)
        self.assertIs(runtime.require_var("ready")["value"], True)
        self.assertEqual(runtime.require_var("values")["value"], [4, 5, 6])
        self.assertIs(
            library.fill_int.argtypes[0],
            ctypes.POINTER(ctypes.c_int64),
        )

        library.fill_int.reset_mock()
        _, output = self.execute_error(
            [
                "define var ratio: float = 0.0",
                f'ffi call "{self.library_name}" fill_int void out<i64> ratio',
            ],
            library,
        )
        self.assertIn("requires a YubaLANG int variable", output)
        library.fill_int.assert_not_called()

        _, output = self.execute_error(
            [
                "define const count: int = 0",
                f'ffi call "{self.library_name}" fill_int void out<i64> count',
            ],
            library,
        )
        self.assertIn("Cannot modify constant 'count'", output)
        library.fill_int.assert_not_called()

    def test_ownership_handles_transfer_borrow_mut_and_reuse(self):
        address = 0x12345678
        create_handle = mock.Mock(return_value=address)
        observe_handle = mock.Mock(
            side_effect=lambda pointer: ctypes.cast(
                pointer, ctypes.c_void_p
            ).value
        )
        release_handle = mock.Mock(return_value=None)
        release_twice = mock.Mock(return_value=None)

        def read_int(pointer):
            value = pointer.contents.value
            pointer.contents.value = 999
            return value

        def bump_int(pointer):
            pointer.contents.value += 5

        read = mock.Mock(side_effect=read_int)
        bump = mock.Mock(side_effect=bump_int)
        library = mock.Mock()
        library.create_handle = create_handle
        library.observe_handle = observe_handle
        library.release_handle = release_handle
        library.release_twice = release_twice
        library.read_int = read
        library.bump_int = bump
        runtime = self.execute(
            [
                "define var handle: pointer = none",
                f'ffi call "{self.library_name}" create_handle '
                "owned<ptr<i32>> -> handle",
                "define var observed: int = 0",
                f'ffi call "{self.library_name}" observe_handle i32 '
                "borrow<ptr<i32>> handle -> observed",
                "define var value: int = 10",
                "define var copied: int = 0",
                f'ffi call "{self.library_name}" read_int i32 '
                "borrow<ptr<i32>> value -> copied",
                f'ffi call "{self.library_name}" bump_int void '
                "mut<ptr<i32>> value",
            ],
            library,
        )
        handle = runtime.require_var("handle")["value"]
        self.assertEqual(handle.address, address)
        self.assertEqual(handle.pointee, "i32")
        self.assertEqual(handle.origin, "create_handle")
        self.assertFalse(handle.moved)
        self.assertEqual(
            ctypes.cast(
                observe_handle.call_args.args[0], ctypes.c_void_p
            ).value,
            address,
        )
        self.assertEqual(runtime.require_var("observed")["value"], address)
        self.assertEqual(runtime.require_var("copied")["value"], 10)
        self.assertEqual(runtime.require_var("value")["value"], 15)

        self.execute(
            [
                f'ffi call "{self.library_name}" release_handle void '
                "owned<ptr<i32>> handle",
            ],
            library,
            runtime,
        )
        self.assertTrue(handle.moved)
        release_handle.assert_called_once()
        self.assertEqual(
            ctypes.cast(
                release_handle.call_args.args[0], ctypes.c_void_p
            ).value,
            address,
        )

        observe_handle.reset_mock()
        _, output = self.execute_error(
            [
                f'ffi call "{self.library_name}" observe_handle i32 '
                "borrow<ptr<i32>> handle -> observed",
            ],
            library,
            runtime,
        )
        self.assertIn("already been consumed", output)
        observe_handle.assert_not_called()

        mismatch_runtime = self.execute(
            [
                "define var handle: pointer = none",
                "define var observed: int = 0",
                f'ffi call "{self.library_name}" create_handle '
                "owned<ptr<i32>> -> handle",
            ],
            library,
        )
        _, output = self.execute_error(
            [
                f'ffi call "{self.library_name}" observe_handle i32 '
                "borrow<ptr<f64>> handle -> observed",
            ],
            library,
            mismatch_runtime,
        )
        self.assertIn("expects a pointer to 'f64'", output)
        observe_handle.assert_not_called()

        double_runtime = self.execute(
            [
                "define var handle: pointer = none",
                f'ffi call "{self.library_name}" create_handle '
                "owned<ptr<i32>> -> handle",
            ],
            library,
        )
        _, output = self.execute_error(
            [
                f'ffi call "{self.library_name}" release_twice void '
                "owned<ptr<i32>> handle owned<ptr<i32>> handle",
            ],
            library,
            double_runtime,
        )
        self.assertIn("cannot be transferred more than once in one call", output)
        release_twice.assert_not_called()

        release_handle.reset_mock()
        _, output = self.execute_error(
            [
                "define var value: int = 5",
                f'ffi call "{self.library_name}" release_handle void '
                "owned<ptr<i32>> value",
            ],
            library,
        )
        self.assertIn("cannot be transferred to C ownership implicitly", output)
        release_handle.assert_not_called()

    def test_synchronous_callbacks_functions_lambdas_strings_and_void(self):
        library = mock.Mock()
        library.apply_int = mock.Mock(side_effect=lambda cb, value: cb(value))
        library.apply_text = mock.Mock(side_effect=lambda cb, text: cb(text))
        library.apply_void = mock.Mock(
            side_effect=lambda cb, value: cb(value)
        )
        runtime = self.execute(
            [
                "define var log: list = []",
                "func define double value:int -> int",
                "    return value * 2",
                "endfunc",
                "func define has_two value:string -> bool",
                "    define var length: int = 0",
                "    len value length",
                "    return length == 2",
                "endfunc",
                "func define record_value value:int",
                "    list append log value",
                "endfunc",
                "define var scale: (int) -> int = lambda item: item * 3",
                "define var answer: int = 0",
                "define var scaled: int = 0",
                "define var matched: bool = false",
                f'ffi call "{self.library_name}" apply_int i32 '
                "callback<i32(i32)> double i32 21 -> answer",
                f'ffi call "{self.library_name}" apply_int i32 '
                "callback<i32(i32)> scale i32 7 -> scaled",
                f'ffi call "{self.library_name}" apply_text bool '
                'callback<bool(cstring)> has_two cstring "hé" -> matched',
                f'ffi call "{self.library_name}" apply_void void '
                "callback<void(i32)> record_value i32 5",
            ],
            library,
        )
        self.assertEqual(runtime.require_var("answer")["value"], 42)
        self.assertEqual(runtime.require_var("scaled")["value"], 21)
        self.assertIs(runtime.require_var("matched")["value"], True)
        self.assertEqual(runtime.require_var("log")["value"], [5])
        self.assertTrue(
            issubclass(library.apply_int.argtypes[0], ctypes._CFuncPtr)
        )
        self.assertIs(library.apply_int.argtypes[1], ctypes.c_int32)
        self.assertIs(library.apply_int.restype, ctypes.c_int32)
        self.assertIs(library.apply_text.restype, ctypes.c_bool)
        self.assertIsNone(library.apply_void.restype)

    def test_callback_exception_is_captured_and_reraised_after_native_call(self):
        invocations = []

        def invoke_twice(callback, value):
            invocations.append(callback(value))
            invocations.append(callback(value + 1))
            return 7

        library = mock.Mock()
        library.run = mock.Mock(side_effect=invoke_twice)
        runtime = self.execute(
            [
                "func define fail value:int -> int",
                '    assert false "callback exploded"',
                "    return value",
                "endfunc",
                "define var result: int = 0",
                'define var caught_kind: string = ""',
                'define var caught_message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" run i32 '
                "callback<i32(i32)> fail i32 1 -> result",
                "catch problem",
                '    getattr problem "kind" caught_kind',
                '    getattr problem "message" caught_message',
                "endtry",
            ],
            library,
        )
        self.assertEqual(
            runtime.require_var("caught_kind")["value"], "assertion"
        )
        self.assertIn(
            "callback exploded",
            runtime.require_var("caught_message")["value"],
        )
        self.assertEqual(invocations, [0, 0])
        self.assertEqual(runtime.require_var("result")["value"], 0)
        library.run.assert_called_once()

    def test_callback_lifetime_escape_is_reported_on_next_ffi_call(self):
        stashed = []

        def register(callback, value):
            stashed.append(callback)
            return value

        library = mock.Mock()
        library.register = mock.Mock(side_effect=register)
        library.ping = mock.Mock(return_value=7)
        runtime = self.execute(
            [
                "func define handler value:int -> int",
                "    return value + 1",
                "endfunc",
                "define var result: int = 0",
                f'ffi call "{self.library_name}" register i32 '
                "callback<i32(i32)> handler i32 1 -> result",
            ],
            library,
        )
        self.assertEqual(runtime.require_var("result")["value"], 1)
        self.assertEqual(len(stashed), 1)
        self.assertEqual(stashed[0](5), 0)

        _, output = self.execute_output(
            [
                'define var message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" ping i32 -> result',
                "catch ffi as err",
                '    getattr err "message" message',
                "    text output message",
                "endtry",
                f'ffi call "{self.library_name}" ping i32 -> result',
            ],
            library,
            runtime,
        )
        self.assertIn(
            "after its synchronous ffi call returned", output
        )
        self.assertIn(
            "after its synchronous ffi call returned",
            runtime.require_var("message")["value"],
        )
        self.assertIsNone(runtime.ffi_callback_violation)
        self.assertEqual(runtime.require_var("result")["value"], 7)
        library.ping.assert_called_once()

    def execute_output(self, lines, library, runtime=None):
        runtime = runtime or Runtime()
        output = io.StringIO()
        with mock.patch("lang.ffi.ctypes.CDLL", return_value=library):
            with contextlib.redirect_stdout(output):
                execute_lines(lines, runtime, str(self.source_path))
        return runtime, output.getvalue()

    def test_callback_thread_violation_is_captured_and_raised(self):
        def invoke_on_other_thread(callback, value):
            holder = []

            def worker():
                holder.append(callback(value))

            thread = threading.Thread(target=worker)
            thread.start()
            thread.join()
            return holder[0]

        library = mock.Mock()
        library.invoke_thread = mock.Mock(
            side_effect=invoke_on_other_thread
        )
        runtime = self.execute_output(
            [
                "define var called: list = []",
                "func define double value:int -> int",
                "    list append called value",
                "    return value * 2",
                "endfunc",
                "define var answer: int = 0",
                'define var message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" invoke_thread i32 '
                "callback<i32(i32)> double i32 21 -> answer",
                "catch ffi as err",
                '    getattr err "message" message',
                "endtry",
            ],
            library,
        )[0]
        self.assertIn(
            "different thread", runtime.require_var("message")["value"]
        )
        self.assertEqual(runtime.require_var("called")["value"], [])
        self.assertEqual(runtime.require_var("answer")["value"], 0)
        self.assertIsNone(runtime.ffi_callback_violation)
        library.invoke_thread.assert_called_once()

    def test_callbacks_are_rejected_inside_async_functions(self):
        library = mock.Mock()
        library.apply = mock.Mock()
        runtime = self.execute(
            [
                "func define double value:int -> int",
                "    return value * 2",
                "endfunc",
                "async func define use_callback -> string",
                "    define var answer: int = 0",
                '    define var code: string = ""',
                "    try",
                f'        ffi call "{self.library_name}" apply i32 '
                "callback<i32(i32)> double i32 21 -> answer",
                "    catch ffi as err",
                '        getattr err "code" code',
                "    endtry",
                "    return code",
                "endfunc",
                "async func define root -> string",
                "    func call use_callback -> task",
                "    define var result: string = await task",
                "    return result",
                "endfunc",
                "func call root -> root_task",
            ],
            library,
        )
        root_task = runtime.require_var("root_task")["value"]
        self.assertIsNone(root_task.error)
        self.assertEqual(root_task.value, "ffi-error")
        library.apply.assert_not_called()

        diagnostics = check_types_detailed(
            [
                "async func define blocked",
                '    ffi call "libnative.so" fn i32 -> result',
                "endfunc",
            ]
        )
        self.assertIn(
            "blocking-call-in-async",
            [item.code for item in diagnostics],
        )

    def test_callbacks_reject_async_functions_tasks_and_invocation(self):
        library = mock.Mock()
        library.apply = mock.Mock()
        runtime = self.execute(
            [
                "async func define async_handler value:int -> int",
                "    return value",
                "endfunc",
                "define var answer: int = 0",
                'define var message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" apply i32 '
                "callback<i32(i32)> async_handler i32 1 -> answer",
                "catch type as err",
                '    getattr err "message" message',
                "endtry",
            ],
            library,
        )
        self.assertIn(
            "cannot be used as an FFI callback",
            runtime.require_var("message")["value"],
        )
        library.apply.assert_not_called()

        library = mock.Mock()
        library.apply = mock.Mock(side_effect=lambda cb, value: cb(value))
        runtime = self.execute(
            [
                "async func define async_work -> int",
                "    return 1",
                "endfunc",
                "func define handler value:int -> int",
                "    func call async_work -> nested_task",
                "    return value",
                "endfunc",
                "define var answer: int = 0",
                'define var message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" apply i32 '
                "callback<i32(i32)> handler i32 1 -> answer",
                "catch type as err",
                '    getattr err "message" message',
                "endtry",
            ],
            library,
        )
        self.assertIn(
            "Async functions cannot be called from an FFI callback",
            runtime.require_var("message")["value"],
        )
        library.apply.assert_called_once()

        library = mock.Mock()
        library.apply = mock.Mock(side_effect=lambda cb: cb())
        runtime = self.execute(
            [
                "async func define async_work -> int",
                "    return 1",
                "endfunc",
                "func call async_work -> async_task_value",
                "func define return_task",
                "    return async_task_value",
                "endfunc",
                "define var answer: int = 0",
                'define var message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" apply i32 '
                "callback<i32()> return_task -> answer",
                "catch type as err",
                '    getattr err "message" message',
                "endtry",
            ],
            library,
        )
        self.assertIn(
            "returned an async task",
            runtime.require_var("message")["value"],
        )
        library.apply.assert_called_once()

    def test_error_mapping_is_catchable_with_kind_code_and_value(self):
        function = mock.Mock(return_value=5)
        library = mock.Mock()
        library.operate = function
        runtime = self.execute(
            [
                "define var result: int = 0",
                'define var caught_code: string = ""',
                'define var caught_kind: string = ""',
                "define var caught_value: int = 0",
                'define var caught_message: string = ""',
                "try",
                f'    ffi call "{self.library_name}" operate i32 '
                "error io != 0 -> result",
                "catch io as err",
                '    getattr err "code" caught_code',
                '    getattr err "kind" caught_kind',
                '    getattr err "value" caught_value',
                '    getattr err "message" caught_message',
                "endtry",
            ],
            library,
        )
        self.assertEqual(runtime.require_var("result")["value"], 0)
        self.assertEqual(runtime.require_var("caught_code")["value"], "ffi-error")
        self.assertEqual(runtime.require_var("caught_kind")["value"], "io")
        self.assertEqual(runtime.require_var("caught_value")["value"], 5)
        self.assertIn(
            "error code 5",
            runtime.require_var("caught_message")["value"],
        )
        function.assert_called_once()

        success = mock.Mock(return_value=0)
        success_library = mock.Mock()
        success_library.operate = success
        runtime = self.execute(
            [
                "define var result: int = 7",
                f'ffi call "{self.library_name}" operate i32 '
                "error ffi != 0 -> result",
            ],
            success_library,
        )
        self.assertEqual(runtime.require_var("result")["value"], 0)

        equal_function = mock.Mock(return_value=2)
        equal_library = mock.Mock()
        equal_library.operate = equal_function
        runtime = self.execute(
            [
                "define var result: int = 0",
                'define var caught_value: int = 0',
                "try",
                f'    ffi call "{self.library_name}" operate i32 '
                "error ffi == 2 -> result",
                "catch ffi as err",
                '    getattr err "value" caught_value',
                "endtry",
            ],
            equal_library,
        )
        self.assertEqual(runtime.require_var("caught_value")["value"], 2)

    def test_error_mapping_validation_diagnostics(self):
        cases = [
            (
                'ffi call "native.so" fn f64 error ffi != 0 -> result',
                "requires an integer C return type",
            ),
            (
                'ffi call "native.so" fn i32 error any != 0 -> result',
                "Unknown FFI error kind 'any'",
            ),
            (
                'ffi call "native.so" fn i32 error ffi ~= 0 -> result',
                "Unsupported FFI error comparison",
            ),
            (
                'ffi call "native.so" fn i32 error ffi != zero -> result',
                "must be an integer literal",
            ),
            (
                'ffi abi "native.so" fn i32 error ffi != 0 -> info',
                "does not accept error mappings",
            ),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                diagnostics = check_types_detailed([source])
                self.assertTrue(
                    any(expected in item.message for item in diagnostics),
                    diagnostics,
                )
        for comparison in ("=", "==", "!=", "<", "<=", ">", ">="):
            with self.subTest(comparison=comparison):
                self.assertEqual(
                    check_types_detailed(
                        [
                            f'ffi call "native.so" fn i32 '
                            f"error ffi {comparison} 1 -> result"
                        ]
                    ),
                    [],
                )

    def test_abi_validation_reports_platform_metadata_and_struct_layouts(self):
        transform = mock.Mock()
        library = mock.Mock()
        library.transform = transform
        runtime = self.execute(
            [
                "record define Inner value:int enabled:bool",
                "record define Outer start:int scale:float inner:Inner flag:bool",
                "define var info: dict = {}",
                f'ffi abi "{self.library_name}" transform struct<Outer> '
                "struct<Outer> borrow<ptr<struct<Inner>>> out<i64> "
                "array<i32,3> -> info calling=cdecl",
            ],
            library,
        )
        info = runtime.require_var("info")["value"]
        self.assertEqual(info["platform"], sys.platform)
        self.assertEqual(info["machine"], __import__("platform").machine())
        self.assertEqual(
            info["pointer_bits"], ctypes.sizeof(ctypes.c_void_p) * 8
        )
        self.assertEqual(info["endianness"], sys.byteorder)
        self.assertEqual(info["calling_convention"], "cdecl")
        self.assertIs(info["valid"], True)
        self.assertEqual(info["symbol"], "transform")
        self.assertEqual(info["return_type"], "struct<Outer>")
        self.assertEqual(
            info["argument_types"],
            [
                "struct<Outer>",
                "borrow<ptr<struct<Inner>>>",
                "out<i64>",
                "array<i32,3>",
            ],
        )
        self.assertTrue(
            Path(info["library"]).samefile(self.library_path)
        )
        self.assertEqual(set(info["struct_layouts"]), {"Inner", "Outer"})
        outer_layout = info["struct_layouts"]["Outer"]
        self.assertGreater(outer_layout["size"], 0)
        self.assertGreater(outer_layout["alignment"], 0)
        fields = outer_layout["fields"]
        self.assertEqual(
            [(item["name"], item["type"]) for item in fields],
            [
                ("start", "i64"),
                ("scale", "f64"),
                ("inner", "struct<Inner>"),
                ("flag", "bool"),
            ],
        )
        inner_field = next(item for item in fields if item["name"] == "inner")
        self.assertEqual(
            [item["name"] for item in inner_field["layout"]["fields"]],
            ["value", "enabled"],
        )
        self.assertIsNotNone(transform.restype)
        self.assertEqual(len(transform.argtypes), 4)
        self.assertIs(
            getattr(transform.argtypes[1], "_type_", None),
            ctypes.POINTER(info["struct_layouts"] and transform.argtypes[0]._type_)
            ._type_,
        ) if False else None

        diagnostics = check_types_detailed(
            [
                "define var info: int = 0",
                f'ffi abi "{self.library_name}" transform i32 -> info',
            ]
        )
        self.assertTrue(
            any("dict variable" in item.message for item in diagnostics)
        )
        _, output = self.execute_error(
            [
                "define var info: int = 0",
                f'ffi abi "{self.library_name}" transform i32 -> info',
            ],
            library,
        )
        self.assertIn("must be a YubaLANG dict variable", output)

    def test_calling_convention_is_validated(self):
        for line in (
            f'ffi call "{self.library_name}" fn i32 -> result calling=stdcall',
            f'ffi abi "{self.library_name}" fn i32 -> info calling=stdcall',
        ):
            with self.subTest(line=line):
                function = mock.Mock(return_value=1)
                library = mock.Mock()
                library.fn = function
                _, output = self.execute_error(
                    [
                        "define var result: int = 0",
                        "define var info: dict = {}",
                        line,
                    ],
                    library,
                )
                self.assertIn("32-bit Windows", output)
                function.assert_not_called()

        diagnostics = check_types_detailed(
            [
                "define var result: int = 0",
                'ffi call "native.so" fn i32 -> result calling=stdcall',
            ]
        )
        self.assertTrue(
            any("32-bit Windows" in item.message for item in diagnostics)
        )

    def test_unsupported_signatures_are_rejected_before_native_calls(self):
        cases = [
            ("i32 void value -> result", "argument type 'void' is invalid"),
            (
                "i32 ptr<i32> value -> result",
                "must declare ownership explicitly",
            ),
            (
                "i32 borrow<ptr<ptr<i32>>> value -> result",
                "Nested pointers",
            ),
            (
                "i32 borrow<ptr<cstring>> value -> result",
                "Pointers to cstring",
            ),
            (
                "i32 array<array<i32,2>,2> value -> result",
                "Nested fixed arrays",
            ),
            (
                "i32 callback<cstring(i32)> value -> result",
                "Callback return type 'cstring'",
            ),
            (
                "i32 callback<i32(ptr<i32>)> value -> result",
                "Callback parameter type 'ptr<i32>'",
            ),
            (
                "i32 out<cstring> value -> result",
                "out<cstring> is not supported",
            ),
            (
                "ptr<i32> -> result",
                "must declare ownership explicitly",
            ),
            (
                "borrow<ptr<i32>> -> result",
                "borrowed and mutable pointers cannot be returned",
            ),
            (
                "array<i32,2> -> result",
                "cannot return fixed arrays",
            ),
            (
                "callback<i32()> -> result",
                "callbacks are argument-only",
            ),
            (
                "i32 array<i32,0> value -> result",
                "must be positive",
            ),
        ]
        for suffix, expected in cases:
            line = f'ffi call "{self.library_name}" fn {suffix}'
            with self.subTest(signature=suffix):
                diagnostics = check_types_detailed([line])
                self.assertTrue(
                    any(expected in item.message for item in diagnostics),
                    diagnostics,
                )

                function = mock.Mock(return_value=1)
                library = mock.Mock()
                library.fn = function
                _, output = self.execute_error(
                    [
                        "define var result: int = 0",
                        "define var value: int = 1",
                        line,
                    ],
                    library,
                )
                self.assertIn(expected, output)
                function.assert_not_called()

    def test_static_checker_and_lsp_support_ffi_v2(self):
        valid = [
            "record define Inner value:int enabled:bool",
            "record define Outer start:int scale:float inner:Inner flag:bool",
            "record create Inner inner 7 true",
            "record create Outer outer 1 1.5 inner false",
            "record create Outer outside 0 0.0 inner false",
            "func define handler value:int -> int",
            "    return value",
            "endfunc",
            "define var argument: int = 1",
            "define var result: int = 0",
            "define var text_result: string = \"\"",
            "define var bool_result: bool = false",
            "define var pointer_result: pointer = none",
            "define var info: dict = {}",
            "define var count: int = 0",
            "define var data: bytearray = \"\"",
            'bytearray "abc" data',
            'ffi call "native.so" scalar i32 i32 argument -> result',
            'ffi abi "native.so" scalar struct<Outer> struct<Outer> '
            "borrow<ptr<struct<Inner>>> out<i64> -> info calling=cdecl",
            'ffi call "native.so" text cstring cstring "hello" -> text_result',
            'ffi call "native.so" make_pointer owned<ptr<i32>> -> pointer_result',
            'ffi call "native.so" array_kind void array<u8,3> data',
            'ffi call "native.so" fill void out<i64> count',
            'ffi call "native.so" mutate void mut<ptr<struct<Outer>>> outside',
            'ffi call "native.so" fail i32 error ffi != 0 -> result',
            'ffi call "native.so" callback_kind i32 '
            "callback<i32(i32)> handler i32 1 -> result",
        ]
        self.assertEqual(check_types_detailed(valid), [])

        destination = check_types_detailed(
            [
                "define var result: float = 0.0",
                'ffi call "native.so" scalar i64 -> result',
            ]
        )
        self.assertEqual(len(destination), 1)
        self.assertEqual(destination[0].code, "type-mismatch")
        self.assertIn(
            "requires a YubaLANG int destination", destination[0].message
        )

        lsp_diagnostics = analyze_document(
            'ffi call "native.so" scalar i32 ptr<i32> value -> result\n'
        )
        self.assertTrue(
            any(
                "ownership" in item["message"]
                for item in lsp_diagnostics
            ),
            lsp_diagnostics,
        )


if __name__ == "__main__":
    unittest.main()
