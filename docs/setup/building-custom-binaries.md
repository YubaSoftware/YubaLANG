# Building custom YubaLANG binaries

This guide describes how to build a standalone YubaLANG executable from the
source checkout on a platform or CPU architecture that does not have an
official YubaLANG release yet.

## Official builds and community builds

The official release matrix is defined by
[`.github/workflows/build-release.yml`](../../.github/workflows/build-release.yml):

| Target | Official status | Release runner |
|---|---|---|
| Windows x86-64 (`AMD64`/`x64`) | Official | `windows-2022` |
| Linux x86-64 (`x86_64`) | Official | `ubuntu-22.04` |
| macOS Intel (`x86_64`) | Official | `macos-15-intel` |
| macOS Apple Silicon (`arm64`) | Official | `macos-15` |

Official Linux binaries target Ubuntu 22.04 or later (glibc 2.35 or newer).
Official macOS binaries target macOS 13 or newer. Windows and macOS releases
are unsigned.

The repository does **not** currently publish official binaries for Linux
ARM64, Linux ARM32/ARMv7, Windows ARM64, FreeBSD, RISC-V, or other targets.
A binary built for one of those systems is a community/custom build only until
it is added to the tested CI and release workflow. Do not report a custom
binary as an official YubaLANG release.

The CI workflow runs the test suite on Windows, Linux, and macOS with Python
3.10 through 3.14, and runs an Ubuntu standalone-package smoke test with Python
3.12. A separate emulation workflow runs source tests and standalone builds
inside Linux containers for the Tier 1 and Tier 2 architecture targets listed
below. Successful container builds are compatibility evidence only; they do not
publish official release assets or add architectures to the release matrix.
Release assets are added only after a native target runner or VM and its binary
architecture have been verified.

## Prerequisites

### Python

YubaLANG source requires Python 3.10 or newer. The supported test range is
Python 3.10 through 3.14; official standalone releases are built with Python
3.12.

For a custom build, use the Python 3.12 release for the exact target
architecture:

- Linux: a native CPython 3.12 for the target, including development headers.
- macOS: a native CPython 3.12 for the target; verify whether `python3` is
  arm64 or x86-64 before building.
- Windows: a native CPython 3.12 for the target architecture.

Do not mix an x86-64 Python installation with an arm64 build or vice versa.
PyInstaller packages the interpreter and native libraries that belong to the
Python installation it is run with.

Git is required for cloning and for YubaLANG projects that use Git
dependencies. It is not required to run an already-built standalone binary.

### PyInstaller and Python dependencies

The repository pins its build dependencies in
[`requirements-build.txt`](../../requirements-build.txt):

- PyInstaller 6.16.0
- pyinstaller-hooks-contrib 2025.9
- altgraph 0.17.4
- packaging 25.0
- setuptools 80.9.0
- Windows-only support packages: pefile 2023.2.7 and pywin32-ctypes 2.2.3

The build does not currently require a separate YubaLANG runtime dependency
manifest. Install the pinned build file inside an isolated virtual environment.

### Compilers and system packages

PyInstaller normally supplies the bootloader it supports for the target, but
the native build environment still needs the platform toolchain. Python
development headers and package-manager libraries for pip may also be needed.

**Linux**

Install packages in the native target environment. On Debian or Ubuntu:

```sh
sudo apt-get update
sudo apt-get install -y build-essential python3 python3-dev python3-venv git curl
```

For a specific Python 3.12 installation, distro packages or an approved
independent CPython package may be required. The package names differ by
distribution and may not exist on ARM32 distributions. On glibc-based Linux,
test compatibility against the oldest supported deployment target: binaries
may depend on symbols newer than the target system.

**Windows**

Install:

- Python 3.12 for the target architecture
- Git for Windows
- Microsoft Visual C++ Build Tools, including the C++ build tools and the
  native Windows SDK
- For Windows ARM64 builds, select the ARM64 C++ tools and libraries in the
  Visual Studio Installer

Run Python and PyInstaller commands from a regular PowerShell prompt or a
Developer PowerShell configured for the target architecture.

**macOS**

Install Xcode Command Line Tools:

```sh
xcode-select --install
```

Install native Python 3.12, then verify its architecture before installing
dependencies:

```sh
python3 --version
python3 -c "import platform; print(platform.machine())"
```

On Apple Silicon, `python3` should report `arm64`. On Intel, it should report
`x86_64`. Do not rely on a Homebrew prefix to guarantee the selected Python
architecture; verify it explicitly.

