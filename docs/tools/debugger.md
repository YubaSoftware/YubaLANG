# Debugger guide

YubaLANG includes a host-side debugger API, an interactive terminal frontend,
and a Debug Adapter Protocol (DAP) server for editor clients. All three inspect
the same execution hooks and keep the program's normal standard output
separate from debugger UI output.

## Interactive debugger

Start a session with one or more one-based breakpoints:

```text
YubaLANG debug --break 3 --break main.yl:10 main.yl
```

A breakpoint without a file applies to the entry source file when the session
starts; breakpoints added interactively without a file apply to the current
source. Prompts and debugger output go to standard error. The prompt is
`(yuda) `.

| Command | Effect |
| --- | --- |
| `continue` (`c`) | Run to the next breakpoint or program end. |
| `step` (`s`) | Stop before the next executed statement, entering calls. |
| `next` (`n`) | Stop at the next statement at the current or shallower depth. |
| `finish` (`f`) | Run until the current function returns. |
| `stack` (`bt`, `where`) | Show the call stack. |
| `vars` (`variables`, `p`) | Show a shallow snapshot of visible variables. |
| `watch <expression>` / `unwatch <expression\|index>` / `watches` | Manage and show watch expressions. |
| `eval <expression>` | Evaluate an expression in the stopped frame. |
| `list [file:]line` (`l`) | Show source around the current or requested line. |
| `break [file:]line [if expression]` (`b`) | Set a breakpoint, optionally conditional. |
| `condition [file:]line <expression>` | Add or replace a breakpoint condition. |
| `delete [[file:]line]` (`d`) / `breakpoints` (`bl`) | Remove or list breakpoints. |
| `exception [kind\|off]` (`catch`) | Stop when an exception is raised, optionally filtered by error kind. |
| `tasks` | List async tasks with ids, names, states, and locations. |
| `suspend <id\|name>` / `resume <id\|name>` | Suspend or resume a pending or timed async task. |
| `cancel <id\|name>` | Request cancellation of an async task. |
| `quit` (`q`) | End the session without running the rest of the program. |
| `help` (`h`, `?`) | Show the command list. |

Pressing Enter steps to the next statement. End-of-input continues execution.
Each stop reports its reason (`breakpoint`, `step`, `next`, or `finish`),
source location, and function depth. Conditional breakpoints evaluate their
expression in the stopped frame and stop only when it is true. Watch
expressions are re-evaluated at every stop and report evaluation errors inline
without aborting the session.

Task commands accept a numeric id (optionally prefixed with `#`) or an exact or
case-insensitive task name. Suspending a pending timer task prevents the timer
from firing until it is resumed; cancelling a task requests cooperative
cancellation and drops pending timers. Cleanup and `defer` actions still run
when a task completes, fails, or is cancelled.

Set `YUBALANG_DEBUG_EVENTS` to a path to attach the non-interactive debugger to
any run and write one JSON object per stop to that file. Set
`YUBALANG_DEBUG_BREAKS` to a comma-separated list such as `main.yl:3,10` to
register breakpoints for that stream. `YUBALANG test --debug-events PATH`
attaches the same stream to every output-based and in-language test, and
`YUBALANG repl --debug` or `:debug on|off` attaches the interactive frontend
to a REPL session.

## Debug Adapter Protocol server

Editor clients use the same debugger through a stdio DAP server:

```text
YubaLANG debug --dap [file.yl]
```

The client sends `Content-Length`-framed JSON over stdin/stdout. The adapter
keeps its protocol loop on the main thread and runs the debugged program on a
worker thread, so requests such as `threads`, `stackTrace`, `scopes`,
`variables`, `evaluate`, and `source` observe a stable stop. The default
program may be supplied as the positional argument; a `launch` request may also
provide `program`, `args`, `cwd`, and `stopOnEntry`. `--break` is rejected in
DAP mode because breakpoints are supplied by the client through
`setBreakpoints`.

Supported requests and behavior:

- `initialize` advertises configuration-done support, conditional breakpoints,
  hover evaluation, terminate, and the `all` exception breakpoint filter.
  Function breakpoints, `setVariable`, and restart are not supported and return
  actionable errors.
- `launch` selects the program, arguments, working directory, and stop-on-entry
  option. `configurationDone` starts the program.
- `setBreakpoints` replaces breakpoints for the supplied `source.path`;
  breakpoints may be conditional. `setExceptionBreakpoints` installs or clears
  exception breakpoints.
- `continue`, `next`, `stepIn`, and `stepOut` resume execution and report
  execution events. `terminate` and `disconnect` stop the debuggee.
- `threads` lists `main` plus one thread entry per async task snapshot at the
  current stop. `stackTrace`, `scopes`, `variables`, `evaluate`, and `source`
  inspect the stopped frame; locals are exposed through a read-only scope.
- Program stdout and stderr are forwarded as DAP `output` events with the
  corresponding categories, and completion reports exit status and a
  `terminated` event.

The adapter implementation is `lang/dap.py`. Protocol framing, breakpoint,
stepping, evaluate, source, async-thread, error, and CLI round-trip behavior
are covered by `tests.test_dap`; run it with:

```text
py -m unittest tests.test_dap tests.test_debugger tests.test_debugger_frontend
```

## Host API

Attach `lang.debugger.Debugger` to a `Runtime` to observe stops directly. The
synchronous stop callback receives a `DebugEvent` before each stopped
statement with the source location, reason, call stack, function depth, and a
read-only shallow snapshot of visible variables. Choose the next action with
`continue_execution()`, `step_into()`, `step_over()`, or `step_out()`;
`Debugger.breakpoints` lists `(source_name, line)` pairs and
`clear_breakpoints()` clears them. Async events also expose task snapshots and
`suspend_task`, `resume_task`, and `cancel_task` callbacks.

## Manual smoke test and configurations

The DAP server is exercised end to end through the CLI in
`tests.test_dap.DapCliTests.test_debug_dap_cli_roundtrip` using the source
checkout (`py -3 YubaLANG.py debug --dap`) with initialize, launch,
configurationDone, output capture, terminated, and disconnect. The interactive
frontend is exercised by `tests.test_debugger_frontend` and the REPL debug
attachment by `tests.test_repl`.

For a manual smoke test on a desktop host, start the adapter:

```text
py -3 YubaLANG.py debug --dap
```

Configure an editor's generic DAP client to launch that command over stdio,
open a small `.yl` file, set a line breakpoint, launch with
`{"program": "path\\to\\program.yl"}`, inspect locals, evaluate an expression,
and continue to termination. Record the editor name and version, client
extension version, command, OS, and Python version in release evidence. Protocol
tests verify framing and behavior but do not substitute for a desktop client
observation; see the release evidence in the
[1.5 roadmap](../roadmap/1.5.md#milestone-6---tooling-and-release-gates).
