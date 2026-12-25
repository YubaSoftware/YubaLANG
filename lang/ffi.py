"""C ABI bridge for calling local native functions with explicit ownership."""

from __future__ import annotations

import ctypes
import math
import platform
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .error_values import StdLibError
from .ffi_types import (
    ABI_USAGE,
    CALL_USAGE,
    INTEGER_SCALAR_NAMES,
    Callback,
    CString,
    Descriptor,
    FixedArray,
    FfiAbiSignature,
    FfiCallSignature,
    FfiErrorMapping,
    Out,
    Ownership,
    Pointer,
    Scalar,
    Struct,
    Void,
    format_descriptor,
    parse_abi_signature,
    parse_call_signature,
)
from .runtime import FfiPointer, LambdaValue, RecordValue, Runtime
from .string_builtins import resolve
from .type_system import FunctionReference, parse_type


_SUPPORTED_PLATFORMS = frozenset({"win32", "linux", "darwin"})
_SCALAR_CTYPES: dict[str, Any] = {
    "i8": ctypes.c_int8,
    "i16": ctypes.c_int16,
    "i32": ctypes.c_int32,
    "i64": ctypes.c_int64,
    "u8": ctypes.c_uint8,
    "u16": ctypes.c_uint16,
    "u32": ctypes.c_uint32,
    "u64": ctypes.c_uint64,
    "f32": ctypes.c_float,
    "f64": ctypes.c_double,
    "bool": ctypes.c_bool,
    "size_t": ctypes.c_size_t,
    "usize": ctypes.c_size_t,
    "isize": ctypes.c_ssize_t,
}
_INTEGER_LIMITS: dict[str, tuple[int, int]] = {
    "i8": (-(2**7), 2**7 - 1),
    "i16": (-(2**15), 2**15 - 1),
    "i32": (-(2**31), 2**31 - 1),
    "i64": (-(2**63), 2**63 - 1),
    "u8": (0, 2**8 - 1),
    "u16": (0, 2**16 - 1),
    "u32": (0, 2**32 - 1),
    "u64": (0, 2**64 - 1),
}
_COMPARISONS: dict[str, Callable[[int, int], bool]] = {
    "=": lambda left, right: left == right,
    "==": lambda left, right: left == right,
    "!=": lambda left, right: left != right,
    "<": lambda left, right: left < right,
    "<=": lambda left, right: left <= right,
    ">": lambda left, right: left > right,
    ">=": lambda left, right: left >= right,
}


@dataclass
class _StructLayout:
    name: str
    ctype: type
    # (field name, descriptor, ctypes field type, nested layout or None)
    fields: list[tuple[str, Descriptor, Any, "_StructLayout | None"]]


@dataclass
class _CallbackState:
    callable: Any
    descriptor: Callback
    symbol: str
    active: bool
    thread_id: int
    runtime: Runtime
    error: BaseException | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)


def _library_path(value: str, source_name: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        source_path = Path(source_name)
        base_directory = (
            source_path.resolve().parent
            if source_name != "<memory>"
            else Path.cwd()
        )
        path = base_directory / path
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"C library file '{path}' does not exist.")
    return path


def _load_library(path: Path, runtime: Runtime) -> Any:
    key = str(path)
    if key not in runtime.native_libraries:
        try:
            runtime.native_libraries[key] = ctypes.CDLL(key, use_errno=True)
        except OSError as error:
            raise ValueError(f"Cannot load C library '{path}': {error}") from error
    return runtime.native_libraries[key]


def _require_library_name(value_token: str, runtime: Runtime) -> str:
    library_name = resolve(value_token, runtime)
    if not isinstance(library_name, str):
        raise TypeError("C library path must be a string.")
    return library_name


def _find_symbol(library: Any, library_path: Path, symbol: str) -> Any:
    try:
        return getattr(library, symbol)
    except AttributeError as error:
        raise ValueError(
            f"C function '{symbol}' was not found in '{library_path}'."
        ) from error


def _validate_host_abi() -> None:
    if sys.platform not in _SUPPORTED_PLATFORMS:
        raise ValueError(
            f"Unsupported FFI platform '{sys.platform}'. YubaLANG FFI v2 "
            "supports Windows, Linux, and macOS through the host C library "
            "loader; no cross-platform ABI translation is performed."
        )
    bits = ctypes.sizeof(ctypes.c_void_p) * 8
    if bits not in (32, 64):
        raise ValueError(
            f"Unsupported host pointer size ({bits} bits). YubaLANG FFI v2 "
            "supports 32-bit and 64-bit little- or big-endian hosts exposed "
            "by Python ctypes."
        )
    if sys.byteorder not in ("little", "big"):
        raise ValueError(
            f"Unsupported host byte order '{sys.byteorder}'."
        )


def scalar_ctypes(name: str) -> Any:
    try:
        return _SCALAR_CTYPES[name]
    except KeyError as error:
        raise ValueError(f"Unsupported C scalar type '{name}'.") from error


def _scalar_limits(name: str) -> tuple[int, int]:
    if name in _INTEGER_LIMITS:
        return _INTEGER_LIMITS[name]
    bits = ctypes.sizeof(ctypes.c_void_p) * 8
    if name in ("size_t", "usize"):
        return 0, 2**bits - 1
    if name == "isize":
        return -(2 ** (bits - 1)), 2 ** (bits - 1) - 1
    raise ValueError(f"C scalar '{name}' is not an integer type.")


def _check_scalar(name: str, value: Any, label: str) -> Any:
    if name in INTEGER_SCALAR_NAMES:
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(f"{label} requires an integer.")
        lower, upper = _scalar_limits(name)
        if not lower <= value <= upper:
            raise ValueError(f"Value is outside the range of C {name}.")
        return value
    if name in ("f32", "f64"):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(f"{label} requires a number.")
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(f"C {name} arguments must be finite.")
        if name == "f32":
            narrowed = ctypes.c_float(result).value
            if not math.isfinite(narrowed):
                raise ValueError("Value is outside the range of C f32.")
            return narrowed
        return result
    if name == "bool":
        if not isinstance(value, bool):
            raise TypeError(
                f"{label} requires true, false, or a bool variable."
            )
        return value
    raise ValueError(f"Unsupported C scalar type '{name}'.")


