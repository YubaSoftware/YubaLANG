# YubaLANG
A fast programming language with a hierarchical syntax built for modern programming.

## Documentation

Start with the [documentation guide](docs/index.md) to choose a path.

### Learn the language

- [Getting started](docs/guides/getting-started.md)
- [YubaLANG 1.4 language reference](docs/1.4-docs.md)
- [Master feature reference](docs/master-reference.md)
- [Built-in function reference](docs/features/builtins.md)
- [Standard library](docs/features/standard-library.md)
- [Runnable example catalog](docs/guides/examples.md)

### Build projects and use tools

- [Projects, imports, and package management](docs/projects/package-manager.md)
- [Multi-module project tutorial](docs/projects/project-tutorial.md)
- [Formatting source files](docs/tools/formatter.md)
- [Language server and editor setup](docs/tools/language-server.md)
- [Diagnostics, codes, and check modes](docs/features/diagnostics.md)
- [Installation](docs/setup/install.md)
- [Building custom platform binaries](docs/setup/building-custom-binaries.md)

### Interoperability and release history

- [Calling C functions](docs/features/c-abi.md)
- [Runtime performance](docs/tools/performance.md)
- [1.3 to 1.4 migration notes](docs/releases/1.4-migration.md)
- [1.4.0 release notes](docs/releases/1.4-release-notes.md)
- [1.2 to 1.3 migration notes](docs/releases/1.3-migration.md)
- [1.3.0 release notes](docs/releases/1.3-release-notes.md)
- [1.4 roadmap (completed)](docs/roadmap/1.4.md)
- [1.4 checklist (archived)](docs/roadmap/1.4-checklist.md)
- [1.5 checklist (active)](todo.md)
- [1.5 roadmap](docs/roadmap/1.5.md)
- [1.6+ roadmap](docs/roadmap/1.6.md)
- [YubaLANG feature backlog](docs/roadmap/features.md)

From a source checkout, run `py -3 YubaLANG.py check <file.yl>` for
non-executing syntax and statically detectable type diagnostics. Add `--strict`
or `--deny-warnings` for CI, `--json` for machine output, and
`py -3 YubaLANG.py explain <code>` for a diagnostic description. For projects,
run `py -3 YubaLANG.py run .`; for an interactive session, run
`py -3 YubaLANG.py repl`.
Profile one program with `py -3 YubaLANG.py profile <file.yl>`; add `--json`
or `--output PATH` for machine-readable or file output.
Milestone 4 deterministic concurrency and asynchronous I/O are complete:
`async func`/`await`, `spawn`, task groups, cancellation, bounded/unbounded
channels, `select`, deadlines, virtual-clock timers, async filesystem/process/
HTTP/socket APIs, streaming HTTP bodies with backpressure, TCP socket helpers,
async-aware debugger and test-runner diagnostics, and stable async formatter/LSP
support. See the [standard library](docs/features/standard-library.md) and
[master reference](docs/master-reference.md#async-functions-tasks-and-await) for
APIs, ordering/fairness guarantees, deterministic test paths, and 1.4 migration
notes.
Milestones 5 and 5b (broad C ABI and native hot paths) are complete: FFI v2 adds
explicit scalar, `cstring`, pointer ownership, fixed-array, struct,
out-parameter, callback, pointer-to-pointer, and variadic descriptors; `errno`
and error-code mapping; calling-convention checks; `ffi abi` validation;
actionable unsupported-signature diagnostics; and a documented manual
safe-wrapper pattern. The typed `std.c` module (alias `c`) wraps common libc
and math calls, and an optional CPython native extension accelerates hot
interpreter paths while falling back to the authoritative Python interpreter.
See the [C ABI guide](docs/features/c-abi.md) for ownership, callback
lifetime/thread/async rules, platform differences, crash risk, non-C extension
recommendation, and migration from the 1.4 narrow bridge, and the
[performance guide](docs/tools/performance.md#native-acceleration) for native
acceleration modes, builds, and measured results.

## License

YubaLANG is available under the custom [Yuba Non-Commercial Software
License](LICENSE). It permits copying, modification, and redistribution for
non-commercial purposes with attribution. Commercial use requires prior
written permission. This is a source-available license, not an OSI-approved
open-source license.