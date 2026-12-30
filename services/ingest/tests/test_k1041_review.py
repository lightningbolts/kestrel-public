"""K-1041 (decision 0911), the faults an independent review found, each as a test that failed.

- A page's rows, links and events commit together: a run that stops after a page, or inside the
  recording of an event, loses no alert and sends none twice.
- No alert comes from history: the first federal live read, a Texas list whose bill came late, an
  Arizona bill read for the first time. A new Texas session does not silence the others.
- What counts as a first naming: an amendment on the same page neither suppresses its original's
  event nor adds one, and another state's bill numbers are other bills.
- The daily run waits for a check's read and checks give way; no rollup holds the source.
- A registration that names a bill is a link of its own, for the bill's Lobbying section.
- A check that finds nothing writes nothing and reads a few hundred bytes.
"""

from __future__ import annotations

import copy
import json
import re
import socket
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from fast.kit import count, run_kind
from fast.test_k488_az_db import T0
from fast.test_k497_az_testimony import SESSION as AZ_SESSION
from fast.test_k497_az_testimony import _seeded, soap
from kestrel_ingest import lobby_poll
from kestrel_ingest.adapters.az_legservice import testimony as az
from kestrel_ingest.adapters.tx_witness import live as tx
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import US, ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import events, lda, lda_store, live, pdc, record, rollups, source_lock
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from test_k07_live_db import DB, HOST, admin_sql
from test_k245_pdc_lobbying import Site, named_bills
from test_k246_lda import JUMP, FakeClient
from test_k469_tx_witness import ROOT, ListingFtp, add_bill, client, recorded, seed
from test_k1041_lobbying_events import (  # noqa: F401  (pytest fixtures)
    ProbeClient,
    backfilled,
    cloned,
    fetch,
    lda_page,
    live_run,
    lobbying_events,
    one,
    raw,
    seed_hr3633,
    us,
    wa,
)
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

from scripts.testing import scratch_db as scratch_dbs

NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)
VERSIONS = Path(__file__).resolve().parents[3] / "packages/schema/alembic/versions"


def named(conn: Any) -> list[str]:  # noqa: F811
    return [ident for ident, _, _ in lobbying_events(conn)]


# --- 1. nothing lost, nothing twice ------------------------------------------------------------


class Stops(DirStore):
    """A raw store that fails on its nth payload, as a lost connection does."""

    def __init__(self, root: Path, nth: int) -> None:
        super().__init__(root)
        self.left = nth

    def put(self, key: str, payload: bytes) -> None:
        self.left -= 1
        if self.left == 0:
            raise RuntimeError("the store went away")
        super().put(key, payload)


def by_another_filer(row: dict[str, Any], filer: str) -> dict[str, Any]:
    """The same client's report from another lobbyist, so a new report key."""
    data = row["report_data"]
    data = json.loads(data) if isinstance(data, str) else data
    data = {**data, "firm": {**(data.get("firm") or {}), "lobbyist_firm_id": filer}}
    return {**row, "report_data": json.dumps(data)}


def two_reports() -> list[dict[str, Any]]:
    return [
        cloned(9_000_001, bills={"5808": "5809"}),
        by_another_filer(cloned(9_000_002, bills={"5808": "5810"}), "990001"),
    ]


def test_a_run_that_stops_after_its_first_page_loses_no_alert(
    wa: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
    tmp_path: Path,
) -> None:
    backfilled(wa, raw, [*named_bills(), 5809, 5810])
    only = {"datasets": (pdc.REPORTS,), "page_size": 1, "full": False}
    broken = live.run_once(wa, Site(reports=two_reports()), Stops(tmp_path / "s", 2), **only)
    assert broken.status == "failed"
    again = live.run_once(wa, Site(reports=two_reports()), raw, **only)
    assert again.status == "succeeded", again.errors
    assert named(wa) == ["SB 5809", "SB 5810"]
    # And its links: every one a full pass would make.
    before = one(wa, "select count(*) from core.lobby_bill_links")
    assert live_run(wa, raw, [], full=True).counts["bill_links_written"] == 0
    assert one(wa, "select count(*) from core.lobby_bill_links") == before
    third = live.run_once(wa, Site(reports=two_reports()), raw, **only)
    assert third.counts["lobbying_events"] == 0 and len(named(wa)) == 2