def _ctypes_scalar_value(descriptor: Scalar, raw: Any) -> Any:
    if descriptor.name in INTEGER_SCALAR_NAMES:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raw = int(raw)
        return raw
    if descriptor.name in ("f32", "f64"):
        result = float(raw)
        if not math.isfinite(result):
            raise ValueError(
                f"C {descriptor.name} result must be a finite number."
            )
        return result
    if descriptor.name == "bool":
        return bool(raw)
    raise ValueError(f"Unsupported C scalar type '{descriptor.name}'.")


def _scalar_default(descriptor: Scalar) -> Any:
    if descriptor.name == "bool":
        return False
    if descriptor.name in ("f32", "f64"):
        return 0.0
    return 0


def _yubalang_scalar_type(name: str) -> str:
    if name in ("f32", "f64"):
        return "float"
    if name == "bool":
        return "bool"
    return "int"


def _struct_layout(
    runtime: Runtime,
    name: str,
    stack: frozenset[str] = frozenset(),
) -> _StructLayout:
    cached = runtime.ffi_struct_layouts.get(name)
    if isinstance(cached, _StructLayout):
        return cached
    if name in stack:
        chain = " -> ".join((*sorted(stack), name))
        raise ValueError(
            f"Recursive record '{name}' cannot be mapped to a C struct "
            f"({chain}). C structs cannot contain themselves by value."
        )
    definition = runtime.records.get(name)
    if definition is None:
        raise ValueError(
            f"Unknown struct record '{name}'. Declare it with "
            f"'record define {name} ...' before using struct<{name}>."
        )
    if definition.type_parameters:
        raise ValueError(
            f"Generic record '{name}' cannot be used as a C struct<{name}>; "
            "use a non-generic record with concrete fields."
        )
    fields: list[tuple[str, Descriptor, Any, _StructLayout | None]] = []
    ctypes_fields: list[tuple[str, Any]] = []
    for field_name, field_type in definition.fields.items():
        spec = parse_type(field_type)
        if spec.arguments:
            raise ValueError(
                f"Record '{name}' field '{field_name}' has type "
                f"'{field_type}', which is not C-compatible. C struct records "
                "may contain int (mapped to int64_t), float (mapped to double), "
                "bool, or another C-compatible record."
            )
        nested: _StructLayout | None = None
        if spec.name == "int":
            descriptor: Descriptor = Scalar("i64")
        elif spec.name == "float":
            descriptor = Scalar("f64")
        elif spec.name == "bool":
            descriptor = Scalar("bool")
        elif spec.name in runtime.records:
            nested = _struct_layout(runtime, spec.name, stack | {name})
            descriptor = Struct(spec.name)
        else:
            raise ValueError(
                f"Record '{name}' field '{field_name}' has type "
                f"'{field_type}', which is not C-compatible. C struct records "
                "may contain int (mapped to int64_t), float (mapped to double), "
                "bool, or another C-compatible record."
            )
        ctype = nested.ctype if nested is not None else scalar_ctypes(descriptor.name)
        fields.append((field_name, descriptor, ctype, nested))
        ctypes_fields.append((field_name, ctype))
    ctype = type(
        f"_YubaFfiStruct_{name}",
        (ctypes.Structure,),
        {"_fields_": ctypes_fields},
    )
    layout = _StructLayout(name, ctype, fields)
    runtime.ffi_struct_layouts[name] = layout
    return layout


def _struct_layout_info(layout: _StructLayout) -> dict[str, Any]:
    field_info = []
    for field_name, descriptor, ctype, nested in layout.fields:
        descriptor_ctype = getattr(layout.ctype, field_name)
        entry: dict[str, Any] = {
            "name": field_name,
            "type": format_descriptor(descriptor),
            "offset": descriptor_ctype.offset,
            "size": ctypes.sizeof(ctype),
        }
        if nested is not None:
            entry["layout"] = _struct_layout_info(nested)
        field_info.append(entry)
    return {
        "size": ctypes.sizeof(layout.ctype),
        "alignment": ctypes.alignment(layout.ctype),
        "fields": field_info,
    }


def _record_to_ctypes(
    layout: _StructLayout,
    record: Any,
    label: str,
) -> Any:
    if not isinstance(record, RecordValue) or record.record_type != layout.name:
        actual = (
            record.record_type
            if isinstance(record, RecordValue)
            else Runtime.type_name(record)
        )
        raise TypeError(
            f"{label} requires a YubaLANG record of type '{layout.name}', "
            f"not '{actual}'."
        )
    result = layout.ctype()
    for field_name, descriptor, _ctype, nested in layout.fields:
        if field_name not in record.fields:
            raise TypeError(
                f"Record '{layout.name}' is missing field '{field_name}'."
            )
        value = record.fields[field_name]
        if nested is not None:
            setattr(
                result,
                field_name,
                _record_to_ctypes(
                    nested,
                    value,
                    f"record '{layout.name}' field '{field_name}'",
                ),
            )
        else:
            assert isinstance(descriptor, Scalar)
            setattr(
                result,
                field_name,
                _check_scalar(
                    descriptor.name,
                    value,
                    f"record '{layout.name}' field '{field_name}'",
                ),
            )
    return result


def _ctypes_to_record(
    layout: _StructLayout,
    c_value: Any,
    runtime: Runtime,
) -> RecordValue:
    fields: dict[str, Any] = {}
    for field_name, descriptor, _ctype, nested in layout.fields:
        raw = getattr(c_value, field_name)
        if nested is not None:
            fields[field_name] = _ctypes_to_record(nested, raw, runtime)
        else:
            assert isinstance(descriptor, Scalar)
            fields[field_name] = _ctypes_scalar_value(descriptor, raw)
    return RecordValue(layout.name, fields)


def _writeback_record(
    layout: _StructLayout,
    c_value: Any,
    target: RecordValue,
    runtime: Runtime,
) -> None:
    if target.record_type != layout.name:
        raise TypeError(
            f"FFI struct writeback requires a record of type '{layout.name}', "
            f"not '{target.record_type}'."
        )
    for field_name, descriptor, _ctype, nested in layout.fields:
        raw = getattr(c_value, field_name)
        if nested is not None:
            existing = target.fields.get(field_name)
            if (
                isinstance(existing, RecordValue)
                and existing.record_type == nested.name
            ):
                _writeback_record(nested, raw, existing, runtime)
            else:
                target.fields[field_name] = _ctypes_to_record(
                    nested, raw, runtime
                )
        else:
            assert isinstance(descriptor, Scalar)
            target.fields[field_name] = _ctypes_scalar_value(
                descriptor, raw
            )


