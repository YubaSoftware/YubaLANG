"""Optional native accelerators with an authoritative pure-Python fallback.

The extension is a pure performance layer: every C helper either returns an
exact equivalent value or the exported ``FALLBACK`` sentinel so the normal
source-located Python path runs. It is never required for correctness.

``YUBALANG_NATIVE`` selects the mode:

* ``auto`` (default) loads a matching cached or prebuilt extension if one is
  present and otherwise uses the Python implementation without compiling.
* ``on`` (also ``1``, ``true``, ``enabled``) loads the extension, building it
  on demand when missing.
* ``off`` (also ``0``, ``false``, ``disabled``) disables native acceleration.

The build cache can be redirected with ``YUBALANG_NATIVE_CACHE_DIR`` (or
``YUBALANG_CACHE_DIR``); ``YUBALANG_CC`` overrides the compiler command.
"""

from __future__ import annotations

import binascii
import os
import sys

ENV_VAR = "YUBALANG_NATIVE"
CACHE_DIR_ENV = "YUBALANG_NATIVE_CACHE_DIR"
BUILD_ENV = "YUBALANG_NATIVE_BUILD"
COMPILER_ENV = "YUBALANG_CC"

_SOURCE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "_native.c"
)
_NATIVE_VERSION = "1"
_OFF_VALUES = frozenset({"0", "off", "false", "no", "disabled", "never"})
_ON_VALUES = frozenset({"1", "on", "true", "yes", "enabled", "always"})

_backend = None
_initialized = False
_state: dict[str, object] = {
    "mode": "auto",
    "loaded": False,
    "path": None,
    "error": None,
}


def _extension_suffix() -> str:
    from importlib.machinery import EXTENSION_SUFFIXES

    if EXTENSION_SUFFIXES:
        return EXTENSION_SUFFIXES[0]
    import sysconfig

    return str(sysconfig.get_config_var("EXT_SUFFIX") or ".so")


def _mode() -> str:
    value = os.environ.get(ENV_VAR, "").strip().casefold()
    if not value:
        return "auto"
    if value in _OFF_VALUES:
        return "off"
    if value in _ON_VALUES:
        return "on"
    if value in ("auto", "build"):
        return value
    return "auto"


def _cache_root() -> str:
    configured = os.environ.get(CACHE_DIR_ENV)
    if not configured:
        configured = os.environ.get("YUBALANG_CACHE_DIR")
    if configured:
        return os.path.join(configured, "native")
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP")
        if base:
            return os.path.join(base, "YubaLang", "native")
        return os.path.join(
            os.path.expanduser("~"), "AppData", "Local", "YubaLang", "native"
        )
    base = os.environ.get("XDG_CACHE_HOME")
    if base:
        return os.path.join(base, "yubalang", "native")
    return os.path.join(os.path.expanduser("~"), ".cache", "yubalang", "native")


def _source_key() -> str:
    try:
        with open(_SOURCE_PATH, "rb") as source_file:
            source = source_file.read()
    except OSError:
        source = b""
    first = binascii.crc32(source) & 0xFFFFFFFF
    second = binascii.crc32(source, 0x9E3779B9) & 0xFFFFFFFF
    identity = (
        f"{sys.implementation.cache_tag}|{sys.platform}|{_extension_suffix()}"
    ).encode("utf-8")
    identity_crc = binascii.crc32(identity) & 0xFFFFFFFF
    return (
        f"{first:08x}{second:08x}{identity_crc:08x}"
        f"{len(source) & 0xFFFFFFFF:08x}"
    )


def extension_path() -> str:
    """Return the cached path for an extension matching this interpreter."""
    return os.path.join(
        _cache_root(), _source_key(), f"_native{_extension_suffix()}"
    )


def _prebuilt_candidates() -> tuple[str, ...]:
    package_dir = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(package_dir)
    suffix = _extension_suffix()
    return (
        extension_path(),
        os.path.join(package_dir, f"_native{suffix}"),
        os.path.join(root, "build", "native", f"_native{suffix}"),
    )


def _compiler_command() -> list[str] | None:
    import shlex
    import shutil

    override = os.environ.get(COMPILER_ENV) or os.environ.get("CC")
    if override:
        parts = shlex.split(override, posix=os.name != "nt")
        if parts:
            return parts
    candidates = []
    if os.name == "nt":
        candidates.extend(
            [
                shutil.which("clang"),
                r"C:\Program Files\LLVM\bin\clang.exe",
                r"C:\Program Files (x86)\LLVM\bin\clang.exe",
                shutil.which("gcc"),
                shutil.which("cc"),
            ]
        )
    else:
        candidates.extend(
            [shutil.which("clang"), shutil.which("cc"), shutil.which("gcc")]
        )
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return [candidate]
    return None