def stops_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """record_lobbying writes its events and then fails, the first time."""
    real, calls = events.record_lobbying, []

    def record_lobbying(*args: Any) -> dict[str, int]:
        out = real(*args)
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("stopped inside the recording")
        return out

    monkeypatch.setattr(events, "record_lobbying", record_lobbying)


def test_a_failure_inside_the_recording_loses_no_alert(
    wa: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backfilled(wa, raw, [*named_bills(), 5809])
    stops_once(monkeypatch)
    rows = two_reports()[:1]
    broken = live.run_once(wa, Site(reports=rows), raw, page_size=record.PAGE_SIZE, full=False)
    assert broken.status == "failed" and named(wa) == []
    live_run(wa, raw, rows, full=False)
    assert named(wa) == ["SB 5809"]
    assert one(wa, "select count(*) from ingest.jobs where kind = 'match_event'") == 1


def filing(
    client_id: int, name: str, kind: str = "Q4", *, posted: str = "", **fields: Any
) -> dict[str, Any]:
    """JUMP's Q4 report, which names H.R. 3633, as another organization's filing."""
    q = copy.deepcopy(next(r for r in json.loads(JUMP)["results"] if r["filing_type"] == "Q4"))
    q.update(filing_uuid=str(uuid.uuid4()), filing_type=kind, **fields)
    q["client"] = {**q["client"], "id": client_id, "client_id": client_id, "name": name}
    if posted:
        q["dt_posted"] = posted
    return q


def page(*filings: dict[str, Any]) -> bytes:
    return json.dumps({**json.loads(JUMP), "results": list(filings), "next": None}).encode()


def test_lda_a_failure_inside_the_recording_loses_no_alert(
    us: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lda.run_all(us, FakeClient({}), raw, hours=1, now=NOW)
    through = datetime.fromisoformat(load_cursor(us, lda.ADAPTER, US).value["posted_through"])
    site = FakeClient(
        {lda.posted_url(through - lda.OVERLAP, 1): page(filing(999_001, "Newcomer Coalition"))}
    )
    stops_once(monkeypatch)
    cursor = load_cursor(us, lda.ADAPTER, US)
    assert lda.run_live(us, site, raw, cursor).status == "failed" and named(us) == []
    assert lda.run_live(us, site, raw, cursor).status == "succeeded"
    assert named(us) == ["H.R. 3633"]


# --- 2. the first federal load is history ------------------------------------------------------


def test_lda_the_first_live_read_records_nothing_until_history_is_read(
    us: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
) -> None:
    first = page(filing(999_001, "Posted Before Kestrel Coalition"))
    site = FakeClient({lda.posted_url(NOW - lda.OVERLAP, 1): first})
    # The history does not finish on the first day: the time ran out.
    lda.run_all(us, site, raw, hours=0, now=NOW)
    assert one(us, "select count(*) from core.lda_filings") == 1  # read and stored
    assert "baseline" not in load_cursor(us, lda.ADAPTER, US).value

    def next_live(body: bytes) -> list[lda.Run]:
        cursor = load_cursor(us, lda.ADAPTER, US)
        through = datetime.fromisoformat(cursor.value["posted_through"])
        return lda.run_all(us, FakeClient({lda.posted_url(through - lda.OVERLAP, 1): body}), raw,
                           hours=1, now=NOW)  # fmt: skip

    next_live(page(filing(999_002, "Second Coalition")))  # its backfill then reads every year
    assert one(us, "select count(*) from core.bill_events") == 0
    assert one(us, "select count(*) from core.follow_events") == 0
    next_live(page(filing(999_003, "Third Coalition")))
    ((ident, _, payload),) = lobbying_events(us)
    assert ident == "H.R. 3633" and [o["name"] for o in payload["orgs"]] == ["Third Coalition"]
    assert load_cursor(us, lda.ADAPTER, US).value["baseline"] is True


def test_a_new_year_does_not_silence_the_federal_read() -> None:
    done = {str(y): {"done": True} for y in (2023, 2024, 2025, 2026)}
    old = {"posted_through": "2026-12-31T23:00:00+00:00", "years": done}  # before K-1041
    assert lda.has_baseline(old)
    assert not lda.has_baseline({**old, "years": {**done, "2025": {"page": 3}}})
    assert not lda.has_baseline({**old, "years": {}})
    assert lda.has_baseline(
        {"posted_through": "2027-01-02T00:00:00+00:00", "years": done, "baseline": True}
    )


# --- 3 and 4. Texas and Arizona ----------------------------------------------------------------


def signins(conn: Any) -> list[tuple[str, list[str]]]:  # noqa: F811
    return [
        (ident, [o["name"] for o in (p if isinstance(p, dict) else json.loads(p))["orgs"]])
        for ident, p in fetch(
            conn,
            "select b.identifier, e.payload from core.bill_events e join core.bills b"
            " on b.id = e.bill_id where e.type = 'testimony.added' order by 1",
        )
    ]


HB8 = f"{ROOT}/house_bills/HB00001_HB00099/HB00008H.htm"
TX_NOW = datetime(2025, 6, 10, 18, tzinfo=UTC)  # 89R ended 8 days before: still watched


def sign_in(files: dict[str, Any], stamps: dict[str, str], path: str, org: bytes) -> None:
    """A newer copy of a list, in which another organization signed in."""
    body, mdtm = files[path]
    changed = body.replace(b"(Every Texan)", b"(" + org + b")")
    assert changed != body
    files[path], stamps[path] = (changed, mdtm), "06-09-25  09:00AM"


def test_a_texas_list_whose_bill_came_late_records_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = seed(conn, ["HB 2", "HB 4"])
    files, stamps = recorded()
    tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW)
    add_bill(conn, session, "HB 8")
    # Its first import fails, and is tried again: still history.
    real = tx.write_item
    monkeypatch.setattr(tx, "write_item", lambda *a, **k: 1 / 0)
    assert tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW).errors
    monkeypatch.setattr(tx, "write_item", real)
    late = tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW)
    assert run_kind(conn, late.run_id) == "live" and late.counts["testimony_added"] > 0
    assert signins(conn) == []
    # From then on the list is like any other.
    sign_in(files, stamps, HB8, b"Sample Housing Coalition")
    tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW)
    assert signins(conn) == [("HB 8", ["Sample Housing Coalition"])]