def _require_variable(
    token: str,
    runtime: Runtime,
    label: str,
) -> dict[str, Any]:
    if not token.isidentifier():
        raise TypeError(
            f"{label} requires a YubaLANG variable name, not '{token}'."
        )
    variable = runtime.get_var(token)
    if variable is None:
        raise ValueError(f"Variable '{token}' is not defined.")
    return variable


def _require_mutable_variable(
    token: str,
    runtime: Runtime,
    label: str,
) -> dict[str, Any]:
    variable = _require_variable(token, runtime, label)
    if runtime.is_constant(token):
        raise TypeError(
            f"Cannot modify constant '{token}' through an FFI {label}."
        )
    return variable


def _array_storage(
    descriptor: FixedArray,
    value_token: str,
    runtime: Runtime,
    *,
    label: str,
    writeback: bool,
) -> tuple[Any, Any, list[Callable[[], None]]]:
    element = descriptor.element
    layout: _StructLayout | None = None
    if isinstance(element, Scalar):
        element_ctype = scalar_ctypes(element.name)

        def convert_in(item: Any) -> Any:
            return _check_scalar(element.name, item, f"{label} element")

        def convert_out(raw: Any) -> Any:
            return _ctypes_scalar_value(element, raw)
    elif isinstance(element, Struct):
        layout = _struct_layout(runtime, element.name)
        element_ctype = layout.ctype

        def convert_in(item: Any) -> Any:
            return _record_to_ctypes(layout, item, f"{label} element")

        def convert_out(raw: Any) -> Any:
            assert layout is not None
            return _ctypes_to_record(layout, raw, runtime)
    else:
        raise ValueError(
            f"Unsupported fixed array element type "
            f"'{format_descriptor(element)}'."
        )

    variable = _require_variable(value_token, runtime, label)
    if writeback and runtime.is_constant(value_token):
        raise TypeError(
            f"Cannot modify constant '{value_token}' through an FFI {label}."
        )
    value = variable["value"]
    if (
        isinstance(value, bytearray)
        and isinstance(element, Scalar)
        and element.name in ("u8", "i8")
    ):
        if len(value) != descriptor.count:
            raise ValueError(
                f"{label} requires exactly {descriptor.count} element(s), "
                f"got {len(value)}."
            )
        array_object = (element_ctype * descriptor.count).from_buffer(value)
        # The ctypes array view aliases the bytearray storage directly, so
        # writes are already reflected in place with no hidden copy.
        return ctypes.POINTER(element_ctype), array_object, []
    if not isinstance(value, list):
        raise TypeError(
            f"{label} requires a YubaLANG list or bytearray variable of "
            f"length {descriptor.count}."
        )
    if len(value) != descriptor.count:
        raise ValueError(
            f"{label} requires exactly {descriptor.count} element(s), "
            f"got {len(value)}."
        )
    array_object = (element_ctype * descriptor.count)()
    for index, item in enumerate(value):
        array_object[index] = convert_in(item)
    post_actions: list[Callable[[], None]] = []
    if writeback:
        def write_values() -> None:
            replacement = [
                convert_out(array_object[index])
                for index in range(descriptor.count)
            ]
            value[:] = replacement

        post_actions.append(write_values)
    return ctypes.POINTER(element_ctype), array_object, post_actions


def _struct_storage(
    descriptor: Struct,
    value_token: str,
    runtime: Runtime,
    *,
    label: str,
    writeback: bool,
) -> tuple[_StructLayout, Any, list[Callable[[], None]]]:
    layout = _struct_layout(runtime, descriptor.name)
    if writeback:
        variable = _require_mutable_variable(value_token, runtime, label)
    else:
        variable = _require_variable(value_token, runtime, label)
    value = variable["value"]
    if not isinstance(value, RecordValue) or value.record_type != descriptor.name:
        raise TypeError(
            f"{label} requires a YubaLANG record variable of type "
            f"'{descriptor.name}'."
        )
    c_value = _record_to_ctypes(layout, value, label)
    pointer = ctypes.pointer(c_value)
    post_actions: list[Callable[[], None]] = []
    if writeback:
        def write_record() -> None:
            _writeback_record(layout, pointer.contents, value, runtime)
            runtime.update_var(value_token, variable["type"], value)

        post_actions.append(write_record)
    return layout, pointer, post_actions


def _pointer_ctype(
    descriptor: Pointer,
    runtime: Runtime,
) -> tuple[Any, Any]:
    """Return ``(argtype, cast_type)`` for a pointer descriptor."""
    target = descriptor.target
    if isinstance(target, Void):
        return ctypes.c_void_p, ctypes.c_void_p
    if isinstance(target, Scalar):
        ctype = scalar_ctypes(target.name)
        return ctypes.POINTER(ctype), ctypes.POINTER(ctype)
    if isinstance(target, Struct):
        layout = _struct_layout(runtime, target.name)
        return ctypes.POINTER(layout.ctype), ctypes.POINTER(layout.ctype)
    if isinstance(target, CString):
        pointer_type = ctypes.POINTER(ctypes.c_char_p)
        return pointer_type, pointer_type
    if isinstance(target, Pointer):
        inner_arg, _inner_cast = _pointer_ctype(target, runtime)
        pointer_type = ctypes.POINTER(inner_arg)
        return pointer_type, pointer_type
    if isinstance(target, FixedArray):
        element = target.element
        if isinstance(element, Scalar):
            ctype = scalar_ctypes(element.name)
        elif isinstance(element, Struct):
            ctype = _struct_layout(runtime, element.name).ctype
        else:
            raise ValueError(
                f"Unsupported pointer-to-array element type "
                f"'{format_descriptor(element)}'."
            )
        return ctypes.POINTER(ctype), ctypes.POINTER(ctype)
    raise ValueError(
        f"Unsupported pointer target '{format_descriptor(target)}'."
    )


def _cast_pointer(address: int, cast_type: Any) -> Any:
    if cast_type is ctypes.c_void_p:
        return ctypes.c_void_p(address)
    return ctypes.cast(address, cast_type)


def _default_callback_result(descriptor: Callback) -> Any:
    if isinstance(descriptor.result, Void):
        return None
    assert isinstance(descriptor.result, Scalar)
    return _scalar_default(descriptor.result)


