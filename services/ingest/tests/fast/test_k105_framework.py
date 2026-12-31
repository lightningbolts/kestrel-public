"""K-105: the shared fast adapter framework (decision 0149, section 1).

A toy adapter below uses every shared part: the registry, the conditional GET and its
validators in the cursor, the FTP fetcher, the request counter, the in-session and due checks,
`run_cycle`, and the test kit's four checks. Its payloads are hand-written
(fixtures/fast_toy/README.md); each real adapter records its own (rule 14).
"""

from __future__ import annotations

import ftplib
import json
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import FAST_ADAPTERS, freshness_rows, primary_sources
from kestrel_ingest.http import FtpClient, PoliteClient, Response, _PacedFTP
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline import precedence
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runner import RunResult, run_refs
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

from . import kit
from .kit import FakeFtp, Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "fast_toy"
PACIFIC = ZoneInfo("America/Los_Angeles")
SOURCE = "toy-fast"
CHANGES = "https://toy.example/changes.json"
FTP_HOST = "ftp.toy.example"


def at(day: date, hour: int = 20, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=PACIFIC).astimezone(UTC)


def read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# --- the toy adapter -----------------------------------------------------------------------------


class ToyAdapter:
    """Bills over FTP, one JSON file each, in WA's 2025-2026 biennium."""

    name = SOURCE
    jurisdictions = [WA]

    def __init__(self, ftp: Any) -> None:
        self.ftp = ftp
        self.raw_sink: Any = None
        self.skipped: list[str] = []

    def changed_since(self, cursor: Cursor) -> list[RawRef]:
        return []

    def next_cursor(self) -> Cursor:
        return Cursor()

    def ref(self, number: int) -> RawRef:
        return RawRef(SOURCE, f"2025-26/{number}", {"number": number})

    def fetch(self, ref: RawRef) -> RawObject:
        url = f"ftp://{FTP_HOST}/bills/{ref.params['number']}.json"
        return RawObject(ref, (fast.get_part(self.ftp, "legislation", url),))

    def parse(self, raw: RawObject) -> list[BillSnapshot]:
        doc = json.loads(raw.part("legislation").body)
        n = int(doc["number"])
        return [
            BillSnapshot(
                source=SOURCE,
                source_key=f"2025-26/HB {n}",
                jurisdiction_id=WA,
                session_identifier="2025-2026",
                bill_type="HB",
                base_number=n,
                identifier=f"HB {n}",
                origin_chamber_id="wa-lower",
                title=doc["title"],
                introduced_on=date.fromisoformat(doc["introduced"]),
                actions=tuple(
                    ActionSnap(
                        acted_on=date.fromisoformat(a["on"]),
                        chamber_id=a["chamber"],
                        actor=a.get("actor", "chamber"),
                        description=a["text"],
                        classification=tuple(a["kinds"]),
                    )
                    for a in doc["actions"]
                ),
            )
        ]