def test_a_new_texas_session_does_not_silence_the_others(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    seed(conn)
    files, stamps = recorded()
    tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW)
    called = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, '891', '89th Legislature, 1st Called', 'special', true,"
        " '2025-06-05') returning id::text",
        tx.TX,
    )
    add_bill(conn, called, "HB 8")
    copy_of = HB8.replace("/89R/", "/891/")
    files[copy_of], stamps[copy_of] = files[HB8], stamps[HB8]
    sign_in(files, stamps, HB8, b"Sample Housing Coalition")
    last = one(conn, "select max(id) from ingest.runs")
    tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW)
    assert [o for _, o in signins(conn)] == [["Sample Housing Coalition"]]  # 89R's alone
    kinds = fetch(conn, "select kind from ingest.runs where id > %s order by id", last)
    assert kinds == [("live",), ("backfill",)]
    # Both sessions are read now, so the next start is one live run, and 891's changes count.
    sign_in(files, stamps, copy_of, b"Sample Tenants Union")
    tx.run(conn, client(ListingFtp(files, stamps)), store, now=TX_NOW)
    assert len(signins(conn)) == 2


def test_the_first_answer_for_an_arizona_bill_records_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    _seeded(conn, store)
    az.run(conn, soap(), store, now=T0, backfill=AZ_SESSION)
    # As if Kestrel first held SB 1216 after the session had been read in full.
    conn.cursor().execute(
        "update ingest.cursors set cursor = cursor #- %s::text[] where adapter = 'az-rts'",
        (["sessions", AZ_SESSION, "prints", "SB1216"],),
    )
    conn.cursor().execute("delete from core.testimony")
    conn.commit()
    late = az.run(conn, soap(), store, now=T0)
    assert late is not None and run_kind(conn, late.run_id) == "live"
    assert late.counts["testimony_added"] > 0 and signins(conn) == []


# --- 5. the migration --------------------------------------------------------------------------


def statements(name: str) -> str:
    return re.sub(r"--[^\n]*", "", (VERSIONS / f"{name}.sql").read_text()).lower()


def test_no_exclusive_lock_is_held_while_the_stored_rows_are_checked(wa: Any) -> None:  # noqa: F811
    swap, check = statements("k1041_lobbying_events"), statements("k1041_validate_events")
    assert "drop constraint" in swap and "validate" not in swap and "create index" not in swap
    assert "validate constraint" in check and "drop constraint" not in check
    assert "lock_timeout = '10s'" in swap and "lock_timeout = '10s'" in check
    env = (VERSIONS.parent / "env.py").read_text()
    assert "transaction_per_migration=True" in env  # so the first commits before the second
    assert fetch(
        wa,
        "select convalidated from pg_constraint where conname in"
        " ('event_keys_type_check', 'lobby_bill_links_via_check')",
    ) == [(True,), (True,)]