def _resolve_callback(
    value_token: str,
    runtime: Runtime,
) -> FunctionReference | LambdaValue:
    variable = runtime.get_var(value_token)
    if variable is not None:
        value = variable["value"]
        if isinstance(value, (FunctionReference, LambdaValue)):
            return value
        raise TypeError(
            f"FFI callback argument '{value_token}' requires a YubaLANG "
            f"function or lambda variable, not '{Runtime.type_name(value)}'."
        )
    if runtime.resolve_function(value_token) is not None:
        return FunctionReference(value_token)
    raise ValueError(
        f"FFI callback argument '{value_token}' is not a defined YubaLANG "
        "function or lambda variable."
    )


def _callback_ctypes(descriptor: Callback) -> tuple[Any, Any, list[Any]]:
    if isinstance(descriptor.result, Void):
        restype = None
    else:
        assert isinstance(descriptor.result, Scalar)
        restype = scalar_ctypes(descriptor.result.name)
    argtypes: list[Any] = []
    for parameter in descriptor.parameters:
        if isinstance(parameter, Scalar):
            argtypes.append(scalar_ctypes(parameter.name))
        elif isinstance(parameter, CString):
            argtypes.append(ctypes.c_char_p)
        else:
            raise ValueError(
                f"Unsupported callback parameter type "
                f"'{format_descriptor(parameter)}'."
            )
    return restype, argtypes, [restype, *argtypes]


def _prepare_callback(
    descriptor: Callback,
    value_token: str,
    runtime: Runtime,
    symbol: str,
    keepalive: list[Any],
    callback_states: list[_CallbackState],
) -> tuple[Any, Any]:
    if runtime.async_context_depth > 0:
        raise StdLibError(
            "ffi",
            "FFI callbacks cannot be used inside async functions or tasks; "
            "FFI calls are synchronous and callbacks run on the calling "
            "thread.",
            "ffi-error",
        )
    callable_value = _resolve_callback(value_token, runtime)
    if isinstance(callable_value, FunctionReference):
        target = runtime.get_function(
            runtime.resolve_function(callable_value.name)
            or callable_value.name
        )
        if target is None:
            raise ValueError(
                f"FFI callback function '{callable_value.name}' is not defined."
            )
        if target.is_async:
            raise TypeError(
                f"Async function '{callable_value.name}' cannot be used as "
                "an FFI callback; callbacks must be synchronous."
            )
        if target.variadic_parameter is None:
            minimum = len(target.parameters) - len(target.defaults)
            maximum = len(target.parameters)
            if not minimum <= len(descriptor.parameters) <= maximum:
                raise TypeError(
                    f"FFI callback '{callable_value.name}' expects "
                    f"{len(descriptor.parameters)} argument(s), but the "
                    f"function accepts {minimum}..{maximum}."
                )
    else:
        if len(callable_value.parameters) != len(descriptor.parameters):
            raise TypeError(
                f"FFI callback lambda expects {len(descriptor.parameters)} "
                f"argument(s), but accepts {len(callable_value.parameters)}."
            )
    restype, argtypes, _ = _callback_ctypes(descriptor)
    state = _CallbackState(
        callable=callable_value,
        descriptor=descriptor,
        symbol=symbol,
        active=True,
        thread_id=threading.get_ident(),
        runtime=runtime,
    )
    default_result = _default_callback_result(descriptor)

    def record_violation(error: BaseException, persistent: bool) -> None:
        with state.lock:
            if state.error is None:
                state.error = error
            if persistent and runtime.ffi_callback_violation is None:
                runtime.ffi_callback_violation = error

    def trampoline(*arguments: Any) -> Any:
        with state.lock:
            if not state.active:
                # A callback pointer escaped its synchronous call. Never
                # invoke YubaLANG code after the native call has returned;
                # record the violation so the next FFI call fails loudly.
                record_violation(
                    StdLibError(
                        "ffi",
                        f"FFI callback for '{symbol}' was invoked after its "
                        "synchronous ffi call returned; callback pointers may "
                        "only be used during the same-thread ffi call.",
                        "ffi-error",
                    ),
                    persistent=True,
                )
                return default_result
            if threading.get_ident() != state.thread_id:
                record_violation(
                    StdLibError(
                        "ffi",
                        f"FFI callback for '{symbol}' was invoked on a "
                        "different thread; callbacks must run synchronously on "
                        "the thread that called ffi.",
                        "ffi-error",
                    ),
                    persistent=True,
                )
                return default_result
            if state.error is not None:
                return default_result
        try:
            converted: list[Any] = []
            for parameter, argument in zip(
                descriptor.parameters, arguments
            ):
                if isinstance(parameter, Scalar):
                    converted.append(
                        _ctypes_scalar_value(parameter, argument)
                    )
                elif isinstance(parameter, CString):
                    if argument is None:
                        raise TypeError(
                            f"FFI callback for '{symbol}' received a null "
                            "cstring; YubaLANG cstring callbacks require a "
                            "non-null UTF-8 string."
                        )
                    if isinstance(argument, (bytes, bytearray)):
                        try:
                            converted.append(bytes(argument).decode("utf-8"))
                        except UnicodeDecodeError as error:
                            raise ValueError(
                                f"FFI callback for '{symbol}' received "
                                f"invalid UTF-8: {error}"
                            ) from error
                    else:
                        converted.append(str(argument))
            runtime.ffi_callback_depth += 1
            try:
                if isinstance(state.callable, LambdaValue):
                    result = state.callable(*converted)
                else:
                    invoker = runtime.function_invoker
                    if invoker is None:
                        from .interpreter import _invoke_function

                        invoker = (
                            lambda function_name, args, kwargs: _invoke_function(
                                function_name, args, runtime, kwargs
                            )
                        )
                    result = invoker(
                        state.callable.name, converted, {}
                    )
            finally:
                runtime.ffi_callback_depth -= 1
            if isinstance(descriptor.result, Void):
                return None
            assert isinstance(descriptor.result, Scalar)
            if hasattr(result, "resolve") and hasattr(result, "value"):
                raise TypeError(
                    f"FFI callback for '{symbol}' returned an async task; "
                    "callbacks must return a synchronous value."
                )
            return _check_scalar(
                descriptor.result.name,
                result,
                f"FFI callback for '{symbol}' return value",
            )
        except BaseException as error:
            record_violation(error, persistent=False)
            return default_result

    callback_type = ctypes.CFUNCTYPE(restype, *argtypes)
    callback = callback_type(trampoline)
    keepalive.append(callback)
    callback_states.append(state)
    # Native code may retain a callback pointer for the runtime lifetime.
    # Keep the ctypes trampoline and its state alive with the runtime.
    runtime.ffi_callback_keepalive.append(callback)
    runtime.ffi_callback_states.append(state)
    return callback_type, callback


