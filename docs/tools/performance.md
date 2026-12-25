# Runtime performance

Run repeatable startup, parse/check, function-call, loop, arithmetic,
collection, record, string, module-loading, project, file, process, and
local-HTTP workloads from the repository root:

```powershell
py -3 tools\benchmark.py
```

By default each case gets one warm-up run followed by five measured runs with
1,000 workload iterations. Results include process-level wall time (including
Python startup), in-process interpreter or checker time, peak traced memory, and
the number of traced blocks retained after the workload. Traced memory is not
process RSS and excludes allocations made by native libraries. Adjust the sample
count and workload size as needed:

```powershell
py -3 tools\benchmark.py --runs 10 --iterations 5000
py -3 tools\benchmark.py --runs 5 --iterations 1000 --json
```

## Workloads

| Workload | Kind | Size | Purpose |
| --- | --- | --- | --- |
| `startup` | Informational | Empty file | Process and interpreter startup. |
| `parse_check` | Informational | 1,000 checks | Parse and static-check a mixed program without execution. |
| `function_calls` | Gated | Iterations | Repeated no-op function calls. |
| `loops` | Gated | Iterations | Loop overhead with a simple assignment. |
| `arithmetic` | Gated | Iterations | Repeated arithmetic without output. |
| `collection_construction` | Gated | Iterations | List construction by repeated append. |
| `collection_iteration` | Gated | Iterations | Iterating a range and accumulating values. |
| `record_access` | Gated | Iterations | Repeated record field access. |
| `record_methods` | Gated | Iterations | Repeated record method calls. |
| `string_building` | Gated | Iterations | Incremental f-string construction. |
| `module_loading` | Gated | One import pass | Importing and calling eight local modules. |
| `project` | Gated | One project run | Manifest loading, entry resolution, and module initialization. |
| `file_io` | Informational | Up to 50 writes/reads | Repeated text-file write and read. |
| `process_io` | Informational | Up to 10 subprocesses | Subprocess creation and collection. |
| `http_request` | Informational | Up to 10 requests | Requests to a local HTTP server. |
| `example_functions` | Gated | One run | The runnable functions example. |
| `example_collections` | Gated | One run | The runnable collections example. |

The HTTP workload uses a loopback server started by the harness and is skipped
with a warning when the host cannot bind an IPv4 socket. Memory is not measured
for the HTTP workload because the server would otherwise be included in the
process totals.

## JSON and baselines

`--json` prints a versioned machine-readable report. `schema_version` is `1`; the
report includes:

- Runtime and platform metadata (`python`, `python_implementation`, `platform`,
  `machine`, `processor`).
- Per-workload metadata (`kind`, `iterations`, `gated`, `description`).
- Process timings (`seconds`) and in-process timings (`execution_seconds`).
- `peak_traced_bytes` and `retained_blocks` per workload.

Save a baseline and compare later runs against it:

```powershell
py -3 tools\benchmark.py --runs 5 --iterations 1000 `
  --save-baseline tools\benchmarks\1.4-reference-windows-py314.json
py -3 tools\benchmark.py --runs 5 --iterations 1000 `
  --baseline tools\benchmarks\1.4-reference-windows-py314.json
```

The comparison reports percent changes for execution time, process time, peak
traced bytes, and retained blocks. It also lists workloads that are missing from
the current run or new since the baseline. Baselines are machine- and
Python-specific; compare runs made with the same Python build, platform, and
options. The checked-in reference baseline is a sample, not a universal gate.

## CI regression check

A CI-sized check runs the gated interpreter workloads with three samples and 500
iterations:

```powershell
py -3 tools\benchmark.py --runs 3 --iterations 500 --check
```

The check compares median in-process execution time against deliberately
conservative ceilings. Informational workloads remain visible in the report but
do not fail the check. Process startup, memory, file, process, and HTTP results
are also informational because they are more host-dependent. The check is run on
every OS/Python entry in CI; rerun it with the same runtime before comparing
results.

## 1.4 reference baseline

This sample was recorded on Windows 11 (build 10.0.26300) with Python 3.14.0
using five measured runs and 1,000 iterations:

```powershell
py -3 tools\benchmark.py --runs 5 --iterations 1000 `
  --save-baseline tools\benchmarks\1.4-reference-windows-py314.json