## Architecture compatibility

| Architecture | Name in tools | Official YubaLANG build | Custom-build notes |
|---|---|---|---|
| 64-bit x86 | `x86_64`, `AMD64` | Windows, Linux, macOS Intel | Native CPython/PyInstaller build |
| 64-bit ARM | `arm64`, `aarch64` | macOS Apple Silicon | Windows ARM64 and Linux ARM64 require native ARM hardware or a native ARM VM and are not currently official |
| 32-bit ARMv7 | `armv7l`, `ARM`, `armhf` | None | Tier 1 emulated Linux CI target; build support requires successful native CPython/PyInstaller execution |
| 32-bit ARMv6 | `armv6l`, `armhf` | None | Tier 1 target; no compatible Python 3.12 container manifest is currently available |
| 32-bit x86 | `x86`, `i686`, `i386` | None | Tier 2 target; no 32-bit userspace container is currently runnable in CI |
| RISC-V 64-bit | `riscv64` | None | Tier 1 emulated Linux CI target |
| RISC-V 32-bit | `riscv32` | None | Tier 2 target; no runnable container/CPython toolchain exists in CI |
| PowerPC 64-bit little-endian | `ppc64le` | None | Tier 1 emulated Linux CI target |
| PowerPC 64-bit | `ppc64` | None | Tier 2 target; no compatible Docker image manifest exists in CI |
| IBM Z | `s390x` | None | Tier 1 emulated Linux CI target |
| LoongArch 64-bit | `loongarch64` | None | Tier 2 target; no compatible Python 3.12 container manifest exists in CI |
| MIPS and experimental architectures | varies | None | Not included in Tier 1 or Tier 2 CI; support requires separate toolchain validation |

Architecture names from operating systems and CPUs are not always identical.
For example, Windows calls the 64-bit x86 architecture `AMD64`, Linux calls
the same CPU family `x86_64`, macOS reports Intel as `x86_64`, and 64-bit ARM
is commonly reported as `aarch64` or `arm64`.

Native binaries cannot be assumed to run under emulation or as a foreign CPU
architecture. Test the actual executable on the target OS and architecture.

## Build from source

Run these commands from the native target system. Replace the clone URL only
with the intended source repository or fork.

### Linux and macOS

```sh
git clone https://github.com/yubasoftware/yubalang.git
cd yubalang

python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt

python -m unittest discover -s tests
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

The executable is written to `dist/YubaLANG`.

### Windows PowerShell

```powershell
git clone https://github.com/yubasoftware/yubalang.git
Set-Location yubalang

py -3.12 -m venv .venv
& .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt

python -m unittest discover -s tests
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

If script execution is blocked, do not change machine policy just for this
task. Activate by using the virtual environment's executable directly:

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

The executable is written to `dist\YubaLANG.exe`.

These commands match the standalone executable command used by the repository's
release workflow. The workflow uses `PYTHONHASHSEED=0` for deterministic
rebuild checks; it does not require that variable for a normal custom build.

## Platform-specific build instructions

### Linux ARM64/aarch64

This is a community/custom target. It is not in the official release matrix.
Build on a native ARM64 Linux host or an ARM64 Linux virtual machine, with
native ARM64 CPython and the ARM64 compilers.

```sh
uname -m
python3 --version
sudo apt-get update
sudo apt-get install -y build-essential python3 python3-dev python3-venv git

git clone https://github.com/yubasoftware/yubalang.git
cd yubalang
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

Check `uname -m`; for a 64-bit ARM host it should normally report `aarch64`
or `arm64`. Run `python -c "import platform; print(platform.machine())"` and
verify that it reports ARM64, not an emulated or 32-bit interpreter.

Compatibility depends on the Linux distribution and glibc. Publishing or
supporting an ARM64 binary requires testing on the intended oldest target OS,
not only on the build machine.

### Linux ARM32/ARMv7

This target is not implemented or tested by the repository. A custom build may
only be attempted on native ARMv7 hardware or an ARMv7 virtual machine with a
compatible 32-bit Linux userspace, 32-bit CPython, and 32-bit native
PyInstaller support.

Check for the host's architecture and Python word size:

```sh
uname -m
python3 -c "import platform, struct; print(platform.machine()); print(struct.calcsize('P') * 8)"
```

Both the architecture and Python word size must be 32-bit-compatible. The
repository has no known-good ARM32 package list or binary target. Do not add
ARM32 to official release or compatibility claims until native builds and the
full test suite pass repeatedly.

### Windows ARM64

This is a community/custom target. It is not in the official release matrix.
Build on Windows ARM64 with:

- a native ARM64 CPython 3.12 installation
- ARM64 Visual C++ build tools and Windows SDK components
- native ARM64 PyInstaller

From a native ARM64 Developer or ARM64 PowerShell environment:

```powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt

