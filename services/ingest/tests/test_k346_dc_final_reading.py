"""K-346: the D.C. Council's final reading is its passage (decision 0417).

The Open States D.C. scraper tags a "Final Reading" action only `reading-3`, and its "Final
Reading" votes carry no `passage` class. Production (read-only, 2026-12-01): Council Period 26
has 3,057 such actions and 1,245 such votes, every one passed, and no D.C. bill past
`in_committee`. The rows here are seeded in the shape the dump gives them; the Maryland rows
show that other legislatures' third readings are left alone. No test calls a live source.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import maintenance
from kestrel_ingest.identity import BillKey
from kestrel_ingest.openstates import dc_final_reading, source
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.normalize import action_hash
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

DC, MD = JURISDICTIONS["dc"], JURISDICTIONS["md"]
COUNCIL = "ocd-organization/dc-council"
MD_HOUSE = "ocd-organization/md-house"
ORGS = {
    COUNCIL: source.Org(COUNCIL, "Council of the District of Columbia", "legislature", None),
    MD_HOUSE: source.Org(MD_HOUSE, "House of Delegates", "lower", None),
}


# --- the reader, no database -------------------------------------------------------------------


def dc_bill(final: str = "Final Reading") -> BillSnapshot:
    os_id = "ocd-bill/dc-26-b26-0001"
    rows = [(os_id, 0, "A bill", ["bill"], [], None)]
    actions = {
        os_id: [
            (os_id, 0, "2025-01-07", "Introduced", ["introduction"], COUNCIL),
            (os_id, 1, "2025-01-07", "Referred to Committee", ["referral-committee"], COUNCIL),
            (os_id, 2, "2025-03-04", "First Reading", ["reading-1"], COUNCIL),
            (os_id, 3, "2025-03-18", final, ["reading-3"], COUNCIL),
        ]
    }
    key = BillKey(DC.id, "26", "dc-council", "B", 1)
    return source._bill(DC, source._Chambers(DC, ORGS), key, "B26-0001", rows, actions, {}, {}, {})


@pytest.mark.parametrize("text", ["Final Reading", "final reading, approved", " Final Reading"])
def test_a_dc_final_reading_action_is_passage(text: str) -> None:
    snap = dc_bill(text)
    final = snap.actions[-1]
    assert final.classification == ("reading-3", "passage")
    assert [a.classification for a in snap.actions[:-1]] == [
        ("introduction",),
        ("referral-committee",),
        ("reading-1",),
    ]
    # Rule 8: the classification is not part of the action's identity.
    assert action_hash(final.acted_on, final.chamber_id, final.description) == action_hash(
        date(2025, 3, 18), "dc-council", final.description
    )


def test_other_dc_readings_are_not_passage() -> None:
    for text in ("First Reading", "Second Reading", "Notice of Final Reading"):
        assert source.action_classes("dc", text, ["reading-3"]) == ("reading-3",)


def test_a_passage_class_is_not_added_twice() -> None:
    assert source.action_classes("dc", "Final Reading", ["reading-3", "passage"]) == (
        "reading-3",
        "passage",
    )


def test_a_maryland_third_reading_is_unchanged() -> None:
    os_id = "ocd-bill/md-2025-hb-1"
    rows = [(os_id, 0, "A bill", ["bill"], [], None)]
    actions = {
        os_id: [
            (os_id, 0, "2025-03-10", "Third Reading Passed (136-0)", ["reading-3"], MD_HOUSE),
            (os_id, 1, "2025-03-11", "Final Reading", ["reading-3"], MD_HOUSE),
        ]
    }
    key = BillKey(MD.id, "2025", "md-lower", "HB", 1)
    snap = source._bill(MD, source._Chambers(MD, ORGS), key, "HB 1", rows, actions, {}, {}, {})
    assert [a.classification for a in snap.actions] == [("reading-3",), ("reading-3",)]


def vote(j: Any, org: str, motion: str, cls: list[str]) -> VoteSnap:
    casts = [("v", "Mendelson", "yes", None), ("v", "Allen", "yes", None)]
    return source._vote(
        j,
        source._Chambers(j, ORGS),
        "ocd-vote/1",
        motion,
        cls,
        "2025-03-18",
        "pass",
        org,
        {"yes": 2},
        casts,
        {},
    )


def test_a_dc_final_reading_vote_is_passage() -> None:
    assert vote(DC, COUNCIL, "Final Reading", []).motion_kind == "passage"
    assert vote(DC, COUNCIL, "Final Reading", ["reading-3"]).motion_kind == "passage"
    # An amendment offered at the final reading stays an amendment vote.
    amendment = vote(DC, COUNCIL, "Final Reading amendment", ["amendment-passage"])
    assert amendment.motion_kind == "amendment"
    assert vote(DC, COUNCIL, "First Reading", []).motion_kind == "other"


def test_a_maryland_final_reading_vote_is_unchanged() -> None:
    assert vote(MD, MD_HOUSE, "Final Reading", []).motion_kind == "other"
    assert vote(MD, MD_HOUSE, "Third Reading Passed", []).motion_kind == "other"


# --- the maintenance command, on a seeded database ---------------------------------------------

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k346_test"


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
    rows = [tuple(r) for r in cur.fetchall()] if cur.description else []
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
        for j, identifier in ((DC, "26"), (MD, "2025")):
            ensure_jurisdiction(c, j, {})
            c.cursor().execute(
                "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                " bill_numbering) values (%s, %s, %s, 'regular', true) on conflict do nothing",
                (j.id, identifier, f"{identifier} session"),
            )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


def old_snapshot(j: Any, session: str, number: int, chamber: str, final: str) -> BillSnapshot:
    """A bill as the reader stored it before K-346: the final reading only `reading-3`, and its
    vote of kind `other`."""
    return BillSnapshot(
        source="openstates",
        source_key=f"ocd-bill/{j.abbr}-{number}",
        jurisdiction_id=j.id,
        session_identifier=session,
        bill_type="B" if j is DC else "HB",
        base_number=number,
        identifier=f"B26-{number:04d}" if j is DC else f"HB {number}",
        title="A bill",
        origin_chamber_id=chamber,
        actions=(
            ActionSnap(
                acted_on=date(2025, 1, 7),
                chamber_id=chamber,
                description="Introduced",
                classification=("introduction",),
            ),
            ActionSnap(
                acted_on=date(2025, 1, 7),
                chamber_id=chamber,
                description="Referred to Committee",
                classification=("referral-committee",),
            ),
            ActionSnap(
                acted_on=date(2025, 3, 18),
                chamber_id=chamber,
                description=final,
                classification=("reading-3",),
            ),
        ),
        votes=(
            VoteSnap(
                source_key=f"ocd-vote/{j.abbr}-{number}",
                chamber_id=chamber,
                voted_on=date(2025, 3, 18),
                motion=final,
                motion_kind="other",
                threshold="other",
                record_kind="unrecorded",
                result="pass",
                reported_counts={"yes": 13},
            ),
        ),
        unicameral=j.unicameral,
    )


def seed(conn: Any, store: LocalRawStore, snap: BillSnapshot) -> None:
    # A backfill run, as the dump load is: no events.
    run_id = start_run(conn, snap.source, snap.jurisdiction_id, "backfill")
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url=f"test://{snap.source}/{snap.source_key}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=snap.source_key.encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    tz = next(j.timezone for j in JURISDICTIONS.values() if j.id == snap.jurisdiction_id)
    commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=tz
    )


def state(conn: Any, j: Any, number: int) -> tuple[Any, ...]:
    ((row),) = query(
        conn,
        "select b.stage, b.changed_at, b.content_hash,"
        " (select array_agg(a.classification::text order by a.acted_on, a.ordinal)"
        "    from core.bill_actions a where a.bill_id = b.id),"
        " (select array_agg(a.action_hash order by a.acted_on, a.ordinal)"
        "    from core.bill_actions a where a.bill_id = b.id),"
        " (select array_agg(v.motion_kind) from core.votes v where v.bill_id = b.id)"
        " from core.bills b where b.jurisdiction_id = %s and b.base_number = %s",
        j.id,
        number,
    )
    return row


def counts(conn: Any) -> tuple[int, int]:
    ((events, runs),) = query(
        conn,
        "select (select count(*) from core.bill_events),"
        " (select count(*) from ingest.runs where adapter = 'openstates')",
    )
    return int(events), int(runs)


def deliveries() -> int:
    # The normalizer cannot read app (rule 2); the owner counts.
    owner = pg8000.dbapi.connect(host=HOST, database=SCRATCH, user="kestrel", password="kestrel")
    try:
        ((n,),) = query(
            owner,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        owner.close()
    return int(n)


def test_the_command_counts_stored_final_readings_as_passage(
    conn: Any, tmp_path_factory: pytest.TempPathFactory
) -> None:
    store = LocalRawStore(tmp_path_factory.mktemp("raw"))
    seed(conn, store, old_snapshot(DC, "26", 1, "dc-council", "Final Reading"))
    seed(conn, store, old_snapshot(MD, "2025", 1, "md-lower", "Final Reading"))
    before_dc, before_md = state(conn, DC, 1), state(conn, MD, 1)
    assert before_dc[0] == "in_committee"
    assert before_dc[5] == ["other"]
    events, runs = counts(conn)
    sent = deliveries()

    # A dry run reports what it would change and changes nothing.
    planned = dc_final_reading.run(conn, dry_run=True)
    assert planned["actions"] == 1 and planned["votes"] == 1 and planned["bills"] == 1
    assert planned["stage_moved"] == 1 and planned["in_committee>passed_both"] == 1
    assert state(conn, DC, 1) == before_dc
    assert counts(conn) == (events, runs)

    done = dc_final_reading.run(conn)
    assert done == planned
    after = state(conn, DC, 1)
    assert after[0] == "passed_both"
    assert after[3][-1] == "{reading-3,passage}"
    assert after[5] == ["passage"]
    # No event, no delivery; identity, content hash, and changed_at untouched (rules 4, 5, 8).
    assert after[1] == before_dc[1] and after[2] == before_dc[2] and after[4] == before_dc[4]
    assert counts(conn) == (events, runs + 1)
    assert deliveries() == sent
    ((kind, jurisdiction, status),) = query(
        conn,
        "select kind, jurisdiction_id, status from ingest.runs"
        " where adapter = 'openstates' order by id desc limit 1",
    )
    assert (kind, jurisdiction, status) == ("backfill", DC.id, "succeeded")
    # Maryland is left as stored.
    assert state(conn, MD, 1) == before_md

    # A second run changes nothing and logs no run.
    again = dc_final_reading.run(conn)
    assert again == {"actions": 0, "bills": 0, "votes": 0, "stage_moved": 0}
    assert state(conn, DC, 1) == after
    assert counts(conn) == (events, runs + 1)


def test_the_maintenance_entry_point_takes_the_subcommand(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("KESTREL_NORMALIZER_DATABASE_URL", raising=False)
    assert maintenance.main(["dc-final-reading", "--dry-run"]) == 2
    assert "KESTREL_NORMALIZER_DATABASE_URL" in capsys.readouterr().err
    assert maintenance.main(["dc-final-reading", "--everything"]) == 2
    assert maintenance.main(["something-else"]) == 2
