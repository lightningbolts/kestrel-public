"""K-353: `--fill-casts` fills the committee roll calls stored without casts (decision 0424).

The database is seeded as production stood: the adapter's backfill ran before it read
committee records (they are served here as 404, so none is stored), and Open States had
stored AB 3's Assembly Education report (Ayes 8, Noes 5, February 17, 2025) as a roll call with
its counts only. It also stored Senate Organization's hearing waiver on AB 604 (Ayes 3, Noes 2),
for which the Legislature publishes no names. The payloads are the recorded ones
(tests/fixtures/wi_legis); no test calls the site (rule 14).
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fast import wi_fixtures as wi
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.wi_legis import live, parse
from kestrel_ingest.adapters.wi_legis.parse import WI
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

FEB18 = datetime(2026, 2, 19, 5, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
OS_AB3 = "ocd-vote/k353-ab3-education"
OS_AB604 = "ocd-vote/k353-ab604-waiver"


@pytest.fixture
def scratch() -> Iterator[str]:
    """A scratch database copied from the migrated one."""
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(scratch: str) -> Iterator[Any]:
    """The scratch database, as the normalizer."""
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Any) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def _without_records(routes: dict[str, Recorded]) -> dict[str, Recorded]:
    return {
        url: Recorded(b"Not Found", "text/html", status=404) if "/related/records/" in url else r
        for url, r in routes.items()
    }


def _os_vote(
    conn: Any, key: str, code: str, chamber: str, on: date, motion: str, n: tuple[int, int]
) -> None:
    """A roll call as the Open States loader stores one from a history line: counts, no casts."""
    cur = conn.cursor()
    cur.execute("select min(id) from ingest.runs")
    run_id = cur.fetchone()[0]
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
        " values (%s, 'openstates', %s, 0, sha256(%s::bytea), 'openstates/k353') returning id",
        (run_id, f"os://{key}", key.encode()),
    )
    raw_id = cur.fetchone()[0]
    bill = parse.bill_ref(code)
    assert bill is not None
    cur.execute(
        "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, result, reported_counts, counts_match, source_key, raw_object_id)"
        " select b.session_id, %s, b.id, %s, %s, 'other', 'other', 'roll_call', 'pass', %s, null,"
        " %s, %s from core.bills b where b.jurisdiction_id = %s and b.bill_type = %s"
        " and b.base_number = %s",
        (
            chamber,
            on,
            motion,
            json.dumps({"yes": n[0], "no": n[1]}),
            key,
            raw_id,
            WI,
            bill.bill_type,
            bill.number,
        ),
    )
    assert cur.rowcount == 1
    conn.commit()


@pytest.fixture
def seeded(conn: Any, store: LocalRawStore) -> Any:
    before = ReplayHttp(_without_records(wi.site(wi.BEFORE, last_vote=wi.LAST_VOTE_BEFORE)))
    result = live.run_live(conn, before, store, now=FEB18)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["records_missing"] > 0
    _os_vote(
        conn,
        OS_AB3,
        "ab3",
        "wi-lower",
        date(2025, 2, 17),
        "Report passage recommended by Committee on Education, Ayes 8, Noes 5",
        (8, 5),
    )
    _os_vote(
        conn,
        OS_AB604,
        "ab604",
        "wi-upper",
        date(2026, 3, 16),
        "Public hearing requirement waived by committee on Senate Organization, pursuant to"
        " Senate Rule 18 (1m), Ayes 3, Noes 2",
        (3, 2),
    )
    return conn


def castless(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select v.source_key from core.votes v where v.removed_at is null"
        " and v.record_kind = 'roll_call'"
        " and not exists (select 1 from core.vote_casts c where c.vote_id = v.id) order by 1"
    )
    rows = [r[0] for r in cur.fetchall()]
    conn.commit()
    return rows


def test_the_seed_has_the_production_gap(seeded: Any) -> None:
    assert castless(seeded) == [OS_AB3, OS_AB604]
    assert count(seeded, "select count(*) from core.votes where source_key like 'rocp%%'") == 0


def test_fill_casts_names_the_castless_committee_vote_silently(
    seeded: Any, store: LocalRawStore
) -> None:
    conn = seeded
    state = live.State.load(load_cursor(conn, parse.SOURCE, WI).value)
    assert live.fill_todo(conn, state) == ["ab3", "ab604"]
    http = wi.replay(wi.DAY, last_vote=wi.LAST_VOTE)
    result = live.fill_casts(conn, http, store, now=LATER)
    assert result.status == "succeeded", result.errors
    # A backfill run with no events, so no deliveries: every delivery comes from one event
    # (rule 5).
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == 0
    # Only the two bills: their pages and their committee records.
    pages = [u for u in http.urls if "/proposals/" in u]
    assert pages == [parse.proposal_url(wi.YEAR, wi.ref(c)) for c in ("ab3", "ab604")]
    assert all("/proposals/" in u or "/related/records/" in u for u in http.urls)
    # AB 3's committee vote now has its 13 members, adding up to the counts, and Open States'
    # counts-only copy points at it.
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.chamber_id, v.voted_on, v.reported_counts, v.counts_match"
        " from core.votes v where v.source_key = 'rocp1900584.1' and v.removed_at is null"
    )
    vote_id, chamber, on, counts, match = cur.fetchone()
    assert (chamber, on, match) == ("wi-lower", date(2025, 2, 17), True)
    assert (json.loads(counts) if isinstance(counts, str) else counts) == {"aye": 8, "nay": 5}
    cur.execute("select position from core.vote_casts where vote_id = %s", (vote_id,))
    assert Counter(r[0] for r in cur.fetchall()) == Counter({"aye": 8, "nay": 5})
    cur.execute(
        "select removed_at is not null, replaced_by from core.votes where source_key = %s",
        (OS_AB3,),
    )
    removed, replaced_by = cur.fetchone()
    assert removed is True and str(replaced_by) == str(vote_id)
    conn.commit()
    # The hearing waiver has no published names: it stays as it was.
    assert castless(conn) == [OS_AB604]
    assert live.State.load(load_cursor(conn, parse.SOURCE, WI).value).filled == [
        "ab3",
        "ab604",
    ]


def test_a_second_fill_fetches_nothing(seeded: Any, store: LocalRawStore) -> None:
    conn = seeded
    live.fill_casts(conn, wi.replay(wi.DAY, last_vote=wi.LAST_VOTE), store, now=LATER)
    again = wi.replay(wi.DAY, last_vote=wi.LAST_VOTE)
    result = live.fill_casts(conn, again, store, now=LATER)
    assert result.status == "succeeded", result.errors
    assert again.urls == [] and result.counts["requests"] == 0
    assert run_events(conn, result.run_id) == []
    assert castless(conn) == [OS_AB604]


def test_the_fill_remembers_the_records_it_stored(seeded: Any, store: LocalRawStore) -> None:
    """After the fill, AB 3's records are in the cursor, so a later read of its page takes
    them from the raw store, not the site."""
    conn = seeded
    live.fill_casts(conn, wi.replay(wi.DAY, last_vote=wi.LAST_VOTE), store, now=LATER)
    state = live.State.load(load_cursor(conn, parse.SOURCE, WI).value)
    assert {"1900584", "1991863"} <= set(state.records)


def test_fill_casts_needs_the_first_backfill(conn: Any, store: LocalRawStore) -> None:
    with pytest.raises(RuntimeError, match="first backfill"):
        live.fill_casts(conn, ReplayHttp({}), store, now=LATER)