git clone https://github.com/yubasoftware/yubalang.git
Set-Location yubalang

python -m unittest discover -s tests
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

Verify that `py -0p` and `python -c "import platform; print(platform.machine())"`
resolve native ARM64. The resulting executable is `dist\YubaLANG.exe`.

Do not call an x64 executable built under emulation a Windows ARM64 build.

### macOS Apple Silicon

On a native Apple Silicon mac:

```sh
uname -m
python3 -c "import platform; print(platform.machine())"

git clone https://github.com/yubasoftware/yubalang.git
cd yubalang
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
export MACOSX_DEPLOYMENT_TARGET=13.0

python -m unittest discover -s tests
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

This is an official release target. The release workflow sets
`MACOSX_DEPLOYMENT_TARGET=13.0`, and the macOS arm64 asset is built on
`macos-15`.

### macOS Intel

On a native Intel mac:

```sh
uname -m
python3 -c "import platform; print(platform.machine())"

git clone https://github.com/yubasoftware/yubalang.git
cd yubalang
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
export MACOSX_DEPLOYMENT_TARGET=13.0

python -m unittest discover -s tests
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

This is an official release target. Building under Rosetta is not a native
Intel build even if the executable's Mach-O architecture is reported as
`x86_64`; use it only to reproduce a specific emulated build scenario.

### Other potentially compatible platforms

PyInstaller, CPython, and YubaLANG source may be individually available on
additional systems, but availability does not establish YubaLANG support. For
example, FreeBSD and RISC-V may be technically compatible if native CPython,
a supported PyInstaller release, compiler toolchains, and OS APIs are
available. The repository has no workflow, package list, deployment target,
or smoke test for those platforms.

Treat a new target as experimental until all of the following are proven on
the target system:

1. The full Python test suite passes.
2. The standalone executable builds with a native CPython/PyInstaller pair.
3. CLI, interpreter, project, test, formatter, and LSP smoke tests pass.
4. Binary architecture and deployment dependencies are verified.
5. Repeated builds are reproducible on that runner or build environment.
6. Maintainers add and run a CI/release matrix entry.

Do not describe another POSIX platform as supported only because source mode
works.

## PyInstaller configuration

The repository's normal build is intentionally simple:

```text
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

The entry point is [`YubaLANG.py`](../../YubaLANG.py). It imports modules from
[`lang/`](../../lang/) and dispatches to the CLI, interpreter, LSP, formatter,
test runner, debugger, package commands, and project runner.

### One-file builds

`--onefile` creates a single executable in `dist/`. At runtime PyInstaller
unpacks it to a temporary directory and executes the bundled interpreter.
Startup is generally slower and antivirus or signature tools may treat a
custom binary differently, but the executable does not depend on the repository
source tree.

For a lower-startup directory build, use:

```sh
python -m PyInstaller --noconfirm --clean --name YubaLANG YubaLANG.py
```

Directory builds are not official YubaLANG release artifacts. Windows custom
builders can use `dist\YubaLANG\YubaLANG.exe`; Unix-style systems use
`dist/YubaLANG/YubaLANG`.

### Hidden imports

The normal entry point uses normal Python imports, so PyInstaller normally
finds the modules under `lang/`. If analysis warns that an optional or dynamic
Python module is missing, add it to the build command rather than adding the
whole standard library blindly:

```sh
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG \
  --hidden-import lang.packages YubaLANG.py
```

For repeated debugging of package discovery, collecting the whole `lang`
submodule package can be useful:

```sh
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG \
  --collect-submodules lang YubaLANG.py