```

| Workload | Process median | Execution median | Peak traced | Retained blocks |
| --- | ---: | ---: | ---: | ---: |
| Startup | 0.5299 s | 0.0008 s | 9,558,406 B | 69,142 |
| Parse/check | 0.4862 s | 0.0012 s | 9,899,172 B | 71,402 |
| Function calls | 0.4944 s | 0.0261 s | 9,558,447 B | 69,215 |
| Loops | 0.4949 s | 0.0691 s | 9,705,966 B | 71,163 |
| Arithmetic | 0.7229 s | 0.2547 s | 9,712,370 B | 71,432 |
| Collection construction | 0.5353 s | 0.0544 s | 11,138,262 B | 69,950 |
| Collection iteration | 0.5643 s | 0.0772 s | 9,706,599 B | 71,164 |
| Record access | 0.6387 s | 0.1451 s | 9,706,665 B | 71,284 |
| Record methods | 0.6919 s | 0.2401 s | 9,722,130 B | 70,829 |
| String building | 0.5614 s | 0.0868 s | 9,705,736 B | 71,211 |
| Module loading | 0.4984 s | 0.0186 s | 9,573,416 B | 69,440 |
| Project | 0.4969 s | 0.0224 s | 9,578,383 B | 69,479 |
| File I/O | 0.8449 s | 0.3822 s | 9,731,020 B | 70,901 |
| Process I/O | 1.0650 s | 0.6107 s | 9,844,273 B | 69,316 |
| HTTP request | 1.0182 s | 0.4896 s | not measured | not measured |
| Example functions | 0.4539 s | 0.0026 s | 9,557,418 B | 69,305 |
| Example collections | 0.5165 s | 0.0016 s | 9,558,988 B | 69,299 |

These measurements are a baseline, not a performance guarantee. The
[1.5 checklist](../../todo.md) and [1.5 roadmap](../roadmap/1.5.md) make this
harness the baseline for the interpreter-speed, profiling, and bytecode
milestones. The [1.6+ roadmap](../roadmap/1.6.md) adds build, bundle, and
artifact-size gates on top of the same baseline.

## 1.5 interpreter optimizations

The first 1.5 optimization removes parsing that the tree-walking interpreter used
to repeat on every execution:

- Tokenized command lines are cached, so a loop or function body is tokenized
  once instead of once per iteration.
- Normalized, validated expression trees are cached, so an expression source is
  parsed once and then evaluated again against the current runtime.

Both caches are keyed by source text and bounded (4,096 command lines and 8,192
expressions). Editing a line produces a new key automatically, so no explicit
invalidation is required, and parsed trees are never mutated after parsing.
Isolated in-process measurements on the same machine showed a **3.5x** speedup for
repeated expression evaluation and a **2.5x** speedup for repeated loop bodies.

Additional 1.5 work in the same pass removes per-line dispatch overhead, trims
call setup allocations, and stops importing tools and standard-library modules
that a script never uses:

- Normal commands are looked up in a handler table instead of walking a long
  if/elif chain, and `execute_lines` routes ordinary commands directly after a
  single membership check.
- Plain positional calls with no defaults, variadics, generics, or keywords use
  a fast path that builds the local scope directly, skipping intermediate
  argument dictionaries, slices, and substitution closures. Typed parameters,
  float coercion, and error diagnostics still follow the general path's rules.
- The CLI imports the LSP, test runner, REPL, formatter, debugger, and package
  command modules only in the branches that need them. Standard-library modules
  defer optional dependencies such as `urllib.request`, `sqlite3`, `zipfile`,
  `datetime`, `csv`, `shutil`, and `subprocess` until the module is imported or
  called. A plain script run no longer loads those stacks.

The remaining Milestone 1 work targets the hot paths inside that optimized
interpreter:

- Identifier and command tokens are interned when a line is tokenized, parsed
  type specifications are cached with a bounded `lru_cache`, and user functions
  precompute their parameter type slots. Variable lookup checks the innermost
  scope directly before walking enclosing scopes, while closures, block scopes,
  global scope, and module scope still resolve through the general lookup rules.
- Assignment uses direct checks for the common `int`, `string`, `bool`, and
  `float` cases, including float widening and `bool`-is-not-`int` rejection, and
  falls back to the general matcher for aliases, records, unions, and generics.
  The expression evaluator is module-level and has integer arithmetic and
  comparison fast paths; non-integers, booleans, and error cases still use the
  general operator path.
- Container-mutation validation skips scalar and unconstrained variables, and
  list `append`, set `add`, and other common mutations materialize the candidate
  collection only when a typed variable actually refers to it. Size limits and
  nested container-element validation still run before the mutation.
- Runtime import state caches project roots, manifests, lockfiles, resolved
  dependencies, and module file paths. Package dependency checking shares
  manifest and lockfile caches across recursive dependency checks, so repeated
  imports and project runs do not re-read unchanged metadata.
- Standard-library wrappers drop avoidable `bytes(...)` copies for `bytearray`
  inputs in `std.fs`, `std.encoding`, `std.hash`, and `std.io`, and pathlib
  helpers no longer repeat type validation already done by the wrapped helper.
  A `cProfile` pass over the file/encoding/hash workload showed most time spent
  in `fsync`, `open`, and `os.replace` rather than the wrappers; remaining
  wrapper time is now dominated by unavoidable I/O and hashing.
- Regression tests cover identifier interning, type-parser reuse, scope lookup
  with closures and blocks, typed assignment and alias fallback, integer
  arithmetic/comparison equivalence, mutation validation and size-limit
  diagnostics, manifest/lockfile read counts during imports, and bytearray
  standard-library wrappers. Error messages and source locations are checked
  alongside the optimized values.

## 1.5 interpreter-speed report

Rerunning the benchmark against the recorded 1.4 reference baseline with the
same command produced these medians (five runs, 1,000 iterations; a
representative run on the machine above):

| Workload | 1.4 execution | 1.5 execution | Change |
| --- | ---: | ---: | ---: |
| Function calls | 0.0261 s | 0.0128 s | -50.8% |
| Loops | 0.0691 s | 0.0202 s | -70.8% |
| Arithmetic | 0.2547 s | 0.0515 s | -79.8% |
| Collection construction | 0.0544 s | 0.0237 s | -56.4% |
| Collection iteration | 0.0772 s | 0.0223 s | -71.1% |
| Record access | 0.1451 s | 0.0266 s | -81.7% |
| Record methods | 0.2401 s | 0.0464 s | -80.7% |
| String building | 0.0868 s | 0.0238 s | -72.6% |
| Module loading | 0.0186 s | 0.0111 s | -40.1% |
| Project | 0.0224 s | 0.0132 s | -40.9% |
| File I/O | 0.3822 s | 0.3759 s | -1.7% |
| Process I/O | 0.6107 s | 0.6328 s | +3.6% |
| HTTP request | 0.4896 s | 0.3772 s | -22.9% |
| Example functions | 0.0026 s | 0.0009 s | -63.8% |
| Example collections | 0.0016 s | 0.0017 s | +8.8% |

Against the 1.4 baseline:

| Target | 1.4 -> 1.5 result | Status |
| --- | ---: | --- |
| Startup at least 40% faster | Process median 0.5299 s -> 0.2692 s (-49.2%) | Met |
| Function calls at least 2x throughput | 0.0261 s -> 0.0128 s (2.03x) | Met |
| Loops at least 2x throughput | 0.0691 s -> 0.0202 s (3.42x) | Met |
| Arithmetic at least 2x throughput | 0.2547 s -> 0.0515 s (4.95x) | Met |
| Collection construction at least 1.5x throughput | 0.0544 s -> 0.0237 s (2.29x) | Met |
| Collection iteration at least 1.5x throughput | 0.0772 s -> 0.0223 s (3.46x) | Met |
| Memory no regression above 10% | Gated peak traced bytes roughly 42% to 45% lower; retained blocks roughly 48% to 49% lower | Met |

No provisional targets were renegotiated. `process_io` is informational and
includes subprocess startup noise, while `example_collections` is a sub-2 ms
single-run measurement whose execution median moved slightly upward while its
process median fell 38.4%; both remain within the gated CI check, which passes
on the same host. The numbers come from a noisy host, so treat individual
deltas as representative rather than exact; the isolated 3.5x and 2.5x cache
measurements remain the durable evidence for the cache change, and the full
suite plus the benchmark regression check (`--check`) validates that the
optimizations preserve behavior and diagnostics.

See the [profiling guide](profiling.md) for finding the next bottleneck.

## 1.5 YubaLANG profile reports

`YubaLANG profile <file.yl>` adds per-command and per-function timing to a
single program run. It also reports traced allocations and collection-size
summaries. `--json` emits a versioned machine-readable report, `--output PATH`
writes it to a file, and `--trace` adds call, import, resource-cleanup, and
task-scheduling events.

The report is opt-in and the normal execution path has no profiling hooks when
the command is not used. A profile without `--output` redirects program stdout
to stderr so report output is not mixed with normal program output. With
`--output`, program stdout remains stdout and the report is written to the
file. The [profiling guide](profiling.md) explains how to read the hot-command
and hot-function lists and reproduce a profile.

## 1.5 bytecode-engine report

Milestone 2 adds the experimental VM and cache described in the
[bytecode engine guide](bytecode.md). The same benchmark harness compares the
engines by setting `YUBALANG_ENGINE` and disabling the on-disk cache so
compilation is measured directly:

```powershell
$env:YUBALANG_NO_BYTECODE_CACHE = "1"
$env:YUBALANG_ENGINE = "interpreter"
py -3 tools\benchmark.py --runs 3 --iterations 500 --check --json
$env:YUBALANG_ENGINE = "bytecode"
py -3 tools\benchmark.py --runs 3 --iterations 500 --check --json
$env:YUBALANG_ENGINE = "auto"
py -3 tools\benchmark.py --runs 3 --iterations 500 --check --json
```

On the same Windows 11 / Python 3.14.0 host as the reference report, the
median in-process execution times were:

| Workload | Interpreter | Bytecode forced | Change | Auto | Auto change |
| --- | ---: | ---: | ---: | ---: | ---: |
| Function calls | 9.798 ms | 7.547 ms | -23.0% | 8.370 ms | -14.6% |
| Loops | 13.869 ms | 5.145 ms | -62.9% | 4.635 ms | -66.6% |
| Arithmetic | 36.088 ms | 10.010 ms | -72.3% | 8.648 ms | -76.0% |
| Collection construction | 11.896 ms | 9.031 ms | -24.1% | 8.646 ms | -27.3% |
| Collection iteration | 15.594 ms | 4.310 ms | -72.4% | 5.960 ms | -61.8% |
| Record access | 16.300 ms | 6.075 ms | -62.7% | 7.133 ms | -56.2% |
| Record methods | 33.950 ms | 16.845 ms | -50.4% | 18.731 ms | -44.8% |
| String building | 15.254 ms | 4.805 ms | -68.5% | 4.599 ms | -69.9% |
| Module loading | 12.539 ms | 13.815 ms | +10.2% | 12.827 ms | +2.3% |
| Project | 14.323 ms | 12.729 ms | -11.1% | 14.053 ms | -1.9% |
| Example functions | 2.376 ms | 2.237 ms | -5.8% | 1.417 ms | -40.4% |
| Example collections | 1.951 ms | 1.576 ms | -19.2% | 1.805 ms | -7.5% |

The gated CI regression check passed for all three engine settings
(`threshold_failures` was empty). The VM wins decisively on the tracked
loop-heavy workloads, which are the workloads that amortize compilation. The
small module-loading and single-run example measurements are close to host
noise; the `auto` heuristic keeps no-loop scripts on the interpreter so they do
not pay compilation cost, while forcing `bytecode` on a very small or no-loop
program can add compile overhead. Process-level medians are also noisy at this
sample size, which is why startup-sensitive scripts stay on the interpreter in
`auto` and the bytecode engine is not the sole default. Individual numbers are
representative rather than exact; the durable gates are the passing `--check`
run and the differential tests comparing both engines on the full suite,
conformance cases, examples, diagnostics, and cleanup.

## Native acceleration

Milestone 5b adds an optional CPython extension, `lang/_native.c`, loaded by
`lang/native.py`. It is a pure performance layer over the authoritative
tree-walking interpreter: every helper either returns an exact equivalent value
or the exported `FALLBACK` sentinel, at which point the normal source-located
Python path runs. Values, diagnostics, source locations, and cleanup order are
identical with acceleration enabled or disabled. The extension accelerates
only these hot operations:

- Command-line tokenization for unquoted lines without escapes or comments
  (quoted, escaped, or comment-bearing lines use the `shlex` fallback).
- Simple integer/identifier binary `+`, `-`, and `*` expression evaluation;
  arbitrary-precision results fall back to Python numeric operations and
  unsupported expressions use the normal evaluator.
- Counted-loop integer validation.
- Exact-`int` variable assignment when no profiler, constant, alias, or
  non-`int` type is involved.
- Sequence indexing and unconstrained list append within collection limits;
  typed/generic collections fall back to the full mutation validator.

The extension is optional and never required for correctness. A pure-Python
install works without a C compiler. Build it for the running interpreter with:

```powershell
py -3 tools\build_native.py
py -3 tools\build_native.py --force
py -3 tools\build_native.py --check --json
```

`YUBALANG_NATIVE` selects the loading mode:

| Value | Behavior |
| --- | --- |
| `auto` (default) | Load a matching cached or prebuilt extension if present; never compile. |
| `on` (also `1`, `true`, `enabled`, `always`) | Load the extension, building it on demand when missing. |
| `build` | Build first, then load. |
| `off` (also `0`, `false`, `no`, `disabled`, `never`) | Disable native acceleration and use Python. |

`YUBALANG_NATIVE_BUILD=1` requests a build in `auto` mode, `YUBALANG_CC` (or
`CC`) overrides the compiler command, and `YUBALANG_NATIVE_CACHE_DIR` (or
`YUBALANG_CACHE_DIR`) redirects the per-user cache under its `native/`
subdirectory. Compiler discovery tries `clang`, `cc`, and `gcc` on `PATH`; on
Windows it also checks `C:\Program Files\LLVM\bin\clang.exe` and
`C:\Program Files (x86)\LLVM\bin\clang.exe`. The cache key includes the source
CRC, Python cache tag, platform, and extension suffix, so edits to
`lang/_native.c` or changing interpreters never reuses a mismatched binary.
Missing compilers, build failures, and corrupt or stale cached artifacts fall
back silently to Python. `lang.native.status()` reports the mode, load state,
path, and last error; `lang.native.reset_backend()` is an embedding/test helper
for switching modes in one process. Set `YUBALANG_NATIVE=off` to disable
acceleration.

Measured on the same Windows 11 / Python 3.14.0 host with the interpreter
engine and bytecode cache disabled, the in-process medians for the tracked
workloads were (five runs, 1,000 iterations; alternating off/on cycles in one
process for the execution workloads and the benchmark harness for
`parse_check`):

| Workload | Native off | Native on | Change |
| --- | ---: | ---: | ---: |
| Parse/check (tokenization) | 1.15 ms | 0.39 ms | -65.7% |
| Function calls | 13.48 ms | 13.78 ms | +2.2% |
| Loops | 19.98 ms | 16.92 ms | -15.3% |
| Arithmetic | 56.97 ms | 48.17 ms | -15.4% |
| Collection construction | 23.04 ms | 10.16 ms | -55.9% |
| Collection iteration | 22.28 ms | 19.56 ms | -12.2% |
| Record access | 25.74 ms | 26.43 ms | +2.7% |
| Record methods | 52.93 ms | 53.40 ms | +0.9% |
| String building | 22.94 ms | 23.24 ms | +1.3% |

The accelerated paths win on tokenization, loops, arithmetic, collection
construction, and collection iteration. Non-accelerated workloads stay within
roughly 1-3% of the Python path (guard checks plus host noise). On this host
loading the extension adds about 100-150 KB of traced memory (roughly 1.5-2.2%
on small and loop workloads), while `collection_construction` peak traced bytes
drop from 7.62 MB to 6.58 MB (-13.7%) because validated list appends skip the
Python candidate list copy. Empty-program startup execution is unchanged
(1.29 ms median both modes; process medians 0.334 s off and 0.337 s on are
within host noise). Differential tests in `tests/test_native.py` compare
enabled and disabled runs across targeted programs, the conformance corpus, the
fuzz regression corpus, examples, and the full test suite while checking
output, diagnostics, source locations, and cleanup order.
