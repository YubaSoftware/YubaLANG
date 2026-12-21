# Profiling guide

This guide explains how to find the next performance bottleneck without
needing to know Python internals. Start with YubaLANG's own profile report,
then use the benchmark harness or Python's built-in profiler only when a
host-level detail is needed.

## 1. Profile one YubaLANG program

Run:

```powershell
py -3 YubaLANG.py profile path\to\script.yl
```

The report shows elapsed time, hot commands, hot functions, traced allocation
totals, and collection-size summaries. Normal program stdout is redirected to
stderr so the human report stays readable.

Use `--json` for a versioned machine-readable report:

```powershell
py -3 YubaLANG.py profile --json path\to\script.yl
```

The JSON report has `schema_version: 1`. `commands.hot` and `functions.hot`
contain call counts, total time, self time, and maximum single-call time,
sorted by self time first. `self_seconds` excludes time spent in nested
commands or functions, so the first entry is usually the best place to start.
`total_seconds` includes nested calls; a high `total_seconds` with a small
`max_seconds` means many calls, while a high `max_seconds` points to one
expensive call. `allocations` contains current and peak traced bytes plus
allocation count. `collections.by_type` contains count, total size, and maximum
size for lists, dictionaries, sets, and tuples.

Use `--output PATH` to write the report instead of printing it. This keeps
normal program stdout on stdout and report output in the file:

```powershell
py -3 YubaLANG.py profile --json --output profile.json path\to\script.yl
```

Add `--trace` for timestamped events for calls, imports, resource cleanup, and
task scheduling. Task-scheduling events come from the deterministic async
scheduler and include task submission, drain, await, and cancellation.

Profiling is opt-in. With no profile command, the runtime keeps the normal
execution path and adds no profiler hook or allocation tracing.

### Worked example

Suppose a script repeatedly appends to a list inside a loop. Profile it first:

```powershell
py -3 YubaLANG.py profile --json --output slow.json slow.yl
```

If `commands.hot` shows `loop for` or `func call` consuming most of the time,
inspect `functions.hot` next. A function with a high `total_seconds` and a
small `max_seconds` is called many times, while a high `max_seconds` points to
one expensive call. Make one change, profile again, and compare the same
workload. For example, move a fixed calculation outside the loop or replace a
repeated string concatenation with a list and join. Keep the input size and
run count unchanged so the report compares the same work.

## 2. Measure the right workload first

Start with the repeatable benchmark suite from the repository root:

```powershell
py -3 tools\benchmark.py --runs 5 --iterations 1000 `
  --baseline tools\benchmarks\1.4-reference-windows-py314.json
```

Look at `execution median` for in-process interpreter time and `process median`
for startup time. The `--check` flag runs the CI-sized regression check:

```powershell
py -3 tools\benchmark.py --runs 3 --iterations 500 --check
```

Isolate one workload in a small `.yl` file when a benchmark case is slow. Keep
the script deterministic, remove output from the hot loop, and run it more than
once before drawing conclusions.

## 3. Find where the time goes

Python's built-in profiler needs no extra packages. Run it against your small
script and sort by self time:

```powershell
py -3 -m cProfile -s tottime YubaLANG.py path\to\script.yl
```

The table has one row per function:

- `ncalls` is how many times it ran.
- `tottime` is time spent in that function itself, excluding functions it
  called. This is usually the best column for finding the next bottleneck.
- `cumtime` is time spent in that function and everything it called. A large
  `cumtime` with a small `tottime` means the function is mostly waiting on
  other work.

Read the names from the bottom up:

- `nt.fsync`, `nt.open`, `nt.stat`, `_io.open`, and `nt.replace` are operating
  system calls. Time there is usually real file or process work, not interpreter
  overhead.
- `_evaluate_node`, `_invoke_function`, `execute_lines`, `resolve_function`, and
  `get_var` are interpreter internals. A large share here means the next win is
  likely a fast path, fewer allocations, or a cached lookup.
- Standard-library wrapper names such as `write_text`, `utf8_decode`, or
  `sha256` can reveal avoidable conversions or copies around library calls.
- Import machinery (`importlib._bootstrap*`) matters for startup and import
  workloads. Deferring an unused module is often cheaper than optimizing how it
  loads.

If the top row is a built-in function, look at the rows immediately below it to
see which wrapper called it. For example, a profile of a file-encoding-hash loop
showed `nt.fsync`, `_io.open`, and `nt.replace` dominating the time, with the
encoding and hashing wrappers taking very little; removing duplicate `bytes`
copies in those wrappers was still worthwhile, but it could not change the
overall I/O cost.

## 4. Change one thing and verify it

Before changing code, capture the workload's median and keep a note of the
workload size. Make one focused optimization, rerun the same command, and
compare the median rather than a single sample. Re-run the CI benchmark check
and the relevant test suite:

```powershell
py -3 tools\benchmark.py --runs 3 --iterations 500 --check
py -3 -m unittest discover -s tests
```

Every optimization needs a regression test for both the optimized value path
and its diagnostics or error locations. If a change only helps one host or is
within measurement noise, treat it as unproven. If a target cannot be met
without changing language behavior, record the data and renegotiate it in the
performance report instead of silently dropping it.

## 5. Keep the loop simple

A useful loop is: run a representative workload, profile it, pick the largest
avoidable cost, make one change, check the benchmark and tests, and write down
the result. The recorded baseline and comparison output in
[runtime performance](performance.md) make each step repeatable across Windows,
Linux, and macOS.
