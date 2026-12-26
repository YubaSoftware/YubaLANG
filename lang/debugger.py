from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping, TextIO

from .runtime import Runtime


@dataclass(frozen=True)
class DebugFrame:
    function: str
    source_name: str
    line_number: int


@dataclass(frozen=True)
class DebugTask:
    task_id: int
    name: str
    status: str
    state: str
    cancelled: bool
    awaited: bool
    source_name: str
    line_number: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.task_id,
            "name": self.name,
            "status": self.status,
            "state": self.state,
            "cancelled": self.cancelled,
            "awaited": self.awaited,
            "source": self.source_name,
            "line": self.line_number,
        }


@dataclass(frozen=True)
class DebugEvent:
    reason: str
    source_name: str
    line_number: int
    function_depth: int
    stack: tuple[DebugFrame, ...]
    variables: Mapping[str, Any]
    evaluate: Callable[[str], Any] | None = None
    assign: Callable[[str, Any], None] | None = None
    exception_kind: str | None = None
    tasks: tuple[DebugTask, ...] = ()
    suspend_task: Callable[[str], DebugTask] | None = None
    resume_task: Callable[[str], DebugTask] | None = None
    cancel_task: Callable[[str], DebugTask] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "source": self.source_name,
            "line": self.line_number,
            "depth": self.function_depth,
            "stack": [
                {
                    "function": frame.function,
                    "source": frame.source_name,
                    "line": frame.line_number,
                }
                for frame in self.stack
            ],
            "variables": {
                name: _json_value(value)
                for name, value in self.variables.items()
            },
            "exceptionKind": self.exception_kind,
            "tasks": [task.as_dict() for task in self.tasks],
        }


def _task_snapshot(task: Any) -> DebugTask:
    return DebugTask(
        task_id=task.task_id,
        name=task.name,
        status=task.status(),
        state=task.state,
        cancelled=bool(task.cancelled),
        awaited=bool(task.awaited),
        source_name=task.source_name,
        line_number=task.line_number,
    )


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple, set)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return repr(value)


