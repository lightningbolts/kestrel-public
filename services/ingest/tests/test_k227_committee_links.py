"""K-227: actions, committee votes, and hearings linked to their committees (decision 0308).

- The reader (`pipeline.committee_refs`): the committee a line's text names, and the one stored
  committee that name fits, for the forms each legislature prints.
- Every writer links as it writes: the Open States commit by text, a report by the bill's last
  referral, the fast adapter by its ref, a committee vote by its bill's last referral, and a
  hearing by its committee's name (quietly again on an unchanged fetch).
- The committees import relinks a state's stored rows after it writes the committees.
- The one-off catch-up (`pipeline.committee_links`): dry run, no events, idempotent.

Snapshots are built in the test, as in test_k225_legislators.py; the committees import reads
the recorded Alaska committee files (tests/fixtures/k171). No test calls a live source.
"""

from __future__ import annotations

import io
import os
import tarfile
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.people import committees as states
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import CommitResult, commit_snapshot
from kestrel_ingest.pipeline.committee_links import main, relink_jurisdiction
from kestrel_ingest.pipeline.committee_refs import (
    CommitteeRow,
    action_committees,
    actor_ref,
    referral_ref,
    resolve,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, HearingSnap, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k227_test"
K171 = Path(__file__).parent / "fixtures" / "k171" / "openstates"
TODAY = date(2026, 11, 27)


def jur(abbr: str) -> str:
    return f"ocd-jurisdiction/country:us/state:{abbr}/government"


# --- the reader, no database -----------------------------------------------------------------

ROWS = [
    CommitteeRow(i, chamber, name, None, True, True)
    for i, chamber, name in [
        ("ca-rls", "ca-lower", "Rules"),
        ("ca-appr", "ca-lower", "Appropriations"),
        ("ca-bp", "ca-lower", "Business and Professions"),
        ("ca-rev", "ca-lower", "Revenue and Taxation"),
        ("ca-ps", "ca-lower", "Public Safety"),
        ("ca-wpw", "ca-lower", "Water, Parks, and Wildlife"),
        ("ny-codes", "ny-lower", "Codes"),
        ("ma-hwm", "ma-lower", "House Committee on Ways and Means"),
        ("ma-jud", None, "Joint Committee on the Judiciary"),
        ("fl-hhs", "fl-upper", "Health and Human Services"),
        ("nc-rules", "nc-upper", "Rules and Operations of the Senate"),
        ("va-fin", "va-upper", "Finance and Appropriations"),
        ("mn-jud", "mn-upper", "Judiciary"),
        ("mn-jps", "mn-upper", "Judiciary and Public Safety"),
        ("ok-rules", "ok-lower", "Rules"),
        ("tn-he", "tn-lower", "Higher Education Subcommittee"),
        ("pr-cal", "pr-lower", "Calendarios"),
    ]
]


@pytest.mark.parametrize(
    ("text", "chamber", "committee"),
    [
        ("Referred to Com. on B. & P.", "ca-lower", "ca-bp"),
        ("Re-referred to Com. on APPR.", "ca-lower", "ca-appr"),
        ("Referred to Com. on RLS.", "ca-lower", "ca-rls"),
        ("Re-referred to Com. on W., P., & W.", "ca-lower", "ca-wpw"),
        ("Referred to Coms. on REV. & TAX. and PUB. S.", "ca-lower", "ca-rev"),  # the first
        (
            "From committee: Do pass and re-refer to Com. on APPR. (Ayes 10. Noes 3.) (April 2).",
            "ca-lower",
            "ca-appr",
        ),
        ("REFERRED TO CODES", "ny-lower", "ny-codes"),
        (
            "Bill reported favorably by committee and referred to the committee on House Ways"
            " and Means",
            "ma-lower",
            "ma-hwm",
        ),
        ("Referred to the committee on the Judiciary", "ma-lower", "ma-jud"),  # joint
        ("Referred to Health & Human Services Committee", "fl-upper", "fl-hhs"),
        ("Ref To Com On Rules and Operations of the Senate", "nc-upper", "nc-rules"),
        ("Referred to Judiciary and Public Safety", "mn-upper", "mn-jps"),
        ("Second Reading referred to Rules", "ok-lower", "ok-rules"),
        ("Assigned to s/c Higher Education Subcommittee", "tn-lower", "tn-he"),
        ("Remitido a Comisión de Calendarios de la Cámara", "pr-lower", "pr-cal"),
        ("Referred to Rules", "ny-lower", None),  # no Rules in that chamber
        ("Read first time", "ca-lower", None),
    ],
)
def test_a_referral_links_the_committee_it_names(
    text: str, chamber: str, committee: str | None
) -> None:
    assert resolve(referral_ref(text), ROWS, chamber) == committee


@pytest.mark.parametrize(
    ("text", "chamber", "committee"),
    [
        ("Reported from Finance and Appropriations (21-Y 0-N)", "va-upper", "va-fin"),
        ("Appropriations: Favorable", "ca-lower", "ca-appr"),
        ("From committee: Do pass. (Ayes 8. Noes 0.)", "ca-lower", None),
        ("Reported favorably by committee", "ma-lower", None),
    ],
)
def test_a_report_links_the_committee_it_names(
    text: str, chamber: str, committee: str | None
) -> None:
    assert resolve(actor_ref(text), ROWS, chamber) == committee


def test_a_report_that_names_none_takes_the_last_referral_in_its_chamber() -> None:
    got = action_committees(
        [
            ("ca-lower", "Referred to Com. on B. & P.", ("referral-committee",), None),
            (
                "ca-lower",
                "From committee: Do pass and re-refer to Com. on APPR. (Ayes 10. Noes 3.)",
                ("committee-passage", "referral-committee"),
                None,
            ),
            (
                "ca-lower",
                "From committee: Do pass. (Ayes 12. Noes 0.)",
                ("committee-passage",),
                None,
            ),
            ("ca-upper", "From committee: Do pass.", ("committee-passage",), None),  # no referral
            ("ca-lower", "Read third time. Passed.", ("passage",), None),
        ],
        ROWS,
    )
    # Reported by B. & P., sent on to APPR., then reported by APPR.
    assert got == ["ca-bp", "ca-bp", "ca-appr", None, None]


def test_a_committee_that_sat_wins_and_a_tie_links_nobody() -> None:
    sat = CommitteeRow("sat", "hi-upper", "Judiciary", None, True, True)
    old = CommitteeRow("old", "hi-upper", "Judiciary", None, False, False)
    assert resolve("Judiciary", [sat, old], "hi-upper") == "sat"
    # Rosters cover only the current session: an earlier bill falls back to the one on file.
    assert resolve("Judiciary", [old], "hi-upper") == "old"
    twin = CommitteeRow("twin", "hi-upper", "Judiciary", None, True, True)
    assert resolve("Judiciary", [sat, twin], "hi-upper") is None


# --- the writers -----------------------------------------------------------------------------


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


def session(conn: Any, jurisdiction: str, identifier: str, start: str, end: str | None) -> str:
    ((sid,),) = query(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s) returning id::text",
        jurisdiction,
        identifier,
        f"{identifier} Regular Session",
        start,
        end,
    )
    return str(sid)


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
        for abbr in ("ca", "wa", "md", "ny", "ak"):
            ensure_state(c, abbr)
        c.commit()
        session(c, jur("ca"), "20252026", "2024-12-02", None)
        session(c, jur("wa"), "2025-2026", "2025-01-13", None)
        session(c, jur("md"), "2025", "2025-01-08", None)
        session(c, jur("ny"), "2025-2026", "2025-01-08", None)
        session(c, jur("ak"), "34", "2025-01-21", "2026-05-20")
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


