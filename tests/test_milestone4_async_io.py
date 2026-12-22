import contextlib
import http.server
import io
import json
import random
import threading
import time
import unittest
from pathlib import Path
import tempfile

from lang.async_runtime import (
    CancellationError,
    CancellationToken,
    TaskGroupError,
    VirtualClock,
)
from lang.async_io import StreamingBody, TcpListener, TcpStream
from lang.error_values import StdLibError
from lang.interpreter import Runtime, execute_lines
from lang.standard_library import standard_module_functions


class VirtualClockAndSchedulerTests(unittest.TestCase):
    def execute(self, source: str, runtime: Runtime | None = None) -> Runtime:
        runtime = runtime or Runtime()
        execute_lines(
            source.strip().splitlines(),
            runtime,
            source_name="milestone4-io.yl",
        )
        return runtime

    def test_timers_fire_in_deadline_then_submission_order(self) -> None:
        clock = VirtualClock()
        clock.advance(1.0)
        runtime = Runtime(clock=clock)
        self.execute(
            """
            import std.time as time
            func call time.now -> started
            func call time.sleep_async 5 -> first
            func call time.sleep_async 5 -> second
            func call time.sleep_async 2 -> early
            func call time.sleep_async 0 -> immediate
            """,
            runtime,
        )

        self.assertEqual(runtime.require_var("started")["value"], 1.0)
        first = runtime.require_var("first")["value"]
        second = runtime.require_var("second")["value"]
        early = runtime.require_var("early")["value"]
        immediate = runtime.require_var("immediate")["value"]
        self.assertEqual(
            runtime.async_scheduler.run_pending(),
            [immediate, early, first, second],
        )
        self.assertEqual(clock.current, 6.0)
        self.assertEqual(first.status(), "completed")
        self.assertEqual(second.timer_deadline, None)

    def test_await_timer_advances_virtual_clock_without_blocking(self) -> None:
        clock = VirtualClock()
        runtime = Runtime(clock=clock)
        started = time.monotonic()
        self.execute(
            """
            import std.time as time
            async func define wait_for task
                return await task
            endfunc
            func call time.sleep_async 3 -> timer
            func call wait_for timer -> waiter
            """,
            runtime,
        )
        elapsed = time.monotonic() - started

        waiter = runtime.require_var("waiter")["value"]
        self.assertIsNone(waiter.resolve())
        self.assertEqual(waiter.name, "wait_for")
        self.assertLess(elapsed, 1.0)
        self.assertEqual(clock.current, 3.0)

    def test_virtual_clock_sleep_advance_and_suspended_timers(self) -> None:
        clock = VirtualClock()
        runtime = Runtime(clock=clock)
        self.execute(
            """
            import std.time as time
            func call time.sleep_async 3 -> slow
            func call time.sleep_async 3 -> slow_second
            func call time.sleep_async 1 -> first
            """,
            runtime,
        )
        slow = runtime.require_var("slow")["value"]
        first = runtime.require_var("first")["value"]
        slow.suspend()
        self.assertEqual(slow.status(), "suspended")
        with self.assertRaises(RuntimeError):
            slow.resolve()
        fired = runtime.async_scheduler.run_pending()
        self.assertIn(first, fired)
        self.assertNotIn(slow, fired)
        self.assertEqual(clock.current, 3.0)
        slow.resume()
        self.assertEqual(slow.resolve(), None)
        self.assertEqual(clock.current, 3.0)

        advanced = self.execute(
            """
            import std.time as time
            func call time.advance 2 -> moment
            """,
            runtime,
        )
        self.assertEqual(advanced.require_var("moment")["value"], 5.0)
        self.assertEqual(
            runtime.require_var("slow_second")["value"].status(), "completed"
        )

        without_clock = Runtime()
        with self.assertRaises(SystemExit):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.execute(
                    """
                    import std.time as time
                    func call time.advance 1 -> moment
                    """,
                    without_clock,
                )
        self.assertIn("VirtualClock", output.getvalue())

    def test_real_sleep_interrupts_on_deadline_and_cancellation(self) -> None:
        runtime = Runtime()
        runtime.set_timeout(0.05)
        started = time.monotonic()
        with self.assertRaises(TimeoutError) as raised:
            runtime.sleep(5)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIn("Runtime timed out", str(raised.exception))
        self.assertIn("tasks=", str(raised.exception))

        token = CancellationToken()
        timer = threading.Timer(0.05, token.cancel)
        timer.start()
        try:
            started = time.monotonic()
            with self.assertRaises(CancellationError):
                Runtime().sleep(5, token)
            self.assertLess(time.monotonic() - started, 1.0)
        finally:
            timer.cancel()

    def test_fixed_fifo_scheduler_order_and_identity(self) -> None:
        runtime = Runtime()
        self.execute(
            """
            define var order: list = []
            async func define record value:int -> int
                list append order value
                return value
            endfunc
            spawn record 1 -> first
            spawn record 2 -> second
            spawn record 3 -> third
            """,
            runtime,
        )
        first = runtime.require_var("first")["value"]
        second = runtime.require_var("second")["value"]
        third = runtime.require_var("third")["value"]
        self.assertEqual([first.task_id, second.task_id, third.task_id], [1, 2, 3])
        self.assertEqual(runtime.async_scheduler.drain(), [first, second, third])
        self.assertEqual(runtime.require_var("order")["value"], [1, 2, 3])
        self.assertEqual([first.resolve(), second.resolve(), third.resolve()], [1, 2, 3])


