import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from lang.dap import (
    DAPAdapter,
    DapProtocolError,
    _read_message,
    _write_message,
)


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPOSITORY_ROOT / "YubaLANG.py"


class _QueueInput:
    """Blocking DAP input stream driven by test code."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._closed = False
        self._condition = threading.Condition()

    def feed(self, message: dict) -> None:
        with self._condition:
            self._buffer.extend(_framed(message))
            self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def readline(self) -> bytes:
        with self._condition:
            while True:
                index = self._buffer.find(b"\n")
                if index >= 0:
                    line = bytes(self._buffer[: index + 1])
                    del self._buffer[: index + 1]
                    return line
                if self._closed:
                    if self._buffer:
                        line = bytes(self._buffer)
                        self._buffer.clear()
                        return line
                    return b""
                self._condition.wait(timeout=5)

    def read(self, count: int) -> bytes:
        with self._condition:
            while len(self._buffer) < count and not self._closed:
                self._condition.wait(timeout=5)
            chunk = bytes(self._buffer[:count])
            del self._buffer[: len(chunk)]
            return chunk


class _CaptureOutput:
    """Thread-safe output stream that decodes framed DAP messages."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._messages: list[dict] = []
        self._condition = threading.Condition()

    def write(self, data: bytes) -> int:
        with self._condition:
            self._buffer.extend(data)
            self._decode()
            self._condition.notify_all()
        return len(data)

    def flush(self) -> None:
        return None

    def _decode(self) -> None:
        while True:
            marker = self._buffer.find(b"\r\n\r\n")
            if marker < 0:
                return
            header = bytes(self._buffer[:marker]).decode("ascii")
            length = None
            for line in header.split("\r\n"):
                key, _, value = line.partition(":")
                if key.lower().strip() == "content-length":
                    length = int(value.strip())
            if length is None:
                raise AssertionError(f"missing Content-Length in {header!r}")
            total = marker + 4 + length
            if len(self._buffer) < total:
                return
            body = bytes(self._buffer[marker + 4 : total])
            del self._buffer[:total]
            self._messages.append(json.loads(body.decode("utf-8")))

    def messages(self) -> list[dict]:
        with self._condition:
            return list(self._messages)

    def wait_for(self, predicate, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for message in self._messages:
                    if predicate(message):
                        return message
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        f"timed out waiting for DAP message; saw {self._messages!r}"
                    )
                self._condition.wait(timeout=remaining)

    def count(self, predicate) -> int:
        with self._condition:
            return sum(1 for message in self._messages if predicate(message))

    def clear(self) -> None:
        with self._condition:
            self._messages.clear()


def _framed(message: dict) -> bytes:
    stream = io.BytesIO()
    _write_message(stream, message)
    return stream.getvalue()


class _DapSession:
    def __init__(self, program: Path | None = None, engine: str | None = None):
        self.input = _QueueInput()
        self.output = _CaptureOutput()
        self.adapter = DAPAdapter(
            self.input,
            self.output,
            default_program=str(program) if program else None,
            engine=engine,
        )
        self.thread = threading.Thread(target=self.adapter.serve, daemon=True)
        self.thread.start()
        self._sequence = 0

    def send(self, command: str, arguments: dict | None = None) -> int:
        self._sequence += 1
        request = {
            "seq": self._sequence,
            "type": "request",
            "command": command,
        }
        if arguments is not None:
            request["arguments"] = arguments
        self.input.feed(request)
        return self._sequence

    def request(self, command: str, arguments: dict | None = None) -> dict:
        sequence = self.send(command, arguments)
        return self.output.wait_for(
            lambda message: message.get("type") == "response"
            and message.get("request_seq") == sequence
        )

    def event(self, name: str, predicate=None, timeout: float = 10.0) -> dict:
        return self.output.wait_for(
            lambda message: message.get("type") == "event"
            and message.get("event") == name
            and (predicate is None or predicate(message)),
            timeout=timeout,
        )

    def next_event(self, name: str, previous_count: int, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        predicate = lambda message: message.get("event") == name
        while True:
            if self.output.count(predicate) > previous_count:
                # Return the first matching message after the previous count.
                index = 0
                for message in self.output.messages():
                    if predicate(message):
                        if index == previous_count:
                            return message
                        index += 1
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"timed out waiting for event {name}; saw {self.output.messages()!r}"
                )
            time.sleep(0.01)

    def close(self) -> None:
        if self.thread.is_alive():
            self.send("disconnect", {"terminateDebuggee": True})
            self.thread.join(timeout=5)
        self.input.close()
        self.thread.join(timeout=5)


