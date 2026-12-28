"""Portable, typed wrappers over common host C-library functions.

The wrappers hide raw ``ctypes`` calls and FFI descriptors behind YubaLANG
values. They validate arguments, use host-native signatures, and turn native
error returns and ``errno`` into typed ``StdLibError`` failures. Pointer
handles returned by the allocation wrappers use the same ``FfiPointer`` value
as ``ffi call``.
"""

from __future__ import annotations

import ctypes
import errno as _errno
import math
import os
import sys
import threading
from typing import Any, Callable

from .error_values import StdLibError
from .runtime import FfiPointer


_MAX_NATIVE_ALLOC_BYTES = 1 << 30
_LOCK = threading.Lock()
_INITIALIZED = False
_LIBC: Any = None
_MATH: Any = None
_LIBC_PATH = ""


def _find_libc_paths() -> list[str | None]:
    if os.name == "nt":
        root = os.environ.get("SystemRoot", r"C:\Windows")
        candidates: list[str | None] = []
        for name in ("ucrtbase.dll", "msvcrt.dll"):
            path = os.path.join(root, "System32", name)
            if os.path.isfile(path):
                candidates.append(path)
        candidates.extend(["ucrtbase", "msvcrt"])
        return candidates
    import ctypes.util

    found = ctypes.util.find_library("c")
    return [found] if found else [None]


def _load_handle(name: str | None) -> Any:
    try:
        if name is None:
            return ctypes.CDLL(None, use_errno=True)
        return ctypes.CDLL(name, use_errno=True)
    except OSError:
        return None


def _initialize() -> None:
    global _INITIALIZED, _LIBC, _MATH, _LIBC_PATH
    if _INITIALIZED:
        return
    with _LOCK:
        if _INITIALIZED:
            return
        libc = None
        path = None
        for candidate in _find_libc_paths():
            libc = _load_handle(candidate)
            if libc is not None:
                path = candidate
                break
        if libc is None:
            raise StdLibError(
                "ffi",
                "The host C runtime library is not available for std.c.",
                "ffi-error",
            )
        math_library = libc
        if os.name != "nt":
            math_name = ctypes.util.find_library("m")
            if math_name:
                loaded = _load_handle(math_name)
                if loaded is not None:
                    math_library = loaded
        _LIBC = libc
        _MATH = math_library
        _LIBC_PATH = path or "<process>"
        _INITIALIZED = True


def _libc() -> Any:
    _initialize()
    return _LIBC


def _math_library() -> Any:
    _initialize()
    return _MATH


def _has_symbol(library: Any, name: str) -> bool:
    return hasattr(library, name)


def _configure(library: Any, name: str, restype: Any, argtypes: list[Any]) -> Any:
    function = getattr(library, name)
    function.restype = restype
    function.argtypes = argtypes
    return function


def _configure_time(library: Any, is_posix: bool) -> Any:
    time_type = getattr(ctypes, "c_time_t", ctypes.c_long)
    if _has_symbol(library, "time"):
        symbol = "time"
        if (
            is_posix
            and ctypes.sizeof(time_type) > ctypes.sizeof(ctypes.c_long)
            and _has_symbol(library, "__time64")
        ):
            # 32-bit POSIX builds with 64-bit time_t can retain a legacy
            # 32-bit "time" symbol; use glibc's time64 entry point when present.
            symbol = "__time64"
        return _configure(library, symbol, time_type, [ctypes.c_void_p])
    if not is_posix and _has_symbol(library, "_time64"):
        return _configure(library, "_time64", ctypes.c_int64, [ctypes.c_void_p])
    return None


def _errno_message() -> str:
    number = ctypes.get_errno()
    if number:
        try:
            return f"errno {number} ({os.strerror(number)})"
        except (ValueError, OSError):
            return f"errno {number}"
    return "errno 0"


