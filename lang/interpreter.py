"""Source loading and control-flow execution for YubaLANG."""

import ast
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from .commands import evaluate_condition, execute_command
from .conversion import parse_value
from .diagnostics import format_diagnostic
from .expressions import evaluate_expression
from .packages import (
    PackageError,
    enforce_project_features,
    find_project_root,
    read_manifest,
    resolve_dependency,
    resolve_entry,
)
from .patterns import (
    match_case_pattern,
    parse_match_pattern,
    parse_pattern,
    unpack_pattern,
)
from .error_values import error_value_for, kind_matches
from .runtime import (
    GeneratorValue,
    LanguageException,
    RecordValue,
    Runtime,
    TYPES,
    UserFunction,
    AsyncTask,
    CancellationToken,
)
from .native import get_backend as _get_native_backend
from .standard_library import is_standard_module, standard_module_functions
from .string_builtins import resolve
from .syntax import tokenize_line
from .type_system import FunctionReference, format_type, parse_type


_NATIVE = _get_native_backend()
_NATIVE_FALLBACK = _NATIVE.FALLBACK if _NATIVE is not None else None

_ENGINES = ("auto", "interpreter", "bytecode")


def _validate_engine(engine: str) -> str:
    if engine not in _ENGINES:
        raise ValueError(
            f"Unknown engine '{engine}'. Expected auto, interpreter, or bytecode."
        )
    return engine


def _should_use_bytecode(lines: list[str]) -> bool:
    """Cheap auto heuristic kept import-light for short scripts.

    This mirrors ``lang.bytecode.should_use_bytecode``; keeping it here avoids
    importing the bytecode module (and its JSON/hash helpers) when an
    ``auto`` program has no loop to amortize compilation.
    """
    executable = [
        line.strip()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    ]
    if len(executable) < 2:
        return False
    return any(
        line.startswith(("loop for ", "loop while "))
        for line in executable
    )


class ReturnException(Exception):
    def __init__(self, value: Any = None, has_value: bool = False) -> None:
        super().__init__()
        self.value = value
        self.has_value = has_value


class BreakException(Exception):
    pass


class ContinueException(Exception):
    pass


class RuntimeErrorSignal(Exception):
    def __init__(
        self,
        error: Exception,
        source_name: str,
        line_number: int,
        source_line: str,
    ) -> None:
        super().__init__(str(error))
        self.error = error
        self.source_name = source_name
        self.line_number = line_number
        self.source_line = source_line


@lru_cache(maxsize=4096)
def _split_cached(line: str) -> tuple[str, ...]:
    return tokenize_line(line)


def _split(line: str) -> list[str]:
    return list(_split_cached(line))


def _profile_command_name(raw_line: str) -> str:
    """Return a short, stable command label for profiling reports."""
    words = raw_line.split(maxsplit=2)
    if not words:
        return ""
    first = words[0]
    if first in ("async", "func", "loop", "record", "task") and len(words) > 1:
        return f"{first} {words[1]}"
    return first


def _execute_parts(parts: list[str], runtime: Runtime, source_name: str) -> None:
    if not parts:
        return
    source = " ".join(parts)
    if re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\(.*\)", source, re.S):
        evaluate_expression(source, runtime)
        return
    execute_command(
        parts,
        runtime,
        lambda name, args: _invoke_function(name, args, runtime),
        source_name,
    )


def _type_of(value: Any) -> str:
    return Runtime.type_name(value)


def _check_async_cancellation(runtime: Runtime) -> None:
    if runtime.async_cancellation_stack:
        runtime.async_cancellation_stack[-1].check()
    if runtime.deadline_at is not None:
        runtime.check_timeout()


def _bind_loop_pattern(runtime: Runtime, node: ast.expr, value: Any) -> None:
    for name, item in unpack_pattern(node, value):
        runtime.define_var(name, _type_of(item), item)


def interpret(
    line: str,
    runtime: Runtime | None = None,
    source_name: str = "<memory>",
    engine: str | None = None,
) -> None:
    runtime = runtime or Runtime()
    if engine is not None:
        runtime.engine = _validate_engine(engine)
    execute_lines([line], runtime, source_name)


def _invoke_async_function(
    name: str,
    arguments: list[Any],
    runtime: Runtime,
    keyword_arguments: dict[str, Any] | None = None,
) -> Any:
    """Run an eager async function and return its completed task."""
    source_name, line_number = runtime.current_location
    runtime.async_context_depth += 1
    cancellation = CancellationToken()
    runtime.async_cancellation_stack.append(cancellation)
    task: AsyncTask | None = None
    try:
        value = _invoke_function_impl(
            name, arguments, runtime, keyword_arguments
        )
    except BaseException as error:
        task = AsyncTask(
            error=error,
            cancellation=cancellation,
            state="failed",
        )
    finally:
        runtime.async_cancellation_stack.pop()
        runtime.async_context_depth -= 1
    if task is None:
        task = AsyncTask(
            value=value,
            cancellation=cancellation,
        )
    task.source_name = source_name
    task.line_number = line_number
    task.name = name
    runtime.async_scheduler.submit(task)
    runtime.async_tasks.append(task)
    return task


def _invoke_function(
    name: str,
    arguments: list[Any],
    runtime: Runtime,
    keyword_arguments: dict[str, Any] | None = None,
) -> Any:
    call_name = name
    if "<" in name and name.endswith(">"):
        call_name = name[:-1].split("<", 1)[0]
    resolved_name = runtime.resolve_function(call_name)
    function = runtime.get_function(resolved_name) if resolved_name else None
    if function is not None and function.is_async and runtime.ffi_callback_depth > 0:
        raise TypeError(
            "Async functions cannot be called from an FFI callback; "
            "FFI callbacks run synchronously inside a native call."
        )
    profiler = runtime.profiler
    if function is not None and function.is_async:
        if profiler is None:
            return _invoke_async_function(
                name, arguments, runtime, keyword_arguments
            )
        with profiler.function(name, *runtime.current_location):
            return _invoke_async_function(
                name, arguments, runtime, keyword_arguments
            )
    if profiler is None:
        return _invoke_function_impl(name, arguments, runtime, keyword_arguments)
    with profiler.function(name, *runtime.current_location):
        return _invoke_function_impl(name, arguments, runtime, keyword_arguments)


