import errno
import os
import time
import unittest
from unittest import mock

from lang.error_values import StdLibError
from lang.interpreter import Runtime, execute_lines
from lang.runtime import FfiPointer
from lang.std_c import c_functions


class StdCWrapperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.functions = c_functions()

    def test_required_wrappers_are_available(self):
        required = {
            "strlen",
            "strcmp",
            "strcpy",
            "memcpy",
            "memset",
            "atoi",
            "strtol",
            "sqrt",
            "pow",
            "sin",
            "cos",
            "malloc",
            "calloc",
            "realloc",
            "free",
            "time",
            "clock",
            "getenv",
        }
        self.assertTrue(required <= set(self.functions))

    def test_string_and_memory_wrappers_are_typed_and_bounded(self):
        functions = self.functions
        self.assertEqual(functions["strlen"]("Yuba"), 4)
        self.assertEqual(functions["strlen"]("é"), 2)
        self.assertEqual(functions["strcmp"]("alpha", "alpha"), 0)
        self.assertEqual(functions["strcmp"]("alpha", "beta"), -1)
        self.assertEqual(functions["strcmp"]("beta", "alpha"), 1)
        self.assertEqual(functions["strcpy"]("copy me"), "copy me")
        self.assertEqual(functions["memcpy"]("abcdef", 0), b"")
        self.assertEqual(functions["memcpy"](b"abcdef", 3), b"abc")
        self.assertEqual(functions["memcpy"](bytearray(b"abcdef"), 4), b"abcd")
        self.assertEqual(functions["memset"](65, 4), b"AAAA")
        self.assertEqual(functions["memset"](0, 0), b"")

        with self.assertRaisesRegex(TypeError, "string"):
            functions["strlen"](12)
        with self.assertRaisesRegex(ValueError, "NUL"):
            functions["strlen"]("bad\x00text")
        with self.assertRaisesRegex(ValueError, "not be negative"):
            functions["memcpy"]("abc", -1)
        with self.assertRaisesRegex(ValueError, "at most 3"):
            functions["memcpy"]("abc", 4)
        with self.assertRaisesRegex(ValueError, "between 0 and 255"):
            functions["memset"](256, 1)
        with self.assertRaisesRegex(TypeError, "integer"):
            functions["memset"](True, 1)

    def test_conversion_wrappers_validate_and_map_errors(self):
        functions = self.functions
        self.assertEqual(functions["atoi"]("  -42trailing"), -42)
        self.assertEqual(functions["atoi"]("no digits"), 0)
        with self.assertRaises(StdLibError) as caught:
            functions["atoi"]("2147483648")
        self.assertEqual(caught.exception.kind, "overflow")
        self.assertEqual(caught.exception.code, "ffi-error")
        self.assertEqual(caught.exception.value, 2147483648)

        self.assertEqual(functions["strtol"]("  -42x"), -42)
        self.assertEqual(functions["strtol"]("ff", 16), 255)
        self.assertEqual(functions["strtol"]("0x10", 0), 16)
        self.assertEqual(functions["strtol"]("010", 0), 8)
        with self.assertRaises(StdLibError) as no_digits:
            functions["strtol"]("not a number")
        self.assertEqual(no_digits.exception.kind, "value")
        with self.assertRaises(StdLibError) as overflow:
            functions["strtol"]("9" * 100)
        self.assertEqual(overflow.exception.kind, "overflow")
        with self.assertRaisesRegex(ValueError, "Base must be"):
            functions["strtol"]("10", 1)
        with self.assertRaisesRegex(TypeError, "Base must be an integer"):
            functions["strtol"]("10", True)
        with mock.patch(
            "lang.std_c.ctypes.get_errno", return_value=errno.EINVAL
        ):
            with self.assertRaises(StdLibError) as no_digits_einval:
                functions["strtol"]("not a number")
        self.assertEqual(no_digits_einval.exception.kind, "value")

    def test_math_wrappers_check_domains_and_overflow(self):
        functions = self.functions
        self.assertEqual(functions["sqrt"](81), 9.0)
        self.assertEqual(functions["pow"](2, 10), 1024.0)
        self.assertAlmostEqual(functions["sin"](0.0), 0.0)
        self.assertAlmostEqual(functions["cos"](0.0), 1.0)

        with self.assertRaises(StdLibError) as domain:
            functions["sqrt"](-1.0)
        self.assertEqual(domain.exception.kind, "value")
        with self.assertRaises(StdLibError) as zero_power:
            functions["pow"](0.0, -1.0)
        self.assertEqual(zero_power.exception.kind, "value")
        with self.assertRaises(StdLibError) as overflow:
            functions["pow"](10.0, 1000.0)
        self.assertEqual(overflow.exception.kind, "overflow")
        with self.assertRaisesRegex(ValueError, "finite"):
            functions["sqrt"](float("inf"))
        with self.assertRaisesRegex(TypeError, "number"):
            functions["sqrt"](True)

    def test_allocation_wrappers_track_handle_ownership(self):
        functions = self.functions
        first = functions["malloc"](16)
        second = functions["calloc"](4, 8)
        self.assertIsInstance(first, FfiPointer)
        self.assertIsInstance(second, FfiPointer)
        self.assertEqual(first.pointee, "void")
        self.assertEqual(first.origin, "std.c.malloc")
        self.assertEqual(second.origin, "std.c.calloc")
        self.assertFalse(first.moved)
        self.assertGreater(first.address, 0)
        self.assertGreater(second.address, 0)

        moved = functions["realloc"](first, 32)
        self.assertTrue(first.moved)
        self.assertFalse(moved.moved)
        self.assertEqual(moved.origin, "std.c.realloc")
        with self.assertRaisesRegex(ValueError, "moved or freed"):
            functions["realloc"](first, 64)
        functions["free"](moved)
        self.assertTrue(moved.moved)
        with self.assertRaisesRegex(ValueError, "moved or freed"):
            functions["free"](moved)
        functions["free"](second)
        self.assertTrue(second.moved)

        with self.assertRaisesRegex(TypeError, "pointer handle"):
            functions["free"](123)
        with self.assertRaisesRegex(ValueError, "null"):
            functions["free"](FfiPointer(0, "void"))
        with self.assertRaisesRegex(ValueError, "positive"):
            functions["malloc"](0)
        with self.assertRaisesRegex(ValueError, "limit"):
            functions["malloc"](1 << 40)
        with self.assertRaisesRegex(ValueError, "limit"):
            functions["calloc"](1 << 20, 1 << 20)

    def test_time_uses_time64_symbol_on_32bit_time64_posix(self):
        from lang import std_c

        with mock.patch.object(
            std_c.ctypes, "c_long", std_c.ctypes.c_int32
        ), mock.patch.object(
            std_c.ctypes, "c_time_t", std_c.ctypes.c_int64, create=True
        ):
            for names, is_posix, expected in (
                (("time", "__time64"), True, "__time64"),
                (("__time64",), True, "__time64"),
                (("time",), True, "time"),
                (("_time64",), False, "_time64"),
                (("time", "_time64"), False, "time"),
                ((), True, None),
                ((), False, None),
            ):
                with self.subTest(names=names, is_posix=is_posix):
                    library = type("Library", (), {})()
                    functions = {name: mock.Mock() for name in names}
                    for name, function in functions.items():
                        setattr(library, name, function)
                    configured = std_c._configure_time(library, is_posix)
                    if expected is None:
                        self.assertIsNone(configured)
                    else:
                        self.assertIs(configured, functions[expected])

    def test_time_clock_and_environment_wrappers(self):
        functions = self.functions
        now = functions["time"]()
        self.assertIsInstance(now, int)
        self.assertLess(abs(now - int(time.time())), 5)
        self.assertIsInstance(functions["clock"](), int)
        self.assertGreaterEqual(functions["clock"](), 0)

        name = "YUBALANG_STD_C_WRAPPER_TEST"
        previous = os.environ.get(name)
        os.environ[name] = "present"
        try:
            self.assertEqual(functions["getenv"](name), "present")
        finally:
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous
        self.assertIsNone(functions["getenv"](name))
        with self.assertRaisesRegex(ValueError, "not be empty"):
            functions["getenv"]("")
        with self.assertRaisesRegex(ValueError, "NUL"):
            functions["getenv"]("bad\x00name")

    def test_language_import_aliases_and_error_mapping(self):
        source = """
        import std.c as c
        import c as libc
        define var length: int = 0
        define var comparison: int = 0
        define var copied: bytes = b""
        define var root: float = 0.0
        define var is_callable: bool = false
        define var overflow_kind: string = ""
        define var overflow_code: string = ""
        define var domain_kind: string = ""
        define var handle: pointer = none
        define var replacement: pointer = none
        callable c.strlen is_callable
        func call c.strlen "hello" -> length
        func call c.strcmp "a" "b" -> comparison
        func call libc.memcpy "abcdef" 3 -> copied
        func call c.sqrt 81 -> root
        func call c.malloc 8 -> handle
        func call c.realloc handle 16 -> replacement
        func call c.free replacement
        try
            define var ignored: int = 0
            func call c.strtol "999999999999999999999999999" -> ignored
        catch overflow as error
            getattr error "kind" overflow_kind
            getattr error "code" overflow_code
        endtry
        try
            define var ignored_again: float = 0.0
            func call c.sqrt -4.0 -> ignored_again
        catch value as error
            getattr error "kind" domain_kind
        endtry
        """
        runtime = Runtime()
        execute_lines(source.strip().splitlines(), runtime)
        self.assertTrue(runtime.require_var("is_callable")["value"])
        self.assertEqual(runtime.require_var("length")["value"], 5)
        self.assertLess(runtime.require_var("comparison")["value"], 0)
        self.assertEqual(runtime.require_var("copied")["value"], b"abc")
        self.assertEqual(runtime.require_var("root")["value"], 9.0)
        self.assertEqual(runtime.require_var("overflow_kind")["value"], "overflow")
        self.assertEqual(runtime.require_var("overflow_code")["value"], "ffi-error")
        self.assertEqual(runtime.require_var("domain_kind")["value"], "value")
        self.assertTrue(runtime.require_var("handle")["value"].moved)
        self.assertTrue(runtime.require_var("replacement")["value"].moved)


if __name__ == "__main__":
    unittest.main()