_bodies = iter(range(1_000_000))


def commit(conn: Any, store: LocalRawStore, snap: BillSnapshot, tz: str) -> CommitResult:
    run_id = start_run(conn, snap.source, snap.jurisdiction_id, "live")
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
        conn, snap, run_id=run_id, run_kind="live", raw_object_id=raw_id, timezone=tz
    )
    conn.commit()
    return result


def committee(
    conn: Any, abbr: str, chamber: str | None, name: str, short_name: str | None = None
) -> str:
    ((cid,),) = query(
        conn,
        "insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind)"
        " values (%s, %s, %s, %s, 'policy') returning id::text",
        jur(abbr),
        chamber,
        name,
        short_name,
    )
    return str(cid)


def act(on: date, chamber: str, text: str, *classes: str, ref: str | None = None) -> ActionSnap:
    return ActionSnap(
        acted_on=on,
        chamber_id=chamber,
        description=text,
        classification=classes,  # type: ignore[arg-type]
        committee_ref=ref,
    )


def bill(
    source: str,
    abbr: str,
    session_identifier: str,
    chamber: str,
    number: int,
    actions: tuple[ActionSnap, ...],
    votes: tuple[VoteSnap, ...] = (),
    hearings: tuple[HearingSnap, ...] = (),
) -> BillSnapshot:
    return BillSnapshot(
        source=source,
        source_key=f"{source}/{abbr}/{session_identifier}/HB {number}",
        jurisdiction_id=jur(abbr),
        session_identifier=session_identifier,
        bill_type="HB",
        base_number=number,
        identifier=f"HB {number}",
        origin_chamber_id=chamber,
        title="Courts; revise",
        introduced_on=actions[0].acted_on,
        actions=actions,
        votes=votes,
        hearings=hearings,
    )


