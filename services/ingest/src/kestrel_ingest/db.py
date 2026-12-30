"""Database connections from a postgres:// URL, through pg8000 (decision 0001: no psycopg).

pg8000 does not read libpq's `sslmode`, so this module does (decision 0029). `require` encrypts
without checking the certificate, as libpq does, unless `sslrootcert` names a CA file.
`verify-ca` and `verify-full` check it against `sslrootcert`, or the system's trusted roots.
`disable` never uses TLS. No `sslmode` keeps pg8000's default (TLS if the server offers it),
which is only right for the local database. `allow` and `prefer` are refused.
"""

from __future__ import annotations

import os
import socket
import ssl
import struct
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pg8000.core
import pg8000.dbapi
from pg8000.converters import make_params


def ssl_context(sslmode: str, rootcert: str = "") -> ssl.SSLContext | bool | None:
    """pg8000's ssl_context for a libpq `sslmode` and optional `sslrootcert`.

    None keeps pg8000's default (try TLS, fall back to plain text), False never tries TLS.
    """
    if sslmode == "":
        return None
    if sslmode == "disable":
        return False
    if sslmode == "require" and not rootcert:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if sslmode in ("require", "verify-ca", "verify-full"):
        # As in libpq, require with a root certificate checks the certificate like verify-ca.
        ctx = ssl.create_default_context(cafile=rootcert or None)
        ctx.check_hostname = sslmode == "verify-full"
        return ctx
    # pg8000 cannot fall back between SSL and plain text, so allow and prefer are refused.
    raise ValueError(
        f"unsupported sslmode {sslmode!r}: use disable, require, verify-ca, or verify-full"
    )


# Supavisor listens on 5432 in session mode and on 6543 in transaction mode (decision 0340).
SESSION_PORT = 5432
TRANSACTION_PORT = 6543
POOL_MODE_VAR = "KESTREL_POOL_MODE"


def pooled_port(host: str, port: int, *, session: bool = False) -> int:
    """The port to connect to. With KESTREL_POOL_MODE=transaction, a connection to the Supabase
    session pooler goes to its transaction pooler instead, so the connection holds a server
    connection only while a transaction is open, not while the process waits on the network
    (decision 0340). `session=True` keeps the session pooler, for a caller that keeps state on
    the server between transactions: a session-level SET or a temporary table. Any other host
    or port is left alone."""
    if (
        session
        or os.environ.get(POOL_MODE_VAR, "").strip().lower() != "transaction"
        or port != SESSION_PORT
        or not host.endswith(".pooler.supabase.com")
    ):
        return port
    return TRANSACTION_PORT


def connect_kwargs(url: str, *, session: bool = False) -> dict[str, Any]:
    """pg8000 connect() arguments for a postgres:// URL, including its sslmode."""
    parts = urlparse(url)
    query = parse_qs(parts.query)
    sslmode = query.get("sslmode", [""])[-1]
    rootcert = query.get("sslrootcert", [""])[-1]
    host = parts.hostname or "localhost"
    return {
        "host": host,
        "port": pooled_port(host, parts.port or SESSION_PORT, session=session),
        "database": parts.path.lstrip("/"),
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "ssl_context": ssl_context(sslmode, rootcert),
    }