# --- 6, 7 and 8. what a first naming is --------------------------------------------------------


@pytest.mark.parametrize("together", [True, False])
def test_an_amendment_does_not_suppress_its_original(
    us: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
    together: bool,
) -> None:
    original = filing(999_001, "Newcomer Coalition", posted="2026-12-01T10:00:00-05:00")
    amended = filing(999_001, "Newcomer Coalition", "4A", posted="2026-12-01T10:00:00-05:00")
    for body in [page(original, amended)] if together else [page(original), page(amended)]:
        lda_page(us, raw, body)
    ((_, _, payload),) = lobbying_events(us)
    assert payload["orgs"][0]["url"] == original["filing_document_url"]


def test_the_page_order_of_two_originals_is_their_posting_order(
    us: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
) -> None:
    amended = filing(999_001, "Newcomer Coalition", "3A", posted="2026-12-01T09:00:00-05:00")
    later = filing(999_001, "Newcomer Coalition", posted="2026-12-01T10:00:00-05:00")
    lda_page(us, raw, page(amended, later))
    assert named(us) == []  # the organization's earlier filing had named the bill


def test_a_bill_only_the_amendment_names_records_nothing(wa: Any, raw: DirStore) -> None:  # noqa: F811
    backfilled(wa, raw, [*named_bills(), 5809, 5810])
    original = cloned(9_000_001, bills={"5808": "5809"})
    amended = cloned(9_000_002, bills={"5808": "5809", "5993": "5810"}, amends=9_000_001)
    run = live_run(wa, raw, [original, amended], full=False)
    assert run.counts["report_rows_changed"] >= 1  # the amendment took the original's key
    assert named(wa) == ["SB 5809"]  # both name it; only the amendment names SB 5810


def test_an_amendment_on_the_page_does_not_suppress_an_earlier_original(
    wa: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
) -> None:
    backfilled(wa, raw, [*named_bills(), 5809])
    original = cloned(9_000_001, month="04", bills={"5808": "5809"})
    amended = cloned(9_000_002, month="03", bills={"5808": "5809"}, amends=2075601)
    live_run(wa, raw, [original, amended], full=False)
    assert named(wa) == ["SB 5809"]


def test_another_states_bill_number_is_another_bill(wa: Any, raw: DirStore) -> None:  # noqa: F811
    backfilled(wa, raw, [*named_bills(), 5809])
    ensure_state(wa, "co")
    wa.cursor().execute(
        "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,"
        " period_start, period_end, source_key, bill_numbers)"
        " select 'ocd-jurisdiction/country:us/state:co/government', org_id, client_name_raw,"
        " 'A firm', '2026-02-01', '2026-02-28', 'co:' || source_key, '{5809}'"
        " from core.lobby_reports where report_id = 2075601 and org_id is not null"
    )
    wa.commit()
    live_run(wa, raw, [cloned(9_000_001, bills={"5808": "5809"})], full=False)
    assert named(wa) == ["SB 5809"]


# --- 9. what a check reads ---------------------------------------------------------------------


class Meter:
    """Counts what the database sends one connection: bytes on the wire, and rows."""

    def __init__(self, port: int = 5432) -> None:
        self.sent = self.rows = 0
        self.upstream = socket.create_connection((HOST, port))
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.left = b""
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        down, _ = self.listener.accept()
        threading.Thread(target=self._pump, args=(down, self.upstream), daemon=True).start()
        self._pump(self.upstream, down, count=True)

    def _pump(self, a: socket.socket, b: socket.socket, count: bool = False) -> None:
        try:
            while data := a.recv(65536):
                if count:
                    self._read(data)
                b.sendall(data)
        except OSError:
            pass
        b.close()

    def _read(self, data: bytes) -> None:
        """Each message is a type byte ('D' is a data row), a length, and its body."""
        self.sent += len(data)
        self.left += data
        while len(self.left) >= 5:
            size = 1 + int.from_bytes(self.left[1:5], "big")
            if len(self.left) < size:
                return
            self.rows += self.left[:1] == b"D"
            self.left = self.left[size:]

    def cost(self, work: Any) -> tuple[Any, int, int]:
        """What `work` returns, and the bytes and rows the database sent for it."""
        sent, rows = self.sent, self.rows
        out = work()
        return out, self.sent - sent, self.rows - rows


