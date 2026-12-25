# Calling C functions from YubaLANG

YubaLANG's FFI v2 bridge calls functions in local native libraries through
Python's `ctypes` and the host platform's native dynamic-library loader. The
1.4 narrow value-only command remains valid; FFI v2 adds explicit descriptors,
pointers, UTF-8 strings, arrays, records, callbacks, ownership annotations,
error-code mapping, and ABI validation.

```text
ffi call <library-path> <symbol> <return-type> [<argument-type> <value> ...]
         [-> <destination>] [calling=cdecl] [error <kind> <comparison> <code>]

ffi abi <library-path> <symbol> <return-type> [<argument-type> ...]
        [-> <dict-destination>] [calling=cdecl]
```

Each descriptor is one whitespace-free token. Paths may be quoted and are
resolved relative to the YubaLANG source file (or the current working directory
for an in-memory program). Libraries are loaded once per interpreter runtime and
stay loaded for that runtime's lifetime.

## Supported descriptors

| Descriptor | Meaning |
| --- | --- |
| `i8`, `i16`, `i32`, `i64` | Signed fixed-width C integers. |
| `u8`, `u16`, `u32`, `u64` | Unsigned fixed-width C integers. |
| `f32`, `f64` | IEEE-754 floating-point values; arguments must be finite. |
| `bool` | C `_Bool`/C++ `bool`-compatible boolean. |
| `size_t`, `usize`, `isize` | Native pointer-width unsigned/signed integer types. |
| `void` | Return type only. |
| `cstring` | NUL-terminated UTF-8 string. Inputs accept YubaLANG strings (and byte-like values); outputs produce a YubaLANG string. |
| `borrow<ptr<T>>` | Read-only borrowed pointer to `T`. |
| `mut<ptr<T>>` | Mutable borrowed pointer to `T`; YubaLANG storage is written back after the call. |
| `owned<ptr<T>>` | Owned pointer handle returned by C, or transferred to C by an argument. |
| `out<T>` | Output parameter for a scalar, `struct<Record>`, or `array<E,N>`. |
| `array<E,N>` | Fixed-size one-dimensional array of scalars or structs. |
| `struct<RecordName>` | A YubaLANG record mapped by value or by pointer to a C struct. |
| `callback<ret(arg,...)>` | A synchronous C callback function pointer argument. |

Descriptor arguments and return types are validated before a library is loaded
or a native function is called. Unsupported forms fail with an actionable
diagnostic instead of reaching `ctypes`: raw `ptr<T>`, nested pointers
(`ptr<ptr<T>>`), pointers to `cstring`, nested fixed arrays, `out<cstring>`,
callback returns of `cstring` or structs, callback parameters other than scalars
or `cstring`, borrowed or mutable pointer returns, fixed-array returns, and
callback returns from C are rejected. Error mappings require an integer return
type and callbacks are argument-only in FFI v2.

### Scalar arguments and destinations

Integer arguments are range-checked against the declared width; `f32` is narrowed
and checked for finiteness; `f64` and `f32` take finite numbers; and `bool` takes
a YubaLANG boolean. Integer and pointer-width scalar results require an `int`
destination, floating results require `float`, `bool` requires `bool`, and
`cstring` requires `string`. A non-void call requires `-> <destination>` naming
an existing compatible variable; `void` calls do not take a destination.

### Strings

`cstring` arguments accept a YubaLANG string or byte sequence and are encoded as
UTF-8 with a terminating NUL. Embedded NUL bytes are rejected before the call.
`cstring` returns are decoded as UTF-8; a null pointer or invalid UTF-8 is
reported as a YubaLANG runtime error. YubaLANG copies input strings into
temporary native memory and keeps that memory alive for the call; the C
function must not retain the pointer after returning. `cstring` pointers are
borrowed for the call and cannot be returned as borrowed pointers.

### Pointers, ownership, and borrowing

Every pointer argument must state ownership explicitly:

- `borrow<ptr<T>>` passes a borrowed view. The callee must treat it as
  read-only. For a YubaLANG scalar, struct, or list, the bridge materializes ABI
  storage for the call and does not copy changes back.
- `mut<ptr<T>>` passes a mutable borrowed view. For YubaLANG scalar, struct, or
  list storage, changes are copied back to the variable after a successful call.
  Constants are rejected before the call.
- `owned<ptr<T>>` is used for ownership transfer. A C function returning
  `owned<ptr<T>>` produces an opaque `pointer` value containing the address and
  pointee type. Passing that handle as `owned<ptr<T>>` consumes it: the handle is
  marked moved, cannot be used again, and cannot be transferred twice in one
  call. A null returned pointer is an error. Passing a non-handle YubaLANG value
  as `owned<...>` is rejected because language storage cannot enter C ownership
  implicitly.

Pointer targets may be scalars, `struct<RecordName>`, `array<E,N>`, or `void`
(for opaque handles). Nested pointers and pointers to `cstring` are not
supported in v2. A borrowed or mutable handle never transfers ownership; only
the `owned` annotation moves it, and the bridge never implicitly frees C-allocated
memory. The caller must explicitly call the library's release/free function with
the handle.

There are no hidden pointer-handle copies: a handle is passed at its original
address, and a `bytearray` passed as `array<u8,N>` or `array<i8,N>` aliases the
bytearray storage directly through `from_buffer`, so native writes are visible
immediately. Scalar, struct, and list values cannot be aliased to Python
objects, so the bridge uses explicit ABI storage for them; `mut` and `out`
perform documented writeback after a successful call, while `borrow` does not.
`bytearray` aliases remain writable even under a `borrow` annotation, so the
callee must still honor the read-only contract.

### Fixed arrays

`array<E,N>` requires `N` to be a positive integer and accepts a YubaLANG list
or `bytearray` variable of exactly `N` elements. Lists are copied into ctypes
array storage and copied back after a successful call. A `bytearray` with an
element type of `u8` or `i8` is passed as a zero-copy alias. Nested fixed arrays
are unsupported. Arrays use the C element type's natural layout and alignment;
the C declaration must use the same element type and length.

### Structs

`struct<RecordName>` maps a non-generic YubaLANG record to a native struct:

| YubaLANG record field | C field used by the bridge |
| --- | --- |
| `int` | `int64_t` (`i64`) |
| `float` | `double` (`f64`) |
| `bool` | `bool` (`c_bool`) |
| Another C-compatible record | Nested struct by value |

Other field types, including strings, collections, generics, and pointers, are
rejected during static checking and runtime validation. Recursive records cannot
be mapped by value. Structs may be passed by value, through `borrow`/`mut`/`owned`
pointers, returned by value, and used with `out<struct<RecordName>>`. Pointer
storage for records is materialized in ctypes memory; `mut` and `out` copy the
resulting field values back to the record. `ffi abi` reports the exact computed
field offsets, sizes, and alignment on the current host.

### Out-parameters

`out<T>` accepts a mutable existing variable of type scalar, `struct<Record>` or
`array<E,N>`. The bridge passes a pointer to native output storage and writes
the returned value back after the call. Constants and mismatched variable types
are rejected before the native call. `out<cstring>` and pointer outputs through
`out<...>` are rejected because ownership would be ambiguous; return
`owned<ptr<T>>` with `-> <pointer-variable>` instead.

### Callbacks

A callback descriptor has the form `callback<ret(arg,...)>`, where parameters
may be scalars, `bool`, `size_t`, or `cstring`, and the return type may be
`void`, a scalar, `bool`, or `size_t`. Pass a YubaLANG function or lambda
variable. Arity is checked before the call, and async functions are rejected as
callbacks.

Callbacks have strict lifetime and thread rules:

- A callback pointer is valid only during the same-thread synchronous `ffi call`
  that received it. C code must not retain it or call it after the native
  function returns.