def _variadic_scalar_value(descriptor: Scalar, value: Any) -> Any:
    """Wrap a validated scalar for a C variadic call.

    C applies default argument promotions to variadic arguments: ``f32``
    becomes ``double``, ``bool`` and narrow integer types promote to ``int``.
    Passing explicit ctypes instances also prevents ctypes from guessing a
    narrower default (for example a Python int becoming 32-bit ``int``).
    """
    name = descriptor.name
    if name == "f32":
        return ctypes.c_double(float(value))
    if name == "bool":
        return ctypes.c_int(1 if value else 0)
    if name in ("i8", "i16", "u8", "u16"):
        return ctypes.c_int(int(value))
    if name == "f64":
        return ctypes.c_double(float(value))
    return scalar_ctypes(name)(value)


def _prepare_out_pointer(
    descriptor: Out,
    target: Pointer | Ownership,
    value_token: str,
    runtime: Runtime,
    symbol: str,
    post_actions: list[Callable[[], None]],
) -> tuple[Any, Any]:
    pointer_descriptor = target.target if isinstance(target, Ownership) else target
    pointee = pointer_descriptor.target
    expected_type = "pointer"
    variable = _require_mutable_variable(
        value_token,
        runtime,
        f"C {format_descriptor(descriptor)} argument",
    )
    if variable["type"] != expected_type:
        raise TypeError(
            f"C {format_descriptor(descriptor)} argument requires a "
            f"YubaLANG pointer variable, not '{variable['type']}'."
        )
    inner_argtype, _cast = _pointer_ctype(pointer_descriptor, runtime)
    slot = inner_argtype()
    pointer = ctypes.pointer(slot)

    def write_pointer(
        variable_name: str = value_token,
        slot_object: Any = slot,
        inner_type: Any = inner_argtype,
        pointee_name: str = format_descriptor(pointee),
    ) -> None:
        if inner_type is ctypes.c_void_p:
            address = slot_object.value
        else:
            address = ctypes.cast(slot_object, ctypes.c_void_p).value
        converted = (
            FfiPointer(
                address=int(address),
                pointee=pointee_name,
                origin=symbol,
            )
            if address else None
        )
        runtime.update_var(variable_name, "pointer", converted)

    post_actions.append(write_pointer)
    return ctypes.POINTER(inner_argtype), pointer


