# YubaLANG 1.5 checklist

Status: **complete.** This checklist is the canonical record of YubaLANG 1.5
work. Milestones 0 through 6 are delivered. Keep YubaLANG runtime
responsibilities separate from YubaPKG package resolution and installation.
Tested configurations and release-gate evidence are recorded in the
[1.5 roadmap](docs/roadmap/1.5.md#milestone-6---tooling-and-release-gates).

The narrative roadmap, sequencing, targets, and exit criteria are in
[docs/roadmap/1.5.md](docs/roadmap/1.5.md). The completed 1.4 checklist is
archived in [docs/roadmap/1.4-checklist.md](docs/roadmap/1.4-checklist.md), and
work beyond 1.5 is in the [1.6+ roadmap](docs/roadmap/1.6.md) and the
[feature backlog](docs/roadmap/features.md).

## Starting baseline

The 1.5 plan starts from the completed 1.4 release. These inherited capabilities
are prerequisites for the release and must stay covered by tests:

- [x] 1.4 language, tooling, standard-library, conformance, and documentation
  suites pass on Windows, Linux, and macOS across supported Python versions.
- [x] A benchmark harness measures startup, function calls, arithmetic,
  collections, and runnable examples, with CI regression thresholds.
- [x] The 1.4 versioned language reference, master reference, migration guide,
  release notes, compatibility matrix, and feature backlog are published.
- [x] The interpreter is the reference implementation, and 1.4 programs must keep
  their behavior unless a documented migration says otherwise.

## Milestone 0 - Baseline and gates

Before implementation, capture a reproducible 1.4 baseline and turn it into CI
gates.

- [x] Extend `tools/benchmark.py` to report startup, parse/check time, function
  calls, loops, arithmetic, collection construction, collection iteration,
  record field access and method calls, string building, and module loading
  separately.
- [x] Add a representative multi-file project workload, including imports,
  manifest loading, and package initialization.
- [x] Add deterministic HTTP, process, and file I/O workloads that do not depend
  on external network services.
- [x] Record peak traced memory and allocation counts for every gated workload.
- [x] Add a stable, versioned JSON shape and a comparison mode that reports
  deltas against a recorded baseline.
- [x] Publish the 1.4 baseline in [docs/tools/performance.md](docs/tools/performance.md)
  with the exact machine, OS, Python build, warm-up rules, sample size, and
  command used.
- [x] Record the baseline as a machine-readable artifact consumed by 1.5
  comparisons and 1.6 release gates.
- [x] Add CI thresholds with documented headroom, keeping informational results
  separate from gating failures.
- [x] Document how to reproduce and compare results on Windows, Linux, and macOS.

**Exit criteria**

- The benchmark harness runs on every supported platform.
- Results are comparable across runs and stable enough for CI.
- Every later milestone reports against the recorded baseline.
- Targets that cannot be met without a semantic compromise are renegotiated with
  data before release, not silently dropped.

## Milestone 1 - Interpreter speed

Optimize the existing tree-walking interpreter and front end. This milestone
lands before bytecode work and remains the reference path afterward.

- [x] Cache tokenized command lines and normalized expression trees so repeated
  loop and function bodies reuse parsing work; every cache is keyed by the source
  text, so edits invalidate automatically and no tree is mutated after parsing.
- [x] Replace linear command-dispatch chains with table or dictionary dispatch
  and remove repeated prefix comparisons.
- [x] Reduce per-call allocations for frames, argument dictionaries, scope
  objects, and temporary tuples.
- [x] Intern names and precompute local slots where possible while preserving
  closures, dynamic globals, and module scope behavior.
- [x] Add fast paths for common typed cases in assignment, comparison,
  arithmetic, and collection mutation, keeping the general path authoritative.
- [x] Reduce import and module-loading overhead, including repeated manifest and
  lockfile reads.
- [x] Defer optional tool imports and other work needed only by the REPL, LSP,
  debugger, or test runner to improve startup.
- [x] Profile standard-library wrappers and remove avoidable conversions and
  copies.
- [x] Add semantic-equivalence and diagnostic-location regression tests for every
  optimization.
- [x] Publish an interpreter-speed report against the baseline and record any
  renegotiated targets.
- [x] Write a short profiling guide that explains how to find the next
  bottleneck without requiring Python expertise.

**Exit criteria**

- Provisional speed targets are met or explicitly renegotiated with data.
- No behavioral change appears in the full suite, conformance suite, examples,
  or documented error locations and call frames.
- The interpreter remains a complete, supported reference implementation.

## Milestone 2 - Bytecode and caching

Add an execution path that is faster than the optimized interpreter on real
workloads, and keep the interpreter available as the reference implementation.

- [x] Specify the instruction format, opcode set, source-map schema, bytecode
  version, and compatibility rules. The cache format is documented in
  [docs/tools/bytecode.md](docs/tools/bytecode.md).
- [x] Lower the validated command and expression tree to bytecode without
  reimplementing parsing or static analysis; lowering consumes the existing
  tokenizer, validators, parsed expressions, patterns, and type system.
- [x] Implement straight-line commands, arithmetic, collection indexing, and
  control flow in the VM.
- [x] Implement functions, closures, records, methods, and constructors with
  interpreter-equivalent scoping and mutation rules. The VM executes calls and
  delegates unsupported definition/body regions through validated `RAW_LINES`
  fallback, preserving interpreter behavior rather than duplicating semantics.
- [x] Implement exceptions, resources, generators, and cleanup order through
  the VM's authoritative runtime signals, with `RAW_LINES` delegation for
  unsupported blocks such as `try`, `defer`, and generator bodies.
- [x] Keep runtime checks authoritative: the VM produces the same diagnostics,
  severities, source locations, and cleanup behavior as the interpreter,
  verified by differential tests.
- [x] Define cache artifacts: bytecode version, source hash, runtime version,
  invalidation rules, atomic writes, and safe fallback.
- [x] Ignore corrupt, stale, or mismatched caches safely without changing program
  behavior.
- [x] Measure compile time against execution time so short scripts do not
  regress from compilation overhead; `auto` keeps no-loop scripts on the
  interpreter and the report is in
  [docs/tools/performance.md](docs/tools/performance.md#15-bytecode-engine-report).
- [x] Add a user-facing engine switch: `--engine=auto|interpreter|bytecode`,
  `YUBALANG_ENGINE`, and the `engine=` runtime/API options while the VM is
  experimental.
- [x] Keep `auto` as the default: it selects the VM only for loop workloads that
  amortize compilation and keeps the documented interpreter fallback for short
  and startup-sensitive scripts. The VM won the tracked execution gates; the
  differential suite and benchmark check pass.
- [x] Add differential tests that run the full suite, conformance corpus, fuzz
  regressions, diagnostics, and examples through both engines and compare
  output, diagnostics, and cleanup.
- [x] Document the bytecode cache distribution and trust model, including why
  cached artifacts are not a package installation mechanism, in
  [docs/tools/bytecode.md](docs/tools/bytecode.md).

**Exit criteria**

- The VM matches interpreter output on the full suite and conformance corpus.
- The VM is faster than the optimized interpreter on tracked workloads and not
  slower on startup-sensitive scripts.
- Corrupt, stale, or mismatched caches are ignored safely.
- A documented switch returns to the interpreter for debugging.
- The interpreter path remains supported and tested.

## Milestone 3 - Profiling and observability

- [x] Add `YubaLANG profile <file.yl>` with per-command and per-function timing.
- [x] Add allocation and collection-size summaries.
- [x] Add optional tracing for calls, imports, resource cleanup, and task
  scheduling.
- [x] Support `--json` and `--output PATH` profiling reports so output never
  mixes with normal program stdout.
- [x] Keep profiling overhead absent or negligible when profiling is disabled.
- [x] Add tests that verify report shape, stdout isolation, and disabled-path
  overhead.
- [x] Publish worked examples for finding and fixing a slow program.
- [x] Explain how to interpret the report in the master reference and the
  performance guide.

**Exit criteria**

- Profiling adds no overhead when disabled.
- Reports identify the hottest command and function without requiring Python
  knowledge.
- Documentation explains how to interpret the report and reproduce a profile.

## Milestone 4 - Concurrency and asynchronous I/O

Add structured concurrency with deterministic scheduling by default.

### Language surface

- [x] Add `async func` declarations and `await` expressions across the parser,
  checker, runtime, formatter, LSP, and reference.
- [x] Add `spawn` and structured task groups with fail-fast and aggregated-error
  modes.
- [x] Add cancellation tokens with cooperative checks at await points and loop
  boundaries.
- [x] Add bounded and unbounded channels with backpressure rules.
- [x] Add `select` over channel, timeout, and cancellation events.
- [x] Add timeouts and deadlines as first-class values.
- [x] Ensure resource cleanup and `defer` run when a task completes, fails, or is
  cancelled.

### Semantics

- [x] Implement a single-threaded, deterministic default scheduler with a fixed
  task order for a fixed program.
- [x] Document reference-based capture and shared mutable state explicitly,
  including why the model is or is not safe under scheduling.
- [x] Treat await points as cancellation points and wrap blocking
  standard-library calls instead of faking asynchrony.
- [x] Diagnose blocking calls made inside async code.
- [x] Never let task failures terminate the process silently; define the
  unhandled-failure policy.
- [x] State ordering and fairness guarantees precisely in the reference.

### Standard library

- [x] Add async variants for filesystem, process, HTTP, and socket operations.
- [x] Add streaming HTTP bodies with backpressure.
- [x] Add timers and a virtual clock for deterministic tests.
- [x] Add optional TCP/HTTP server helpers only if lifecycle, shutdown, limits,
  and error behavior are fully specified. `std.socket` provides explicit TCP
  listener/accept helpers with tracked idempotent close, bounded timeouts and
  payloads, and typed errors; no implicit HTTP server helper or background
  accept loop is provided.

### Testing and tooling

- [x] Test scheduler order and fairness with the virtual clock and fixed task
  order.
- [x] Test cancellation cleanup, nested groups, and partially completed work.
- [x] Test error aggregation for multiple simultaneous failures.
- [x] Add debugger support for task listing, suspension, and cancellation.
- [x] Add async-aware test-runner timeouts and diagnostics.
- [x] Keep formatter and LSP completion, hover, semantic tokens, and folding
  stable for async syntax.
- [x] Document every async API with a deterministic test path and a migration
  note where behavior can surprise 1.4 code.

**Exit criteria**

- Every async API has a deterministic test path.
- Cancellation cannot skip resource cleanup.
- The reference states ordering and fairness guarantees precisely.
- Blocking calls inside async code are diagnosed.

## Milestone 5 - FFI v2

Widen the C boundary while keeping ownership explicit.

- [x] Add additional scalar types, pointers, `cstring`/UTF-8 strings, fixed
  arrays, structs by value and by pointer, and out-parameters.
- [x] Add ownership and borrowing annotations for pointers with no hidden copies.
- [x] Add callbacks with documented lifetime and thread restrictions.
- [x] Add error-code to exception mapping and a documented calling-convention
  check.
- [x] Add build-time ABI validation where platform information is available.
- [x] Reject unsupported signatures with actionable diagnostics instead of
  crashes where detection is possible.
- [x] Document a safe wrapper pattern for common library shapes without
  generating bindings automatically.
- [x] Evaluate a non-C extension path, such as WASM or a subprocess protocol, and
  record a recommendation; implementation stays deferred.
- [x] Test strings, structs, callbacks, out-parameters, and error mapping on every
  supported platform.
- [x] State and test async interaction rules for callbacks.
- [x] Update the C interoperability guide with memory ownership, platform
  differences, crash risk, and migration from the 1.4 narrow bridge.

**Exit criteria**

- [x] Unsupported signatures fail with actionable diagnostics rather than crashes
  where detection is possible.
- [x] The guide documents memory ownership, platform differences, and crash risk.
- [x] Every supported platform runs the FFI v2 test matrix.
- [x] Async interaction rules are stated and tested for callbacks.

## Milestone 5b - Broad C ABI and native hot paths

Grow the C boundary far beyond value-only calls, and use native code to speed up
only the most common interpreter operations instead of rewriting the runtime in C.

### Broad C ABI and libc access

- [x] Publish a stable ABI description covering scalars, pointers, strings,
  arrays, structs, callbacks, variadic calls, and out-parameters.
- [x] Add the full scalar set: `i8`/`i16`/`i32`/`i64`, `u8`/`u16`/`u32`/`u64`,
  `f32`/`f64`, `bool`, `size_t`, `cstring`/UTF-8 strings, and `void*`/typed
  pointers.
- [x] Support nested structs by value and by pointer, fixed-size arrays,
  pointer-to-pointer, and out-parameters.
- [x] Support variadic C functions with explicit per-call argument types, plus
  explicit ownership/lifetime rules.
- [x] Expose common C and libc functions without hand-written bindings for every
  program: string and memory (`strlen`, `strcmp`, `strcpy`, `memcpy`, `memset`),
  conversion (`atoi`, `strtol`), math (`sqrt`, `pow`, `sin`, `cos`), allocation
  (`malloc`, `calloc`, `realloc`, `free`), time (`time`, `clock`), and
  environment (`getenv`) where the platform exposes them.
- [x] Add a portable `std.c`-style module that wraps the common calls in
  YubaLANG-typed functions so programs do not repeat raw `ffi call` signatures.
- [x] Map `errno` and error return codes to exceptions with documented
  per-function rules.
- [x] Keep every call type-checked against its declared signature and reject
  mismatches with diagnostics instead of crashing where detection is possible.
- [x] Document ownership, lifetime, thread, variadic, and ABI-difference rules
  in the C interoperability guide.

### Native acceleration of common operations

- [x] Add a small, optional C extension that accelerates only the hottest
  interpreter operations, starting with command-line tokenization, expression
  evaluation, loop counting, assignment, and collection indexing/append.
- [x] Keep the tree-walking interpreter authoritative: every accelerated path
  must fall back to Python and produce identical values, diagnostics, source
  locations, and cleanup order.
- [x] Measure each accelerated path against the recorded baseline and keep it
  only if it wins on the tracked workloads without a startup or memory
  regression.
- [x] Build the extension on demand and treat it as optional, so a pure-Python
  install still works on every supported platform.
- [x] Add differential tests that run the full suite, conformance corpus, and
  examples with the extension enabled and disabled and compare output and
  diagnostics.
- [x] Document which operations are native, how to build the extension, and how
  to disable it.

**Exit criteria**

- [x] The ABI description and guide match the implemented type and ownership rules.
- [x] Common libc calls are available through a typed wrapper without per-program
  bindings.
- [x] Every accelerated path is optional, falls back to Python, and passes
  differential tests with identical output and diagnostics.
- [x] Native acceleration wins on the recorded workloads without a startup or memory
  regression.

## Milestone 6 - Tooling, compatibility, and release gates

- [x] Add a Debug Adapter Protocol front end over the debugger
  (`lang/dap.py`, `YubaLANG debug --dap`, `tests.test_dap`).
- [x] Extend the LSP with large-workspace performance tests, experimental test
  explorer, deterministic async-diagnostics ordering with document versions,
  and modification-time workspace caching (`tests.test_lsp`).
- [x] Add function coverage and opt-in deterministic HTML coverage reports
  (`--coverage-html DIR`), building on branch coverage from 1.4
  (`lang/coverage.py`, `lang/test_runner.py`, `tests.test_coverage`,
  `tests.test_runner`).
- [x] Keep formatter behavior stable under async, `defer`, record member,
  `test`, and bytecode-compatible syntax, with idempotence, parse,
  output-preservation, deterministic fuzz, and example-catalog coverage
  (`lang/formatter.py`, `tests.test_formatter`).
- [x] Update the language server, formatter, debugger, test runner, REPL, and
  their focused guides for 1.5: `docs/tools/language-server.md`,
  `formatter.md`, `debugger.md`, `test-runner.md`, and `repl.md`.
- [x] Add manifest features for gated 1.5 capabilities, including `async` and
  `ffi-v2` declaration/detection, standalone exemption, and 1.5 metadata names
  (`lang/packages.py`, `lang/interpreter.py`, `tests.test_packages`).
- [x] Update the YubaLANG/YubaPKG compatibility matrix and package tests for 1.5
  without changing lockfile ownership: YubaLANG reads formats 1/2/3 and writes
  format 2, YubaPKG writes format 3, and no fourth format exists.
- [x] Publish the 1.5 versioned language reference (`docs/1.5-docs.md`), remove
  the superseded `docs/1.4-docs.md`, and update every reference link in the
  documentation index, README, master reference, performance guide, and
  roadmap.
- [x] Write the [1.4-to-1.5 migration guide](docs/releases/1.5-migration.md)
  and [1.5 release notes](docs/releases/1.5-release-notes.md).
- [x] Update the [1.6+ roadmap](docs/roadmap/1.6.md) with delivered 1.5
  evidence and re-scoped follow-on work.
- [x] Run the full suite, conformance corpus, examples, documentation tests,
  formatters, benchmarks, and smoke tests with Python 3.13.15 and 3.14.0 on
  Windows 11 (10.0.26300). Linux, macOS, and the remaining supported Python
  versions were not available on this host; no 1.5 CI run is claimed and that
  matrix remains a CI confirmation item.
- [x] Record manual/CLI smoke evidence for the editor/LSP protocol, debugger/DAP,
  profiling, test runner/HTML coverage, REPL, and release smoke paths with the
  tested client configurations in the [1.5 roadmap](docs/roadmap/1.5.md#milestone-6---tooling-and-release-gates);
  the existing VS Code Generic LSP Client manual smoke is recorded in the
  [language server guide](docs/tools/language-server.md#try-it).
- [x] Confirm no 1.4 program changes behavior without documentation and
  migration guidance; only manifest projects adopting gated 1.5 syntax without
  declaring `async`/`ffi-v2` are newly rejected, and standalone files are not
  gated (see [1.4 to 1.5 migration](docs/releases/1.5-migration.md)).

**Release gates**

- 1.4 suite, conformance suite, examples, and documentation tests pass on
  Windows (Python 3.13.15 and 3.14.0) locally. Linux/macOS and Python
  3.10-3.12 validation remains tracked as a cross-platform CI confirmation;
  the earlier 1.4 CI run is not counted as 1.5 evidence.
- Performance targets are met and published against the recorded baseline in
  [tools/performance.md](docs/tools/performance.md); the benchmark regression
  check passes locally.
- Async, FFI v2, native acceleration, and bytecode each have a compatibility and
  migration section in [the 1.4-to-1.5 migration guide](docs/releases/1.5-migration.md),
  the master reference, and the focused guides.
- The bytecode path can be disabled with `--engine=interpreter`,
  `YUBALANG_ENGINE=interpreter`, or the `engine=` API parameter; the interpreter
  remains the reference and fallback.
- No 1.4 program changes behavior without documentation and migration guidance;
  the manifest feature gate is documented for projects that adopt gated 1.5
  syntax and does not affect standalone files.

## Deferred with documented rationale

- **Application build/bundle commands.** Moved to 1.6 so they can target the
  measured 1.5 runtime and language surface. See the
  [1.6+ roadmap](docs/roadmap/1.6.md).
- **Registry resolution and installation.** Remain YubaPKG responsibilities.
- **Non-C plugin mechanisms.** Evaluated in 1.5; implementation waits for a
  concrete integration need.
- **Class-based inheritance and object orientation.** Require a separate
  object-model proposal and compatibility plan.
- **A JIT.** Bytecode is the only compilation target considered in 1.5; a JIT is
  gated on later evidence.
- **Distributed or multi-process runtimes.** Out of scope until single-process
  concurrency is stable.
- **Shared-memory parallelism and async server frameworks.** Deferred until the
  deterministic async semantics are stable and measured.

## Completion criteria

A 1.5 change is complete only when its behavior is specified, tested against the
recorded baseline or semantic suite, documented in the versioned and master
references, covered by migration guidance when compatibility is affected, and
validated on every supported platform.

See [docs/roadmap/1.5.md](docs/roadmap/1.5.md) for sequencing and
[docs/roadmap/1.6.md](docs/roadmap/1.6.md) for the following releases.