def _native_failure(
    function: str,
    kind: str,
    message: str,
    *,
    errno_value: int | None = None,
) -> StdLibError:
    if errno_value is None:
        errno_value = ctypes.get_errno()
    return StdLibError(kind, message, "ffi-error", value=errno_value)


def _text_argument(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string.")
    if "\x00" in value:
        raise ValueError(f"{label} must not contain a NUL character.")
    return value


def _bytes_argument(value: Any, label: str) -> bytes:
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    raise TypeError(f"{label} must be a string, bytes, or bytearray.")


def _integer_argument(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer.")
    return value


def _bounded_count(value: Any, label: str, maximum: int | None = None) -> int:
    count = _integer_argument(value, label)
    if count < 0:
        raise ValueError(f"{label} must not be negative.")
    if maximum is not None and count > maximum:
        raise ValueError(f"{label} must be at most {maximum}.")
    return count


def _pointer_handle(value: Any, label: str) -> FfiPointer:
    if not isinstance(value, FfiPointer):
        raise TypeError(f"{label} must be a pointer handle.")
    if value.moved:
        raise ValueError(f"{label} has already been moved or freed.")
    if value.address <= 0:
        raise ValueError(f"{label} is null.")
    return value


def c_functions() -> dict[str, Callable[..., Any]]:
    """Return the typed ``std.c`` callables available on this host."""
    libc = _libc()
    math_library = _math_library()
    functions: dict[str, Callable[..., Any]] = {}

    if _has_symbol(libc, "strlen"):
        strlen = _configure(libc, "strlen", ctypes.c_size_t, [ctypes.c_char_p])

        def c_strlen(text: Any) -> int:
            value = _text_argument(text, "String")
            return int(strlen(value.encode("utf-8")))

        functions["strlen"] = c_strlen

    if _has_symbol(libc, "strcmp"):
        strcmp = _configure(
            libc, "strcmp", ctypes.c_int, [ctypes.c_char_p, ctypes.c_char_p]
        )

        def c_strcmp(left: Any, right: Any) -> int:
            first = _text_argument(left, "Left string").encode("utf-8")
            second = _text_argument(right, "Right string").encode("utf-8")
            result = int(strcmp(first, second))
            if result < 0:
                return -1
            if result > 0:
                return 1
            return 0

        functions["strcmp"] = c_strcmp

    if _has_symbol(libc, "strcpy"):
        strcpy = _configure(
            libc, "strcpy", ctypes.c_char_p, [ctypes.c_char_p, ctypes.c_char_p]
        )

        def c_strcpy(text: Any) -> str:
            encoded = _text_argument(text, "String").encode("utf-8")
            buffer = ctypes.create_string_buffer(len(encoded) + 1)
            strcpy(buffer, encoded)
            return bytes(buffer.value).decode("utf-8")

        functions["strcpy"] = c_strcpy

    if _has_symbol(libc, "memcpy"):
        memcpy = _configure(
            libc,
            "memcpy",
            ctypes.c_void_p,
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t],
        )

        def c_memcpy(source: Any, count: Any) -> bytes:
            data = _bytes_argument(source, "Source")
            length = _bounded_count(count, "Copy length", len(data))
            destination = ctypes.create_string_buffer(max(length, 1))
            if length:
                source_buffer = ctypes.create_string_buffer(data, len(data))
                result = memcpy(destination, source_buffer, length)
                if not result:
                    raise _native_failure(
                        "memcpy", "value", "memcpy returned a null destination."
                    )
            return bytes(destination.raw[:length])

        functions["memcpy"] = c_memcpy

    if _has_symbol(libc, "memset"):
        memset = _configure(
            libc,
            "memset",
            ctypes.c_void_p,
            [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t],
        )

        def c_memset(byte_value: Any, count: Any) -> bytes:
            value = _integer_argument(byte_value, "Byte value")
            if not 0 <= value <= 255:
                raise ValueError("Byte value must be between 0 and 255.")
            length = _bounded_count(count, "Fill length", _MAX_NATIVE_ALLOC_BYTES)
            destination = ctypes.create_string_buffer(max(length, 1))
            result = memset(destination, value, length)
            if not result:
                raise _native_failure(
                    "memset", "value", "memset returned a null destination."
                )
            return bytes(destination.raw[:length])

        functions["memset"] = c_memset

    if _has_symbol(libc, "atoi"):
        atoi = _configure(libc, "atoi", ctypes.c_int, [ctypes.c_char_p])
        int_min = -(2**31)
        int_max = 2**31 - 1

        def c_atoi(text: Any) -> int:
            value = _text_argument(text, "String")
            stripped = value.lstrip()
            sign = 1
            digits = stripped
            if digits[:1] in ("+", "-"):
                sign = -1 if digits[0] == "-" else 1
                digits = digits[1:]
            prefix = ""
            for character in digits:
                if not character.isascii() or not character.isdigit():
                    break
                prefix += character
            if prefix and len(prefix.lstrip("0")) <= 10:
                parsed = sign * int(prefix)
                if not int_min <= parsed <= int_max:
                    raise StdLibError(
                        "overflow",
                        "atoi input is outside the range of C int.",
                        "ffi-error",
                        value=parsed,
                    )
            elif len(prefix.lstrip("0")) > 10:
                raise StdLibError(
                    "overflow",
                    "atoi input is outside the range of C int.",
                    "ffi-error",
                    value=sign * int(prefix),
                )
            return int(atoi(value.encode("utf-8")))

        functions["atoi"] = c_atoi

    if _has_symbol(libc, "strtol"):
        strtol = _configure(
            libc,
            "strtol",
            ctypes.c_long,
            [
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_char_p),
                ctypes.c_int,
            ],
        )
        long_bits = ctypes.sizeof(ctypes.c_long) * 8
        long_max = (1 << (long_bits - 1)) - 1

        def _strtol_magnitude(text: str, radix: int) -> int | None:
            """Parse the integer prefix the way C strtol does for overflow checks."""
            index = 0
            while index < len(text) and text[index] in " \t\n\v\f\r":
                index += 1
            negative = False
            if index < len(text) and text[index] in "+-":
                negative = text[index] == "-"
                index += 1
            base = radix
            if base == 0:
                if text[index : index + 2] in ("0x", "0X") and (
                    index + 2 < len(text)
                    and text[index + 2] in "0123456789abcdefABCDEF"
                ):
                    base = 16
                    index += 2
                elif index < len(text) and text[index] == "0":
                    base = 8
                    index += 1
                else:
                    base = 10
            elif base == 16 and text[index : index + 2] in ("0x", "0X") and (
                index + 2 < len(text)
                and text[index + 2] in "0123456789abcdefABCDEF"
            ):
                index += 2
            digits = "0123456789abcdefghijklmnopqrstuvwxyz"[:base]
            start = index
            while index < len(text) and text[index].lower() in digits:
                index += 1
            if index == start:
                return None
            value = int(text[start:index], base)
            return -value if negative else value

        def c_strtol(text: Any, base: Any = 10) -> int:
            value = _text_argument(text, "String")
            radix = _integer_argument(base, "Base")
            if radix != 0 and not 2 <= radix <= 36:
                raise ValueError("Base must be 0 or between 2 and 36.")
            encoded = value.encode("utf-8")
            buffer = ctypes.create_string_buffer(encoded, len(encoded) + 1)
            end = ctypes.c_char_p()
            ctypes.set_errno(0)
            result = int(strtol(buffer, ctypes.byref(end), radix))
            errno_value = ctypes.get_errno()
            parsed = _strtol_magnitude(value, radix)
            overflow = parsed is not None and (
                parsed > long_max or parsed < -long_max - 1
            )
            if errno_value == getattr(_errno, "ERANGE", 34) or overflow:
                message = (
                    f"strtol failed: {_errno_message()}"
                    if errno_value
                    else "strtol input is outside the range of C long."
                )
                raise StdLibError(
                    "overflow",
                    message,
                    "ffi-error",
                    value=errno_value or result,
                )
            end_address = ctypes.cast(end, ctypes.c_void_p).value
            if end_address is None or end_address == ctypes.addressof(buffer):
                raise StdLibError(
                    "value",
                    "strtol found no digits to convert.",
                    "ffi-error",
                    value=0,
                )
            if errno_value:
                raise _native_failure(
                    "strtol",
                    "ffi",
                    f"strtol failed: {_errno_message()}",
                    errno_value=errno_value,
                )
            return result

        functions["strtol"] = c_strtol

    def _math_wrapper(name: str, domain: Callable[[float], str | None]) -> Callable[[Any], float] | None:
        target = None
        if _has_symbol(math_library, name):
            target = _configure(
                math_library, name, ctypes.c_double, [ctypes.c_double]
            )
        elif _has_symbol(libc, name):
            target = _configure(libc, name, ctypes.c_double, [ctypes.c_double])
        if target is None:
            return None

        def wrapper(number: Any) -> float:
            if isinstance(number, bool) or not isinstance(number, (int, float)):
                raise TypeError("Argument must be a number.")
            value = float(number)
            if not math.isfinite(value):
                raise ValueError("Argument must be finite.")
            domain_message = domain(value)
            if domain_message is not None:
                raise StdLibError("value", domain_message, "ffi-error")
            ctypes.set_errno(0)
            result = float(target(value))
            errno_value = ctypes.get_errno()
            if errno_value or not math.isfinite(result):
                if errno_value:
                    message = f"{name} failed: {_errno_message()}"
                else:
                    message = f"{name} produced a non-finite result."
                kind = "overflow" if math.isinf(result) else "value"
                raise _native_failure(
                    name, kind, message, errno_value=errno_value
                )
            return result

        return wrapper

    for name, domain in (
        ("sqrt", lambda value: "sqrt domain error: argument must not be negative." if value < 0 else None),
        ("sin", lambda value: None),
        ("cos", lambda value: None),
    ):
        wrapper = _math_wrapper(name, domain)
        if wrapper is not None:
            functions[name] = wrapper

    if _has_symbol(math_library, "pow") or _has_symbol(libc, "pow"):
        target = (
            getattr(math_library, "pow")
            if _has_symbol(math_library, "pow")
            else getattr(libc, "pow")
        )
        target.restype = ctypes.c_double
        target.argtypes = [ctypes.c_double, ctypes.c_double]

        def c_pow(base: Any, exponent: Any) -> float:
            if (
                isinstance(base, bool)
                or isinstance(exponent, bool)
                or not isinstance(base, (int, float))
                or not isinstance(exponent, (int, float))
            ):
                raise TypeError("Arguments must be numbers.")
            left = float(base)
            right = float(exponent)
            if not math.isfinite(left) or not math.isfinite(right):
                raise ValueError("Arguments must be finite.")
            if left == 0.0 and right < 0.0:
                raise StdLibError(
                    "value",
                    "pow domain error: zero cannot be raised to a negative power.",
                    "ffi-error",
                )
            ctypes.set_errno(0)
            result = float(target(left, right))
            errno_value = ctypes.get_errno()
            if errno_value or not math.isfinite(result):
                message = (
                    f"pow failed: {_errno_message()}"
                    if errno_value
                    else "pow produced a non-finite result."
                )
                kind = "overflow" if math.isinf(result) else "value"
                raise _native_failure(
                    "pow", kind, message, errno_value=errno_value
                )
            return result

        functions["pow"] = c_pow

    if _has_symbol(libc, "malloc"):
        malloc = _configure(libc, "malloc", ctypes.c_void_p, [ctypes.c_size_t])
        address_mask = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1

        def allocation_size(value: Any, label: str) -> int:
            size = _integer_argument(value, label)
            if size <= 0:
                raise ValueError(f"{label} must be positive.")
            if size > _MAX_NATIVE_ALLOC_BYTES or size > address_mask:
                raise ValueError(
                    f"{label} exceeds the supported allocation limit."
                )
            return size

        def c_malloc(size: Any) -> FfiPointer:
            length = allocation_size(size, "Allocation size")
            ctypes.set_errno(0)
            address = malloc(length)
            if not address:
                raise _native_failure(
                    "malloc",
                    "memory",
                    f"malloc({length}) failed: {_errno_message()}",
                )
            return FfiPointer(int(address), "void", origin="std.c.malloc")

        functions["malloc"] = c_malloc

        if _has_symbol(libc, "calloc"):
            calloc = _configure(
                libc,
                "calloc",
                ctypes.c_void_p,
                [ctypes.c_size_t, ctypes.c_size_t],
            )

            def c_calloc(count: Any, size: Any) -> FfiPointer:
                items = allocation_size(count, "Element count")
                width = allocation_size(size, "Element size")
                total = items * width
                if total > _MAX_NATIVE_ALLOC_BYTES or total > address_mask:
                    raise ValueError(
                        "Allocation size exceeds the supported allocation limit."
                    )
                ctypes.set_errno(0)
                address = calloc(items, width)
                if not address:
                    raise _native_failure(
                        "calloc",
                        "memory",
                        f"calloc({items}, {width}) failed: {_errno_message()}",
                    )
                return FfiPointer(int(address), "void", origin="std.c.calloc")

            functions["calloc"] = c_calloc

        if _has_symbol(libc, "realloc"):
            realloc = _configure(
                libc,
                "realloc",
                ctypes.c_void_p,
                [ctypes.c_void_p, ctypes.c_size_t],
            )

            def c_realloc(pointer: Any, size: Any) -> FfiPointer:
                handle = _pointer_handle(pointer, "Pointer")
                length = allocation_size(size, "Allocation size")
                ctypes.set_errno(0)
                address = realloc(handle.address, length)
                if not address:
                    raise _native_failure(
                        "realloc",
                        "memory",
                        f"realloc({length}) failed: {_errno_message()}",
                    )
                handle.moved = True
                return FfiPointer(int(address), "void", origin="std.c.realloc")

            functions["realloc"] = c_realloc

        if _has_symbol(libc, "free"):
            free = _configure(libc, "free", None, [ctypes.c_void_p])

            def c_free(pointer: Any) -> None:
                handle = _pointer_handle(pointer, "Pointer")
                free(handle.address)
                handle.moved = True
                return None

            functions["free"] = c_free

    time_function = _configure_time(libc, os.name != "nt")
    if time_function is not None:

        def c_time() -> int:
            ctypes.set_errno(0)
            result = int(time_function(None))
            errno_value = ctypes.get_errno()
            if result == -1 and errno_value:
                raise _native_failure(
                    "time",
                    "io",
                    f"time() failed: {_errno_message()}",
                    errno_value=errno_value,
                )
            return result

        functions["time"] = c_time

    if _has_symbol(libc, "clock"):
        clock = _configure(libc, "clock", ctypes.c_long, [])

        def c_clock() -> int:
            ctypes.set_errno(0)
            result = int(clock())
            errno_value = ctypes.get_errno()
            if result == -1 and errno_value:
                raise _native_failure(
                    "clock",
                    "io",
                    f"clock() failed: {_errno_message()}",
                    errno_value=errno_value,
                )
            return result

        functions["clock"] = c_clock

    if _has_symbol(libc, "getenv"):
        getenv = _configure(libc, "getenv", ctypes.c_char_p, [ctypes.c_char_p])

        def c_getenv(name: Any) -> str | None:
            key = _text_argument(name, "Environment variable name")
            if not key:
                raise ValueError("Environment variable name must not be empty.")
            raw = getenv(key.encode("utf-8"))
            if raw is None:
                return None
            return os.fsdecode(bytes(raw))

        functions["getenv"] = c_getenv

    return functions