- C code must invoke callbacks on the same thread that made the `ffi call`.
  Invoking an escaped callback after the call returns, or invoking it from
  another thread, does not re-enter YubaLANG; it records an `ffi-error`
  contract violation and returns the callback's default zero/false value. The
  violation is raised after the active native call or at the next `ffi call`.
- An exception raised inside a callback is captured and re-raised as the
  YubaLANG error after the native call completes; later callback invocations in
  that call return default values while the error is pending.
- Callbacks cannot run inside async functions or tasks. Async functions cannot
  be passed as callbacks, a callback cannot invoke an async function, and a
  callback cannot return an async task. `ffi call` itself is blocking and is
  diagnosed in async functions as `blocking-call-in-async`.

These restrictions make callback execution synchronous and deterministic; never
use a callback to publish work to another thread or to retain a YubaLANG
function for later native use.

## Error-code mapping

Append `error <kind> <comparison> <code>` to an `ffi call`. `<kind>` must be a
registered YubaLANG error kind other than `any` or `error`; `<comparison>` is
one of `=`, `==`, `!=`, `<`, `<=`, `>`, or `>=`; `<code>` is an integer literal.
When the C function returns an integer matching the comparison against `<code>`,
YubaLANG raises a catchable error of that kind with diagnostic code
`ffi-error`, a message containing the native return value, and an error `value`
field containing the returned integer.

```hl
define var result: int = 0
try
    ffi call "libnative.so" read_value i32 error io != 0 -> result
catch io as problem
    getattr problem "code" code
    getattr problem "value" native_code
    text output code
    text output native_code
endtry
```

On a mapped error, the destination is not updated and `out`/`mut` writeback
actions are not applied. Mapping is evaluated after the native call and after
callback errors are surfaced. Native crash conditions, invalid pointers, and
ABI mismatches cannot be mapped; they are process-level risks.

## Calling convention and platform differences

`calling=cdecl` is accepted and is the default. Other calling conventions are
rejected with guidance: on 32-bit Windows, export an `stdcall` shim as `cdecl`
or wrap it in a cdecl library function; 64-bit Windows uses the unified Windows
x64 register convention.

The bridge supports Windows, Linux, and macOS through the host native loader.
The loaded library must match the running interpreter's operating system, CPU
architecture, pointer width, byte order, and calling convention. Typical names
are `.dll` on Windows, `.so` on Linux, and `.dylib` on macOS. C++ symbols must
be exported with C linkage (`extern "C"`). Variadic functions, `char16_t`/
`wchar_t` strings, and platform-specific ABI extensions are outside FFI v2.

`ffi abi` validates a signature against the host and stores a dictionary with
`platform`, `machine`, `pointer_bits`, `endianness`, `calling_convention`,
`valid`, `library`, `symbol`, `return_type`, `argument_types`, and
`struct_layouts`. Run it in a build/test step on each target platform where
possible; it configures `ctypes` argument/result metadata and reports computed
struct layouts before a program uses them for real data.

```hl
record define Point x:int y:int
define var info: dict = {}
ffi abi "libgeometry.so" scale_point struct<Point> struct<Point> -> info calling=cdecl
```

YubaLANG does not compile C code or cross-compile libraries. Libraries must be
built separately for each platform and architecture. The portable test suite
mocks the native loader on Windows, Linux, and macOS so the FFI v2 matrix runs
on every CI platform; when a C compiler is available it also builds and calls
the example library.

## Safety and crash risk

FFI calls execute native code in the same process with the interpreter's
privileges. YubaLANG can validate descriptors, ranges, variable types, pointer
handles, record layouts, and callbacks that Python can observe, but it cannot
make an untrusted library safe. A wrong C declaration, invalid pointer, freed
memory, buffer overrun, incorrect callback lifetime, or thread violation can
crash the process, corrupt memory, or silently produce wrong results. Call only
trusted libraries, match C declarations exactly, keep `ffi abi` metadata in sync
with headers, respect callback lifetime rules, and isolate untrusted native code
in a separate process.