def _invoke_function_impl(
    name: str,
    arguments: list[Any],
    runtime: Runtime,
    keyword_arguments: dict[str, Any] | None = None,
) -> Any:
    explicit_types: tuple[str, ...] = ()
    call_name = name
    if "<" in name and name.endswith(">"):
        base_name, generic_source = name[:-1].split("<", 1)
        call_name = base_name
        explicit_types = tuple(
            item.strip() for item in generic_source.split(",")
        )
    resolved_name = runtime.resolve_function(call_name)
    if resolved_name is None:
        if "." in name:
            alias, function_name = name.split(".", 1)
            namespace = runtime.module_aliases.get(alias, alias)
            if f"{namespace}.{function_name}" in runtime.private_functions:
                raise ValueError(
                    f"Function '{name}' is private to its module."
                )
        raise ValueError(f"Function '{name}' is not defined.")
    native_function = runtime.native_functions.get(resolved_name)
    if native_function is not None:
        return native_function(*arguments, **(keyword_arguments or {}))
    if runtime.function_call_depth >= runtime.max_call_depth:
        raise RecursionError(
            f"Maximum function call depth ({runtime.max_call_depth}) exceeded."
        )
    function = runtime.get_function(resolved_name)
    if function is None:
        raise ValueError(f"Function '{name}' is not defined.")
    if runtime.coverage is not None:
        record_function = getattr(runtime.coverage, "record_function", None)
        if record_function is not None:
            local_name = resolved_name
            if function.namespace and local_name.startswith(
                f"{function.namespace}."
            ):
                local_name = local_name[len(function.namespace) + 1:]
            record_function(function.source_name, local_name)
    generic_bindings: dict[str, str] = {}
    has_generics = bool(function.type_parameters)
    if has_generics:
        if len(explicit_types) not in (0, len(function.type_parameters)):
            raise TypeError(
                f"Function '{call_name}' expects "
                f"{len(function.type_parameters)} generic type argument(s)."
            )
        for index, parameter_name in enumerate(function.type_parameters):
            if explicit_types:
                generic_bindings[parameter_name] = explicit_types[index]
    if has_generics or explicit_types:
        def substitute_type(type_source: str) -> str:
            result = type_source
            for parameter_name, concrete in generic_bindings.items():
                result = re.sub(
                    rf"\b{re.escape(parameter_name)}\b",
                    concrete,
                    result,
                )
            return result
    else:
        def substitute_type(type_source: str) -> str:
            return type_source

    keyword_arguments = keyword_arguments or {}
    parameter_count = len(function.parameters)
    if (
        not keyword_arguments
        and not function.defaults
        and not has_generics
        and not explicit_types
        and function.variadic_parameter is None
        and len(arguments) == parameter_count
    ):
        # Hot path for plain positional calls: avoid intermediate argument
        # dictionaries, slices, and type-substitution closures while keeping
        # the same validation order and diagnostics as the general path.
        parameter_types = function.parameter_types
        type_slots = function.parameter_type_slots
        if type_slots is None:
            type_slots = tuple(
                parameter_types.get(parameter)
                for parameter in function.parameters
            )
        local_scope: dict[str, dict[str, Any]] = {}
        for parameter, expected_type, value in zip(
            function.parameters, type_slots, arguments
        ):
            if expected_type is not None:
                if not runtime.value_matches_type(expected_type, value):
                    actual_type = _type_of(value)
                    raise TypeError(
                        f"Function '{name}' parameter '{parameter}' requires "
                        f"type '{expected_type}', got '{actual_type}'."
                    )
                if (
                    expected_type == "float"
                    and isinstance(value, int)
                    and not isinstance(value, bool)
                ):
                    value = float(value)
                local_scope[parameter] = {
                    "type": expected_type,
                    "value": value,
                }
            else:
                local_scope[parameter] = {
                    "type": _type_of(value),
                    "value": value,
                }
        return_type = function.return_type
    else:
        if function.variadic_parameter is None and len(arguments) > parameter_count:
            raise TypeError(
                f"Function '{name}' expects {parameter_count} argument(s), "
                f"but got at least {len(arguments)}."
            )

        positional_count = min(len(arguments), parameter_count)
        bound_arguments = dict(zip(function.parameters, arguments[:positional_count]))
        extra_arguments = arguments[positional_count:]
        for parameter, value in keyword_arguments.items():
            if parameter not in function.parameters:
                raise TypeError(f"Function '{name}' has no parameter named '{parameter}'.")
            if parameter in bound_arguments:
                raise TypeError(f"Function '{name}' got multiple values for '{parameter}'.")
            bound_arguments[parameter] = value
        missing = [
            parameter for parameter in function.parameters
            if parameter not in bound_arguments and parameter not in function.defaults
        ]
        if missing:
            if not function.defaults and not keyword_arguments:
                raise TypeError(
                    f"Function '{name}' expects {parameter_count} argument(s), "
                    f"but got {len(arguments)}."
                )
            raise TypeError(
                f"Function '{name}' is missing required argument(s): {', '.join(missing)}."
            )
        bound_arguments.update({
            parameter: value for parameter, value in function.defaults.items()
            if parameter not in bound_arguments
        })
        if not explicit_types:
            for parameter_name, expected_type in function.parameter_types.items():
                if parameter_name not in bound_arguments:
                    continue
                for type_parameter in function.type_parameters:
                    if type_parameter in re.findall(r"[A-Za-z_]\w*", expected_type):
                        inferred = runtime.type_name(bound_arguments[parameter_name])
                        generic_bindings[type_parameter] = inferred
        for parameter, expected_type in function.parameter_types.items():
            expected_type = substitute_type(expected_type)
            if parameter in bound_arguments and not runtime.value_matches_type(
                expected_type, bound_arguments[parameter]
            ):
                actual_type = _type_of(bound_arguments[parameter])
                raise TypeError(
                    f"Function '{name}' parameter '{parameter}' requires "
                    f"type '{expected_type}', got '{actual_type}'."
                )
            if (
                parameter in bound_arguments
                and expected_type == "float"
                and isinstance(bound_arguments[parameter], int)
                and not isinstance(bound_arguments[parameter], bool)
            ):
                bound_arguments[parameter] = float(bound_arguments[parameter])
        local_scope = {
            parameter: {
                "type": substitute_type(function.parameter_types[parameter])
                if parameter in function.parameter_types
                else _type_of(bound_arguments[parameter]),
                "value": bound_arguments[parameter],
            }
            for parameter in function.parameters
        }
        if function.variadic_parameter is not None:
            variadic_type = function.parameter_types.get(function.variadic_parameter)
            if variadic_type is not None:
                for value in extra_arguments:
                    if not runtime.value_matches_type(variadic_type, value):
                        raise TypeError(
                            f"Function '{name}' variadic parameter "
                            f"'{function.variadic_parameter}' requires type "
                            f"'{variadic_type}'."
                        )
            local_scope[function.variadic_parameter] = {
                "type": f"tuple[{variadic_type}]" if variadic_type else "tuple",
                "value": tuple(extra_arguments),
            }
        return_type = (
            substitute_type(function.return_type)
            if function.return_type is not None else None
        )
    caller_scopes = runtime.scopes
    caller_function_scope_starts = runtime.function_scope_starts
    runtime.scopes = [
        caller_scopes[0],
        *function.closure_scopes,
        local_scope,
    ]
    runtime.function_scope_starts = [1]
    runtime.current_namespaces.append(function.namespace)
    runtime.function_call_depth += 1
    call_source, call_line = runtime.current_location
    runtime.call_stack.append((name, call_source, call_line))
    try:
        runtime.deferred_actions.append([])
        if function.is_generator:
            runtime.in_generator = True
            runtime.yield_values = []
        execute_lines(
            function.body,
            runtime,
            function.source_name,
            function.line_numbers or None,
            function.namespace or None,
        )
        if function.is_generator:
            return GeneratorValue(tuple(runtime.yield_values))
    except ReturnException as result:
        return_type = (
            substitute_type(function.return_type)
            if function.return_type is not None else None
        )
        if return_type is not None and not runtime.value_matches_type(
            return_type, result.value
        ):
            actual_type = _type_of(result.value)
            raise TypeError(
                f"Function '{name}' must return '{return_type}', "
                f"got '{actual_type}'."
            )
        if (
            return_type == "float"
            and isinstance(result.value, int)
            and not isinstance(result.value, bool)
        ):
            result.value = float(result.value)
        return result.value if result.has_value else None
    finally:
        runtime.in_generator = False
        actions = (
            runtime.deferred_actions.pop()
            if runtime.deferred_actions else []
        )
        defer_error: BaseException | None = None
        for action in reversed(actions):
            try:
                action()
            except BaseException as error:
                if defer_error is None:
                    defer_error = error
        runtime.call_stack.pop()
        runtime.function_call_depth -= 1
        runtime.current_namespaces.pop()
        runtime.function_scope_starts = caller_function_scope_starts
        runtime.scopes = caller_scopes
        if defer_error is not None:
            raise defer_error
    return_type = (
        substitute_type(function.return_type)
        if function.return_type is not None else None
    )
    if return_type is not None and not runtime.value_matches_type(
        return_type, None
    ):
        raise TypeError(
            f"Function '{name}' must return '{return_type}', got 'none'."
        )
    return None