def committee_vote(key: str, chamber: str, on: date) -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id=chamber,
        voted_on=on,
        motion="Do pass",
        motion_kind="committee",
        threshold="majority_voting",
        result="pass",
        reported_counts={"yes": 0},
    )


def action_links(conn: Any, bill_id: str) -> list[tuple[str, str | None]]:
    rows = query(
        conn,
        "select description, committee_id::text from core.bill_actions where bill_id = %s"
        " order by acted_on, ordinal",
        bill_id,
    )
    return [(r[0], r[1]) for r in rows]


def assert_unresolved(conn: Any, key: str, chamber: str) -> None:
    assert query(
        conn,
        "select c.chamber_id, c.name, c.active from core.votes v"
        " join core.committees c on c.id = v.committee_id where v.source_key = %s",
        key,
    ) == [(chamber, "Unresolved committee", False)]


def vote_link(conn: Any, key: str) -> str | None:
    ((cid,),) = query(conn, "select committee_id::text from core.votes where source_key = %s", key)
    return None if cid is None else str(cid)


def quiet_state(conn: Any) -> tuple[Any, ...]:
    """Events, deliveries, and every bill's changed_at: what a quiet link leaves alone."""
    ((events,),) = query(conn, "select count(*) from core.bill_events")
    bills = query(conn, "select id::text, changed_at, content_hash from core.bills order by 1")
    return events, bills


D1, D2, D3 = date(2025, 1, 14), date(2025, 2, 11), date(2025, 3, 4)


def test_the_open_states_commit_links_actions_by_their_text(
    conn: Any, store: LocalRawStore
) -> None:
    bp = committee(conn, "ca", "ca-lower", "Business and Professions")
    appr = committee(conn, "ca", "ca-lower", "Appropriations")
    snap = bill(
        "openstates",
        "ca",
        "20252026",
        "ca-lower",
        101,
        (
            act(D1, "ca-lower", "Read first time. To print.", "introduction"),
            act(D1, "ca-lower", "Referred to Com. on B. & P.", "referral-committee"),
            act(
                D2,
                "ca-lower",
                "From committee: Do pass and re-refer to Com. on APPR. (Ayes 15. Noes 0.)",
                "committee-passage",
                "referral-committee",
            ),
            act(D3, "ca-lower", "From committee: Do pass. (Ayes 11. Noes 4.)", "committee-passage"),
        ),
    )
    result = commit(conn, store, snap, "America/Los_Angeles")
    assert action_links(conn, result.bill_id) == [
        ("Read first time. To print.", None),
        ("Referred to Com. on B. & P.", bp),
        ("From committee: Do pass and re-refer to Com. on APPR. (Ayes 15. Noes 0.)", bp),
        ("From committee: Do pass. (Ayes 11. Noes 4.)", appr),  # the last referral's
    ]


def test_a_committee_vote_takes_its_bills_last_referral(conn: Any, store: LocalRawStore) -> None:
    rls = committee(conn, "ca", "ca-lower", "Rules")
    ps = committee(conn, "ca", "ca-lower", "Public Safety")
    snap = bill(
        "openstates",
        "ca",
        "20252026",
        "ca-lower",
        102,
        (
            act(D1, "ca-lower", "Referred to Com. on RLS.", "referral-committee"),
            act(D2, "ca-lower", "Re-referred to Com. on PUB. S.", "referral-committee"),
        ),
        votes=(
            committee_vote("ca/k227/rls", "ca-lower", D2),  # same day: still Rules
            committee_vote("ca/k227/ps", "ca-lower", D3),
            committee_vote("ca/k227/upper", "ca-upper", D3),  # no referral there
        ),
    )
    commit(conn, store, snap, "America/Los_Angeles")
    assert vote_link(conn, "ca/k227/rls") == rls
    assert vote_link(conn, "ca/k227/ps") == ps
    assert_unresolved(conn, "ca/k227/upper", "ca-upper")


def test_the_fast_adapter_links_by_its_ref(conn: Any, store: LocalRawStore) -> None:
    sgov = committee(conn, "wa", "wa-lower", "State Government & Tribal Relations", "SGOV")
    snap = bill(
        "wa-wslws",
        "wa",
        "2025-2026",
        "wa-lower",
        1710,
        (
            act(
                D1,
                "wa-lower",
                "First reading, referred to State Government & Tribal Relations.",
                "referral-committee",
                ref="State Government & Tribal Relations",
            ),
            act(D2, "wa-lower", "SGOV - Majority; do pass.", "committee-passage", ref="SGOV"),
        ),
    )
    result = commit(conn, store, snap, "America/Los_Angeles")
    assert [c for _, c in action_links(conn, result.bill_id)] == [sgov, sgov]