def run_toy(
    conn: Any, http: Any, ftp: Any, store: LocalRawStore, now: datetime
) -> RunResult | None:
    """One cron start of the toy adapter, built only from the shared parts."""
    today = fast.local_today(now, "America/Los_Angeles")
    cursor = load_cursor(conn, SOURCE, WA).value
    session = fast.in_session(conn, WA, today)
    if not fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
    ):
        return None
    kind = "live" if cursor else "backfill"
    seen: dict[str, str] = dict(cursor.get("seen") or {})
    validators: dict[str, dict[str, str]] = dict(cursor.get("validators") or {})
    adapter = ToyAdapter(ftp)

    def work(ctx: fast.RunContext) -> None:
        part = fast.fetch_if_changed(ctx.client, "changes", CHANGES, validators)
        changed: dict[int, str] = {}
        if part is None:
            ctx.counts["unchanged_lists"] += 1
        else:
            ctx.sink(RawObject(RawRef(SOURCE, f"changes/{today}"), (part,)))  # raw first
            for b in json.loads(part.body)["bills"]:
                if seen.get(str(b["number"])) != b["rev"]:
                    changed[int(b["number"])] = b["rev"]
        refs = [adapter.ref(n) for n in sorted(changed)]
        result = run_refs(
            conn, adapter, ctx.store, ctx.run_id, ctx.kind, refs, timezone=PACIFIC.key
        )
        ctx.counts.update(result.counts)
        ctx.errors.extend(result.errors)
        failed = {e["ref"] for e in result.errors}
        for n, rev in changed.items():
            if f"2025-26/{n}" not in failed:
                seen[str(n)] = rev
        save_cursor(
            conn,
            SOURCE,
            WA,
            Cursor({"seen": seen, "validators": validators, "checked_at": now.isoformat()}),
        )

    return fast.run_cycle(
        conn,
        http,
        store,
        source=SOURCE,
        jurisdiction_id=WA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def changes(n: int, etag: str) -> Recorded:
    return Recorded(read(f"changes-{n}.json"), etag=etag, last_modified=None)


def ftp_files(rev_1001: str) -> FakeFtp:
    return FakeFtp(
        {
            "/bills/1001.json": (
                read(f"bill-1001-{rev_1001}.json"),
                "20260211200000" if rev_1001 == "b" else "20260112000000",
            ),
            "/bills/1002.json": (read("bill-1002-a.json"), "20260113000000"),
        }
    )


def ftp_client(fake: FakeFtp) -> FtpClient:
    return FtpClient(
        "Kestrel/test (+https://k.example/bot; bot@k.example)", 0, connect=fake.connect
    )


def in_session(conn: Any) -> None:
    ensure_wa(conn, "2025-2026")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', false,"
        " '2026-01-12', '2026-03-12') on conflict do nothing",
        (WA,),
    )
    conn.commit()


DAY = date(2026, 2, 11)


# --- the toy adapter on the database: the four required checks ----------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    http = ReplayHttp({CHANGES: changes(1, '"v1"')})
    first = run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9))
    kit.assert_silent_backfill(conn, first)
    assert first is not None and first.counts["changed"] == 2
    # Raw first (rule 3): the change list and both bills each have a raw_objects row.
    assert (
        kit.count(conn, "select count(*) from ingest.raw_objects where run_id = %s", first.run_id)
        == 3
    )
    assert first.counts["requests"] == 1  # the HTTP change list; FTP is counted by its own client


def test_an_unchanged_list_costs_one_304_and_writes_no_events(
    conn: Any, store: LocalRawStore
) -> None:
    in_session(conn)
    http = ReplayHttp({CHANGES: changes(1, '"v1"')})
    run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9))
    again = run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9, 2))
    kit.assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged_lists"] == 1
    assert (
        kit.count(conn, "select count(*) from ingest.raw_objects where run_id = %s", again.run_id)
        == 0
    )


def test_the_same_payload_twice_writes_no_new_events(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    http = ReplayHttp({CHANGES: changes(1, '"v1"')})
    run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9))
    # The source re-served the list under a new ETag and the cursor lost its revisions, so every
    # bill is fetched and committed again from the same payloads.
    http.routes[CHANGES] = changes(1, '"v1-again"')
    value = load_cursor(conn, SOURCE, WA).value
    save_cursor(conn, SOURCE, WA, Cursor({**value, "seen": {}}))
    again = run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9, 4))
    kit.assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged"] == 2


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    in_session(conn)
    http = ReplayHttp({CHANGES: changes(1, '"v1"')})
    run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9))
    http.routes[CHANGES] = changes(2, '"v2"')
    fake = ftp_files("b")
    after = run_toy(conn, http, ftp_client(fake), store, at(DAY, 20))
    kit.assert_changes(conn, after, EXPECTED_AFTER)
    # Only the bill whose revision moved was fetched.
    assert [c for c in fake.commands if c.startswith("RETR")] == ["RETR /bills/1001.json"]


