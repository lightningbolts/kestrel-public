"""K-974: link_mentions looks only at this transaction's filings and at federal bills added or
changed since its marker (decision 0871)."""

from __future__ import annotations

import json
import random
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.lobbying import lda, lda_store
from test_k07_live_db import HOST
from test_k246_lda import JUMP, NOW, FakeClient, conn, one, rows  # noqa: F401 - conn fixture

OLD = "now() - interval '1 hour'"  # outside the marker's overlap


@pytest.fixture
def seed(conn: Any) -> Any:  # noqa: F811
    """The K-246 database, its one bill (H.R. 3633) stored an hour ago."""
    execute(conn, f"update core.bills set changed_at = {OLD}")
    execute(conn, "insert into core.lda_issue_codes values ('FIN', 'Finance')")
    org = one(conn, "insert into core.orgs (name, normalized_name) values ('A', 'a')"
                    " returning id::text")  # fmt: skip
    execute(conn, "insert into core.lda_registrants (id, name, content_hash)"
                  " values (1, 'R', 'x')")  # fmt: skip
    execute(conn, "insert into core.lda_clients (id, registrant_id, name, org_id, content_hash)"
                  " values (1, 1, 'C', %s, 'x')", org)  # fmt: skip
    return conn


def execute(c: Any, sql: str, *args: Any) -> None:
    c.cursor().execute(sql, args)
    c.commit()


def filing(c: Any, *numbers: int) -> str:
    """One report naming H.R. `numbers`, uncommitted, as upsert_filing leaves it."""
    key = str(uuid.uuid4())
    cur = c.cursor()
    cur.execute(
        "insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,"
        " filing_year, filing_period, period_start, period_end, registrant_id, client_id,"
        " posted_at, document_url, content_hash) values (%s, 'Q1', 'report', false, false, 2025,"
        " 'first_quarter', '2025-01-01', '2025-03-31', 1, 1, now(), 'u', 'x')",
        (key,),
    )
    cur.execute(
        "insert into core.lda_activities (filing_uuid, ordinal, issue_code, description,"
        " foreign_entity_issues, government_entities) values (%s, 1, 'FIN', 'd', '', '{}')",
        (key,),
    )
    for n in numbers:
        cur.execute(
            "insert into core.lda_bill_mentions values (%s, 1, 119, 'HR', %s, %s)",
            (key, n, f"H.R. {n}"),
        )
    return key


def bill(c: Any, number: int, changed: str = "now()") -> str:
    """One stored H.R. of the 119th, uncommitted."""
    cur = c.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
        " identifier, title, stage, content_hash, changed_at) select %s, s.id, 'HR', %s, %s,"
        f" 't', 'introduced', 'x', {changed} from core.sessions s where s.jurisdiction_id = %s"
        " and s.identifier = '119' returning id::text",
        (US, number, f"H.R. {number}", US),
    )
    return str(cur.fetchone()[0])


def link(c: Any, *written: str, full: bool = False) -> tuple[int, set[Any]]:
    affected: lda_store.Affected = set()
    n = lda_store.link_mentions(c.cursor(), affected, written, full=full)
    c.commit()
    return n, affected


def links(c: Any) -> list[tuple[Any, ...]]:
    return rows(c, "select filing_uuid::text, base_number, bill_id::text"
                   " from core.lda_bill_mentions order by 1, 2")  # fmt: skip


def marker(c: Any) -> Any:
    return one(c, "select cursor->>'bills_since' from ingest.cursors where adapter = %s",
               lda_store.LINK_CURSOR)  # fmt: skip


def test_new_mention_of_a_stored_bill(seed: Any) -> None:
    link(seed)  # no marker: the full pass, which sets it
    key = filing(seed, 3633, 9)
    n, affected = link(seed, key)
    assert n == 1 and [p for _, p in affected] == [date(2025, 1, 1)]
    assert [(number, b is not None) for _, number, b in links(seed)] == [(9, False), (3633, True)]


def test_old_mention_of_a_newly_stored_bill(seed: Any) -> None:
    link(seed)
    link(seed, filing(seed, 7))
    before = marker(seed)
    bill(seed, 7)
    seed.commit()
    assert link(seed)[0] == 1
    assert links(seed)[0][2] is not None
    assert marker(seed) > before


def test_merged_and_renumbered_bills(seed: Any) -> None:
    old = bill(seed, 10, OLD)
    link(seed, filing(seed, 10, 11), full=True)
    # A merge that drops the row (the FK empties its mentions) and stores the bill again.
    execute(seed, "delete from core.bills where id = %s", old)
    new = bill(seed, 10)
    seed.commit()
    assert link(seed)[0] == 1 and links(seed)[0][2] == new
    execute(seed, "update core.bills set base_number = 11, changed_at = now() where id = %s", new)
    assert link(seed)[0] == 1
    assert [b for _, _, b in links(seed)] == [new, new]  # as the full pass: nothing is unlinked
    assert link(seed, full=True)[0] == 0


