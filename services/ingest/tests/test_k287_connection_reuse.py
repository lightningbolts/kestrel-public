"""K-287 (decision 0365): hold database and HTTP connections only as long as they cost something.

Each test measures one of the counts decision 0365 states before and after: database connects
per run, round trips per HTTP request and per raw object, and process starts per job. Nothing
here reaches the network: HTTP goes to a server on 127.0.0.1, and the database tests use the
local one.
"""

from __future__ import annotations

import gzip
import os
import subprocess
import threading
import time
import urllib.error
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pg8000.core
import pytest
from kestrel_ingest import http, keepalive
from kestrel_ingest.db import connect, on_transaction_pooler
from kestrel_ingest.fast.live import CountingClient, RunContext, run_cycle
from kestrel_ingest.lease import LeasedConnection
from kestrel_ingest.pipeline import run_guard, runs
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import R2RawStore

ROOT = Path(__file__).resolve().parents[3]
RUN_SH = ROOT / "infra" / "worker" / "run.sh"
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
URL = f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{BASE}"


# --- 1. a lease on the transaction pooler keeps its connection through a long wait -------------


class FakeCursor:
    def __init__(self, conn: FakeConn) -> None:
        self.conn = conn

    def execute(self, sql: str, args: Any = (), stream: Any = None) -> None:
        assert not self.conn.closed
        self.conn._in_transaction = True
        self.conn.statements.append(sql)

    def fetchone(self) -> tuple[Any, ...]:
        return (1,)


class FakeConn:
    """A pg8000 stand-in; `transaction_pooled` as db.connect sets it."""

    def __init__(self, pooled: bool) -> None:
        self.transaction_pooled = pooled
        self.closed = False
        self._in_transaction = False
        self._sock = object()
        self.statements: list[str] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self._in_transaction = False

    def rollback(self) -> None:
        self._in_transaction = False

    def close(self) -> None:
        self.closed = True


class _Page:
    def __init__(self, url: str, body: bytes) -> None:
        self.status = 200
        self.headers = self
        self.url = url
        self._body = body

    def get_content_type(self) -> str:
        return "text/html"

    def get(self, name: str) -> None:
        return None

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Page:
        return self

    def __exit__(self, *_: object) -> None:
        return None


# The replay runs at 1/SCALE of real time: Nebraska's Crawl-delay of 3 seconds against the
# lease's grace of 2 seconds becomes 0.1 against 0.067, the same ratio.
SCALE = 30.0
BILLS = 6


def _replay_nebraska(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pooled: bool) -> int:
    """A replayed live run: robots.txt with `Crawl-delay: 3`, then each bill's page fetched and
    its row written and committed. Returns the run's database connects."""
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    robots = b"User-agent: *\nCrawl-delay: 3\n"

    def urlopen(request: Any, timeout: float = 0, **_: Any) -> _Page:
        url = request.full_url
        return _Page(url, robots if url.endswith("/robots.txt") else b"<html>bill</html>")

    real_sleep = time.sleep
    monkeypatch.setattr(http, "_urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", lambda s: real_sleep(s / SCALE))
    monkeypatch.setattr(http, "_wait_shared", lambda host, gap: False)  # in-process spacing
    lease = LeasedConnection(lambda: FakeConn(pooled), grace=2.0 / SCALE)
    client = http.PoliteClient("Kestrel/test")

    def work(ctx: RunContext) -> None:
        for n in range(1, BILLS + 1):
            ctx.client.get(f"https://nebraskalegislature.gov/bills/view_bill.php?DocumentID={n}")
            ctx.conn.cursor().execute("insert into core.bills default values")
            ctx.conn.commit()

    monkeypatch.setattr("kestrel_ingest.fast.live.start_run", lambda *a: 1)
    monkeypatch.setattr("kestrel_ingest.fast.live.finish_run", lambda *a: None)
    result = run_cycle(
        lease,
        CountingClient(client),
        object(),  # type: ignore[arg-type]  # the run stores nothing raw
        source="ne-legislature",
        jurisdiction_id="ocd-jurisdiction/country:us/state:ne/government",
        kind="replay",
        now=datetime.now(UTC),
        today=datetime.now(UTC).date(),
        session=True,
        work=work,
    )
    assert client.interval("nebraskalegislature.gov") == 3.0
    return int(result.counts["db_connects"])


