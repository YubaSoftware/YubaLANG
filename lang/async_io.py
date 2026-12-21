"""Asynchronous standard-library I/O helpers for HTTP streaming and TCP sockets."""

from __future__ import annotations

import math
import socket as _socket
import time as _time
from typing import Any, Callable

from .async_runtime import AsyncTask
from .error_values import StdLibError


_MAX_STREAM_CHUNK = 1_048_576
_DEFAULT_STREAM_CHUNK = 65_536
_DEFAULT_SOCKET_CHUNK = 65_536


def _string(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string.")
    return value


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be a number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite.")
    return result


def _positive_integer(value: Any, label: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{label} must be an integer.")
    if not 1 <= value <= maximum:
        raise ValueError(f"{label} must be between 1 and {maximum}.")
    return value


def async_task(
    runtime: Any,
    name: str,
    operation: Callable[[], Any],
) -> AsyncTask:
    """Run one eager standard-library operation and capture its result."""
    result: Any = None
    error: Exception | None = None
    try:
        result = operation()
    except Exception as raised:
        error = raised
    task = AsyncTask(
        value=result,
        error=error,
        state="failed" if error is not None else "completed",
        name=name,
    )
    if runtime is not None:
        source_name, line_number = runtime.current_location
        task.source_name = source_name
        task.line_number = line_number
        runtime.async_scheduler.submit(task)
        runtime.async_tasks.append(task)
    return task


def async_variant(
    runtime: Any,
    name: str,
    function: Callable[..., Any],
) -> Callable[..., AsyncTask]:
    def invoke(*arguments: Any, **keyword_arguments: Any) -> AsyncTask:
        return async_task(
            runtime,
            name,
            lambda: function(*arguments, **keyword_arguments),
        )

    return invoke


def _stream_chunk_limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("Chunk size must be an integer.")
    if not 1 <= value <= _MAX_STREAM_CHUNK:
        raise ValueError(
            f"Chunk size must be between 1 and {_MAX_STREAM_CHUNK}."
        )
    return value


def _http_headers(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    if not isinstance(headers, dict):
        raise TypeError("HTTP headers must be a dictionary.")
    result: dict[str, str] = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise TypeError("HTTP header names and values must be strings.")
        if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
            raise ValueError("HTTP headers must not contain line breaks.")
        result[name] = value
    return result


def _http_payload(body: Any) -> bytes | None:
    if body is None:
        return None
    if isinstance(body, str):
        return body.encode("utf-8")
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    raise TypeError("HTTP body must be none, string, bytes, or bytearray.")


class StreamingBody:
    """Bounded, explicitly chunked HTTP response body.

    Each read consumes at most the requested chunk size and never more than
    the response's remaining byte budget. The API never drains the response in
    the background, so a consumer that does not call ``read`` applies
    backpressure through the underlying socket response.
    """

    def __init__(
        self,
        response: Any,
        size_limit: int,
        chunk_size: int = _DEFAULT_STREAM_CHUNK,
    ) -> None:
        self._response = response
        self.status = int(response.status)
        self.headers = dict(response.headers.items())
        self.size_limit = size_limit
        self.max_chunk_size = chunk_size
        self.bytes_read = 0
        self.closed = False

    def _ensure_open(self) -> None:
        if self.closed:
            raise StdLibError(
                "http", "Streaming HTTP body is closed.", "http-error"
            )

    def read(self, max_bytes: int | None = None) -> bytes:
        self._ensure_open()
        requested = (
            self.max_chunk_size
            if max_bytes is None
            else _positive_integer(max_bytes, "Read size", _MAX_STREAM_CHUNK)
        )
        remaining = self.size_limit - self.bytes_read
        if remaining < 0:
            remaining = 0
        chunk = self._response.read(min(requested, remaining + 1))
        if not chunk:
            return b""
        if len(chunk) > remaining:
            raise StdLibError(
                "http",
                f"HTTP response exceeded the {self.size_limit}-byte limit.",
                "http-error",
            )
        self.bytes_read += len(chunk)
        return bytes(chunk)

    def read_all(self) -> bytes:
        chunks = bytearray()
        while True:
            chunk = self.read(self.max_chunk_size)
            if not chunk:
                return bytes(chunks)
            chunks.extend(chunk)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._response.close()


def http_functions(runtime: Any = None) -> dict[str, Callable[..., Any]]:
    import urllib.error
    import urllib.parse
    import urllib.request

    class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
        def __init__(self) -> None:
            super().__init__()
            self.redirect_count = 0

        def redirect_request(
            self,
            request,
            response,
            code,
            message,
            headers,
            new_url,
        ):
            if self.redirect_count >= 5:
                raise urllib.error.HTTPError(
                    request.full_url, code, "Redirect limit exceeded", headers, response
                )
            old = urllib.parse.urlsplit(request.full_url)
            new = urllib.parse.urlsplit(urllib.parse.urljoin(request.full_url, new_url))
            if (
                new.scheme not in ("http", "https")
                or not new.hostname
                or new.username is not None
                or new.password is not None
            ):
                raise ValueError(
                    "HTTP redirects must target an HTTP(S) URL without user info."
                )
            if old.scheme == "https" and new.scheme != "https":
                raise ValueError("HTTPS redirects may not downgrade to HTTP.")
            redirected = super().redirect_request(
                request, response, code, message, headers, new.geturl()
            )
            if redirected is None:
                return None
            self.redirect_count += 1
            old_origin = (old.scheme, old.hostname, old.port)
            new_origin = (new.scheme, new.hostname, new.port)
            if old_origin != new_origin:
                for collection in (redirected.headers, redirected.unredirected_hdrs):
                    for header in list(collection):
                        if header.casefold() in {
                            "authorization",
                            "cookie",
                            "proxy-authorization",
                        }:
                            redirected.remove_header(header)
            return redirected

    def validate_request(
        url: str,
        method: str,
        body: str | bytes | bytearray | None,
        headers: dict[str, str] | None,
        timeout: int | float | None,
        max_bytes: int | None,
    ) -> tuple[str, str, bytes | None, dict[str, str], float, int]:
        address = _string(url, "URL")
        parsed = urllib.parse.urlsplit(address)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("URL must be HTTP(S), include a host, and contain no user info.")
        verb = _string(method, "HTTP method").upper()
        if not verb.isascii() or not verb.isalpha():
            raise ValueError("HTTP method must contain only ASCII letters.")
        payload = _http_payload(body)
        request_headers = _http_headers(headers)
        default_timeout = runtime.http_default_timeout if runtime else 10.0
        maximum_timeout = runtime.http_max_timeout if runtime else 300.0
        default_limit = runtime.http_default_max_bytes if runtime else 1_048_576
        maximum_limit = runtime.http_max_bytes if runtime else 67_108_864
        duration = _finite_number(
            default_timeout if timeout is None else timeout, "Timeout"
        )
        if not 0 < duration <= maximum_timeout:
            raise ValueError(
                f"Timeout must be greater than 0 and at most {maximum_timeout:g} seconds."
            )
        size_limit = _positive_integer(
            default_limit if max_bytes is None else max_bytes,
            "Response limit",
            maximum_limit,
        )
        return address, verb, payload, request_headers, duration, size_limit

    def open_response(
        address: str,
        verb: str,
        payload: bytes | None,
        request_headers: dict[str, str],
        duration: float,
    ) -> Any:
        handler = _SafeRedirectHandler()
        opener = urllib.request.build_opener(handler)
        http_request = urllib.request.Request(
            address, data=payload, headers=request_headers, method=verb
        )
        try:
            return opener.open(http_request, timeout=duration)
        except urllib.error.HTTPError as error:
            return error
        except TimeoutError as error:
            raise StdLibError(
                "timeout",
                f"HTTP request exceeded its {duration:g}-second timeout.",
                "timeout-error",
            ) from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise StdLibError(
                    "timeout",
                    f"HTTP request exceeded its {duration:g}-second timeout.",
                    "timeout-error",
                ) from error
            raise StdLibError(
                "http", f"HTTP request failed: {error.reason}", "http-error"
            ) from error

    def request(
        url: str,
        method: str = "GET",
        body: str | bytes | bytearray | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | float | None = None,
        max_bytes: int | None = None,
    ) -> dict[str, Any]:
        address, verb, payload, request_headers, duration, size_limit = validate_request(
            url, method, body, headers, timeout, max_bytes
        )
        response = open_response(
            address, verb, payload, request_headers, duration
        )
        with response:
            chunks = bytearray()
            while True:
                chunk = response.read(min(65536, size_limit + 1 - len(chunks)))
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > size_limit:
                    raise StdLibError(
                        "http",
                        f"HTTP response exceeded the {size_limit}-byte limit.",
                        "http-error",
                    )
            return {
                "status": response.status,
                "headers": dict(response.headers.items()),
                "body": bytes(chunks),
            }

    def request_async(
        url: str,
        method: str = "GET",
        body: str | bytes | bytearray | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | float | None = None,
        max_bytes: int | None = None,
    ) -> AsyncTask:
        return async_task(
            runtime,
            "std.http.request_async",
            lambda: request(url, method, body, headers, timeout, max_bytes),
        )

    def open_stream_async(
        url: str,
        method: str = "GET",
        body: str | bytes | bytearray | None = None,
        headers: dict[str, str] | None = None,
        timeout: int | float | None = None,
        max_bytes: int | None = None,
        chunk_size: int | None = None,
    ) -> AsyncTask:
        def operation() -> StreamingBody:
            address, verb, payload, request_headers, duration, size_limit = validate_request(
                url, method, body, headers, timeout, max_bytes
            )
            chunk_limit = _stream_chunk_limit(
                _DEFAULT_STREAM_CHUNK if chunk_size is None else chunk_size
            )
            response = open_response(
                address, verb, payload, request_headers, duration
            )
            body_value = StreamingBody(response, size_limit, chunk_limit)
            if runtime is not None:
                runtime.register_resource(body_value)
            return body_value

        return async_task(runtime, "std.http.open_stream_async", operation)

    def _body(value: Any) -> StreamingBody:
        if not isinstance(value, StreamingBody):
            raise TypeError("Expected a streaming HTTP body from open_stream_async.")
        return value

    def stream_status(body: StreamingBody) -> int:
        return _body(body).status

    def stream_headers(body: StreamingBody) -> dict[str, str]:
        return dict(_body(body).headers)

    def stream_read(body: StreamingBody, max_bytes: int | None = None) -> bytes:
        return _body(body).read(max_bytes)

    def stream_read_async(
        body: StreamingBody, max_bytes: int | None = None
    ) -> AsyncTask:
        return async_task(
            runtime,
            "std.http.stream_read_async",
            lambda: stream_read(body, max_bytes),
        )

    def stream_read_all(body: StreamingBody) -> bytes:
        return _body(body).read_all()

    def stream_read_all_async(body: StreamingBody) -> AsyncTask:
        return async_task(
            runtime,
            "std.http.stream_read_all_async",
            lambda: stream_read_all(body),
        )

    def stream_close(body: StreamingBody) -> None:
        value = _body(body)
        if runtime is not None:
            runtime.close_resource(value)
        else:
            value.close()
        return None

    def stream_close_async(body: StreamingBody) -> AsyncTask:
        return async_task(
            runtime,
            "std.http.stream_close_async",
            lambda: stream_close(body),
        )

    return {
        "request": request,
        "request_async": request_async,
        "open_stream_async": open_stream_async,
        "stream_status": stream_status,
        "stream_headers": stream_headers,
        "stream_read": stream_read,
        "stream_read_async": stream_read_async,
        "stream_read_all": stream_read_all,
        "stream_read_all_async": stream_read_all_async,
        "stream_close": stream_close,
        "stream_close_async": stream_close_async,
    }


class TcpStream:
    """A bounded TCP connection resource with explicit close semantics."""

    def __init__(
        self,
        connection: Any,
        timeout: float,
        peer_address: tuple[Any, ...] | None = None,
    ) -> None:
        self._connection = connection
        self.timeout = timeout
        self.closed = False
        self.bytes_sent = 0
        self.bytes_received = 0
        try:
            self.peer_address = peer_address or connection.getpeername()
        except OSError:
            self.peer_address = peer_address

    def _ensure_open(self) -> None:
        if self.closed:
            raise StdLibError(
                "socket", "Socket connection is closed.", "socket-error"
            )

    def send(self, data: Any, max_bytes: int | None = None) -> int:
        self._ensure_open()
        if isinstance(data, str):
            payload = data.encode("utf-8")
        elif isinstance(data, (bytes, bytearray)):
            payload = bytes(data)
        else:
            raise TypeError("Socket data must be a string, bytes, or bytearray.")
        limit = max_bytes
        if limit is None:
            limit = 67_108_864
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("Send limit must be an integer.")
        if limit < 1:
            raise ValueError("Send limit must be positive.")
        if len(payload) > limit:
            raise StdLibError(
                "socket",
                f"Socket send exceeded the {limit}-byte limit.",
                "socket-error",
            )
        try:
            self._connection.sendall(payload)
        except TimeoutError as error:
            raise StdLibError(
                "timeout",
                f"Socket send exceeded its {self.timeout:g}-second timeout.",
                "timeout-error",
            ) from error
        except OSError as error:
            raise StdLibError(
                "socket", f"Socket send failed: {error}", "socket-error"
            ) from error
        self.bytes_sent += len(payload)
        return len(payload)

    def receive(self, max_bytes: int | None = None) -> bytes:
        self._ensure_open()
        limit = _DEFAULT_SOCKET_CHUNK if max_bytes is None else max_bytes
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("Receive limit must be an integer.")
        if limit < 1:
            raise ValueError("Receive limit must be positive.")
        try:
            chunk = self._connection.recv(limit)
        except TimeoutError as error:
            raise StdLibError(
                "timeout",
                f"Socket receive exceeded its {self.timeout:g}-second timeout.",
                "timeout-error",
            ) from error
        except OSError as error:
            raise StdLibError(
                "socket", f"Socket receive failed: {error}", "socket-error"
            ) from error
        self.bytes_received += len(chunk)
        return bytes(chunk)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._connection.close()
        except OSError:
            pass


class TcpListener:
    """A TCP listener resource; close is idempotent and unblocks lifecycle."""

    def __init__(self, listener: Any, timeout: float) -> None:
        self._listener = listener
        self.timeout = timeout
        self.closed = False
        address = listener.getsockname()
        self.host = address[0]
        self.port = address[1]

    def _ensure_open(self) -> None:
        if self.closed:
            raise StdLibError(
                "socket", "Socket listener is closed.", "socket-error"
            )

    def address(self) -> dict[str, Any]:
        self._ensure_open()
        return {"host": self.host, "port": self.port}

    def accept(self, timeout: int | float | None = None) -> TcpStream:
        self._ensure_open()
        duration = self.timeout if timeout is None else _finite_number(
            timeout, "Timeout"
        )
        if duration <= 0:
            raise ValueError("Accept timeout must be positive.")
        previous = self._listener.gettimeout()
        self._listener.settimeout(duration)
        try:
            connection, peer = self._listener.accept()
        except TimeoutError as error:
            raise StdLibError(
                "timeout",
                f"Socket accept exceeded its {duration:g}-second timeout.",
                "timeout-error",
            ) from error
        except OSError as error:
            raise StdLibError(
                "socket", f"Socket accept failed: {error}", "socket-error"
            ) from error
        finally:
            if not self.closed:
                try:
                    self._listener.settimeout(previous)
                except OSError:
                    pass
        connection.settimeout(duration)
        return TcpStream(connection, duration, peer)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._listener.close()
        except OSError:
            pass


def socket_functions(runtime: Any = None) -> dict[str, Callable[..., Any]]:
    def validate_host(host: str) -> str:
        text = _string(host, "Host")
        if not text or "\x00" in text:
            raise ValueError("Host must be a non-empty string without NUL characters.")
        return text

    def validate_port(port: int) -> int:
        if isinstance(port, bool) or not isinstance(port, int):
            raise TypeError("Port must be an integer.")
        if not 0 <= port <= 65535:
            raise ValueError("Port must be between 0 and 65535.")
        return port

    def timeout_for(timeout: int | float | None) -> float:
        default = runtime.socket_default_timeout if runtime else 10.0
        maximum = runtime.socket_max_timeout if runtime else 300.0
        duration = _finite_number(default if timeout is None else timeout, "Timeout")
        if not 0 < duration <= maximum:
            raise ValueError(
                f"Timeout must be greater than 0 and at most {maximum:g} seconds."
            )
        return duration

    def byte_limit_for(max_bytes: int | None, label: str) -> int:
        default = runtime.socket_default_max_bytes if runtime else 1_048_576
        maximum = runtime.socket_max_bytes if runtime else 67_108_864
        return _positive_integer(
            default if max_bytes is None else max_bytes, label, maximum
        )

    def connect(
        host: str,
        port: int,
        timeout: int | float | None = None,
    ) -> TcpStream:
        address = validate_host(host)
        port_number = validate_port(port)
        if port_number == 0:
            raise ValueError("Port must be between 1 and 65535 for connect.")
        duration = timeout_for(timeout)
        try:
            connection = _socket.create_connection(
                (address, port_number), timeout=duration
            )
        except TimeoutError as error:
            raise StdLibError(
                "timeout",
                f"Socket connect exceeded its {duration:g}-second timeout.",
                "timeout-error",
            ) from error
        except OSError as error:
            raise StdLibError(
                "socket", f"Socket connect failed: {error}", "socket-error"
            ) from error
        connection.settimeout(duration)
        stream = TcpStream(connection, duration)
        if runtime is not None:
            runtime.register_resource(stream)
        return stream

    def listen(
        host: str,
        port: int = 0,
        backlog: int = 16,
        timeout: int | float | None = None,
    ) -> TcpListener:
        address = validate_host(host)
        port_number = validate_port(port)
        if isinstance(backlog, bool) or not isinstance(backlog, int):
            raise TypeError("Backlog must be an integer.")
        if not 1 <= backlog <= 1024:
            raise ValueError("Backlog must be between 1 and 1024.")
        duration = timeout_for(timeout)
        try:
            listener = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
            try:
                listener.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
                listener.bind((address, port_number))
                listener.listen(backlog)
            except BaseException:
                listener.close()
                raise
        except OSError as error:
            raise StdLibError(
                "socket", f"Socket listen failed: {error}", "socket-error"
            ) from error
        listener.settimeout(duration)
        result = TcpListener(listener, duration)
        if runtime is not None:
            runtime.register_resource(result)
        return result

    def accept(
        listener: TcpListener,
        timeout: int | float | None = None,
    ) -> TcpStream:
        if not isinstance(listener, TcpListener):
            raise TypeError("Expected a socket listener from listen or listen_async.")
        stream = listener.accept(timeout)
        if runtime is not None:
            runtime.register_resource(stream)
        return stream

    def _stream(value: Any) -> TcpStream:
        if not isinstance(value, TcpStream):
            raise TypeError("Expected a TCP stream from connect or accept.")
        return value

    def _listener(value: Any) -> TcpListener:
        if not isinstance(value, TcpListener):
            raise TypeError("Expected a TCP listener from listen or listen_async.")
        return value

    def send(
        stream: TcpStream,
        data: str | bytes | bytearray,
        max_bytes: int | None = None,
    ) -> int:
        limit = byte_limit_for(max_bytes, "Send limit")
        return _stream(stream).send(data, limit)

    def receive(
        stream: TcpStream,
        max_bytes: int | None = None,
    ) -> bytes:
        limit = (
            byte_limit_for(max_bytes, "Receive limit")
            if max_bytes is not None
            else min(_DEFAULT_SOCKET_CHUNK, byte_limit_for(None, "Receive limit"))
        )
        return _stream(stream).receive(limit)

    def close(resource: TcpStream | TcpListener) -> None:
        if not isinstance(resource, (TcpStream, TcpListener)):
            raise TypeError("Expected a TCP stream or listener.")
        if runtime is not None:
            runtime.close_resource(resource)
        else:
            resource.close()
        return None

    def listener_address(listener: TcpListener) -> dict[str, Any]:
        return _listener(listener).address()

    def peer_address(stream: TcpStream) -> dict[str, Any]:
        address = _stream(stream).peer_address
        if not address:
            return {"host": "", "port": 0}
        return {"host": address[0], "port": address[1]}

    functions: dict[str, Callable[..., Any]] = {
        "connect": connect,
        "listen": listen,
        "accept": accept,
        "send": send,
        "receive": receive,
        "close": close,
        "listener_address": listener_address,
        "peer_address": peer_address,
    }
    for name in ("connect", "listen", "accept", "send", "receive", "close"):
        functions[f"{name}_async"] = async_variant(
            runtime, f"std.socket.{name}_async", functions[name]
        )
    return functions
