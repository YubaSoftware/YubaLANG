"""Interactive command frontend for the host-side debugger hooks."""

from dataclasses import dataclass, field
from typing import Callable

from .debugger import DebugEvent, DebugTask, Debugger


class DebuggerExit(Exception):
    """Raised when the user ends an interactive debug session."""


_HELP = {
    "break [source:]line [if expr]": "Set a breakpoint, optionally conditional.",
    "delete [source:]line": "Remove a breakpoint; with no argument, clear all.",
    "condition [source:]line expr": "Set a breakpoint condition.",
    "breakpoints": "List registered breakpoints.",
    "continue (c)": "Run until the next breakpoint or the end of the program.",
    "step (s)": "Step into the next executed statement.",
    "next (n)": "Step over the next statement.",
    "finish (f)": "Run until the current function returns.",
    "stack (bt)": "Show the call stack.",
    "vars": "Show locally visible variables.",
    "watch expr": "Add an expression to the watch list.",
    "unwatch expr|index": "Remove a watch expression.",
    "watches": "Show watch expressions and their values.",
    "eval expr": "Evaluate an expression in the stopped frame.",
    "exception [kind|off]": "Stop when an exception is raised.",
    "tasks": "List async tasks with ids, names, states, and locations.",
    "suspend <id|name>": "Suspend a pending or timed async task.",
    "resume <id|name>": "Resume a suspended async task.",
    "cancel <id|name>": "Request cancellation of an async task.",
    "list [line]": "Show source around the current or requested line.",
    "quit (q)": "End the debug session without running the rest of the program.",
    "help (h)": "Show this command list.",
}


