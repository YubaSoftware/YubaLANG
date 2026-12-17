# Profiling guide

This short guide explains how to find the next performance bottleneck without
needing to know Python internals. The interpreter is written in Python, but the
benchmark harness and Python's built-in profiler report the same workload costs
in plain terms: time spent in interpreter logic, time spent in library code,
and time spent waiting on the operating system.

## 1. Measure the right workload first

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

## 2. Find where the time goes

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

## 3. Change one thing and verify it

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

## 4. Keep the loop simple

A useful loop is: run a representative workload, profile it, pick the largest
avoidable cost, make one change, check the benchmark and tests, and write down
the result. The recorded baseline and comparison output in
[runtime performance](performance.md) make each step repeatable across Windows,
Linux, and macOS.
