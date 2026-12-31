"""Source precedence in the shared committer (K-06, decision 0014).

In Washington the fast adapter (wa-wslws) is primary and Open States is secondary. Whichever
source writes a bill first, the result is one bill with the primary's fields, one row per
action and roll call, and one event per change:

- Primary first: Open States only fills empty bill fields and adds actions the primary lacks.
  It writes no stage events, no sponsors, and no duplicate roll call.
- Open States first: the primary takes over the rows Open States wrote, overwrites its fields,
  and announces nothing that Open States already announced.
- Neither source makes the other rewrite the bill on an unchanged run (per-source hashes).

The snapshots are hand-built; no test calls a live source.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot
from kestrel_ingest.pipeline.precedence import is_primary, primary_source
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, CastSnap, SponsorSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_precedence_test"
WA = JURISDICTIONS["wa"]
TZ = "America/Los_Angeles"
PRIMARY, SECONDARY = "wa-wslws", "openstates"

INTRO = ActionSnap(
    acted_on=date(2025, 1, 13),
    chamber_id="wa-lower",
    description="First reading, referred to Education.",
    classification=("introduction", "referral-committee"),
)
PASSED_COMMITTEE = ActionSnap(
    acted_on=date(2025, 2, 6),
    chamber_id="wa-lower",
    actor="committee",
    description="EDU - Majority; do pass.",
    classification=("committee-passage",),
)
RULES = ActionSnap(
    acted_on=date(2025, 2, 10),
    chamber_id="wa-lower",
    description="Referred to Rules 2 Review.",
    classification=("referral",),
)
THIRD_READING = ActionSnap(
    acted_on=date(2025, 3, 3),
    chamber_id="wa-lower",
    description="Third reading, passed; yeas, 60; nays, 38.",
    classification=("reading-3", "passage"),
)


def vote(source_key: str, **counts: int) -> VoteSnap:
    return VoteSnap(
        source_key=source_key,
        chamber_id="wa-lower",
        voted_on=date(2025, 3, 3),
        motion="Final Passage",
        motion_kind="passage",
        threshold="majority_elected",
        result="pass",
        reported_counts=counts,
    )


def primary_snap(number: int, **kw: Any) -> BillSnapshot:
    base: dict[str, Any] = dict(
        source=PRIMARY,
        source_key=f"2025-26/HB {number}",
        jurisdiction_id=WA.id,
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=number,
        identifier=f"HB {number}",
        origin_chamber_id="wa-lower",
        title="Concerning school safety.",
        introduced_on=date(2025, 1, 13),
        actions=(INTRO, PASSED_COMMITTEE),
        sponsors=(SponsorSnap(name_raw="Ortiz-Self", kind="primary", ordinal=1),),
    )
    base.update(kw)
    return BillSnapshot(**base)


def secondary_snap(number: int, **kw: Any) -> BillSnapshot:
    base: dict[str, Any] = dict(
        source=SECONDARY,
        source_key=f"ocd-bill/precedence-{number}",
        jurisdiction_id=WA.id,
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=number,
        identifier=f"HB {number}",
        origin_chamber_id="wa-lower",
        title="School safety",
        description="Requires each school district to adopt a safety plan.",
        subjects=("Education",),
        introduced_on=date(2025, 1, 13),
        actions=(INTRO, PASSED_COMMITTEE, RULES),
        sponsors=(SponsorSnap(name_raw="Lisa Ortiz-Self", kind="primary", ordinal=1),),
    )
    base.update(kw)
    return BillSnapshot(**base)


def admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_jurisdiction(c, WA, {})
        c.cursor().execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
            " 'biennium', true, '2025-01-13', '2026-03-12') on conflict do nothing",
            (WA.id,),
        )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


_bodies = iter(range(1_000_000))


def commit(conn: Any, store: LocalRawStore, snap: BillSnapshot) -> tuple[CommitResult, int]:
    """One live run of the snapshot's source, with its own raw object; returns the run id."""
    run_id = start_run(conn, snap.source, WA.id, "live")
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url=f"test://{snap.source}/{snap.source_key}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=f"{snap.source} {next(_bodies)}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    result = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=TZ
    )
    return result, run_id