class DapProtocolTests(unittest.TestCase):
    def test_framing_roundtrip_handles_unicode_and_multiple_messages(self):
        stream = io.BytesIO()
        first = {
            "seq": 1,
            "type": "request",
            "command": "launch",
            "arguments": {"program": "café.yl"},
        }
        second = {
            "seq": 2,
            "type": "event",
            "event": "output",
            "body": {"output": "ok\n"},
        }
        _write_message(stream, first)
        _write_message(stream, second)
        stream.seek(0)
        self.assertEqual(_read_message(stream), first)
        self.assertEqual(_read_message(stream), second)
        self.assertIsNone(_read_message(stream))

    def test_framing_rejects_broken_messages(self):
        with self.assertRaisesRegex(DapProtocolError, "Content-Length"):
            _read_message(io.BytesIO(b"X-Test: 1\r\n\r\n{}"))
        with self.assertRaisesRegex(DapProtocolError, "body"):
            _read_message(io.BytesIO(b"Content-Length: 4\r\n\r\n{}"))
        with self.assertRaisesRegex(DapProtocolError, "valid JSON"):
            _read_message(io.BytesIO(b"Content-Length: 3\r\n\r\nnope"))
        with self.assertRaisesRegex(DapProtocolError, "JSON object"):
            _read_message(io.BytesIO(b"Content-Length: 2\r\n\r\n[]"))


