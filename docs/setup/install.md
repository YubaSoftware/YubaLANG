# Installing YubaLANG

YubaLANG releases include standalone executables for Windows x64, Linux x64,
macOS Intel, and macOS Apple Silicon. They bundle the Python runtime; users do
not need to install Python. Linux builds target Ubuntu 22.04 (glibc 2.35) or
newer. macOS builds target macOS 13 or newer.

## Install or update

On macOS or Linux, run:

```sh
curl -fsSL https://raw.githubusercontent.com/yubalang/yubalang/main/installers/unix/install.sh | sh
```

On Windows, run in PowerShell:

```powershell
irm https://raw.githubusercontent.com/yubalang/yubalang/main/installers/windows/install.ps1 | iex
```

The installers download the latest GitHub release, verify the SHA-256 checksum,
and install or replace the executable. To install a specific tag, download the
corresponding installer script and pass `--version v1.5.0` on macOS/Linux or
`-Version v1.5.0` on Windows. Re-running the installer updates an existing
installation.

The Unix installer installs to `~/.local/bin` by default. If that directory is
not already on `PATH`, add it to your shell's PATH. Set `YUBALANG_INSTALL_DIR`
to use a different directory. The Windows installer installs to
`%LOCALAPPDATA%\Programs\YubaLANG` and adds that directory to the current user's
PATH; open a new terminal after installation.

To uninstall, run the Unix script with `--uninstall`, or run the Windows script
with `-Uninstall`. The Windows installer removes its PATH entry as well.

## First run

```text
YubaLANG.exe check path\to\program.yl
YubaLANG.exe path\to\program.yl
YubaLANG repl
YubaLANG fmt --check .
YubaLANG package init
```

On macOS and Linux, the executable is named `YubaLANG` (without `.exe`).
For a guided first program, see the [getting-started guide](../guides/getting-started.md).
The standalone executable bundles Python. Running from a source checkout
requires Python 3.10 or newer; Git is required only for Git dependencies.
Building a native C library for the FFI examples also requires a platform C
compiler.
The test command discovers `*.yl` files in `tests/cases` by default. Output
tests pair a program with a sibling `<name>.expected.txt` file containing its
exact expected standard output; `.yl` files with in-language `test`/`expect`
blocks run as in-language suites. Setup/teardown hooks (`_setup.yl`/
`_teardown.yl` and `<stem>.setup.yl`/`<stem>.teardown.yl`), filtering, parallel
execution, timeouts, JSON/TAP/JUnit reporting, and coverage are supported. See
the [test runner and coverage guide](../tools/test-runner.md) for details.

With `--coverage`, the runner collects per-file executable-line, branch, and
function hit data from the interpreter's side channel and adds a text
percentage summary and per-file uncovered lines, or a `coverage` object in
JSON output. `--coverage-html DIR` writes a deterministic static HTML report.
Coverage is off by default; the default output comparison and JSON report are
unchanged. Blank lines, comments, and block terminators are not counted as
executable.

`YubaLANG run [project-directory]` executes the manifest entry point and
validates installed dependencies against the lockfile. `YubaLANG repl` starts
an interactive session; enter `exit` or `quit` to leave, `:help` for commands,
or `:reset`/`reset` to clear variables and functions. Multiline blocks
(including async functions) are entered through their matching closing
commands; `YubaLANG repl --debug` attaches the debugger. See the
[REPL guide](../tools/repl.md) and [debugger guide](../tools/debugger.md).
`YubaLANG debug --dap` serves the Debug Adapter Protocol; `YubaLANG profile`
reports timings, and `--engine=bytecode` selects the experimental bytecode
engine.

Projects can be initialized and dependencies managed with `YubaLANG package`.
See the [project and package guide](../projects/package-manager.md) for manifests,
lockfiles, imports, and path/Git dependencies.

## Unsigned releases

Release executables are not code-signed or notarized, avoiding the need for
signing certificates. Windows SmartScreen or macOS Gatekeeper may warn when
running a downloaded executable. If you choose to run a release you trust,
Windows may offer a "More info" then "Run anyway" option; macOS may allow
"Open" from the Finder Control-click menu. The release SHA-256 file detects
accidental corruption but is not a digital signature. Review the release and
its checksum before proceeding; do not disable operating-system security
checks globally.

## Build pipeline

Tier 1 and Tier 2 Linux CPU targets (`armv7l`, `armv6l`, `riscv64`,
`ppc64le`, `s390x`, `loongarch64`, `i686`, `riscv32`, and `ppc64`) are covered
by emulated architecture CI. This validates source tests and, where a supported
CPython/PyInstaller toolchain exists, standalone executables. It does not publish
official release archives for those targets.
Docker and CPython compatibility are checked per architecture; entries without
an executable container or supported userspace toolchain are reported as
unavailable rather than being claimed as supported.

Push a version tag such as `v1.5.0` to build and publish the four platform
archives. The release workflow selects Python 3.12 and pins the PyInstaller
build dependencies, fixes the source timestamp and Python hash seed, verifies
that two builds of each executable on the same runner are byte-identical, and
normalizes archive metadata. It attaches SHA-256 checksums and the matching
versioned release-notes file to the GitHub release. The reproducibility check
covers repeated builds on the same runner image; it does not claim that builds
from different operating systems produce identical bytes.

SHA-256 checksums detect accidental corruption and can compare a downloaded
artifact with the published checksum. They do not authenticate the publisher
or prove that the source and build process were trustworthy. Because releases
are unsigned, an attacker able to replace both an artifact and its checksum
can make them agree; checksums are not a digital signature or provenance
attestation.

Pull requests and branch pushes also run the test suite on Windows, Linux,
and macOS with Python 3.10 through 3.14. CI checks formatting for runnable
examples and test fixtures, and builds and smoke-tests a standalone executable
on Ubuntu. The packaged-executable smoke test initializes a project, restores
and checks its lockfile, imports a local module, runs the project and test
fixtures, collects test coverage, and verifies formatting and LSP startup.