def events(conn: Any, run_id: int) -> list[str]:
    return sorted(
        r[0] for r in query(conn, "select type from core.bill_events where run_id = %s", run_id)
    )


def bill(conn: Any, bill_id: str) -> dict[str, Any]:
    ((title, description, subjects, stage, changed_at),) = query(
        conn,
        "select title, description, subjects, stage, changed_at from core.bills where id = %s",
        bill_id,
    )
    return dict(
        title=title, description=description, subjects=subjects, stage=stage, changed_at=changed_at
    )


def actions(conn: Any, bill_id: str) -> list[tuple[str, str]]:
    """(description, owning source) of each live action row."""
    return query(
        conn,
        "select a.description, r.source from core.bill_actions a"
        " join ingest.raw_objects r on r.id = a.raw_object_id"
        " where a.bill_id = %s and a.removed_at is null order by a.acted_on, a.description",
        bill_id,
    )


def live_votes(conn: Any, bill_id: str) -> list[str]:
    return [
        r[0]
        for r in query(
            conn,
            "select source_key from core.votes where bill_id = %s and removed_at is null",
            bill_id,
        )
    ]


def test_washington_fast_adapter_is_primary() -> None:
    assert primary_source(WA.id) == PRIMARY
    assert is_primary(PRIMARY, WA.id) and not is_primary(SECONDARY, WA.id)
    # A jurisdiction with no fast adapter (Nebraska has one since K-148).
    assert primary_source(JURISDICTIONS["dc"].id) is None


def test_primary_first_then_open_states_only_fills_gaps(conn: Any, store: LocalRawStore) -> None:
    first, _ = commit(
        conn,
        store,
        primary_snap(
            1000,
            actions=(INTRO, PASSED_COMMITTEE, THIRD_READING),
            votes=(vote("wa/vote/1", aye=60, nay=38),),
        ),
    )
    assert first.is_new
    before = bill(conn, first.bill_id)
    sponsors = query(
        conn, "select name_raw from core.bill_sponsors where bill_id = %s", first.bill_id
    )

    os_snap = secondary_snap(
        1000,
        actions=(INTRO, PASSED_COMMITTEE, RULES, THIRD_READING),
        votes=(vote("ocd-vote/1", yes=60, no=38),),
    )
    second, run_id = commit(conn, store, os_snap)
    assert second.bill_id == first.bill_id and second.changed and not second.is_new
    # Only the action the primary lacks is announced: no bill, stage, or vote events.
    assert events(conn, run_id) == ["action.added"]
    after = bill(conn, first.bill_id)
    assert after["title"] == "Concerning school safety."  # the primary's field stays
    assert after["description"] == os_snap.description  # an empty field is filled
    assert after["subjects"] == ["Education"]
    assert after["stage"] == before["stage"]
    assert actions(conn, first.bill_id) == [
        ("First reading, referred to Education.", PRIMARY),
        ("EDU - Majority; do pass.", PRIMARY),
        ("Referred to Rules 2 Review.", SECONDARY),
        ("Third reading, passed; yeas, 60; nays, 38.", PRIMARY),
    ]
    assert live_votes(conn, first.bill_id) == ["wa/vote/1"]  # one roll call, one row
    assert (
        query(conn, "select name_raw from core.bill_sponsors where bill_id = %s", first.bill_id)
        == sponsors
    )

    # Unchanged runs of either source write nothing, in any order (no flip-flop).
    for snap in (
        os_snap,
        primary_snap(
            1000,
            actions=(INTRO, PASSED_COMMITTEE, THIRD_READING),
            votes=(vote("wa/vote/1", aye=60, nay=38),),
        ),
        os_snap,
    ):
        again, run_id = commit(conn, store, snap)
        assert not again.changed and events(conn, run_id) == []
    assert bill(conn, first.bill_id)["changed_at"] == after["changed_at"]