class Connection(pg8000.dbapi.Connection):  # type: ignore[misc]  # pg8000 is untyped
    """A pg8000 connection that runs each extended-protocol statement in one round trip, and
    sends a transaction's `begin` and its deferred writes along with the next statement.

    pg8000 1.31 sends Parse, then Describe, then Bind with Execute, each followed by a Sync and
    a wait for the server. Every statement with parameters, and every commit and rollback, so
    costs three round trips. Over the 56 ms link from the archbox to the pooler that made each
    write three times slower than the network needs (decision 0105). This sends the same
    messages with one Sync at the end, as libpq does. The server answers in order
    (ParseComplete, ParameterDescription, RowDescription or NoData, BindComplete, the rows,
    CommandComplete, ReadyForQuery), and pg8000's message loop reads them all. After an error
    the server skips to the Sync, so the error is raised once and the connection stays usable.

    Queued messages (decision 0364): pg8000 opens each transaction with its own `begin`, one
    round trip before the first statement. Here the `begin` is written but not sent, and goes
    out with that first statement. `execute_deferred` does the same for a write whose answer
    the caller does not need (no rows, no row count): it is written now and its answer read
    with the next statement's. Each queued message keeps its own Sync, so the server answers
    each one in turn. The first error among them is raised by that next statement (or by the
    commit, which then commits nothing: the server rolled the failed transaction back), and a
    rollback discards them. A transaction with queued messages counts as open, so a lease
    never closes the connection under them.

    `execute_prefetch` queues a read the same way and keeps its answer: when the caller later
    runs the same statement with the same parameters in the same transaction, it gets that
    answer without a round trip. The rows are as of the point the read was queued, so a
    caller prefetches only reads that nothing it writes in between can change. Unused answers
    are dropped at commit and rollback.

    tests/test_db_round_trips.py checks the round trips and fails if a pg8000 upgrade moves the
    names this uses.
    """

    MAX_QUEUED = 64  # queued messages before they are sent anyway

    def _queued(self) -> list[Any]:
        queued: list[Any] = self.__dict__.setdefault("_kestrel_queued", [])
        return queued

    @property
    def _in_transaction(self) -> bool:
        if self.__dict__.get("_kestrel_queued"):
            return True
        return bool(pg8000.dbapi.Connection._in_transaction.fget(self))

    def _write_unnamed(self, statement: str, vals: Any, oids: Any, stream: Any) -> Any:
        context = pg8000.core.Context(statement, stream=stream)
        self.send_PARSE(pg8000.core.NULL_BYTE, statement, oids)
        self.send_DESCRIBE_STATEMENT(pg8000.core.NULL_BYTE)
        self.send_BIND(pg8000.core.NULL_BYTE, make_params(self.py_types, vals))
        self.send_EXECUTE()
        pg8000.core._write(self._sock, pg8000.core.SYNC_MSG)
        return context

    def _prefetched(self) -> dict[tuple[str, str], Any]:
        found: dict[tuple[str, str], Any] = self.__dict__.setdefault("_kestrel_prefetched", {})
        return found

    def _send(self) -> None:
        try:
            pg8000.core._flush(self._sock)
        except AttributeError as e:
            if self._sock is None:
                raise pg8000.dbapi.InterfaceError("connection is closed") from e
            raise

    def _answer(self, context: Any = None, *, keep_errors: bool = True) -> None:
        """After a send: read the queued messages' answers in order, then this context's (if
        any). The first error is raised (a queued one first), unless `keep_errors` is false
        (a rollback)."""
        queued = self._queued()
        first: BaseException | None = None
        while queued:
            try:
                self.handle_messages(queued.pop(0))
            except pg8000.dbapi.DatabaseError as e:
                first = first or e
        if context is not None:
            try:
                self.handle_messages(context)
            except pg8000.dbapi.Error as e:  # a commit after a queued error: InterfaceError
                first = first or e
        if first is not None and keep_errors:
            raise first

    def execute_simple(self, statement: str) -> Any:
        if statement == "begin transaction" and not self.autocommit:
            # Written now, sent with the transaction's first statement.
            context = pg8000.core.Context(statement)
            self.send_QUERY(statement)
            self._queued().append(context)
            return context
        context = pg8000.core.Context(statement)
        self.send_QUERY(statement)
        self._send()
        self._answer(context)
        return context

    def execute_unnamed(  # type: ignore[no-untyped-def]
        self, statement, vals=(), oids=(), stream=None
    ):
        prefetched = self._prefetched()
        if statement in ("commit", "rollback"):
            prefetched.clear()
        elif prefetched and stream is None and not oids:
            ready = prefetched.pop((statement, repr(vals)), None)
            if ready is not None:
                if any(q is ready for q in self._queued()):  # not answered yet: send the queue
                    self._send()
                    self._answer()
                return ready
        context = self._write_unnamed(statement, vals, oids, stream)
        self._send()
        self._answer(context)
        return context

    def execute_prefetch(self, statement: str, vals: Any = ()) -> None:
        """Queue a read whose answer a later identical statement takes (class docstring)."""
        queued = self._queued()
        if not self._in_transaction and not self.autocommit:
            self.execute_simple("begin transaction")
        context = self._write_unnamed(statement, vals, (), None)
        queued.append(context)
        self._prefetched()[(statement, repr(vals))] = context
        if len(queued) >= self.MAX_QUEUED:
            self._send()
            self._answer()

    def execute_deferred(self, statement: str, vals: Any = ()) -> None:
        """Write a statement whose answer the caller does not need; it is sent with the next
        statement (or commit), which raises its error, if any. Opens the transaction first,
        as a cursor would."""
        queued = self._queued()
        if not self._in_transaction and not self.autocommit:
            self.execute_simple("begin transaction")
        queued.append(self._write_unnamed(statement, vals, (), None))
        if len(queued) >= self.MAX_QUEUED:
            self._send()
            self._answer()

    def rollback(self) -> None:
        self._prefetched().clear()
        if not self._in_transaction:
            return
        context = self._write_unnamed("rollback", (), (), None)
        self._send()
        self._answer(context, keep_errors=False)