class JsonEventSink:
    """Write debug events as one JSON object per line."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream

    def write(self, event: DebugEvent) -> None:
        self.stream.write(json.dumps(event.as_dict(), ensure_ascii=False) + "\n")
        self.stream.flush()

    def close(self) -> None:
        try:
            self.stream.flush()
        except (OSError, ValueError):
            pass


class Debugger:
    def __init__(
        self,
        on_stop: Callable[[DebugEvent], None],
        event_sink: Callable[[DebugEvent], None] | None = None,
    ) -> None:
        self._on_stop = on_stop
        self._event_sink = event_sink
        self._breakpoints: dict[tuple[str | None, int], str | None] = {}
        self._mode = "continue"
        self._target_depth = 0
        self._last_depth = 0
        self._exception_kinds: set[str] | None = None

    def add_breakpoint(
        self,
        line_number: int,
        source_name: str | None = None,
        condition: str | None = None,
    ) -> None:
        if line_number < 1:
            raise ValueError("Breakpoint line numbers must be positive.")
        self._breakpoints[(source_name, line_number)] = condition

    def set_breakpoint_condition(
        self, line_number: int, condition: str | None, source_name: str | None = None
    ) -> None:
        key = (source_name, line_number)
        if key not in self._breakpoints:
            raise ValueError("No breakpoint at that location.")
        self._breakpoints[key] = condition

    def remove_breakpoint(
        self, line_number: int, source_name: str | None = None
    ) -> bool:
        breakpoint = (source_name, line_number)
        if breakpoint not in self._breakpoints:
            return False
        del self._breakpoints[breakpoint]
        return True

    @property
    def breakpoints(self) -> tuple[tuple[str | None, int], ...]:
        """Return registered breakpoints as (source_name, line) pairs."""
        return tuple(sorted(
            self._breakpoints,
            key=lambda item: (item[0] or "", item[1]),
        ))

    def breakpoint_condition(
        self, line_number: int, source_name: str | None = None
    ) -> str | None:
        return self._breakpoints.get((source_name, line_number))

    def clear_breakpoints(self) -> None:
        self._breakpoints.clear()

    def break_on_exception(self, kind: str | None = None) -> None:
        """Stop whenever an exception is raised, optionally filtered by kind."""
        if kind is None or kind.casefold() in ("any", "all", "error"):
            self._exception_kinds = set()
        else:
            if self._exception_kinds is None:
                self._exception_kinds = set()
            self._exception_kinds.add(kind.casefold())

    def list_tasks(self, runtime: Runtime) -> tuple[DebugTask, ...]:
        """Return snapshots of every task known to ``runtime``."""
        return tuple(_task_snapshot(task) for task in runtime.async_tasks)

    def _find_task(self, runtime: Runtime, identifier: str | int) -> Any:
        text = str(identifier).strip()
        if text.startswith("#"):
            text = text[1:]
        task: Any = None
        if text.isdigit():
            wanted = int(text)
            for candidate in runtime.async_tasks:
                if candidate.task_id == wanted:
                    task = candidate
                    break
        else:
            matches = [
                candidate for candidate in runtime.async_tasks
                if candidate.name == text
            ]
            if not matches:
                folded = text.casefold()
                matches = [
                    candidate for candidate in runtime.async_tasks
                    if candidate.name.casefold() == folded
                ]
            if matches:
                task = matches[0]
        if task is None:
            raise ValueError(f"No async task matches '{identifier}'.")
        return task

    def suspend_task(self, runtime: Runtime, identifier: str | int) -> DebugTask:
        """Suspend a task so pending timers and awaits will not advance it."""
        task = self._find_task(runtime, identifier)
        task.suspend()
        return _task_snapshot(task)

    def resume_task(self, runtime: Runtime, identifier: str | int) -> DebugTask:
        """Clear a task's suspended flag."""
        task = self._find_task(runtime, identifier)
        task.resume()
        return _task_snapshot(task)

    def cancel_task(self, runtime: Runtime, identifier: str | int) -> DebugTask:
        """Request cancellation of a task and return its new snapshot."""
        task = self._find_task(runtime, identifier)
        task.cancel()
        return _task_snapshot(task)

    def clear_exception_breakpoints(self) -> None:
        self._exception_kinds = None

    @property
    def exception_breakpoints(self) -> tuple[str, ...] | None:
        if self._exception_kinds is None:
            return None
        return tuple(sorted(self._exception_kinds))

    def continue_execution(self) -> None:
        self._mode = "continue"

    def step_into(self) -> None:
        self._mode = "step_into"

    def step_over(self) -> None:
        self._target_depth = self._last_depth
        self._mode = "step_over"

    def step_out(self) -> None:
        if self._last_depth == 0:
            self.continue_execution()
            return
        self._target_depth = self._last_depth
        self._mode = "step_out"

    def _visible_variables(self, runtime: Runtime) -> dict[str, Any]:
        visible_variables: dict[str, Any] = {}
        start = runtime.function_scope_starts[-1] if runtime.function_scope_starts else 0
        if start:
            visible_variables.update(
                {
                    name: variable["value"]
                    for name, variable in runtime.scopes[0].items()
                }
            )
        for scope in runtime.scopes[start:]:
            visible_variables.update(
                {
                    name: variable["value"]
                    for name, variable in scope.items()
                }
            )
        return visible_variables

    def _stop(
        self,
        runtime: Runtime,
        source_name: str,
        line_number: int,
        reason: str,
        exception_kind: str | None = None,
    ) -> None:
        depth = runtime.function_call_depth
        self._mode = "continue"
        self._last_depth = depth

        def evaluate(expression: str) -> Any:
            from .expressions import evaluate_expression

            return evaluate_expression(expression, runtime)

        def assign(name: str, value: Any) -> None:
            runtime.assign_var(name, value)

        def suspend_task(identifier: str) -> DebugTask:
            return self.suspend_task(runtime, identifier)

        def resume_task(identifier: str) -> DebugTask:
            return self.resume_task(runtime, identifier)

        def cancel_task(identifier: str) -> DebugTask:
            return self.cancel_task(runtime, identifier)

        event = DebugEvent(
            reason=reason,
            source_name=source_name,
            line_number=line_number,
            function_depth=depth,
            stack=tuple(
                DebugFrame(function, call_source, call_line)
                for function, call_source, call_line in runtime.call_stack
            ),
            variables=MappingProxyType(self._visible_variables(runtime)),
            evaluate=evaluate,
            assign=assign,
            exception_kind=exception_kind,
            tasks=self.list_tasks(runtime),
            suspend_task=suspend_task,
            resume_task=resume_task,
            cancel_task=cancel_task,
        )
        if self._event_sink is not None:
            self._event_sink(event)
        self._on_stop(event)

    @staticmethod
    def _same_source(breakpoint_source: str, source_name: str) -> bool:
        if breakpoint_source == source_name:
            return True
        try:
            return (
                Path(breakpoint_source).resolve()
                == Path(source_name).resolve()
            )
        except OSError:
            return False

    def on_line(
        self, runtime: Runtime, source_name: str, line_number: int
    ) -> None:
        depth = runtime.function_call_depth
        breakpoint_hit = False
        for key, condition in self._breakpoints.items():
            breakpoint_source, breakpoint_line = key
            if breakpoint_line != line_number:
                continue
            if breakpoint_source is not None and not self._same_source(
                breakpoint_source, source_name
            ):
                continue
            if condition:
                try:
                    from .expressions import evaluate_expression

                    if not evaluate_expression(condition, runtime):
                        continue
                except Exception:
                    continue
            breakpoint_hit = True
            break
        step_hit = (
            self._mode == "step_into"
            or (
                self._mode == "step_over"
                and depth <= self._target_depth
            )
            or (
                self._mode == "step_out"
                and depth < self._target_depth
            )
        )
        if not breakpoint_hit and not step_hit:
            return
        self._stop(
            runtime,
            source_name,
            line_number,
            "breakpoint" if breakpoint_hit else "step",
        )

    def on_exception(
        self,
        runtime: Runtime,
        error: BaseException,
        source_name: str,
        line_number: int,
    ) -> None:
        if self._exception_kinds is None:
            return
        from .error_values import kind_for_error

        kind = kind_for_error(error)
        if self._exception_kinds and kind.casefold() not in self._exception_kinds:
            return
        self._stop(runtime, source_name, line_number, "exception", kind)


def open_event_stream(
    path: str | Path, append: bool = False
) -> JsonEventSink:
    """Open a JSON-lines debug event stream for a CLI session."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    return JsonEventSink(destination.open(mode, encoding="utf-8"))