def _prepare_argument(
    descriptor: Descriptor,
    value_token: str,
    runtime: Runtime,
    symbol: str,
    post_actions: list[Callable[[], None]],
    keepalive: list[Any],
    callback_states: list[_CallbackState],
    owned_consumptions: list[FfiPointer],
    variadic: bool = False,
) -> tuple[Any, Any]:
    if isinstance(descriptor, Scalar):
        value = resolve(value_token, runtime)
        checked = _check_scalar(
            descriptor.name, value, f"C {descriptor.name} argument"
        )
        if variadic:
            return (
                scalar_ctypes(descriptor.name),
                _variadic_scalar_value(descriptor, checked),
            )
        return scalar_ctypes(descriptor.name), checked
    if isinstance(descriptor, CString):
        value = resolve(value_token, runtime)
        if isinstance(value, str):
            if "\x00" in value:
                raise ValueError(
                    "C cstring arguments cannot contain embedded NUL bytes."
                )
            data = value.encode("utf-8")
        elif isinstance(value, (bytes, bytearray)):
            data = bytes(value)
            if b"\x00" in data:
                raise ValueError(
                    "C cstring arguments cannot contain embedded NUL bytes."
                )
        else:
            raise TypeError(
                "C cstring arguments require a YubaLANG string value."
            )
        keepalive.append(data)
        if variadic:
            return ctypes.c_char_p, ctypes.c_char_p(data)
        return ctypes.c_char_p, data
    if isinstance(descriptor, Struct):
        layout = _struct_layout(runtime, descriptor.name)
        variable = _require_variable(
            value_token, runtime, f"C struct<{descriptor.name}> argument"
        )
        value = variable["value"]
        c_value = _record_to_ctypes(
            layout, value, f"C struct<{descriptor.name}> argument"
        )
        return layout.ctype, c_value
    if isinstance(descriptor, FixedArray):
        argtype, array_object, actions = _array_storage(
            descriptor,
            value_token,
            runtime,
            label=f"C {format_descriptor(descriptor)} argument",
            writeback=True,
        )
        post_actions.extend(actions)
        return argtype, array_object
    if isinstance(descriptor, Out):
        target = descriptor.target
        if isinstance(target, Scalar):
            expected_type = _yubalang_scalar_type(target.name)
            variable = _require_mutable_variable(
                value_token,
                runtime,
                f"C {format_descriptor(descriptor)} argument",
            )
            if variable["type"] != expected_type:
                raise TypeError(
                    f"C {format_descriptor(descriptor)} argument requires a "
                    f"YubaLANG {expected_type} variable, not "
                    f"'{variable['type']}'."
                )
            ctype = scalar_ctypes(target.name)
            c_value = ctype(
                _check_scalar(
                    target.name,
                    variable["value"],
                    f"C {format_descriptor(descriptor)} argument",
                )
            )
            pointer = ctypes.pointer(c_value)

            def write_scalar(
                variable_name: str = value_token,
                scalar: Scalar = target,
                source: Any = pointer,
            ) -> None:
                result = _ctypes_scalar_value(scalar, source.contents.value)
                runtime.update_var(
                    variable_name, _yubalang_scalar_type(scalar.name), result
                )

            post_actions.append(write_scalar)
            return ctypes.POINTER(ctype), pointer
        if isinstance(target, Struct):
            layout, pointer, actions = _struct_storage(
                target,
                value_token,
                runtime,
                label=f"C {format_descriptor(descriptor)} argument",
                writeback=True,
            )
            variable = runtime.require_var(value_token)
            if variable["type"] != target.name:
                raise TypeError(
                    f"C {format_descriptor(descriptor)} argument requires a "
                    f"YubaLANG {target.name} record variable, not "
                    f"'{variable['type']}'."
                )
            post_actions.extend(actions)
            return ctypes.POINTER(layout.ctype), pointer
        if isinstance(target, FixedArray):
            argtype, array_object, actions = _array_storage(
                target,
                value_token,
                runtime,
                label=f"C {format_descriptor(descriptor)} argument",
                writeback=True,
            )
            post_actions.extend(actions)
            return argtype, array_object
        if isinstance(target, CString):
            variable = _require_mutable_variable(
                value_token,
                runtime,
                f"C {format_descriptor(descriptor)} argument",
            )
            if variable["type"] != "string":
                raise TypeError(
                    f"C {format_descriptor(descriptor)} argument requires a "
                    f"YubaLANG string variable, not '{variable['type']}'."
                )
            slot = ctypes.c_char_p()
            pointer = ctypes.pointer(slot)

            def write_cstring(
                variable_name: str = value_token,
                slot_object: Any = slot,
            ) -> None:
                raw = slot_object.value
                if raw is None:
                    raise ValueError(
                        "C function wrote a null cstring into "
                        f"out<cstring> variable '{variable_name}'."
                    )
                try:
                    text = bytes(raw).decode("utf-8")
                except UnicodeDecodeError as error:
                    raise ValueError(
                        "C function wrote invalid UTF-8 into out<cstring>: "
                        f"{error}"
                    ) from error
                runtime.update_var(variable_name, "string", text)

            post_actions.append(write_cstring)
            return ctypes.POINTER(ctypes.c_char_p), pointer
        if isinstance(target, Pointer):
            return _prepare_out_pointer(
                descriptor,
                target,
                value_token,
                runtime,
                symbol,
                post_actions,
            )
        if isinstance(target, Ownership):
            return _prepare_out_pointer(
                descriptor,
                target,
                value_token,
                runtime,
                symbol,
                post_actions,
            )
        raise ValueError(
            f"Unsupported out<...> target "
            f"'{format_descriptor(target)}'."
        )
    if isinstance(descriptor, Ownership):
        pointer_descriptor = descriptor.target
        pointee = pointer_descriptor.target
        argtype, cast_type = _pointer_ctype(pointer_descriptor, runtime)
        value = resolve(value_token, runtime)
        if isinstance(value, FfiPointer):
            expected_pointee = format_descriptor(pointee)
            if value.pointee != expected_pointee:
                raise TypeError(
                    f"FFI pointer handle refers to '{value.pointee}', but "
                    f"{format_descriptor(descriptor)} expects a pointer to "
                    f"'{expected_pointee}'."
                )
            if value.moved:
                raise TypeError(
                    "FFI pointer handle has already been consumed by an "
                    "owned transfer."
                )
            if descriptor.kind == "owned":
                if any(item is value for item in owned_consumptions):
                    raise TypeError(
                        "The same FFI pointer handle cannot be transferred "
                        "more than once in one call."
                    )
                owned_consumptions.append(value)
            return argtype, _cast_pointer(value.address, cast_type)
        if descriptor.kind == "owned":
            raise TypeError(
                f"FFI argument type '{format_descriptor(descriptor)}' requires "
                "an owned pointer handle returned by owned<ptr<T>>; YubaLANG "
                "storage cannot be transferred to C ownership implicitly. Use "
                f"borrow<ptr<T>> or mut<ptr<T>> for borrowed storage."
            )
        if isinstance(pointee, Scalar):
            label = f"C {format_descriptor(descriptor)} argument"
            expected_type = _yubalang_scalar_type(pointee.name)
            if descriptor.kind == "mut":
                variable = _require_mutable_variable(
                    value_token, runtime, label
                )
            else:
                variable = _require_variable(value_token, runtime, label)
            if variable["type"] != expected_type:
                raise TypeError(
                    f"{label} requires a YubaLANG {expected_type} variable, "
                    f"not '{variable['type']}'."
                )
            ctype = scalar_ctypes(pointee.name)
            c_value = ctype(
                _check_scalar(pointee.name, variable["value"], label)
            )
            pointer = ctypes.pointer(c_value)
            if descriptor.kind == "mut":
                def write_scalar(
                    variable_name: str = value_token,
                    scalar: Scalar = pointee,
                    source: Any = pointer,
                ) -> None:
                    result = _ctypes_scalar_value(scalar, source.contents.value)
                    runtime.update_var(
                        variable_name,
                        _yubalang_scalar_type(scalar.name),
                        result,
                    )

                post_actions.append(write_scalar)
            return ctypes.POINTER(ctype), pointer
        if isinstance(pointee, Struct):
            layout, pointer, actions = _struct_storage(
                pointee,
                value_token,
                runtime,
                label=f"C {format_descriptor(descriptor)} argument",
                writeback=descriptor.kind == "mut",
            )
            # Re-check with a typed pointer argument rather than by-value
            # struct pointer delivery.
            if descriptor.kind == "mut":
                post_actions.extend(actions)
            return ctypes.POINTER(layout.ctype), pointer
        if isinstance(pointee, FixedArray):
            argtype_array, array_object, actions = _array_storage(
                pointee,
                value_token,
                runtime,
                label=f"C {format_descriptor(descriptor)} argument",
                writeback=descriptor.kind == "mut",
            )
            if descriptor.kind == "mut":
                post_actions.extend(actions)
            return argtype_array, array_object
        if isinstance(pointee, (Void, CString, Pointer)):
            raise TypeError(
                f"FFI argument type '{format_descriptor(descriptor)}' "
                "requires a YubaLANG pointer handle returned by "
                "owned<ptr<T>> or out<ptr<T>>; this pointee shape cannot be "
                "materialized from YubaLANG storage."
            )
        raise TypeError(
            f"FFI argument type '{format_descriptor(descriptor)}' without a "
            "pointer handle requires borrowed struct or array storage; use "
            "out<T> for scalar output variables, or return owned<ptr<T>> "
            "first."
        )
    if isinstance(descriptor, Callback):
        return _prepare_callback(
            descriptor,
            value_token,
            runtime,
            symbol,
            keepalive,
            callback_states,
        )
    raise ValueError(
        f"Unsupported C argument type '{format_descriptor(descriptor)}'."
    )