class AsyncFilesystemAndProcessTests(unittest.TestCase):
    def test_every_filesystem_sync_function_has_an_async_variant(self) -> None:
        runtime = Runtime()
        functions = standard_module_functions(
            "std.fs", time.time, random.Random(), [], runtime
        )
        sync_names = [
            name for name in functions
            if not name.endswith("_async")
        ]
        self.assertGreaterEqual(len(sync_names), 16)
        for name in sync_names:
            self.assertIn(f"{name}_async", functions)

        process_functions = standard_module_functions(
            "std.process", time.time, random.Random(), [], runtime
        )
        self.assertIn("run_async", process_functions)

        socket_functions = standard_module_functions(
            "std.socket", time.time, random.Random(), [], runtime
        )
        for name in (
            "connect", "listen", "accept", "send", "receive", "close",
        ):
            self.assertIn(name, socket_functions)
            self.assertIn(f"{name}_async", socket_functions)

    def test_filesystem_async_variants_round_trip_and_capture_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = Runtime(in_test=True)
            execute_lines(["import std.fs as fs"], runtime, "fs.yl")
            fs = {
                key.removeprefix("std.fs."): value
                for key, value in runtime.native_functions.items()
                if key.startswith("std.fs.")
            }
            folder = root / "folder"
            text_file = folder / "sample.txt"
            bytes_file = folder / "data.bin"

            made = fs["mkdir_async"](str(folder), parents=True, exist_ok=True)
            self.assertIsNone(made.resolve())
            self.assertIsNone(
                fs["write_text_async"](str(text_file), "hello").resolve()
            )
            self.assertEqual(
                fs["read_text_async"](str(text_file)).resolve(), "hello"
            )
            self.assertTrue(fs["exists_async"](str(text_file)).resolve())
            self.assertTrue(fs["is_file_async"](str(text_file)).resolve())
            self.assertTrue(fs["is_dir_async"](str(folder)).resolve())
            self.assertEqual(fs["size_async"](str(text_file)).resolve(), 5)
            self.assertIsInstance(
                fs["modified_async"](str(text_file)).resolve(), float
            )
            self.assertIn(
                "sample.txt", fs["list_dir_async"](str(folder)).resolve()
            )
            listings = fs["list_files_async"](
                str(folder), "*.txt", recursive=False
            ).resolve()
            self.assertEqual(len(listings), 1)
            self.assertTrue(listings[0].endswith("sample.txt"))
            expanded = fs["expand_async"](
                str(folder / "*.txt")
            ).resolve()
            self.assertTrue(any(item.endswith("sample.txt") for item in expanded))

            self.assertIsNone(
                fs["atomic_write_text_async"](str(text_file), "world").resolve()
            )
            self.assertEqual(
                fs["read_text_async"](str(text_file)).resolve(), "world"
            )
            self.assertIsNone(
                fs["write_bytes_async"](str(bytes_file), b"\x00\x01").resolve()
            )
            self.assertEqual(
                fs["read_bytes_async"](str(bytes_file)).resolve(), b"\x00\x01"
            )
            self.assertIsNone(
                fs["atomic_write_bytes_async"](
                    str(bytes_file), b"\x02"
                ).resolve()
            )
            self.assertEqual(
                fs["read_bytes_async"](str(bytes_file)).resolve(), b"\x02"
            )
            moved = folder / "moved.bin"
            self.assertIsNone(
                fs["replace_async"](str(bytes_file), str(moved)).resolve()
            )
            self.assertTrue(moved.is_file())
            self.assertIsNone(fs["remove_file_async"](str(moved)).resolve())
            self.assertFalse(moved.exists())

            missing = fs["read_text_async"](str(root / "missing.txt"))
            self.assertIsNotNone(missing.error)
            with self.assertRaises(FileNotFoundError):
                missing.resolve()

    def test_filesystem_and_process_async_functions_in_language(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "language.txt"
            command = [
                __import__("sys").executable,
                "-c",
                "print('process-ok')",
            ]
            runtime = Runtime(in_test=True)
            execute_lines(
                f"""
                import std.fs as fs
                import std.process as process
                async func define persist -> string
                    func call fs.write_text_async {json.dumps(str(target))} "saved" -> write_task
                    define var wrote: none = await write_task
                    func call fs.read_text_async {json.dumps(str(target))} -> read_task
                    define var content: string = await read_task
                    return content
                endfunc
                async func define run_process -> dict
                    func call process.run_async command_value -> run_task
                    define var result: dict = await run_task
                    return result
                endfunc
                define var command_value: list = {json.dumps(command)}
                func call persist -> persist_task
                func call run_process -> process_task
                """.strip().splitlines(),
                runtime,
                "async-stdlib.yl",
            )
            self.assertEqual(
                runtime.require_var("persist_task")["value"].resolve(), "saved"
            )
            result = runtime.require_var("process_task")["value"].resolve()
            self.assertEqual(result["exit_code"], 0)
            self.assertIn(result["stdout"], (b"process-ok\n", b"process-ok\r\n"))

            failed = runtime.native_functions["std.process.run_async"](
                [str(root / "missing-executable")]
            )
            self.assertIsNotNone(failed.error)
            with self.assertRaises(OSError):
                failed.resolve()


class AsyncHttpTests(unittest.TestCase):
    @contextlib.contextmanager
    def http_server(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/hello":
                    body = b"hello world"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("X-Test", "yes")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/large":
                    body = b"x" * 32
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/chunks":
                    body = b"abcdefghij"
                    self.send_response(200)
                    self.send_header("X-Test", "chunked")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    body = b"missing"
                    self.send_response(404)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                payload = self.command.encode("ascii") + b":" + body
                self.send_response(201)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

    def test_request_async_returns_response_and_captures_errors(self) -> None:
        with self.http_server() as base:
            runtime = Runtime(in_test=True)
            execute_lines(
                f"""
                import std.http as http
                define var base_url: string = {json.dumps(base + "/hello")}
                async func define fetch -> dict
                    func call http.request_async base_url -> request_task
                    define var response: dict = await request_task
                    return response
                endfunc
                async func define post_echo -> dict
                    func call http.request_async payload_url "POST" "body" -> request_task
                    define var response: dict = await request_task
                    return response
                endfunc
                async func define bad_request -> dict
                    func call http.request_async "not-a-url" -> request_task
                    define var response: dict = await request_task
                    return response
                endfunc
                define var payload_url: string = {json.dumps(base + "/echo")}
                func call fetch -> fetch_task
                func call post_echo -> post_task
                func call bad_request -> bad_task
                """.strip().splitlines(),
                runtime,
                "async-http.yl",
            )
            response = runtime.require_var("fetch_task")["value"].resolve()
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["body"], b"hello world")
            self.assertEqual(response["headers"].get("X-Test"), "yes")

            posted = runtime.require_var("post_task")["value"].resolve()
            self.assertEqual(posted["status"], 201)
            self.assertEqual(posted["body"], b"POST:body")

            bad = runtime.require_var("bad_task")["value"]
            self.assertIsNotNone(bad.error)
            with self.assertRaises(ValueError):
                bad.resolve()

    def test_streaming_http_bounded_chunks_limits_and_idempotent_close(self) -> None:
        with self.http_server() as base:
            url = base + "/chunks"
            runtime = Runtime(in_test=True)
            execute_lines(
                f"""
                import std.http as http
                async func define open_stream
                    func call http.open_stream_async {json.dumps(url)} chunk_size=4 max_bytes=10 -> task
                    return await task
                endfunc
                func call open_stream -> stream_task
                """.strip().splitlines(),
                runtime,
                "stream.yl",
            )
            body = runtime.require_var("stream_task")["value"].resolve()
            self.assertIsInstance(body, StreamingBody)
            self.assertTrue(any(resource is body for resource in runtime.resources))
            self.assertEqual(runtime.native_functions["std.http.stream_status"](body), 200)
            self.assertEqual(
                runtime.native_functions["std.http.stream_headers"](body)["X-Test"],
                "chunked",
            )

            runtime.define_var("stream_body", "StreamingBody", body)
            execute_lines(
                [
                    "func call http.stream_read stream_body 3 -> first_chunk",
                    "func call http.stream_read stream_body 2 -> second_chunk",
                ],
                runtime,
                "stream-read.yl",
            )
            self.assertEqual(
                runtime.require_var("first_chunk")["value"], b"abc"
            )
            self.assertEqual(
                runtime.require_var("second_chunk")["value"], b"de"
            )
            self.assertEqual(body.bytes_read, 5)
            self.assertEqual(
                runtime.native_functions["std.http.stream_read_all"](body),
                b"fghij",
            )
            self.assertEqual(body.read(), b"")

            first_close = runtime.native_functions[
                "std.http.stream_close_async"
            ](body)
            self.assertIsNone(first_close.resolve())
            self.assertTrue(body.closed)
            self.assertIsNone(
                runtime.native_functions["std.http.stream_close"](body)
            )
            self.assertFalse(any(resource is body for resource in runtime.resources))
            with self.assertRaises(StdLibError) as closed_error:
                body.read(1)
            self.assertEqual(closed_error.exception.code, "http-error")

            oversized_runtime = Runtime(in_test=True)
            execute_lines(
                f"""
                import std.http as http
                async func define open_small
                    func call http.open_stream_async {json.dumps(base + "/large")} max_bytes=8 -> task
                    return await task
                endfunc
                func call open_small -> small_task
                """.strip().splitlines(),
                oversized_runtime,
                "stream-limit.yl",
            )
            small = oversized_runtime.require_var("small_task")["value"].resolve()
            with self.assertRaises(StdLibError) as limit_error:
                small.read_all()
            self.assertEqual(limit_error.exception.code, "http-error")
            self.assertIn("8-byte limit", str(limit_error.exception))
            small.close()

            async_runtime = Runtime(in_test=True)
            execute_lines(
                f"""
                import std.http as http
                async func define open_for_async
                    func call http.open_stream_async {json.dumps(url)} chunk_size=4 -> task
                    return await task
                endfunc
                func call open_for_async -> async_stream_task
                """.strip().splitlines(),
                async_runtime,
                "stream-async.yl",
            )
            async_body = async_runtime.require_var(
                "async_stream_task"
            )["value"].resolve()
            async_runtime.define_var("async_body", "StreamingBody", async_body)
            execute_lines(
                [
                    "async func define read_async body",
                    "    func call http.stream_read_async body 3 -> task",
                    "    define var chunk: bytes = await task",
                    "    return chunk",
                    "endfunc",
                    "async func define read_rest body",
                    "    func call http.stream_read_all_async body -> task",
                    "    define var chunk: bytes = await task",
                    "    return chunk",
                    "endfunc",
                    "async func define close_async body",
                    "    func call http.stream_close_async body -> task",
                    "    define var closed: none = await task",
                    "    return closed",
                    "endfunc",
                    "func call read_async async_body -> read_task",
                    "func call read_rest async_body -> rest_task",
                ],
                async_runtime,
                "stream-read-async.yl",
            )
            self.assertEqual(
                async_runtime.require_var("read_task")["value"].resolve(), b"abc"
            )
            self.assertEqual(
                async_runtime.require_var("rest_task")["value"].resolve(),
                b"defghij",
            )
            async_runtime.define_var(
                "async_body_closer", "StreamingBody", async_body
            )
            execute_lines(
                ["func call close_async async_body_closer -> close_task"],
                async_runtime,
                "stream-close-async.yl",
            )
            self.assertIsNone(
                async_runtime.require_var("close_task")["value"].resolve()
            )
            self.assertTrue(async_body.closed)

    def test_streaming_body_applies_backpressure_and_validation(self) -> None:
        class ScriptedResponse:
            status = 200
            headers = {"X-Test": "scripted"}

            def __init__(self):
                self.chunks = [b"abc", b"def", b"ghi", b""]
                self.requests = []
                self.closed = False

            def read(self, amount):
                self.requests.append(amount)
                if not self.chunks:
                    return b""
                return self.chunks.pop(0)

            def close(self):
                self.closed = True

        response = ScriptedResponse()
        body = StreamingBody(response, size_limit=16, chunk_size=2)
        self.assertEqual(body.read(2), b"abc")
        self.assertEqual(response.requests[0], 2)
        self.assertEqual(body.bytes_read, 3)
        self.assertEqual(body.read(2), b"def")
        self.assertEqual(response.requests[1], 2)
        with self.assertRaises(ValueError):
            body.read(0)
        with self.assertRaises(ValueError):
            body.read(1_048_577)
        self.assertEqual(body.read_all(), b"ghi")
        body.close()
        body.close()
        self.assertTrue(response.closed)
        with self.assertRaises(StdLibError):
            body.read(1)


class AsyncSocketTests(unittest.TestCase):
    def test_socket_async_round_trip_addresses_and_limits(self) -> None:
        runtime = Runtime(in_test=True)
        execute_lines(
            [
                "import std.socket as sock",
                "async func define open_listener",
                '    func call sock.listen_async "127.0.0.1" 0 timeout=0.5 -> task',
                "    return await task",
                "endfunc",
                "func call open_listener -> listener_task",
            ],
            runtime,
            "socket-listen.yl",
        )
        listener_task = runtime.require_var("listener_task")["value"]
        listener = listener_task.resolve()
        self.assertIsInstance(listener, TcpListener)
        self.assertTrue(
            any(resource is listener for resource in runtime.resources)
        )
        self.assertEqual(listener.host, "127.0.0.1")
        self.assertGreater(listener.port, 0)

        runtime.define_var("listener_sock", "TcpListener", listener)
        execute_lines(
            ["func call sock.listener_address listener_sock -> address"],
            runtime,
            "socket-address.yl",
        )
        self.assertEqual(
            runtime.require_var("address")["value"],
            {"host": "127.0.0.1", "port": listener.port},
        )

        accepted = []
        accept_errors = []

        def accept_one():
            try:
                accept_wrapper = runtime.native_functions["std.socket.accept"]
                accepted.append(accept_wrapper(listener, 2.0))
            except Exception as error:  # recorded and asserted below
                accept_errors.append(error)

        thread = threading.Thread(target=accept_one, daemon=True)
        thread.start()
        execute_lines(
            f"""
            async func define connect_to
                func call sock.connect_async "127.0.0.1" {listener.port} timeout=2.0 -> task
                return await task
            endfunc
            func call connect_to -> connect_task
            """.strip().splitlines(),
            runtime,
            "socket-connect.yl",
        )
        client = runtime.require_var("connect_task")["value"].resolve()
        thread.join(timeout=3.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(accept_errors, [])
        self.assertEqual(len(accepted), 1)
        server_stream = accepted[0]
        self.assertIsInstance(client, TcpStream)
        self.assertTrue(
            any(resource is client for resource in runtime.resources)
        )
        self.assertTrue(
            any(resource is server_stream for resource in runtime.resources)
        )

        runtime.define_var("client_sock", "TcpStream", client)
        execute_lines(
            [
                "func call sock.peer_address client_sock -> peer",
                'func call sock.send_async client_sock "ping" max_bytes=4 -> send_task',
            ],
            runtime,
            "socket-send.yl",
        )
        self.assertEqual(
            runtime.require_var("peer")["value"],
            {"host": "127.0.0.1", "port": listener.port},
        )
        self.assertEqual(
            runtime.require_var("send_task")["value"].resolve(), 4
        )
        self.assertEqual(server_stream.receive(4), b"ping")
        self.assertEqual(server_stream.send(b"pong"), 4)
        execute_lines(
            [
                "func call sock.receive_async client_sock 4 -> receive_task",
            ],
            runtime,
            "socket-receive.yl",
        )
        self.assertEqual(
            runtime.require_var("receive_task")["value"].resolve(), b"pong"
        )

        execute_lines(
            [
                "func call sock.send_async client_sock 'too-big' max_bytes=2 -> limit_task",
            ],
            runtime,
            "socket-limit.yl",
        )
        limit_task = runtime.require_var("limit_task")["value"]
        self.assertIsNotNone(limit_task.error)
        self.assertEqual(limit_task.error.code, "socket-error")

        execute_lines(
            ["func call sock.close_async client_sock -> close_task"],
            runtime,
            "socket-close.yl",
        )
        self.assertIsNone(runtime.require_var("close_task")["value"].resolve())
        self.assertTrue(client.closed)
        self.assertFalse(
            any(resource is client for resource in runtime.resources)
        )
        execute_lines(
            ["func call sock.close_async client_sock -> close_again"],
            runtime,
            "socket-close-again.yl",
        )
        self.assertIsNone(
            runtime.require_var("close_again")["value"].resolve()
        )
        execute_lines(
            ['func call sock.send_async client_sock "x" -> closed_send'],
            runtime,
            "socket-closed-send.yl",
        )
        closed_task = runtime.require_var("closed_send")["value"]
        self.assertIsNotNone(closed_task.error)
        self.assertEqual(closed_task.error.code, "socket-error")

        server_stream.close()
        server_stream.close()
        listener.close()
        listener.close()
        self.assertTrue(server_stream.closed)
        self.assertTrue(listener.closed)
        runtime.close_resources()
        self.assertFalse(runtime.resources)

    def test_socket_timeout_and_connection_errors(self) -> None:
        runtime = Runtime(in_test=True)
        execute_lines(
            ["import std.socket as sock"],
            runtime,
            "socket-errors.yl",
        )
        sock = {
            key.removeprefix("std.socket."): value
            for key, value in runtime.native_functions.items()
            if key.startswith("std.socket.")
        }
        listener = sock["listen"]("127.0.0.1", 0, timeout=0.05)
        self.assertIsInstance(listener, TcpListener)
        started = time.monotonic()
        with self.assertRaises(StdLibError) as accept_error:
            listener.accept(0.05)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(accept_error.exception.kind, "timeout")
        self.assertEqual(accept_error.exception.code, "timeout-error")

        unused_port = listener.port
        listener.close()
        connect_task = sock["connect_async"]("127.0.0.1", unused_port, 0.2)
        self.assertIsNotNone(connect_task.error)
        with self.assertRaises(StdLibError) as connect_error:
            connect_task.resolve()
        self.assertIn(
            connect_error.exception.code,
            ("socket-error", "timeout-error"),
        )

        execute_lines(
            [
                'func call sock.connect_async "" 1 -> invalid',
            ],
            runtime,
            "socket-validation.yl",
        )
        invalid = runtime.require_var("invalid")["value"]
        self.assertIsNotNone(invalid.error)
        self.assertIn("Host", str(invalid.error))


class CancellationAndGroupTests(unittest.TestCase):
    def execute(self, source: str, runtime: Runtime | None = None) -> Runtime:
        runtime = runtime or Runtime()
        execute_lines(
            source.strip().splitlines(),
            runtime,
            source_name="milestone4-groups.yl",
        )
        return runtime

    def test_cancellation_runs_defer_and_resource_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "data.txt"
            source.write_text("resource", encoding="utf-8")
            runtime = Runtime(in_test=True)
            self.execute(
                f"""
                define var log: list = []
                async func define cleanup_work token:CancellationToken path:string -> int
                    open path "r" handle
                    defer close handle
                    defer
                        list append log "deferred"
                    enddefer
                    list append log "started"
                    cancel check token
                    list append log "unreachable"
                    return 1
                endfunc
                cancel create -> token
                cancel token
                func call cleanup_work token {json.dumps(str(source))} -> task
                """,
                runtime,
            )
            task = runtime.require_var("task")["value"]
            self.assertIsInstance(task.error, CancellationError)
            self.assertEqual(
                runtime.require_var("log")["value"], ["started", "deferred"]
            )
            self.assertEqual(runtime.open_files, [])
            self.assertEqual(runtime.resources, [])
            with self.assertRaises(CancellationError):
                task.resolve()

    def test_nested_groups_partial_work_and_error_aggregation(self) -> None:
        runtime = Runtime(in_test=True)
        self.execute(
            """
            define var work: list = []
            async func define succeed value:int -> int
                list append work value
                return value
            endfunc
            async func define fail value:int -> int
                list append work value
                return "not-an-int"
            endfunc
            task group create aggregate -> outer
            task group spawn outer succeed 1 -> ok_task
            task group spawn outer fail 2 -> fail_one
            task group spawn outer fail 3 -> fail_two
            task group spawn outer succeed 4 -> late_ok
            """,
            runtime,
        )
        group = runtime.require_var("outer")["value"]
        with self.assertRaises(TaskGroupError) as raised:
            group.wait()
        self.assertEqual(len(raised.exception.errors), 2)
        self.assertTrue(
            all(isinstance(error, TypeError) for error in raised.exception.errors)
        )
        self.assertEqual(runtime.require_var("work")["value"], [1, 2, 3, 4])
        self.assertEqual(runtime.require_var("ok_task")["value"].value, 1)
        self.assertEqual(runtime.require_var("late_ok")["value"].value, 4)
        self.assertTrue(runtime.require_var("ok_task")["value"].awaited)
        self.assertTrue(runtime.require_var("late_ok")["value"].awaited)
        self.assertIsNotNone(runtime.require_var("fail_one")["value"].error)

        nested = Runtime(in_test=True)
        self.execute(
            """
            async func define fail value:int -> int
                return "bad"
            endfunc
            async func define inner_group -> int
                task group create aggregate -> inner
                task group spawn inner fail 1 -> first
                task group spawn inner fail 2 -> second
                task group wait inner -> values
                return 0
            endfunc
            task group create aggregate -> outer
            task group spawn outer inner_group -> nested_task
            """,
            nested,
        )
        nested_group = nested.require_var("outer")["value"]
        with self.assertRaises(TaskGroupError) as nested_error:
            nested_group.wait()
        self.assertEqual(len(nested_error.exception.errors), 1)
        self.assertIsInstance(nested_error.exception.errors[0], TaskGroupError)
        inner_task = nested.require_var("nested_task")["value"]
        self.assertIsInstance(inner_task.error, TaskGroupError)
        self.assertEqual(len(inner_task.error.errors), 2)


if __name__ == "__main__":
    unittest.main()
