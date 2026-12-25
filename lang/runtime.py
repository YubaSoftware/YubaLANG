from contextlib import contextmanager
from dataclasses import dataclass, field
from io import IOBase
import math
from pathlib import Path
import os
import random
import time
from typing import Any, Callable, Iterator, Protocol
from weakref import WeakValueDictionary

from .async_runtime import (
    AsyncScheduler,
    AsyncTask,
    CancellationToken,
    Channel,
    Deadline,
    TaskGroup,
    VirtualClock,
)
from .native import get_backend as _get_native_backend
from .type_system import FunctionReference, TypeSpec, format_type, is_known_type, parse_type


_NATIVE = _get_native_backend()
_NATIVE_FALLBACK = _NATIVE.FALLBACK if _NATIVE is not None else None


@dataclass
class FfiPointer:
    """An owned opaque pointer handle returned by ``ffi call``."""

    address: int
    pointee: str
    moved: bool = False
    origin: str | None = None


TYPES = {
    "int": int,
    "float": float,
    "string": str,
    "bool": bool,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "bytes": bytes,
    "bytearray": bytearray,
    "pointer": FfiPointer,
    "iterator": object,
    "file": object,
    "none": type(None),
}

MAX_FUNCTION_CALL_DEPTH = 128
MAX_COLLECTION_SIZE = 1_000_000
_MISSING_CANDIDATE = object()


class LanguageException(ValueError):
    def __init__(self, value: Any) -> None:
        super().__init__(f"Uncaught language exception: {value}")
        self.value = value


class DebugHook(Protocol):
    def on_line(
        self, runtime: "Runtime", source_name: str, line_number: int
    ) -> None:
        ...


@dataclass
class RecordDefinition:
    fields: dict[str, str]
    defaults: dict[str, str] = field(default_factory=dict)
    constants: set[str] = field(default_factory=set)
    type_parameters: tuple[str, ...] = field(default_factory=tuple)
    methods: dict[str, "UserFunction"] = field(default_factory=dict)
    constructor: "UserFunction | None" = None


@dataclass
class RecordValue:
    record_type: str
    fields: dict[str, Any]


@dataclass
class LambdaValue:
    """An anonymous expression function."""

    parameters: tuple[str, ...]
    invoke: Callable[..., Any]

    def __call__(self, *arguments: Any) -> Any:
        if len(arguments) != len(self.parameters):
            raise TypeError(
                f"Anonymous function expects {len(self.parameters)} "
                f"argument(s), but got {len(arguments)}."
            )
        return self.invoke(*arguments)


@dataclass
class EnumVariantDefinition:
    fields: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class EnumDefinition:
    name: str
    variants: dict[str, EnumVariantDefinition] = field(default_factory=dict)


@dataclass(frozen=True)
class EnumValue:
    enum_type: str
    variant: str
    fields: tuple[Any, ...] = ()

    def __str__(self) -> str:
        if not self.fields:
            return f"{self.enum_type}.{self.variant}"
        values = ", ".join(str(value) for value in self.fields)
        return f"{self.enum_type}.{self.variant}({values})"

    __repr__ = __str__


class CoverageHook(Protocol):
    def record(self, source_name: str, line_number: int) -> None:
        ...


def _default_engine() -> str:
    return os.environ.get("YUBALANG_ENGINE", "auto")


@dataclass
class UserFunction:
    parameters: list[str]
    body: list[str]
    source_name: str = "<memory>"
    line_numbers: list[int] = field(default_factory=list)
    namespace: str = ""
    defaults: dict[str, Any] = field(default_factory=dict)
    variadic_parameter: str | None = None
    parameter_types: dict[str, str] = field(default_factory=dict)
    return_type: str | None = None
    closure_scopes: tuple[dict[str, dict[str, Any]], ...] = ()
    type_parameters: tuple[str, ...] = field(default_factory=tuple)
    is_generator: bool = False
    parameter_type_slots: tuple[str | None, ...] | None = None
    is_async: bool = False


@dataclass
class GeneratorValue:
    """An eager YubaLANG generator value backed by collected yield results."""

    values: tuple[Any, ...]
    index: int = 0

    def __iter__(self) -> "GeneratorValue":
        return self

    def __next__(self) -> Any:
        if self.index >= len(self.values):
            raise StopIteration
        value = self.values[self.index]
        self.index += 1
        return value

    def close(self) -> None:
        self.index = len(self.values)