def _return_ctypes(
    descriptor: Descriptor,
    runtime: Runtime,
) -> tuple[Any, Any]:
    """Return ``(restype, conversion_metadata)`` for a return descriptor."""
    if isinstance(descriptor, Void):
        return None, None
    if isinstance(descriptor, Scalar):
        return scalar_ctypes(descriptor.name), descriptor
    if isinstance(descriptor, CString):
        return ctypes.c_char_p, descriptor
    if isinstance(descriptor, Struct):
        layout = _struct_layout(runtime, descriptor.name)
        return layout.ctype, layout
    if isinstance(descriptor, Ownership):
        return ctypes.c_void_p, descriptor
    raise ValueError(
        f"Unsupported C return type '{format_descriptor(descriptor)}'."
    )


def _parse_call(parts: list[str], runtime: Runtime) -> dict[str, Any]:
    signature: FfiCallSignature = parse_call_signature(parts)
    destination = signature.destination
    destination_type = signature.destination_type
    if destination is not None:
        target = runtime.require_var(destination)
        if target["type"] != destination_type:
            raise TypeError(
                f"C {format_descriptor(signature.return_descriptor)} result "
                f"requires a YubaLANG {destination_type} destination, not "
                f"'{target['type']}'."
            )
    return {
        "return_descriptor": signature.return_descriptor,
        "arguments": list(signature.arguments),
        "variadic_arguments": list(signature.variadic_arguments),
        "destination": destination,
        "destination_type": destination_type,
        "convention": signature.calling_convention,
        "error_mapping": signature.error_mapping,
        "errno_mapping": signature.errno_mapping,
        "library_token": signature.library_token,
        "symbol": signature.symbol,
    }


def _execute_call(
    parts: list[str],
    runtime: Runtime,
    source_name: str,
) -> None:
    _validate_host_abi()
    parsed = _parse_call(parts, runtime)
    return_descriptor: Descriptor = parsed["return_descriptor"]
    symbol: str = parsed["symbol"]
    destination: str | None = parsed["destination"]
    destination_type: str | None = parsed["destination_type"]
    error_mapping = parsed["error_mapping"]
    errno_mapping = parsed["errno_mapping"]

    post_actions: list[Callable[[], None]] = []
    keepalive: list[Any] = []
    callback_states: list[_CallbackState] = []
    owned_consumptions: list[FfiPointer] = []
    argtypes: list[Any] = []
    argvalues: list[Any] = []
    for descriptor, value_token in parsed["arguments"]:
        argtype, value = _prepare_argument(
            descriptor,
            value_token,
            runtime,
            symbol,
            post_actions,
            keepalive,
            callback_states,
            owned_consumptions,
        )
        argtypes.append(argtype)
        argvalues.append(value)
    for descriptor, value_token in parsed["variadic_arguments"]:
        _argtype, value = _prepare_argument(
            descriptor,
            value_token,
            runtime,
            symbol,
            post_actions,
            keepalive,
            callback_states,
            owned_consumptions,
            variadic=True,
        )
        argvalues.append(value)

    library_name = _require_library_name(parsed["library_token"], runtime)
    library_path = _library_path(library_name, source_name)
    library = _load_library(library_path, runtime)
    function = _find_symbol(library, library_path, symbol)
    restype, return_meta = _return_ctypes(return_descriptor, runtime)
    try:
        function.argtypes = argtypes
        function.restype = restype
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Unsupported FFI signature for C function '{symbol}': {error}"
        ) from error

    for pointer in owned_consumptions:
        pointer.moved = True
    call_error: BaseException | None = None
    result: Any = None
    native_errno = 0
    if errno_mapping is not None:
        ctypes.set_errno(0)
    try:
        result = function(*argvalues)
    except (ctypes.ArgumentError, OSError, TypeError, ValueError) as error:
        call_error = error
    finally:
        if errno_mapping is not None:
            native_errno = ctypes.get_errno()
        for state in callback_states:
            with state.lock:
                state.active = False

    if call_error is not None:
        raise ValueError(f"C function '{symbol}' failed: {call_error}") from call_error
    for state in callback_states:
        with state.lock:
            callback_error = state.error
        if callback_error is not None:
            if runtime.ffi_callback_violation is callback_error:
                runtime.ffi_callback_violation = None
            raise callback_error

    if error_mapping is not None:
        assert isinstance(error_mapping, FfiErrorMapping)
        comparison = error_mapping.comparison
        if int(result) == result and _COMPARISONS[comparison](
            int(result), error_mapping.code
        ):
            raise StdLibError(
                error_mapping.kind,
                f"C function '{symbol}' failed with error code {result} "
                f"(mapped condition: {format_descriptor(return_descriptor)} "
                f"{comparison} {error_mapping.code}).",
                "ffi-error",
                value=int(result),
            )
    if errno_mapping is not None:
        assert isinstance(errno_mapping, FfiErrorMapping)
        comparison = errno_mapping.comparison
        if _COMPARISONS[comparison](
            native_errno, errno_mapping.code
        ):
            raise StdLibError(
                errno_mapping.kind,
                f"C function '{symbol}' failed with errno {native_errno} "
                f"(mapped condition: errno {comparison} "
                f"{errno_mapping.code}).",
                "ffi-error",
                value=native_errno,
            )

    for action in post_actions:
        action()

    if destination is None:
        return
    assert destination_type is not None
    if isinstance(return_descriptor, Scalar):
        converted = _ctypes_scalar_value(return_descriptor, result)
    elif isinstance(return_descriptor, CString):
        if result is None:
            raise ValueError(
                f"C function '{symbol}' returned a null cstring."
            )
        try:
            converted = bytes(result).decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"C function '{symbol}' returned invalid UTF-8: {error}"
            ) from error
    elif isinstance(return_descriptor, Struct):
        assert isinstance(return_meta, _StructLayout)
        converted = _ctypes_to_record(return_meta, result, runtime)
    elif isinstance(return_descriptor, Ownership):
        address = result if isinstance(result, int) else None
        if address is None and result is not None:
            address = int(result)
        if not address:
            raise ValueError(
                f"C function '{symbol}' returned a null owned pointer."
            )
        converted = FfiPointer(
            address=int(address),
            pointee=format_descriptor(return_descriptor.target.target),
            origin=symbol,
        )
    else:
        raise ValueError(
            f"Unsupported C return type '{format_descriptor(return_descriptor)}'."
        )
    runtime.update_var(destination, destination_type, converted)


