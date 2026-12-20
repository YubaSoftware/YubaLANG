"""Deterministic task, cancellation, channel, and deadline primitives."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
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

    def resolve(self) -> Any:
        self.awaited = True
        if self.cancelled or (
            self.cancellation is not None and self.cancellation.cancelled
        ):
            raise CancellationError("Task cancelled.")
        if self.error is not None:
            raise self.error
        return self.value

    def cancel(self) -> None:
        self.cancelled = True
        if self.cancellation is not None:
            self.cancellation.cancel()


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
    """FIFO scheduler; eager tasks are submitted in fixed creation order."""

    queue: deque[AsyncTask] = field(default_factory=deque)

    def submit(self, task: AsyncTask) -> AsyncTask:
        self.queue.append(task)
        return task

    def drain(self) -> list[AsyncTask]:
        tasks = list(self.queue)
        self.queue.clear()
        return tasks