def _execute_function_call(parts: list[str], runtime: Runtime) -> None:
    if len(parts) < 3:
        raise SyntaxError("Usage: func call <name> [arguments] [-> destination]")
    name = parts[2]
    call_name = name
    if "<" in name and name.endswith(">"):
        call_name = name[:-1].split("<", 1)[0]
    if runtime.resolve_function(call_name) is None:
        variable = runtime.get_var(name)
        if variable is not None and isinstance(variable["value"], FunctionReference):
            name = variable["value"].name
    if runtime.resolve_function(call_name) is None:
        if "." in name:
            alias, function_name = name.split(".", 1)
            namespace = runtime.module_aliases.get(alias, alias)
            if f"{namespace}.{function_name}" in runtime.private_functions:
                raise ValueError(f"Function '{name}' is private to its module.")
        raise ValueError(f"Function '{name}' is not defined.")
    call_parts = parts[3:]
    destination = None
    if "->" in call_parts:
        arrow = call_parts.index("->")
        if arrow != len(call_parts) - 2:
            raise SyntaxError("Return destination must follow '->'.")
        destination = call_parts[-1]
        call_parts = call_parts[:arrow]
    arguments = []
    keyword_arguments: dict[str, Any] = {}
    saw_keyword = False
    for argument in call_parts:
        parameter, separator, value = argument.partition("=")
        if separator and parameter.isidentifier():
            if not value:
                raise SyntaxError(f"Missing value for named argument '{parameter}'.")
            saw_keyword = True
            if parameter in keyword_arguments:
                raise TypeError(f"Named argument '{parameter}' was supplied more than once.")
            keyword_arguments[parameter] = resolve(value, runtime)
        else:
            if saw_keyword:
                raise SyntaxError("Positional arguments must come before named arguments.")
            arguments.append(resolve(argument, runtime))
    result = _invoke_function(name, arguments, runtime, keyword_arguments)
    if destination is not None:
        if result is None:
            raise ValueError(f"Function '{name}' did not return a value.")
        existing = runtime.get_var(destination)
        if existing is None:
            runtime.define_var(destination, runtime.type_name(result), result)
        else:
            runtime.assign_var(destination, result)


def _module_file(module_name: str, runtime: Runtime, source_name: str) -> Path:
    parts = module_name.split(".")
    if source_name == "<memory>":
        package_root = runtime.project_root
    else:
        source_path = Path(source_name).resolve()
        if source_path in runtime.project_root_cache:
            package_root = runtime.project_root_cache[source_path]
        else:
            package_root = find_project_root(source_path)
            runtime.project_root_cache[source_path] = package_root
        if runtime.project_root is None:
            runtime.project_root = package_root
    if package_root is None:
        package_root = runtime.project_root

    if package_root is not None:
        manifest = runtime.manifest_cache.get(package_root)
        if manifest is None:
            manifest = read_manifest(package_root)
            runtime.manifest_cache[package_root] = manifest
        dependency_name = parts[0]
        is_dependency = dependency_name in manifest["dependencies"]
    else:
        dependency_name = ""
        is_dependency = False

    if is_dependency:
        cache_key = (package_root, dependency_name)
        if cache_key in runtime.dependency_cache:
            dependency_root = runtime.dependency_cache[cache_key]
        else:
            dependency_root = resolve_dependency(
                package_root,
                dependency_name,
                runtime.manifest_cache,
                runtime.lockfile_cache,
            )
            runtime.dependency_cache[cache_key] = dependency_root
        if dependency_root is None:
            raise PackageError(f"Dependency '{parts[0]}' could not be resolved.")
        if len(parts) == 1:
            manifest = runtime.manifest_cache.get(dependency_root)
            if manifest is None:
                manifest = read_manifest(dependency_root)
                runtime.manifest_cache[dependency_root] = manifest
            return resolve_entry(dependency_root, manifest)
        base = dependency_root.joinpath(*parts[1:])
    else:
        if source_name == "<memory>":
            base_directory = Path.cwd()
        else:
            base_directory = source_path.parent
        base = base_directory.joinpath(*parts)

    candidates = (base.with_suffix(".yl"), base / "main.yl")
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    searched = " or ".join(str(candidate) for candidate in candidates)
    raise FileNotFoundError(
        f"Module '{module_name}' was not found; tried {searched}."
    )


def _execute_import(parts: list[str], runtime: Runtime, source_name: str) -> None:
    if len(parts) not in (2, 4) or (len(parts) == 4 and parts[2] != "as"):
        raise SyntaxError("Usage: import <module> [as <namespace>]")
    module_name = parts[1]
    if runtime.profiler is not None:
        runtime.profiler.record_event(
            "import",
            module_name,
            source_name,
            runtime.current_location[1],
        )
    if not all(part.isidentifier() for part in module_name.split(".")):
        raise SyntaxError(f"Invalid module name '{module_name}'.")
    alias = parts[3] if len(parts) == 4 else module_name.split(".")[-1]
    if not alias.isidentifier():
        raise SyntaxError(f"Invalid module namespace '{alias}'.")

    standard_module = is_standard_module(module_name)
    if standard_module:
        module_path = None
        key = f"<yubalang-stdlib:{module_name}>"
    else:
        cache_key = (source_name, module_name)
        module_path = runtime.module_file_cache.get(cache_key)
        if module_path is None:
            module_path = _module_file(module_name, runtime, source_name)
            runtime.module_file_cache[cache_key] = module_path
        key = str(module_path.resolve())
    if key in runtime.import_stack:
        cycle = " -> ".join((*runtime.import_stack, key))
        raise ValueError(f"Import cycle detected: {cycle}")
    if alias in runtime.module_aliases:
        if runtime.module_alias_paths[alias] != key:
            raise ValueError(
                f"Namespace '{alias}' is already bound to a different module."
            )
        namespace = runtime.module_aliases[alias]
    else:
        namespace = module_name if standard_module else runtime.loaded_modules.get(key, alias)
        runtime.module_aliases[alias] = namespace
        runtime.module_alias_paths[alias] = key

    if key in runtime.loaded_modules:
        return
    if standard_module:
        runtime.native_functions.update(
            {
                f"{module_name}.{function_name}": function
                for function_name, function in standard_module_functions(
                    module_name,
                    runtime.clock,
                    runtime.random_source,
                    runtime.program_args,
                    runtime,
                ).items()
            }
        )
        runtime.loaded_modules[key] = module_name
        return
    runtime.import_stack.append(key)
    try:
        assert module_path is not None
        try:
            lines = module_path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError) as error:
            raise ValueError(f"Cannot read module '{module_path}': {error}") from error
        runtime.current_namespaces.append(namespace)
        try:
            with runtime.global_scope():
                execute_lines(lines, runtime, str(module_path), namespace=namespace)
        finally:
            runtime.current_namespaces.pop()
        runtime.loaded_modules[key] = namespace
    finally:
        runtime.import_stack.pop()


