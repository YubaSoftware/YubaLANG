# Bytecode engine and cache

YubaLANG 1.5 adds an experimental bytecode execution engine and a safe
validation-first bytecode cache while keeping the optimized tree-walking
interpreter as the reference implementation and fallback. The engine switch
selects between them without changing language behavior, diagnostics, or
resource cleanup order.

## Engine selection

Use the leading CLI option to choose an engine for one invocation:

```powershell
py -3 YubaLANG.py --engine=auto program.yl
py -3 YubaLANG.py --engine=bytecode program.yl
py -3 YubaLANG.py --engine=interpreter program.yl
py -3 YubaLANG.py --engine bytecode program.yl
```

`--engine` is a global option before the file or subcommand, for example
`YubaLANG --engine=bytecode run .` or `YubaLANG --engine=interpreter debug
program.yl`. It applies to direct file execution, `run`, `debug`, and `test`.
An invalid flag value exits with status `2` and an explanatory message.

`YUBALANG_ENGINE=auto|interpreter|bytecode` supplies the default when the flag
is omitted. The CLI also rejects an invalid environment value with status `2`.
The interpreter API accepts the same values:

- `Runtime(engine="auto")`
- `execute_lines(lines, runtime, source_name, line_numbers=None, namespace=None, engine=None)`
- `interpret(source, runtime, source_name="<memory>", engine=None)`
- `run_file(path, program_args=None, runtime=None, debugger=None, engine=None)`

An explicit `engine` argument updates `runtime.engine`; invalid values raise
`ValueError` before any source runs.

| Engine | Behavior |
| --- | --- |
| `auto` | Uses the VM for programs that can amortize compilation over a loop; uses the interpreter for short or straight-line programs. |
| `bytecode` | Forces the bytecode path when compilation succeeds; unsupported regions or compile failures still fall back to the interpreter. |
| `interpreter` | Always uses the optimized tree-walking interpreter. Use this to debug or compare behavior. |

The `auto` heuristic is intentionally conservative: an empty program, a
single-line program, or a program without a `loop for ` or `loop while ` line
stays on the interpreter, so compilation is not paid for startup-sensitive
scripts. Programs with an executable loop select the VM. The default remains
`auto`; forcing `bytecode` or making it the only engine is a separate release
decision gated on the recorded benchmark and differential-test evidence.

## Instruction format and lowering

The compiler lives in `lang/bytecode.py`. It does not introduce a second parser
or static analyzer: it consumes the same tokenized command lines and validated
expression trees produced by `lang.syntax`, `lang.expressions`, and
`lang.patterns`, plus parsed type specifications from `lang.type_system`.

A `BytecodeProgram` contains:

- `instructions`: a tuple of `Instruction(op, arg, line)`. `op` is an `Op`
  integer opcode, `arg` is an opcode-specific operand (a constant index, name,
  jump target, count, or small tuple), and `line` is the original 1-based source
  line.
- `constants`: scalar literal values (`str`, `int`, `float`, `bool`, `none`)
  referenced by `LOAD_CONST`.
- `source_name`, `source_hash`, and `source_by_line`: the source identity and
  original line text used by diagnostics.
- `source_map`: an ordered tuple of `SourceMapEntry(instruction, line)` entries,
  one per instruction, mapping each instruction index back to its source line.
- `bytecode_version`, `schema_version`, `runtime_version`, and
  `language_version` compatibility metadata.

`Op` values are stable numeric identifiers in the cache format (`NOP = 0`
through `DICT_INSERT = 47` in bytecode version `1`). The opcode set covers
straight-line commands, assignments, unary/binary/comparison operations, jumps
and short-circuit conditions, boolean checks, collections and indexing,
f-strings, ranges, calls and method/attribute lookup, returns and yields, block
scopes, loop iterators and counted loops, loop-pattern binding, exceptions and
cleanup signals, and record and function invocation hooks. The full table and
argument shapes are defined by `Op` and `_valid_instruction_arg` in
`lang/bytecode.py`.

Lowering is hybrid by design while the VM is experimental. Commands outside the
native instruction set (function definitions, record declarations, methods and
constructors, `try` blocks, `match`, `defer`, tests, unusual commands, and
lexically invalid lines) lower to a `RAW_LINES` instruction that delegates that
region to the reference interpreter, or expressions that cannot be lowered use
`EVAL_SOURCE`. The source map still records the original line, so locations and
diagnostics stay identical. If compilation itself raises or cannot represent a
program, `compile_program` returns `None` and `execute_lines` runs the whole
program on the reference interpreter. Consequently the VM is a
performance-oriented partial lowering with interpreter-equivalent fallback, not
a claim that every language construct executes natively in the VM.