@dataclass
class DebuggerFrontend:
    """Drive a ``Debugger`` through a small interactive command loop.

    ``input_fn`` receives a prompt and returns one command line. Inject a
    different function for tests or editor integrations. ``output_fn``
    receives every line printed by the frontend so hosts can direct the
    debugger UI somewhere other than the program's standard output.
    """

    debugger: Debugger
    input_fn: Callable[[str], str] = input
    output_fn: Callable[[str], None] = print
    source_loader: Callable[[str], list[str] | None] | None = None
    event: DebugEvent | None = field(default=None, init=False)
    watches: list[str] = field(default_factory=list, init=False)
    tasks: list[DebugTask] = field(default_factory=list, init=False)

    def on_stop(self, event: DebugEvent) -> None:
        """Handle one debugger stop and return after choosing the next action."""
        self.event = event
        self.tasks = list(event.tasks)
        self.output_fn(
            f"Stopped at {event.source_name}:{event.line_number} "
            f"({event.reason}, depth {event.function_depth})"
        )
        if event.exception_kind:
            self.output_fn(f"Exception kind: {event.exception_kind}")
        self._show_watches()
        while True:
            try:
                command = self.input_fn("(yuda) ").strip()
            except EOFError:
                self.debugger.continue_execution()
                return
            action = self._handle_command(command)
            if action is not None:
                action()
                return

    def _handle_command(self, command: str) -> Callable[[], None] | None:
        if not command:
            return self.debugger.step_into
        name, _, argument = command.partition(" ")
        argument = argument.strip()
        name = name.lower()

        if name in ("help", "h", "?"):
            self._show_help()
        elif name in ("continue", "c"):
            return self.debugger.continue_execution
        elif name in ("step", "s"):
            return self.debugger.step_into
        elif name in ("next", "n"):
            return self.debugger.step_over
        elif name in ("finish", "f"):
            return self.debugger.step_out
        elif name in ("quit", "q"):
            raise DebuggerExit()
        elif name in ("stack", "bt", "where"):
            self._show_stack()
        elif name in ("vars", "variables", "p"):
            self._show_variables()
        elif name in ("list", "l"):
            self._show_source(argument)
        elif name in ("break", "b"):
            self._add_breakpoint(argument)
        elif name == "condition":
            self._set_condition(argument)
        elif name == "watch":
            self._add_watch(argument)
        elif name == "unwatch":
            self._remove_watch(argument)
        elif name in ("watches", "watchlist"):
            self._show_watches()
        elif name in ("eval", "evaluate"):
            self._evaluate(argument)
        elif name in ("exception", "catch"):
            self._set_exception_breakpoint(argument)
        elif name == "tasks":
            self._show_tasks()
        elif name in ("suspend", "resume", "cancel"):
            self._change_task(name, argument)
        elif name in ("delete", "d"):
            self._remove_breakpoint(argument)
        elif name in ("breakpoints", "bl"):
            self._show_breakpoints()
        else:
            self.output_fn(
                f"Unknown debugger command '{name}'. Type 'help' for commands."
            )
        return None

    def _show_help(self) -> None:
        for command, description in _HELP.items():
            self.output_fn(f"  {command:<24} {description}")

    def _show_stack(self) -> None:
        if self.event is None:
            return
        for frame in self.event.stack:
            self.output_fn(
                f"  {frame.function} at {frame.source_name}:{frame.line_number}"
            )
        self.output_fn(
            f"  <current> at {self.event.source_name}:{self.event.line_number}"
        )

    def _show_variables(self) -> None:
        if self.event is None:
            return
        if not self.event.variables:
            self.output_fn("  (no visible variables)")
            return
        for name in sorted(self.event.variables):
            self.output_fn(f"  {name} = {self.event.variables[name]!r}")

    def _show_source(self, argument: str) -> None:
        if self.event is None:
            return
        source_name = self.event.source_name
        line_number = self.event.line_number
        parsed = self._parse_location(argument)
        if parsed is not None and parsed[0] is not None:
            source_name = parsed[0]
        if parsed is not None:
            line_number = parsed[1]
        lines = None
        if self.source_loader is not None:
            lines = self.source_loader(source_name)
        if lines is None:
            self.output_fn(f"  Source is not available for {source_name}.")
            return
        start = max(1, line_number - 2)
        end = min(len(lines), line_number + 2)
        for current in range(start, end + 1):
            marker = ">" if current == line_number else " "
            self.output_fn(f"{marker} {current:>4} {lines[current - 1].rstrip()}")

    def _add_breakpoint(self, argument: str) -> None:
        if self.event is None:
            return
        location = argument
        condition = None
        marker = " if "
        if marker in f" {argument} ":
            location, _, condition = argument.partition(" if ")
            condition = condition.strip() or None
        parsed = self._parse_location(location.strip())
        if parsed is None:
            self.output_fn("Usage: break [source:]line [if expression]")
            return
        source_name, line_number = parsed
        if source_name is None:
            source_name = self.event.source_name
        self.debugger.add_breakpoint(line_number, source_name, condition)
        suffix = f" if {condition}" if condition else ""
        self.output_fn(f"Breakpoint set at {source_name}:{line_number}{suffix}")

    def _set_condition(self, argument: str) -> None:
        if self.event is None:
            return
        location, _, condition = argument.partition(" ")
        parsed = self._parse_location(location)
        if parsed is None or not condition.strip():
            self.output_fn("Usage: condition [source:]line expression")
            return
        source_name, line_number = parsed
        if source_name is None:
            source_name = self.event.source_name
        try:
            self.debugger.set_breakpoint_condition(
                line_number, condition.strip(), source_name
            )
        except ValueError as error:
            self.output_fn(str(error))
            return
        self.output_fn(
            f"Condition for {source_name}:{line_number} set to {condition.strip()}"
        )

    def _add_watch(self, argument: str) -> None:
        expression = argument.strip()
        if not expression:
            self.output_fn("Usage: watch expression")
            return
        if expression in self.watches:
            self.output_fn(f"Already watching {expression}")
            return
        self.watches.append(expression)
        self.output_fn(f"Watching {expression}")

    def _remove_watch(self, argument: str) -> None:
        target = argument.strip()
        if not target:
            self.output_fn("Usage: unwatch expression|index")
            return
        if target.isdigit():
            index = int(target)
            if 1 <= index <= len(self.watches):
                removed = self.watches.pop(index - 1)
                self.output_fn(f"Stopped watching {removed}")
                return
        if target in self.watches:
            self.watches.remove(target)
            self.output_fn(f"Stopped watching {target}")
            return
        self.output_fn(f"Not watching {target}")

    def _show_watches(self) -> None:
        if not self.watches:
            return
        for expression in self.watches:
            self.output_fn(f"  watch {expression} = {self._evaluate_value(expression)}")

    def _evaluate_value(self, expression: str) -> str:
        if self.event is None or self.event.evaluate is None:
            return "<unavailable>"
        try:
            return repr(self.event.evaluate(expression))
        except Exception as error:  # debugger evaluation reports user errors
            return f"<error: {error}>"

    def _evaluate(self, argument: str) -> None:
        expression = argument.strip()
        if not expression:
            self.output_fn("Usage: eval expression")
            return
        self.output_fn(self._evaluate_value(expression))

    def _show_tasks(self) -> None:
        if self.event is None:
            return
        if not self.tasks:
            self.output_fn("No async tasks.")
            return
        for task in self.tasks:
            label = task.name or "<anonymous>"
            location = (
                f" at {task.source_name}:{task.line_number}"
                if task.source_name else ""
            )
            self.output_fn(
                f"  #{task.task_id} {label} [{task.status}]{location}"
            )

    def _change_task(self, action: str, argument: str) -> None:
        if self.event is None:
            return
        target = argument.strip()
        if not target:
            self.output_fn(f"Usage: {action} <id|name>")
            return
        callback = getattr(self.event, f"{action}_task", None)
        if callback is None:
            self.output_fn("Task control is not available.")
            return
        try:
            task = callback(target)
        except ValueError as error:
            self.output_fn(str(error))
            return
        self.tasks = [
            task if existing.task_id == task.task_id else existing
            for existing in self.tasks
        ]
        label = task.name or "<anonymous>"
        self.output_fn(
            f"Task #{task.task_id} {label} is now {task.status}."
        )

    def _set_exception_breakpoint(self, argument: str) -> None:
        target = argument.strip()
        if target.casefold() in ("off", "none", "clear"):
            self.debugger.clear_exception_breakpoints()
            self.output_fn("Exception breakpoints disabled.")
            return
        self.debugger.break_on_exception(target or None)
        label = target or "any exception"
        self.output_fn(f"Stopping on {label}.")

    def _remove_breakpoint(self, argument: str) -> None:
        if not argument:
            self.debugger.clear_breakpoints()
            self.output_fn("All breakpoints cleared.")
            return
        parsed = self._parse_location(argument)
        if parsed is None:
            self.output_fn("Usage: delete [source:]line")
            return
        source_name, line_number = parsed
        if source_name is None and self.event is not None:
            source_name = self.event.source_name
        if self.debugger.remove_breakpoint(line_number, source_name):
            self.output_fn(
                f"Breakpoint removed at {source_name or '<current>'}:{line_number}"
            )
        else:
            self.output_fn(f"No breakpoint at {source_name or '<current>'}:{line_number}.")

    def _show_breakpoints(self) -> None:
        breakpoints = self.debugger.breakpoints
        if not breakpoints:
            self.output_fn("No breakpoints.")
            return
        for source_name, line_number in breakpoints:
            condition = self.debugger.breakpoint_condition(line_number, source_name)
            suffix = f" if {condition}" if condition else ""
            self.output_fn(
                f"  {source_name or '<all files>'}:{line_number}{suffix}"
            )

    def _parse_location(self, argument: str) -> tuple[str | None, int] | None:
        if not argument:
            return None
        source_name: str | None = None
        line_source = argument
        if ":" in argument:
            candidate, _, remainder = argument.rpartition(":")
            if candidate and remainder:
                source_name, line_source = candidate, remainder
        try:
            line_number = int(line_source)
        except ValueError:
            return None
        if line_number < 1:
            return None
        return source_name, line_number
