# YubaLANG feature backlog

This backlog tracks capability areas that are not committed to a release. It is a
planning aid, not a promise, and not every programming language needs every item.
Committed work lives in the [1.5 checklist](../../todo.md) and
[1.5 roadmap](1.5.md); 1.6 and the directional 1.7/2.0 horizons are in the
[1.6+ roadmap](1.6.md). The completed 1.4 record is in the
[1.4 roadmap](1.4.md) and [1.4 checklist](1.4-checklist.md).

Items already committed to 1.6 or listed as directional 1.7/2.0 work are not
repeated here. They move back into this backlog if they lose their promotion
gate, owner, or evidence.

## Current baseline

The following capabilities are present in 1.4 and must remain covered by
regression and conformance tests while 1.5 and 1.6 are built:

- [x] Command-oriented programs, blocks, expressions, typed variables, typed
  functions, closures, records with defaults and named construction, and
  structured exceptions.
- [x] Static `check` diagnostics alongside runtime type and value checks.
- [x] Local modules, path/Git dependencies, and offline imports of packages
  installed by YubaPKG.
- [x] Bundled `std.*` modules for files, paths, time, randomness, math, JSON,
  encoding, processes, HTTP, CSV, URLs, and hashes.
- [x] REPL, formatter, output-based and in-language test runner with coverage,
  interactive debugger, and stdio language server with a workspace index.
- [x] Narrow C ABI calls and standalone executable releases.

Items scheduled elsewhere are intentionally not repeated here:

- Interpreter speed, bytecode execution, profiling, concurrency and async I/O,
  and FFI v2: [1.5 roadmap](1.5.md) and [1.5 checklist](../../todo.md).
- Application build/bundle commands, distribution, governance, tooling
  maturation, and the 1.7/2.0 horizons: [1.6+ roadmap](1.6.md).

## Promotion criteria

A backlog item becomes committed work only when it has:

- A concrete user or project need, not only symmetry with another language.
- Testable semantics and a compatibility impact statement.
- A maintenance owner and a plan for formatter, LSP, debugger, test-runner, and
  reference updates where relevant.
- Platform, security, and performance evidence appropriate to its scope.
- A release boundary; no feature is documented only in a roadmap.

## Core language and type system

- [ ] Evaluate class-based inheritance and richer object models only as a 2.0
  proposal, after 1.5 async and 1.6 application usage provide real evidence.
- [ ] Extend pattern matching beyond the 1.6 guard, map/record, and binding
  patterns only if real programs repeatedly need the additional forms.
- [ ] Define metaprogramming or macro facilities only for concrete
  code-generation needs that cannot be met by generators or functions.
- [ ] Consider active patterns, effect annotations, or capability types only
  with a concrete safety or readability problem they solve.
- [ ] Revisit multiple return values, richer destructuring, and deep
  immutability if the 1.6 evaluations leave demonstrated gaps.
- [ ] Separate a formal specification further from the implementation reference
  once the 1.6 documentation split has usage.
- [ ] Consider custom operators or pipeline syntax only if readability evidence
  outweighs parsing and tooling complexity.

## Concurrency and distributed execution

These are promotion candidates for the directional 1.7 horizon and are not
committed until the 1.5 async model is stable and measured.

- [ ] Evaluate shared-memory parallelism.
- [ ] Consider multi-process or distributed runtimes only with a concrete
  workload, failure model, serialization design, and observability story.
- [ ] Consider async server frameworks only after core async I/O and lifecycle
  limits are proven.
- [ ] Evaluate transactional or actor-style state management if shared mutable
  state remains the common source of async defects.
- [ ] Consider deterministic replay or scheduling injection beyond the 1.5
  virtual clock if debugging async failures still requires it.

## Developer tools and testing

- [ ] Add remote or attach debugging for embedded hosts beyond the 1.6
  long-running-process support if embedding users require it.
- [ ] Consider record/replay or time-travel debugging only with a deterministic
  runtime trace format.
- [ ] Consider incremental test selection or impact analysis beyond the 1.6
  test-explorer work for very large projects.
- [ ] Add richer snapshot-testing workflows beyond golden output and the 1.6
  snapshot work if real suites need them.
- [ ] Verify the language server across additional editors beyond the 1.6
  VS Code, Neovim, Helix, and JetBrains matrix and record each configuration.
- [ ] Consider a structured concurrency visualizer for task graphs once async
  traces are stable.

## Projects, packaging, and native integrations

- [ ] Extend application builds to more targets or cross-compilation only with a
  maintained platform port and a concrete distribution need.
- [ ] Generate C bindings from headers or a declaration file once the 1.5 FFI v2
  types, `std.c` wrappers, and ownership rules are stable.
- [ ] Evaluate non-C extension mechanisms only if a concrete integration need
  cannot be met through the extended C ABI.
- [ ] Add more signing, provenance, or attestation formats beyond the 1.6
  release path if consumers require them.
- [ ] Consider package documentation hosting or generated API indexes for the
  ecosystem; registry storage remains YubaPKG's responsibility.
- [ ] Keep dependency resolution, downloads, and registry metadata ownership in
  YubaPKG; coordinate manifest and lockfile changes through the published
  compatibility contract.
- [ ] Evaluate private registry, mirror, or offline distribution workflows in
  coordination with YubaPKG rather than in the YubaLANG runtime.

## Performance and implementation strategy

- [ ] Evaluate a JIT only if the 1.5 bytecode engine saturates and measurements
  show a further repeatable win.
- [ ] Parallelize bytecode compilation for multi-file projects if build latency
  becomes the dominant cost.
- [ ] Add incremental compilation artifacts for large projects if the 1.5 cache
  and 1.6 build cache do not cover them.
- [ ] Continue reducing interpreter and bundle memory with tracked workloads and
  no unmeasured rewrites.
- [ ] Revisit runtime data-structure choices only with profiles that show a
  specific bottleneck.
- [ ] Evaluate WASM or another portable target only with a concrete deployment
  need and a memory, FFI, and tooling plan.

## Ecosystem, governance, and accessibility

- [ ] Localize diagnostics and documentation only with a maintained translation
  process and a way to keep versions in sync.
- [ ] Improve terminal and editor accessibility beyond the 1.6 tooling work,
  including screen-reader and high-contrast verification.
- [ ] Define a long-term-support cadence if commercial or institutional users
  require one beyond the 1.6 support-window decision.
- [ ] Publish a security policy, vulnerability reporting process, and supported
  version window if the 1.6 governance work leaves gaps.
- [ ] Build a versioned documentation site with search and per-release archives
  if the 1.6 site needs a different hosting or search model.
- [ ] Execute the deprecation policy consistently: name replacements, document
  migration, and remove only after the promised window.
- [ ] Automate release packaging, smoke tests, and checksum or signature
  publication for every supported platform beyond the 1.6 release path.
- [ ] Keep claims about security boundaries, performance, platform support, and
  package compatibility tied to verified behavior.
