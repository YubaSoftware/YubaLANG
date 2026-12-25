"""Type descriptors for YubaLANG's explicit C ABI bridge.

FFI descriptors are written as one whitespace-free token, for example
``i32``, ``borrow<ptr<struct<Point>>>``, ``out<i64>``, ``array<u8,16>``, or
``callback<i32(i32,i32)>``.  The parser here is intentionally independent of
ctypes so the static checker and diagnostics can share it without loading
native libraries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .error_values import ERROR_KINDS
from .type_system import parse_type


SCALAR_NAMES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "u8",
        "u16",
        "u32",
        "u64",
        "f32",
        "f64",
        "bool",
        "size_t",
        "usize",
        "isize",
    }
)
INTEGER_SCALAR_NAMES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "u8",
        "u16",
        "u32",
        "u64",
        "size_t",
        "usize",
        "isize",
    }
)
FLOAT_SCALAR_NAMES = frozenset({"f32", "f64"})
_OWNERSHIP_NAMES = frozenset({"borrow", "mut", "owned"})


@dataclass(frozen=True)
class Scalar:
    name: str


@dataclass(frozen=True)
class Void:
    pass


@dataclass(frozen=True)
class CString:
    pass


@dataclass(frozen=True)
class Pointer:
    target: "Descriptor"


@dataclass(frozen=True)
class Ownership:
    kind: str
    target: Pointer


@dataclass(frozen=True)
class Out:
    target: "Descriptor"


@dataclass(frozen=True)
class FixedArray:
    element: "Descriptor"
    count: int


@dataclass(frozen=True)
class Struct:
    name: str


@dataclass(frozen=True)
class Callback:
    result: "Descriptor"
    parameters: tuple["Descriptor", ...]


Descriptor = (
    Scalar
    | Void
    | CString
    | Pointer
    | Ownership
    | Out
    | FixedArray
    | Struct
    | Callback
)


class DescriptorSyntaxError(ValueError):
    """A descriptor token is malformed or uses an unsupported C type."""


def _supported_summary() -> str:
    return (
        "Use a scalar (i8, i16, i32, i64, u8, u16, u32, u64, f32, f64, "
        "bool, size_t, isize, usize), void, cstring, ptr<T>, "
        "borrow<ptr<T>>, mut<ptr<T>>, owned<ptr<T>>, out<T>, array<T,N>, "
        "struct<RecordName>, or callback<ret(arg,...)>."
    )


class _DescriptorParser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.index = 0

    def _identifier(self) -> str:
        start = self.index
        if self.index >= len(self.source):
            raise DescriptorSyntaxError(
                f"Expected a C type near the end of '{self.source}'. "
                f"{_supported_summary()}"
            )
        if not (self.source[self.index].isalpha() or self.source[self.index] == "_"):
            raise DescriptorSyntaxError(
                f"Invalid C type syntax near '{self.source[self.index:]}' in "
                f"'{self.source}'. {_supported_summary()}"
            )
        while self.index < len(self.source) and (
            self.source[self.index].isalnum() or self.source[self.index] == "_"
        ):
            self.index += 1
        return self.source[start:self.index]

    def _expect(self, character: str) -> None:
        if self.index >= len(self.source) or self.source[self.index] != character:
            found = self.source[self.index] if self.index < len(self.source) else "end"
            raise DescriptorSyntaxError(
                f"Expected '{character}' near '{found}' in C type "
                f"'{self.source}'."
            )
        self.index += 1

    def _peek(self) -> str:
        if self.index >= len(self.source):
            return ""
        return self.source[self.index]

    def parse(self) -> Descriptor:
        descriptor = self._parse_type()
        if self.index != len(self.source):
            raise DescriptorSyntaxError(
                f"Unexpected '{self.source[self.index:]}' after C type "
                f"'{self.source[:self.index]}'."
            )
        return descriptor

    def _parse_type(self) -> Descriptor:
        name = self._identifier()
        if self._peek() == "<":
            self.index += 1
            if name == "ptr":
                target = self._parse_type()
                self._expect(">")
                return Pointer(target)
            if name in _OWNERSHIP_NAMES:
                target = self._parse_type()
                self._expect(">")
                if not isinstance(target, Pointer):
                    raise DescriptorSyntaxError(
                        f"Ownership annotation '{name}<...>' requires a "
                        f"pointer type, for example {name}<ptr<i32>>."
                    )
                return Ownership(name, target)
            if name == "out":
                target = self._parse_type()
                self._expect(">")
                return Out(target)
            if name == "array":
                element = self._parse_type()
                self._expect(",")
                start = self.index
                while self.index < len(self.source) and self.source[self.index].isdigit():
                    self.index += 1
                if start == self.index:
                    raise DescriptorSyntaxError(
                        "Fixed array types require an integer element count: "
                        f"array<T,N>, got '{self.source}'."
                    )
                count = int(self.source[start:self.index])
                if count < 1:
                    raise DescriptorSyntaxError(
                        f"Fixed array element count must be positive in "
                        f"'{self.source}'."
                    )
                self._expect(">")
                return FixedArray(element, count)
            if name == "struct":
                record_name = self._identifier()
                self._expect(">")
                return Struct(record_name)
            if name == "callback":
                result = self._parse_type()
                self._expect("(")
                parameters: list[Descriptor] = []
                if self._peek() != ")":
                    parameters.append(self._parse_type())
                    while self._peek() == ",":
                        self.index += 1
                        parameters.append(self._parse_type())
                self._expect(")")
                self._expect(">")
                return Callback(result, tuple(parameters))
            raise DescriptorSyntaxError(
                f"Unsupported C type constructor '{name}<...>'. "
                f"{_supported_summary()}"
            )
        if name in SCALAR_NAMES:
            return Scalar(name)
        if name == "void":
            return Void()
        if name == "cstring":
            return CString()
        if name in ("ptr",) or name in _OWNERSHIP_NAMES or name in ("out", "array", "struct", "callback"):
            raise DescriptorSyntaxError(
                f"C type '{name}' requires '<...>' type arguments; write "
                f"'{name}<...>'."
            )
        raise DescriptorSyntaxError(
            f"Unsupported C type '{name}'. {_supported_summary()}"
        )


def parse_descriptor(source: str) -> Descriptor:
    if not source:
        raise DescriptorSyntaxError(
            f"Missing C type. {_supported_summary()}"
        )
    return _DescriptorParser(source).parse()


def format_descriptor(descriptor: Descriptor) -> str:
    if isinstance(descriptor, Scalar):
        return descriptor.name
    if isinstance(descriptor, Void):
        return "void"
    if isinstance(descriptor, CString):
        return "cstring"
    if isinstance(descriptor, Pointer):
        return f"ptr<{format_descriptor(descriptor.target)}>"
    if isinstance(descriptor, Ownership):
        return f"{descriptor.kind}<{format_descriptor(descriptor.target)}>"
    if isinstance(descriptor, Out):
        return f"out<{format_descriptor(descriptor.target)}>"
    if isinstance(descriptor, FixedArray):
        return f"array<{format_descriptor(descriptor.element)},{descriptor.count}>"
    if isinstance(descriptor, Struct):
        return f"struct<{descriptor.name}>"
    if isinstance(descriptor, Callback):
        parameters = ",".join(
            format_descriptor(parameter) for parameter in descriptor.parameters
        )
        return f"callback<{format_descriptor(descriptor.result)}({parameters})>"
    raise TypeError(f"Unknown FFI descriptor: {descriptor!r}")


def validate_return_descriptor(descriptor: Descriptor) -> None:
    """Reject return types the bridge cannot represent safely."""
    if isinstance(descriptor, (Scalar, Void, CString, Struct)):
        return
    if isinstance(descriptor, Ownership):
        if descriptor.kind != "owned":
            raise ValueError(
                f"C return type '{format_descriptor(descriptor)}' is invalid: "
                "borrowed and mutable pointers cannot be returned across the "
                "FFI boundary. Return cstring, a by-value struct, or "
                "owned<ptr<T>> and release it explicitly."
            )
        validate_pointer_target(descriptor.target.target)
        return
    if isinstance(descriptor, Out):
        raise ValueError(
            f"C return type '{format_descriptor(descriptor)}' is invalid: "
            "out<T> is an argument-only descriptor. Use -> <destination> for "
            "the return value or out<T> for an output parameter."
        )
    if isinstance(descriptor, FixedArray):
        raise ValueError(
            f"C return type '{format_descriptor(descriptor)}' is invalid: C "
            "functions cannot return fixed arrays by value. Use out<array<T,N>>, "
            "struct<RecordName>, or owned<ptr<array<T,N>>>."
        )
    if isinstance(descriptor, Callback):
        raise ValueError(
            f"C return type '{format_descriptor(descriptor)}' is invalid: "
            "callbacks are argument-only in FFI v2. C functions cannot return "
            "a callback pointer."
        )
    if isinstance(descriptor, Pointer):
        raise ValueError(
            f"C return type '{format_descriptor(descriptor)}' must declare "
            "ownership explicitly. Use owned<ptr<T>> for a returned heap "
            "pointer or cstring for a NUL-terminated UTF-8 string."
        )
    raise ValueError(
        f"Unsupported C return type '{format_descriptor(descriptor)}'."
    )


def validate_pointer_target(target: Descriptor) -> None:
    if isinstance(target, (Scalar, Struct, FixedArray, Void)):
        return
    if isinstance(target, CString):
        # ``ptr<cstring>`` is the C ``char **`` shape.  It is only usable
        # through pointer handles or output parameters because YubaLANG does
        # not expose raw addresses.
        return
    if isinstance(target, Pointer):
        validate_pointer_target(target.target)
        return
    if isinstance(target, (Out, Ownership, Callback)):
        raise ValueError(
            f"Pointer target '{format_descriptor(target)}' is not supported. "
            "Pointers may target scalars, cstring, struct<RecordName>, "
            "array<T,N>, void, or another ptr<T>."
        )
    raise ValueError(
        f"Unsupported pointer target '{format_descriptor(target)}'."
    )


def validate_variadic_descriptor(descriptor: Descriptor) -> None:
    """Validate a per-call variadic argument descriptor."""
    if isinstance(descriptor, (Scalar, CString)):
        return
    if isinstance(descriptor, Ownership):
        if not isinstance(descriptor.target, Pointer):
            raise ValueError(
                f"Ownership annotation '{format_descriptor(descriptor)}' "
                "requires a pointer target."
            )
        validate_pointer_target(descriptor.target.target)
        return
    if isinstance(descriptor, Pointer):
        raise ValueError(
            f"Raw pointer variadic argument type "
            f"'{format_descriptor(descriptor)}' must declare ownership "
            "explicitly. Use borrow<ptr<T>>, mut<ptr<T>>, or owned<ptr<T>>."
        )
    if isinstance(descriptor, Struct):
        raise ValueError(
            f"C variadic arguments cannot pass '{format_descriptor(descriptor)}' "
            "by value portably; pass a borrow<ptr<...>> pointer or use a "
            "fixed argument before 'varargs'."
        )
    if isinstance(descriptor, (FixedArray, Out, Callback, Void)):
        raise ValueError(
            f"Variadic C argument type '{format_descriptor(descriptor)}' is "
            "not supported. Variadic arguments may be scalars, bool, size_t, "
            "cstring, or ownership-annotated pointers."
        )
    raise ValueError(
        f"Unsupported variadic C argument type "
        f"'{format_descriptor(descriptor)}'."
    )


def validate_argument_descriptor(descriptor: Descriptor) -> None:
    """Validate an argument descriptor before any native call is attempted."""
    if isinstance(descriptor, Scalar):
        return
    if isinstance(descriptor, CString):
        return
    if isinstance(descriptor, Struct):
        return
    if isinstance(descriptor, Void):
        raise ValueError(
            "C argument type 'void' is invalid; only C return types may be void."
        )
    if isinstance(descriptor, FixedArray):
        if isinstance(descriptor.element, (Scalar, Struct)):
            return
        if isinstance(descriptor.element, FixedArray):
            raise ValueError(
                "Nested fixed arrays are not supported in FFI v2; pass a "
                "one-dimensional array<T,N> or out<array<T,N>>."
            )
        raise ValueError(
            f"Fixed array element type '{format_descriptor(descriptor.element)}' "
            "is not C-compatible. Use a scalar, bool, or struct<RecordName>."
        )
    if isinstance(descriptor, Ownership):
        if not isinstance(descriptor.target, Pointer):
            raise ValueError(
                f"Ownership annotation '{format_descriptor(descriptor)}' "
                "requires a pointer target."
            )
        validate_pointer_target(descriptor.target.target)
        return
    if isinstance(descriptor, Out):
        target = descriptor.target
        if isinstance(target, Scalar):
            return
        if isinstance(target, Struct):
            return
        if isinstance(target, FixedArray):
            if not isinstance(target.element, (Scalar, Struct)):
                raise ValueError(
                    f"out<...> fixed array element type "
                    f"'{format_descriptor(target.element)}' is not C-compatible."
                )
            return
        if isinstance(target, CString):
            # The native call writes a char * into a temporary slot; the
            # bridge decodes it into an immutable YubaLANG string variable.
            return
        if isinstance(target, Pointer):
            validate_pointer_target(target.target)
            return
        if isinstance(target, Ownership):
            if target.kind != "owned":
                raise ValueError(
                    f"Argument type '{format_descriptor(descriptor)}' is not "
                    "supported. Output pointer ownership uses out<owned<ptr<T>>> "
                    "when native code transfers an owned pointer."
                )
            validate_pointer_target(target.target.target)
            return
        raise ValueError(
            f"Argument type '{format_descriptor(descriptor)}' is not "
            "supported. out<T> accepts scalars, cstring, fixed arrays, "
            "struct<RecordName>, ptr<T>, or owned<ptr<T>>."
        )
    if isinstance(descriptor, Callback):
        if not isinstance(descriptor.result, (Void, Scalar)):
            raise ValueError(
                f"Callback return type "
                f"'{format_descriptor(descriptor.result)}' is not supported. "
                "Callbacks may return void, scalars, bool, or size_t. cstring "
                "and struct callback returns are rejected because their "
                "lifetime or ABI marshalling is unsafe."
            )
        for parameter in descriptor.parameters:
            if isinstance(parameter, (Scalar, CString)):
                continue
            raise ValueError(
                f"Callback parameter type '{format_descriptor(parameter)}' "
                "is not supported. Callback parameters may be scalars, bool, "
                "size_t, or cstring."
            )
        return
    if isinstance(descriptor, Pointer):
        raise ValueError(
            f"Raw pointer argument type '{format_descriptor(descriptor)}' "
            "must declare ownership explicitly. Use borrow<ptr<T>>, "
            "mut<ptr<T>>, or owned<ptr<T>>."
        )
    raise ValueError(
        f"Unsupported C argument type '{format_descriptor(descriptor)}'."
    )


def ffi_result_type(token: str) -> str | None:
    """Return the YubaLANG destination type for a validated return descriptor."""
    descriptor = parse_descriptor(token)
    validate_return_descriptor(descriptor)
    return ffi_descriptor_result_type(descriptor)


def ffi_descriptor_result_type(descriptor: Descriptor) -> str | None:
    """Return the YubaLANG destination type for a parsed return descriptor."""
    return _yubalang_type(descriptor)


def _yubalang_type(descriptor: Descriptor) -> str | None:
    if isinstance(descriptor, Void):
        return None
    if isinstance(descriptor, Scalar):
        if descriptor.name in FLOAT_SCALAR_NAMES:
            return "float"
        if descriptor.name == "bool":
            return "bool"
        return "int"
    if isinstance(descriptor, CString):
        return "string"
    if isinstance(descriptor, Struct):
        return descriptor.name
    if isinstance(descriptor, Ownership):
        if descriptor.kind == "owned":
            return "pointer"
        return None
    return None


CALL_USAGE = (
    "Usage: ffi call <library> <symbol> <return-type> "
    "[<argument-type> <value> ...] [varargs <type> <value> ...] "
    "[-> <destination>] [calling=cdecl] "
    "[error <kind> <comparison> <code>] "
    "[error errno <kind> <comparison> <code>]"
)
ABI_USAGE = (
    "Usage: ffi abi <library> <symbol> <return-type> "
    "[<argument-type> ...] [varargs] [-> <dict-destination>] [calling=cdecl]"
)
_ERROR_COMPARISONS = frozenset({"=", "==", "!=", "<", "<=", ">", ">="})
_CALLING_CONVENTIONS = frozenset({"cdecl"})


@dataclass(frozen=True)
class FfiErrorMapping:
    kind: str
    comparison: str
    code: int


@dataclass(frozen=True)
class FfiCallSignature:
    library_token: str
    symbol: str
    return_descriptor: Descriptor
    arguments: tuple[tuple[Descriptor, str], ...]
    destination: str | None
    destination_type: str | None
    calling_convention: str
    error_mapping: FfiErrorMapping | None
    variadic_arguments: tuple[tuple[Descriptor, str], ...] = ()
    errno_mapping: FfiErrorMapping | None = None


@dataclass(frozen=True)
class FfiAbiSignature:
    library_token: str
    symbol: str
    return_descriptor: Descriptor
    arguments: tuple[Descriptor, ...]
    destination: str | None
    calling_convention: str
    variadic: bool = False


def validate_calling_convention(value: str) -> str:
    normalized = value.strip().lower()
    if normalized and normalized not in _CALLING_CONVENTIONS:
        raise ValueError(
            f"Unsupported calling convention '{value}'. YubaLANG FFI v2 "
            "supports the platform C cdecl convention only (calling=cdecl). "
            "On 32-bit Windows, export stdcall shims as cdecl or wrap them "
            "in a cdecl library function; 64-bit Windows uses the unified "
            "register convention."
        )
    return "cdecl"


def _parse_return_descriptor(token: str) -> Descriptor:
    try:
        descriptor = parse_descriptor(token)
    except DescriptorSyntaxError as error:
        raise ValueError(f"Invalid C return type: {error}") from error
    validate_return_descriptor(descriptor)
    return descriptor


def _parse_argument_descriptor(token: str) -> Descriptor:
    try:
        descriptor = parse_descriptor(token)
    except DescriptorSyntaxError as error:
        raise ValueError(
            f"Invalid C argument type '{token}': {error}"
        ) from error
    validate_argument_descriptor(descriptor)
    return descriptor


def _parse_variadic_descriptor(token: str) -> Descriptor:
    try:
        descriptor = parse_descriptor(token)
    except DescriptorSyntaxError as error:
        raise ValueError(
            f"Invalid variadic C argument type '{token}': {error}"
        ) from error
    validate_variadic_descriptor(descriptor)
    return descriptor


def _validate_error_condition(
    kind: str,
    comparison: str,
    code_token: str,
) -> FfiErrorMapping:
    if kind not in ERROR_KINDS or kind in ("any", "error"):
        allowed = ", ".join(
            sorted(item for item in ERROR_KINDS if item not in ("any", "error"))
        )
        raise ValueError(
            f"Unknown FFI error kind '{kind}'. Use one of: {allowed}."
        )
    if comparison not in _ERROR_COMPARISONS:
        raise ValueError(
            f"Unsupported FFI error comparison '{comparison}'. "
            "Use =, ==, !=, <, <=, >, or >=."
        )
    try:
        code = int(code_token, 0)
    except ValueError as error:
        raise ValueError(
            f"FFI error mapping code '{code_token}' must be an integer literal."
        ) from error
    normalized = "=" if comparison == "==" else comparison
    return FfiErrorMapping(kind, normalized, code)


def _parse_error_mapping(parts: list[str], index: int) -> tuple[FfiErrorMapping, int]:
    if index + 3 >= len(parts):
        raise SyntaxError(
            "FFI error mapping uses 'error <kind> <comparison> <code>'."
        )
    kind, comparison, code_token = parts[index + 1:index + 4]
    if kind == "errno":
        raise SyntaxError(
            "FFI errno mapping uses "
            "'error errno <kind> <comparison> <code>'."
        )
    if kind in _ERROR_COMPARISONS:
        allowed = ", ".join(
            sorted(item for item in ERROR_KINDS if item not in ("any", "error"))
        )
        raise ValueError(
            f"Unknown FFI error kind '{kind}'. Use one of: {allowed}."
        )
    return _validate_error_condition(kind, comparison, code_token), index + 4


def _parse_errno_mapping(parts: list[str], index: int) -> tuple[FfiErrorMapping, int]:
    if index + 4 >= len(parts):
        raise SyntaxError(
            "FFI errno mapping uses "
            "'error errno <kind> <comparison> <code>'."
        )
    kind, comparison, code_token = parts[index + 2:index + 5]
    if kind in _ERROR_COMPARISONS or kind == "errno":
        raise SyntaxError(
            "FFI errno mapping uses 'error errno <kind> <comparison> <code>'."
        )
    return _validate_error_condition(kind, comparison, code_token), index + 5


def parse_call_signature(parts: list[str]) -> FfiCallSignature:
    """Parse and validate a complete ``ffi call`` command without native I/O."""
    if len(parts) < 5 or parts[0] != "ffi" or parts[1] != "call":
        raise SyntaxError(f"{CALL_USAGE} Or: {ABI_USAGE}")
    library_token = parts[2]
    symbol = parts[3]
    return_descriptor = _parse_return_descriptor(parts[4])
    arguments: list[tuple[Descriptor, str]] = []
    variadic_arguments: list[tuple[Descriptor, str]] = []
    variadic = False
    destination: str | None = None
    calling: str | None = None
    error_mapping: FfiErrorMapping | None = None
    errno_mapping: FfiErrorMapping | None = None
    index = 5
    while index < len(parts):
        token = parts[index]
        if token == "->":
            if destination is not None:
                raise SyntaxError(
                    "FFI call may have only one '-> <destination>'."
                )
            if index + 1 >= len(parts):
                raise SyntaxError("C return destination must follow '->'.")
            destination = parts[index + 1]
            if not destination.isidentifier():
                raise TypeError(
                    "C return destination must be a YubaLANG variable name, "
                    f"not '{destination}'."
                )
            index += 2
            continue
        if token.startswith("calling="):
            if calling is not None:
                raise SyntaxError(
                    "FFI call specifies calling convention more than once."
                )
            calling = token.split("=", 1)[1]
            index += 1
            continue
        if token == "error":
            if index + 1 < len(parts) and parts[index + 1] == "errno":
                if errno_mapping is not None:
                    raise SyntaxError(
                        "FFI call specifies errno error mapping more than once."
                    )
                errno_mapping, index = _parse_errno_mapping(parts, index)
                continue
            if error_mapping is not None:
                raise SyntaxError(
                    "FFI call specifies error mapping more than once."
                )
            error_mapping, index = _parse_error_mapping(parts, index)
            continue
        if token.startswith("error="):
            raise SyntaxError(
                "FFI error mapping uses 'error <kind> <comparison> <code>' "
                "with spaces, not 'error=...'."
            )
        if token == "varargs":
            if variadic:
                raise SyntaxError(
                    "FFI call specifies 'varargs' more than once."
                )
            variadic = True
            index += 1
            continue
        if index + 1 >= len(parts):
            kind = "variadic C" if variadic else "C"
            raise SyntaxError(
                f"{kind} argument type '{token}' requires a value; arguments "
                "use <argument-type> <value> pairs."
            )
        descriptor = (
            _parse_variadic_descriptor(token)
            if variadic
            else _parse_argument_descriptor(token)
        )
        value_token = parts[index + 1]
        if value_token == "->" or value_token in ("error", "varargs") or value_token.startswith(
            ("calling=", "error=")
        ):
            raise SyntaxError(
                f"C argument type '{token}' requires a value before "
                f"'{value_token}'."
            )
        if variadic:
            variadic_arguments.append((descriptor, value_token))
        else:
            arguments.append((descriptor, value_token))
        index += 2

    if variadic and not variadic_arguments:
        raise SyntaxError(
            "FFI 'varargs' requires at least one '<argument-type> <value>' "
            "pair after it."
        )
    convention = validate_calling_convention(calling if calling is not None else "")
    is_void = isinstance(return_descriptor, Void)
    if is_void and destination is not None:
        raise SyntaxError("C void functions do not have a return destination.")
    if not is_void and destination is None:
        raise SyntaxError("Non-void C functions require '-> <destination>'.")
    if error_mapping is not None and not (
        isinstance(return_descriptor, Scalar)
        and return_descriptor.name in INTEGER_SCALAR_NAMES
    ):
        raise ValueError(
            "FFI error mapping requires an integer C return type, not "
            f"'{format_descriptor(return_descriptor)}'."
        )
    destination_type = _yubalang_type(return_descriptor)
    return FfiCallSignature(
        library_token=library_token,
        symbol=symbol,
        return_descriptor=return_descriptor,
        arguments=tuple(arguments),
        destination=destination,
        destination_type=destination_type,
        calling_convention=convention,
        error_mapping=error_mapping,
        variadic_arguments=tuple(variadic_arguments),
        errno_mapping=errno_mapping,
    )


def parse_abi_signature(parts: list[str]) -> FfiAbiSignature:
    """Parse and validate a complete ``ffi abi`` description."""
    if len(parts) < 5 or parts[0] != "ffi" or parts[1] != "abi":
        raise SyntaxError(f"{ABI_USAGE} Or: {CALL_USAGE}")
    return_descriptor = _parse_return_descriptor(parts[4])
    arguments: list[Descriptor] = []
    destination: str | None = None
    calling: str | None = None
    variadic = False
    index = 5
    while index < len(parts):
        token = parts[index]
        if token == "->":
            if destination is not None:
                raise SyntaxError(
                    "FFI ABI validation may have only one destination."
                )
            if index + 1 >= len(parts):
                raise SyntaxError(
                    "FFI ABI validation destination must follow '->'."
                )
            destination = parts[index + 1]
            if not destination.isidentifier():
                raise TypeError(
                    "FFI ABI validation destination must be a YubaLANG "
                    f"variable name, not '{destination}'."
                )
            index += 2
            continue
        if token.startswith("calling="):
            if calling is not None:
                raise SyntaxError(
                    "FFI ABI validation specifies calling convention more "
                    "than once."
                )
            calling = token.split("=", 1)[1]
            index += 1
            continue
        if token == "error" or token.startswith("error="):
            raise SyntaxError(
                "ffi abi validates a native signature and does not accept "
                "error mappings; place 'error <kind> <comparison> <code>' "
                "on the corresponding ffi call."
            )
        if token == "varargs":
            if variadic:
                raise SyntaxError(
                    "ffi abi validation specifies 'varargs' more than once."
                )
            variadic = True
            index += 1
            continue
        if variadic:
            raise SyntaxError(
                "FFI ABI 'varargs' must follow the fixed argument "
                "descriptors and precede '->' or 'calling=cdecl'."
            )
        arguments.append(_parse_argument_descriptor(token))
        index += 1
    convention = validate_calling_convention(calling if calling is not None else "")
    return FfiAbiSignature(
        library_token=parts[2],
        symbol=parts[3],
        return_descriptor=return_descriptor,
        arguments=tuple(arguments),
        destination=destination,
        calling_convention=convention,
        variadic=variadic,
    )


def iter_struct_names(descriptor: Descriptor) -> list[str]:
    """Collect every ``struct<Name>`` referenced by a descriptor."""
    found: list[str] = []

    def visit(item: Descriptor) -> None:
        if isinstance(item, Struct):
            if item.name not in found:
                found.append(item.name)
        elif isinstance(item, (Pointer, Ownership, Out)):
            visit(item.target)
        elif isinstance(item, FixedArray):
            visit(item.element)
        elif isinstance(item, Callback):
            visit(item.result)
            for parameter in item.parameters:
                visit(parameter)

    visit(descriptor)
    return found


def struct_record_errors(
    descriptors: list[Descriptor],
    record_types: Mapping[str, Mapping[str, str]],
) -> list[str]:
    """Return static problems with ``struct<Name>`` record mappings."""
    errors: list[str] = []

    def check(
        name: str,
        stack: tuple[str, ...] = (),
    ) -> None:
        if name in stack:
            chain = " -> ".join((*stack, name))
            message = (
                f"Recursive record '{name}' cannot be mapped to a C struct "
                f"({chain}); C structs cannot contain themselves by value."
            )
            if message not in errors:
                errors.append(message)
            return
        fields = record_types.get(name)
        if fields is None:
            message = (
                f"Unknown struct record '{name}'. Declare it with "
                f"'record define {name} ...' before using struct<{name}>."
            )
            if message not in errors:
                errors.append(message)
            return
        for field_name, field_type in fields.items():
            try:
                spec = parse_type(field_type)
            except ValueError:
                continue
            if spec.arguments or (
                spec.name not in ("int", "float", "bool")
                and spec.name not in record_types
            ):
                message = (
                    f"Record '{name}' field '{field_name}' has type "
                    f"'{field_type}', which is not C-compatible. C struct "
                    "records may contain int (mapped to int64_t), float "
                    "(mapped to double), bool, or another C-compatible record."
                )
                if message not in errors:
                    errors.append(message)
                continue
            if spec.name in record_types:
                check(spec.name, (*stack, name))

    for descriptor in descriptors:
        for name in iter_struct_names(descriptor):
            check(name)
    return errors


def descriptor_has_callback(descriptor: Descriptor) -> bool:
    if isinstance(descriptor, Callback):
        return True
    if isinstance(descriptor, (Pointer, Ownership, Out)):
        return descriptor_has_callback(descriptor.target)
    if isinstance(descriptor, FixedArray):
        return descriptor_has_callback(descriptor.element)
    return False