def test_a_replayed_run_with_a_3_second_crawl_delay_makes_one_connect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _replay_nebraska(monkeypatch, tmp_path, pooled=True) == 1


def test_on_the_session_pooler_each_long_wait_still_gives_it_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Session mode keeps decision 0310's behavior: the connection goes back during every wait
    past the grace, so each bill's write opens a new one (the before count)."""
    assert _replay_nebraska(monkeypatch, tmp_path, pooled=False) == BILLS


def test_a_lease_can_be_told_either_way() -> None:
    held = LeasedConnection(lambda: FakeConn(False), grace=0.01, keep_on_wait=True)
    held.cursor().execute("select 1")
    held.commit()
    with held.waiting():
        time.sleep(0.05)
    assert held.connected and held.releases == 0


def test_only_the_transaction_pooler_counts_as_pooled() -> None:
    assert on_transaction_pooler("aws-0-us-east-2.pooler.supabase.com", 6543)
    assert not on_transaction_pooler("aws-0-us-east-2.pooler.supabase.com", 5432)
    assert not on_transaction_pooler("localhost", 6543)
    c = connect(URL)
    try:
        assert c.transaction_pooled is False  # the local database holds a backend per client
    finally:
        c.close()


# --- 2. pacing -----------------------------------------------------------------------------------


def test_a_pacing_connection_on_the_transaction_pooler_is_not_reaped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = FakeConn(pooled=True)
    monkeypatch.setattr(http, "_pacing", conn)
    monkeypatch.setattr(http, "_pacing_used", 100.0)
    assert not http._close_idle_pacing(now=100.0 + 10 * http.PACING_IDLE_SECONDS)
    assert http._pacing is conn and not conn.closed


def test_the_slot_pad_is_the_measured_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    """Decision 0079 padded every slot by 0.25 s, so 1 request a second became 0.8. The pad
    now follows the reservation's own round trip, which bounds how late its reply can land."""
    monkeypatch.setattr(http, "_rtts", http.deque(maxlen=http._RTT_SAMPLES))
    assert http._margin() == http._DB_MARGIN  # nothing measured yet: the old pad
    for rtt in (0.012, 0.055, 0.031):
        http._rtts.append(rtt)
    assert http._margin() == 0.055
    http._rtts.append(0.001)
    assert http._margin() == 0.055  # the longest of the recent ones
    monkeypatch.setattr(http, "_rtts", http.deque([0.001], maxlen=http._RTT_SAMPLES))
    assert http._margin() == http._MARGIN_MIN
    monkeypatch.setattr(http, "_rtts", http.deque([3.0], maxlen=http._RTT_SAMPLES))
    assert http._margin() == http._DB_MARGIN  # never more than the old pad


def test_the_shared_reservation_measures_its_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KESTREL_SHARED_PACING", "1")
    monkeypatch.setenv("KESTREL_NORMALIZER_DATABASE_URL", URL)
    monkeypatch.setattr(http, "_rtts", http.deque(maxlen=http._RTT_SAMPLES))
    monkeypatch.setattr(http, "_pacing", None)
    host = f"k287-{os.getpid()}.example"
    try:
        assert http._wait_db(host, 0.01)
        assert http._wait_db(host, 0.01)
        assert len(http._rtts) == 2 and http._margin() < http._DB_MARGIN
    finally:
        c = connect(f"postgres://kestrel:kestrel@{HOST}:5432/{BASE}")
        c.cursor().execute("delete from ingest.host_pacing where host = %s", (host,))
        c.commit()
        c.close()
        if http._pacing is not None:
            http._pacing.close()
        http._pacing = None


