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

Rerunning the benchmark against the 1.4 reference baseline with the same
command produced these in-process execution medians (five runs, 1,000 iterations;
a representative run on the machine above):

| Workload | 1.4 execution | 1.5 execution | Change |
| --- | ---: | ---: | ---: |
| Function calls | 0.0261 s | 0.0100 s | -61.7% |
| Loops | 0.0691 s | 0.0245 s | -64.5% |
| Arithmetic | 0.2547 s | 0.0842 s | -66.9% |
| Collection construction | 0.0544 s | 0.0260 s | -52.3% |
| Collection iteration | 0.0771 s | 0.0275 s | -64.4% |
| Record access | 0.1451 s | 0.0332 s | -77.1% |
| Record methods | 0.2401 s | 0.0516 s | -78.5% |
| String building | 0.0868 s | 0.0244 s | -71.9% |
| Module loading | 0.0186 s | 0.0182 s | -2.0% |
| Project | 0.0224 s | 0.0167 s | -25.6% |
| Example functions | 0.0026 s | 0.0014 s | -45.2% |
| Example collections | 0.0016 s | 0.0011 s | -29.3% |

Peak traced memory and retained block counts were unchanged within measurement
noise (roughly +/-0.2%). These results clear the provisional 2x targets for
function calls, loops, and arithmetic and the 1.5x targets for collections.
Process time is still dominated by Python startup, so the separate startup target
remains open; deferring optional tool imports is the next Milestone 1 task. The
numbers above come from a noisy host, so treat the deltas as representative
rather than exact; the isolated 3.5x and 2.5x measurements are the durable
evidence for the cache change.
