# YubaLANG syntax and built-in cheat sheet

A compact reference for everyday YubaLANG syntax. For complete rules, see the
[1.4 language reference](../1.4-docs.md) and the
[master reference](../master-reference.md).

## Program shape

```hl
# One command per line. Indentation is readability only.
text output "Hello!"
define var count: int = 2
set count = count + 1
```

Strings use single or double quotes. Comments start with `#`. Use `###` for
documentation comments attached to the declaration on the next line.

## Variables and types

```hl
define var name: string = "Ada"
define const limit: int = 10
set name = "Grace"
convert limit to float
```

Built-in types: `int`, `float`, `string`, `bool`, `list`, `dict`, `set`,
`tuple`, `bytes`, `bytearray`, `pointer`, `iterator`, `file`, and `none`.
Annotations also support unions such as `int | none` and generics such as
`list[int]`.

## Expressions

```hl
define var total: int = 1 + 2 * 3
define var is_ready: bool = total > 5 and not false
define var label: string = f"total={total}"
define var doubled: list[int] = [value * 2 for value in [1, 2, 3]]
```

Operators include `+ - * / // % **`, comparisons, `and`, `or`, and `not`.
Indexing, slicing, attribute access, and expression calls such as
`add(1, 2)` are supported.

## Conditions and loops

```hl
if total > 3
    text output "large"
elseif total == 3
    text output "three"
else
    text output "small"
endif

loop for 3
    text output "tick"
endloop

loop while total > 0
    set total = total - 1
endloop

loop for item in [1, 2, 3]
    text output item
endloop
```

Use `break` and `continue` inside loops.

## Functions

```hl
func define add a b
    return a + b
endfunc

func define greet name: string -> string
    return f"Hello, {name}!"
endfunc

define var result: int = add(2, 3)
func call greet "Ada" -> message
```

Parameters may declare types, defaults (`a: int=1`), or variadic form (`*rest`).
Use `func private define` for module-private helpers.

## Records and enums

```hl
record define Point x:int y:int
record create Point origin 0 0
getattr origin x -> x_value
setattr origin x 10

enum define Color red green blue
enum value Color.red favorite
text output favorite

match favorite
    case Color.red
        text output "red"
    case Color.green
        text output "green"
    else
        text output "other"
endmatch
```

## Errors and cleanup

```hl
try
    throw "problem"
catch message
    text output message
finally
    text output "cleanup"
endtry
```

Use `assert <boolean> [message]` for assertions. Typed errors are created with
`error <kind> <message> <dict_destination> [cause]`.

## Native C interface

`ffi call` uses FFI v2 descriptors; descriptors are single whitespace-free
tokens such as `i32`, `u64`, `cstring`, `borrow<ptr<i32>>`,
`mut<ptr<struct<Point>>>`, `owned<ptr<void>>`, `out<i64>`, `out<cstring>`,
`array<u8,4>`, `struct<Point>`, and `callback<i32(i32)>`.

```text
ffi call <library> <symbol> <return-type> [<argument-type> <value> ...] [varargs <argument-type> <value> ...] [-> <destination>] [calling=cdecl] [error <kind> <comparison> <code>] [error errno <kind> <comparison> <code>]
ffi abi <library> <symbol> <return-type> [<argument-type> ...] [varargs] [-> <dict-destination>] [calling=cdecl]
```

Use `borrow<ptr<T>>` for read-only pointers, `mut<ptr<T>>` for writeback
pointers, and `owned<ptr<T>>` for ownership transfer and returned `pointer`
handles. `cstring` carries UTF-8 strings, `out<T>` writes back scalar/struct/
array/string/pointer output, and `struct<RecordName>` maps
`int`/`float`/`bool` record fields to `i64`/`f64`/`bool`. Variadic calls list
each variadic argument's type after `varargs` (`f32` promotes to `double`,
`bool` and narrow integers to `int`). `error` and `error errno` clauses map
native return codes and `errno` to catchable errors. Callbacks run only
synchronously on the calling thread; escaped or wrong-thread callbacks, and
callbacks in async code, raise `ffi-error`. See the [C ABI guide](c-abi.md).

For common C-library calls without raw descriptors, import the typed `std.c`
module (alias `c`):

```hl
import std.c as c

define var length: int = 0
func call c.strlen "YubaLANG" -> length
text output length

define var root: float = 0.0
func call c.sqrt 81.0 -> root
text output root
```

## Documentation comments

```hl
### Add two integers.
### Parameters:
###   a: first value
###   b: second value
### Returns:
###   the sum
func define add a b
    return a + b
endfunc
```

Sections may be written as `Parameters:`, `Returns:`, and `Errors:` or with
`@param`, `@return`, and `@error` tags. Hover and `YubaLANG doc` render them.

## Common built-ins

| Built-in | Purpose |
| --- | --- |
| `text output <value>` | Print a value with a newline. |
| `text input <prompt> -> <variable>` | Read a line of input. |
| `arith <op> <value> [value]` | Evaluate arithmetic and print the result. |
| `compare <left> <op> <right> <variable>` | Store a comparison result. |
| `len <value> -> <variable>` | Length of a collection or string. |
| `range <start> <stop> [step] -> <variable>` | Create a range iterator. |
| `list append <list> <value>` | Append to a list. |
| `dict set <dict> <key> <value>` | Set a dictionary entry. |
| `sorted <collection> -> <variable>` | Return a sorted list. |
| `map <function> <collection> -> <variable>` | Apply a function to each item. |
| `filter <function> <collection> -> <variable>` | Keep matching items. |
| `open <path> -> <variable>` | Open a file for reading. |
| `close <file>` | Close an open file. |
| `import <module> [as <alias>]` | Import a module. |

See [built-ins](builtins.md) and the
[standard library](standard-library.md) for signatures and examples.

## CLI quick reference

```text
YubaLANG init [directory]                 Create a runnable project.
YubaLANG run [directory] [-- args...]     Run the project entry point.
YubaLANG check [--json] <file.yl>         Report static diagnostics.
YubaLANG fmt [--check] [--config PATH] .  Format or check source.
YubaLANG test [--jobs N] [--tap] [path]   Run tests.
YubaLANG debug [--break LINE] <file.yl>   Start the interactive debugger.
YubaLANG doc [--format html] [path]       Generate API documentation.
YubaLANG version --json                   Print version information.
YubaLANG --lsp                            Start the language server.
```

Pass `--color=always|never` or set `NO_COLOR=1` to control terminal color.