TYPES["AsyncTask"] = AsyncTask
TYPES["CancellationToken"] = CancellationToken
TYPES["Channel"] = Channel
TYPES["Deadline"] = Deadline
TYPES["TaskGroup"] = TaskGroup


@dataclass
class Runtime:
    scopes: list[dict[str, dict[str, Any]]] = field(default_factory=lambda: [{}])
    functions: dict[str, UserFunction] = field(default_factory=dict)
    private_functions: set[str] = field(default_factory=set)
    closure_functions: WeakValueDictionary[str, UserFunction] = field(
        default_factory=WeakValueDictionary
    )
    closure_counter: int = 0
    records: dict[str, RecordDefinition] = field(default_factory=dict)
    record_type_names: set[str] = field(default_factory=set)
    enums: dict[str, EnumDefinition] = field(default_factory=dict)
    enum_type_names: set[str] = field(default_factory=set)
    type_aliases: dict[str, TypeSpec] = field(default_factory=dict)
    constants: set[str] = field(default_factory=set)
    native_libraries: dict[str, Any] = field(default_factory=dict)
    native_functions: dict[str, Callable[..., Any]] = field(default_factory=dict)
    ffi_struct_layouts: dict[str, Any] = field(default_factory=dict)
    ffi_callback_keepalive: list[Any] = field(default_factory=list)
    ffi_callback_states: list[Any] = field(default_factory=list)
    ffi_callback_violation: BaseException | None = None
    project_root: Path | None = None
    program_args: list[str] = field(default_factory=list)
    clock: Callable[[], float] = time.time
    random_source: random.Random = field(default_factory=random.Random)
    max_call_depth: int = MAX_FUNCTION_CALL_DEPTH
    max_collection_size: int = MAX_COLLECTION_SIZE
    http_default_timeout: float = 10.0
    http_max_timeout: float = 300.0
    http_default_max_bytes: int = 1_048_576
    http_max_bytes: int = 67_108_864
    process_default_timeout: float = 30.0
    process_max_timeout: float = 3600.0
    process_default_max_output_bytes: int = 1_048_576
    process_max_output_bytes: int = 67_108_864
    socket_default_timeout: float = 10.0
    socket_max_timeout: float = 300.0
    socket_default_max_bytes: int = 1_048_576
    socket_max_bytes: int = 67_108_864
    timeout_budget: float | None = None
    deadline_at: float | None = None
    module_aliases: dict[str, str] = field(default_factory=dict)
    module_alias_paths: dict[str, str] = field(default_factory=dict)
    loaded_modules: dict[str, str] = field(default_factory=dict)
    import_stack: list[str] = field(default_factory=list)
    current_namespaces: list[str] = field(default_factory=list)
    function_scope_starts: list[int] = field(default_factory=list)
    function_call_depth: int = 0
    async_context_depth: int = 0
    ffi_callback_depth: int = 0
    async_cancellation_stack: list[CancellationToken] = field(default_factory=list)
    async_scheduler: AsyncScheduler = field(default_factory=AsyncScheduler)
    async_tasks: list[AsyncTask] = field(default_factory=list)
    open_files: list[IOBase] = field(default_factory=list)
    resources: list[Any] = field(default_factory=list)
    _closed_resource_ids: set[int] = field(default_factory=set, repr=False)
    exception_capture_depth: int = 0
    call_stack: list[tuple[str, str, int]] = field(default_factory=list)
    current_location: tuple[str, int] = ("<memory>", 1)
    debugger: DebugHook | None = None
    coverage: CoverageHook | None = None
    profiler: Any = None
    function_invoker: Callable[[str, list[Any], dict[str, Any] | None], Any] | None = None
    in_test: bool = False
    test_name: str | None = None
    generic_bindings: dict[str, str] = field(default_factory=dict)
    yield_values: list[Any] = field(default_factory=list)
    in_generator: bool = False
    deferred_actions: list[list[Callable[[], None]]] = field(default_factory=list)
    project_root_cache: dict[Path, Path | None] = field(default_factory=dict, repr=False)
    manifest_cache: dict[Path, dict[str, Any]] = field(default_factory=dict, repr=False)
    lockfile_cache: dict[Path, dict[str, Any]] = field(
        default_factory=dict, repr=False
    )
    dependency_cache: dict[tuple[Path, str], Path | None] = field(
        default_factory=dict, repr=False
    )
    module_file_cache: dict[tuple[str, str], Path] = field(
        default_factory=dict, repr=False
    )
    engine: str = field(default_factory=_default_engine)

    def __post_init__(self) -> None:
        if self.engine not in ("auto", "interpreter", "bytecode"):
            raise ValueError(
                f"Unknown engine '{self.engine}'. "
                "Expected auto, interpreter, or bytecode."
            )
        for name in (
            "max_call_depth",
            "max_collection_size",
            "http_default_max_bytes",
            "http_max_bytes",
            "process_default_max_output_bytes",
            "process_max_output_bytes",
            "socket_default_max_bytes",
            "socket_max_bytes",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"Runtime {name} must be a positive integer.")
        for name in (
            "http_default_timeout",
            "http_max_timeout",
            "process_default_timeout",
            "process_max_timeout",
            "socket_default_timeout",
            "socket_max_timeout",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"Runtime {name} must be a positive number.")
        for default_name, maximum_name in (
            ("http_default_timeout", "http_max_timeout"),
            ("http_default_max_bytes", "http_max_bytes"),
            ("process_default_timeout", "process_max_timeout"),
            ("process_default_max_output_bytes", "process_max_output_bytes"),
            ("socket_default_timeout", "socket_max_timeout"),
            ("socket_default_max_bytes", "socket_max_bytes"),
        ):
            if getattr(self, default_name) > getattr(self, maximum_name):
                raise ValueError(
                    f"Runtime {default_name} must not exceed {maximum_name}."
                )
        self.async_scheduler.clock = self.clock
        if isinstance(self.clock, VirtualClock):
            self.async_scheduler.virtual_clock = self.clock
        self.set_profiler(self.profiler)

    def set_profiler(self, profiler: Any) -> None:
        """Attach or detach a profiler and its task-scheduling trace hook."""
        self.profiler = profiler
        self.async_scheduler.trace = (
            self._trace_task if profiler is not None else None
        )

    def _trace_task(self, action: str, payload: Any) -> None:
        profiler = self.profiler
        if profiler is None:
            return
        if action == "drain":
            tasks = payload
            profiler.record_event(
                "task_scheduling",
                "drain",
                detail={
                    "count": len(tasks),
                    "states": [task.state for task in tasks],
                },
            )
            return
        task = payload
        if action == "submit" and task.source_name:
            source_name, line_number = task.source_name, task.line_number
        else:
            source_name, line_number = self.current_location
        detail: dict[str, Any] = {"state": task.state}
        if task.cancelled:
            detail["cancelled"] = True
        if task.error is not None:
            detail["error"] = type(task.error).__name__
        profiler.record_event(
            "task_scheduling",
            action,
            source_name,
            line_number,
            detail=detail,
        )

    def limits(self) -> dict[str, Any]:
        """Return the configurable host limits as plain data."""
        return {
            "max_call_depth": self.max_call_depth,
            "max_collection_size": self.max_collection_size,
            "http_default_timeout": self.http_default_timeout,
            "http_max_timeout": self.http_max_timeout,
            "http_default_max_bytes": self.http_default_max_bytes,
            "http_max_bytes": self.http_max_bytes,
            "process_default_timeout": self.process_default_timeout,
            "process_max_timeout": self.process_max_timeout,
            "process_default_max_output_bytes": self.process_default_max_output_bytes,
            "process_max_output_bytes": self.process_max_output_bytes,
            "socket_default_timeout": self.socket_default_timeout,
            "socket_max_timeout": self.socket_max_timeout,
            "socket_default_max_bytes": self.socket_default_max_bytes,
            "socket_max_bytes": self.socket_max_bytes,
        }

    @property
    def virtual_clock(self) -> VirtualClock | None:
        return self.async_scheduler.virtual_clock

    def set_timeout(self, timeout: float | None) -> None:
        """Install or clear a cooperative runtime timeout budget."""
        if timeout is None:
            self.timeout_budget = None
            self.deadline_at = None
            return
        duration = float(timeout)
        if duration < 0 or not math.isfinite(duration):
            raise ValueError("Timeout must be finite and non-negative.")
        self.timeout_budget = duration
        self.deadline_at = self.clock() + duration

    def check_timeout(self) -> None:
        if self.deadline_at is None:
            return
        if self.clock() >= self.deadline_at:
            budget = (
                f" after {self.timeout_budget:g} seconds"
                if self.timeout_budget is not None else ""
            )
            raise TimeoutError(
                f"Runtime timed out{budget}; {self.async_diagnostics()}"
            )

    def sleep(self, seconds: float, cancellation: CancellationToken | None = None) -> None:
        """Sleep cooperatively: virtual clocks advance without blocking."""
        duration = float(seconds)
        if not math.isfinite(duration) or duration < 0:
            raise ValueError("Duration must be finite and non-negative.")
        if cancellation is not None:
            cancellation.check()
        if self.virtual_clock is not None:
            self.virtual_clock.advance(duration)
            if cancellation is not None:
                cancellation.check()
            self.check_timeout()
            return
        # Real sleeps use time.sleep. Split the wait when cancellation or a
        # runtime deadline must interrupt it, so neither can oversleep.
        if cancellation is None and self.deadline_at is None:
            time.sleep(duration)
            self.check_timeout()
            return
        import time as _time
        deadline = _time.monotonic() + duration
        while True:
            if cancellation is not None:
                cancellation.check()
            self.check_timeout()
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                break
            wait = min(remaining, 0.05)
            if self.deadline_at is not None:
                budget = self.deadline_at - self.clock()
                if budget <= 0:
                    break
                wait = min(wait, budget)
            _time.sleep(wait)
        self.check_timeout()

    def async_diagnostics(self) -> str:
        tasks = self.async_tasks
        pending = sum(1 for task in tasks if task.status() == "pending")
        suspended = sum(1 for task in tasks if task.status() == "suspended")
        failed = sum(
            1 for task in tasks
            if task.error is not None and not task.awaited
        )
        timers = len(self.async_scheduler.timers)
        now = self.clock()
        return (
            f"tasks={len(tasks)} pending={pending} suspended={suspended} "
            f"unawaited_errors={failed} timers={timers} now={now:.3f}"
        )

    def check_collection_size(self, value: Any) -> None:
        """Reject top-level collections larger than the configured limit."""
        if isinstance(value, (list, tuple, set, dict)) and len(value) > self.max_collection_size:
            raise ValueError(
                f"Collection size {len(value)} exceeds the maximum of "
                f"{self.max_collection_size}."
            )

    def resolve_function(self, name: str) -> str | None:
        if "." in name:
            alias, function_name = name.split(".", 1)
            namespace = self.module_aliases.get(alias, alias)
            key = f"{namespace}.{function_name}"
            if key not in self.functions and key not in self.native_functions:
                return None
            if (
                key in self.private_functions
                and (
                    not self.current_namespaces
                    or self.current_namespaces[-1] != namespace
                )
            ):
                return None
            return key
        variable = self.get_var(name)
        if variable is not None and isinstance(
            variable["value"], FunctionReference
        ):
            return variable["value"].name
        if self.current_namespaces:
            key = f"{self.current_namespaces[-1]}.{name}"
            if key in self.functions:
                return key
        return (
            name
            if name in self.functions or name in self.native_functions
            else None
        )

    def get_function(self, name: str) -> UserFunction | None:
        return self.functions.get(name) or self.closure_functions.get(name)

    def get_var(self, name: str) -> dict[str, Any] | None:
        scopes = self.scopes
        local = scopes[-1]
        if name in local:
            return local[name]
        start = self.function_scope_starts[-1] if self.function_scope_starts else 0
        for index in range(len(scopes) - 2, start - 1, -1):
            scope = scopes[index]
            if name in scope:
                return scope[name]
        if start:
            return scopes[0].get(name)
        return None

    def define_var(self, name: str, var_type: str, value: Any) -> None:
        if name in self.scopes[-1] and name in self.constants:
            raise TypeError(
                f"Cannot redeclare constant '{name}' in the same scope."
            )
        self.check_collection_size(value)
        if self.profiler is not None:
            self.profiler.record_collection(value)
        self.scopes[-1][name] = {"type": var_type, "value": value}

    def define_const(self, name: str, var_type: str, value: Any) -> None:
        """Define a variable that cannot be reassigned or converted."""
        self.define_var(name, var_type, value)
        self.constants.add(name)

    def is_constant(self, name: str) -> bool:
        return name in self.constants

    @contextmanager
    def scope(self) -> Iterator[None]:
        self.scopes.append({})
        self.deferred_actions.append([])
        try:
            yield
        finally:
            actions = self.deferred_actions.pop() if self.deferred_actions else []
            first_error: BaseException | None = None
            for action in reversed(actions):
                try:
                    action()
                except BaseException as error:
                    if first_error is None:
                        first_error = error
            self.scopes.pop()
            if first_error is not None:
                raise first_error

    @contextmanager
    def global_scope(self) -> Iterator[None]:
        scopes = self.scopes
        function_scope_starts = self.function_scope_starts
        self.scopes = [scopes[0]]
        self.function_scope_starts = []
        try:
            yield
        finally:
            self.scopes = scopes
            self.function_scope_starts = function_scope_starts

    def register_resource(self, resource: Any) -> None:
        """Track a resource with a ``close`` method for deterministic cleanup."""
        if not hasattr(resource, "close"):
            raise TypeError("Resources must provide a close() method.")
        self._closed_resource_ids.discard(id(resource))
        if not any(tracked is resource for tracked in self.resources):
            self.resources.append(resource)

    def register_file(self, file_obj: IOBase) -> None:
        if not any(opened is file_obj for opened in self.open_files):
            self.open_files.append(file_obj)
        self.register_resource(file_obj)

    def close_resource(self, resource: Any) -> None:
        """Close one tracked resource and stop tracking it."""
        self.resources = [
            tracked for tracked in self.resources if tracked is not resource
        ]
        if isinstance(resource, IOBase):
            self.open_files = [
                opened for opened in self.open_files if opened is not resource
            ]
        identifier = id(resource)
        if identifier in self._closed_resource_ids:
            return
        if getattr(resource, "closed", False):
            self._closed_resource_ids.add(identifier)
            return
        if self.profiler is not None:
            self.profiler.record_event(
                "resource_cleanup",
                type(resource).__name__,
            )
        close = getattr(resource, "close", None)
        if close is None:
            raise TypeError("Resources must provide a close() method.")
        close()
        self._closed_resource_ids.add(identifier)

    def close_file(self, file_obj: IOBase) -> None:
        self.close_resource(file_obj)

    def close_resources(self) -> None:
        """Close tracked resources in reverse registration order.

        Every resource is attempted even when an earlier close fails. The first
        error is raised after all cleanup has been attempted, matching the
        runtime's deterministic-exit behavior.
        """
        resources = list(reversed(self.resources))
        resources.extend(
            variable["value"]
            for scope in self.scopes
            for variable in scope.values()
            if variable["type"] in ("file", "iterator")
            and hasattr(variable["value"], "close")
            and not any(
                tracked is variable["value"] for tracked in resources
            )
        )
        self.resources.clear()
        self.open_files.clear()
        closed_ids: set[int] = set()
        first_error: BaseException | None = None
        for resource in resources:
            identifier = id(resource)
            if (
                identifier in closed_ids
                or identifier in self._closed_resource_ids
            ):
                continue
            closed_ids.add(identifier)
            try:
                if self.profiler is not None:
                    self.profiler.record_event(
                        "resource_cleanup",
                        type(resource).__name__,
                    )
                if not getattr(resource, "closed", False):
                    resource.close()
                self._closed_resource_ids.add(identifier)
            except BaseException as error:  # cleanup must attempt every resource
                if first_error is None:
                    first_error = error
        if first_error is not None:
            raise first_error

    def close_files(self) -> None:
        self.close_resources()

    def update_var(self, name: str, var_type: str, value: Any) -> None:
        if self.constants and name in self.constants:
            raise TypeError(f"Cannot reassign constant '{name}'.")
        if (
            isinstance(value, (list, tuple, set, dict))
            and len(value) > self.max_collection_size
        ):
            raise ValueError(
                f"Collection size {len(value)} exceeds the maximum of "
                f"{self.max_collection_size}."
            )
        if self.profiler is not None:
            self.profiler.record_collection(value)
        start = self.function_scope_starts[-1] if self.function_scope_starts else 0
        scopes = self.scopes
        for index in range(len(scopes) - 1, start - 1, -1):
            scope = scopes[index]
            if name in scope:
                scope[name] = {"type": var_type, "value": value}
                return
        if start:
            global_scope = scopes[0]
            if name in global_scope:
                global_scope[name] = {"type": var_type, "value": value}
                return
        raise ValueError(f"Variable '{name}' is not defined.")

    def assign_var(self, name: str, value: Any) -> None:
        if _NATIVE is not None and type(value) is int:
            assigned = _NATIVE.assign_variable(self, name, value)
            if assigned is not _NATIVE_FALLBACK:
                return
        variable = self.require_var(name)
        var_type = variable["type"]
        if var_type in self.type_aliases:
            matches = self.value_matches_type(var_type, value)
        elif var_type == "int":
            matches = isinstance(value, int) and not isinstance(value, bool)
        elif var_type == "string":
            matches = isinstance(value, str)
        elif var_type == "bool":
            matches = isinstance(value, bool)
        elif var_type == "float":
            matches = isinstance(value, float)
            if not matches and isinstance(value, int) and not isinstance(value, bool):
                matches = True
                value = float(value)
        else:
            matches = self.value_matches_type(var_type, value)
        if not matches:
            actual_type = self.type_name(value)
            raise TypeError(
                f"Cannot assign a {actual_type} value to variable '{name}' "
                f"of type '{var_type}'."
            )
        if self.profiler is not None:
            self.profiler.record_collection(value)
        self.update_var(name, var_type, value)

    def value_matches_type(self, var_type: str, value: Any) -> bool:
        return self._matches_type(parse_type(var_type), value, allow_widening=True)

    def _matches_type(
        self, spec: TypeSpec, value: Any, allow_widening: bool
    ) -> bool:
        if spec.name == "union":
            return any(
                self._matches_type(option, value, allow_widening)
                for option in spec.arguments
            )
        if not spec.arguments and spec.name in self.type_aliases:
            return self._matches_type(
                self.type_aliases[spec.name], value, allow_widening
            )
        if spec.name in self.enums:
            return isinstance(value, EnumValue) and value.enum_type == spec.name
        if spec.name == "function":
            if isinstance(value, LambdaValue):
                return len(value.parameters) == len(spec.arguments) - 1
            if not isinstance(value, FunctionReference):
                return False
            function = value.target or self.get_function(value.name)
            if function is None or function.return_type is None:
                return False
            if function.variadic_parameter is not None:
                return False
            if len(function.parameters) != len(spec.arguments) - 1:
                return False
            actual_parameters = []
            for parameter in function.parameters:
                parameter_type = function.parameter_types.get(parameter)
                if parameter_type is None:
                    return False
                actual_parameters.append(parse_type(parameter_type))
            return TypeSpec(
                "function",
                (*actual_parameters, parse_type(function.return_type)),
            ) == spec
        if spec.name in self.records:
            return isinstance(value, RecordValue) and value.record_type == spec.name
        if spec.name == "pointer":
            return value is None or isinstance(value, FfiPointer)
        if spec.name == "iterator":
            return hasattr(value, "__next__")
        if spec.name == "file":
            return isinstance(value, IOBase)
        if spec.name == "int":
            return isinstance(value, int) and not isinstance(value, bool)
        if spec.name == "float":
            return isinstance(value, float) or (
                allow_widening and isinstance(value, int) and not isinstance(value, bool)
            )
        if spec.name in ("list", "tuple", "set", "dict"):
            if not isinstance(value, TYPES[spec.name]):
                return False
            if not spec.arguments:
                return True
            if spec.name == "dict":
                key_type, value_type = spec.arguments
                return all(
                    self._matches_type(key_type, key, allow_widening=False)
                    and self._matches_type(value_type, item, allow_widening=False)
                    for key, item in value.items()
                )
            if spec.name == "tuple" and len(spec.arguments) > 1:
                return len(value) == len(spec.arguments) and all(
                    self._matches_type(item_type, item, allow_widening=False)
                    for item_type, item in zip(spec.arguments, value)
                )
            item_type = spec.arguments[0]
            return all(
                self._matches_type(item_type, item, allow_widening=False)
                for item in value
            )
        return (
            spec.name in TYPES and not spec.arguments
            and isinstance(value, TYPES[spec.name])
        )

    def type_is_known(self, type_name: str) -> bool:
        spec = self._expand_aliases(parse_type(type_name), set())
        return is_known_type(
            spec,
            set(self.records)
            | self.record_type_names
            | set(self.enums)
            | self.enum_type_names,
        )

    def _expand_aliases(self, spec: TypeSpec, seen: set[str]) -> TypeSpec:
        if not spec.arguments and spec.name in self.type_aliases:
            if spec.name in seen:
                raise ValueError(
                    f"Type alias '{spec.name}' refers to itself."
                )
            return self._expand_aliases(
                self.type_aliases[spec.name], seen | {spec.name}
            )
        if spec.arguments:
            return TypeSpec(
                spec.name,
                tuple(
                    self._expand_aliases(argument, seen)
                    for argument in spec.arguments
                ),
            )
        return spec

    @staticmethod
    def type_name(value: Any) -> str:
        if isinstance(value, (FunctionReference, LambdaValue)):
            return "function"
        if isinstance(value, EnumValue):
            return value.enum_type
        if isinstance(value, RecordValue):
            return value.record_type
        if value is None:
            return "none"
        if isinstance(value, bool):
            return "bool"
        for name, python_type in TYPES.items():
            if name not in ("iterator", "file", "none") and isinstance(value, python_type):
                return name
        if hasattr(value, "__next__"):
            return "iterator"
        return type(value).__name__

    def validate_container_mutation(
        self,
        container: Any,
        candidate: Any = _MISSING_CANDIDATE,
        *,
        candidate_factory: Callable[[], Any] | None = None,
        new_size: int | None = None,
    ) -> None:
        has_candidate = candidate is not _MISSING_CANDIDATE
        if has_candidate:
            self.check_collection_size(candidate)
        elif new_size is not None and new_size > self.max_collection_size:
            raise ValueError(
                f"Collection size {new_size} exceeds the maximum of "
                f"{self.max_collection_size}."
            )
        visited: set[tuple[int, TypeSpec]] = set()

        def check(value: Any, spec: TypeSpec) -> bool:
            nonlocal candidate, has_candidate
            pair = (id(value), spec)
            if pair in visited:
                return True
            visited.add(pair)
            if value is container:
                if not has_candidate:
                    assert candidate_factory is not None
                    candidate = candidate_factory()
                    has_candidate = True
                    self.check_collection_size(candidate)
                return self.value_matches_type(format_type(spec), candidate)
            if spec.name == "union":
                return all(
                    check(value, option)
                    for option in spec.arguments
                    if self.value_matches_type(format_type(option), value)
                )
            if spec.name == "list" and spec.arguments and isinstance(value, list):
                return all(check(item, spec.arguments[0]) for item in value)
            if spec.name == "set" and spec.arguments and isinstance(value, set):
                return all(check(item, spec.arguments[0]) for item in value)
            if spec.name == "tuple" and spec.arguments and isinstance(value, tuple):
                if len(spec.arguments) == 1:
                    return all(check(item, spec.arguments[0]) for item in value)
                return all(
                    check(item, item_spec)
                    for item, item_spec in zip(value, spec.arguments)
                )
            if spec.name == "dict" and len(spec.arguments) == 2 and isinstance(value, dict):
                return all(
                    check(key, spec.arguments[0]) and check(item, spec.arguments[1])
                    for key, item in value.items()
                )
            if (
                spec.name in self.records and isinstance(value, RecordValue)
                and value.record_type == spec.name
            ):
                return all(
                    check(value.fields[field_name], parse_type(field_type))
                    for field_name, field_type in self.records[spec.name].fields.items()
                )
            return True

        for scope in self.scopes:
            for variable in scope.values():
                try:
                    spec = parse_type(variable["type"])
                except ValueError:
                    continue
                if not (
                    spec.arguments
                    or spec.name == "union"
                    or spec.name in self.records
                    or variable["value"] is container
                ):
                    continue
                if not check(variable["value"], spec):
                    raise TypeError(
                        f"Mutation would violate collection type '{format_type(spec)}'."
                    )

    def require_var(self, name: str) -> dict[str, Any]:
        result = self.get_var(name)
        if result is None:
            raise ValueError(f"Variable '{name}' is not defined.")
        return result
