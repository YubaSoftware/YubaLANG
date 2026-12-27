# REPL guide

`YubaLANG repl` starts an interactive interpreter session. The REPL keeps
variables, functions, and resources across entries and reports errors without
ending the session.

## Multiline blocks

Enter one source line per prompt. An incomplete block switches the prompt from
`yl> ` to `... ` and continues collecting lines until the matching terminator
is entered. The REPL collects `if`/`endif`, `func`/`endfunc` (including
`func private define` and `async func` declarations),
`loop`/`endloop`, `try`/`endtry`, `match`/`endmatch`, `defer`/`enddefer`, and
`record method`/`endmethod` and `record constructor`/`endconstructor` blocks.
Single-line `defer close <variable>` remains a single statement. End-of-input
discards an incomplete block with a notice naming the expected terminator.

```text
yl> async func define value -> int
... return 42
... endfunc
yl> func call value -> task
```

## REPL commands

| Command | Effect |
| --- | --- |
| `:help` (`:h`, `:?`) | Show the command list. |
| `:type <name\|expression>` | Show a variable's declared type or the runtime type of an expression. |
| `:doc <name>` (`:d`) | Show documentation for a declaration loaded in the session or a built-in. |
| `:load <path>` | Execute a source file in the current session and remember it for `:doc`. |
| `:save <path>` | Save successfully executed session source to a file. |
| `:history` | Show up to 20 recent history entries. |
| `:debug on\|off` | Attach or detach the interactive debugger supplied by `YubaLANG repl --debug`. |
| `:reset` (or `reset`) | Close tracked files and start with a fresh runtime. |
| `exit` / `quit` | Leave the REPL and close tracked resources. |

History is stored in `~/.yubalang_history` by default; set `YUBALANG_HISTORY`
to another path. When the host provides `readline`, tab completion suggests
commands, types, variables, functions, and built-in documentation names.
Interactive history is bounded to the most recent 1000 entries and skips
blank lines and immediate duplicates.

## Debugging a session

Start the REPL with the interactive debugger attached:

```text
YubaLANG repl --debug
```

The debugger prompt and output are written to standard error so REPL output on
standard output remains readable. Use `:debug on` and `:debug off` to toggle
attachment during the session, and see the
[debugger guide](debugger.md) for breakpoint, watch, evaluation, and async task
commands.

## Non-interactive smoke test

`tests.test_repl` drives the same command loop with injected input and output,
covering state persistence, multiline functions, multiline async functions,
`reset`, and REPL commands. Run it with:

```text
py -m unittest tests.test_repl
```