def test_open_states_first_then_the_primary_takes_over(conn: Any, store: LocalRawStore) -> None:
    os_snap = secondary_snap(1001, votes=(vote("ocd-vote/2", yes=97, no=0),))
    first, run_id = commit(conn, store, os_snap)
    assert first.is_new
    announced = events(conn, run_id)
    assert announced.count("action.added") == 3 and "vote.recorded" in announced

    wa_snap = primary_snap(
        1001,
        title="Concerning school safety plans.",
        actions=(INTRO, PASSED_COMMITTEE),
        votes=(vote("wa/vote/2", aye=97, nay=0),),
    )
    second, run_id = commit(conn, store, wa_snap)
    assert second.bill_id == first.bill_id and not second.is_new
    # Everything the primary sent was announced already: no second event.
    assert events(conn, run_id) == []
    after = bill(conn, first.bill_id)
    assert after["title"] == "Concerning school safety plans."  # the primary's field wins
    assert after["description"] == os_snap.description  # a field the primary leaves empty stays
    assert actions(conn, first.bill_id) == [
        ("First reading, referred to Education.", PRIMARY),
        ("EDU - Majority; do pass.", PRIMARY),
        ("Referred to Rules 2 Review.", SECONDARY),
    ]
    assert live_votes(conn, first.bill_id) == ["wa/vote/2"]  # Open States' copy is retired
    # The primary's sponsor list replaces Open States' (no removal is invented).
    assert query(
        conn,
        "select name_raw, removed_on from core.bill_sponsors where bill_id = %s",
        first.bill_id,
    ) == [("Ortiz-Self", None)]

    # Open States sees a new action: only that action is added and announced.
    later = secondary_snap(
        1001,
        actions=(INTRO, PASSED_COMMITTEE, RULES, THIRD_READING),
        votes=(vote("ocd-vote/2", yes=97, no=0),),
    )
    third, run_id = commit(conn, store, later)
    assert third.changed and events(conn, run_id) == ["action.added"]
    assert bill(conn, first.bill_id)["title"] == "Concerning school safety plans."
    assert live_votes(conn, first.bill_id) == ["wa/vote/2"]
    assert len(actions(conn, first.bill_id)) == 4

    # And the primary, unchanged, writes nothing.
    again, run_id = commit(conn, store, wa_snap)
    assert not again.changed and events(conn, run_id) == []


def _with_casts(v: VoteSnap, aye: int, nay: int) -> VoteSnap:
    casts = tuple(CastSnap(name_raw=f"Member {i}", position="aye") for i in range(aye)) + tuple(
        CastSnap(name_raw=f"Member {aye + i}", position="nay") for i in range(nay)
    )
    return v.model_copy(update={"casts": casts})


def _held(conn: Any, bill_id: str) -> list[tuple[Any, ...]]:
    from kestrel_ingest.alerts import holds

    return query(
        conn,
        "select k.dedupe_key from core.event_keys k join core.bill_events e on e.event_id = k.id"
        f" where e.bill_id = %s and {holds.held('k')}",
        bill_id,
    )


@pytest.mark.skipif(
    not (
        Path(__file__).resolve().parents[3] / "services/ingest/src/kestrel_ingest/alerts"
    ).exists(),
    reason="open-core mode: requires alerts module",
)
def test_a_primary_roll_call_that_adds_up_releases_a_held_secondary_vote(
    conn: Any, store: LocalRawStore
) -> None:
    """Decision 0025: Open States announces a roll call whose casts miss one Aye, so its alert
    is held. The primary's copy of the same roll call has every cast: it replaces Open States'
    row with no new event, and the announced event is released."""
    held_copy = _with_casts(vote("ocd-vote/held-1", yes=60, no=38), 59, 38)
    first, _ = commit(conn, store, secondary_snap(1201, votes=(held_copy,)))
    assert _held(conn, first.bill_id) == [("ocd-vote/held-1",)]

    full = _with_casts(vote("wa/vote/held-1", aye=60, nay=38), 60, 38)
    second, run_id = commit(conn, store, primary_snap(1201, votes=(full,)))
    assert events(conn, run_id) == []
    assert live_votes(conn, second.bill_id) == ["wa/vote/held-1"]
    assert _held(conn, first.bill_id) == []
    assert query(
        conn, "select checked_by from core.votes where source_key = 'ocd-vote/held-1'"
    ) == [(f"{PRIMARY} roll call",)]


