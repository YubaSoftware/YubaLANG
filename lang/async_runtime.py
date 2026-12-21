"""Deterministic task, cancellation, channel, deadline, timer, and clock primitives."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
import time
from typing import Any, Callable


class CancellationError(RuntimeError):
    pass


class ChannelClosedError(RuntimeError):
    pass


class ChannelFullError(RuntimeError):
    pass


class ChannelEmptyError(RuntimeError):
    pass


class TaskGroupError(RuntimeError):
    def __init__(self, errors: list[BaseException]) -> None:
        super().__init__(f"{len(errors)} task(s) failed.")
        self.errors = errors


@dataclass
class VirtualClock:
    """A deterministic manually advanced clock for timers and tests.

    The object is callable so it can be passed as ``Runtime(clock=...)``.
    Time only moves when ``advance`` is called, either directly by a test or
    by the scheduler while resolving a timer task.
    """

    current: float = 0.0

    def __post_init__(self) -> None:
        value = float(self.current)
        if not math.isfinite(value):
            raise ValueError("Virtual clock time must be finite.")
        self.current = value

    def __call__(self) -> float:
        return self.current

    def advance(self, seconds: int | float) -> float:
        duration = float(seconds)
        if not math.isfinite(duration) or duration < 0:
            raise ValueError("Virtual clock advance must be finite and non-negative.")
        self.current += duration
        return self.current


@dataclass
class CancellationToken:
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True

    def check(self) -> None:
        if self.cancelled:
            raise CancellationError("Task cancelled.")


@dataclass
class Deadline:
    seconds: float
    clock: Callable[[], float] = time.monotonic
    started_at: float = field(init=False)

    def __post_init__(self) -> None:
        self.started_at = self.clock()

    def remaining(self) -> float:
        return max(0.0, self.seconds - (self.clock() - self.started_at))

    def expired(self) -> bool:
        return self.remaining() <= 0.0


@dataclass
class Channel:
    capacity: int | None
    values: deque[Any] = field(default_factory=deque)
    closed: bool = False

    def send(self, value: Any) -> None:
        if self.closed:
            raise ChannelClosedError("Channel is closed.")
        if self.capacity is not None and len(self.values) >= self.capacity:
            raise ChannelFullError("Channel is full.")
        self.values.append(value)

    def receive(self) -> Any:
        if self.values:
            return self.values.popleft()
        if self.closed:
            raise ChannelClosedError("Channel is closed.")
        raise ChannelEmptyError("Channel is empty.")

    def close(self) -> None:
        self.closed = True


@dataclass
class AsyncTask:
    value: Any = None
    error: BaseException | None = None
    cancelled: bool = False
    cancellation: CancellationToken | None = None
    group: TaskGroup | None = None
    state: str = "completed"
    awaited: bool = False
    source_name: str = ""
    line_number: int = 0
    scheduler: AsyncScheduler | None = field(
        default=None, repr=False, compare=False
    )
    name: str = ""
    task_id: int = 0
    suspended: bool = False
    pending: bool = False
    timer_deadline: float | None = None

    def status(self) -> str:
        if self.cancelled or (
            self.cancellation is not None and self.cancellation.cancelled
        ):
            return "cancelled"
        if self.pending:
            return "suspended" if self.suspended else "pending"
        return self.state

    def resolve(self) -> Any:
        scheduler = self.scheduler
        if scheduler is not None and scheduler.trace is not None:
            scheduler.trace("await", self)
        self.awaited = True
        if self.cancelled or (
            self.cancellation is not None and self.cancellation.cancelled
        ):
            self.cancelled = True
            self.pending = False
            if scheduler is not None:
                scheduler._drop_timer(self)
            raise CancellationError("Task cancelled.")
        if self.pending:
            if scheduler is None:
                raise RuntimeError("Pending task has no scheduler.")
            scheduler.wait_for(self)
            # wait_for completes the timer and validates cancellation.
            if self.cancelled:
                raise CancellationError("Task cancelled.")
        if self.error is not None:
            raise self.error
        return self.value

    def cancel(self) -> None:
        self.cancelled = True
        self.pending = False
        self.state = "cancelled"
        scheduler = self.scheduler
        if self.cancellation is not None:
            self.cancellation.cancel()
        if scheduler is not None:
            scheduler._drop_timer(self)
        if scheduler is not None and scheduler.trace is not None:
            scheduler.trace("cancel", self)

    def suspend(self) -> None:
        self.suspended = True

    def resume(self) -> None:
        self.suspended = False


@dataclass
class TaskGroup:
    mode: str = "failfast"
    tasks: list[AsyncTask] = field(default_factory=list)
    errors: list[BaseException] = field(default_factory=list)

    def add(self, task: AsyncTask) -> None:
        task.group = self
        self.tasks.append(task)

    def wait(self) -> list[Any]:
        values: list[Any] = []
        for task in self.tasks:
            try:
                values.append(task.resolve())
            except BaseException as error:
                self.errors.append(error)
                if self.mode == "failfast":
                    self.cancel()
                    raise error
        if self.errors:
            raise TaskGroupError(self.errors)
        return values

    def cancel(self) -> None:
        for task in self.tasks:
            task.cancel()


@dataclass
class AsyncScheduler:
    """Single-threaded deterministic FIFO scheduler with virtual-time timers.

    Ready tasks are queued in submission order. Pending timer tasks fire in
    ``(deadline, submission sequence)`` order. A timer with an equal deadline
    never overtakes an earlier submitted timer, and a fixed program therefore
    has a fixed task order.
    """

    queue: deque[AsyncTask] = field(default_factory=deque)
    trace: Callable[[str, Any], None] | None = field(
        default=None, repr=False, compare=False
    )
    timers: list[tuple[float, int, AsyncTask]] = field(
        default_factory=list, repr=False, compare=False
    )
    sequence: int = 0
    next_task_id: int = 1
    clock: Callable[[], float] = field(
        default=time.time, repr=False, compare=False
    )
    virtual_clock: VirtualClock | None = field(
        default=None, repr=False, compare=False
    )

    def now(self) -> float:
        return self.clock()

    def _assign_identity(self, task: AsyncTask) -> None:
        task.scheduler = self
        if task.task_id == 0:
            task.task_id = self.next_task_id
            self.next_task_id += 1

    def trace_event(self, action: str, payload: Any) -> None:
        trace = self.trace
        if trace is not None:
            trace(action, payload)

    def submit(self, task: AsyncTask) -> AsyncTask:
        self._assign_identity(task)
        self.queue.append(task)
        trace = self.trace
        if trace is not None:
            trace("submit", task)
        return task

    def schedule_timer(self, task: AsyncTask, delay: float) -> AsyncTask:
        duration = float(delay)
        if not math.isfinite(duration) or duration < 0:
            raise ValueError("Timer delay must be finite and non-negative.")
        self._assign_identity(task)
        if task.cancelled or task.cancellation is not None and task.cancellation.cancelled:
            task.state = "cancelled"
            return task
        self.sequence += 1
        deadline = self.now() + duration
        task.pending = True
        task.state = "pending"
        task.timer_deadline = deadline
        self.timers.append((deadline, self.sequence, task))
        trace = self.trace
        if trace is not None:
            trace("timer", task)
        return task

    def _drop_timer(self, task: AsyncTask) -> None:
        if task.timer_deadline is None and not task.pending:
            return
        task.pending = False
        task.timer_deadline = None
        self.timers = [
            item for item in self.timers if item[2] is not task
        ]

    def _next_runnable_timer(self) -> tuple[float, int, AsyncTask] | None:
        self.timers = [
            item
            for item in self.timers
            if item[2].pending
            and not item[2].cancelled
            and not (
                item[2].cancellation is not None
                and item[2].cancellation.cancelled
            )
        ]
        runnable = [item for item in self.timers if not item[2].suspended]
        if not runnable:
            return None
        item = min(runnable, key=lambda entry: (entry[0], entry[1]))
        self.timers.remove(item)
        return item

    def _advance_to(self, deadline: float) -> None:
        delta = deadline - self.now()
        if delta <= 0:
            return
        if self.virtual_clock is not None:
            self.virtual_clock.advance(delta)
        else:
            time.sleep(delta)

    def _complete_timer(self, task: AsyncTask) -> None:
        task.pending = False
        task.timer_deadline = None
        task.value = None
        task.error = None
        task.state = "completed"
        if self.trace is not None:
            self.trace("timer_fire", task)

    def wait_for(self, task: AsyncTask) -> None:
        """Advance the clock until ``task`` fires, deterministically."""
        while task.pending:
            if task.cancelled or (
                task.cancellation is not None and task.cancellation.cancelled
            ):
                task.cancel()
                raise CancellationError("Task cancelled.")
            if task.suspended:
                raise RuntimeError(
                    f"Task #{task.task_id} is suspended; resume it before awaiting."
                )
            item = self._next_runnable_timer()
            if item is None:
                raise RuntimeError(
                    "No runnable timer can complete the awaited task; "
                    "a suspended timer may be blocking it."
                )
            deadline, _sequence, timer_task = item
            self._advance_to(deadline)
            if timer_task.pending:
                self._complete_timer(timer_task)

    def run_pending(self, limit: int | None = None) -> list[AsyncTask]:
        """Fire runnable timers in deterministic order and return them."""
        fired: list[AsyncTask] = []
        while limit is None or len(fired) < limit:
            item = self._next_runnable_timer()
            if item is None:
                break
            deadline, _sequence, task = item
            self._advance_to(deadline)
            if task.pending:
                self._complete_timer(task)
                fired.append(task)
        return fired

    def drain(self) -> list[AsyncTask]:
        tasks = list(self.queue)
        self.queue.clear()
        if tasks:
            trace = self.trace
            if trace is not None:
                trace("drain", tasks)
        return tasks