class DapAdapterTests(unittest.TestCase):
    def test_initialize_breakpoint_stack_variables_evaluate_and_continue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            program = root / "program.yl"
            program.write_text(
                "func define add a b\n"
                "    define var total: int = a + b\n"
                "    return total\n"
                "endfunc\n"
                "\n"
                "func call add 2 3 -> result\n"
                "text output result\n",
                encoding="utf-8",
            )
            session = _DapSession(program)
            try:
                initialized = session.request("initialize", {
                    "adapterID": "yubalang",
                    "linesStartAt1": True,
                })
                self.assertTrue(initialized["success"])
                self.assertTrue(
                    initialized["body"]["supportsConfigurationDoneRequest"]
                )
                self.assertTrue(
                    initialized["body"]["supportsConditionalBreakpoints"]
                )
                session.event("initialized")

                launch = session.request("launch", {"program": str(program)})
                self.assertTrue(launch["success"], launch)
                breakpoints = session.request("setBreakpoints", {
                    "source": {"path": str(program)},
                    "breakpoints": [{"line": 2}],
                })
                self.assertTrue(breakpoints["success"])
                self.assertTrue(breakpoints["body"]["breakpoints"][0]["verified"])
                done = session.request("configurationDone")
                self.assertTrue(done["success"])

                stopped = session.event("stopped")
                self.assertEqual(stopped["body"]["reason"], "breakpoint")

                threads = session.request("threads")
                self.assertEqual(threads["body"]["threads"][0]["name"], "main")
                stack = session.request("stackTrace", {"threadId": 1})
                frames = stack["body"]["stackFrames"]
                self.assertEqual(
                    [frame["name"] for frame in frames], ["add", "<module>"]
                )
                self.assertEqual(frames[0]["line"], 2)
                self.assertEqual(frames[1]["line"], 6)
                self.assertEqual(
                    Path(frames[0]["source"]["path"]).resolve(),
                    program.resolve(),
                )

                scopes = session.request("scopes", {"frameId": frames[0]["id"]})
                self.assertEqual(scopes["body"]["scopes"][0]["name"], "Locals")
                reference = scopes["body"]["scopes"][0]["variablesReference"]
                variables = session.request("variables", {
                    "variablesReference": reference,
                })
                by_name = {
                    item["name"]: item["value"]
                    for item in variables["body"]["variables"]
                }
                self.assertEqual(by_name["a"], "2")
                self.assertEqual(by_name["b"], "3")

                evaluation = session.request("evaluate", {
                    "expression": "a + b",
                    "frameId": frames[0]["id"],
                })
                self.assertTrue(evaluation["success"], evaluation)
                self.assertEqual(evaluation["body"]["result"], "5")

                continued = session.request("continue", {"threadId": 1})
                self.assertTrue(continued["success"])
                session.event("continued")

                terminated = session.event("terminated")
                self.assertEqual(terminated["event"], "terminated")
                exited = session.event("exited")
                self.assertEqual(exited["body"]["exitCode"], 0)
                outputs = [
                    message["body"]["output"]
                    for message in session.output.messages()
                    if message.get("event") == "output"
                ]
                self.assertIn("5\n", "".join(outputs))
            finally:
                session.close()

    def test_conditional_breakpoint_only_stops_when_condition_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "loop.yl"
            program.write_text(
                "define var count: int = 0\n"
                "loop for 3\n"
                "    set count = count + 1\n"
                "endloop\n"
                "text output count\n",
                encoding="utf-8",
            )
            session = _DapSession(program)
            try:
                session.request("initialize", {"adapterID": "yubalang"})
                session.request("launch", {"program": str(program)})
                breakpoints = session.request("setBreakpoints", {
                    "source": {"path": str(program)},
                    "breakpoints": [{"line": 3, "condition": "count == 2"}],
                })
                self.assertTrue(breakpoints["body"]["breakpoints"][0]["verified"])
                session.request("configurationDone")
                stopped = session.event("stopped")
                self.assertEqual(stopped["body"]["reason"], "breakpoint")
                stack = session.request("stackTrace", {"threadId": 1})
                self.assertEqual(stack["body"]["stackFrames"][0]["line"], 3)
                variables = session.request("variables", {"variablesReference": 1})
                counts = {
                    item["name"]: item["value"]
                    for item in variables["body"]["variables"]
                }
                self.assertEqual(counts["count"], "2")
                session.request("continue", {"threadId": 1})
                session.event("terminated")
                outputs = [
                    message["body"]["output"]
                    for message in session.output.messages()
                    if message.get("event") == "output"
                ]
                self.assertIn("3\n", "".join(outputs))
            finally:
                session.close()

    def test_stop_on_entry_and_terminate(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "long.yl"
            program.write_text(
                "define var count: int = 0\n"
                "loop for 10000\n"
                "    set count = count + 1\n"
                "endloop\n"
                "text output count\n",
                encoding="utf-8",
            )
            session = _DapSession(program)
            try:
                session.request("initialize", {"adapterID": "yubalang"})
                session.request("launch", {
                    "program": str(program),
                    "stopOnEntry": True,
                })
                session.request("configurationDone")
                stopped = session.event("stopped")
                self.assertEqual(stopped["body"]["reason"], "step")
                stack = session.request("stackTrace", {"threadId": 1})
                self.assertEqual(stack["body"]["stackFrames"][0]["line"], 1)
                terminate = session.request("terminate")
                self.assertTrue(terminate["success"])
                session.event("terminated")
            finally:
                session.close()

    def test_program_error_is_reported_as_output_and_exit_code(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "broken.yl"
            program.write_text("text output missing\n", encoding="utf-8")
            session = _DapSession(program)
            try:
                session.request("initialize", {"adapterID": "yubalang"})
                session.request("launch", {"program": str(program)})
                session.request("configurationDone")
                exited = session.event("exited")
                self.assertEqual(exited["body"]["exitCode"], 1)
                session.event("terminated")
                output = session.event("output")
                self.assertEqual(output["body"]["category"], "stdout")
                self.assertIn("missing", output["body"]["output"])
            finally:
                session.close()

    def test_unknown_and_unsupported_requests_return_errors(self):
        session = _DapSession()
        try:
            response = session.request("initialize", {"adapterID": "yubalang"})
            self.assertTrue(response["success"])
            unknown = session.request("notARequest")
            self.assertFalse(unknown["success"])
            self.assertIn("Unknown DAP request", unknown["message"])
            unsupported = session.request("setVariable", {"name": "x"})
            self.assertFalse(unsupported["success"])
            source = session.request("source", {"source": {"path": "missing.yl"}})
            self.assertFalse(source["success"])
        finally:
            session.close()


class DapCliTests(unittest.TestCase):
    def test_debug_dap_cli_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            program = Path(directory) / "hello.yl"
            program.write_text('text output "hello"\n', encoding="utf-8")
            process = subprocess.Popen(
                [sys.executable, str(ENTRY_POINT), "debug", "--dap"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self.assertIsNotNone(process.stdin)
            self.assertIsNotNone(process.stdout)
            messages = [
                {
                    "seq": 1,
                    "type": "request",
                    "command": "initialize",
                    "arguments": {"adapterID": "yubalang"},
                },
                {
                    "seq": 2,
                    "type": "request",
                    "command": "launch",
                    "arguments": {"program": str(program)},
                },
                {"seq": 3, "type": "request", "command": "configurationDone"},
            ]
            for message in messages:
                process.stdin.write(_framed(message))
            process.stdin.flush()
            received = []
            deadline = time.monotonic() + 15
            try:
                while time.monotonic() < deadline:
                    message = _read_message(process.stdout)
                    if message is None:
                        break
                    received.append(message)
                    if message.get("event") == "terminated":
                        break
                disconnect = {"seq": 4, "type": "request", "command": "disconnect"}
                process.stdin.write(_framed(disconnect))
                process.stdin.flush()
                process.stdin.close()
                process.wait(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                for stream in (process.stdin, process.stdout, process.stderr):
                    if stream is not None:
                        stream.close()
            events = [message.get("event") for message in received]
            self.assertIn("initialized", events)
            self.assertIn("terminated", events)
            outputs = [
                message["body"].get("output", "")
                for message in received
                if message.get("event") == "output"
            ]
            self.assertIn("hello\n", "".join(outputs))


if __name__ == "__main__":
    unittest.main()
