# Projects and packages

YubaLANG projects use a dependency-free JSON manifest named `yuba.json` and a
generated `yuba.lock.json`. Both files should be checked into version control.
YubaLANG 1.5 accepts manifests targeting runtime 1.2, 1.3, 1.4, or 1.5 and
reads lockfile formats 1, 2, and 3. Format 1 records direct dependencies only;
format 2 records the complete path/Git graph; format 3 adds exact registry
releases, artifact hashes, and the complete graph. YubaPKG remains the owner of
format 3 and registry resolution/installation; the YubaLANG package commands
continue to install path/Git sources and write format 2. No fourth lockfile
format was added in 1.5.

## Compatibility matrix

This table describes the YubaLANG package contract for 1.5 and the retained
YubaPKG 0.1.0 contract. The earlier 1.4 compatibility contract was exercised
by the cross-platform CI, package-build, and YubaPKG integration checks in
[run #46807362211](https://github.com/YubaSoftware/YubaLANG/actions/runs/46807362211)
on commit `bbc37cb` (Windows, Linux, and macOS with Python 3.10 through 3.14);
that run is 1.4 evidence and is not a claim of 1.5 CI coverage. The 1.5 package
and gating behavior is covered by `tests.test_packages` on the tested local
configuration recorded in the [1.5 roadmap](../roadmap/1.5.md#milestone-6---tooling-and-release-gates).

| Tool/runtime | Manifest targets accepted | Lock formats read | Format written | Package behavior |
| --- | --- | --- | --- | --- |
| YubaLANG 1.5 | 1.2, 1.3, 1.4, 1.5 | 1, 2, 3 | 2 for its path/Git commands | Imports installed registry packages from a format-3 graph offline; does not resolve or download them. Gates declared `async` and `ffi-v2` capabilities in manifest projects. |
| YubaPKG 0.1.0 (1.4 contract) | 1.2, 1.3, 1.4 | 1, 2, 3 | 3 | Resolves path, Git, and registry dependencies; install upgrades format-1/2 locks. Registry releases must declare support for the requested YubaLANG runtime. A YubaPKG release supporting 1.5 manifests keeps format 3 ownership. |
| YubaLANG 1.2 | 1.2 | Not guaranteed by this release | Legacy behavior | YubaLANG 1.3, 1.4, and 1.5 syntax and format-3 registry imports are outside its compatibility contract. |

Accepting a manifest version does not make newer language syntax available in
an older runtime. Package metadata is the registry publisher's compatibility
claim; the runtime verifies the locked package identity and content, not that
the package source actually obeys the declared language-version target.
The optional `features` list is capability metadata checked by YubaLANG 1.5,
and `yubalang` may be an exact supported release or a range such as
`>=1.4 <2.0` or `>=1.5`. Existing 1.4 manifests and lockfiles remain valid.
Format ownership remains coordinated: YubaLANG still writes format 2 for its
path/Git commands, reads formats 1, 2, and 3, and YubaPKG still writes format
3; there is no fourth lockfile format.

The bundled `std.*` modules are supplied by the YubaLANG runtime and are not
package dependencies. They work with YubaLANG and YubaPKG projects without
manifest entries, lockfile changes, or an install step. Both tools continue to
manage path and Git dependencies. Registry packages are managed by YubaPKG;
the YubaLANG runtime can verify and import their installed format-3 lockfiles.

## Create a project

```text
YubaLANG package init
YubaLANG main.yl
```

`package init [directory]` creates a manifest and a starter `main.yl`. A
manifest has the following fields:

```json
{
  "name": "sample",
  "version": "0.1.0",
  "entry": "main.yl",
  "yubalang": "1.5",
  "features": ["generics", "record-methods", "generators", "defer"],
  "dependencies": {}
}
```

`name`, `version`, `entry`, and `yubalang` are required strings. Dependencies
are named packages whose source is either a relative path or a Git URL.
YubaLANG 1.5 accepts manifests targeting versions `1.2`, `1.3`, `1.4`, and
`1.5`; projects initialized by YubaLANG 1.5 target `"yubalang": "1.5"`.
Existing manifests targeting `1.2`, `1.3`, or `1.4` remain accepted.

The optional `features` array declares capabilities the project requires.
Unknown or unavailable capabilities cause an actionable manifest error.
The `yubalang` field also accepts runtime ranges, for example
`">=1.4 <2.0"` or `">=1.5"`. Ranges are matched against the running YubaLANG
release before execution.

```json
{
  "name": "sample",
  "version": "0.1.0",
  "entry": "main.yl",
  "yubalang": "1.5",
  "dependencies": {
    "local_math": { "path": "../local_math" },
    "text_utils": { "git": "https://github.com/example/text-utils.git" }
  }
}
```

Registry dependencies use a semantic-version range and are resolved by
YubaPKG against the configured trusted registry:

```json
{
  "name": "sample",
  "version": "0.1.0",
  "entry": "main.yl",
  "yubalang": "1.5",
  "dependencies": {
    "text_utils": { "registry": "^1.2.0" }
  }
}
```

Set `YUBAPKG_REGISTRY_URL` to the trusted HTTPS base URL before using a
registry dependency. The package-manager implementation currently supports one
registry endpoint per resolution, and does not provide publishing,
authentication, search, or private registries. See the
[YubaPKG registry protocol](https://github.com/YubaLANG/YubaPKG/blob/main/docs/registry.md).

The path is relative to the project manifest. Each dependency directory must
contain its own `yuba.json`; its `name` must match the dependency key. The
`entry` field identifies the module loaded when a package is imported by name.
Git URLs may optionally include a `rev` field naming a branch or tag:

```json
"text_utils": {
  "git": "https://github.com/example/text-utils.git",
  "rev": "v1.0.0"
}
```

## Manage dependencies

```text
YubaLANG package add local_math --path ../local_math
YubaLANG package add text_utils --git https://github.com/example/text-utils.git
YubaLANG package add text_utils --git https://github.com/example/text-utils.git --rev v1.0.0
YubaLANG package install
YubaLANG package update
YubaLANG package update text_utils
YubaLANG package list
YubaLANG package check
YubaLANG package verify
YubaLANG package remove text_utils
YubaLANG run [project-directory] -- first second
```

YubaPKG additionally supports:

```text
yubapkg package add text_utils --registry "^1.2.0"
yubapkg package install --offline
yubapkg package install --frozen
```

`--offline` installs from an existing lock and local caches only.
`--frozen` validates the manifest, lock, and installed packages without
resolving, downloading, or writing.

Arguments after `--` are passed to the project entry point and can be read
with `std.process.args()`. When executing a source file directly, arguments
after the file name are passed the same way.

`add` and `remove` update the manifest and lockfile. `install` recursively
locks dependencies declared by dependencies, preserving previously locked Git
revisions when sources are unchanged. A new Git dependency resolves its
requested revision or the default branch head. Git dependencies are cloned
under `.yuba/packages/<name>` relative to the manifest that declares them and
checked out at the locked commit. `update` refreshes Git revisions (or only the
named direct dependency), except where the manifest explicitly pins `rev`.
Path dependencies always point at the current contents of the specified
directory. Removing a Git dependency updates the manifest and lockfile; its
unused checkout may remain in `.yuba/packages`.

Lockfiles are deterministic JSON. Format 2 records path/Git dependencies;
format 3 records registry version, origin, artifact URL, SHA-256, installed
tree digest, package identity, and a nested `dependencies` object. The same
graph is written to each dependency's own lockfile so imports resolve relative
to that package's manifest. Path dependencies remain live directories and are
not content-addressed; Git packages are pinned to exact commits; registry
packages are verified against cached artifacts and their installed tree.
`package check` is offline and verifies lock consistency and installed
packages. YubaLANG runtime imports accept registry lock entries but do not
perform registry resolution or downloads. Use `yubapkg package install` to
update the lock and install artifacts. Format-1 and format-2 locks are upgraded
by YubaPKG; YubaLANG's own path/Git installer continues to write format 2.
`package verify` performs the offline consistency check and additionally
verifies every cached registry artifact SHA-256 and installed package tree.

## Manifest features

`features` is validated as an array of unique capability names. YubaLANG 1.5
recognizes the following capabilities:

| Capability | Meaning |
| --- | --- |
| `generics`, `record-methods`, `generators`, `defer`, `match`, `enums`, `type-aliases`, `lambdas` | Language features retained from earlier releases. |
| `regex`, `glob`, `archive`, `sqlite`, `tempfile`, `uuid`, `decimal`, `statistics`, `logging`, `terminal`, `env` | Standard-library capabilities. |
| `ffi`, `ffi-v2` | The legacy native bridge and the 1.5 FFI v2 boundary, `std.c`, descriptors, and `ffi abi`. |
| `async` | Deterministic async functions, tasks, channels, select, deadlines, timeouts, and `_async` standard-library APIs. |
| `bytecode`, `profiling`, `native-acceleration` | 1.5 execution and observability capabilities. |
| `function-coverage`, `coverage-html`, `coverage`, `lsp`, `dap`, `debugger`, `doc-comments` | Tooling capabilities. |

Any other capability name, a non-array `features`, or a non-string entry is
rejected while reading the manifest; duplicate names are de-duplicated. The
inherited and metadata
capabilities are accepted declarations; `async` and `ffi-v2` are additionally
gated at run time for manifest-backed projects.

Before executing a source file that belongs to a manifest project, YubaLANG
scans the source for gated 1.5 features. A missing declaration fails before
the program runs with a source diagnostic naming the required capability and
the manifest path, and with exit status `1`:

- `"async"` is required for `async func` declarations, `await` expressions or
  calls, task commands (`spawn`, `cancel`, `channel`, `task`, `deadline`,
  `timeout`, `select`), and `_async` standard-library API calls. Strings and
  comments are ignored.
- `"ffi-v2"` is required for `import std.c` or `import c`, `ffi abi`, and
  `ffi call` signatures using the new scalar types, descriptors such as
  `ptr<...>`/`borrow<...>`/`mut<...>`/`owned<...>`/`out<...>`/`array<...>`/
  `struct<...>`/`callback<...>`, `varargs`, `error`/`errno` modifiers, or
  `calling=` modifiers. The legacy 1.4 narrow `ffi call` scalars (`i32`,
  `i64`, `f64`, `bool`, `void`) remain ungated.

A source file outside any manifest project (for example a standalone `.yl`
file) is not gated. A 1.4 manifest that runs synchronous, legacy-FFI source
continues to run without new declarations; only source that adopts the gated
1.5 syntax or APIs must add `"async"` or `"ffi-v2"` to `features`. Imports or
dependency sources inside a manifest project are checked against that
project's manifest as well. The check runs before execution and does not
replace normal parser, type, or package validation.

```json
{
  "name": "concurrent_sample",
  "version": "0.1.0",
  "entry": "main.yl",
  "yubalang": "1.5",
  "features": ["async", "ffi-v2"],
  "dependencies": {}
}
```

The gate is covered by `tests.test_packages`, including manifest rejection,
declared-feature allowlisting, legacy narrow FFI acceptance, and the standalone
file bypass.

## Import modules

Bundled standard-library imports use the reserved `std.*` namespace and do not
need a dependency declaration:

```hl
import std.path as path
import std.json as json

define var file_name: string = ""
func call path.join "config" "app.json" -> file_name
```

They are provided by the runtime, so they also work after a locked offline
install and do not add entries to `yuba.lock.json`. The complete module
inventory and compatibility policy are in the
[standard-library reference](../features/standard-library.md).

An import matching a bundled `std.*` module resolves to the runtime library
first. Other imports are relative to the importing source file, unless the
first name is a declared package dependency:

```hl
import helpers
import local_math as math

define var answer: int = 0
func call math.add 20 22 -> answer
text output answer
```

For a non-standard import, a dependency declared in the nearest package
manifest takes precedence over a local file with the same first name. Otherwise, `helpers`
resolves to `helpers.yl` or `helpers/main.yl` beside the importing file.
Dotted imports follow directories, for example `import tools.math` resolves
to `tools/math.yl` or `tools/math/main.yl`; without an explicit alias its
namespace is `math`. For a package import, the manifest's `entry` is used.
Dependencies of imported packages resolve from that package's own manifest
and locked graph, including transitive path, Git, and installed registry
packages. Imports are
loaded once per run. Dependency cycles are reported during installation or
validation; module-import cycles are errors at runtime.

Module-level functions are public by default and available through the
namespace; `func call namespace.function` is the call form. A module can mark
a helper private with `func private define helper ... endfunc`. Private
functions remain callable from the module's other functions but are not
available to importers. Module top-level commands run once when imported, and
variables declared there use the interpreter's shared global scope. An `as`
alias must be a valid identifier.

Missing modules and package/lockfile problems are reported with an actionable
source diagnostic or package-manager error. Runtime imports use the checked
lock graph and do not access the network; run `package install` beforehand.
Within one runtime, rebinding a namespace to a different module is an error.
Importing a module executes its top-level commands. Imported code runs with
the program's privileges; YubaLANG does not sandbox modules or dependencies,
so only use source code from packages you trust. YubaPKG supports path, Git, and static registry sources, including recursive
graphs and semantic-version ranges. A public registry service and publishing
workflow are not provided.