@pytest.mark.skipif(
    not (
        Path(__file__).resolve().parents[3] / "services/ingest/src/kestrel_ingest/alerts"
    ).exists(),
    reason="open-core mode: requires alerts module",
)
def test_a_primary_roll_call_that_also_misses_keeps_the_hold_and_lists_it(
    conn: Any, store: LocalRawStore
) -> None:
    from kestrel_ingest.alerts import holds

    first, _ = commit(
        conn,
        store,
        secondary_snap(1202, votes=(_with_casts(vote("ocd-vote/held-2", yes=60, no=38), 59, 38),)),
    )
    commit(
        conn,
        store,
        primary_snap(1202, votes=(_with_casts(vote("wa/vote/held-2", aye=60, nay=38), 58, 38),)),
    )
    assert _held(conn, first.bill_id) == [("ocd-vote/held-2",)]
    # The retired copy still holds the event, so the operator list shows it, marked replaced.
    retired = [r for r in holds.held_votes(conn) if r[1] == "HB 1202"]
    assert len(retired) == 1 and retired[0][5] is True
    assert holds.check(conn, str(retired[0][0]), "Pat Reviewer")
    assert _held(conn, first.bill_id) == []


FEED = "wa-roll-call-feed"  # a stand-in for a legislature's own roll call feed (decision 0095)


@pytest.fixture
def feed_outranks_open_states(monkeypatch: pytest.MonkeyPatch) -> None:
    """Washington as a state where Open States writes the bills and the legislature's own feed
    writes the roll calls (as in Arkansas and Massachusetts)."""
    from kestrel_ingest.pipeline import precedence

    monkeypatch.setattr(precedence, "PRIMARY_SOURCE", {})
    monkeypatch.setattr(precedence, "ROLL_CALL_SOURCE", {WA.id: FEED})