@contextmanager
def through_a_meter() -> Iterator[tuple[Any, Any, Meter]]:
    """A scratch database: a plain connection to it, and a metered one."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    login = {"database": name, "user": "kestrel_normalizer", "password": "kestrel_normalizer"}
    plain, meter = pg8000.dbapi.connect(host=HOST, **login), Meter()
    # In plain text: the meter reads the messages to count the rows.
    metered = pg8000.dbapi.connect(host="127.0.0.1", port=meter.port, ssl_context=False, **login)
    try:
        yield plain, metered, meter
    finally:
        metered.close()
        plain.close()
        scratch_dbs.release(name)


class Probed(Site):
    """The recorded site, with an answer for each `max(:updated_at)` probe."""

    def __init__(self, newest: str, reports: list[dict[str, Any]]) -> None:
        super().__init__(reports)
        self.newest = newest

    def get(self, url: str, *, accept_gzip: bool = False) -> Response:
        if "max%28" in url:
            self.calls.append(url)
            body = json.dumps([{"max_updated_at": self.newest}]).encode()
            return Response(url, 200, "application/json", body)
        return super().get(url, accept_gzip=accept_gzip)


def table_rows(conn: Any) -> dict[str, int]:  # noqa: F811
    names = [t for (t,) in fetch(conn, "select format('%I.%I', schemaname, relname) from"
                                       " pg_stat_user_tables where schemaname in"
                                       " ('core', 'ingest')")]  # fmt: skip
    return {t: one(conn, f"select count(*) from {t}") for t in names if "partman" not in t}


MOVED = "select max(updated_at) from ingest.cursors"


def test_an_idle_check_writes_nothing_and_reads_a_few_hundred_bytes(
    raw: DirStore,  # noqa: F811
    tmp_path: Path,
) -> None:
    with through_a_meter() as (plain, metered, meter):
        ensure_state(plain, "wa")
        plain.commit()
        backfilled(plain, raw, [*named_bills(), 5809])
        live_run(plain, raw, [])
        # The last run was hours ago: the probe alone still decides.
        old = "update ingest.runs set started_at = started_at - interval '9 hours'"
        plain.cursor().execute(old)
        plain.commit()
        before, moved = table_rows(plain), one(plain, MOVED)
        site, unused = Probed("2020-01-01T00:00:00.000Z", []), DirStore(tmp_path / "unused")
        done, sent, rows = meter.cost(lambda: lobby_poll.poll_pdc(metered, site, unused))
        print(f"PDC idle: {sent} bytes, {rows} rows, {len(site.calls)} requests")
        assert done is lobby_poll.UNCHANGED
        assert sent < 1_500 and rows == 2 and len(site.calls) == 2
        assert table_rows(plain) == before and one(plain, MOVED) == moved
        assert not list((tmp_path / "unused").rglob("*"))

        reports = [
            by_another_filer(cloned(9_100_000 + i, bills={"5808": "5809"}), str(990_000 + i))
            for i in range(20)
        ]
        newer = Probed("2027-01-01T00:00:00.000Z", reports)
        done, sent, rows = meter.cost(lambda: lobby_poll.poll_pdc(metered, newer, raw))
        print(f"PDC 20 new reports: {sent} bytes, {rows} rows")
        assert "'report_rows_added': 20" in done.line and named(plain) == ["SB 5809"]
        assert done.rollup == (WA, pdc.SOURCE) and sent < 100_000
        # The PDC rewrote the same rows: nothing to link, roll up or send.
        done, sent, rows = meter.cost(lambda: lobby_poll.poll_pdc(metered, newer, raw))
        print(f"PDC 20 rewritten, unchanged reports: {sent} bytes, {rows} rows")
        assert done.rollup is None and named(plain) == ["SB 5809"]


def test_an_idle_federal_check_writes_nothing_and_reads_a_few_hundred_bytes(
    raw: DirStore,  # noqa: F811
    tmp_path: Path,
) -> None:
    with through_a_meter() as (plain, metered, meter):
        seed_hr3633(plain)
        lda.run_all(plain, FakeClient({}), raw, hours=1, now=NOW)
        before, moved = table_rows(plain), one(plain, MOVED)
        unused = DirStore(tmp_path / "unused")
        site = ProbeClient({lda.posted_url(NOW, 1): b'{"count": 0}'})
        done, sent, rows = meter.cost(lambda: lobby_poll.poll_lda(metered, site, unused))
        print(f"LDA idle: {sent} bytes, {rows} rows, {len(site.asked)} request")
        assert done is lobby_poll.UNCHANGED
        assert sent < 1_500 and rows == 2 and len(site.asked) == 1
        assert table_rows(plain) == before and one(plain, MOVED) == moved
        assert not list((tmp_path / "unused").rglob("*"))

        filings = page(*(filing(999_100 + i, f"Coalition {i:02d}") for i in range(20)))
        newer = ProbeClient(
            {
                lda.posted_url(NOW, 1): b'{"count": 20}',
                lda.posted_url(NOW - lda.OVERLAP, 1): filings,
            }
        )
        done, sent, rows = meter.cost(lambda: lobby_poll.poll_lda(metered, newer, raw))
        print(f"LDA 20 new filings: {sent} bytes, {rows} rows")
        assert "'added': 20" in done.line and named(plain) == ["H.R. 3633"]
        assert done.rollup == (US, lda.ADAPTER) and sent < 100_000


def test_a_check_after_a_failed_run_reads_again(wa: Any, raw: DirStore) -> None:  # noqa: F811
    backfilled(wa, raw, [])
    live_run(wa, raw, [])
    site = Probed("2020-01-01T00:00:00.000Z", [])
    assert lobby_poll.poll_pdc(wa, site, raw) is lobby_poll.UNCHANGED
    wa.cursor().execute(
        "update ingest.runs set status = 'failed' where id = (select max(id) from ingest.runs)"
    )
    wa.commit()
    assert lobby_poll.poll_pdc(wa, site, raw).line.startswith("run ")
    assert lobby_poll.poll_pdc(wa, site, raw) is lobby_poll.UNCHANGED


class Later(Site):
    """The recorded site, with chosen registrations."""

    def __init__(self, employments: list[dict[str, Any]], reports: list[dict[str, Any]]) -> None:
        super().__init__(reports)
        self.employments = employments

    def get(self, url: str, *, accept_gzip: bool = False) -> Response:
        if pdc.EMPLOYMENTS in url:
            body = json.dumps(self.employments if "offset=0" in url else []).encode()
            return Response(url, 200, "application/json", body)
        return super().get(url, accept_gzip=accept_gzip)


def test_a_check_joins_only_the_registrations_it_changed(
    wa: Any,  # noqa: F811
    raw: DirStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kestrel_ingest.lobbying import store as pdc_store
    from test_k245_pdc_lobbying import fixture

    backfilled(wa, raw, named_bills())
    asked: list[Any] = []
    real = pdc_store.attach_registrations

    def attach(cur: Any, pairs: Any = None, registrations: Any = None) -> dict[str, int]:
        asked.append(registrations)
        return real(cur, pairs, registrations)

    monkeypatch.setattr(pdc_store, "attach_registrations", attach)
    known = fixture("named-registrations.json.gz")
    live.run_once(wa, Later(known, []), raw, datasets=lobby_poll.POLL_DATASETS, full=False,
                  page_size=1000)  # fmt: skip
    assert asked == []  # nothing changed: no join at all
    # A registration loaded after its report: only that one is looked up, and its bills link.
    reg = one(
        wa,
        "select r.registration_id from core.lobby_reports r join core.lobby_bill_links l"
        " on l.org_id = r.org_id and l.period_start = r.period_start"
        " where r.registration_id is not null and cardinality(r.bill_numbers) > 0 limit 1",
    )
    cur = wa.cursor()
    cur.execute("delete from core.lobby_employments where registration_id = %s", (reg,))
    cur.execute(
        "update core.lobby_reports set org_id = null, employer_pdc_id = null"
        " where registration_id = %s",
        (reg,),
    )
    pdc_store.link_bills(cur)
    wa.commit()
    rows = [r for r in known if pdc.parse_employment(r).registration_id == reg]
    run = live.run_once(wa, Later(rows, []), raw, datasets=lobby_poll.POLL_DATASETS, full=False,
                        page_size=1000)  # fmt: skip
    assert run.status == "succeeded", run.errors
    assert asked == [{reg}] and run.counts["report_rows_attached"] > 0
    counts = pdc_store.link_bills(wa.cursor())
    wa.commit()
    assert (counts["bill_links_written"], counts["bill_links_dropped"]) == (0, 0)


# --- 10. the lock ------------------------------------------------------------------------------


@pytest.fixture
def locks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KESTREL_LOCK_DIR", str(tmp_path))


@pytest.mark.usefixtures("locks")
def test_the_daily_run_waits_for_a_check_and_checks_give_way() -> None:
    reading, order = threading.Event(), []

    def daily() -> None:
        reading.set()
        with source_lock.daily("s"):
            order.append("daily")

    with source_lock.held("s") as got:
        assert got
        thread = threading.Thread(target=daily)
        thread.start()
        assert reading.wait(5)
        thread.join(0.3)
        assert thread.is_alive() and order == []  # it waits; it does not give up
    thread.join(5)
    assert order == ["daily"]
    with source_lock.daily("s"), source_lock.held("s") as check:
        assert not check
    # A daily run that waits is next: a check that starts meanwhile gives way.
    turn = source_lock._open(source_lock.path("s") + ".daily")
    assert source_lock._try(turn)
    with source_lock.held("s") as check:
        assert not check
    source_lock.os.close(turn)
    with source_lock.held("s") as check:
        assert check


@pytest.mark.usefixtures("locks")
@pytest.mark.parametrize("job", ["check", "daily pdc", "daily lda"])
def test_no_rollup_holds_the_source(job: str, monkeypatch: pytest.MonkeyPatch) -> None:
    source = lda.ADAPTER if job == "daily lda" else pdc.SOURCE
    seen: list[tuple[str, bool]] = []

    def free() -> bool:
        with source_lock.held(source) as got:
            return bool(got)

    def read(*_: Any) -> Any:
        seen.append(("read", free()))
        return lobby_poll.Poll("run", (WA, source)) if job == "check" else 0

    monkeypatch.setattr(rollups, "refresh_quietly", lambda **_: seen.append(("rollup", free())))
    monkeypatch.setattr(lobby_poll, "_poll", read)
    monkeypatch.setattr(live, "_read", read)
    monkeypatch.setattr(lda, "_read", read)
    main = {"check": lambda: lobby_poll.main(["pdc"]), "daily pdc": lambda: live.main([]),
            "daily lda": lambda: lda.main([])}[job]  # fmt: skip
    assert main() == 0
    assert seen == [("read", False), ("rollup", True)]


# --- 11. a registration's evidence -------------------------------------------------------------


def registration_links(conn: Any) -> list[tuple[Any, ...]]:  # noqa: F811
    return fetch(
        conn,
        "select o.name, b.identifier, l.evidence::text from core.lobby_bill_links l"
        " join core.orgs o on o.id = l.org_id join core.bills b on b.id = l.bill_id"
        " where l.via = 'registration' order by 1",
    )


def test_a_registration_that_names_a_bill_is_its_own_link(us: Any, raw: DirStore) -> None:  # noqa: F811
    reg = filing(999_001, "Newcomer Coalition", "RR", posted="2026-12-02T01:30:00+00:00")
    lda_page(us, raw, page(reg))
    ((_, _, payload),) = lobbying_events(us)
    assert payload["kinds"] == ["registration"]
    ((name, bill, evidence),) = registration_links(us)
    assert (name, bill) == ("Newcomer Coalition", "H.R. 3633")
    (only,) = json.loads(evidence)["filings"]
    assert only["url"] == reg["filing_document_url"] and only["registrant"]
    assert only["posted"] == "2026-12-01"  # the day in Washington, D.C.
    # Nothing that adds up money sees it: no report, and no report link.
    assert one(us, "select count(*) from core.lobby_reports") == 0
    assert one(us, "select count(*) from core.lobby_bill_links where via = 'report'") == 0
    # Its report later is a link beside it. The daily repair finds nothing left to write.
    lda_page(us, raw, page(filing(999_001, "Newcomer Coalition")))
    assert one(us, "select count(*) from core.lobby_bill_links where via = 'report'") == 1
    assert len(registration_links(us)) == 1
    cur = us.cursor()
    assert lda_store.sync_registrations(cur, None) == 0
    # And it fills the links of registrations stored before this kind of link existed.
    cur.execute("delete from core.lobby_bill_links where via = 'registration'")
    assert lda_store.sync_registrations(cur, None) == 1
    us.commit()
    assert registration_links(us) == [(name, bill, evidence)]
    assert count(us, "select count(*) from core.bill_events") == 1
