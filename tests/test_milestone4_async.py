import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from lang.interpreter import Runtime, execute_lines, run_file
from lang.formatter import format_source
from lang.lsp import analyze_document
from lang.runtime import AsyncTask
from lang.async_runtime import (
    CancellationError,
    ChannelFullError,
    TaskGroupError,
)
from lang.typecheck import check_types_detailed


class Milestone4AsyncTests(unittest.TestCase):
    def execute(self, source: str, runtime: Runtime | None = None) -> Runtime:
        runtime = runtime or Runtime()
        execute_lines(
            source.strip().splitlines(),
            runtime,
            source_name="milestone4.yl",
        )
        return runtime

    def test_async_function_and_await_resolve_eager_task(self) -> None:
        runtime = self.execute(
            """
            async func define add_one value:int -> int
                return value + 1
            endfunc
            async func define caller -> int
                func call add_one 2 -> task
                define var result:int = await task
                return result
            endfunc
            async func define root -> int
                func call caller -> caller_task
                define var answer:int = await caller_task
                return answer
            endfunc
            func call root -> task
            """
        )

        task = runtime.require_var("task")["value"]
        self.assertIsInstance(task, AsyncTask)
        self.assertEqual(task.resolve(), 3)

    def test_await_outside_async_function_is_rejected(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit):
            self.execute(
                """
                define var task:int = 1
                define var answer:int = await task
                """
            )
        self.assertIn("await requires an async function context", output.getvalue())

    def test_async_function_error_is_raised_at_await(self) -> None:
        runtime = self.execute(
            """
            async func define fail -> int
                return "bad"
            endfunc
            async func define await_failure -> int
                func call fail -> task
                define var answer:int = await task
                return answer
            endfunc
            func call await_failure -> task
            """,
            Runtime(in_test=True),
        )

        task = runtime.require_var("task")["value"]
        self.assertIsInstance(task, AsyncTask)
        with self.assertRaises(TypeError):
            task.resolve()

    def test_checker_accepts_async_await_and_rejects_sync_await(self) -> None:
        valid = check_types_detailed(
            [
                "async func define get_value -> int",
                "    return 1",
                "endfunc",
                "async func define caller -> int",
                "    func call get_value -> task",
                "    define var answer:int = await task",
                "    return answer",
                "endfunc",
            ]
        )
        invalid = check_types_detailed(
            [
                "define var task:int = 1",
                "define var answer:int = await task",
            ]
        )

        self.assertEqual(valid, [])
        self.assertIn("await requires an async function context", invalid[0].message)

    def test_checker_diagnoses_blocking_call_in_async_function(self) -> None:
        diagnostics = check_types_detailed(
            [
                "async func define blocked",
                "    wait 1",
                "endfunc",
            ]
        )

        self.assertEqual(
            diagnostics[0].code,
            "blocking-call-in-async",
        )

    def test_checker_diagnoses_blocking_stdlib_calls_through_aliases(self) -> None:
        diagnostics = check_types_detailed(
            [
                "import std.fs as files",
                "import std.process as proc",
                "import std.http",
                "import std.socket as sock",
                "import std.time as clock",
                "async func define blocked",
                '    func call files.read_text "data.txt" -> task',
                '    func call files.write_text_async "data.txt" "ok" -> async_task',
                '    func call proc.run command -> run_task',
                '    func call std.http.request url -> fetch_task',
                '    func call sock.listen "127.0.0.1" 0 -> listener',
                '    func call clock.sleep 5 -> slept',
                '    func call clock.sleep_async 5 -> timer',
                "endfunc",
                "func define synchronous",
                '    func call files.read_text "data.txt" -> task',
                "endfunc",
            ]
        )

        blocking = [
            item.line
            for item in diagnostics
            if item.code == "blocking-call-in-async"
        ]
        self.assertEqual(blocking, [6, 8, 9, 10, 11])
        self.assertTrue(
            all(item.severity == "warning" for item in diagnostics)
        )

    def test_formatter_and_lsp_accept_async_syntax(self) -> None:
        source = (
            "async func define get_value -> int\n"
            "    return 1\n"
            "endfunc\n"
        )

        self.assertEqual(format_source(source), source)
        self.assertEqual(analyze_document(source), [])

    def test_spawn_cancellation_and_scheduler_order(self) -> None:
        runtime = self.execute(
            """
            async func define value item:int -> int
                return item
            endfunc
            spawn value 1 -> first
            spawn value 2 -> second
            cancel first
            """
        )

        first = runtime.require_var("first")["value"]
        second = runtime.require_var("second")["value"]
        self.assertIsInstance(first, AsyncTask)
        self.assertIsInstance(second, AsyncTask)
        self.assertEqual(runtime.async_scheduler.drain(), [first, second])
        with self.assertRaises(CancellationError):
            first.resolve()
        self.assertEqual(second.resolve(), 2)

    def test_channels_bounded_backpressure_and_select(self) -> None:
        runtime = self.execute(
            """
            channel create bounded 1 -> channel
            channel send channel 1
            """
        )

        channel = runtime.require_var("channel")["value"]
        with self.assertRaises(ChannelFullError):
            self.execute("channel send channel 2", runtime)
        self.assertEqual(channel.receive(), 1)

    def test_task_group_wait_and_aggregate_errors(self) -> None:
        runtime = self.execute(
            """
            async func define add_one value:int -> int
                return value + 1
            endfunc
            task group create aggregate -> group
            task group spawn group add_one 1 -> first
            task group spawn group add_one 2 -> second
            task group wait group -> values
            """
        )

        self.assertEqual(runtime.require_var("values")["value"], [2, 3])

        failing = Runtime(in_test=True)
        with self.assertRaises(TaskGroupError):
            self.execute(
                """
                async func define fail -> int
                    return "bad"
                endfunc
                task group create aggregate -> group
                task group spawn group fail -> first
                task group spawn group fail -> second
                task group wait group -> values
                """,
                failing,
            )

    def test_failfast_group_cancels_remaining_tasks(self) -> None:
        failing = Runtime(in_test=True)
        with self.assertRaises(TypeError):
            self.execute(
                """
                async func define fail -> int
                    return "bad"
                endfunc
                async func define okay -> int
                    return 1
                endfunc
                task group create failfast -> group
                task group spawn group fail -> failed
                task group spawn group okay -> completed
                task group wait group -> values
                """,
                failing,
            )

        failed = failing.require_var("failed")["value"]
        completed = failing.require_var("completed")["value"]
        self.assertTrue(failed.cancelled)
        self.assertTrue(completed.cancelled)

    def test_deadline_and_select_timeout(self) -> None:
        runtime = self.execute(
            """
            channel create unbounded -> channel
            deadline create 1 -> deadline
            deadline remaining deadline -> remaining
            select channel channel timeout 0 -> selected
            """
        )

        self.assertGreaterEqual(
            runtime.require_var("remaining")["value"], 0.0
        )
        self.assertEqual(
            runtime.require_var("selected")["value"]["kind"], "timeout"
        )

    def test_cancellation_token_and_select_cancellation(self) -> None:
        runtime = self.execute(
            """
            cancel create -> token
            cancel token
            cancel is_cancelled token -> cancelled
            channel create unbounded -> channel
            select channel channel cancel token -> selected
            """
        )

        self.assertTrue(runtime.require_var("cancelled")["value"])
        self.assertEqual(
            runtime.require_var("selected")["value"]["kind"],
            "cancelled",
        )

    def test_timeout_value_and_unhandled_failure_policy(self) -> None:
        runtime = self.execute(
            """
            timeout create 1 -> timeout
            timeout expired timeout -> expired
            """
        )
        self.assertFalse(runtime.require_var("expired")["value"])

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "failure.yl"
            source.write_text(
                "async func define fail -> int\n"
                '    return "bad"\n'
                "endfunc\n"
                "func call fail -> task\n",
                encoding="utf-8",
            )
            with self.assertRaises(TypeError):
                run_file(str(source), runtime=Runtime(in_test=True))


if __name__ == "__main__":
    unittest.main()