def _abi_argtype(descriptor: Descriptor, runtime: Runtime) -> Any:
    if isinstance(descriptor, Scalar):
        return scalar_ctypes(descriptor.name)
    if isinstance(descriptor, CString):
        return ctypes.c_char_p
    if isinstance(descriptor, Struct):
        return _struct_layout(runtime, descriptor.name).ctype
    if isinstance(descriptor, FixedArray):
        element = descriptor.element
        if isinstance(element, Scalar):
            ctype = scalar_ctypes(element.name)
        elif isinstance(element, Struct):
            ctype = _struct_layout(runtime, element.name).ctype
        else:
            raise ValueError(
                f"Unsupported fixed array element type "
                f"'{format_descriptor(element)}'."
            )
        return ctypes.POINTER(ctype)
    if isinstance(descriptor, Ownership):
        argtype, _cast = _pointer_ctype(descriptor.target, runtime)
        return argtype
    if isinstance(descriptor, Out):
        target = descriptor.target
        if isinstance(target, Scalar):
            return ctypes.POINTER(scalar_ctypes(target.name))
        if isinstance(target, Struct):
            return ctypes.POINTER(
                _struct_layout(runtime, target.name).ctype
            )
        if isinstance(target, FixedArray):
            element = target.element
            if isinstance(element, Scalar):
                ctype = scalar_ctypes(element.name)
            elif isinstance(element, Struct):
                ctype = _struct_layout(runtime, element.name).ctype
            else:
                raise ValueError(
                    f"Unsupported fixed array element type "
                    f"'{format_descriptor(element)}'."
                )
            return ctypes.POINTER(ctype)
        if isinstance(target, CString):
            return ctypes.POINTER(ctypes.c_char_p)
        if isinstance(target, Pointer):
            inner_argtype, _cast = _pointer_ctype(target, runtime)
            return ctypes.POINTER(inner_argtype)
        if isinstance(target, Ownership):
            inner_argtype, _cast = _pointer_ctype(target.target, runtime)
            return ctypes.POINTER(inner_argtype)
        raise ValueError(
            f"Unsupported out<...> target '{format_descriptor(target)}'."
        )
    if isinstance(descriptor, Callback):
        restype, argtypes, _ = _callback_ctypes(descriptor)
        return ctypes.CFUNCTYPE(restype, *argtypes)
    raise ValueError(
        f"Unsupported C argument type '{format_descriptor(descriptor)}'."
    )


def _abi_restype(descriptor: Descriptor, runtime: Runtime) -> Any:
    if isinstance(descriptor, Void):
        return None
    if isinstance(descriptor, Scalar):
        return scalar_ctypes(descriptor.name)
    if isinstance(descriptor, CString):
        return ctypes.c_char_p
    if isinstance(descriptor, Struct):
        return _struct_layout(runtime, descriptor.name).ctype
    if isinstance(descriptor, Ownership):
        return ctypes.c_void_p
    raise ValueError(
        f"Unsupported C return type '{format_descriptor(descriptor)}'."
    )


def _collect_layouts(
    descriptor: Descriptor,
    runtime: Runtime,
    found: dict[str, _StructLayout],
) -> None:
    if isinstance(descriptor, Struct):
        def add(layout: _StructLayout) -> None:
            found.setdefault(layout.name, layout)
            for _field, _field_desc, _ctype, nested in layout.fields:
                if nested is not None:
                    add(nested)

        add(_struct_layout(runtime, descriptor.name))
        return
    if isinstance(descriptor, (Pointer, Ownership, Out)):
        _collect_layouts(descriptor.target, runtime, found)
        return
    if isinstance(descriptor, FixedArray):
        _collect_layouts(descriptor.element, runtime, found)
        return
    if isinstance(descriptor, Callback):
        _collect_layouts(descriptor.result, runtime, found)
        for parameter in descriptor.parameters:
            _collect_layouts(parameter, runtime, found)


def _execute_abi(
    parts: list[str],
    runtime: Runtime,
    source_name: str,
) -> None:
    _validate_host_abi()
    signature: FfiAbiSignature = parse_abi_signature(parts)
    return_descriptor = signature.return_descriptor
    arguments = list(signature.arguments)
    destination = signature.destination
    if destination is not None:
        target = runtime.require_var(destination)
        if target["type"] != "dict":
            raise TypeError(
                "FFI ABI validation destination must be a YubaLANG dict "
                f"variable, not '{target['type']}'."
            )

    layouts: dict[str, _StructLayout] = {}
    _collect_layouts(return_descriptor, runtime, layouts)
    for descriptor in arguments:
        _collect_layouts(descriptor, runtime, layouts)

    library_name = _require_library_name(signature.library_token, runtime)
    library_path = _library_path(library_name, source_name)
    library = _load_library(library_path, runtime)
    symbol = signature.symbol
    function = _find_symbol(library, library_path, symbol)
    try:
        function.argtypes = [
            _abi_argtype(descriptor, runtime) for descriptor in arguments
        ]
        function.restype = _abi_restype(return_descriptor, runtime)
    except (TypeError, ValueError) as error:
        raise ValueError(
            f"Unsupported FFI signature for C function '{symbol}': {error}"
        ) from error

    info: dict[str, Any] = {
        "platform": sys.platform,
        "machine": platform.machine(),
        "pointer_bits": ctypes.sizeof(ctypes.c_void_p) * 8,
        "endianness": sys.byteorder,
        "calling_convention": signature.calling_convention,
        "valid": True,
        "library": str(library_path),
        "symbol": symbol,
        "return_type": format_descriptor(return_descriptor),
        "argument_types": [
            format_descriptor(descriptor) for descriptor in arguments
        ],
        "variadic": signature.variadic,
        "struct_layouts": {
            name: _struct_layout_info(layout)
            for name, layout in sorted(layouts.items())
        },
    }
    if destination is not None:
        runtime.update_var(destination, "dict", info)


def execute_ffi(parts: list[str], runtime: Runtime, source_name: str) -> None:
    if len(parts) < 5 or parts[1] not in ("call", "abi"):
        raise SyntaxError(f"{CALL_USAGE} Or: {ABI_USAGE}")
    violation = runtime.ffi_callback_violation
    if violation is not None:
        runtime.ffi_callback_violation = None
        raise violation
    if parts[1] == "call":
        _execute_call(parts, runtime, source_name)
        return
    _execute_abi(parts, runtime, source_name)
