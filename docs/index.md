# YubaLANG documentation

Use this page to find a guide by task. The [master reference](master-reference.md)
is the consolidated reference for the current language, runtime, and tools.
The [1.5 language reference](1.5-docs.md) describes the shipped 1.5 language
specification; consult the [1.4 to 1.5 migration notes](releases/1.5-migration.md)
when updating code from 1.4 and the
[1.3 to 1.4 migration notes](releases/1.4-migration.md) for older code.
YubaLANG 1.5 is complete. The completed 1.5 checklist is
[todo.md](../todo.md), the 1.5 narrative record is the
[1.5 roadmap](roadmap/1.5.md), and the following releases are in the
[1.6+ roadmap](roadmap/1.6.md). Milestones 0 through 6 are complete; see the
[1.5 interpreter-speed report](tools/performance.md#15-interpreter-speed-report),
the [1.5 bytecode-engine report](tools/performance.md#15-bytecode-engine-report),
the [profiling guide](tools/profiling.md), the
[bytecode engine and cache guide](tools/bytecode.md), the
[standard library](features/standard-library.md#asynchronous-standard-library-apis)
plus the [master reference](master-reference.md#async-functions-tasks-and-await)
for deterministic concurrency and async I/O APIs, and the
[C ABI guide](features/c-abi.md) for FFI v2 descriptors, ownership, callbacks,
variadic calls, `errno` mapping, `std.c` wrappers, ABI validation, and migration
from the 1.4 narrow bridge. The
[performance guide](tools/performance.md#native-acceleration) documents the
optional native acceleration extension, its build and disable modes, and the
accelerated hot paths. The [debugger guide](tools/debugger.md),
[test runner and coverage guide](tools/test-runner.md),
[REPL guide](tools/repl.md), [language server guide](tools/language-server.md),
and [formatter guide](tools/formatter.md) cover the 1.5 tooling additions.

Supporting documents are grouped into `guides/`, `features/`, `projects/`,
`tools/`, `setup/`, and `releases/`. The versioned language reference and
master reference remain at the top level.

## Start learning

1. [Install or update YubaLANG](setup/install.md).
2. Follow [Getting started](guides/getting-started.md) and run the example.
3. Try the interactive interpreter with `YubaLANG repl`.
4. Choose a program from the [runnable example catalog](guides/examples.md).

## Learn and look things up

- [Master reference](master-reference.md): language, runtime, commands, and
  developer tools.
- [1.5 language reference](1.5-docs.md): versioned grammar, expressions,
  types, async functions, FFI v2, bytecode, tooling, and runtime semantics.
- [Built-ins](features/builtins.md): function signatures and examples.
- [Syntax and built-in cheat sheet](features/cheatsheet.md): compact syntax,
  commands, and CLI quick reference.
- [Standard library](features/standard-library.md): bundled `std.*` modules,
  API behavior, limits, and stability policy.
- [Diagnostics](features/diagnostics.md): stable error and warning codes,
  severities, check modes, and JSON output.
- [Examples](guides/examples.md): runnable programs and what each demonstrates.

## Build and maintain projects

- [Projects and packages](projects/package-manager.md): manifests, imports,
  lockfiles, and YubaLANG/YubaPKG compatibility.
- [Multi-module tutorial](projects/project-tutorial.md): a worked
  local-package project.
- [Formatter](tools/formatter.md): check and format `.yl` files, including
  `defer`, record member, and `test` blocks.
- [Language server](tools/language-server.md): editor integration, test
  explorer, deterministic diagnostics, and supported LSP features.
- [Debugger and DAP](tools/debugger.md): interactive debugging, async task
  controls, Debug Adapter Protocol, and host hooks.
- [Test runner and coverage](tools/test-runner.md): output and in-language
  tests, hooks, timeouts, function/HTML coverage, and report formats.
- [REPL](tools/repl.md): interactive sessions, multiline blocks, commands, and
  debugger attachment.
- [Installation and releases](setup/install.md): platform targets and install/update
  instructions.
- [Building custom binaries](setup/building-custom-binaries.md): native
  PyInstaller builds for platforms and architectures outside the official
  release matrix, including Tier 1 and Tier 2 emulated architecture CI.
- [Runtime performance](tools/performance.md): benchmarks, 1.5 interpreter-speed, bytecode-engine, and native-acceleration reports, and measurement details.
- [Bytecode engine and cache](tools/bytecode.md): experimental VM, engine switch, instruction format, validation-first cache, and trust model.
- [Profiling guide](tools/profiling.md): finding the next bottleneck with YubaLANG profile reports, the benchmark harness, and Python's built-in profiler.

## Interoperability and version history

- [Calling native C functions](features/c-abi.md).
- [1.4 to 1.5 migration notes](releases/1.5-migration.md).
- [1.5.0 release notes](releases/1.5-release-notes.md).
- [1.3 to 1.4 migration notes](releases/1.4-migration.md).
- [1.4.0 release notes](releases/1.4-release-notes.md).
- [1.2 to 1.3 migration notes](releases/1.3-migration.md).
- [1.3.0 release notes](releases/1.3-release-notes.md).

## Roadmap

- [YubaLANG 1.4 roadmap](roadmap/1.4.md): delivered language ergonomics,
  diagnostics, standard-library, and tooling work. The completed checklist is
  archived in [1.4-checklist.md](roadmap/1.4-checklist.md).
- [YubaLANG 1.5 checklist](../todo.md): the completed canonical checklist for
  interpreter speed, bytecode execution, async concurrency, FFI v2, and tooling.
- [YubaLANG 1.5 roadmap](roadmap/1.5.md): delivered 1.5 evidence, targets,
  dependencies, and release gates.
- [YubaLANG 1.6+ roadmap](roadmap/1.6.md): application build/bundle,
  distribution, tooling maturity, and the directional 1.7 and 2.0 horizons.
- [YubaLANG feature backlog](roadmap/features.md): long-term language,
  runtime, tooling, and ecosystem candidates that are not committed to a
  release.

Standalone release executables are available for Windows x64, Linux x64,
macOS Intel, and macOS Apple Silicon, and bundle Python. Running from source
requires Python 3.10 or newer; Git is needed only for Git dependencies.
See [installation](setup/install.md) for platform targets and build details.
