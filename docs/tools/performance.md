# Runtime performance

Run repeatable startup, function-call, arithmetic, collection, and runnable
example baselines from the repository root:

```powershell
py -3 tools\benchmark.py
```

By default each case gets one warm-up run followed by five measured runs.
Results include process-level wall time (including Python startup), in-process
interpreter execution time, and peak Python-traced allocations from a separate
run. Traced memory is not process RSS and excludes allocations made by native
libraries. Adjust the sample count and workload size as needed:

```powershell
py -3 tools\benchmark.py --runs 10 --iterations 5000
py -3 tools\benchmark.py --runs 5 --iterations 1000 --json
```

Results include the Python version and platform because interpreter startup
and execution costs vary across environments. Compare runs made with the same
Python build, platform, and options. These measurements are baselines, not
performance guarantees, and the function-call workload does not represent
every YubaLANG program.

A CI-sized regression check runs the same five interpreter workloads with
three samples and 500 iterations:

```powershell
py -3 tools\benchmark.py --runs 3 --iterations 500 --check
```

The check compares median in-process execution time against deliberately
conservative ceilings: 0.15 s for function calls and arithmetic, 0.25 s for
collections, and 0.08 s for each runnable example. Process startup and traced
memory remain visible in the report but are not gated because they are more
host-dependent. The check is run on every OS/Python entry in CI; rerun it with
the same runtime before comparing results.

A 3-run sample on Windows 11 with Python 3.13.15 and 500 workload iterations
produced these medians:

| Workload | Process time | Interpreter time | Peak traced allocations |
| --- | ---: | ---: | ---: |
| Startup | 0.4826 s | 0.0007 s | 8,817,243 bytes |
| Function calls | 0.4770 s | 0.0105 s | 9,078,179 bytes |
| Arithmetic | 0.4006 s | 0.0105 s | 9,078,179 bytes |
| Collections | 0.3341 s | 0.0202 s | 9,688,778 bytes |
| Example functions | 0.4306 s | 0.0018 s | 9,078,756 bytes |
| Example collections | 0.3972 s | 0.0016 s | 9,078,711 bytes |

This sample is a smoke baseline from one machine, not evidence that a
different dispatch strategy or bytecode would improve representative
programs. No fixed collection-size limit is imposed; memory-exhaustion
diagnostics are tested separately.

The interpreter now dispatches the tokens already produced for each command
instead of tokenizing the same line again. A paired 3-run sample on Windows 11
with Python 3.14.0 and 3,000 iterations showed these in-process medians:

| Workload | Before | After | Change |
| --- | ---: | ---: | ---: |
| Function calls | 0.0483 s | 0.0408 s | 15.6% faster |
| Arithmetic | 0.0534 s | 0.0400 s | 25.1% faster |
| Collections | 0.1360 s | 0.1124 s | 17.4% faster |

These are local measurements, not guarantees; repeat the benchmark on the
target runtime and platform before drawing broader conclusions.

In one local microbenchmark of 10,000 repeated no-op function calls, cached
tokenization took about 14 ms versus about 70 ms without the cache. This
measures a narrow, repeated-source workload; use the harness on representative
programs before drawing broader conclusions.

The [1.5 checklist](../../todo.md) and [1.5 roadmap](../roadmap/1.5.md) make
this harness the baseline for the interpreter-speed, profiling, and bytecode
milestones. Its speed targets are provisional until the 1.4 baseline is recorded
here with the exact machine and command used. The
[1.6+ roadmap](../roadmap/1.6.md) adds build, bundle, and artifact-size gates on
top of the same baseline.