def test_threads_for_different_hosts_do_not_wait_on_each_other(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setattr(http, "_wait_shared", lambda host, gap: False)
    client = http.PoliteClient("Kestrel/test", min_interval=0.6)
    client._wait("slow.example")  # its next request must wait 0.6 s
    client._wait("fast.example")
    done: dict[str, float] = {}
    start = time.monotonic()

    def go(host: str) -> None:
        client._wait(host)
        done[host] = time.monotonic() - start

    slow = threading.Thread(target=go, args=("slow.example",))
    slow.start()
    time.sleep(0.05)  # the slow host's thread now sleeps for its gap
    go("other.example")  # a new host: no gap at all
    slow.join()
    assert done["other.example"] < 0.3 < done["slow.example"]


# --- 3. robots.txt kept on disk ------------------------------------------------------------------


def _robots_site(monkeypatch: pytest.MonkeyPatch, status: int = 200) -> list[str]:
    seen: list[str] = []

    def urlopen(request: Any, timeout: float = 0, **_: Any) -> Any:
        seen.append(request.full_url)
        if request.full_url.endswith("/robots.txt") and status >= 400:
            raise urllib.error.HTTPError(
                request.full_url,
                status,
                "x",
                _Page("", b""),
                None,  # type: ignore[arg-type]
            )
        body = b"User-agent: *\nDisallow: /private/\nCrawl-delay: 5\n"
        return _Page(request.full_url, body if request.full_url.endswith("robots.txt") else b"p")

    monkeypatch.setattr(http, "_urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return seen


def test_a_new_process_reads_robots_txt_from_disk(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    seen = _robots_site(monkeypatch)
    http.PoliteClient("Kestrel/test").get("https://leg.example.gov/a")
    assert seen == ["https://leg.example.gov/robots.txt", "https://leg.example.gov/a"]
    seen.clear()
    later = http.PoliteClient("Kestrel/test")  # the next start
    later.get("https://leg.example.gov/b")
    assert seen == ["https://leg.example.gov/b"]  # one request fewer per start
    with pytest.raises(http.RobotsDisallowed):
        later.get("https://leg.example.gov/private/x")  # the rules came from the copy
    assert later.interval("leg.example.gov") == 5.0  # and so did the Crawl-delay


def test_a_copy_older_than_a_day_is_asked_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    assert http.ROBOTS_CACHE_SECONDS <= 24 * 3600
    seen = _robots_site(monkeypatch)
    http.PoliteClient("Kestrel/test").get("https://leg.example.gov/a")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + http.ROBOTS_CACHE_SECONDS + 1)
    seen.clear()
    http.PoliteClient("Kestrel/test").get("https://leg.example.gov/a")
    assert seen[0] == "https://leg.example.gov/robots.txt"


def test_a_server_error_is_never_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    seen = _robots_site(monkeypatch, status=503)
    with pytest.raises(http.RobotsUnavailable):
        http.PoliteClient("Kestrel/test").get("https://leg.example.gov/a")
    with pytest.raises(http.RobotsUnavailable):  # the next start asks again, and fails closed
        http.PoliteClient("Kestrel/test").get("https://leg.example.gov/a")
    assert seen == ["https://leg.example.gov/robots.txt"] * 2
    assert not (tmp_path / "robots").exists() or not any((tmp_path / "robots").iterdir())


def test_a_failed_fetch_is_never_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))

    def down(request: Any, timeout: float = 0, **_: Any) -> Any:
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(http, "_urlopen", down)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    for _ in range(2):
        with pytest.raises(OSError):
            http.PoliteClient("Kestrel/test").get("https://leg.example.gov/a")
    assert not (tmp_path / "robots").exists()


def test_no_rate_dir_no_copy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A test or a one-off command without KESTREL_RATE_DIR never writes the workers' copies."""
    monkeypatch.delenv("KESTREL_RATE_DIR", raising=False)
    assert http._robots_cache_path("https://leg.example.gov/robots.txt") is None


# --- 4. kept-open HTTP connections ---------------------------------------------------------------