def _execute_try_block(
    lines: list[str],
    runtime: Runtime,
    source_name: str,
    line_numbers: list[int],
    namespace: str | None,
    start: int,
) -> int:
    sections: dict[str, tuple[list[str], list[int]]] = {
        "try": ([], []), "catch": ([], []), "finally": ([], [])
    }
    catch_name: str | None = None
    catch_kind: str | None = None
    has_catch = False
    section = "try"
    depth = 1
    index = start + 1
    while index < len(lines):
        source_line = lines[index]
        try:
            parts = _split(source_line.strip()) if source_line.strip() else []
        except SyntaxError:
            parts = []
        command = parts[0] if parts else ""
        if command == "try":
            depth += 1
        elif command == "endtry":
            depth -= 1
            if depth == 0:
                break
        elif depth == 1 and command == "catch":
            if section != "try":
                raise SyntaxError("Usage: catch [variable], before finally.")
            if len(parts) == 1:
                catch_name = None
                catch_kind = None
            elif len(parts) == 2:
                if not parts[1].isidentifier():
                    raise SyntaxError("Catch variable must be an identifier.")
                catch_name = parts[1]
                catch_kind = None
            elif len(parts) == 4 and parts[2] == "as":
                if not parts[1].isidentifier() or not parts[3].isidentifier():
                    raise SyntaxError(
                        "Usage: catch <kind> as <variable>, before finally."
                    )
                catch_kind = parts[1]
                catch_name = parts[3]
            else:
                raise SyntaxError(
                    "Usage: catch [variable] or catch <kind> as <variable>."
                )
            has_catch = True
            section = "catch"
            index += 1
            continue
        elif depth == 1 and command == "finally":
            if section == "finally" or len(parts) != 1:
                raise SyntaxError("Usage: finally, after catch.")
            section = "finally"
            index += 1
            continue
        if section != "try" or command != "catch":
            sections[section][0].append(source_line)
            sections[section][1].append(line_numbers[index])
        index += 1
    if index == len(lines):
        raise SyntaxError("Missing endtry for try block.")

    try:
        signal: RuntimeErrorSignal | None = None
        runtime.exception_capture_depth += 1
        try:
            try_lines, try_numbers = sections["try"]
            with runtime.scope():
                _execute_lines_reference(
                    try_lines, runtime, source_name, try_numbers, namespace
                )
        except RuntimeErrorSignal as error_signal:
            signal = error_signal
        finally:
            runtime.exception_capture_depth -= 1

        if signal is not None:
            caught_value = error_value_for(
                signal.error,
                runtime,
                signal.source_name,
                signal.line_number,
            )
            matches = catch_kind is None or kind_matches(
                caught_value.kind, catch_kind
            )
            if not has_catch or not matches:
                if runtime.exception_capture_depth == 0:
                    print(format_diagnostic(
                        signal.error, signal.source_name, signal.line_number,
                        signal.source_line, runtime,
                    ))
                    raise SystemExit(1) from signal.error
                raise signal
            with runtime.scope():
                if catch_name is not None and catch_name != "_":
                    runtime.define_var(catch_name, "dict", caught_value)
                _execute_lines_reference(
                    sections["catch"][0], runtime, source_name,
                    sections["catch"][1], namespace,
                )
    finally:
        finally_lines, finally_numbers = sections["finally"]
        if finally_lines:
            with runtime.scope():
                _execute_lines_reference(
                    finally_lines, runtime, source_name, finally_numbers, namespace
                )
    return index


def _execute_match_block(
    lines: list[str],
    runtime: Runtime,
    source_name: str,
    line_numbers: list[int],
    namespace: str | None,
    start: int,
) -> int:
    parts = _split(lines[start].strip())
    if len(parts) < 2:
        raise SyntaxError("Usage: match <value>")
    subject = evaluate_expression(" ".join(parts[1:]), runtime)
    sections: list[tuple[str | None, list[str], list[int]]] = []
    current: tuple[str | None, list[str], list[int]] | None = None
    depth = 1
    index = start + 1
    while index < len(lines):
        source_line = lines[index]
        stripped = source_line.strip()
        try:
            nested = _split(stripped) if stripped else []
        except SyntaxError:
            nested = []
        command = nested[0] if nested else ""
        if command == "match":
            depth += 1
        elif command == "endmatch":
            depth -= 1
            if depth == 0:
                break
        if depth == 1 and command == "case":
            pattern_source = " ".join(nested[1:])
            if not pattern_source:
                raise SyntaxError("Usage: case <pattern>")
            current = (
                None if pattern_source == "else" else pattern_source,
                [], [],
            )
            sections.append(current)
            index += 1
            continue
        if depth == 1 and command == "else":
            if len(nested) != 1:
                raise SyntaxError("Usage: else")
            current = (None, [], [])
            sections.append(current)
            index += 1
            continue
        if current is None:
            if not stripped or stripped.startswith("#"):
                index += 1
                continue
            raise SyntaxError("A match block requires a case before its body.")
        current[1].append(source_line)
        current[2].append(line_numbers[index])
        index += 1
    if index == len(lines):
        raise SyntaxError("Missing endmatch for match block.")
    if not sections:
        raise SyntaxError("A match block requires at least one case.")

    for pattern_source, body, body_line_numbers in sections:
        if pattern_source is None:
            bindings: dict[str, Any] | None = {}
        else:
            pattern = parse_match_pattern(pattern_source, runtime)
            bindings = match_case_pattern(pattern, subject, runtime)
        if bindings is not None:
            with runtime.scope():
                for name, value in bindings.items():
                    runtime.define_var(name, _type_of(value), value)
                _execute_lines_reference(
                    body, runtime, source_name, body_line_numbers, namespace
                )
            return index
    raise ValueError(
        f"match is not exhaustive for value {subject!r}."
    )


