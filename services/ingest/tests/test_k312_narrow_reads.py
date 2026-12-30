"""K-312 (decision 0385): the bulk text jobs and the text backlog read only what changed.

* A Texas state with 50 versions that have text and 3 without, whose listing is the one last
  seen: the run reads the 3 (the old read returned all 53), and fetches, holds and settles what
  it did before. A changed listing entry of a version with text reads that bill and fetches its
  file again.
* The Washington listings job, on the same 50-and-3 shape, reads the 3 once it has handled the
  state before; a changed file reads its version and fetches it again.
* `_last_fetched` with 2,500 URLs sends three statements of at most 1,000, committing after each.
* `raise_open` touches only current-session jobs, a batch of bills a statement, and the
  current-session backlog equals the old backlog's rows for current-session bills; the
  every-session backlog equals the old backlog.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from fast.test_k248_bulk_text_db import NOW, TX_URLS, UA, ListingFtp, seed, tx_ftp
from kestrel_ingest.adapters.tx_tlo import text as tx_text
from kestrel_ingest.adapters.tx_tlo.parse import HOST, TX
from kestrel_ingest.http import FtpClient
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.reference import WA
from kestrel_ingest.text import backfill, bulk, listings
from kestrel_ingest.text.hosts import NO_ANSWER, UNREACHABLE_HOSTS
from kestrel_ingest.text.listings import STATES
from kestrel_ingest.text.tiers import CURRENT_SESSIONS, TIER
from text.test_k249_listings import Site
from text.test_text_jobs import _load_bill, _rows, _versions
from wa_wslws import conftest as wa_db

# --- the reads before K-312, to count what they returned ----------------------------------------

OLD_TARGETS = (
    "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
    " join core.sessions s on s.id = b.session_id"
    " where b.jurisdiction_id = %s and v.removed_at is null and b.removed_at is null"
)
OLD_LISTING_VERSIONS = (
    "select count(*) from core.bill_versions v join core.bills b on b.id = v.bill_id"
    " where b.jurisdiction_id = %s and v.removed_at is null and v.url is not null"
)
OLD_BACKLOG = f"""
with cur as ({CURRENT_SESSIONS}),
open as (
  select host, count(*) as n from ingest.jobs
  where kind = 'fetch_text' and status in ('pending', 'running') and host is not null
  group by host
),
due as (
  select v.id, ingest.url_host(v.url) as host, {TIER} as tier,
         b.last_action_on, v.ordinal
  from core.bill_versions v join core.bills b on b.id = v.bill_id
  where v.text_object_key is null and v.removed_at is null and v.url is not null
    and ingest.url_host(v.url) <> all(%s)
    and not exists (
      select 1 from ingest.jobs j
      where j.kind = 'fetch_text' and j.dedupe_key = 'fetch_text:' || v.id
        and (j.status in ('pending', 'running')
          or (j.status = 'dead' and not coalesce(
            j.last_error like '%%{NO_ANSWER}%%'
            and j.finished_at < now() - interval '{backfill.NO_ANSWER_RETRY}', false))))
),
ranked as (
  select d.*, row_number() over (
    partition by d.host order by d.tier, d.last_action_on desc nulls last, d.ordinal desc, d.id
  ) as n
  from due d
)
select r.id, r.tier from ranked r
left join open o on o.host = r.host
where r.host is not null and r.n <= %s - coalesce(o.n, 0)
order by r.tier, r.last_action_on desc nulls last, r.ordinal desc, r.id
"""


@pytest.fixture
def db() -> Iterator[Any]:
    """A scratch database copied from the migrated one, as the normalizer."""
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    c = wa_db.connect(name)
    try:
        yield c
    finally:
        c.close()
        wa_db.scratch_dbs.release(name)


@pytest.fixture
def raw(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


FTP_GROUP = "/bills/90R/billtext/pdf/house_bills/HB01200_HB01299"
TEXT = hashlib.sha256(b"stored before").digest()


def _give_text(conn: Any, urls: list[str]) -> None:
    _rows(
        conn,
        "update core.bill_versions set text_sha256 = %s, text_object_key = 'k312/stored'"
        " where url = any(%s::text[]) returning id",
        (TEXT, urls),
    )


# --- Texas: 50 with text, 3 without -------------------------------------------------------------


def _tx_listed(fake: ListingFtp) -> dict[str, str]:
    """name -> marker of the recorded HB 1200-1299 group listing."""
    return {e.name: e.marker for e in tx_text.entries(fake.listings[FTP_GROUP])}


@pytest.fixture
def tx50(db: Any) -> tuple[Any, list[str]]:
    """Texas 90R: HB 1200, HB 1208 and SB 31 with no text, and 50 other bills of the HB 1200
    group whose versions have text. Every listed file's marker is remembered as the listing
    shows it, so the listing is unchanged since the last run. Returns the URLs with text."""
    names = [
        n[:-4]
        for n in sorted(_tx_listed(tx_ftp()))
        if n.endswith("I.pdf") and n[:-4] not in TX_URLS
    ][:50]
    assert len(names) == 50
    conn = db
    url = "https://capitol.texas.gov/tlodocs/90R/billtext/pdf/{}.PDF"
    others = [("HB", int(n[2:7]), "tx-lower", url.format(n)) for n in names]
    seed(
        conn,
        "tx",
        TX,
        ("90R", "2027-01-12", "2027-05-31"),
        [
            ("HB", 1200, "tx-lower", TX_URLS["HB01200I"]),
            ("HB", 1208, "tx-lower", TX_URLS["HB01208I"]),
            ("SB", 31, "tx-upper", TX_URLS["SB00031I"]),
            *others,
        ],
    )
    with_text = [u for *_, u in others]
    _give_text(conn, with_text)
    _rows(
        conn,
        "update ingest.jobs set status = 'done' where dedupe_key = any(select 'fetch_text:' || id"
        " from core.bill_versions where url = any(%s::text[])) returning id",
        (with_text,),
    )
    fake = tx_ftp()
    root = f"ftp://{HOST}/bills/90R/billtext/pdf/"
    markers: dict[str, str] = {}
    for path, lines in fake.listings.items():
        if path.count("/") == 6:  # a group folder: /bills/90R/billtext/pdf/<type>/<group>
            for e in tx_text.entries(lines):
                markers[f"ftp://{HOST}{path}/{e.name}"] = e.marker
    assert all(p.startswith(root) for p in markers)
    bulk.remember(conn, tx_text.SOURCE, markers)
    return conn, with_text


class Spy:
    """Counts the versions the narrowed reads return."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.targets = 0
        self.with_text = 0
        real_targets, real_with = bulk.targets, bulk.with_text

        def targets(*a: Any, **kw: Any) -> Any:
            out = real_targets(*a, **kw)
            self.targets += sum(len(ts) for ts in out.values())
            return out

        def with_text(*a: Any, **kw: Any) -> Any:
            out = real_with(*a, **kw)
            self.with_text += sum(len(ts) for ts in out.values())
            return out

        monkeypatch.setattr(bulk, "targets", targets)
        monkeypatch.setattr(bulk, "with_text", with_text)