class _Site(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    connections: list[int] = []
    requests: list[tuple[str, str, str | None]] = []
    store: dict[str, bytes] = {}

    def setup(self) -> None:
        super().setup()
        type(self).connections.append(id(self))

    def log_message(self, *_: Any) -> None:
        return None

    def _send(self, status: int, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        type(self).requests.append(("GET", self.path, self.headers.get("Accept-Encoding")))
        if self.path == "/robots.txt":
            self._send(404, b"")
        elif self.path == "/moved":
            self._send(302, b"", {"Location": "/page"})
        elif self.path == "/page":
            plain = b"<html>" + b"bill text " * 200 + b"</html>"
            if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                self._send(200, gzip.compress(plain), {"Content-Encoding": "gzip", "ETag": '"1"'})
            else:
                self._send(200, plain, {"ETag": '"1"'})
        elif self.path.startswith("/bucket/"):
            body = type(self).store.get(self.path)
            self._send(200 if body is not None else 404, body or b"")
        else:
            self._send(200, b"ok")

    def do_HEAD(self) -> None:  # noqa: N802
        type(self).requests.append(("HEAD", self.path, None))
        self._send(200 if self.path in type(self).store else 404, b"")

    def do_PUT(self) -> None:  # noqa: N802
        type(self).requests.append(("PUT", self.path, None))
        n = int(self.headers.get("Content-Length") or 0)
        type(self).store[self.path] = self.rfile.read(n)
        self._send(200, b"")


@pytest.fixture
def site() -> Iterator[str]:
    _Site.connections = []
    _Site.requests = []
    _Site.store = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def quiet(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    monkeypatch.setattr(http, "POOL", keepalive.Pool())


def test_requests_to_one_host_share_one_connection(site: str, quiet: None) -> None:
    """Before: urllib opened a connection for robots.txt and one for every request, 6 here.
    After: one for all of them."""
    client = http.PoliteClient("Kestrel/test", min_interval=0)
    for n in range(5):
        assert client.get(f"{site}/bill/{n}").body == b"ok"
    assert len(_Site.requests) == 6  # robots.txt and the five pages
    assert len(_Site.connections) == 1
    assert http.POOL.connects == 1


def test_a_gzipped_answer_is_stored_exactly_as_a_plain_one(site: str, quiet: None) -> None:
    client = http.PoliteClient("Kestrel/test", min_interval=0)
    plain = b"<html>" + b"bill text " * 200 + b"</html>"
    resp = client.get(f"{site}/page")
    assert _Site.requests[-1] == ("GET", "/page", "gzip")  # gzip on the wire
    assert resp.body == plain and resp.etag == '"1"'  # the decoded body: the same SHA-256
    # A conditional GET does not offer gzip, so the server's ETag stays the plain one's.
    client.get(f"{site}/page", etag='"1"')
    assert _Site.requests[-1] == ("GET", "/page", "identity")
    # A caller that asked for gzip keeps the compressed body, as before (decision 0231).
    raw = client.get(f"{site}/page", accept_gzip=True)
    assert gzip.decompress(raw.body) == plain


def test_redirects_are_followed_as_urllib_did(site: str, quiet: None) -> None:
    client = http.PoliteClient("Kestrel/test", min_interval=0)
    resp = client.get(f"{site}/moved")
    assert resp.status == 200 and resp.url == f"{site}/moved"
    assert [p for _, p, _ in _Site.requests][-2:] == ["/moved", "/page"]
    assert len(_Site.connections) == 1


def test_a_server_that_closed_the_idle_connection_gets_one_new_one(site: str, quiet: None) -> None:
    client = http.PoliteClient("Kestrel/test", min_interval=0)
    client.get(f"{site}/a")
    for idle in http.POOL._idle.values():  # the server's idle timeout, from our side
        for entry in idle:
            assert entry.conn.sock is not None
            entry.conn.sock.shutdown(2)
    assert client.get(f"{site}/b").body == b"ok"
    assert [p for _, p, _ in _Site.requests].count("/b") == 1  # sent once to the server


def test_an_error_status_is_still_a_response(site: str, quiet: None) -> None:
    client = http.PoliteClient("Kestrel/test", min_interval=0)
    assert client.get(f"{site}/bucket/missing").status == 404


# --- 5. the R2 store -----------------------------------------------------------------------------


def test_r2_reuses_its_connection_and_asks_about_a_key_once(site: str) -> None:
    """Before: a new TLS connection for the HEAD and another for the PUT of every payload, and
    both again for a payload stored earlier in the run. After: one connection for the process,
    HEAD and PUT for a new key, nothing for a key it has seen."""
    store = R2RawStore("acct", "id", "secret", "bucket", endpoint=site)
    store.put("raw/x/ab/abcd", b"one", "text/html")
    store.put("raw/x/ab/abcd", b"one", "text/html")  # the same content again
    store.put("raw/x/cd/cdef", b"two", "text/html")
    assert [(m, p) for m, p, _ in _Site.requests] == [
        ("HEAD", "/bucket/raw/x/ab/abcd"),
        ("PUT", "/bucket/raw/x/ab/abcd"),
        ("HEAD", "/bucket/raw/x/cd/cdef"),
        ("PUT", "/bucket/raw/x/cd/cdef"),
    ]
    assert len(_Site.connections) == 1
    assert store.get("raw/x/ab/abcd") == b"one"
    fresh = R2RawStore("acct", "id", "secret", "bucket", endpoint=site)
    fresh.put("raw/x/ab/abcd", b"one", "text/html")  # another process: HEAD finds it
    assert _Site.requests[-1][:2] == ("HEAD", "/bucket/raw/x/ab/abcd")
    with pytest.raises(urllib.error.HTTPError):
        store.get("raw/x/none")


# --- 6. store_raw and start_run ------------------------------------------------------------------


class _OrderStore:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def put(self, key: str, body: bytes, media_type: str | None) -> None:
        self.log.append("put")

    def get(self, key: str) -> bytes:
        raise KeyError(key)


class _OrderConn:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def cursor(self) -> _OrderConn:
        return self

    def execute(self, sql: str, args: Any = ()) -> None:
        self.log.append("insert" if sql.startswith("insert") else sql)

    def fetchall(self) -> list[tuple[int]]:
        return [(1,), (2,), (3,)]

    def commit(self) -> None:
        self.log.append("commit")


def test_store_raw_uploads_every_part_before_its_one_statement() -> None:
    log: list[str] = []
    when = datetime.now(UTC)
    raw = RawObject(
        RawRef("wa-wslws", "2025-26/1"),
        tuple(
            RawPart(f"p{i}", f"https://x/{i}", when, 200, "text/xml", b"%d" % i) for i in range(3)
        ),
    )
    ids = runs.store_raw(_OrderConn(log), _OrderStore(log), 7, raw)
    assert log == ["put", "put", "put", "insert", "commit"]
    assert ids == {"p0": 1, "p1": 2, "p2": 3}


@pytest.fixture
def flushes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    count = [0]
    real = pg8000.core._flush

    def counting(sock: Any) -> None:
        count[0] += 1
        real(sock)

    monkeypatch.setattr(pg8000.core, "_flush", counting)
    return count


def test_start_run_writes_its_owner_in_two_round_trips(flushes: list[int]) -> None:
    """Before: the insert, its commit, then a savepoint, the owner update, the release and a
    second commit, 6 round trips. After: the insert with the owner, and its commit."""
    c = connect(URL)
    try:
        before = flushes[0]
        run_id = runs.start_run(c, "k287-test", None, "replay")
        assert flushes[0] - before == 2
        cur = c.cursor()
        cur.execute("select host, pid from ingest.runs where id = %s", (run_id,))
        assert cur.fetchone() == [run_guard.host(), os.getpid()]
        runs.finish_run(c, run_id, "succeeded", {}, [])
    finally:
        c.rollback()
        c.close()
        owner = connect(f"postgres://kestrel:kestrel@{HOST}:5432/{BASE}")
        owner.cursor().execute("delete from ingest.runs where adapter = 'k287-test'")
        owner.commit()
        owner.close()


def test_track_without_owner_writes_nothing() -> None:
    log: list[str] = []
    run_guard.track(_OrderConn(log), -287, owner=False)
    try:
        assert log == []
        assert -287 in run_guard._runs
    finally:
        run_guard.untrack(-287)


def test_maintenance_asks_for_the_session_pooler() -> None:
    text = (ROOT / "services/ingest/src/kestrel_ingest/maintenance.py").read_text()
    assert "connect(url, session=True)" in text


# --- 7. process starts per job (infra/worker/run.sh) ---------------------------------------------


def _stubs(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    (bin_dir / "uv").write_text(
        "#!/usr/bin/env bash\n"
        'echo "uv $* POOL=$KESTREL_POOL_MODE VERSION=$KESTREL_CODE_VERSION" >> "$CALLS"\n'
        'if [[ "$*" == *schema_guard* ]]; then\n'
        "  while [ $# -gt 0 ]; do\n"
        '    if [ "$1" = --sentinel ]; then mkdir -p "$(dirname "$2")"; : > "$2"; fi\n'
        "    shift\n"
        "  done\n"
        "fi\n"
    )
    (bin_dir / "git").write_text('#!/usr/bin/env bash\necho "git $*" >> "$CALLS"\nexit 1\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "CALLS": str(calls),
        "KESTREL_ENV_FILE": str(tmp_path / "none.env"),
        "KESTREL_RATE_DIR": str(tmp_path / "rate"),
        "KESTREL_NORMALIZER_DATABASE_URL": "postgres://u:p@db.example:5432/postgres",
    }


def test_a_second_start_of_the_same_commit_starts_one_process(tmp_path: Path) -> None:
    """Before: every start ran `uv run` twice (the guard, then the job) and the job ran
    `git rev-parse`. After: the first start of a commit runs the guard once; every later
    start runs only the job, and no start runs git."""
    env = _stubs(tmp_path)
    head = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    for _ in range(3):
        subprocess.run(["bash", str(RUN_SH), "python", "-m", "job"], env=env, check=True)
    calls = Path(env["CALLS"]).read_text().splitlines()
    assert [c.split(" POOL=")[0] for c in calls] == [
        calls[0].split(" POOL=")[0],
        "uv run --frozen --no-dev python -m job",
        "uv run --frozen --no-dev python -m job",
        "uv run --frozen --no-dev python -m job",
    ]
    assert "schema_guard --sentinel" in calls[0]
    assert all(c.endswith(f"POOL=transaction VERSION={head}") for c in calls)
    assert not any(c.startswith("git") for c in calls)


def test_another_database_checks_again(tmp_path: Path) -> None:
    env = _stubs(tmp_path)
    subprocess.run(["bash", str(RUN_SH), "true"], env=env, check=True)
    env["KESTREL_NORMALIZER_DATABASE_URL"] = "postgres://u:p@staging.example:5432/postgres"
    subprocess.run(["bash", str(RUN_SH), "true"], env=env, check=True)
    calls = Path(env["CALLS"]).read_text().splitlines()
    assert sum("schema_guard" in c for c in calls) == 2


def test_the_guard_still_skips_a_database_behind_the_code(tmp_path: Path) -> None:
    env = _stubs(tmp_path)
    uv = Path(env["PATH"].split(":")[0]) / "uv"
    uv.write_text(
        '#!/usr/bin/env bash\necho "uv $*" >> "$CALLS"\n[[ "$*" == *schema_guard* ]] && exit 75\n'
    )
    for _ in range(2):
        subprocess.run(["bash", str(RUN_SH), "python", "-m", "job"], env=env, check=True)
    calls = Path(env["CALLS"]).read_text().splitlines()
    assert len(calls) == 2 and all("schema_guard" in c for c in calls)  # no job, no record