def _collect_record_type_names(lines: list[str], runtime: Runtime) -> None:
    """Register record names before execution so field types may refer forward."""
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            parts = _split_cached(stripped)
        except SyntaxError:
            continue
        if (
            len(parts) >= 3
            and parts[:2] == ("record", "define")
            and parts[2].isidentifier()
        ):
            runtime.record_type_names.add(parts[2])
        elif (
            len(parts) >= 3
            and parts[:2] == ("enum", "define")
            and parts[2].isidentifier()
        ):
            runtime.enum_type_names.add(parts[2])


_LINE_SPECIAL_COMMANDS = frozenset(
    {
        "return",
        "yield",
        "defer",
        "break",
        "continue",
        "throw",
        "error",
        "test",
        "endtest",
        "try",
        "match",
        "if",
        "func",
        "async",
        "record",
        "import",
        "loop",
    }
)


def _execute_lines_reference(
    lines: list[str],
    runtime: Runtime | None = None,
    source_name: str = "<memory>",
    line_numbers: list[int] | None = None,
    namespace: str | None = None,
) -> None:
    """Authoritative tree-walking interpreter path.

    The bytecode VM calls this function for source regions it intentionally
    leaves uncompiled (definitions, try/finally, match, and unusual commands)
    so those features always keep their exact interpreter semantics.
    """
    runtime = runtime or Runtime()
    _collect_record_type_names(lines, runtime)
    if runtime.function_invoker is None:
        runtime.function_invoker = (
            lambda name, arguments, keyword_arguments: _invoke_function(
                name, arguments, runtime, keyword_arguments
            )
        )
    if line_numbers is None:
        line_numbers = list(range(1, len(lines) + 1))
    if len(line_numbers) != len(lines):
        raise ValueError("Source line mapping must match the number of program lines.")

    index = 0
    while index < len(lines):
        source_line = lines[index]
        raw_line = source_line.strip()
        statement_line = line_numbers[index]
        if not raw_line or raw_line.startswith("#"):
            index += 1
            continue

        runtime.current_location = (source_name, statement_line)
        if runtime.deadline_at is not None:
            runtime.check_timeout()
        if runtime.coverage is not None:
            runtime.coverage.record(source_name, statement_line)
        if runtime.debugger is not None:
            runtime.debugger.on_line(runtime, source_name, statement_line)

        profiler = runtime.profiler
        profile_started = (
            profiler.start_command() if profiler is not None else None
        )
        try:
            parts = _split(source_line)
            command = parts[0] if parts else ""
            is_async = command == "async"
            if command == "async":
                if len(parts) < 2 or parts[1] != "func":
                    raise SyntaxError(
                        "Usage: async func define <name> [parameters]"
                    )
                parts = parts[1:]
                command = "func"
            if command not in _LINE_SPECIAL_COMMANDS:
                _execute_parts(parts, runtime, source_name)
                index += 1
                continue
            if command == "return":
                value = (
                    evaluate_expression(" ".join(parts[1:]), runtime)
                    if len(parts) > 1 else None
                )
                raise ReturnException(value, has_value=len(parts) > 1)
            if command == "yield":
                value = (
                    evaluate_expression(" ".join(parts[1:]), runtime)
                    if len(parts) > 1 else None
                )
                if not runtime.in_generator:
                    raise SyntaxError("yield is only valid inside a generator function.")
                runtime.yield_values.append(value)
                index += 1
                continue
            if command == "defer" and len(parts) == 1:
                body = []
                body_line_numbers = []
                depth = 1
                index += 1
                while index < len(lines):
                    nested = lines[index].strip()
                    try:
                        nested_parts = _split(nested) if nested else []
                    except SyntaxError:
                        nested_parts = []
                    if nested_parts and nested_parts[0] == "defer":
                        depth += 1
                    elif nested == "enddefer":
                        depth -= 1
                        if depth == 0:
                            break
                    body.append(lines[index])
                    body_line_numbers.append(line_numbers[index])
                    index += 1
                if index == len(lines):
                    raise SyntaxError("Missing enddefer for defer block.")
                if not runtime.deferred_actions:
                    runtime.deferred_actions.append([])
                deferred_body = list(body)
                deferred_lines = list(body_line_numbers)
                def defer_action(
                    deferred_body=deferred_body,
                    deferred_lines=deferred_lines,
                    source_name=source_name,
                    namespace=namespace,
                ):
                    _execute_lines_reference(
                        deferred_body,
                        runtime,
                        source_name,
                        deferred_lines,
                        namespace,
                    )
                runtime.deferred_actions[-1].append(defer_action)
                index += 1
                continue
            if command == "defer":
                if len(parts) != 3 or parts[1] != "close":
                    raise SyntaxError("Usage: defer close <resource-variable>")
                variable_name = parts[2]
                variable = runtime.get_var(variable_name)
                if variable is None:
                    raise ValueError(f"Variable '{variable_name}' is not defined.")
                resource = variable["value"]
                if not hasattr(resource, "close"):
                    raise TypeError(
                        f"Variable '{variable_name}' is not a resource."
                    )
                if not runtime.deferred_actions:
                    runtime.deferred_actions.append([])
                runtime.deferred_actions[-1].append(
                    lambda resource=resource: runtime.close_resource(resource)
                )
                index += 1
                continue
            if command == "break":
                raise BreakException()
            if command == "continue":
                raise ContinueException()
            if command == "throw":
                if len(parts) != 2:
                    raise SyntaxError("Usage: throw <value>")
                raise LanguageException(resolve(parts[1], runtime))

            if command == "error":
                if len(parts) not in (4, 5):
                    raise SyntaxError(
                        "Usage: error <kind> <message> <dict_destination> "
                        "[cause]"
                    )
                from .error_values import ErrorValue

                kind_token = parts[1]
                quoted_kind = (
                    len(kind_token) >= 2
                    and kind_token[0] == kind_token[-1]
                    and kind_token[0] in ("'", '"')
                )
                kind = resolve(kind_token, runtime) if quoted_kind else kind_token
                message = resolve(parts[2], runtime)
                if not isinstance(kind, str) or not kind.isidentifier():
                    raise ValueError("Error kind must be an identifier or string.")
                if not isinstance(message, str):
                    raise TypeError("Error message must be a string.")
                destination = parts[3]
                cause = resolve(parts[4], runtime) if len(parts) == 5 else None
                value = ErrorValue(kind, message, cause=cause)
                existing = runtime.get_var(destination)
                if existing is None:
                    runtime.define_var(destination, "dict", value)
                elif existing["type"] == "dict":
                    runtime.assign_var(destination, value)
                else:
                    raise TypeError(
                        f"Variable '{destination}' must be a dictionary."
                    )
                index += 1
                continue

            if command == "test":
                depth = 1
                index += 1
                while index < len(lines):
                    nested = lines[index].strip()
                    try:
                        nested_parts = _split(nested) if nested else []
                    except SyntaxError:
                        nested_parts = []
                    nested_command = nested_parts[0] if nested_parts else ""
                    if nested_command == "test":
                        depth += 1
                    elif nested_command == "endtest":
                        depth -= 1
                        if depth == 0:
                            break
                    index += 1
                if depth != 0:
                    raise SyntaxError("Missing endtest for test block.")
                index += 1
                continue

            if command == "endtest":
                raise SyntaxError("endtest without a matching test block.")

            if command == "try":
                if len(parts) != 1:
                    raise SyntaxError("Usage: try")
                index = _execute_try_block(
                    lines, runtime, source_name, line_numbers, namespace, index
                )
                index += 1
                continue

            if command == "match":
                index = _execute_match_block(
                    lines, runtime, source_name, line_numbers, namespace, index
                )
                index += 1
                continue

            if command == "if":
                if len(parts) < 2:
                    raise SyntaxError("Usage: if <condition>")
                branches: list[tuple[str, list[str], list[int], int]] = [
                    (" ".join(parts[1:]), [], [], line_numbers[index])
                ]
                depth = 1
                index += 1
                while index < len(lines):
                    nested_source_line = lines[index]
                    nested_line = nested_source_line.strip()
                    try:
                        nested_parts = _split(nested_line) if nested_line else []
                    except SyntaxError as error:
                        print(format_diagnostic(
                            error, source_name, line_numbers[index], nested_source_line, runtime
                        ))
                        raise SystemExit(1) from error
                    nested_command = nested_parts[0] if nested_parts else ""
                    if nested_command == "if":
                        depth += 1
                        branches[-1][1].append(nested_source_line)
                        branches[-1][2].append(line_numbers[index])
                    elif nested_command == "endif":
                        depth -= 1
                        if depth == 0:
                            break
                        branches[-1][1].append(nested_source_line)
                        branches[-1][2].append(line_numbers[index])
                    elif depth == 1 and nested_command == "elseif":
                        if len(nested_parts) < 2:
                            error = SyntaxError("Usage: elseif <condition>")
                            print(format_diagnostic(
                                error, source_name, line_numbers[index],
                                nested_source_line, runtime,
                            ))
                            raise SystemExit(1) from error
                        branches.append((
                            " ".join(nested_parts[1:]), [], [], line_numbers[index]
                        ))
                    elif depth == 1 and nested_command == "else":
                        branches.append(("true", [], [], line_numbers[index]))
                    else:
                        branches[-1][1].append(nested_source_line)
                        branches[-1][2].append(line_numbers[index])
                    index += 1
                else:
                    raise SyntaxError("Missing endif for if block.")

                for condition, body, body_line_numbers, branch_line in branches:
                    if evaluate_condition(condition, runtime):
                        if runtime.coverage is not None:
                            record_branch = getattr(runtime.coverage, "record_branch", None)
                            if record_branch is not None:
                                record_branch(source_name, branch_line)
                        with runtime.scope():
                            _execute_lines_reference(
                                body, runtime, source_name,
                                body_line_numbers, namespace
                            )
                        break

            elif command == "func" and (
                (len(parts) >= 3 and parts[1] == "define")
                or (
                    len(parts) >= 4
                    and parts[1:3] == ["private", "define"]
                )
            ):
                is_private = parts[1] == "private"
                name_index = 3 if is_private else 2
                declaration_index = name_index + 1
                function_name = parts[name_index]
                type_parameters: tuple[str, ...] = ()
                generic_separator = function_name.find("<")
                if generic_separator >= 0:
                    if not function_name.endswith(">"):
                        raise SyntaxError("Generic function names must end with '<parameters>'.")
                    generic_source = function_name[generic_separator + 1:-1]
                    type_parameters = tuple(item.strip() for item in generic_source.split(","))
                    if not type_parameters or any(not item.isidentifier() for item in type_parameters):
                        raise SyntaxError("Generic type parameters must be identifiers.")
                    function_name = function_name[:generic_separator]
                parameters = []
                defaults = {}
                variadic_parameter = None
                parameter_types = {}
                optional_seen = False
                declarations = parts[declaration_index:]
                return_type = None
                if "->" in declarations:
                    return_index = declarations.index("->")
                    if return_index == len(declarations) - 1:
                        raise SyntaxError("A function return type must follow '->'.")
                    return_type = format_type(
                        parse_type(" ".join(declarations[return_index + 1:]))
                    )
                    return_parameter = return_type
                    if (
                        not runtime.type_is_known(return_parameter)
                        and return_parameter not in type_parameters
                    ):
                        raise ValueError(f"Unknown type: {return_type}")
                    declarations = declarations[:return_index]
                for declaration_index, declaration in enumerate(declarations):
                    if declaration.startswith("*"):
                        parameter_declaration = declaration[1:]
                        parameter, type_separator, parameter_type = parameter_declaration.partition(":")
                        if (
                            not parameter.isidentifier()
                            or declaration_index != len(declarations) - 1
                            or variadic_parameter is not None
                        ):
                            raise SyntaxError(
                                "A variadic parameter must be a final '*name' parameter."
                            )
                        variadic_parameter = parameter
                        if type_separator:
                            parameter_type = format_type(parse_type(parameter_type))
                            if (
                                not runtime.type_is_known(parameter_type)
                                and parameter_type not in type_parameters
                            ):
                                raise ValueError(f"Unknown type: {parameter_type}")
                            parameter_types[parameter] = parameter_type
                        continue
                    parameter, separator, default_value = declaration.partition("=")
                    parameter, type_separator, parameter_type = parameter.partition(":")
                    if not parameter.isidentifier() or (separator and not default_value):
                        raise SyntaxError(
                            "Function parameters must be name[:type] or name[:type]=value."
                        )
                    if type_separator:
                        parameter_type = format_type(parse_type(parameter_type))
                        if (
                            not runtime.type_is_known(parameter_type)
                            and parameter_type not in type_parameters
                        ):
                            raise ValueError(f"Unknown type: {parameter_type}")
                        parameter_types[parameter] = parameter_type
                    if separator:
                        optional_seen = True
                        defaults[parameter] = (
                            parse_value(default_value, parameter_type, runtime)
                            if type_separator else resolve(default_value, runtime)
                        )
                        if type_separator and not runtime.value_matches_type(
                            parameter_type, defaults[parameter]
                        ):
                            raise TypeError(
                                f"Default for parameter '{parameter}' must match "
                                f"type '{parameter_type}'."
                            )
                    elif optional_seen:
                        raise SyntaxError(
                            "Required function parameters must precede default parameters."
                        )
                    parameters.append(parameter)
                if (
                    len(set(parameters)) != len(parameters)
                    or variadic_parameter in parameters
                ):
                    raise SyntaxError(f"Function '{function_name}' has duplicate parameters.")
                body = []
                body_line_numbers = []
                function_depth = 1
                index += 1
                while index < len(lines):
                    nested_line = lines[index].strip()
                    if nested_line.startswith(
                        (
                            "func define ",
                            "func private define ",
                            "async func define ",
                            "async func private define ",
                        )
                    ):
                        function_depth += 1
                    elif nested_line == "endfunc":
                        function_depth -= 1
                        if function_depth == 0:
                            break
                    body.append(lines[index])
                    body_line_numbers.append(line_numbers[index])
                    index += 1
                if index == len(lines):
                    raise SyntaxError(f"Missing endfunc for function '{function_name}'.")
                closure_scopes = tuple(
                    runtime.scopes[
                        runtime.function_scope_starts[-1]
                        if runtime.function_scope_starts else 1:
                    ]
                )
                is_generator = any(
                    (line.strip().split(maxsplit=1)[0] if line.strip() else "")
                    == "yield"
                    for line in body
                )
                function = UserFunction(
                    parameters, body, source_name, body_line_numbers,
                    namespace or "", defaults, variadic_parameter,
                    parameter_types, return_type, closure_scopes,
                    type_parameters, is_generator,
                    tuple(parameter_types.get(name) for name in parameters),
                    is_async=is_async,
                )
                if closure_scopes:
                    if is_private:
                        raise SyntaxError(
                            "Private visibility applies only to module-level functions."
                        )
                    runtime.closure_counter += 1
                    local_name = (
                        f"__closure_{runtime.closure_counter}.{function_name}"
                    )
                    qualified_name = (
                        f"{namespace}.{local_name}" if namespace else local_name
                    )
                    runtime.closure_functions[qualified_name] = function
                    runtime.define_var(
                        function_name,
                        "function",
                        FunctionReference(qualified_name, function),
                    )
                else:
                    if is_private and not namespace:
                        raise SyntaxError(
                            "Private functions must be declared in a module."
                        )
                    qualified_name = (
                        f"{namespace}.{function_name}" if namespace else function_name
                    )
                    runtime.functions[qualified_name] = function
                    if is_private:
                        runtime.private_functions.add(qualified_name)
                    else:
                        runtime.private_functions.discard(qualified_name)

            elif command == "func" and len(parts) >= 3 and parts[1] == "call":
                _execute_function_call(parts, runtime)

            elif (
                command == "record"
                and len(parts) >= 4
                and parts[1] in ("method", "constructor")
            ):
                kind = parts[1]
                record_type = parts[2]
                if record_type not in runtime.records:
                    raise ValueError(f"Unknown record type: {record_type}")
                if kind == "method":
                    if len(parts) < 4:
                        raise SyntaxError(
                            "Usage: record method <Type> <name> [parameters]"
                        )
                    method_name = parts[3]
                    declarations = parts[4:]
                    terminator = "endmethod"
                else:
                    method_name = "__init__"
                    declarations = parts[3:]
                    terminator = "endconstructor"
                if not method_name.isidentifier():
                    raise SyntaxError("Record method names must be identifiers.")
                parameters = []
                parameter_types = {}
                defaults = {}
                optional_seen = False
                return_type = None
                if "->" in declarations:
                    arrow = declarations.index("->")
                    if arrow == len(declarations) - 1:
                        raise SyntaxError("A method return type must follow '->'.")
                    return_type = format_type(
                        parse_type(" ".join(declarations[arrow + 1:]))
                    )
                    declarations = declarations[:arrow]
                for declaration in declarations:
                    parameter, separator, default_value = declaration.partition("=")
                    parameter, type_separator, parameter_type = parameter.partition(":")
                    if not parameter.isidentifier():
                        raise SyntaxError(
                            "Method parameters must be name[:type] or name[:type]=value."
                        )
                    if type_separator:
                        parameter_type = format_type(parse_type(parameter_type))
                        if not runtime.type_is_known(parameter_type):
                            raise ValueError(f"Unknown type: {parameter_type}")
                        parameter_types[parameter] = parameter_type
                    if separator:
                        optional_seen = True
                        defaults[parameter] = (
                            parse_value(default_value, parameter_type, runtime)
                            if type_separator else resolve(default_value, runtime)
                        )
                    elif optional_seen:
                        raise SyntaxError(
                            "Required method parameters must precede default parameters."
                        )
                    parameters.append(parameter)
                body = []
                body_line_numbers = []
                depth = 1
                index += 1
                while index < len(lines):
                    nested = lines[index].strip()
                    if nested == terminator:
                        depth -= 1
                        if depth == 0:
                            break
                    body.append(lines[index])
                    body_line_numbers.append(line_numbers[index])
                    index += 1
                if index == len(lines):
                    raise SyntaxError(f"Missing {terminator} for record {kind}.")
                method = UserFunction(
                    parameters,
                    body,
                    source_name,
                    body_line_numbers,
                    namespace or "",
                    defaults,
                    None,
                    parameter_types,
                    return_type,
                    parameter_type_slots=tuple(
                        parameter_types.get(name) for name in parameters
                    ),
                )
                definition = runtime.records[record_type]
                if kind == "method":
                    definition.methods[method_name] = method
                else:
                    definition.constructor = method

            elif command == "import":
                _execute_import(parts, runtime, source_name)

            elif command == "loop" and len(parts) >= 3 and parts[1] in ("for", "while"):
                loop_type, condition = parts[1], " ".join(parts[2:])
                body = []
                body_line_numbers = []
                loop_depth = 1
                index += 1
                while index < len(lines):
                    nested_line = lines[index].strip()
                    if nested_line.startswith(("loop for ", "loop while ")):
                        loop_depth += 1
                    elif nested_line == "endloop":
                        loop_depth -= 1
                        if loop_depth == 0:
                            break
                    body.append(lines[index])
                    body_line_numbers.append(line_numbers[index])
                    index += 1
                if index == len(lines):
                    raise SyntaxError("Missing endloop for loop.")
                if loop_type == "for":
                    in_index = next(
                        (
                            position for position in range(2, len(parts))
                            if parts[position] == "in"
                        ),
                        None,
                    )
                    if in_index is not None:
                        target_source = " ".join(parts[2:in_index])
                        iterable_source = " ".join(parts[in_index + 1:])
                        if not target_source or not iterable_source:
                            raise SyntaxError(
                                "Usage: loop for <target> in <iterable>"
                            )
                        target = parse_pattern(target_source, "loop target")
                        values = evaluate_expression(iterable_source, runtime)
                        try:
                            iterator = iter(values)
                        except TypeError as error:
                            raise TypeError(
                                "loop for ... in requires an iterable value."
                            ) from error
                        with runtime.scope():
                            for value in iterator:
                                _check_async_cancellation(runtime)
                                try:
                                    _bind_loop_pattern(runtime, target, value)
                                    _execute_lines_reference(
                                        body, runtime, source_name,
                                        body_line_numbers, namespace
                                    )
                                except ContinueException:
                                    continue
                                except BreakException:
                                    break
                    else:
                        count = evaluate_expression(condition, runtime)
                        if _NATIVE is not None:
                            validated = _NATIVE.loop_count(count)
                            if validated is _NATIVE_FALLBACK:
                                if not isinstance(count, int) or isinstance(count, bool):
                                    raise TypeError(
                                        "loop for count must evaluate to an integer."
                                    )
                            else:
                                count = validated
                        elif not isinstance(count, int) or isinstance(count, bool):
                            raise TypeError(
                                "loop for count must evaluate to an integer."
                            )
                        with runtime.scope():
                            for _ in range(count):
                                _check_async_cancellation(runtime)
                                try:
                                    _execute_lines_reference(
                                        body, runtime, source_name,
                                        body_line_numbers, namespace
                                    )
                                except ContinueException:
                                    continue
                                except BreakException:
                                    break
                else:
                    with runtime.scope():
                        while evaluate_condition(condition, runtime):
                            _check_async_cancellation(runtime)
                            try:
                                _execute_lines_reference(
                                    body, runtime, source_name,
                                    body_line_numbers, namespace
                                )
                            except ContinueException:
                                continue
                            except BreakException:
                                break

            else:
                _execute_parts(parts, runtime, source_name)
        except (
            SyntaxError, ValueError, TypeError, ZeroDivisionError, IndexError,
            KeyError, AttributeError, OverflowError, OSError, EOFError, RecursionError,
            AssertionError, MemoryError, LanguageException,
        ) as error:
            if runtime.in_test:
                raise
            if runtime.debugger is not None:
                on_exception = getattr(runtime.debugger, "on_exception", None)
                if on_exception is not None:
                    on_exception(runtime, error, source_name, statement_line)
            if runtime.exception_capture_depth:
                raise RuntimeErrorSignal(
                    error, source_name, statement_line, source_line
                ) from error
            print(format_diagnostic(error, source_name, statement_line, source_line, runtime))
            raise SystemExit(1) from error
        except BaseException:
            raise
        finally:
            if profile_started is not None:
                profiler.finish_command(
                    profile_started,
                    _profile_command_name(raw_line),
                )
        index += 1