def feed(conn: Any, store: LocalRawStore, number: int, *votes: VoteSnap) -> tuple[Any, int]:
    """One live run of the roll call feed for HB `number`; returns its result and run id."""
    from kestrel_ingest.pipeline.commit import commit_bill_votes

    run_id = start_run(conn, FEED, WA.id, "live")
    raw = RawObject(
        RawRef(FEED, f"HB {number}"),
        (
            RawPart(
                name="body",
                url=f"test://{FEED}/{number}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=f"{FEED} {next(_bodies)}".encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    result = commit_bill_votes(
        conn,
        votes,
        source=FEED,
        jurisdiction_id=WA.id,
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=number,
        run_id=run_id,
        run_kind="live",
        raw_object_id=raw_id,
    )
    return result, run_id


@pytest.mark.usefixtures("feed_outranks_open_states")
def test_the_roll_call_feed_takes_over_open_states_copy(conn: Any, store: LocalRawStore) -> None:
    first, run_id = commit(
        conn, store, secondary_snap(1301, votes=(vote("ocd-vote/1301", yes=60, no=38),))
    )
    assert "vote.recorded" in events(conn, run_id)

    result, run_id = feed(conn, store, 1301, vote(f"{FEED}:1301", aye=60, nay=38))
    assert result is not None and result.written == 1 and result.recorded == 0
    assert events(conn, run_id) == []  # Open States announced it already
    assert live_votes(conn, first.bill_id) == [f"{FEED}:1301"]

    # Open States changes the bill and still lists the roll call: its copy stays retired.
    later = secondary_snap(
        1301,
        actions=(INTRO, PASSED_COMMITTEE, RULES, THIRD_READING),
        votes=(vote("ocd-vote/1301", yes=60, no=38), vote("ocd-vote/1301-b", yes=50, no=48)),
    )
    _, run_id = commit(conn, store, later)
    assert events(conn, run_id).count("vote.recorded") == 1  # only the roll call the feed lacks
    assert sorted(live_votes(conn, first.bill_id)) == ["ocd-vote/1301-b", f"{FEED}:1301"]


@pytest.mark.usefixtures("feed_outranks_open_states")
def test_open_states_adds_no_copy_of_a_feed_roll_call(conn: Any, store: LocalRawStore) -> None:
    first, _ = commit(conn, store, secondary_snap(1302))
    _, run_id = feed(conn, store, 1302, vote(f"{FEED}:1302", aye=60, nay=38))
    assert events(conn, run_id) == ["vote.recorded"]

    later = secondary_snap(
        1302,
        actions=(INTRO, PASSED_COMMITTEE, RULES, THIRD_READING),
        votes=(vote("ocd-vote/1302", yes=60, no=38),),
    )
    _, run_id = commit(conn, store, later)
    assert "vote.recorded" not in events(conn, run_id)
    assert live_votes(conn, first.bill_id) == [f"{FEED}:1302"]


def _casts_only(source_key: str, aye: int, nay: int) -> VoteSnap:
    """A feed roll call with casts and no printed counts (as New Jersey's archive gives)."""
    return _with_casts(vote(source_key), aye, nay)


@pytest.mark.usefixtures("feed_outranks_open_states")
def test_a_feed_roll_call_without_counts_still_keeps_open_states_out(
    conn: Any, store: LocalRawStore
) -> None:
    # Open States first: the feed's casts match Open States' printed counts.
    first, _ = commit(
        conn, store, secondary_snap(1303, votes=(vote("ocd-vote/1303", yes=40, no=0),))
    )
    result, run_id = feed(conn, store, 1303, _casts_only(f"{FEED}:1303", 40, 0))
    assert result is not None and result.recorded == 0 and events(conn, run_id) == []
    assert live_votes(conn, first.bill_id) == [f"{FEED}:1303"]
    # A changed Open States snapshot that still lists the roll call does not revive its copy:
    # the feed's row, with no printed counts, is matched by its casts.
    later = secondary_snap(
        1303,
        actions=(INTRO, PASSED_COMMITTEE, RULES, THIRD_READING),
        votes=(vote("ocd-vote/1303", yes=40, no=0),),
    )
    _, run_id = commit(conn, store, later)
    assert "vote.recorded" not in events(conn, run_id)
    assert live_votes(conn, first.bill_id) == [f"{FEED}:1303"]

    # The feed first: Open States adds no copy of it.
    second, _ = commit(conn, store, secondary_snap(1304))
    feed(conn, store, 1304, _casts_only(f"{FEED}:1304", 21, 17))
    later = secondary_snap(
        1304,
        actions=(INTRO, PASSED_COMMITTEE, RULES, THIRD_READING),
        votes=(vote("ocd-vote/1304", yes=21, no=17),),
    )
    _, run_id = commit(conn, store, later)
    assert "vote.recorded" not in events(conn, run_id)
    assert live_votes(conn, second.bill_id) == [f"{FEED}:1304"]


@pytest.mark.usefixtures("feed_outranks_open_states")
def test_a_retired_copy_points_at_the_row_that_replaced_it(conn: Any, store: LocalRawStore) -> None:
    commit(conn, store, secondary_snap(1305, votes=(vote("ocd-vote/1305", yes=60, no=38),)))
    feed(conn, store, 1305, vote(f"{FEED}:1305", aye=60, nay=38))
    ((copy_removed, points_at),) = query(
        conn,
        "select o.removed_at is not null, o.replaced_by = n.id from core.votes o, core.votes n"
        " where o.source_key = 'ocd-vote/1305' and n.source_key = %s",
        f"{FEED}:1305",
    )
    assert copy_removed and points_at


def test_the_primary_points_open_states_copy_at_its_row(conn: Any, store: LocalRawStore) -> None:
    commit(conn, store, secondary_snap(1306, votes=(vote("ocd-vote/1306", yes=97, no=0),)))
    commit(conn, store, primary_snap(1306, votes=(vote("wa/vote/1306", aye=97, nay=0),)))
    assert query(
        conn,
        "select o.replaced_by = n.id from core.votes o, core.votes n"
        " where o.source_key = 'ocd-vote/1306' and n.source_key = 'wa/vote/1306'",
    ) == [(True,)]