```

Do not use `--collect-submodules` as a substitute for first diagnosing an
import warning. If the build passes, compare runtime behavior against the
baseline command and keep the smallest configuration that works.

### Bundled resources

The source does not define a PyInstaller spec file or currently bundle
repository `.yl` files, test fixtures, documentation, or configuration files.
The standalone executable is designed to read YubaLANG source and project files
from the user's filesystem.

Do not add `examples/`, `tests/`, or `.yl` files to the binary unless a
specific YubaLANG feature genuinely requires them at runtime. A custom bundle
that includes test or example data should use explicit PyInstaller `datas`
entries and test every resource path.

### Spec files

To generate a spec file from the repository entry point:

```sh
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
```

This creates `YubaLANG.spec`. Rebuild from that file with:

```sh
python -m PyInstaller --noconfirm --clean YubaLANG.spec
```

A minimal spec can add hidden imports or data in the `Analysis` call:

```python
a = Analysis(
    ["YubaLANG.py"],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=["lang.packages"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
```

Spec file entries use source/destination pairs for data. For example:

```python
datas=[("path/to/custom.yl", "custom_data")]
```

At runtime, data added this way is under the PyInstaller extraction directory,
and not necessarily under the executable's original directory. Check
`sys._MEIPASS` only inside code that is intentionally PyInstaller-aware.

Keep spec files in source control only if every platform entry is documented
and tested. The repository workflow deliberately uses command-line options
instead of a checked-in spec file.

### Troubleshooting imports

Build in `--onedir` mode first to see collection and missing-module errors
quickly. Then test `dist/YubaLANG/YubaLANG` or
`dist\YubaLANG\YubaLANG.exe`.

Use verbose warnings when needed:

```sh
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG \
  --log-level DEBUG YubaLANG.py
```

Search `build/YubaLANG/warn-YubaLANG.txt` for missing modules and import
errors. Resolve the actual package/module name with `--hidden-import`, rather
than copying a speculative long import list.

## Testing and validation

### Run source tests first

Linux/macOS:

```sh
python -m unittest discover -s tests
```

Windows:

```powershell
python -m unittest discover -s tests
```

The tests should pass on the native platform and Python version before a
standalone build is attempted.

### Verify the binary architecture

Confirm the interpreter and executable are the same target.

Linux:

```sh
uname -m
python -c "import platform; print(platform.machine())"
file dist/YubaLANG
readelf -h dist/YubaLANG | grep -E "Class:|Machine:"
```

Arm64 Linux should show an ARM/AArch64 machine header. x86-64 Linux should show
an Advanced Micro Devices X86-64 or equivalent machine value.

macOS:

```sh
uname -m
python3 -c "import platform; print(platform.machine())"
file dist/YubaLANG
lipo -archs dist/YubaLANG
```

Official Apple Silicon builds report `arm64`. Official Intel builds report
`x86_64`. A universal/fat binary is not required unless explicitly built and
tested.

Windows PowerShell:

```powershell
python -c "import platform; print(platform.machine())"
where.exe .\dist\YubaLANG.exe
Get-Item .\dist\YubaLANG.exe
```

From Visual Studio Developer Tools, `dumpbin /headers dist\YubaLANG.exe` shows
the PE machine type. Look for `Machine (x64)` or `Machine (ARM64)`, according
to the target.

Verify the architecture with the target operating system, not by filename or
with an executable compiled for the build host.

### Smoke-test executable commands

Linux/macOS:

```sh
./dist/YubaLANG version --json
./dist/YubaLANG test tests/cases
./dist/YubaLANG fmt --check examples
./dist/YubaLANG check examples/getting-started.yl
python tools/smoke_release.py dist/YubaLANG
python tools/smoke_lsp.py dist/YubaLANG
```

Windows PowerShell:

```powershell
.\dist\YubaLANG.exe version --json
.\dist\YubaLANG.exe test tests\cases
.\dist\YubaLANG.exe fmt --check examples
.\dist\YubaLANG.exe check examples\getting-started.yl
python tools/smoke_release.py dist/YubaLANG.exe
python tools/smoke_lsp.py dist/YubaLANG.exe
```

The release workflow runs `test`, `fmt --check`, `smoke_release.py`, and
`smoke_lsp.py` for every official target. `smoke_release.py` creates a temporary
YubaLANG project, performs package initialization/install/check operations,
imports a local module, runs the project, runs tests and coverage, and checks
formatting. `smoke_lsp.py` validates a JSON-RPC LSP initialize response.

Test YubaLANG source from outside the repository checkout as well:

```sh
cd "$(mktemp -d)"
printf 'text output "hello from standalone"\n' > hello.yl
path/to/repository/dist/YubaLANG hello.yl
```

On Windows:

```powershell
Set-Location $env:TEMP
"text output `"hello from standalone`"" | Set-Content hello.yl -Encoding utf8
C:\path\to\repository\dist\YubaLANG.exe hello.yl
```

### Test C ABI separately

C ABI support is platform- and toolchain-dependent. The repository's
`examples/ffi_add.yl` example requires compiling an external library:

```sh
clang -shared -fPIC -o examples/libnative_add.so examples/ffi_add.c
./dist/YubaLANG examples/ffi_add.yl
```

On macOS:

```sh
clang -dynamiclib -o examples/libnative_add.dylib examples/ffi_add.c
./dist/YubaLANG examples/ffi_add.yl
```

On Windows with clang:

```powershell
& "C:\Program Files\LLVM\bin\clang.exe" -shared examples\ffi_add.c -o examples\libnative_add.dll
.\dist\YubaLANG.exe examples\ffi_add.yl
```

Set the library filename in `examples/ffi_add.yl` to match the built library.
The example prints `42` three times. C ABI library names and toolchain commands
depend on the compiler and runtime used; review the
[C ABI guide](../features/c-abi.md) and test only with native libraries
matching the binary architecture.

The optional YubaLANG native acceleration extension is separate from FFI
libraries. A pure-Python or bundled install works without it; to build it
against the running Python interpreter, use the clang command via
`py -3 tools/build_native.py` (or set `YUBALANG_NATIVE=on` to build on demand)
and set `YUBALANG_NATIVE=off` to disable loading. See the
[performance guide](../tools/performance.md#native-acceleration) for compiler
discovery, cache paths, and the list of accelerated operations.

## Cross-compilation limitations

PyInstaller does not turn a Python package or CPython interpreter into a
cross-compiler. Its build bootloader and bundled native libraries must match
the operating system and CPU architecture:

- Do not use an x86-64 Linux machine to produce a Linux ARM64 binary merely
  by setting environment variables or passing a machine name.
- Do not use a Linux or macOS system to generate a Windows executable.
- Do not use an Intel mac or Rosetta to claim a native Apple Silicon build.
- Do not use an ARM64 Windows host to claim cross-platform support for all
  Linux distributions.

Native hardware or a virtual machine running the target OS and target CPU
architecture is required for a normal PyInstaller build. A VM is still not
cross-compilation if it runs native target binaries inside an ARM64 or x86-64
guest of that architecture.

Some operating systems support emulation, compatibility layers, or Rosetta,
but an executable produced or tested under emulation must be labeled clearly.
It is not evidence of native support. Cross-compilers and container
toolchains can sometimes build bootloaders or native libraries, but those
paths are platform-specific and not covered or validated by this repository.

For macOS, the official workflow uses native macOS runners. For Linux, use a
native target-architecture runner or VM and verify the glibc baseline. For
Windows, use a native matching architecture and ARM64-capable build tools.

## Common build errors

### `No module named PyInstaller`

The virtual environment is missing the build dependencies or the wrong Python
is active.

```sh
python -m pip install -r requirements-build.txt
python -m PyInstaller --version
```

On Windows, use `.venv\Scripts\python.exe` explicitly if activation is
uncertain.

### `ModuleNotFoundError` or a missing `lang.*` module in the executable

Run from the repository root, do not delete the `lang/` directory, and do not
set a PyInstaller `pathex` that excludes the checkout.

Try a hidden import only for the reported module:

```sh
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG \
  --hidden-import lang.MISSING_MODULE YubaLANG.py
```

Inspect `build/YubaLANG/warn-YubaLANG.txt` and rerun the smoke tests.

### PyInstaller reports missing Linux system libraries

Install the target's compiler and Python development packages:

```sh
sudo apt-get install -y build-essential python3-dev python3-venv
```

Run the binary on a matching target OS. Linux binaries can fail on older glibc
versions when built on a newer distribution.

### Antivirus, Gatekeeper, or SmartScreen blocks the executable

Official releases are unsigned. A custom build is also unsigned unless the
builder adds signing after the build. Verify the source and SHA-256 digest,
then use the operating system's explicit trust flow. Do not disable security
checks globally.

For macOS custom binaries, Gatekeeper may require an explicit trust action
for a downloaded or transferred executable.

### macOS reports `cannot be opened because it is from an unidentified developer`

This can happen because the binary is unsigned or because ad-hoc metadata does
not match the downloaded artifact. For a local build, confirm the executable
and run it from the terminal. Do not use ad-hoc signing as a substitute for
testing on macOS 13 or newer:

```sh
codesign -dv --verbose=4 dist/YubaLANG
./dist/YubaLANG --version
```

### macOS Intel/arm64 mismatch

Verify all layers:

```sh
uname -m
python3 -c "import platform, struct; print(platform.machine()); print(struct.calcsize('P') * 8)"
lipo -archs dist/YubaLANG
```

If the virtual environment was created with Rosetta or a wrong Homebrew Python,
recreate it using the native target Python.

### Windows ARM64 or x64 mismatch

Open ARM64 or x64 Visual Studio build tools appropriate to the target. Verify:

```powershell
python -c "import platform; print(platform.machine())"
```

Use `dumpbin /headers dist\YubaLANG.exe` to verify the executable's PE machine
value.

### Permission denied on Linux or macOS

Set the executable bit on Unix builds:

```sh
chmod +x dist/YubaLANG
```

PyInstaller normally sets this automatically, but packaging or transfer tools
can remove it.

### Import or package commands fail only in `--onefile`

Test `--onedir` first. Search the build warnings and test resource/package
paths outside the repository. YubaLANG project files are user files and are
not implicitly bundled. Do not assume `examples/` or `tests/cases` will exist
next to the executable on another machine.

### Two builds differ unexpectedly

The official workflow sets `PYTHONHASHSEED=0`, normalizes archive metadata,
and compares repeated builds on the same runner. For a custom reproducibility
check:

```sh
export PYTHONHASHSEED=0
export SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)"
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
sha256sum dist/YubaLANG

python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
sha256sum dist/YubaLANG
```

On Windows:

```powershell
$env:PYTHONHASHSEED = "0"
$env:SOURCE_DATE_EPOCH = (git log -1 --format=%ct)
python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
Get-FileHash .\dist\YubaLANG.exe -Algorithm SHA256

python -m PyInstaller --noconfirm --clean --onefile --name YubaLANG YubaLANG.py
Get-FileHash .\dist\YubaLANG.exe -Algorithm SHA256
```

Identical repeated hashes establish limited reproducibility on that system;
they do not prove cross-runner provenance or signing authenticity.

## Packaging custom builds

Custom archives should contain only the executable and, if desired, human-
readable build metadata. The repository tool can package a custom binary with
normalized metadata:

Linux/macOS:

```sh
export SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)"
mkdir -p release
python tools/package_release.py \
  --binary dist/YubaLANG \
  --output release/YubaLANG-custom-linux-ARCH.tar.gz \
  --format tar.gz \
  --source-date-epoch "$SOURCE_DATE_EPOCH"
sha256sum release/YubaLANG-custom-linux-ARCH.tar.gz
```

Windows:

```powershell
$sourceDateEpoch = (git log -1 --format=%ct)
New-Item -ItemType Directory -Force release | Out-Null
python tools/package_release.py `
  --binary dist/YubaLANG.exe `
  --output "release/YubaLANG-custom-windows-ARM64.zip" `
  --format zip `
  --source-date-epoch $sourceDateEpoch
Get-FileHash .\release\YubaLANG-custom-windows-ARM64.zip -Algorithm SHA256
```

Use an accurate OS/architecture in the asset name; do not name a custom build
as `x64`, `arm64`, or `linux` unless that value was measured.

## Contributing a newly tested build

Do not submit only a binary as proof of support. Open a contribution that
allows maintainers to reproduce and test the target.

Include:

- OS name and version
- exact CPU architecture and output of `uname -m` or `platform.machine()`
- native CPython version and architecture
- PyInstaller and pip build dependency versions
- compiler/toolchain version
- glibc or macOS deployment target, when relevant
- full build commands
- binary architecture verification output
- source-test and standalone-smoke-test results
- LSP smoke-test result
- known limitations and minimum target OS
- SHA-256 of the custom artifact
- whether repeated builds matched

Recommended checks in the pull request:

1. Run `python -m unittest discover -s tests`.
2. Build with the pinned `requirements-build.txt`.
3. Run the commands in this guide for `test`, `fmt --check`, `smoke_release`,
   and `smoke_lsp`.
4. Verify the executable with `file`, `readelf`, `lipo`, `dumpbin`, or the
   equivalent target-tool output.
5. Add a native runner or VM matrix entry to
   [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml).
6. Only after CI is stable, add the target to
   [`.github/workflows/build-release.yml`](../../.github/workflows/build-release.yml)
   and update [installation documentation](install.md).
7. Add the asset name and architecture to the release publish matrix and
   checksum process.

Maintainers should not promote a custom build to official status from a one-
time local build or an unreviewed artifact. Official status requires repeatable
CI, versioned release packaging, and documented target requirements.