def _enforce_source_project_features(
    lines: list[str], runtime: Runtime, source_name: str
) -> None:
    if source_name == "<memory>":
        return
    source_path = Path(source_name).resolve()
    if source_path in runtime.project_root_cache:
        project_root = runtime.project_root_cache[source_path]
    else:
        project_root = find_project_root(source_path)
        runtime.project_root_cache[source_path] = project_root
    if project_root is None:
        return
    manifest = runtime.manifest_cache.get(project_root)
    if manifest is None:
        manifest = read_manifest(project_root)
        runtime.manifest_cache[project_root] = manifest
    enforce_project_features(project_root, manifest, lines)


def execute_lines(
    lines: list[str],
    runtime: Runtime | None = None,
    source_name: str = "<memory>",
    line_numbers: list[int] | None = None,
    namespace: str | None = None,
    engine: str | None = None,
) -> None:
    """Execute source lines through the selected engine.

    ``engine`` overrides ``runtime.engine`` for this runtime when supplied.
    The bytecode engine falls back to the authoritative interpreter whenever a
    program cannot be compiled, so callers never need a separate fallback path.
    """
    runtime = runtime or Runtime()
    if engine is not None:
        runtime.engine = _validate_engine(engine)
    else:
        runtime.engine = _validate_engine(runtime.engine)
    try:
        _enforce_source_project_features(lines, runtime, source_name)
    except PackageError as error:
        line_number = int(getattr(error, "line_number", 1))
        line_index = min(max(line_number, 1), max(len(lines), 1)) - 1
        source_line = lines[line_index] if 0 <= line_index < len(lines) else ""
        print(
            format_diagnostic(
                error, source_name, line_number, source_line, runtime
            )
        )
        raise SystemExit(1) from error
    _collect_record_type_names(lines, runtime)
    if runtime.function_invoker is None:
        runtime.function_invoker = (
            lambda name, arguments, keyword_arguments: _invoke_function(
                name, arguments, runtime, keyword_arguments
            )
        )
    if line_numbers is None:
        line_numbers = list(range(1, len(lines) + 1))
    if len(line_numbers) != len(lines):
        raise ValueError("Source line mapping must match the number of program lines.")

    selected = runtime.engine
    if selected == "auto":
        selected = "bytecode" if _should_use_bytecode(lines) else "interpreter"
    if any(line.strip().startswith("async func ") for line in lines):
        selected = "interpreter"
    if runtime.profiler is not None or runtime.deadline_at is not None:
        # Profiling and cooperative timeouts use the authoritative interpreter
        # so every construct, including RAW_LINES regions and trace hooks,
        # receives complete attribution or timeout checks.
        selected = "interpreter"
    if selected == "bytecode":
        from .bytecode import execute_lines_bytecode

        if execute_lines_bytecode(
            list(lines), runtime, source_name, list(line_numbers), namespace
        ):
            return
    _execute_lines_reference(lines, runtime, source_name, line_numbers, namespace)


