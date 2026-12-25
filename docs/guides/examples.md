# Runnable examples

Each output-based example is checked against its paired `.expected.txt` file
by the test suite. Run one with `YubaLANG test examples\<name>.yl` on Windows,
or `YubaLANG test examples/<name>.yl` on macOS/Linux. The runner executes a
program with its own directory as the working directory, so relative file
paths in an example resolve from that directory.

| Program | Demonstrates |
| --- | --- |
| [Getting started](../../examples/getting-started.yl) | Variables, comparisons, conditionals, and functions. |
| [Functions](../../examples/functions.yl) | Function parameters, return values, and `filter`. |
| [Collections](../../examples/collections.yl) | Sorting, slicing, and aggregation. |
| [Strings and iteration](../../examples/strings_and_iteration.yl) | Unicode character helpers and `enumerate`. |
| [File I/O](../../examples/file_io.yl) | Opening, reading, and closing a text file. |
| [Error handling](../../examples/error_handling.yl) | `throw`, `catch`, and `finally`. |
| [Standard library](../../examples/standard_library.yl) | Importing path, JSON, and math modules. |
| [Standard-library data](../../examples/standard_library_data.yl) | CSV, URL, and SHA-256 utilities. |
| [Extended standard library](../../examples/extended_standard_library.yl) | Regex, globbing, temporary files, archives, SQLite, UUIDs, decimal arithmetic, statistics, logging, terminal styling, environment access, streams, and runtime limits. See the [standard-library reference](../features/standard-library.md). |
| [Modules](../../examples/modules/main.yl) | Importing and calling a namespaced local module. |
| [Testing](../../examples/testing/smoke.yl) | A minimal output fixture for `YubaLANG test`. |
| [Generics](../../examples/generics.yl) | Generic functions and generic records. |
| [Record methods](../../examples/record_methods.yl) | A record constructor and instance method. |
| [Generators](../../examples/generators.yl) | Yielding values for collection iteration. |
| [Deferred cleanup](../../examples/defer.yl) | LIFO cleanup with `defer` blocks. |
| [Language ergonomics](../../examples/language_ergonomics.yl) | Type aliases, enums and matching, defaulted records, constants, collection loops, destructuring, lambdas, optional chaining, null-coalescing, and unpacking. |
| [C ABI](../../examples/ffi_add.yl) | Calling native C functions by value, mutable pointer, and variadic signature. See the [C ABI guide](../features/c-abi.md) to build the library for your platform. |

Run the testing example with `YubaLANG test examples/testing`. The
[multi-module project tutorial](../projects/project-tutorial.md) adds a local package
dependency and runs an output test. Native interop needs a C compiler and
platform-specific library names, as described in the C ABI guide.
