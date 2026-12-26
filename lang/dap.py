"""Debug Adapter Protocol front end for the YubaLANG debugger.

The adapter keeps the protocol loop on the main thread and runs the program
under debug on a worker thread.  Breakpoint stops block the worker until the
client continues or steps, so requests such as ``threads``, ``stackTrace``,
``scopes``, ``variables``, and ``evaluate`` observe a stable stop.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import threading
from typing import Any, BinaryIO, Callable

from .debugger import DebugEvent, Debugger


class DapProtocolError(ValueError):
    """Raised when a DAP message cannot be framed or decoded."""


class _TerminateDebug(BaseException):
    """Unwind the debugged program after a terminate/disconnect request."""


def _write_message(stream: BinaryIO, message: dict[str, Any]) -> None:
    content = json.dumps(message, separators=(",", ":")).encode("utf-8")
    stream.write(f"Content-Length: {len(content)}\r\n\r\n".encode("ascii"))
    stream.write(content)
    stream.flush()


def _read_message(stream: BinaryIO) -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            if headers:
                raise DapProtocolError("Unexpected end of stream in DAP headers.")
            return None
        if line in (b"\r\n", b"\n"):
            break
        try:
            key, value = line.decode("ascii").split(":", 1)
        except (UnicodeDecodeError, ValueError) as error:
            raise DapProtocolError("Malformed DAP header.") from error
        headers[key.lower().strip()] = value.strip()
    try:
        content_length = int(headers["content-length"])
    except (KeyError, ValueError) as error:
        raise DapProtocolError(
            "DAP message is missing a valid Content-Length header."
        ) from error
    if content_length < 0:
        raise DapProtocolError("DAP Content-Length cannot be negative.")
    content = stream.read(content_length)
    if len(content) != content_length:
        raise DapProtocolError("Unexpected end of stream in DAP message body.")
    try:
        message = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DapProtocolError(f"DAP message body is not valid JSON: {error}") from error
    if not isinstance(message, dict):
        raise DapProtocolError("DAP message must be a JSON object.")
    return message


def _source_reference(source_name: str) -> dict[str, Any]:
    if source_name.startswith("<"):
        return {"name": source_name}
    path = Path(source_name)
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return {"name": path.name, "path": str(resolved)}


def _type_name(value: Any) -> str:
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


def _display_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value)


class _DapOutput(io.TextIOBase):
    """Text stream that forwards writes as DAP ``output`` events."""

    def __init__(self, adapter: "DAPAdapter", category: str) -> None:
        super().__init__()
        self.adapter = adapter
        self.category = category

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        if text:
            self.adapter._emit({
                "type": "event",
                "event": "output",
                "body": {"category": self.category, "output": text},
            })
        return len(text)

    def flush(self) -> None:
        return None


class DAPAdapter:
    """Serve DAP requests over the supplied binary streams."""

    def __init__(
        self,
        input_stream: BinaryIO | None = None,
        output_stream: BinaryIO | None = None,
        default_program: str | None = None,
        engine: str | None = None,
    ) -> None:
        self.input_stream = input_stream or sys.stdin.buffer
        self.output_stream = output_stream or sys.stdout.buffer
        self.default_program = default_program
        self.engine = engine
        self._write_lock = threading.Lock()
        self._condition = threading.Condition()
        self._debugger = Debugger(self._on_stop)
        self._current_event: DebugEvent | None = None
        self._resume_action: str | None = None
        self._terminate_requested = False
        self._ended = False
        self._worker: threading.Thread | None = None
        self._program: str | None = None
        self._launch_arguments: list[str] = []
        self._cwd: str | None = None
        self._stop_on_entry = False
        self._exit_code = 0
        self._sequence = 1
        self._breakpoints: dict[str, list[dict[str, Any]]] = {}
        self._send_initialized = False
        self._serving = False
        self._post_response: list[Callable[[], None]] = []
        self.server_ready = False

    # ------------------------------------------------------------------
    # Messaging helpers
    # ------------------------------------------------------------------
    def _emit(self, message: dict[str, Any]) -> None:
        with self._write_lock:
            message = {"seq": self._sequence, **message}
            self._sequence += 1
            _write_message(self.output_stream, message)

    def _event(self, name: str, body: dict[str, Any] | None = None) -> None:
        self._emit({
            "type": "event",
            "event": name,
            "body": body or {},
        })

    def _response(
        self,
        request: dict[str, Any],
        body: dict[str, Any] | None = None,
        success: bool = True,
        message: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "response",
            "request_seq": request.get("seq", 0),
            "success": success,
            "command": request.get("command", ""),
        }
        if body is not None:
            payload["body"] = body
        if message is not None:
            payload["message"] = message
        return payload

    def _error(self, request: dict[str, Any], message: str) -> dict[str, Any]:
        return self._response(request, success=False, message=message)

    def _after_response(self, action: Callable[[], None]) -> None:
        if self._serving:
            self._post_response.append(action)
        else:
            action()

    def _run_post_response(self) -> None:
        while self._post_response:
            action = self._post_response.pop(0)
            action()

    def _mark_ended(self) -> bool:
        with self._condition:
            if self._ended:
                return False
            self._ended = True
            return True

    # ------------------------------------------------------------------
    # Debugger callback
    # ------------------------------------------------------------------
    def _on_stop(self, event: DebugEvent) -> None:
        with self._condition:
            if self._terminate_requested:
                raise _TerminateDebug()
            self._current_event = event
            self._resume_action = None
        body: dict[str, Any] = {
            "reason": event.reason,
            "threadId": 1,
            "allThreadsStopped": False,
        }
        if event.exception_kind:
            body["text"] = event.exception_kind
            body["description"] = event.exception_kind
        self._event("stopped", body)
        with self._condition:
            while self._resume_action is None and not self._terminate_requested:
                self._condition.wait()
            if self._terminate_requested:
                raise _TerminateDebug()
            action = self._resume_action
            self._resume_action = None
            self._current_event = None
        if action == "continue":
            self._debugger.continue_execution()
        elif action == "next":
            self._debugger.step_over()
        elif action == "stepIn":
            self._debugger.step_into()
        elif action == "stepOut":
            self._debugger.step_out()

    # ------------------------------------------------------------------
    # Program execution
    # ------------------------------------------------------------------
    def _worker_main(self) -> None:
        from .interpreter import run_file

        exit_code = 0
        stdout = _DapOutput(self, "stdout")
        stderr = _DapOutput(self, "stderr")
        try:
            previous_cwd = Path.cwd()
            try:
                if self._cwd:
                    os.chdir(self._cwd)
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    run_file(
                        self._program or "",
                        list(self._launch_arguments),
                        debugger=self._debugger,
                        engine=self.engine,
                    )
            finally:
                if self._cwd:
                    try:
                        os.chdir(previous_cwd)
                    except OSError:
                        pass
        except _TerminateDebug:
            exit_code = 0
        except SystemExit as error:
            code = error.code
            if isinstance(code, int):
                exit_code = code
            elif code is None:
                exit_code = 0
            else:
                exit_code = 1
        except BaseException as error:  # report program failures as debug output
            try:
                stderr.write(f"{error}\n")
            except Exception:
                pass
            exit_code = 1
        finally:
            self._exit_code = exit_code
            if self._mark_ended():
                self._event("exited", {"exitCode": exit_code})
                self._event("terminated", {})
            with self._condition:
                self._current_event = None
                self._resume_action = None
                self._condition.notify_all()

    def _start_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        if self._ended:
            return
        self._worker = threading.Thread(
            target=self._worker_main,
            name="yubalang-dap-program",
            daemon=True,
        )
        self._worker.start()

    # ------------------------------------------------------------------
    # Request handling
    # ------------------------------------------------------------------
    def handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if request.get("type") != "request":
            return None
        command = request.get("command")
        arguments = request.get("arguments") or {}
        try:
            return self._handle_request(request, command, arguments)
        except Exception as error:
            return self._error(request, str(error))

    def _handle_request(
        self, request: dict[str, Any], command: Any, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        if command == "initialize":
            self.server_ready = True
            response = self._response(request, {
                "supportsConfigurationDoneRequest": True,
                "supportsConditionalBreakpoints": True,
                "supportsEvaluateForHovers": True,
                "supportsTerminateRequest": True,
                "supportsFunctionBreakpoints": False,
                "supportsSetVariable": False,
                "supportsRestartRequest": False,
                "exceptionBreakpointFilters": [
                    {"filter": "all", "label": "All Exceptions", "default": False},
                ],
            })
            self._send_initialized = True
            return response
        if command == "launch":
            program = arguments.get("program") or self.default_program
            if not isinstance(program, str) or not program:
                return self._error(request, "launch requires a 'program' path")
            cwd = arguments.get("cwd")
            if isinstance(cwd, str) and cwd:
                self._cwd = cwd
                candidate = Path(program)
                if not candidate.is_absolute():
                    program = str((Path(cwd) / candidate).resolve())
            self._program = program
            raw_args = arguments.get("args") or []
            self._launch_arguments = [str(item) for item in raw_args]
            self._stop_on_entry = bool(arguments.get("stopOnEntry"))
            if self._stop_on_entry:
                self._debugger.step_into()
            return self._response(request)
        if command == "configurationDone":
            self._start_worker()
            return self._response(request)
        if command == "setBreakpoints":
            source = arguments.get("source") or {}
            path = source.get("path")
            if not isinstance(path, str) or not path:
                return self._error(request, "setBreakpoints requires source.path")
            requested = arguments.get("breakpoints")
            if requested is None:
                requested = [
                    {"line": line} for line in arguments.get("lines", [])
                ]
            normalized = self._normalize_source(path)
            previous = self._breakpoints.get(normalized, [])
            for entry in previous:
                self._debugger.remove_breakpoint(entry["line"], normalized)
            stored: list[dict[str, Any]] = []
            result_breakpoints: list[dict[str, Any]] = []
            for entry in requested:
                if not isinstance(entry, dict):
                    continue
                try:
                    line = int(entry.get("line", 0))
                except (TypeError, ValueError):
                    line = 0
                if line < 1:
                    result_breakpoints.append({
                        "verified": False,
                        "message": "Breakpoint line must be positive.",
                    })
                    continue
                condition = entry.get("condition")
                condition = str(condition) if condition else None
                self._debugger.add_breakpoint(line, normalized, condition)
                stored.append({"line": line, "condition": condition})
                result_breakpoints.append({
                    "id": len(stored),
                    "verified": True,
                    "source": {"path": path},
                    "line": line,
                })
            self._breakpoints[normalized] = stored
            return self._response(request, {"breakpoints": result_breakpoints})
        if command == "setExceptionBreakpoints":
            filters = arguments.get("filters") or []
            self._debugger.clear_exception_breakpoints()
            for value in filters:
                text = str(value)
                if text in ("all", "any", "error"):
                    self._debugger.break_on_exception(None)
                elif text:
                    self._debugger.break_on_exception(text)
            return self._response(request)
        if command == "threads":
            return self._response(request, {"threads": self._threads()})
        if command == "stackTrace":
            frames = self._stack_frames()
            return self._response(
                request, {"stackFrames": frames, "totalFrames": len(frames)}
            )
        if command == "scopes":
            if self._current_event is None:
                return self._response(request, {"scopes": []})
            return self._response(request, {"scopes": [{
                "name": "Locals",
                "variablesReference": 1,
                "expensive": False,
            }]})
        if command == "variables":
            if arguments.get("variablesReference") != 1 or self._current_event is None:
                return self._response(request, {"variables": []})
            variables = []
            for name in sorted(self._current_event.variables):
                value = self._current_event.variables[name]
                variables.append({
                    "name": name,
                    "value": _display_value(value),
                    "type": _type_name(value),
                    "variablesReference": 0,
                })
            return self._response(request, {"variables": variables})
        if command == "evaluate":
            expression = arguments.get("expression", "")
            if self._current_event is None or self._current_event.evaluate is None:
                return self._response(request, {
                    "result": "<unavailable>", "variablesReference": 0,
                })
            try:
                value = self._current_event.evaluate(str(expression))
            except Exception as error:
                return self._error(request, str(error))
            return self._response(request, {
                "result": _display_value(value),
                "type": _type_name(value),
                "variablesReference": 0,
            })
        if command in ("continue", "next", "stepIn", "stepOut"):
            action = command
            with self._condition:
                self._resume_action = action

            def resume() -> None:
                if command == "continue":
                    self._emit_thread_continued(arguments)
                with self._condition:
                    self._condition.notify_all()

            self._after_response(resume)
            if command == "continue":
                return self._response(request, {"allThreadsContinued": True})
            return self._response(request)
        if command == "pause":
            return self._response(request)
        if command == "terminate":
            self._after_response(lambda: self._terminate(request))
            return self._response(request)
        if command == "disconnect":
            terminate_debuggee = arguments.get("terminateDebuggee", True)
            if terminate_debuggee:
                self._after_response(lambda: self._terminate(request))
            else:
                def stop_worker() -> None:
                    with self._condition:
                        if self._worker is not None and self._worker.is_alive():
                            self._terminate_requested = True
                            if self._current_event is None:
                                self._debugger.step_into()
                            self._condition.notify_all()

                self._after_response(stop_worker)
            return self._response(request)
        if command == "source":
            source = arguments.get("source") or {}
            path = source.get("path")
            if not isinstance(path, str):
                return self._error(request, "source requires source.path")
            try:
                content = Path(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                return self._error(request, str(error))
            return self._response(
                request, {"content": content, "mimeType": "text/x-yubalang"}
            )
        if command == "setVariable":
            return self._error(request, "setVariable is not supported")
        return self._error(request, f"Unknown DAP request: {command}")

    def _emit_thread_continued(self, arguments: dict[str, Any]) -> None:
        self._event("continued", {
            "threadId": arguments.get("threadId", 1),
            "allThreadsContinued": True,
        })

    def _normalize_source(self, path: str) -> str:
        try:
            return str(Path(path).resolve())
        except OSError:
            return path

    def _threads(self) -> list[dict[str, Any]]:
        threads = [{"id": 1, "name": "main"}]
        event = self._current_event
        if event is not None:
            for task in event.tasks:
                label = task.name or "<anonymous>"
                threads.append({
                    "id": 1000 + task.task_id,
                    "name": f"task #{task.task_id} {label} [{task.status}]",
                })
        return threads

    def _stack_frames(self) -> list[dict[str, Any]]:
        event = self._current_event
        if event is None:
            return []
        stack = event.stack
        frames: list[dict[str, Any]] = []

        def add(name: str, source_name: str, line_number: int) -> None:
            frames.append({
                "id": len(frames) + 1,
                "name": name,
                "source": _source_reference(source_name),
                "line": line_number,
                "column": 1,
            })

        current_name = stack[-1].function if stack else "<module>"
        add(current_name, event.source_name, event.line_number)
        for index in range(len(stack) - 2, -1, -1):
            caller = stack[index]
            call_site = stack[index + 1]
            add(
                caller.function or "<module>",
                call_site.source_name,
                call_site.line_number,
            )
        if stack:
            add("<module>", stack[0].source_name, stack[0].line_number)
        return frames

    def _terminate(self, request: dict[str, Any]) -> None:
        worker = self._worker
        with self._condition:
            self._terminate_requested = True
            if (
                worker is not None
                and worker.is_alive()
                and self._current_event is None
            ):
                self._debugger.step_into()
            self._condition.notify_all()
        if worker is not None and worker.is_alive():
            worker.join(timeout=1.0)
        if self._mark_ended():
            self._event("terminated", {})

    def serve(self) -> None:
        self._serving = True
        try:
            while True:
                try:
                    request = _read_message(self.input_stream)
                except DapProtocolError as error:
                    print(
                        f"YubaLANG DAP protocol error: {error}",
                        file=sys.stderr,
                    )
                    break
                if request is None:
                    break
                response = self.handle(request)
                if response is not None:
                    self._emit(response)
                if self._send_initialized:
                    self._send_initialized = False
                    self._event("initialized", {})
                self._run_post_response()
                if request.get("command") == "disconnect":
                    break
        finally:
            self._serving = False
            with self._condition:
                worker = self._worker
                if worker is not None and worker.is_alive():
                    self._terminate_requested = True
                    if self._current_event is None:
                        self._debugger.step_into()
                    self._condition.notify_all()
            if worker is not None:
                worker.join(timeout=2.0)
            self._run_post_response()


def serve(
    input_stream: BinaryIO | None = None,
    output_stream: BinaryIO | None = None,
    default_program: str | None = None,
    engine: str | None = None,
) -> None:
    """Run the DAP adapter on the supplied streams (stdin/stdout by default)."""
    DAPAdapter(
        input_stream,
        output_stream,
        default_program=default_program,
        engine=engine,
    ).serve()
