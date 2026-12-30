"""The K-105 test kit for fast adapters (decision 0149, section 1).

Every fast adapter ships four tests on fixtures recorded once from the real source (rule 14):
parser fixtures, idempotency, change detection, and backfill silence. This kit gives them the
same shape:

* `ReplayHttp`: answers from recorded bodies, with ETag and Last-Modified, and honours a
  conditional GET with 304. An unrecorded URL fails the test, so a test never reaches the live
  source.
* `FakeFtp`: an in-memory FTP server for `FtpClient(connect=...)`.
* `run_events` and `count`: what a run wrote.
* `assert_silent_backfill`, `assert_idempotent`, `assert_changes`: the three database checks.
"""

from __future__ import annotations

import ftplib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.runner import RunResult


@dataclass
class Recorded:
    body: bytes
    media_type: str = "application/json"
    etag: str | None = None
    last_modified: str | None = None
    status: int = 200
    disposition: str | None = None  # Content-Disposition, for a file that names its version


class Unrecorded(AssertionError):
    pass


@dataclass
class ReplayHttp:
    """Recorded responses by URL. `routes` may be changed between runs to play the next day."""

    routes: dict[str, Recorded]
    urls: list[str] = field(default_factory=list)

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        **_: Any,
    ) -> Response:
        self.urls.append(url)
        if url not in self.routes:
            raise Unrecorded(f"no recorded response for {url} (rule 14: never the live source)")
        r = self.routes[url]
        if (etag and r.etag == etag) or (last_modified and r.last_modified == last_modified):
            return Response(url, 304, None, b"", r.etag, r.last_modified)
        return Response(url, r.status, r.media_type, r.body, r.etag, r.last_modified, r.disposition)

    def head(self, url: str) -> Response:
        """The recorded status and headers, with no body."""
        self.urls.append(f"HEAD {url}")
        if url not in self.routes:
            raise Unrecorded(f"no recorded response for {url} (rule 14: never the live source)")
        r = self.routes[url]
        return Response(url, r.status, r.media_type, b"", r.etag, r.last_modified, r.disposition)

    def post(
        self,
        url: str,
        body: bytes,
        content_type: str,
        *,
        headers: Mapping[str, str] | None = None,
        **_: Any,
    ) -> Response:
        """The recorded POST answer; the body and headers only choose nothing, the URL does."""
        del content_type, headers
        self.urls.append(url)
        if url not in self.routes:
            raise Unrecorded(f"no recorded response for {url} (rule 14: never the live source)")
        r = self.routes[url]
        return Response(url, r.status, r.media_type, r.body, r.etag, r.last_modified, r.disposition)


@dataclass
class FakeFtp:
    """Files by path, each with an MDTM stamp ('20261126041200'). Records the login and
    every command."""

    files: Mapping[str, tuple[bytes, str]]
    commands: list[str] = field(default_factory=list)
    login_args: tuple[str, str] | None = None
    host: str = ""

    def connect(self, host: str, timeout: float) -> FakeFtp:
        self.host = host
        return self

    def login(self, user: str, passwd: str) -> str:
        self.login_args = (user, passwd)
        return "230 Login successful."

    def sendcmd(self, cmd: str) -> str:
        self.commands.append(cmd)
        verb, _, arg = cmd.partition(" ")
        if verb == "CLNT":
            raise ftplib.error_perm("500 Unknown command.")
        if verb == "MDTM":
            if arg not in self.files:
                raise ftplib.error_perm("550 Could not get file modification time.")
            return f"213 {self.files[arg][1]}"
        raise ftplib.error_perm(f"500 {verb} not supported here")

    def retrbinary(self, cmd: str, callback: Callable[[bytes], Any]) -> str:
        self.commands.append(cmd)
        path = cmd.partition(" ")[2]
        if path not in self.files:
            raise ftplib.error_perm("550 Failed to open file.")
        body = self.files[path][0]
        for i in range(0, len(body), 7):  # several blocks, as a real transfer
            callback(body[i : i + 7])
        return "226 Transfer complete."

    def nlst(self, path: str) -> list[str]:
        """The full paths one level under `path`, files and folders, as the TLO server answers
        NLST (K-110). An empty or missing folder answers 550, as an FTP server may."""
        self.commands.append(f"NLST {path}")
        prefix = path.rstrip("/") + "/"
        names = {p[len(prefix) :].split("/")[0] for p in self.files if p.startswith(prefix)}
        if not names:
            raise ftplib.error_perm("550 No files found.")
        return [prefix + n for n in sorted(names)]

    def quit(self) -> str:
        self.commands.append("QUIT")
        return "221 Goodbye."

    def close(self) -> None:
        pass


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    n = int(cur.fetchone()[0])
    conn.commit()
    return n


def run_events(conn: Any, run_id: int) -> list[tuple[str, str]]:
    """(bill, event type) for every event a run recorded, sorted."""
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, e.type from core.bill_events e"
        " join core.bills b on b.id = e.bill_id where e.run_id = %s order by 1, 2",
        (run_id,),
    )
    rows = [(str(r[0]), str(r[1])) for r in cur.fetchall()]
    conn.commit()
    return rows


def run_kind(conn: Any, run_id: int) -> str:
    cur = conn.cursor()
    cur.execute("select kind from ingest.runs where id = %s", (run_id,))
    kind = str(cur.fetchone()[0])
    conn.commit()
    return kind


def assert_silent_backfill(conn: Any, result: RunResult | None) -> None:
    """A first run is a backfill and records no events, so no alert can be delivered (rule 5:
    every delivery comes from one event)."""
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    assert result.counts["changed"] > 0, "the backfill wrote nothing"


def assert_idempotent(conn: Any, result: RunResult | None) -> None:
    """A run that processed payloads already committed writes no events."""
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_events(conn, result.run_id) == []


def assert_changes(conn: Any, result: RunResult | None, expected: list[tuple[str, str]]) -> None:
    """A run over a before-and-after fixture pair records exactly these events."""
    assert result is not None and result.status == "succeeded", result and result.errors
    assert run_kind(conn, result.run_id) == "live"
    assert run_events(conn, result.run_id) == sorted(expected)