def _tx_run(conn: Any, store: LocalRawStore, fake: ListingFtp) -> Any:
    return tx_text.run(conn, store, FtpClient(UA, 0, connect=fake.connect).open(HOST), now=NOW)


def test_texas_unchanged_listing_reads_only_the_versions_with_no_text(
    tx50: tuple[Any, list[str]], raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, _ = tx50
    assert count(conn, OLD_TARGETS, TX) == 53  # what `targets` read before K-312
    # A worker holds HB 1208's job: the run writes its text but leaves the job to the worker.
    _rows(
        conn,
        "update ingest.jobs set status = 'running', locked_by = 'fleet', locked_at = now()"
        " where dedupe_key = (select 'fetch_text:' || id from core.bill_versions where url = %s)"
        " returning id",
        (TX_URLS["HB01208I"],),
    )
    spy = Spy(monkeypatch)
    _, counts, errors = _tx_run(conn, raw, tx_ftp())
    assert errors == []
    assert spy.targets == 3 and spy.with_text == 0
    assert counts["fetched"] == 3 and counts["texts_written"] == 3
    assert counts["jobs_settled"] == 2
    assert count(conn, "select count(*) from ingest.jobs where status = 'running'") == 1
    with_text = "select count(*) from core.bill_versions where text_sha256 is not null"
    assert count(conn, with_text) == 53


def test_texas_changed_entry_of_a_version_with_text_is_fetched_again(
    tx50: tuple[Any, list[str]], raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn, with_text = tx50
    fake = tx_ftp()
    changed = with_text[0].rsplit("/", 1)[1].replace(".PDF", ".pdf")
    listed = _tx_listed(fake)
    old = listed[changed]
    fake.listings[FTP_GROUP] = [
        ln.replace(old.split()[1], "09:01AM") if ln.endswith(changed) else ln
        for ln in fake.listings[FTP_GROUP]
    ]
    files = dict(fake.files)
    files[f"{FTP_GROUP}/{changed}"] = files[f"{FTP_GROUP}/HB01200I.pdf"]
    fake.files = files
    spy = Spy(monkeypatch)
    _, counts, errors = _tx_run(conn, raw, fake)
    assert errors == []
    assert spy.targets == 3 and spy.with_text == 1
    assert counts["fetched"] == 4 and counts["texts_written"] == 4
    sha = _rows(conn, "select text_sha256 from core.bill_versions where url = %s", (with_text[0],))
    assert bytes(sha[0][0]) != TEXT  # replaced by the changed file's text


# --- Washington listings: 50 with text, 3 without ----------------------------------------------

WA_PDF = "https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/{}.pdf"


class VersionSpy:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.rows = 0
        real = listings._versions

        def read(*a: Any, **kw: Any) -> Any:
            out = real(*a, **kw)
            self.rows += len(out)
            return out

        monkeypatch.setattr(listings, "_versions", read)


@pytest.fixture
def wa50(db: Any, raw: LocalRawStore) -> Any:
    """HB 1128's five versions and 50 House bills (1000 to 1049) whose versions have text, after
    one listings run handled them all."""
    conn, store = db, raw
    _load_bill(conn, store)
    others = [("HB", n, "wa-lower", WA_PDF.format(n)) for n in range(1000, 1050)]
    seed(conn, "wa", WA, ("2025-2026", "2025-01-13", "2026-03-12"), others)
    _give_text(conn, [u for *_, u in others])
    _rows(conn, "update ingest.jobs set status = 'done' where status = 'pending' returning id")
    _rows(
        conn,
        "insert into ingest.jobs (kind, payload, dedupe_key) select 'fetch_text',"
        " jsonb_build_object('version_id', v.id), 'fetch_text:' || v.id"
        " from core.bill_versions v join core.bills b on b.id = v.bill_id"
        " where b.base_number = 1128 on conflict do nothing returning id",
    )
    first = listings.sync(conn, store, STATES["wa"], Site())
    assert first.versions == 55 and first.published == 5
    # As if the versions were stored more than NEW_SINCE before the last run started.
    _rows(
        conn,
        "update ingest.runs set started_at = now() + interval '2 hours'"
        " where adapter = 'bulk-text-wa' returning id",
    )
    return conn


def test_listings_unchanged_listing_reads_only_the_versions_with_no_text(
    wa50: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = wa50
    versions = _versions(conn)
    three = [versions["1128"], versions["1128-S"], versions["1128-S2"]]
    # Three of HB 1128's versions lose their text, and their last fetch predates the files.
    _rows(
        conn,
        "update core.bill_versions set text_sha256 = null, text_object_key = null"
        " where id = any(%s::uuid[]) returning id",
        (three,),
    )
    _rows(
        conn,
        "update ingest.raw_objects set fetched_at = '2000-01-01' where source = 'bill-text'"
        " returning id",
    )
    _rows(
        conn,
        "update ingest.jobs set status = case when dedupe_key = %s then 'running' else 'pending'"
        " end, locked_by = case when dedupe_key = %s then 'fleet' end, locked_at = now()"
        " where id in (select max(id) from ingest.jobs where dedupe_key = any(%s::text[])"
        " group by dedupe_key) returning id",
        (f"fetch_text:{three[2]}",) * 2 + ([f"fetch_text:{v}" for v in three],),
    )
    assert count(conn, OLD_LISTING_VERSIONS, WA) == 55  # what `_VERSIONS` read before K-312
    spy = VersionSpy(monkeypatch)
    site = Site()
    counts = listings.sync(conn, raw, STATES["wa"], site)
    assert spy.rows == 3 and counts.versions == 3
    assert counts.folders == 3  # the remembered versions' folders are still listed
    assert counts.fetched == 2 and counts.published == 2 and counts.held == 1
    # A version has older, done jobs too: the newest row is read last, so it is the one kept.
    jobs = dict(
        _rows(
            conn,
            "select payload ->> 'version_id', status from ingest.jobs"
            " where dedupe_key = any(%s::text[]) order by id",
            ([f"fetch_text:{v}" for v in three],),
        )
    )
    assert jobs == {three[0]: "done", three[1]: "done", three[2]: "running"}

    # The held version is read again by the next run, which writes it once the worker is gone.
    _rows(conn, "update ingest.jobs set status = 'pending' where status = 'running' returning id")
    spy.rows = 0
    counts = listings.sync(conn, raw, STATES["wa"], Site())
    assert spy.rows == 1 and counts.published == 1


def test_listings_changed_file_of_a_version_with_text_is_fetched_again(
    wa50: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = wa50
    spy = VersionSpy(monkeypatch)
    site = Site(newer={"1128-S2.pdf": "12/31/2099 11:59 PM"})
    counts = listings.sync(conn, raw, STATES["wa"], site)
    assert spy.rows == 1 and counts.versions == 1
    assert [u.rsplit("/", 1)[1] for u in site.requests if u.endswith(".pdf")] == ["1128-S2.pdf"]
    assert counts.fetched == 1 and counts.unchanged == 1
    # Handled: the same listing next time reads nothing.
    spy.rows = 0
    again = listings.sync(
        conn, raw, STATES["wa"], Site(newer={"1128-S2.pdf": "12/31/2099 11:59 PM"})
    )
    assert spy.rows == 0 and again.fetched == 0


# --- _last_fetched in chunks --------------------------------------------------------------------


class Recorder:
    """A connection that records each statement's URL count and each commit."""

    def __init__(self) -> None:
        self.log: list[Any] = []

    def cursor(self) -> Recorder:
        return self

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        self.log.append(len(params[1]))

    def fetchall(self) -> list[Any]:
        return []

    def commit(self) -> None:
        self.log.append("commit")


def test_last_fetched_sends_at_most_a_thousand_urls_a_statement() -> None:
    rec = Recorder()
    urls = [f"https://example.test/{i}.pdf" for i in range(2500)]
    assert listings._last_fetched(rec, urls) == {}
    sizes = [x for x in rec.log if x != "commit"]
    assert len(sizes) >= 3 and max(sizes) <= 1000 and sum(sizes) == 2500
    # A commit after each statement: no transaction stays open across them.
    assert rec.log == [x for n in sizes for x in (n, "commit")]


# --- the backlog and its raise ------------------------------------------------------------------


class Statements:
    """A connection wrapper that counts the statements whose text contains `marker`."""

    def __init__(self, conn: Any, marker: str) -> None:
        self.conn, self.marker, self.n = conn, marker, 0

    def cursor(self) -> Any:
        real = self.conn.cursor()
        outer = self

        class Cur:
            rowcount = 0

            def execute(self, sql: str, params: Any = ()) -> None:
                if outer.marker in sql:
                    outer.n += 1
                real.execute(sql, params)
                self.rowcount = real.rowcount

            def fetchall(self) -> Any:
                return real.fetchall()

        return Cur()

    def commit(self) -> None:
        self.conn.commit()


@pytest.fixture
def two_sessions(db: Any, raw: LocalRawStore) -> Any:
    """HB 1128 and HB 1000 of 2025-26 (current), and HB 1000 of 2023-24 (older), every version
    with no text and no open job."""
    conn = db
    _load_bill(conn, raw)
    current = WA_PDF.format(1000)
    older = "https://lawfilesext.leg.wa.gov/biennium/2023-24/Pdf/Bills/House%20Bills/1000.pdf"
    seed(
        conn,
        "wa",
        WA,
        ("2025-2026", "2025-01-13", "2026-03-12"),
        [("HB", 1000, "wa-lower", current)],
    )
    seed(
        conn, "wa", WA, ("2023-2024", "2023-01-09", "2024-03-07"), [("HB", 1000, "wa-lower", older)]
    )
    _rows(conn, "update ingest.jobs set status = 'done' where kind = 'fetch_text' returning id")
    _rows(conn, "update core.bills set last_action_on = current_date returning id")
    return conn


def _current_versions(conn: Any) -> set[str]:
    return {
        str(i)
        for (i,) in _rows(
            conn,
            f"select v.id from core.bill_versions v join core.bills b on b.id = v.bill_id"
            f" where b.session_id in ({CURRENT_SESSIONS})",
        )
    }


def test_backlog_reads_current_sessions_as_the_old_backlog_did(two_sessions: Any) -> None:
    conn = two_sessions
    old = [
        (str(v), int(p))
        for v, p in _rows(conn, OLD_BACKLOG, (sorted(UNREACHABLE_HOSTS), backfill.PER_HOST))
    ]
    current = _current_versions(conn)
    assert {p for _, p in old} == {6, 8}  # both sessions are due
    assert backfill.backlog(conn, older=False) == [(v, p) for v, p in old if v in current]
    conn.commit()
    assert backfill.backlog(conn) == old  # the daily read: every session, as before
    conn.commit()


def test_raise_touches_only_current_session_jobs_in_batches(
    two_sessions: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = two_sessions
    due = backfill.backlog(conn)
    conn.commit()
    current = _current_versions(conn)
    older = [v for v, _ in due if v not in current]
    assert len(older) == 1
    # Every job queued at 8; the older one at 9, which no queue writes, to show it is not read.
    backfill.queue_tiered(conn, [(v, 9 if v in older else 8) for v, _ in due])
    monkeypatch.setattr(backfill, "BATCH", 1)
    spy = Statements(conn, "update ingest.jobs j set priority")
    raised = backfill.raise_open(spy)
    assert raised == len(due) - 1
    assert spy.n == 2  # one statement for each of the two current-session bills
    priorities = dict(
        _rows(
            conn,
            "select payload ->> 'version_id', priority from ingest.jobs"
            " where kind = 'fetch_text' and status = 'pending'",
        )
    )
    assert {priorities[v] for v in current if v in priorities} == {6}
    assert priorities[older[0]] == 9


def test_fleet_reads_every_session_once_a_day(monkeypatch: pytest.MonkeyPatch) -> None:
    from kestrel_ingest.text import fleet as fleet_mod

    calls: list[bool] = []
    monkeypatch.setattr(backfill, "raise_open", lambda conn: 0)
    monkeypatch.setattr(backfill, "queue_tiered", lambda conn, due: 0)

    def backlog(conn: Any, per_host: int, *, older: bool) -> list[Any]:
        calls.append(older)
        return []

    monkeypatch.setattr(backfill, "backlog", backlog)

    class Clock:
        t = 0.0

        def monotonic(self) -> float:
            return self.t

    class Conn:
        def commit(self) -> None:
            pass

    f = fleet_mod.Fleet.__new__(fleet_mod.Fleet)
    f.clock = Clock()  # type: ignore[assignment]
    f.per_host = 10
    f.backlog_older_at = float("-inf")
    f.counts = {}  # type: ignore[attr-defined]
    monkeypatch.setattr(fleet_mod.Fleet, "_count", lambda self, k, n: None)
    for hour in range(26):
        f.clock.t = hour * 3600.0  # type: ignore[attr-defined]
        f._queue_backlog(Conn())
    assert calls == [True] + [False] * 23 + [True, False]
