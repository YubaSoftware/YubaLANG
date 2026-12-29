# Test runner and coverage guide

`YubaLANG test` runs output-based fixtures and in-language `test`/`expect`
blocks with shared filtering, hooks, timeouts, parallel output tests, JSON/TAP
and JUnit reporting, and opt-in coverage.

## Test formats

An output test is a `.yl` file paired with a sibling `.expected.txt` file. The
runner executes the program in a separate interpreter process with the test's
directory as the working directory and compares exact standard output after
normalizing line endings. A missing expected file is an error. Setup and
teardown hooks are `.yl` files: `<stem>.setup.yl` and `<stem>.teardown.yl`
apply to one test, while `_setup.yl` and `_teardown.yl` apply to every test in
a directory. A failing setup marks affected tests as errors, and a failing
teardown adds an error result.

In-language tests declare `test`/`expect` blocks directly in a `.yl` file. The
runner executes top-level setup code once, then each selected test in an
isolated scope with its own standard-output capture:

```hl
func define add a b
    return a + b
endfunc

test addition works
    expect add(2, 3) == 5
    expect add(0, 0) == 0
endtest
```

`expect <boolean expression>` fails the test when the expression is false.
`test` blocks are skipped during normal execution. A file containing test
blocks runs as an in-language suite; a file without them uses the expected
output form. Each in-language test receives a fresh scope, cancels pending
tasks created during the test in `finally`, closes resources registered during
it in reverse order, and reports unawaited failed tasks as failures.

## Command line

```text
YubaLANG test [--filter PATTERN|-k PATTERN] [--json|--tap]
              [--coverage] [--jobs N] [--timeout SECONDS]
              [--junit PATH] [--min-coverage PERCENT]
              [--coverage-html DIR] [--debug-events PATH]
              [file-or-directory]
```

The default path is `tests/cases` and the default timeout is 10 seconds.
`--filter` matches file names, relative paths, and in-language test names.
`--jobs` runs output-based tests concurrently. Results are always assembled and
reported in deterministic discovery order (sorted relative paths, then test
declaration order), so parallel runs do not reorder output or JSON test
entries. `--json` reports path, filter, counts, test names, statuses, details,
expected/actual output, and optional coverage. `--tap` prints TAP version 13.
`--junit PATH` writes JUnit XML. `--debug-events PATH` attaches the
non-interactive debugger stream to every output-based and in-language test.

Text output includes a unified diff for mismatches. A test run exits with
status `1` when any test fails or errors, or when `--min-coverage` is not met;
status `2` reports invalid arguments, and an empty selection fails. With
`--coverage` or `--coverage-html`, per-test coverage is merged across the run.
Without coverage flags, test output and JSON report shape are unchanged.

## Timeouts and async diagnostics

The runner passes `--timeout` to hooks and subprocess and in-language cases via
`YUBALANG_TEST_TIMEOUT`. The interpreter installs it as a cooperative runtime
deadline, and each in-language test receives a per-test budget with cleanup.
Exceeding it reports `ERROR` with `timed out after ...`, runtime async
diagnostics (`tasks=... pending=... suspended=... unawaited_errors=...
timers=... now=...`), and any partial standard output. Output tests and hooks
run under a host grace of `max(20.0, min(30.0, timeout * 0.25))` seconds so the
interpreter can start and self-diagnose before a forced kill, including on slow
or emulated architectures. Unified
async-aware failure handling cancels pending tasks and closes registered resources in
reverse order. Non-async tests keep their existing pass/fail behavior and
expected-output comparison. Timeout details and deterministic test paths are
described in the [master reference](../master-reference.md#test-runner).

## Coverage

Coverage is opt-in (`--coverage`, `--min-coverage`, or `--coverage-html`). Each
test runs with the `YUBALANG_COVERAGE_FILE` side channel enabled. The
interpreter writes a JSON object containing `version`, per-file line hit counts,
and additive `branches` and `functions` maps when branch or function data is
present. Existing side-channel fields are preserved.

- **Line coverage** counts executable statements. Each file reports covered and
  total executable lines, percentage, hit counts, and uncovered line numbers.
  Blank lines, comments, and block terminators are excluded.
- **Branch coverage** counts selected `if`, `elseif`, `else`, and `case`
  headers and adds a `branches` summary with covered/total counts and
  percentage.
- **Function coverage** counts declared functions, record methods, and record
  constructors, including private and async functions. A function is covered
  when its body is invoked at least once. Reports include covered/total counts,
  percentage, invocation counts, and uncovered function names.
- **HTML coverage** (`--coverage-html DIR` or `--coverage-html=DIR`) enables
  coverage and writes a deterministic static report: `index.html` and one page
  per source file. File pages are named from the source path with characters
  other than letters, digits, `-`, and `_` replaced by `_` (for example
  `sample.yl` becomes `sample_yl.html`). Pages show line hit counts, branch and
  function markers, and a function table with invocation counts. Re-running
  with identical inputs produces byte-identical output.

`--min-coverage PERCENT` fails the run when overall line coverage is below the
threshold. Text reports print the overall executable-line, branch, and function
percentages and per-file summaries; JSON reports add a `coverage` object with
the same summaries.

## Manual smoke test and related tests

Run the runner from the repository root with:

```text
py -3 YubaLANG.py test examples/getting-started.yl
py -3 YubaLANG.py test --coverage --coverage-html coverage-html examples/testing
py -3 YubaLANG.py test --json --min-coverage 50 examples/getting-started.yl
```

The automated coverage and runner tests are:

```text
py -m unittest tests.test_runner tests.test_coverage
```

They cover output fixtures, in-language tests, setup/teardown hooks, filtering,
parallel discovery ordering, JSON/TAP/JUnit output, async timeout cleanup and
partial output, function coverage side-channel round trips, minimum coverage,
and deterministic HTML report generation.