def _build_extension(*, force: bool = False) -> str:
    import shutil
    import subprocess
    import sysconfig

    target = extension_path()
    if os.path.isfile(target) and not force:
        return target
    if not os.path.isfile(_SOURCE_PATH):
        raise RuntimeError(f"Native extension source is missing: {_SOURCE_PATH}")
    compiler = _compiler_command()
    if compiler is None:
        raise RuntimeError(
            "No C compiler was found. Install clang and make it available on "
            f"PATH or set {COMPILER_ENV} to its path."
        )
    include_directories = []
    for key in ("include", "platinclude"):
        directory = sysconfig.get_path(key)
        if directory and directory not in include_directories:
            include_directories.append(directory)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    suffix = _extension_suffix()
    temporary = os.path.join(
        os.path.dirname(target),
        f".{os.path.basename(target)}.{os.getpid()}.tmp{suffix}",
    )
    command = list(compiler)
    if os.name == "nt":
        command.extend(["-shared", "-O2"])
        for directory in include_directories:
            command.append(f"-I{directory}")
        command.append(_SOURCE_PATH)
        command.extend(["-o", temporary])
        library_directory = sysconfig.get_config_var("LIBDIR")
        if not library_directory:
            installed_base = sysconfig.get_config_var("installed_base")
            if installed_base:
                library_directory = os.path.join(installed_base, "libs")
        if library_directory:
            command.append(f"-L{library_directory}")
        version = sysconfig.get_config_var("VERSION")
        if not version:
            version = "".join(str(part) for part in sys.version_info[:2])
        command.append(f"-lpython{version}")
    else:
        command.append("-shared")
        if sys.platform == "darwin":
            command.extend(["-undefined", "dynamic_lookup"])
        else:
            command.append("-fPIC")
        command.append("-O2")
        for directory in include_directories:
            command.append(f"-I{directory}")
        command.extend([_SOURCE_PATH, "-o", temporary])
    process = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if process.returncode != 0 or not os.path.isfile(temporary):
        try:
            os.unlink(temporary)
        except OSError:
            pass
        detail = (process.stderr or process.stdout or "").strip()
        if len(detail) > 2000:
            detail = detail[-2000:]
        raise RuntimeError(
            "Failed to build the YubaLANG native extension: "
            f"{detail or 'compiler exited with status ' + str(process.returncode)}"
        )
    try:
        os.replace(temporary, target)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        if not os.path.isfile(target):
            raise
    directory = os.path.dirname(target)
    stem = os.path.splitext(os.path.basename(target))[0]
    for name in os.listdir(directory):
        if name == os.path.basename(target):
            continue
        if name.startswith(f".{stem}") or name.startswith(f".{os.path.basename(target)}"):
            try:
                os.unlink(os.path.join(directory, name))
            except OSError:
                pass
    return target


def _load_path(path: str):
    if not os.path.isfile(path):
        return None
    absolute = os.path.abspath(path)
    existing = sys.modules.get("_native")
    module = None
    if existing is not None:
        existing_file = getattr(existing, "__file__", None)
        if existing_file and os.path.abspath(existing_file) == absolute:
            module = existing
        else:
            sys.modules.pop("_native", None)
    if module is None:
        directory = os.path.dirname(absolute)
        sys.path.insert(0, directory)
        try:
            module = __import__("_native")
        except Exception as error:  # A broken optional extension must fall back.
            _state["error"] = f"{type(error).__name__}: {error}"
            sys.modules.pop("_native", None)
            return None
        finally:
            try:
                sys.path.remove(directory)
            except ValueError:
                pass
    if (
        getattr(module, "version", None) != _NATIVE_VERSION
        or not hasattr(module, "FALLBACK")
    ):
        _state["error"] = "native extension version does not match"
        sys.modules.pop("_native", None)
        return None
    return module


def _initialize() -> None:
    global _backend, _initialized
    if _initialized:
        return
    _initialized = True
    mode = _mode()
    _state["mode"] = mode
    if mode == "off":
        _state["error"] = None
        return
    should_build = mode == "build" or (
        os.environ.get(BUILD_ENV, "").strip().casefold()
        not in ("", "0", "off", "false")
    )
    if should_build:
        try:
            _build_extension()
        except Exception as error:
            _state["error"] = str(error)
            _backend = None
            return
    for candidate in _prebuilt_candidates():
        module = _load_path(candidate)
        if module is not None:
            _backend = module
            _state["loaded"] = True
            _state["path"] = candidate
            _state["error"] = None
            return
    if mode == "on":
        try:
            built = _build_extension()
        except Exception as error:
            _state["error"] = str(error)
            _backend = None
            return
        module = _load_path(built)
        if module is not None:
            _backend = module
            _state["loaded"] = True
            _state["path"] = built
            _state["error"] = None


def get_backend():
    """Return the active extension module, or ``None`` for pure Python."""
    if not _initialized:
        _initialize()
    return _backend


def status() -> dict[str, object]:
    """Return a snapshot describing the selected native backend."""
    if not _initialized:
        _initialize()
    snapshot = dict(_state)
    snapshot["enabled"] = _backend is not None
    snapshot["mode"] = _mode()
    snapshot["cache_path"] = extension_path()
    return snapshot


def reset_backend() -> object:
    """Re-read environment settings and refresh already-imported hot modules.

    This is intended for tests and embedding hosts that switch acceleration on
    or off in one process. Normal programs choose the mode at import time.
    """
    global _backend, _initialized
    _initialized = False
    _backend = None
    _state["loaded"] = False
    _state["path"] = None
    _state["error"] = None
    backend = get_backend()
    fallback = backend.FALLBACK if backend is not None else None
    for module_name in (
        "lang.syntax",
        "lang.expressions",
        "lang.runtime",
        "lang.collection_commands",
        "lang.interpreter",
    ):
        module = sys.modules.get(module_name)
        if module is None or not hasattr(module, "_NATIVE"):
            continue
        module._NATIVE = backend
        module._NATIVE_READY = True
        if hasattr(module, "_NATIVE_FALLBACK"):
            module._NATIVE_FALLBACK = fallback
    expressions = sys.modules.get("lang.expressions")
    if expressions is not None and hasattr(
        expressions, "_compile_native_expression"
    ):
        expressions._compile_native_expression.cache_clear()
    return backend


def build(force: bool = False) -> str:
    """Build the optional extension into the per-user cache and return its path."""
    return _build_extension(force=force)