def defer(cur: Any, operation: str, args: Any = ()) -> None:
    """Run a write whose rows and row count the caller never reads. On a `Connection` (directly
    or through a lease) it is sent with the next statement, saving a round trip (decision
    0364); on any other connection it runs now. Never read `cur.rowcount` after it."""
    if hasattr(cur, "defer"):  # a lease.LeasedCursor
        cur.defer(operation, args)
        return
    conn = getattr(cur, "_c", None)
    if isinstance(conn, Connection):
        statement, vals = pg8000.dbapi.convert_paramstyle(pg8000.dbapi.paramstyle, operation, args)
        conn.execute_deferred(statement, vals)
        return
    cur.execute(operation, args)


def prefetch(cur: Any, operation: str, args: Any = ()) -> None:
    """Queue a read that a later `cur.execute(operation, args)` in this transaction will take
    without a round trip (decision 0364). Only for a read that nothing written in between can
    change. On a connection other than `Connection`, nothing happens and the later execute
    reads as usual."""
    if hasattr(cur, "prefetch"):  # a lease.LeasedCursor
        cur.prefetch(operation, args)
        return
    conn = getattr(cur, "_c", None)
    if isinstance(conn, Connection):
        statement, vals = pg8000.dbapi.convert_paramstyle(pg8000.dbapi.paramstyle, operation, args)
        conn.execute_prefetch(statement, vals)


def on_transaction_pooler(host: str, port: int) -> bool:
    """True for a connection to the Supabase transaction pooler. Such a connection holds a
    server connection only while a transaction is open, so an idle one costs the database
    nothing and is worth keeping across a network wait (K-287, decision 0365)."""
    return port == TRANSACTION_PORT and host.endswith(".pooler.supabase.com")


def connect(url: str, *, session: bool = False) -> Any:
    """Connect. `session=True` for a caller that keeps server state between transactions
    (see `pooled_port`). The connection's `transaction_pooled` says whether it went to the
    transaction pooler (`on_transaction_pooler`)."""
    kwargs = connect_kwargs(url, session=session)
    conn = Connection(**kwargs)
    conn.transaction_pooled = on_transaction_pooler(kwargs["host"], kwargs["port"])
    return conn


# struct tcp_info (linux/tcp.h): tcpi_bytes_received is the u64 at byte 128 (Linux 4.1 and later).
_TCPI_BYTES_RECEIVED = 128


def bytes_received(conn: Any) -> tuple[int, int] | None:
    """The bytes the kernel has received on a pg8000 connection's socket so far, with the socket's
    id so a caller can tell a reconnect (K-1050). TLS and protocol overhead are included, as on
    the database's egress meter. One `getsockopt` (Linux `TCP_INFO`); None when the connection has
    no TCP socket or the platform cannot say."""
    sock = getattr(conn, "_usock", None)
    if not isinstance(sock, socket.socket) or not hasattr(socket, "TCP_INFO"):
        return None
    try:
        info = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 256)
    except (OSError, ValueError):
        return None
    if not isinstance(info, bytes) or len(info) < _TCPI_BYTES_RECEIVED + 8:
        return None
    return id(sock), int(struct.unpack_from("=Q", info, _TCPI_BYTES_RECEIVED)[0])
