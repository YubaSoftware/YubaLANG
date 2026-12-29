# YubaLANG Master Reference

This is the central reference for the language and its tools. It documents
the implemented behavior in this repository, including the extended type
annotations, runtime, modules, package workflow, formatter, test runner and
coverage, debugger, language server, and native C interface. The focused guides
linked below provide additional installation and operational detail.

YubaLANG 1.5 is complete, so this reference documents implemented 1.5 behavior,
including interpreter speed, bytecode engine and cache, profiling, deterministic
concurrency and asynchronous I/O, FFI v2, broad C ABI access with native
acceleration, and Milestone 6 tooling. The completed checklist is in
[todo.md](../todo.md), the release record is in the
[1.5 roadmap](roadmap/1.5.md), and the superseded
[1.4 roadmap](roadmap/1.4.md) and
[1.4 checklist](roadmap/1.4-checklist.md) remain archived. Work after 1.5 is in
the [1.6+ roadmap](roadmap/1.6.md).

## Contents

- [Running YubaLANG](#running-yubalang)
- [Source syntax](#source-syntax)
- [Lexical rules and evaluation](#lexical-rules-and-evaluation)
- [Variables and types](#variables-and-types)
- [Expressions and literals](#expressions-and-literals)
- [Commands and built-ins](#commands-and-built-ins)
- [Control flow](#control-flow)
- [Functions](#functions)
  - [Async functions, tasks, and await](#async-functions-tasks-and-await)
  - [Ordering, fairness, and virtual time](#ordering-fairness-and-virtual-time)
- [Records](#records)
- [Enums and matching](#enums-and-matching)
- [Errors, assertions, and cleanup](#errors-assertions-and-cleanup)
- [Modules and packages](#modules-and-packages)
- [Standard library](#standard-library)
- [Developer tools](#developer-tools)
  - [Bytecode engine and cache](#bytecode-engine-and-cache)
- [Language server](#language-server)
- [Native C interface](#native-c-interface)
- [Runtime behavior and limitations](#runtime-behavior-and-limitations)

## Running YubaLANG

Run a source file directly:

```text
YubaLANG.exe path\to\program.yl
```

When running from a source checkout, use `py -3 YubaLANG.py` instead of
`YubaLANG.exe`.

| Command | Purpose |
| --- | --- |
| `YubaLANG <file.yl>` | Execute a YubaLANG source file. |
| `YubaLANG [--engine=auto\|interpreter\|bytecode] <file.yl>` | Execute with the experimental bytecode engine or reference interpreter. |
| `YubaLANG run [project-directory] [-- arguments...]` | Execute the manifest entry point. |
| `YubaLANG repl [--debug]` | Start an interactive interpreter session. |
| `YubaLANG init [directory]` | Create a minimal runnable project. |
| `YubaLANG version [--json]` | Print the release and runtime version. |
| `YubaLANG profile [--json] [--trace] [--output PATH] <file.yl>` | Profile one program with timing, allocation, and collection reports. |
| `YubaLANG check [--strict] [--deny-warnings] [--json] <file.yl>` | Report static diagnostics without execution. |
| `YubaLANG explain <diagnostic-code>` | Explain a stable diagnostic code with an example. |
| `YubaLANG doc [--format markdown\|html] [--output PATH] [path]` | Generate API documentation from declarations and doc comments. |
| `YubaLANG debug [--dap] [--break [file:]line]... <file.yl>` | Run with the interactive debugger or serve Debug Adapter Protocol over stdio. |
| `YubaLANG fmt [--check\|--write] [--config PATH] <file-or-directory>...` | Check or format source. |
| `YubaLANG test [options] [file-or-directory]` | Run output-based and in-language tests. |
| `YubaLANG package <subcommand>` | Manage project dependencies. |
| `YubaLANG --lsp` | Start the stdio language server. |

Global `--color=auto|always|never` and `--no-color` flags control diagnostics
and reports. `NO_COLOR` disables color in `auto` mode; `FORCE_COLOR` enables it.
The leading `--engine=auto|interpreter|bytecode` (or `--engine <value>`) option
and `YUBALANG_ENGINE` environment variable choose the execution engine; see
[bytecode engine and cache](tools/bytecode.md). Invalid engine values exit with
status `2`. `auto` is the default and keeps short or no-loop scripts on the
interpreter while using the VM where loops amortize compilation; `interpreter`
forces the reference path for debugging.

The [installation guide](setup/install.md) documents supported release platforms,
installers, executable distribution, and its smoke-test coverage for project
initialization, restore, imports, tests, coverage, formatting, and LSP startup.
New users can start with the [getting-started guide](guides/getting-started.md).

## Source syntax

YubaLANG source files use the `.yl` extension. Each command is written on its
own line. Indentation is for readability and formatted block structure;
commands are grouped by explicit opening and closing keywords.

Comments begin with `#`, either on their own line or after a command. A line
beginning with `###` is a documentation comment; consecutive `###` lines attach
to the next declaration and are rendered by hover, signature help, and
`YubaLANG doc`.

```hl
# Full-line comment
text output "Hello!" # Inline comment

### Return a greeting.
### Parameters:
###   name: the person to greet
### Returns:
###   a greeting string
func define greet name
    return f"Hello, {name}!"
endfunc
```

Strings may use single or double quotes. Common escapes include `\n`, `\t`,
`\\`, `\"`, and `\'`. Quote Windows path backslashes as `\\`.

## Lexical rules and evaluation

Each nonblank source line contains one command. There is no line-continuation
syntax; indentation is not significant to execution, and block structure is
defined by opening and closing commands. A `#` outside a quoted string starts
a comment that continues to the end of the line.

Variable names must be valid identifiers according to Python's Unicode
identifier rules (`str.isidentifier()`); for example, `count`, `_index`, and
`café` are valid, while `2count` and `count-value` are not. Identifier
keywords are not reserved solely by their spelling.

Values are literals or variable references. Supported literal forms include
numbers, quoted strings, booleans, `none`, and list, dictionary, set, and tuple
literals. A literal may contain variable references. Expression-bearing
commands support parentheses, unary `+`, `-`, and `not`, arithmetic
`+`, `-`, `*`, `/`, `//`, `%`, and `**`, comparisons, and boolean `and`/`or`
with defined precedence. F-strings and single-target list comprehensions with
optional `if` filters are supported. User-defined and imported functions can
be called in expressions; `func call` remains available when a call's result
is discarded.

## Variables and types

Declare a variable with `define var <name>: <type> = <value>`:

```hl
define var count: int = 3
define var ratio: float = 0.75
define var greeting: string = "Hello"
define var enabled: bool = true
define var maybe_count: int? = none
define var values: list[int] = [1, 2, 3]
define var names: set[string] = {"Ada", "Grace"}
define var lookup: dict[string, int] = {"Ada": 1}
define var point: tuple[int, int] = (4, 9)
define var payload: bytes = "hello"
define var buffer: bytearray = "hello"
```

`define const` declares a constant that cannot be reassigned or converted:

```hl
define const limit: int = 3
```

Declarations and assignments may destructure a tuple or list. The target count
must match the sequence length:

```hl
define var (left, right): tuple[int, int] = (1, 2)
set (left, right) = (right, left)
```

A type alias names an existing type. Aliases must be declared before use and
cannot refer to themselves:

```hl
type define Number = int | float
type define Names = list[string]
```

### Built-in types

| Type | Description |
| --- | --- |
| `int` | Integer; booleans are not integers for type checking. |
| `float` | Floating-point number. An integer may widen to float where scalar assignment allows it. |
| `string` | Unicode text. |
| `bool` | `true` or `false`. |
| `none` | The single `none` value; useful in optional types. |
| `list`, `dict`, `set`, `tuple` | Mutable list, mutable mapping, mutable set, and immutable tuple. |
| `bytes`, `bytearray` | Immutable bytes and mutable byte sequence. |
| `pointer` | Opaque owned native pointer handle returned by FFI v2 `owned<ptr<T>>` results. |
| `file` | Open file handle created by `open`. |
| `iterator` | Iterator created by `iter`. |

### Union, optional, and generic types

`A | B` accepts a value matching either type. `T?` is shorthand for
`T | none`. Unions can be nested in collections.

```hl
define var result: int | string = "pending"
define var selected: int? = none
define var scores: list[int | float] = [10, 2.5]
define var attributes: dict[string, string?] = {"nickname": none}
define var pair: tuple[int, string] = (7, "seven")
```

`list[T]`, `set[T]`, `dict[K, V]`, and `tuple[T]` (homogeneous) validate their
contents. `tuple[A, B, ...]` specifies a fixed-length tuple with a type for
each position. Generic collection element types are invariant: integer values
are not widened inside `list[float]`.

Typed mutable collections are checked at creation, assignment, and supported
mutations. Mutations through aliases are checked too. The unparameterized
forms, such as `list`, retain their existing behavior without element checks.

Function types use `(A, B) -> R`; `() -> R` describes a zero-argument
function. A function assigned to this type must annotate every parameter and
its return type and must not be variadic. Keep parameter annotations compact,
such as `value:int|string`, so their boundaries remain unambiguous.

```hl
func define identity value:int -> int
    return value
endfunc

define var transform: (int)->int = identity
```

### Runtime checks and static checks

Assignments to declared variables and record fields are runtime checked.
Integer-to-float widening is supported for scalar values, not collection
elements. `convert <variable> to <type>` intentionally changes a variable's
declared type and value.

`YubaLANG check <file.yl>` runs an opt-in static analysis without executing the
program. It diagnoses statically evident syntax and type mismatches, including
known literal, generic, typed-function, union, record-construction,
expression-call, comprehension, and collection-result cases. Dynamic or unknown
values may not be diagnosed; runtime checks remain authoritative.

The checker narrows optionals and unions in `if`, `elseif`, `else`, and after
early-return branches. Equality or inequality against `none` and other literals,
truthiness, `not`, `and`, and `or` conditions all contribute facts. A fact
applies only until the variable is assigned or its branch ends.

`check` also reports warnings: `unreachable-code` and `shadowed-variable`.
Warnings do not fail by default. `--deny-warnings` fails when any warning is
reported, and `--strict` enables strict-only checks (currently
`invalid-annotation`) and also fails on warnings. Neither option changes
execution behavior. `--json` prints a versioned `schemaVersion: 1` object with
stable diagnostic fields. `YubaLANG explain <code>` prints the description and
example for any code. See the [diagnostic reference](features/diagnostics.md).


## Expressions and literals

Expression-bearing commands accept literals, variable names, collections,
parentheses, arithmetic operators, comparisons, and boolean operators. The
precedence and grammar are specified in the
[YubaLANG 1.5 reference](1.5-docs.md#formal-grammar).

Expressions may also call user-defined functions and imported standard-library
functions by name or qualified name, with positional or `name=value` keyword
arguments. `range(...)` and the empty `set()` constructor remain expression
forms. Attribute access, indexing, slicing, method calls, chained receivers,
lambdas, optional chaining (`?.` and `?.[...]`/`?.(...)`), null-coalescing
(`?:`), and `*`/`**` unpacking are supported. See
[expressions and assignment](1.5-docs.md#expressions-and-assignment).

`set <variable> = <expression>` assigns to an existing variable without
changing its declared type:

```hl
define var base: int = 3
define var result: int = 0
set result = (base + 2) ** 2
text output result
```

Compound forms `+=`, `-=`, `*=`, `/=`, `//=`, `%=`, `**=`, `&=`, `|=`, `^=`,
`<<=`, and `>>=` compute with Python arithmetic or bitwise semantics and then
apply the declared-type rules. Constants reject every assignment form.

Anonymous functions use `lambda` with positional parameters only; `map`,
`filter`, and `sorted` accept function references, lambdas, or function-valued
variables. Unpacking uses `*` for sequences and `**` for mappings in calls and
literals. Optional chaining returns `none` when the receiver is `none`, and
`?:` returns its right operand only when its left operand is `none`:

```hl
define var double: (int) -> int = lambda value: value * 2
define var values: list[int] = [1, 2]
define var maybe: string | none = none
text output map(double, values)
text output [*values, 3]
text output maybe ?: "fallback"
```

The expression subset is available in initializers, assignments, returns,
output, comparisons, conditions, and loop counts/conditions. Other command
arguments retain their documented forms. Values can be literals or variable
names. Collection literals can refer to existing variables:

```hl
define var first: int = 10
define var values: list = [first, 20, "thirty"]
define var squares: list[int] = [x * x for x in range(10)]
define var greeting: string = f"Hello, {first}!"
```

List comprehensions support one identifier target and optional boolean
conditions. F-strings support expression fields and Python-style conversions
and format specifications. `range` accepts one to three integer arguments and
excludes its stop value. `if`, `elseif`, and `loop while` require boolean
conditions. `compare <expression> <bool-destination>` stores a comparison
result; the legacy four-operand comparison form is also supported.

## Commands and built-ins

Unless noted, a command that writes a result requires an existing destination
variable of a compatible declared type. `iter` creates its iterator
destination if it does not already exist.
The [standard-library policy](features/standard-library.md) defines API stability and
the current built-in command organization.

### Output, input, conversion, and comparison

```text
text output <value-or-variable>
text input <string-variable>
convert <variable> to <type>
compare <value1> <operator> <value2> <bool-variable>
```

`text output` prints a value followed by a newline. `text input` reads one
line into an existing string variable. `convert` also accepts the legacy
two-argument form `convert <variable> <type>`.

### Arithmetic

Arithmetic commands print their result:

```text
arith add|sub|mul|div|mod|pow|divmod <value1> <value2>
arith abs|round|bin|hex|oct|sum|max|min <value>
arith max|min <value1> <value2>
```

`sum`, `max`, and `min` accept a list, tuple, or set; `max` and `min` also
accept two operands. Division and modulo by zero are runtime errors.

### Collections and iteration

| Command form | Behavior |
| --- | --- |
| `list append <list> <value>` | Append a value. |
| `list set <list> <index> <value>` | Replace an existing list element. |
| `list get <list> <index> <destination>` | Read a zero-based list index. |
| `list len <list> <int-destination>` | Store list length. |
| `dict set <dict> <key> <value>` | Insert or replace a mapping entry. |
| `dict get <dict> <key> <destination>` | Read an existing mapping entry. |
| `set add <set> <value>` | Add a member. |
| `set remove <set> <value>` | Remove an existing member. |
| `tuple get <tuple> <index> <destination>` | Read a zero-based tuple index. |
| `all <iterable> <bool-destination>` | Test whether all values are truthy. |
| `any <iterable> <bool-destination>` | Test whether any value is truthy. |
| `len <value> <int-destination>` | Store string or collection length. |
| `enumerate <iterable> <list-destination> [start]` | Produce `(index, value)` pairs. |
| `filter <function> <iterable> <list-destination>` | Keep values whose callback result is truthy. |
| `iter <iterable> <iterator-destination>` | Create an iterator. |
| `map <function> <iterable> <list-destination>` | Apply a unary callback to each value. |
| `next <iterator> <destination> [default]` | Read the next value or supplied default. |
| `range <stop> <list-destination>` | Produce integers from zero to `stop` (exclusive). |
| `range <start> <stop> <list-destination> [step]` | Produce an integer range. |
| `reversed <iterable> <list-destination>` | Return values in reverse order. |
| `slice <sequence> <start> <stop> <destination> [step]` | Slice a supported sequence with an inclusive start and exclusive stop, like Python. |
| `sorted <iterable> <list-destination> [reverse]` | Return sorted values; `reverse` is boolean. |
| `zip <iterable1> <iterable2> [...] <list-destination>` | Pair values into tuples, stopping at the shortest input. |

List and tuple indexes accept negative offsets from the end. Out-of-range
indexes and missing dictionary keys are runtime errors with source locations.
Typed-list replacements are validated before mutation. `slice` supports
strings, lists, tuples, bytes, and bytearrays. `iter` and
`next` use Python-style iterator behavior; reading an exhausted iterator
without a default raises a language error.

### Strings, conversion helpers, and attributes

| Command form | Behavior |
| --- | --- |
| `ascii <value> <string-destination>` | Store an ASCII-escaped representation. |
| `chr <integer> <string-destination>` | Convert a Unicode code point to a character. |
| `ord <character> <int-destination>` | Convert one character to its code point. |
| `format <value> <spec> <string-destination>` | Format a value with a format specification. |
| `format <value> <string-destination>` | Format with the default specification. |
| `repr <value> <string-destination>` | Store the representation of a value. |
| `bool <value> <bool-destination>` | Convert a value to boolean truthiness. |
| `bytes <value> <bytes-destination>` | Create bytes from a value. |
| `bytearray <value> <destination>` | Create a mutable byte sequence. |
| `getattr <object> <attribute-or-key> <destination>` | Read a record field, dictionary key, or supported attribute. |
| `hasattr <object> <attribute-or-key> <bool-destination>` | Test for a record field, dictionary key, or attribute. |
| `setattr <object> <attribute-or-key> <value>` | Update a record field, dictionary key, or supported attribute. |

Record field access is type checked. Dictionary `getattr`/`setattr` use the
given key; record attribute names may be unquoted.

### Other built-ins

- `callable <function-name> <bool-destination>` checks for a supported
  built-in or user-defined function.
- `id <variable> <int-destination>` reports the host identity of the value.
- `type <variable> <string-destination>` stores its declared YubaLANG type.
- `vars` prints active variables and defined functions.
- `wait <seconds>` pauses for the specified duration.
- `open <path> <mode> <file-destination>` opens a file. Text files use UTF-8;
  modes containing `b` open binary files.
- `file read <file-variable> [count] <destination>` reads the rest of an open
  file or at most `count` characters/bytes. Text mode requires a `string`
  destination; binary mode requires `bytes` or `bytearray`.
- `file readline <file-variable> <destination>` and
  `file readlines <file-variable> <list-destination>` read one or all remaining
  lines.
- `file write <file-variable> <value>` writes a string to a text file or
  bytes/bytearray to a binary file; `file writelines <file-variable> <list>`
  writes each element.
- `file seek <file-variable> <offset> [whence]`, `file tell <file-variable>
  <int-destination>`, `file flush <file-variable>`, and
  `file truncate <file-variable> [size]` position and manage a seekable file.
- `iter <file-variable> <iterator-destination>` iterates lines.
- `close <file-variable>` closes an open file or handle.

Built-in unary functions accepted by `map` and `filter` include `abs`, `bool`,
`chr`, `int`, `float`, `str`, `ord`, `round`, `ascii`, `repr`, and `len`.
User-defined functions must return a value when used as a `map` callback.

See the [built-in reference](features/builtins.md) for additional examples and
type-specific details.

## Control flow

### Conditions

```hl
if <boolean-literal-or-variable>
    ...
elseif <boolean-literal-or-variable>
    ...
else
    ...
endif
```

`elseif` and `else` are optional; an `if` may contain multiple `elseif`
branches and at most one `else`.

### Loops

```hl
loop for <integer-count-or-variable>
    ...
endloop

loop for <target> in <iterable>
    ...
endloop

loop while <boolean-literal-or-variable>
    ...
endloop
```

The `<target>` may be an identifier or a tuple/list destructuring pattern.
`break` exits the innermost loop. `continue` starts its next iteration.
`return` exits the current function.

## Functions

Define and call functions with `func define` and `func call`:

```hl
func define greet name greeting="Hello"
    text output greeting
    text output name
endfunc

func call greet "Ada"
func call greet name="Grace" greeting="Welcome"
```

Parameters are positional by default. Required parameters precede parameters
with defaults; defaults are evaluated when the function is defined. Calls may
use positional arguments followed by `name=value` arguments. Missing,
duplicate, unknown, or excessive arguments are errors. A final `*name`
parameter collects remaining positional arguments into a tuple.

Each `if`/`elseif`/`else` branch, loop, and `try`/`catch`/`finally` body has
a lexical scope. Names declared in a block are removed when the block ends;
`set` updates the nearest existing binding. Each function call has a separate
local scope and does not capture caller-local variables. Nested functions
capture bindings from their defining function or block by reference, and the
captured bindings remain alive as long as the closure is reachable. A function
may `return` without a value or return a value; assign a returned value with `->`:

```hl
func define identity value
    return value
endfunc

define var answer: int = 0
func call identity 42 -> answer
```

### Typed signatures and function references

Annotate parameters as `name:type` and the return type after `->`:

```hl
func define is_positive value:int -> bool
    define var positive: bool = false
    compare value > 0 positive
    return positive
endfunc

define var predicate: (int)->bool = is_positive
```

Generic functions declare type parameters after the function name and accept
explicit type arguments in `func call`; runtime inference is limited to
annotated parameters. Typed function annotations enforce parameter and return
values; typed function references can be used by `map` and `filter`.

### Async functions, tasks, and await

YubaLANG 1.5 Milestone 4 adds deterministic structured concurrency and
asynchronous standard-library I/O. `async func` declarations return
`AsyncTask` values and `await` expressions resolve them:

```hl
async func define load_value -> int
    return 42
endfunc

async func define caller -> int
    func call load_value -> task
    define var value:int = await task
    return value
endfunc
```

An async function call creates an `AsyncTask`, executes the function body
eagerly on the calling thread, captures either its return value or exception
on the task, and submits the task to the runtime scheduler before returning.
There is no background thread, thread pool, or event loop: a completed call
returns an already completed or failed task, and side effects occur at call
time rather than at `await` time. Tasks have a task id assigned in submission
order, a name, source location, state (`completed`, `failed`, `pending`,
`suspended`, or `cancelled`), and cancellation token.

`await <expr>` is valid only inside an async function and resolves the task's
value, or re-raises the task's captured error. Awaiting a pending timer advances
the runtime clock to the timer's deadline; awaiting a suspended pending task
reports an error until it is resumed. Await points are cancellation points.
`define var <name>: <type> = await <expr>` is accepted as a declaration
initializer in addition to the usual `func call ... -> task` form. The
built-in async types `AsyncTask`, `CancellationToken`, `Channel`, `Deadline`,
and `TaskGroup` are accepted in type annotations.

Use `spawn` to call an async function and assign its task in the scheduler, and
`task group create` with `failfast` or `aggregate` to structure task lifetimes:

```hl
task group create aggregate -> group
spawn load_value -> first
task group spawn group load_value -> second
task group wait group -> values
task group cancel group
```

`task group wait` returns all values in task creation order. A fail-fast group
cancels remaining tasks and raises the first error. An aggregate group waits
for every task, records every failure in creation order, and raises
`TaskGroupError` containing all errors. Nested groups propagate an inner group's
error as a single task failure to the enclosing group, and partially completed
work from successful tasks remains observable in task results and shared
output. `task group cancel` requests cancellation of every member.

#### Ordering, fairness, and virtual time

The default scheduler is single-threaded and deterministic for a fixed
program. Its guarantees are precise:

- Eager task bodies run synchronously on the calling thread and are never
  interleaved or preempted by another task. Submission order is therefore the
  execution order for side effects in eagerly evaluated bodies.
- Task ids and the scheduler's FIFO ready queue follow submission order. The
  scheduler never reorders queued tasks, assigns priorities, or steals work.
- Pending timers created by `std.time.sleep_async` fire in ascending
  `(deadline, submission sequence)` order. Equal deadlines fire in submission
  order; a later timer never overtakes an earlier timer with the same deadline.
  A fixed program with fixed timer submissions therefore has a fixed task and
  timer order.
- Suspended pending tasks are skipped by pending-timer runs. Awaiting a pending
  task advances the clock to the earliest runnable timer until that task
  completes; if only suspended timers remain, awaiting raises an error rather
  than hanging.
- Fairness means deterministic service of runnable queued tasks and timers in
  the order above. There is no wall-clock fairness, parallel progress, or time
  slicing: a task that blocks the single scheduler thread delays every other
  task, and a loop is cancellable only at its cooperative loop-boundary or
  await checks. Long-running synchronous calls inside async code are
  diagnosed statically instead of being faked as asynchronous work.

Timer order, virtual-clock advancement, and FIFO ordering are tested
deterministically by
`tests.test_milestone4_async_io.VirtualClockAndSchedulerTests`
(`test_timers_fire_in_deadline_then_submission_order`,
`test_await_timer_advances_virtual_clock_without_blocking`,
`test_virtual_clock_sleep_advance_and_suspended_timers`,
`test_real_sleep_interrupts_on_deadline_and_cancellation`, and
`test_fixed_fifo_scheduler_order_and_identity`).

`VirtualClock` is callable and passed to the host as `Runtime(clock=VirtualClock())`;
with it, `std.time.sleep_async`, awaiting timers, and `Runtime.sleep` advance
virtual time without sleeping on the wall clock. `std.time.advance(seconds)`
manually advances a virtual clock and returns the new time, raising an error if
the runtime has no virtual clock. `Runtime.set_timeout(seconds)` installs a
cooperative deadline budget; statement boundaries, loop boundaries, and
cooperative sleeps check it, and `Runtime.check_timeout()` reports the active
timeout with `Runtime.async_diagnostics()`. The interpreter is selected when a
deadline is active so every statement is checked.

#### Cancellation, channels, and deadlines

Cancellation tokens are first-class values. `cancel create -> token`,
`cancel token`, `cancel check token`, and
`cancel is_cancelled token -> destination` create, request, check, and inspect
cancellation. Await points, loop boundaries, cooperative sleeps, and `select`
check the current task's cancellation token. Cancelling a task marks it
`cancelled`, requests its token, and drops any pending timer; awaiting or
resolving it raises `CancellationError`. Cancellation never skips cleanup.

Channels are first-class values. `channel create unbounded -> channel` and
`channel create bounded <capacity> -> channel` create channels; capacity must
be positive. `channel send` and `channel receive` transfer values; bounded
sends raise `ChannelFullError` when the buffer is full, receiving from an empty
channel raises `ChannelEmptyError`, and operations on a closed channel raise
`ChannelClosedError`. `channel close` closes a channel.

`select channel <channel> [cancel <token>] [timeout <seconds>] -> destination`
returns a dictionary with `kind=channel` and `value`, `kind=cancelled`, or
`kind=timeout`. With no timeout, an empty channel is a nonblocking error; with
a timeout, select waits for the channel or deadline (a zero timeout immediately
yields `timeout` when empty). Cancellation is checked before and after waiting.

`deadline create <seconds> -> deadline`, `deadline remaining`, and
`deadline expired` provide first-class deadlines. `timeout create`,
`timeout remaining`, and `timeout expired` provide the equivalent first-class
timeout value. Deadlines and timeouts reject negative durations and use the
runtime clock, so virtual-clock tests are deterministic.

#### Shared state, failures, and cleanup

Async task captures are reference-based, as with closures. Shared mutable
collections and records therefore remain shared between tasks. The single
threaded, non-interleaving model prevents data races in the host sense, but it
does not make mutation order independent of the explicit ordering rules above,
and it does not provide parallelism or thread safety. Code must not depend on
background execution or on interleavings beyond the stated guarantees.

Task failures never terminate the process silently while a task is still
unobserved. A task captures its error and raises it when awaited or resolved.
An unawaited failed task is raised at the program-exit boundary; an in-language
test that would otherwise pass is reported as failed with
`unhandled async task failure: ...`. In a `failfast` group the first error is
raised and remaining tasks are cancelled; an `aggregate` group raises
`TaskGroupError` after every task is resolved. `try`/`catch` can observe the
re-raised error at await time.

Resource cleanup, `finally`, and `defer` run when a task completes, fails, or is
cancelled, and registered resources unwind in reverse registration order even
when cleanup of one resource fails. Cancellation therefore cannot skip
resource cleanup. See the standard-library reference for tracked resource
types.

The checker reports the `blocking-call-in-async` warning (severity `warning`,
code shared with `check --json` and `explain`) when an async function uses
blocking `wait`, `open`, `file`, `ffi`, or `text` commands, or synchronous
standard-library calls `std.fs.*`, `std.process.run`, `std.http.request`,
`std.socket.connect`/`listen`/`accept`/`send`/`receive`/`close`, or
`std.time.sleep`. Detection follows `import std.<module> as <alias>` aliases as
well as qualified `std.<module>.<function>` calls, and does not flag the
`_async` variants. Use an async API or timer inside async functions.

FFI callbacks are synchronous and restricted to the same thread as the active
`ffi call`. Using a callback inside an async function or task raises an
`ffi-error`; async functions cannot be passed as callbacks, callbacks cannot
invoke async functions, and callbacks cannot return async tasks. Escaped or
wrong-thread callback invocations are captured as `ffi-error` violations rather
than re-entering YubaLANG after the call has returned.

#### Async standard-library APIs and deterministic test paths

All `_async` standard-library functions are eager `AsyncTask` wrappers: the
operation runs when called, result or exception is captured on the task, and
errors surface at await/resolve or at the unhandled-failure boundary. They do
not move work to another thread. Available APIs are `std.fs.*_async` (one
variant for every filesystem function), `std.process.run_async`,
`std.http.request_async`, the streaming HTTP functions
`std.http.open_stream_async` and `stream_read_async`/`stream_read_all_async`/`stream_close_async`
(with synchronous `stream_status`, `stream_headers`, `stream_read`,
`stream_read_all`, and `stream_close`), TCP socket primitives and their
`_async` variants in `std.socket`, and the timer/virtual-clock functions
`std.time.sleep_async` and `std.time.advance`. Full signatures, limits, error
codes, backpressure behavior, lifecycle rules, and per-API deterministic test
paths are in the [standard-library reference](features/standard-library.md#asynchronous-standard-library-apis).

Language and tooling deterministic test paths:

| Area | Test path |
| --- | --- |
| Async functions, await, errors, unhandled failures | `tests.test_milestone4_async.Milestone4AsyncTests` (`test_async_function_and_await_resolve_eager_task`, `test_async_function_error_is_raised_at_await`, `test_timeout_value_and_unhandled_failure_policy`) |
| Blocking-call diagnostics | `tests.test_milestone4_async.Milestone4AsyncTests.test_checker_diagnoses_blocking_call_in_async_function`, `test_checker_diagnoses_blocking_stdlib_calls_through_aliases` |
| Scheduler order, fairness, timers, virtual clock | `tests.test_milestone4_async_io.VirtualClockAndSchedulerTests` |
| Cancellation cleanup, nested groups, partial work, error aggregation | `tests.test_milestone4_async_io.CancellationAndGroupTests.test_cancellation_runs_defer_and_resource_cleanup`, `test_nested_groups_partial_work_and_error_aggregation` |
| Channels, select, deadlines, groups | `tests.test_milestone4_async.Milestone4AsyncTests.test_channels_bounded_backpressure_and_select`, `test_task_group_wait_and_aggregate_errors`, `test_failfast_group_cancels_remaining_tasks`, `test_deadline_and_select_timeout`, `test_cancellation_token_and_select_cancellation` |
| Debugger task commands | `tests.test_debugger.DebuggerTests.test_events_list_tasks_and_expose_task_controls`, `tests.test_debugger_frontend.DebuggerFrontendTests.test_async_task_commands_list_suspend_resume_and_cancel` |
| Async headless runner | `tests.test_runner.TestRunnerTests.test_in_language_timeout_cancels_tasks_and_cleans_resources`, `test_in_language_unhandled_task_failure_is_reported`, `test_cli_in_language_timeout_reports_partial_output`, `test_cli_output_timeout_reports_partial_output_and_diagnostics`, `test_cli_setup_hook_timeout_reports_diagnostics`, `test_subprocess_timeout_detail_includes_partial_output` |
| Formatter async syntax | `tests.test_formatter.FormatterTests.test_formats_async_functions_blocks_and_await_idempotently` |
| LSP async syntax | `tests.test_lsp.LanguageServerTests.test_async_completion_hover_semantic_tokens_and_folding` |

#### 1.4 compatibility and migration notes

- Existing 1.4 synchronous APIs retain their names, arguments, return shapes,
  limits, and blocking behavior. Async variants, streaming HTTP, `std.socket`,
  `VirtualClock`, and task debugger/runner diagnostics are additive in 1.5.
- An async variant captures errors on its returned task rather than raising at
  the call site. Code migrated from a synchronous API to its `_async` variant
  must await or resolve the task (or observe the unhandled-failure boundary)
  instead of relying on immediate exception propagation.
- Async function bodies execute eagerly, not on a background thread. Side
  effects and errors happen during the call; awaiting a completed task simply
  retrieves the value or re-raises the captured error. This is an intentional
  semantic difference from deferred scheduler models and is the rule for 1.5
  code; synchronous 1.4 code is unaffected.
- Adding async syntax to a 1.4 file does not change synchronous execution, but
  new async code inherits the warning for blocking standard-library calls,
  the deterministic timer ordering, and the unhandled-task failure policy.
- Debugger JSON events add a `tasks` array. Existing consumers that ignore
  unknown fields continue to work. Test-runner timeouts now report partial
  output, async diagnostics, and clean up pending tasks/resources; existing
  non-async test results are unchanged.

## Records

Define a named record type, then construct a value positionally, by field name,
or with positional values followed by named values:

```hl
record define Point x:int y:int
record create Point origin 10 20
record create Point named y=25 x=10

record define Settings retries:int=3 label:string="default"
record create Settings settings label="strict"

define var x: int = 0
getattr origin x x
setattr origin y 25
```

A field declaration may include a default after `=`. Defaults are evaluated
each time the record is constructed, so mutable defaults are not shared, and a
default may refer to a variable that exists at construction time. Defaults use
the same literal-or-variable value forms as record field values. A field type
may name a record declared elsewhere in the same source file; the referenced
record must be defined before a value containing it is constructed. Construction
reports missing required fields, unknown names, duplicates, positional values
after named values, and type mismatches. `getattr`, `hasattr`, and `setattr`
work with records. Construction and mutation check declared field types, with
integer-to-float widening for `float` fields. Same-type records compare
structurally. Assigning a record aliases the same mutable value. A `const` marker
before a field declaration makes that field immutable after construction, so
`setattr` reports `constant-reassignment`. Generic records use type parameters after the record name, for example
`record define Box<T> value:T`, and a concrete type argument can be supplied
when constructing a value. `record constructor` runs its body during
construction, and `record method` defines instance methods callable with
attribute-call syntax. Inheritance remains unspecified. See the
[generic example](../examples/generics.yl) and
[record method example](../examples/record_methods.yl).

## Enums and matching

Define an enum with variants, optionally carrying typed payload fields, and
construct values with `enum create` or fieldless `enum value`:

```hl
enum define Result ok(value: int) error(message: string) pending
enum create Result.ok success 42
enum value Result.pending idle
```

Enum values compare by type, variant, and payload. Payloads are type-checked at
construction, and unknown types or variants are rejected. `match` selects the
first matching `case`; `else` handles the rest:

```hl
match success
    case Result.ok(value)
        text output value
    case Result.error(message)
        text output message
    else
        text output "other"
endmatch
```

Patterns may be literals, identifiers (binding the value), type names,
tuples/lists, or enum variants with payload bindings. `_` is a non-binding
wildcard. A match with no matching case and no `else` reports
`non-exhaustive-match`; a malformed pattern reports `invalid-pattern`. The
static checker reports `non-exhaustive-match` when an enum match omits variants
and has no `else`.

User-defined generics, record methods, eager generators/`yield`, and
language-level cleanup/defer blocks are implemented in 1.4.
Generators collect yielded values when called and can be iterated with
`loop for`; they are not lazy. `defer` blocks run in reverse registration order
when their enclosing function or file finishes. Runnable samples are in the
[generator](../examples/generators.yl) and [defer](../examples/defer.yl)
examples, with the combined [language ergonomics example](../examples/language_ergonomics.yl).

## Errors, assertions, and cleanup

Invalid syntax, unknown commands/types, undefined names, conversion failures,
type errors, index/key errors, I/O errors, and arithmetic errors are reported
with source location and a source-line caret. Likely misspellings may receive
a suggestion. Errors raised inside functions retain their original location
and include call frames; ordinary language diagnostics do not expose Python
tracebacks.

`assert <boolean> [message]` raises a source-located assertion error when the
condition is false. It can express preconditions and postconditions. The
optional message must resolve to a string.

Use `throw <value>` inside `try` blocks:

```hl
try
    throw "configuration is missing"
catch problem
    text output problem
finally
    text output "finished"
endtry
```

`catch` and `finally` are optional. A named catch variable receives a
dictionary with `kind`, `message`, `code`, `cause`, `stack`, and `value`; its
string form is the human-readable message, so `text output problem` keeps
working. Use `catch <kind> as <variable>` to handle one kind, or `catch` with no
name to handle any error; a non-matching kind rethrows. `finally` runs when
control leaves the protected block, including when a function returns. Catch
blocks handle language/runtime errors, not Python implementation defects.
`error <kind> <message> <dict-destination> [cause]` constructs an error value
explicitly. The `stack` field is plain data and never exposes a Python
traceback.

Files opened with `open`, file iterators, and native standard-library handles
are tracked by the runtime and closed at the end of file execution, including
those opened in function-local scopes. Use `close` for deterministic early
closure. Cleanup runs in reverse registration order, attempts every resource
even when one `close()` fails, and raises the first failure after all cleanup
has been attempted. Hosts can track any object with a `close()` method through
`Runtime.register_resource`, `close_resource`, and `close_resources`; see
[resource lifecycle](1.5-docs.md#resource-lifecycle). Closing an already closed
resource is a no-op.

Function calls are limited to a configurable `max_call_depth` (128 by default).
Collections are capped by `max_collection_size` (1,000,000 entries by default);
the check applies when a value is assigned or mutated. HTTP timeouts and
response sizes and subprocess timeouts and output sizes also have configurable
defaults and maxima. Hosts set them through `Runtime(...)`; programs can read
or update them with `std.sys.limits()` and `std.sys.set_limit(name, value)`.
Host memory exhaustion is reported as a source diagnostic with a sizing hint.

## Modules and packages

Local modules are resolved relative to the importing source file as
`<name>.yl` or `<name>/main.yl`. Dotted imports follow directories. A declared
package dependency resolves to that package's manifest entry. Modules execute
once per runtime; import cycles are errors. Imported functions are called
through their module namespace, and module variables share the runtime's
global scope.
Module-level functions are public by default. Declare a helper with
`func private define <name> ... endfunc` to prevent importers from calling it;
functions in that module can still call the helper. Private visibility is
limited to module-level functions.

Projects use `yuba.json` and `yuba.lock.json`. YubaLANG 1.5 accepts manifests
targeting runtime 1.2, 1.3, 1.4, or 1.5 and reads lockfile formats 1, 2, and 3.
Format 1 records direct dependencies, format 2 records path/Git dependency
graphs, and format 3 records registry releases, artifact hashes, and the
complete graph. Manifests may declare required capabilities in `features` and
use a YubaLANG runtime range such as `">=1.4 <2.0"` or `">=1.5"`; both are
checked before execution. Manifest-backed projects must declare `"async"` when
source uses async syntax or async APIs and `"ffi-v2"` when source uses FFI v2
syntax, `ffi abi`, or `import std.c`; standalone files without a manifest are
not gated. Capability names for bytecode, profiling, native acceleration,
function/HTML coverage, and DAP are accepted metadata. YubaLANG's package
commands write format 2 for path/Git dependencies; YubaPKG writes format 3 and
resolves path, Git, and registry dependencies. No fourth lockfile format is
added. YubaLANG can validate and import already-installed registry packages
from a format-3 lockfile without network access, but does not resolve or
download them. See the
[package guide](projects/package-manager.md#compatibility-matrix) and
[manifest features](projects/package-manager.md#manifest-features) for the
complete compatibility matrix and gating rules.

Bundled `std.*` modules resolve from the runtime before package or local
lookup. Other imports resolve dependencies from the nearest package manifest;
declared dependencies take precedence over local modules with the same name.
Runtime imports validate locked dependencies without network access. YubaLANG
package commands include:

```text
YubaLANG package init [directory]
YubaLANG package add <name> --path <path>
YubaLANG package add <name> --git <url> [--rev <revision>]
YubaLANG package install
YubaLANG package update [name]
YubaLANG package list
YubaLANG package check
YubaLANG package verify
YubaLANG package remove <name>
```

`package verify` is offline: it checks lock consistency and verifies cached
registry artifact hashes and installed package trees. It does not resolve or
download dependencies.

`YubaLANG run [project-directory] [-- arguments...]` runs the manifest entry
point and checks installed dependencies when the project declares them.
YubaLANG resolves path and Git dependencies; registry resolution and
installation are handled by YubaPKG. Imported modules execute with the
program's privileges; dependencies are not sandboxed. See the
[package guide](projects/package-manager.md) for registry setup and package-manager
details.

## Standard library

The bundled runtime provides the reserved `std.*` modules: `std.path`,
`std.fs`, `std.time`, `std.random`, `std.math`, `std.json`, `std.encoding`,
`std.process`, `std.http`, `std.socket`, `std.csv`, `std.url`, `std.hash`,
`std.regex`, `std.glob`, `std.tempfile`, `std.archive`, `std.sqlite`,
`std.uuid`, `std.decimal`, `std.statistics`, `std.logging`, `std.terminal`,
`std.env`, `std.io`, `std.sys`, and `std.c` (alias `c`). Import a module and
call its functions with `func call namespace.function`; see the
[standard-library reference](features/standard-library.md) for APIs, limits, and
security behavior. `std.c` provides typed wrappers over common host C-library
functions (`strlen`, `strcmp`, `strcpy`, `memcpy`, `memset`, `atoi`, `strtol`,
`sqrt`, `pow`, `sin`, `cos`, `malloc`, `calloc`, `realloc`, `free`, `time`,
`clock`, and `getenv`) with YubaLANG value checks, moved pointer handles for
allocation, and catchable `StdLibError` mapping for `errno` and return codes.
On 32-bit POSIX hosts with 64-bit `time_t`, `std.c.time` calls the runtime's
`__time64` entry point when available. Bundled modules do not appear in
manifests or lockfiles and are available
offline; only `std.http` and `std.socket` use the network.

The API baseline is 1.0 and follows the YubaLANG runtime version. Paths use
host-platform semantics, text APIs use strict UTF-8, and filesystem writes
avoid overwriting by default. Process execution uses argument arrays without a
shell and enforces time and output limits. HTTP uses verified TLS, bounded
redirects and responses, origin-aware credential stripping, streaming bodies
with demand-driven backpressure, and explicit timeouts. `std.socket` provides
IPv4 TCP client and listener primitives with bounded timeouts and payloads,
tracked close lifecycles, and explicit `socket-error`/`timeout-error` failures.
The 1.4 synchronous APIs keep their names, arguments, return shapes, limits, and
blocking behavior. Every `std.fs` operation has an `<operation>_async` variant,
`std.process` adds `run_async`, `std.http` adds `request_async` and the streaming
API, `std.socket` includes `_async` connect/listen/accept/send/receive/close
variants, and `std.time` adds `sleep_async` and `advance`. Async variants are
eager `AsyncTask` wrappers that capture exceptions on the task rather than
moving work to background threads; see
[async functions and tasks](#async-functions-tasks-and-await) and the
[standard-library reference](features/standard-library.md#asynchronous-standard-library-apis)
for signatures, deterministic test paths, and 1.4 migration notes.
CSV parsing/formatting, URL and query-string helpers, and SHA-256 text, byte,
and file utilities are also available through `std.csv`, `std.url`, and
`std.hash`. `std.regex` and `std.glob` cover pattern matching and path
expansion; `std.tempfile` and `std.archive` cover temporary resources and ZIP
files; `std.sqlite` provides parameter binding and transactions; `std.uuid` and
`std.decimal` provide identifiers and exact decimal arithmetic;
`std.statistics` summarizes numeric data; `std.logging`, `std.terminal`,
`std.env`, and `std.io` cover diagnostics, ANSI styling, environment access, and
standard streams. `std.sys` reports and updates runtime limits. Resource-backed
handles use the same deterministic cleanup protocol as files; streaming HTTP
bodies and TCP streams/listeners register with the runtime and close
idempotently. The
[extended standard-library example](../examples/extended_standard_library.yl)
exercises representative APIs from these modules.

## Developer tools

### REPL

Start with `YubaLANG repl` (or `YubaLANG repl --debug` to attach the debugger).
The REPL maintains variables and functions across commands, collects multiline
`if`, `func`, `async func`, `loop`, `try`, `match`, `defer`, `record method`,
and `record constructor` blocks, supports `:help`, `:type`, `:doc`, `:load`,
`:save`, `:history`, `:debug`, and `:reset`, and accepts `exit` or `quit` to
leave. Enter `reset` to close tracked files and start with a fresh runtime.
End-of-file discards an incomplete block with a notice. See the
[REPL guide](tools/repl.md).

### Debugger

The host API in `lang.debugger` provides line breakpoints, continue, step into,
step over, and step out. Attach a `Debugger` to a `Runtime`; its synchronous
callback receives a `DebugEvent` before each stopped statement, including the
source location, call stack, function depth, and a read-only shallow snapshot
of visible variables. A callback can block to pause execution and select the
next action through the debugger methods.

Debugger events also expose async task snapshots through `DebugEvent.tasks`
(a tuple of `DebugTask` values with task id, name, status, state, cancellation
and await flags, and source location) and include them as a `tasks` array in
the JSON event stream. `DebugEvent` provides `suspend_task`, `resume_task`, and
`cancel_task` callbacks, backed by `Debugger.list_tasks(runtime)`,
`Debugger.suspend_task(runtime, id_or_name)`,
`Debugger.resume_task(runtime, id_or_name)`, and
`Debugger.cancel_task(runtime, id_or_name)`. Tasks can be selected by numeric
id (optionally prefixed with `#`) or by exact/case-insensitive name. Suspending
a pending timer task prevents it from firing or satisfying depends until
resumed; cancelling requests cancellation and drops pending timers.

`YubaLANG debug [--break [file:]line]... <file.yl>` provides an interactive
terminal frontend over the same hooks. It supports breakpoints, continue, step,
next, finish, stack, variables, source listing, `tasks`, `suspend`, `resume`,
`cancel`, and quit, writing prompts to standard error so program output is
unchanged. Task commands accept an id or name and keep the frontend's local
snapshot updated after each action. `YubaLANG debug --dap [file.yl]` serves the
Debug Adapter Protocol over stdio with conditional/exception breakpoints,
stepping, stack/scopes/variables/evaluate/source, async task threads, output
events, terminate, and disconnect; function breakpoints, variable mutation,
and restart are not supported. See the
[debugger section](1.5-docs.md#debugger-hooks-and-interactive-frontend) and
the [debugger guide](tools/debugger.md). The
async task behavior is covered by
`tests.test_debugger.DebuggerTests.test_events_list_tasks_and_expose_task_controls`
and
`tests.test_debugger_frontend.DebuggerFrontendTests.test_async_task_commands_list_suspend_resume_and_cancel`.

### Test runner

Tests are `.yl` files paired with sibling `.expected.txt` files. Their exact
standard output is compared in separate interpreter processes. The runner
supports:

```text
YubaLANG test [--filter PATTERN|-k PATTERN] [--json|--tap] [--coverage]
    [--jobs N] [--timeout SECONDS] [--junit PATH] [--min-coverage PERCENT]
    [--coverage-html DIR] [--debug-events PATH] [file-or-directory]
```

The default directory is `tests/cases` and the default per-test timeout is 10
seconds. `--timeout SECONDS` changes the positive timeout budget. Text output
includes unified diffs for mismatches. JSON output reports the path, filter,
counts, test names, statuses, details, expected output, and actual output.
With `--coverage`, each test also runs with the `YUBALANG_COVERAGE_FILE` side
channel enabled, and the report adds executable-line hit counts, per-file
percentages, and uncovered line numbers. Coverage is opt-in; without the flag
the output and JSON report are unchanged. The interpreter writes the side
channel named by `YUBALANG_COVERAGE_FILE` as
`{"version": 1, "files": {"<source>": {"<line>": <hits>}}}`, and the runner
reports an overall percentage, per-file percentages, and uncovered lines. A
line is executable when it contains a statement; blank lines, comments, and
block terminators are excluded. Branch coverage adds a `branches` summary and
function coverage counts declared functions, record methods, and record
constructors (including private and async functions) with a `functions`
summary and uncovered function names. The interpreter side channel keeps its
existing shape and adds `branches`/`functions` maps when present.
`--coverage-html DIR` or `--coverage-html=DIR` enables coverage and writes a
deterministic static `index.html` plus per-file pages named from the source
path with characters other than letters, digits, `-`, and `_` replaced by `_`.
JSON reports add a
`coverage` object without changing the default report shape. Results are
assembled in deterministic discovery order even with `--jobs`. See the
[test runner and coverage guide](tools/test-runner.md).

Timeouts are async-aware. The runner passes the timeout to setup/teardown
hooks and subprocess and in-language cases via `YUBALANG_TEST_TIMEOUT`; the
interpreter installs it as a cooperative `Runtime` deadline (and selects the
reference interpreter whenever a deadline is active) and each
in-language test also receives a per-test budget with cleanup. A test that
exceeds its budget is reported as `ERROR` with `timed out after ...` plus
runtime async diagnostics (`tasks=... pending=... suspended=...
unawaited_errors=... timers=... now=...`) and any partial standard output. In
`finally`, in-language tests cancel pending tasks created by the test and close
resources registered during it in reverse order; unawaited failed tasks turn a
PASS into `FAIL` with `unhandled async task failure: ...`. Output tests and
hooks run under a host grace of `max(20.0, min(30.0, timeout * 0.25))` seconds so
the interpreter can start and self-diagnose before the host kills the process;
host timeout details include captured partial output when available. Non-async
tests keep their existing pass/fail output and expected-output comparison.

Deterministic test paths:
`tests.test_runner.TestRunnerTests.test_in_language_timeout_cancels_tasks_and_cleans_resources`,
`test_in_language_unhandled_task_failure_is_reported`,
`test_cli_in_language_timeout_reports_partial_output`,
`test_cli_output_timeout_reports_partial_output_and_diagnostics`,
`test_cli_setup_hook_timeout_reports_diagnostics`, and
`test_subprocess_timeout_detail_includes_partial_output`.

### Formatter

`YubaLANG fmt --write <file-or-directory>` formats `.yl` files; `--check`
reports files that would change without modifying them. It normalizes block
indentation to four spaces, preserves statement text and comments, and
requires valid quoting and matched block structure. Async syntax, including
`async func` and `async func private define` blocks, nested `if`/`loop`/
`try`/`match` blocks, and `await` initializers, formats idempotently without
altering program output. The 1.5 block rules also cover `defer`/`enddefer`,
`record method`/`endmethod`, `record constructor`/`endconstructor`, and
`test`/`endtest`, while preserving single-line `defer close <variable>` and
reporting unclosed or mismatched blocks with the expected terminator.
Idempotence, parse, and output-preservation tests cover deterministic fuzz
inputs and the full example catalog. See the
[formatter guide](tools/formatter.md) and
`tests.test_formatter.FormatterTests.test_formats_async_functions_blocks_and_await_idempotently`.

### Bytecode engine and cache

The experimental VM in `lang/bytecode.py` compiles validated commands and
expressions to a versioned JSON-described instruction format with source maps
and executes them with authoritative runtime checks. Lowering reuses the
existing tokenizer, validators, and parsed trees; unsupported regions delegate
to the reference interpreter through `RAW_LINES`/`EVAL_SOURCE`, and compile
failures fall back to the interpreter. `--engine`, `YUBALANG_ENGINE`, and the
`engine=` API options select `auto`, `interpreter`, or `bytecode`. The
validation-first per-user cache stores derived JSON artifacts keyed by source
hash and version fields, ignores corrupt/stale/mismatched entries, writes
atomically, and is not a package installation or code-distribution mechanism.
See the [bytecode engine and cache guide](tools/bytecode.md) for the format,
selection rules, cache trust model, and fallback behavior.

### Benchmarks

`py -3 tools\benchmark.py` measures process startup, interpreter time, traced
Python allocations, synthetic function/arithmetic/collection workloads, and
runnable example workloads. `--runs` and `--iterations` adjust samples and
workload size; `--json` selects machine-readable output. Traced allocations
are not process RSS. The [runtime performance report](tools/performance.md)
records the 1.4 baseline, the 1.5 interpreter-speed results, and the 1.5
bytecode-engine comparison; the [profiling guide](tools/profiling.md) explains
how to use `YubaLANG profile <file.yl>` to identify hot commands and functions,
inspect allocation and collection summaries, and optionally trace calls,
imports, resource cleanup, and task scheduling. `commands.hot` and `functions.hot` lists are sorted by self time first, so the
first command is the best place to start even without Python knowledge.
`total_seconds` is inclusive time including nested calls; `self_seconds`
excludes nested command/function time. High `max_seconds` marks one expensive
call, while high `total_seconds` with calls spread across many invocations
marks repeated work. The profile command always runs the authoritative
interpreter so every command and trace event is attributed consistently.
`--json` emits a versioned report, while `--output PATH` writes it separately
from normal program stdout, and `--trace` adds `call`, `import`,
`resource_cleanup`, and `task_scheduling` events from the async scheduler.
The guide also covers the benchmark and Python's built-in profiler for
host-level bottlenecks. The Milestone 1 optimizations cache parsing and type
information,
intern names, use typed assignment/arithmetic/comparison and lazy
mutation-validation fast paths, cache import metadata, and remove avoidable
standard-library copies while preserving diagnostics and error locations.

### Native acceleration

An optional CPython C extension (`lang/_native.c`, loaded by `lang/native.py`)
accelerates only common interpreter hot paths: command-line tokenization,
simple integer/name binary expression evaluation, counted-loop validation,
exact-int variable assignment, sequence indexing, and unconstrained list append.
Every helper returns either an exact equivalent value or the exported `FALLBACK`
sentinel, at which point the authoritative tree-walking Python path runs; values,
diagnostics, source locations, and cleanup order are identical either way.
Native acceleration is never required for correctness.

`YUBALANG_NATIVE` selects the mode: `auto` (the default) loads a matching cached
or prebuilt extension if present without compiling; `on` (also `1`, `true`,
`enabled`, or `build`) loads it and builds on demand when missing; `off` (also
`0`, `false`, `disabled`) disables it. `YUBALANG_NATIVE_BUILD=1` requests a
build in `auto` mode, `YUBALANG_CC` overrides the compiler command, and
`YUBALANG_NATIVE_CACHE_DIR` (or `YUBALANG_CACHE_DIR`) redirects the per-user
cache under `native/`. Build explicitly with `py -3 tools/build_native.py`
(`--force` rebuilds, `--check --json` reports availability). A pure-Python
install works without a compiler; missing compilers or corrupt/stale cached
artifacts fall back silently to Python. `lang.native.status()` reports the
selected mode, load state, path, and error; `lang.native.reset_backend()` is a
test/embedding helper for switching modes in one process. Differential tests in
`tests/test_native.py` compare native-enabled and native-disabled runs across
targeted programs, the conformance corpus, examples, and the full test suite.
See the [performance guide](tools/performance.md#native-acceleration) for build
commands and measured results.

## Language server

Start with `YubaLANG --lsp` (or `py -3 YubaLANG.py --lsp` in a checkout). The
stdio LSP provides diagnostics, go-to-definition, hover, completion, signature
help, references, rename, document/workspace symbols, semantic tokens, folding
ranges, inlay hints, call hierarchy, and typo quick fixes. Async syntax is
stable across completion (including `await`), hover documentation for async
commands and types, semantic tokens (including `await` and `private`), and
folding for async functions and blocks; see
`tests.test_lsp.LanguageServerTests.test_async_completion_hover_semantic_tokens_and_folding`.
It supports full and ranged document changes, rejects stale versions, and
clears state on close. The server indexes `.yl` files under initialized
workspace folders on demand, caches them by modification time, and invalidates
entries on open, change, close, and watched-file notifications. Workspace
symbols, completion, unique definition lookup, references, and rename therefore
include top-level declarations in unopened files. Workspace-wide references and
rename are limited to top-level variables, functions, and record types; locals
and parameters remain limited to open documents for rename safety. The index
skips hidden and dependency directories and files larger than 1 MiB. In
projects, the server resolves imports from the nearest manifest and checked
lockfile without network access, and provides read-only language features for
public dependency functions. The server advertises an experimental test
explorer (`experimental.testExplorer` with `yubalang/listTests` and
`yubalang/runTests`) that lists in-language `test` blocks and runs them with
optional `filter`, `coverage`, and `timeout` parameters. Diagnostics from
parsing, checking, and project imports are sorted deterministically by range,
severity, code, and message and include the published document `version` when
known; the workspace index caches parsed files by modification time so repeated
large-workspace queries reuse cached entries. The server does not execute
source. Diagnostics carry the same stable `code` values as `check --json` and
use LSP severity `1` for errors and `2` for warnings. VS Code requires a
generic LSP client extension. See
[language server setup](tools/language-server.md).

## Native C interface

YubaLANG FFI v2 calls a local C library using explicit descriptors:

```text
ffi call <library-path> <symbol> <return-type> [<argument-type> <value> ...]
         [varargs <argument-type> <value> ...]
         [-> <destination>] [calling=cdecl]
         [error <kind> <comparison> <code>]
         [error errno <kind> <comparison> <code>]

ffi abi <library-path> <symbol> <return-type> [<argument-type> ...] [varargs]
        [-> <dict-destination>] [calling=cdecl]
```

Descriptors are single whitespace-free tokens. Supported types are `i8`,
`i16`, `i32`, `i64`, `u8`, `u16`, `u32`, `u64`, `f32`, `f64`, `bool`,
`size_t`, `isize`, and `usize`, plus `void` for returns only; `cstring` for
NUL-terminated UTF-8 strings; `borrow<ptr<T>>`, `mut<ptr<T>>`, and
`owned<ptr<T>>` for explicitly annotated pointers to scalars, structs, arrays,
`cstring`, `void`, or another `ptr<T>` (pointer-to-pointer); `out<T>` for
scalar, struct, fixed-array, `cstring`, `ptr<T>`, or `owned<ptr<T>>` output
parameters; `array<E,N>` for fixed arrays (lists copy in and write back, while
`bytearray` `u8`/`i8` arrays alias storage without a copy); `struct<RecordName>`
for non-generic records with `int` (`i64`), `float` (`f64`), `bool`, and nested
C-compatible record fields; and `callback<ret(arg,...)>` for scalar/`cstring`
callbacks that run only synchronously on the calling thread during the active
`ffi call`.

Variadic calls append `varargs` followed by explicit per-argument type/value
pairs. Variadic arguments may be scalars, `cstring`, or ownership-annotated
pointers; structs by value, fixed arrays, `out<...>`, callbacks, and `void` are
rejected. C default promotions apply (`f32` to `double`, `bool` and narrow
integers to `int`) and ownership/lifetime rules are unchanged. Raw `ptr<T>`
arguments or returns, nested fixed arrays, fixed-array returns, and callback
returns from C are rejected before the native call with actionable diagnostics.

`owned<ptr<T>>` returns an opaque `pointer` handle whose ownership moves when
passed as an owned argument; consumed handles cannot be reused and no memory is
freed implicitly. `mut` and `out` write changes back after a successful call;
`borrow` does not. Callbacks capture exceptions and re-raise them after the
native call, and escaped or wrong-thread callback invocations become `ffi-error`
violations. The async interaction rules in the async section apply.

`ffi call` accepts `error <kind> <comparison> <code>` on integer returns to raise
a catchable error of that kind with code `ffi-error` and the native return code
in the error `value` field. `error errno <kind> <comparison> <code>` maps the
host `errno` read immediately after the native call, with the native errno in
`value`. Only `calling=cdecl` is supported; other conventions fail with guidance
for 32-bit Windows shims. `ffi abi` validates host platform, machine, pointer
width, byte order, calling convention, variadic form, symbol metadata, and
computed struct layouts in a YubaLANG dictionary. The portable test matrix runs
on Windows, Linux, and macOS. The typed `std.c` wrappers described under the
standard library cover common string, memory, conversion, math, allocation,
time, and environment calls without hand-written per-program bindings.

FFI v2 remains the only in-process native extension boundary in 1.5. The
non-C extension evaluation recommends deferring WASM and a first-class extension
protocol, preferring a documented subprocess protocol if a concrete non-C need
arises. Native code can crash or corrupt the process; call only trusted
libraries and match declarations exactly. See the
[C ABI guide](features/c-abi.md) for ownership, platform differences, crash risk,
safe wrapper patterns without automatic binding generation, and migration from
the 1.4 narrow bridge.

## Runtime behavior and limitations

- Modules, path dependencies, and native libraries are not a security
  sandbox; they may perform operations with the process's privileges.
- Mutable lists, dictionaries, sets, bytearrays, and records are shared by
  reference when aliased. Typed generic collection mutations are checked
  against annotations reachable through those aliases.
- Strings, tuples, and bytes are immutable. Assignment does not copy values;
  collection literals and collection-producing built-ins create a new outer
  container without deep-copying its elements, so a tuple may contain shared
  mutable values.
- Function calls in expressions support user-defined and imported
  standard-library functions, plus `range(...)` and `set()`. Expressions also
  support attribute/index/slice access, method receivers, lambdas, optional
  chaining, null-coalescing, and `*`/`**` unpacking. Static inference is
  conservative, and dynamic values may evade static diagnostics while remaining
  subject to runtime checks.
- There is no project build command or record inheritance. Milestone 4
  provides deterministic single-threaded concurrency: eager `async func`
  tasks, `spawn`, `await`, task groups, cancellation tokens, bounded and
  unbounded channels, `select`, deadlines, timers and `VirtualClock`, and
  asynchronous standard-library wrappers with streaming HTTP and TCP sockets.
  There is no parallel thread pool or preemptive scheduling, and blocking
  standard-library calls inside async functions are diagnosed with
  `blocking-call-in-async`. An
  experimental hybrid bytecode VM is available behind the engine
  switch while the interpreter remains the reference and fallback; unsupported
  regions delegate to the interpreter. User-defined generics, record methods,
  code-running constructors, generators, and defer blocks remain implemented by
  the interpreter.
- Resources registered with the runtime, including file iterators, streaming
  HTTP bodies, TCP streams and listeners, and the resources behind other
  standard-library handles, are closed deterministically in reverse order. Use
  `close` for a file or iterator and the module's close function for archive,
  SQLite, logging, HTTP stream, and socket handles; repeated close is a no-op.
  Task cancellation and timeout cleanup still unwind scopes, resources, and
  `defer` actions.
- Dictionaries preserve insertion order; sets do not promise iteration order.
  Sorted standard-library results are stable and locale-independent. Raw hash
  values and `id()` values are not stable across runs.
- FFI v2 pointers require explicit `borrow`, `mut`, or `owned` annotations and
  never free native memory implicitly. Callback pointers are valid only during
  the same-thread synchronous call; async code cannot use callbacks, variadic
  arguments require explicit per-call types, and unsupported signatures fail
  before invoking native code where detection is possible. `std.c` allocation
  handles follow the same moved-handle rules.
- Native acceleration is an optional performance layer; every accelerated path
  falls back to Python and preserves values, diagnostics, source locations, and
  cleanup order. Pure-Python installs need no C compiler or extension.

## Versioning, governance, and future directions

Language and runtime changes follow these rules:

- Propose a syntax or runtime change with its motivation, alternatives,
  compatibility impact, and tests before implementation. Accepted behavior
  must be documented in the versioned reference and the master reference.
- Patch releases fix defects without intentionally changing documented
  behavior. Minor releases add compatible syntax, APIs, and tools. Breaking
  syntax or runtime changes require a major version and migration guidance.
- A deprecation must name its replacement, be documented in migration notes,
  and remain available for at least one subsequent minor release before
  removal.
- Changes to the YubaLANG/YubaPKG boundary must update the compatibility
  matrix and include cross-tool integration coverage.

The 1.4 design remained interpreter-only. YubaLANG 1.5 adds an experimental
hybrid bytecode engine and validation-first cache behind an engine switch while
keeping the optimized interpreter as the reference implementation; benchmark
gates and differential tests govern it. 1.5 delivers deterministic
single-threaded concurrency and asynchronous I/O: eager async functions and
await expressions, FIFO scheduling, timers and a virtual clock, cancellation,
structured groups, channels, select, deadlines, streaming HTTP bodies with
backpressure, TCP socket primitives, async standard-library variants, and
async-aware debugger and test-runner support. FFI v2, `std.c`, and optional
native acceleration extend the native boundary, and the tooling suite adds DAP,
LSP test explorer/diagnostics/caching, function and HTML coverage, formatter
block and idempotence coverage, and manifest feature gating for `async` and
`ffi-v2`. Records gained field defaults and named construction, methods, and
code-running constructors; inheritance remains outside 1.5.
The current package workflow does not build generated code or native
dependencies into application bundles; that scope remains gated on concrete
distribution needs. The C ABI remains the only in-process native extension
boundary; the 1.5 non-C extension evaluation recommends keeping WASM and a
first-class extension protocol deferred and preferring a documented subprocess
protocol first if a concrete need appears.

For an introductory path, begin with the [getting-started guide](guides/getting-started.md)
and [documentation guide](index.md), then
refer to [built-ins](features/builtins.md), [projects](projects/package-manager.md),
[formatting](tools/formatter.md), [debugging and DAP](tools/debugger.md),
[testing and coverage](tools/test-runner.md), [REPL](tools/repl.md),
[installation](setup/install.md), [1.4 to 1.5 migration](releases/1.5-migration.md),
[1.5.0 release notes](releases/1.5-release-notes.md), and
[examples](guides/examples.md).