def test_a_hearing_links_by_name_and_relinks_quietly(conn: Any, store: LocalRawStore) -> None:
    hearing = HearingSnap(
        source_key="md/k227/hearing",
        chamber_id="md-lower",
        committee_name="Judiciary",
        starts_at=datetime(2025, 2, 11, 18, 0, tzinfo=UTC),
    )
    snap = bill(
        "openstates",
        "md",
        "2025",
        "md-lower",
        5,
        (act(D1, "md-lower", "First Reading Judiciary", "referral-committee"),),
        hearings=(hearing,),
    )
    commit(conn, store, snap, "America/New_York")
    assert query(
        conn, "select committee_id from core.hearings where source_key = %s", hearing.source_key
    ) == [(None,)]
    jud = committee(conn, "md", "md-lower", "Judiciary")
    before = quiet_state(conn)
    assert not commit(conn, store, snap, "America/New_York").changed
    assert quiet_state(conn) == before
    assert query(
        conn,
        "select committee_id::text from core.hearings where source_key = %s",
        hearing.source_key,
    ) == [(jud,)]
    # A new hearing by name links as it is written.
    other = hearing.model_copy(update={"source_key": "md/k227/hearing-2"})
    commit(conn, store, snap.model_copy(update={"hearings": (hearing, other)}), "America/New_York")
    assert query(
        conn,
        "select committee_id::text from core.hearings where source_key = %s",
        other.source_key,
    ) == [(jud,)]


def test_the_catch_up_links_stored_rows_with_no_events(conn: Any, store: LocalRawStore) -> None:
    snap = bill(
        "openstates",
        "ny",
        "2025-2026",
        "ny-lower",
        3001,
        (
            act(D1, "ny-lower", "REFERRED TO CODES", "referral-committee"),
            act(D2, "ny-lower", "REPORTED TO CALENDAR", "committee-passage"),
        ),
        votes=(committee_vote("ny/k227/codes", "ny-lower", D2),),
    )
    result = commit(conn, store, snap, "America/New_York")
    assert [c for _, c in action_links(conn, result.bill_id)] == [None, None]
    assert_unresolved(conn, "ny/k227/codes", "ny-lower")
    codes = committee(conn, "ny", "ny-lower", "Codes")
    before = quiet_state(conn)

    dry = relink_jurisdiction(conn, jur("ny"), dry_run=True)
    assert dry == {"action_committees_linked": 2}  # the vote waits on the referral's link
    assert [c for _, c in action_links(conn, result.bill_id)] == [None, None]

    assert relink_jurisdiction(conn, jur("ny"), commit=True) == {
        "action_committees_linked": 2,
        "vote_committees_linked": 1,
    }
    assert [c for _, c in action_links(conn, result.bill_id)] == [codes, codes]
    assert vote_link(conn, "ny/k227/codes") == codes
    assert quiet_state(conn) == before
    assert relink_jurisdiction(conn, jur("ny"), commit=True) == {}


def test_the_catch_up_cli_needs_a_known_state_and_a_database() -> None:
    assert main(["--dry-run", "zz"]) == 2
    saved = os.environ.pop("KESTREL_NORMALIZER_DATABASE_URL", None)
    try:
        assert main(["ny"]) == 2
    finally:
        if saved is not None:
            os.environ["KESTREL_NORMALIZER_DATABASE_URL"] = saved


def archive() -> bytes:
    """The recorded Alaska committee files, packed as the repository archive lays them out."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in sorted((K171 / "data").rglob("*.yml")):
            body = p.read_bytes()
            info = tarfile.TarInfo(f"people-main/{p.relative_to(K171).as_posix()}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def test_the_committees_import_relinks_the_state(
    conn: Any, store: LocalRawStore, tmp_path: Path
) -> None:
    snap = bill(
        "openstates",
        "ak",
        "34",
        "ak-lower",
        77,
        (
            act(D1, "ak-lower", "REFERRED TO FINANCE", "referral-committee"),
            act(D2, "ak-lower", "FIN RPT 6DP", "committee-passage"),
        ),
    )
    result = commit(conn, store, snap, "America/Anchorage")
    assert [c for _, c in action_links(conn, result.bill_id)] == [None, None]
    before = quiet_state(conn)
    run = Run(conn, "openstates-people-committees", "backfill", commit_every=None)
    raw = record_raw(conn, DirStore(tmp_path), run.id, run.adapter, states.ARCHIVE, archive())
    states.importer(today=TODAY, states={"ak"})(conn, run, [raw])
    run.finish()
    assert run.errors == []
    assert run.counts["action_committees_linked"] == 2
    ((finance,),) = query(
        conn,
        "select id::text from core.committees where jurisdiction_id = %s"
        " and chamber_id = 'ak-lower' and name = 'Finance'",
        jur("ak"),
    )
    assert [c for _, c in action_links(conn, result.bill_id)] == [finance, finance]
    assert quiet_state(conn)[0] == before[0]  # no events
