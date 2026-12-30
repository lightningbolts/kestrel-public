"""HTTP/1.1 keep-alive connections per host, from the standard library (K-287, decision 0365).

`urllib.request.urlopen` opens a new TCP connection, and for HTTPS a new TLS session, for every
request, and sends `Connection: close`. A polite client sends at most one request a second to a
host, so the handshake (one round trip for TCP, one or two for TLS) was often most of a
request's time, and the R2 store paid it twice per payload (a HEAD, then a PUT).

`Pool.request` keeps each finished connection for the next request to the same scheme, host,
port and TLS context, for at most `IDLE_SECONDS` (or the server's own `Keep-Alive: timeout`,
less a margin, when it sends a shorter one). A server may still close an idle connection first;
a request on a reused connection that finds it closed before any answer (`RemoteDisconnected`,
a reset, a broken pipe) is sent once more on a new connection. The server answered nothing on
the old one, so the host still sees one request.

Errors keep `urlopen`'s shape: a network error while connecting, sending or waiting for the
status line is raised as `urllib.error.URLError`, so callers that catch it are unchanged. Every
status, including 4xx and 5xx, is returned as a `Reply`; redirects are the caller's to follow
(`kestrel_ingest.http` follows them as urllib did).
"""

from __future__ import annotations

import http.client
import re
import ssl
import threading
import time
import urllib.error
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

# How long an idle connection is kept when the server does not say. Most servers close an idle
# connection after 5 to 75 seconds; a stale one costs one quick retry (module docstring).
IDLE_SECONDS = 30.0
# A server's `Keep-Alive: timeout=N` is used less this margin, so we never send as it closes.
SERVER_TIMEOUT_MARGIN = 1.0

_KEEP_ALIVE_TIMEOUT = re.compile(r"timeout\s*=\s*(\d+)", re.IGNORECASE)
_STALE = (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError)


@dataclass(frozen=True)
class Reply:
    status: int
    headers: http.client.HTTPMessage
    body: bytes


@dataclass
class _Idle:
    conn: http.client.HTTPConnection
    until: float  # clock() after which the connection is not reused


class Pool:
    """Idle connections by (scheme, host, port, TLS context). Safe to share between threads:
    a connection is used by one request at a time."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._idle: dict[tuple[str, str, int, int], list[_Idle]] = {}
        self._lock = threading.Lock()
        # Measures, for the tests and decision 0365.
        self.connects = 0
        self.requests = 0

    def _take(self, key: tuple[str, str, int, int]) -> http.client.HTTPConnection | None:
        now = self.clock()
        with self._lock:
            idle = self._idle.get(key, [])
            while idle:
                entry = idle.pop()
                if entry.until > now:
                    return entry.conn
                entry.conn.close()
        return None

    def _give(
        self, key: tuple[str, str, int, int], conn: http.client.HTTPConnection, keep: float
    ) -> None:
        with self._lock:
            self._idle.setdefault(key, []).append(_Idle(conn, self.clock() + keep))

    def _new(
        self, scheme: str, host: str, port: int, timeout: float, context: ssl.SSLContext | None
    ) -> http.client.HTTPConnection:
        self.connects += 1
        if scheme == "https":
            return http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def close(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, {}
        for entries in idle.values():
            for entry in entries:
                entry.conn.close()

    def request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 60.0,
        context: ssl.SSLContext | None = None,
        max_bytes: int | None = None,
    ) -> Reply:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            raise urllib.error.URLError(f"unknown url type: {scheme}")
        host = parts.hostname or ""
        port = parts.port or (443 if scheme == "https" else 80)
        selector = parts.path or "/"
        if parts.query:
            selector += "?" + parts.query
        key = (scheme, host, port, id(context) if context is not None else 0)
        self.requests += 1
        reused = self._take(key)
        try:
            conn, resp = self._send(reused, key, method, selector, body, headers, timeout, context)
        except _STALE as err:
            if reused is None:
                raise urllib.error.URLError(err) from err
            # The server closed the idle connection: once more on a new one.
            try:
                conn, resp = self._send(
                    None, key, method, selector, body, headers, timeout, context
                )
            except OSError as again:
                raise urllib.error.URLError(again) from again
        except OSError as err:
            raise urllib.error.URLError(err) from err
        try:
            data = resp.read() if max_bytes is None else resp.read(max_bytes + 1)
            if max_bytes is not None and len(data) > max_bytes:
                raise urllib.error.URLError(f"{url}: the answer is over {max_bytes} bytes")
        except BaseException:
            conn.close()
            raise
        if resp.will_close:
            conn.close()
        else:
            self._give(key, conn, _keep_seconds(resp.headers))
        return Reply(resp.status, resp.headers, data)

    def _send(
        self,
        conn: http.client.HTTPConnection | None,
        key: tuple[str, str, int, int],
        method: str,
        selector: str,
        body: bytes | None,
        headers: Mapping[str, str] | None,
        timeout: float,
        context: ssl.SSLContext | None,
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        """Send on `conn` (a new connection when None) and read the status line. Any error
        closes the connection and is raised as is."""
        scheme, host, port, _ = key
        if conn is None:
            conn = self._new(scheme, host, port, timeout, context)
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        try:
            conn.request(method, selector, body=body, headers=dict(headers or {}))
            return conn, conn.getresponse()
        except BaseException:
            conn.close()
            raise


def _keep_seconds(headers: Any) -> float:
    raw = headers.get("Keep-Alive") if headers is not None else None
    m = _KEEP_ALIVE_TIMEOUT.search(raw or "")
    if m is None:
        return IDLE_SECONDS
    return max(0.0, min(IDLE_SECONDS, float(m.group(1)) - SERVER_TIMEOUT_MARGIN))