def test_a_failed_pass_is_repeated(seed: Any, tmp_path: Path,
                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    link(seed)
    link(seed, filing(seed, 7))
    bill(seed, 7)
    seed.commit()
    before = marker(seed)
    client = FakeClient({lda.year_url(2025, 1): JUMP})
    args = dict(hours=1, years=[2025], now=NOW)

    def fail(*_: Any) -> None:
        raise RuntimeError("boom")

    with monkeypatch.context() as m:
        m.setattr(lda_store, "sync_links", fail)
        runs = lda.run_all(seed, client, DirStore(tmp_path), **args)
    assert runs[0].errors and runs[1].errors
    assert marker(seed) == before and links(seed)[0][2] is None
    assert one(seed, "select count(*) from core.lda_filings") == 1  # the page rolled back whole
    runs = lda.run_all(seed, client, DirStore(tmp_path), **args)
    assert not any(r.errors for r in runs)
    assert marker(seed) > before
    assert one(seed, "select count(*) from core.lda_bill_mentions where bill_id is null") == 0


def test_a_late_commit_is_not_missed(seed: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lda_store, "LINK_OVERLAP", timedelta(0))  # only the open-transaction floor
    link(seed)
    link(seed, filing(seed, 7, 8))
    name = one(seed, "select current_database()")
    late = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        bill(late, 7)  # its changed_at is now, and it commits after the pass below
        bill(seed, 8)  # newer, committed first: a newest-changed_at marker would pass H.R. 7
        seed.commit()
        assert link(seed)[0] == 1
        late.commit()
    finally:
        late.close()
    assert link(seed)[0] == 1
    assert all(b is not None for _, _, b in links(seed))


def test_link_all_flag_tries_every_mention(seed: Any, tmp_path: Path) -> None:
    link(seed)
    link(seed, filing(seed, 7))
    bill(seed, 7, OLD)  # before the marker: only the full pass finds it
    seed.commit()
    lda.run_all(seed, FakeClient({}), DirStore(tmp_path), hours=0, backfill=False, now=NOW)
    assert links(seed)[0][2] is None
    lda.run_all(seed, FakeClient({}), DirStore(tmp_path), hours=0, backfill=False, now=NOW,
                link_all=True)  # fmt: skip
    assert links(seed)[0][2] is not None


@pytest.mark.parametrize("seed_number", [1, 2, 3])
def test_same_result_as_the_full_pass(seed: Any, seed_number: int) -> None:
    rng = random.Random(seed_number)
    stored: dict[int, str] = {}
    got: set[Any] = set()
    got |= link(seed)[1]
    for _ in range(15):
        written = [filing(seed, *rng.sample(range(1, 60), 3)) for _ in range(rng.randrange(3))]
        for number in rng.sample(range(1, 60), rng.randrange(4)):
            if number in stored:
                continue
            if stored and rng.random() < 0.3:  # renumber a stored bill
                old = rng.choice(sorted(stored))
                stored[number] = stored.pop(old)
                seed.cursor().execute(
                    "update core.bills set base_number = %s, changed_at = now() where id = %s",
                    (number, stored[number]),
                )
            else:
                stored[number] = bill(seed, number)
        n = lda_store.link_mentions(seed.cursor(), got, written)
        seed.commit()
        assert n >= 0
    incremental = links(seed)
    assert link(seed, full=True)[0] == 0 and links(seed) == incremental
    assert any(b for _, _, b in incremental) and any(b is None for _, _, b in incremental)


def cursor_at(c: Any, key: str, shift: str) -> None:
    """Sets one time in the link cursor to the database's now() plus `shift`."""
    execute(c, "update ingest.cursors set cursor = jsonb_set(cursor, array[%s],"
               " to_jsonb(now() + %s::interval)) where adapter = %s",
            key, shift, lda_store.LINK_CURSOR)  # fmt: skip


def full_at(c: Any) -> Any:
    return one(c, "select (cursor->>'full_at')::timestamptz from ingest.cursors"
                  " where adapter = %s", lda_store.LINK_CURSOR)  # fmt: skip


def test_a_deleted_bills_mention_is_linked_by_the_daily_pass(seed: Any) -> None:
    a = bill(seed, 10, OLD)
    link(seed, filing(seed, 10), full=True)
    execute(seed, "update core.bills set base_number = 11, changed_at = now() where id = %s", a)
    b = bill(seed, 10, OLD)  # takes the number, and is already behind the marker
    seed.commit()
    execute(seed, "delete from core.bills where id = %s", a)  # the FK empties the mention
    assert link(seed)[0] == 0  # the hourly pass cannot see it
    cursor_at(seed, "full_at", "-21 hours")
    n, affected = link(seed)
    assert n == 1 and len(affected) == 1 and links(seed)[0][2] == b
    assert abs(one(seed, "select now()") - full_at(seed)) < timedelta(minutes=1)


def test_a_mention_two_passes_missed_is_linked_by_the_daily_pass(seed: Any) -> None:
    link(seed)
    name = one(seed, "select current_database()")
    other = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        key = filing(other, 7)  # written and linked before the bill commits, committed after
        lda_store.link_mentions(other.cursor(), set(), [key])
        bill(seed, 7, "now() - interval '10 minutes'")  # a transaction that began earlier
        seed.commit()
        # An independent pass, its overlap already passed: the marker goes beyond the bill.
        assert link(seed)[0] == 0
        other.commit()
    finally:
        other.close()
    assert link(seed)[0] == 0 and links(seed)[0][2] is None
    cursor_at(seed, "full_at", "-21 hours")
    assert link(seed)[0] == 1 and links(seed)[0][2] is not None


@pytest.mark.parametrize("key", ["bills_since", "full_at"])
def test_a_time_in_the_future_runs_the_full_pass(seed: Any, key: str) -> None:
    link(seed)
    link(seed, filing(seed, 7))
    bill(seed, 7, OLD)  # as after a clock moved back: its changed_at is behind the marker
    seed.commit()
    cursor_at(seed, key, "1 hour")
    assert link(seed)[0] == 1
    now = one(seed, "select now()")
    assert full_at(seed) <= now
    assert one(seed, "select (cursor->>'bills_since')::timestamptz from ingest.cursors"
                     " where adapter = %s", lda_store.LINK_CURSOR) <= now  # fmt: skip


def test_an_hourly_pass_keeps_the_time_of_the_full_pass(seed: Any) -> None:
    link(seed)
    cursor_at(seed, "full_at", "-19 hours")
    before, since = full_at(seed), marker(seed)
    bill(seed, 7)
    seed.commit()
    link(seed)
    assert full_at(seed) == before and marker(seed) > since


class Recording:
    def __init__(self, cur: Any) -> None:
        self.cur, self.ran = cur, []

    def execute(self, sql: str, args: Any = ()) -> None:
        self.ran.append((sql, args))
        self.cur.execute(sql, args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.cur, name)


def catalog_blocks(plan: dict[str, Any]) -> int:
    """pg_stat_activity looks its database up in pg_database, whose size is the cluster's:
    thousands of dropped test databases on a shared one."""
    if plan.get("Relation Name") == "pg_database":
        return int(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"])
    return sum(catalog_blocks(p) for p in plan.get("Plans", []))


def test_an_idle_pass_reads_little_and_writes_nothing(seed: Any) -> None:
    execute(seed, "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
                  " identifier, title, stage, content_hash, changed_at) select %s, s.id, 'S', g,"
                  f" 'S. ' || g, 't', 'introduced', 'x', {OLD} from core.sessions s,"
                  " generate_series(1, 20000) g where s.identifier = '119'", US)  # fmt: skip
    for start in range(1, 2000, 100):
        filing(seed, *range(start, start + 100))
    seed.commit()
    name = one(seed, "select current_database()")
    admin = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    admin.autocommit = True
    admin.cursor().execute("analyze")
    admin.close()
    link(seed)
    cursor_at(seed, "full_at", "-19 hours")  # between two daily passes
    before = one(seed, "select (xmin::text, cursor)::text from ingest.cursors"
                       " where adapter = %s", lda_store.LINK_CURSOR)  # fmt: skip
    cur = Recording(seed.cursor())
    assert lda_store.link_mentions(cur, set()) == 0
    # No transaction id: not one row was written or locked.
    cur.cur.execute("select pg_current_xact_id_if_assigned()::text")
    assert cur.cur.fetchone()[0] is None
    seed.commit()
    assert len(cur.ran) == 2 and all(sql.startswith("select") for sql, _ in cur.ran)
    blocks = 0
    for sql, args in cur.ran:
        found = one(seed, "explain (analyze, buffers, format json) " + sql, *args)
        plan = (json.loads(found) if isinstance(found, str) else found)[0]["Plan"]
        blocks += plan["Shared Hit Blocks"] + plan["Shared Read Blocks"] - catalog_blocks(plan)
    assert blocks < 10, blocks
    assert before == one(seed, "select (xmin::text, cursor)::text from ingest.cursors"
                               " where adapter = %s", lda_store.LINK_CURSOR)  # fmt: skip
