# YubaLANG documentation

Use this page to find a guide by task. The [master reference](master-reference.md)
is the consolidated reference for the current language, runtime, and tools.
The [1.4 language reference](1.4-docs.md) describes the versioned language
specification; consult the [1.3 to 1.4 migration notes](releases/1.4-migration.md)
when updating code from 1.3. YubaLANG 1.4 is complete; the reference documents
the shipped behavior, and future work is tracked in the
[1.5 roadmap](roadmap/1.5.md).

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
- [1.4 language reference](1.4-docs.md): versioned grammar, expressions,
  types, enums, matching, control flow, resource lifecycle, and runtime
  semantics.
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
- [Formatter](tools/formatter.md): check and format `.yl` files.
- [Language server](tools/language-server.md): editor integration and
  supported LSP features.
- [Installation and releases](setup/install.md): platform targets and install/update
  instructions.
- [Building custom binaries](setup/building-custom-binaries.md): native
  PyInstaller builds for platforms and architectures outside the official
  release matrix, including Tier 1 and Tier 2 emulated architecture CI.
- [Runtime performance](tools/performance.md): benchmarks and measurement details.

## Interoperability and version history

- [Calling native C functions](features/c-abi.md).
- [1.3 to 1.4 migration notes](releases/1.4-migration.md).
- [1.4.0 release notes](releases/1.4-release-notes.md).
- [1.2 to 1.3 migration notes](releases/1.3-migration.md).
- [1.3.0 release notes](releases/1.3-release-notes.md).

## Roadmap

- [YubaLANG 1.4 roadmap](roadmap/1.4.md): delivered language ergonomics,
  diagnostics, standard-library, and tooling work. The completed checklist is
  [todo.md](../todo.md).
- [YubaLANG 1.5 roadmap](roadmap/1.5.md): planned interpreter speed, bytecode
  execution, async concurrency, and FFI v2.
- [YubaLANG feature backlog](roadmap/features.md): long-term language,
  runtime, tooling, and ecosystem candidates.

Standalone release executables are available for Windows x64, Linux x64,
macOS Intel, and macOS Apple Silicon, and bundle Python. Running from source
requires Python 3.10 or newer; Git is needed only for Git dependencies.
See [installation](setup/install.md) for platform targets and build details.