## Safe wrapper pattern

Do not expose raw `ffi call` commands throughout a program. Put each native
library's declarations in a small YubaLANG wrapper module that:

1. Mirrors each C declaration once with explicit FFI v2 descriptors.
2. Hides raw handles behind named functions and makes ownership transfer and
   release explicit and idempotent where the C API allows it.
3. Checks lengths, element types, constants, and null handles before calling.
4. Maps library error codes to YubaLANG error kinds at the boundary.
5. Keeps callbacks local to a single synchronous call unless the C library
   explicitly documents a different lifetime (FFI v2 does not support retaining
   callbacks).
6. Tests the wrapper with `ffi abi` and the portable FFI v2 matrix.

```hl
func define counter_new -> pointer
    define var handle: pointer = none
    ffi call "libcounter.so" counter_new owned<ptr<void>> -> handle
    return handle
endfunc

func define counter_add handle:pointer amount:int -> int
    define var result: int = 0
    ffi call "libcounter.so" counter_add i32 borrow<ptr<void>> handle i32 amount -> result
    return result
endfunc

func define counter_free handle:pointer
    ffi call "libcounter.so" counter_free void owned<ptr<void>> handle
endfunc
```

This pattern is manual: YubaLANG 1.5 does not generate bindings from C headers.

## Migration from the 1.4 narrow bridge

Existing 1.4 programs that use `ffi call` with `i32`, `i64`, `f64`, `bool`, and
`void` continue to work without changes. Their argument/range checking,
destination type rules, library resolution, and error messages are preserved.
FFI v2 is additive: add pointer ownership annotations, `cstring`, arrays,
records, callbacks, and error mappings only where needed, and use `ffi abi` to
validate new signatures. Pointers, strings, structs, arrays, and ownership
transfer were previously rejected; code must now state ownership explicitly
rather than relying on an implicit pointer convention.

The [1.4 language reference](../1.4-docs.md) remains available until the 1.5
release documentation is finalized. Use this guide for current FFI v2 behavior
and the [master reference](../master-reference.md#native-c-interface) for the
consolidated reference.

## Non-C extension path

YubaLANG 1.5 evaluated two non-C extension directions:

- **WebAssembly:** portable and sandboxable, but requires embedding a WASM
  engine, defining a host import/memory ABI, and managing a second lifecycle and
  toolchain model; it does not replace direct access to existing native
  libraries.
- **Subprocess protocol:** a language-neutral JSON/line or binary protocol over
  stdin/stdout or IPC. It isolates crashes and platform differences, reuses the
  existing process and async standard-library foundations, and works without
  trusting in-process memory, at the cost of serialization and process lifecycle
  overhead.

**Recommendation:** keep the C ABI as the only in-process native extension
boundary for 1.5. Defer both WASM and a first-class extension protocol; if a
concrete non-C integration need appears, prefer a documented subprocess protocol
first and revisit an embedded WASM runtime only with measured deployment,
sandboxing, and tooling requirements. No non-C extension implementation or
automatic binding generation is part of Milestone 5.

## Example

[`examples/ffi_add.c`](../../examples/ffi_add.c) exports a function that adds two
32-bit integers. Compile it as a shared library using a C compiler:

```sh
cc -shared -fPIC examples/ffi_add.c -o examples/libnative_add.so
```

On macOS, use `-dynamiclib` instead of `-shared` and name the output
`examples/libnative_add.dylib`. On Windows with the Visual C compiler, run:

```powershell
cl /nologo /LD examples\ffi_add.c /link /OUT:examples\libnative_add.dll
```

Set the library filename in [`examples/ffi_add.yl`](../../examples/ffi_add.yl) to
the matching platform library, then run the program from the repository root.
It should print `42`. A C compiler is needed to build the library; the
YubaLANG runtime itself does not compile C code.