EXPECTED_AFTER = [("HB 1001", "action.added"), ("HB 1001", "stage.changed")]


def test_out_of_session_the_toy_runs_once_a_day(conn: Any, store: LocalRawStore) -> None:
    ensure_wa(conn, "2025-2026")  # no dated session covers the day
    http = ReplayHttp({CHANGES: changes(1, '"v1"')})
    later = date(2026, 6, 1)
    assert run_toy(conn, http, ftp_client(ftp_files("a")), store, at(later, 9)) is not None
    assert run_toy(conn, http, ftp_client(ftp_files("a")), store, at(later, 11)) is None
    assert run_toy(conn, http, ftp_client(ftp_files("a")), store, at(later + timedelta(days=1), 9))


def test_a_failed_change_list_closes_the_run_as_failed(conn: Any, store: LocalRawStore) -> None:
    in_session(conn)
    http = ReplayHttp({CHANGES: Recorded(b"", status=503)})
    with pytest.raises(fast.FetchFailed):
        run_toy(conn, http, ftp_client(ftp_files("a")), store, at(DAY, 9))
    assert kit.count(conn, "select count(*) from ingest.runs where status = 'failed'") == 1
    assert load_cursor(conn, SOURCE, WA).value == {}


# --- the registry and precedence ----------------------------------------------------------------