def run_file(
    filename: str,
    program_args: list[str] | None = None,
    runtime: Runtime | None = None,
    debugger: Any = None,
    engine: str | None = None,
) -> Runtime:
    with open(filename, "r", encoding="utf-8-sig") as source_file:
        lines = source_file.readlines()
    if runtime is None:
        runtime = Runtime(engine=engine) if engine is not None else Runtime()
    elif engine is not None:
        runtime.engine = _validate_engine(engine)
    runtime.program_args = list(program_args or [])
    timeout_env = os.environ.get("YUBALANG_TEST_TIMEOUT")
    if timeout_env and runtime.deadline_at is None:
        try:
            timeout_value = float(timeout_env)
        except ValueError:
            timeout_value = -1.0
        if timeout_value >= 0:
            runtime.set_timeout(timeout_value)
    resolved_source = Path(filename).resolve()
    runtime.project_root = find_project_root(resolved_source)
    runtime.project_root_cache[resolved_source] = runtime.project_root
    if debugger is None:
        events_path = os.environ.get("YUBALANG_DEBUG_EVENTS")
        if events_path:
            from .debugger import Debugger, open_event_stream

            sink = open_event_stream(events_path, append=True)
            debugger = Debugger(lambda event: None, event_sink=sink.write)
            breakpoints = os.environ.get("YUBALANG_DEBUG_BREAKS", "")
            for specification in breakpoints.split(","):
                specification = specification.strip()
                if not specification:
                    continue
                source_name, separator, line_source = specification.rpartition(":")
                if not separator:
                    source_name, line_source = filename, specification
                try:
                    line_number = int(line_source)
                except ValueError:
                    continue
                if line_number > 0:
                    debugger.add_breakpoint(line_number, source_name or filename)
    if debugger is not None:
        runtime.debugger = debugger

    coverage_path = os.environ.get("YUBALANG_COVERAGE_FILE")
    collector = None
    if coverage_path:
        from .coverage import CoverageCollector

        collector = CoverageCollector()
        runtime.coverage = collector
    try:
        execute_lines(lines, runtime, filename)
    except ReturnException:
        pass
    finally:
        try:
            if runtime.deferred_actions:
                actions = runtime.deferred_actions.pop()
                for action in reversed(actions):
                    action()
        finally:
            try:
                runtime.close_resources()
            finally:
                for task in runtime.async_tasks:
                    if task.pending and not task.cancelled:
                        task.cancel()
                for task in runtime.async_tasks:
                    if task.error is not None and not task.awaited:
                        raise task.error
                if collector is not None and coverage_path:
                    from .coverage import write_coverage

                    write_coverage(coverage_path, collector)
    return runtime


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_file(sys.argv[1])
    else:
        print("Usage: py YubaLANG.py <path_to_file.yl>")