## Runtime equivalence

The VM reuses authoritative runtime helpers for type checks, assignment,
container-mutation validation, expression operators, record and function
invocation, coverage, the debugger hook, diagnostic formatting, and cleanup:

- `LINE` instructions update the runtime source location, coverage, and
  debugger hooks before executing work for that line.
- Scope instructions open and close the same runtime scopes as the interpreter.
  `break`, `continue`, `return`, and runtime errors unwind scopes through the
  same cleanup signal path, including the rule that an error while closing an
  outer scope replaces an inner cleanup error.
- Loops support both iterator and counted forms, destructuring patterns, and
  break/continue jump targets.
- Exceptions, resources, `defer`, and generator cleanup raise and catch the
  same runtime signals as the interpreter, so cleanup order and diagnostics
  match.

`tests/test_milestone2_bytecode.py` is the differential suite. It runs
representative conformance cases, the fuzz regression corpus, documented
examples, error and cleanup cases, and the full repository test suite through
both engines and compares output, exit status, diagnostics, and runtime cleanup
state. Run it directly or with the full suite:

```powershell
py -3 -m unittest tests.test_milestone2_bytecode
py -3 -m unittest discover -s tests
```

## Cache artifacts and validation

Compiled programs are cached as JSON-derived data under the per-user cache
directory:

- Windows: `%LOCALAPPDATA%\YubaLang\bytecode` (falling back to `%TEMP%` or the
  user profile).
- Unix-like systems: `$XDG_CACHE_HOME/yubalang/bytecode`, or
  `~/.cache/yubalang/bytecode` when `XDG_CACHE_HOME` is unset.
- `YUBALANG_CACHE_DIR` overrides the root directory.
- Setting `YUBALANG_NO_BYTECODE_CACHE` to any non-empty value disables cache
  reads and writes. Setting it to an empty value leaves the cache enabled.

A cache file is placed at `v<bytecode_version>/<source_hash>.json`. The source
hash is a SHA-256 digest over the UTF-8 source lines with length prefixes so
line boundaries are unambiguous. The artifact contains:

- `schema_version`, `cache_format_version`, `bytecode_version`,
  `runtime_version`, and `language_version`.
- `source_hash` and `program_hash`. `program_hash` is a SHA-256 digest of the
  canonical JSON payload (`constants`, `instructions`, and `source_map`).
- `constants`, `instructions` (as `[opcode, arg, line]` lists), and
  `source_map` (as `[instruction_index, line]` lists).

Before a cache entry is used, `load_cached_program` validates the JSON shape,
all version fields, the source hash, the program hash, scalar-only constants,
valid opcode numbers, opcode-specific argument shapes, instruction and source
map alignment, and source line bounds. Anything corrupt, truncated, stale,
tampered, or written by a different runtime or language version returns `None`
and is ignored; the source is compiled again (or runs on the interpreter if
compilation fails). Disk reads and writes are skipped for non-default line
mappings, such as synthetic test line numbers.

Writes are atomic: the artifact is serialized to a temporary file in the target
directory and then moved into place with `os.replace`. If serialization or
replacement fails, the existing artifact is left untouched and the temporary
file is removed. Cache failures never change program behavior. Within one
process, a bounded in-memory cache reuses compilation results keyed by source
lines, line numbers, source name, and disk-cache mode;
`clear_compile_cache()` clears it.

## Cache trust and distribution model

Cache artifacts are derived execution data, not executable Python and not
installation metadata:

- They are plain JSON containing scalar constants, numeric instructions, source
  line integers, and digests. They are never imported, `exec`-ed, unpickled, or
  treated as code.
- They contain no package manifest, dependency resolution, entry point, module
  search path, or file-install instructions. Placing an artifact in the cache
  directory cannot install a package or make an import resolve.
- Validation happens before use, and invalid entries are ignored and replaced
  by a fresh compilation. A hostile cache file can at worst cause recompilation
  or denial of a cache hit; it cannot cause the runtime to execute content that
  is not already in the YubaLANG source being run.
- Caches are per-user and machine-local. They are safe to delete at any time
  and are not a distribution format for programs, libraries, or updates.
  Distribution and installation remain the job of YubaPKG and the standalone
  executable packaging flow, with their own manifest, lockfile, and signature
  rules.

Because cache entries are an optimization only, the documented fallback to the
interpreter is always available: delete the cache directory, set
`YUBALANG_NO_BYTECODE_CACHE=1`, or run with
`--engine=interpreter`/`YUBALANG_ENGINE=interpreter`.