def test_every_fast_adapter_has_its_freshness_target(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute(
        "select adapter, jurisdiction_id, target, in_session_only from ingest.freshness_targets"
    )
    stored = {(r[0], r[1]): (r[2], r[3]) for r in cur.fetchall()}
    conn.commit()
    for source, jurisdiction, target, session_only in freshness_rows():
        assert stored.get((source, jurisdiction)) == (target, session_only), (
            f"{source} needs its ingest.freshness_targets row in a migration and schema.sql"
        )


def test_each_fast_adapter_is_its_jurisdictions_primary_source() -> None:
    assert precedence.PRIMARY_SOURCE == primary_sources()
    for a in FAST_ADAPTERS:
        # A hint source owns no bills and is never primary (decision 0152).
        assert precedence.is_primary(a.source, a.jurisdiction_id) == a.primary


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_crontab_runs_every_registered_live_runner() -> None:
    crontab = (Path(__file__).resolve().parents[4] / "infra" / "cron" / "crontab").read_text()
    for a in FAST_ADAPTERS:
        assert f"python -m {a.module}" in crontab, f"{a.source} has no cron line"


# --- the shared parts, without a database -------------------------------------------------------


def test_the_legislative_day_is_the_jurisdictions_own() -> None:
    late = datetime(2026, 2, 11, 23, 30, tzinfo=PACIFIC)  # 7:30 AM UTC on the 12th
    assert late.astimezone(UTC).date() == date(2026, 2, 12)
    assert fast.local_today(late.astimezone(UTC), "America/Los_Angeles") == date(2026, 2, 11)


def test_is_due() -> None:
    now = datetime(2026, 6, 1, 12, tzinfo=UTC)
    checked = (now - timedelta(hours=2)).isoformat()
    common = dict(backfill_open=False, now=now)
    assert fast.is_due(has_cursor=False, checked_at=None, session=False, **common)  # type: ignore[arg-type]
    assert fast.is_due(has_cursor=True, checked_at=checked, session=True, **common)  # type: ignore[arg-type]
    assert not fast.is_due(has_cursor=True, checked_at=checked, session=False, **common)  # type: ignore[arg-type]
    assert fast.is_due(
        has_cursor=True, backfill_open=True, checked_at=checked, session=False, now=now
    )
    day_old = (now - timedelta(hours=23, minutes=45)).isoformat()
    assert fast.is_due(has_cursor=True, checked_at=day_old, session=False, **common)  # type: ignore[arg-type]


def test_fetch_if_changed_keeps_validators_and_skips_a_304() -> None:
    http = ReplayHttp({CHANGES: Recorded(b"{}", etag='"e1"', last_modified="Wed, 11 Feb 2026")})
    validators: dict[str, dict[str, str]] = {}
    part = fast.fetch_if_changed(http, "changes", CHANGES, validators)
    assert part is not None and part.body == b"{}" and part.http_status == 200
    assert validators == {CHANGES: {"etag": '"e1"', "last_modified": "Wed, 11 Feb 2026"}}
    assert fast.fetch_if_changed(http, "changes", CHANGES, validators) is None
    http.routes[CHANGES] = Recorded(b"{}", status=500)
    with pytest.raises(fast.FetchFailed):
        fast.fetch_if_changed(http, "changes", CHANGES, {})


def test_the_counting_client_counts_every_call() -> None:
    http = ReplayHttp({CHANGES: Recorded(b"{}")})
    counting = fast.CountingClient(http)
    counting.get(CHANGES)
    counting.get(CHANGES, etag='"x"')
    assert counting.requests == 2 and counting.urls == [CHANGES, CHANGES]


def test_the_replay_client_never_reaches_an_unrecorded_url() -> None:
    with pytest.raises(kit.Unrecorded):
        ReplayHttp({}).get("https://toy.example/live")


def test_main_refuses_to_start_without_the_bot_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KESTREL_BOT_DOMAIN", raising=False)
    monkeypatch.delenv("SCRAPER_CONTACT_EMAIL", raising=False)
    with pytest.raises(RuntimeError, match="rule 13"):
        fast.main([], source=SOURCE, module="toy", run=lambda c, h, s: None)
    assert fast.main(["extra"], source=SOURCE, module="toy", run=lambda c, h, s: None) == 2


# --- the FTP fetcher ----------------------------------------------------------------------------


def test_ftp_get_logs_in_anonymously_with_the_contact_and_fetches_the_file() -> None:
    fake = FakeFtp({"/pub/history.xml": (b"<history/>" * 5, "20261126041200")})
    resp = ftp_client(fake).get(f"ftp://{FTP_HOST}/pub/history.xml")
    assert (resp.status, resp.body, resp.last_modified) == (
        200,
        b"<history/>" * 5,
        "20261126041200",
    )
    assert resp.media_type == "text/xml"
    assert fake.host == FTP_HOST
    assert fake.login_args == ("anonymous", "bot@k.example")
    assert fake.commands[0].startswith("CLNT Kestrel/test")  # the rule 13 string
    assert fake.commands[-1] == "QUIT"


def test_ftp_get_answers_304_when_the_mdtm_time_is_unchanged() -> None:
    fake = FakeFtp({"/pub/history.xml": (b"<history/>", "20261126041200")})
    resp = ftp_client(fake).get(f"ftp://{FTP_HOST}/pub/history.xml", last_modified="20261126041200")
    assert (resp.status, resp.body) == (304, b"")
    assert not any(c.startswith("RETR") for c in fake.commands)


def test_ftp_get_answers_404_for_a_missing_file_and_refuses_other_schemes() -> None:
    resp = ftp_client(FakeFtp({})).get(f"ftp://{FTP_HOST}/pub/none.xml")
    assert resp.status == 404
    with pytest.raises(ValueError):
        ftp_client(FakeFtp({})).get("https://toy.example/a.xml")


class _ScriptedFtp(_PacedFTP):
    """The real ftplib command code over a scripted server: each sent line is recorded and
    answered from `replies`, with no socket."""

    def __init__(self, pace: Callable[[Callable[[], None]], None], replies: dict[str, str]) -> None:
        super().__init__(pace, 5.0)
        self.replies = replies
        self.sent: list[str] = []

    def putline(self, line: str) -> None:
        self.sent.append(line.split()[0])

    def getmultiline(self) -> str:
        return self.replies[self.sent[-1]]

    def close(self) -> None:
        pass


REPLIES = {
    "USER": "331 Send the password.",
    "PASS": "230 Logged in.",
    "CLNT": "500 Unknown command.",
    "MDTM": "213 20261126041200",
    "QUIT": "221 Goodbye.",
}


def test_ftp_paces_every_control_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pacing sits at ftplib's command boundary: login's USER and PASS, CLNT, MDTM and QUIT
    each wait on the host limiter, after one wait for the connection itself."""
    waits: list[str] = []
    servers: list[_ScriptedFtp] = []

    def connect(host: str, timeout: float) -> _ScriptedFtp:
        def pace(send: Callable[[], None]) -> None:
            waits.append(f"{host} cmd")
            send()  # the command goes out inside its paced turn (K-705)

        servers.append(_ScriptedFtp(pace, REPLIES))
        return servers[-1]

    client = FtpClient("Kestrel/test (+https://k.example/bot; bot@k.example)", 1.0, connect=connect)
    monkeypatch.setattr(client, "_wait", lambda host: waits.append(f"{host} connect"))
    resp = client.get(f"ftp://{FTP_HOST}/a.xml", last_modified="20261126041200")
    assert resp.status == 304
    (server,) = servers
    assert server.sent == ["USER", "PASS", "CLNT", "MDTM", "QUIT"]
    assert waits == [f"{FTP_HOST} connect"] + [f"{FTP_HOST} cmd"] * len(server.sent)


def test_the_default_ftp_connection_paces_on_the_clients_limiter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waits: list[str] = []
    client = FtpClient("Kestrel/test", 1.0)
    sent: list[str] = []

    def wait(host: str, send: Callable[[], None] | None = None) -> None:
        waits.append(host)
        if send is not None:
            send()

    monkeypatch.setattr(client, "_wait", wait)
    monkeypatch.setattr(ftplib.FTP, "connect", lambda self, host, timeout: "220 Ready")
    ftp = client._paced_connect(FTP_HOST, 5.0)
    assert isinstance(ftp, _PacedFTP)
    monkeypatch.setattr(ftp, "putline", lambda line: sent.append(line))
    monkeypatch.setattr(ftp, "getmultiline", lambda: "200 OK")
    ftp.voidcmd("NOOP")
    assert waits == [FTP_HOST]
    assert sent == ["NOOP"]


# --- the conditional GET, against a local server ------------------------------------------------


class _Files(BaseHTTPRequestHandler):
    body = b"col\n1\n"
    etag = '"abc"'
    modified = "Wed, 11 Feb 2026 20:00:00 GMT"

    def _send(self, with_body: bool) -> None:
        if self.path == "/robots.txt":
            self.send_response(404)
            self.end_headers()
            return
        if self.headers.get("If-None-Match") == self.etag or (
            self.headers.get("If-Modified-Since") == self.modified
        ):
            self.send_response(304)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/csv")
        self.send_header("ETag", self.etag)
        self.send_header("Last-Modified", self.modified)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        if with_body:
            self.wfile.write(self.body)

    def do_GET(self) -> None:  # noqa: N802
        self._send(True)

    def do_HEAD(self) -> None:  # noqa: N802
        self._send(False)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def local_server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    monkeypatch.setenv("KESTREL_RATE_DIR", str(tmp_path))
    monkeypatch.delenv("KESTREL_SHARED_PACING", raising=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Files)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_conditional_get_and_head(local_server: str) -> None:
    client = PoliteClient("Kestrel/test", min_interval=0)
    url = f"{local_server}/BILLS.CSV"
    first = client.get(url)
    assert (first.status, first.body, first.etag) == (200, b"col\n1\n", '"abc"')
    assert first.last_modified == "Wed, 11 Feb 2026 20:00:00 GMT"
    by_etag = client.get(url, etag=first.etag)
    assert (by_etag.status, by_etag.body, by_etag.etag) == (304, b"", '"abc"')
    by_date = client.get(url, last_modified=first.last_modified)
    assert by_date.status == 304
    head = client.head(url)
    assert (head.status, head.body, head.etag) == (200, b"", '"abc"')


def test_a_plain_response_has_no_validators() -> None:
    assert Response("u", 200, None, b"").etag is None
