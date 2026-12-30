"""The shared committer with two sources on one bill, and casts linked after people load
(pipeline/commit.py, decision 0008).

Washington's fast adapter and Open States publish the same dated actions. The second source to
commit must reuse the first source's row, not abort on the (bill_id, action_hash, occurrence)
key, and must not offer a second action.added event. Casts whose legislator loads after the
vote are linked on the next commit even though the snapshot did not change.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.commit import commit_snapshot, write_loose_votes
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import RunKind, start_run
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, CastSnap, VersionSnap, VoteSnap

BIENNIUM = "2025-2026"
TZ = "America/Los_Angeles"
FIRST_READING = ActionSnap(
    acted_on=date(2025, 1, 13),
    chamber_id="wa-lower",
    description="First reading, referred to State Government.",
    classification=("introduction", "referral-committee"),
)
HEARING = ActionSnap(
    acted_on=date(2025, 1, 20), chamber_id="wa-lower", description="Public hearing."
)
OCD_FEY = "ocd-person/3493a2f6-6dc4-502e-8a27-d1c2d84007be"


def _snap(source: str, *actions: ActionSnap, title: str = "Concerning records.") -> BillSnapshot:
    return BillSnapshot(
        source=source,
        source_key=f"{source}/{BIENNIUM}/HB 1000",
        jurisdiction_id=WA,
        session_identifier=BIENNIUM,
        bill_type="HB",
        base_number=1000,
        identifier="HB 1000",
        origin_chamber_id="wa-lower",
        title=title,
        introduced_on=date(2025, 1, 13),
        actions=actions,
    )


def _raw(conn: Any, source: str, kind: RunKind) -> tuple[int, int]:
    run_id = start_run(conn, source, WA, kind)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
        " values (%s, %s, %s, 1, %s, %s) returning id",
        (run_id, source, f"https://example.test/{source}", b"\x00" * 32, f"{source}/x"),
    )
    raw_id = int(cur.fetchone()[0])
    conn.commit()
    return run_id, raw_id


def _commit(conn: Any, snap: BillSnapshot, kind: RunKind = "live") -> Any:
    run_id, raw_id = _raw(conn, snap.source, kind)
    return commit_snapshot(
        conn, snap, run_id=run_id, run_kind=kind, raw_object_id=raw_id, timezone=TZ
    )


def _rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()]


def _actions(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select a.description, r.source, a.removed_at is not null from core.bill_actions a"
        " join ingest.raw_objects r on r.id = a.raw_object_id order by a.acted_on",
    )


def _added_events(conn: Any) -> int:
    (row,) = _rows(
        conn,
        "select count(*) from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " where k.type = 'action.added'",
    )
    return int(row[0])


@pytest.mark.parametrize("first,second", [("wa-wslws", "openstates"), ("openstates", "wa-wslws")])
def test_second_source_reuses_a_shared_action(conn: Any, first: str, second: str) -> None:
    ensure_wa(conn, BIENNIUM)
    _commit(conn, _snap(first, FIRST_READING))
    assert _added_events(conn) == 1
    (changed_at,) = _rows(conn, "select changed_at from core.bills")

    done = _commit(conn, _snap(second, FIRST_READING, title="Concerning public records."))
    assert done.changed
    assert [e.type for e in done.events] == []  # the shared action is not offered again
    # One row, owned by the primary (wa-wslws) whichever source wrote it first: the primary
    # takes over a secondary's row without an event (decision 0014, source precedence).
    assert _actions(conn) == [(FIRST_READING.description, "wa-wslws", False)]
    assert _added_events(conn) == 1
    (after,) = _rows(conn, "select changed_at from core.bills")
    assert after[0] > changed_at[0]  # the content hash changed (rule 4)

    # The same second snapshot again: unchanged hash, nothing written, changed_at holds.
    again = _commit(conn, _snap(second, FIRST_READING, title="Concerning public records."))
    assert not again.changed
    assert _rows(conn, "select changed_at from core.bills") == [after]


def test_shared_action_dropped_by_one_source(conn: Any) -> None:
    ensure_wa(conn, BIENNIUM)
    _commit(conn, _snap("wa-wslws", FIRST_READING, HEARING))
    _commit(conn, _snap("openstates", FIRST_READING, HEARING))
    assert _actions(conn) == [
        (FIRST_READING.description, "wa-wslws", False),
        (HEARING.description, "wa-wslws", False),
    ]

    # The non-owner drops the hearing: not its row, so nothing is removed.
    _commit(conn, _snap("openstates", FIRST_READING))
    assert _actions(conn)[1] == (HEARING.description, "wa-wslws", False)

    # The owner drops it: removed. Open States still publishes it, and takes it over on its
    # next changed commit.
    _commit(conn, _snap("wa-wslws", FIRST_READING))
    assert _actions(conn)[1] == (HEARING.description, "wa-wslws", True)
    _commit(conn, _snap("openstates", FIRST_READING, HEARING, title="Retitled."))
    assert _actions(conn)[1] == (HEARING.description, "openstates", False)
    assert _added_events(conn) == 2  # one per action, ever


def test_a_secondary_source_adds_no_versions(conn: Any) -> None:
    """Washington's versions come from its own feed; Open States' copies of them are skipped
    (decision 0057), so the bill page never lists one version twice."""
    ensure_wa(conn, BIENNIUM)
    _commit(conn, _snap("wa-wslws", FIRST_READING))
    os_version = VersionSnap(
        source_version_key="Original Bill|2025-01-13",
        version_label="Original Bill",
        version_date=date(2025, 1, 13),
        url="https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf",
        media_type="application/pdf",
    )
    snap = _snap("openstates", FIRST_READING).model_copy(update={"versions": (os_version,)})
    done = _commit(conn, snap)
    assert [e.type for e in done.events] == []
    assert _rows(conn, "select count(*) from core.bill_versions") == [(0,)]
    assert _rows(conn, "select count(*) from ingest.jobs where kind = 'fetch_text'") == [(0,)]


HTM = "https://lawfilesext.leg.wa.gov/biennium/2025-26/Htm/Bills/House%20Bills/1000.htm"
PDF = "https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf"


def _with_versions(*versions: VersionSnap, title: str = "Concerning records.") -> BillSnapshot:
    return _snap("openstates", FIRST_READING, title=title).model_copy(update={"versions": versions})


def _stored_versions(conn: Any) -> list[tuple[Any, ...]]:
    return _rows(
        conn,
        "select id, source_version_key, url, text_sha256 is not null, removed_at is null"
        " from core.bill_versions order by source_version_key",
    )


def _pending_text_jobs(conn: Any) -> list[str]:
    rows = _rows(
        conn,
        "select payload ->> 'version_id' from ingest.jobs"
        " where kind = 'fetch_text' and status = 'pending' order by id",
    )
    return [r[0] for r in rows]


@pytest.mark.parametrize("kind", ["live", "backfill"])
def test_a_new_document_for_a_version_is_fetched_again(conn: Any, kind: RunKind) -> None:
    """Decision 0057: the source swaps a version's link (a PDF for the HTML page) under the
    same key. The row keeps its id, its old text, diffs, and summaries are cleared, and outside
    a backfill the new URL is a version.added event with a new text job (spec section 5)."""
    ensure_wa(conn, BIENNIUM)
    intro = VersionSnap(
        source_version_key="Original Bill|2025-01-13",
        version_label="Original Bill",
        version_date=date(2025, 1, 13),
        url=HTM,
        media_type="text/html",
    )
    _commit(conn, _with_versions(intro))
    ((vid, _, _, _, _),) = _stored_versions(conn)
    cur = conn.cursor()
    cur.execute("update ingest.jobs set status = 'dead' where kind = 'fetch_text'")
    cur.execute(  # as if text had been read, with a summary
        "update core.bill_versions set text_sha256 = decode('aa', 'hex'),"
        " text_object_key = 'text/aa', page_count = 1 where id = %s",
        (vid,),
    )
    cur.execute(
        "insert into core.summaries (version_id, style, prompt_version, model, body)"
        " values (%s, 'plain', 'p1', 'm', 'Old.')",
        (vid,),
    )
    cur.execute(  # and its summary lengths (K-61)
        "insert into core.summary_lengths (version_id, prompt_version, model, one_sentence,"
        " input_chars, text_chars) values (%s, 'k61-v1', 'm', 'Old.', 1, 1)",
        (vid,),
    )
    conn.commit()

    pdf = intro.model_copy(update={"url": PDF, "media_type": "application/pdf"})
    done = _commit(conn, _with_versions(pdf), kind)
    assert done.changed
    assert _stored_versions(conn) == [(vid, "Original Bill|2025-01-13", PDF, False, True)]
    assert _rows(conn, "select count(*) from core.summaries") == [(0,)]
    assert _rows(conn, "select count(*) from core.summary_lengths") == [(0,)]
    if kind == "live":
        assert [(e.type, e.dedupe_key) for e in done.events] == [("version.added", PDF)]
        assert _pending_text_jobs(conn) == [str(vid)]
    else:
        # A backfill writes no event but still queues the new link's text (decision 0312).
        assert done.events == []
        assert _pending_text_jobs(conn) == [str(vid)]
    # The same link again changes nothing.
    assert not _commit(conn, _with_versions(pdf), kind).changed


def test_a_twin_that_comes_and_goes_keeps_the_first_versions_id(conn: Any) -> None:
    """Decision 0057: a second version with the same note and date. Whichever URL sorts first
    takes the bare key, so the first version may be re-keyed, but its row (and the comparison
    links that name it) keeps its id and its text, and is never fetched again. When the twin
    leaves, the first is re-keyed back and the twin is marked removed."""
    from kestrel_ingest.openstates.source import OsVersion, version_snaps

    later = "https://lawfilesext.leg.wa.gov/z/1000-S.pdf"
    earlier = "https://lawfilesext.leg.wa.gov/a/1000-S.pdf"
    first = OsVersion("Substitute", "2025-02-01", "", ((later, "application/pdf"),))
    ensure_wa(conn, BIENNIUM)
    _commit(conn, _with_versions(*version_snaps([first])))
    ((vid, key, _, _, _),) = _stored_versions(conn)
    assert key == "Substitute|2025-02-01"
    conn.cursor().execute(
        "update core.bill_versions set text_sha256 = decode('aa', 'hex') where id = %s", (vid,)
    )
    conn.cursor().execute("update ingest.jobs set status = 'done' where kind = 'fetch_text'")
    conn.commit()

    twin = OsVersion("Substitute", "2025-02-01", "", ((earlier, "application/pdf"),))
    done = _commit(conn, _with_versions(*version_snaps([first, twin]), title="Two."))
    assert [(e.type, e.dedupe_key) for e in done.events] == [("version.added", earlier)]
    rows = {r[2]: r for r in _stored_versions(conn)}
    assert rows[later][0] == vid and rows[later][3] and rows[later][4]  # same row, text kept
    assert rows[later][1] == f"Substitute|2025-02-01|{later}"
    assert rows[earlier][1] == "Substitute|2025-02-01"
    assert _pending_text_jobs(conn) == [str(rows[earlier][0])]  # only the new document

    done = _commit(conn, _with_versions(*version_snaps([first]), title="One."))
    assert done.events == []
    rows = {r[2]: r for r in _stored_versions(conn)}
    assert rows[later][:2] == (vid, "Substitute|2025-02-01") and rows[later][3:] == (True, True)
    assert rows[earlier][4] is False  # the twin is removed


def test_a_later_twin_does_not_re_key_the_first() -> None:
    from kestrel_ingest.openstates.source import OsVersion, version_snaps

    first = OsVersion("Substitute", "2025-02-01", "", (("https://x/a.pdf", "application/pdf"),))
    twin = OsVersion("Substitute", "2025-02-01", "", (("https://x/b.pdf", "application/pdf"),))
    (alone,) = version_snaps([first])
    both = {v.url: v.source_version_key for v in version_snaps([twin, first])}
    assert both["https://x/a.pdf"] == alone.source_version_key == "Substitute|2025-02-01"
    assert both["https://x/b.pdf"] == "Substitute|2025-02-01|https://x/b.pdf"


def _vote(source_key: str) -> VoteSnap:
    return VoteSnap(
        source_key=source_key,
        chamber_id="wa-lower",
        voted_on=date(2025, 2, 1),
        motion="Final Passage",
        motion_kind="passage",
        threshold="majority_elected",
        reported_counts={"yes": 2},
        casts=(
            CastSnap(name_raw="Fey", position="aye", ocd_person_id=OCD_FEY),
            CastSnap(name_raw="Nobody", position="aye", ocd_person_id="ocd-person/none"),
        ),
    )


def test_casts_link_to_people_loaded_after_the_vote(conn: Any) -> None:
    ensure_wa(conn, BIENNIUM)
    snap = _snap("openstates", FIRST_READING).model_copy(
        update={"votes": (_vote("ocd-vote/bill"),)}
    )
    run_id, raw_id = _raw(conn, "openstates", "backfill")
    commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=TZ
    )
    write_loose_votes(
        conn,
        [_vote("ocd-vote/loose")],
        jurisdiction_id=WA,
        session_identifier=BIENNIUM,
        run_id=run_id,
        raw_object_id=raw_id,
    )
    conn.commit()
    linked = (
        "select v.source_key, c.name_raw, c.person_id is not null from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id order by 1, 2"
    )
    assert all(not r[2] for r in _rows(conn, linked))
    (changed_at,) = _rows(conn, "select changed_at from core.bills")

    # The people loader runs, then the same dump is backfilled again.
    conn.cursor().execute(
        "insert into core.people (ocd_person_id, full_name, sort_name)"
        " values (%s, 'Davina Fey', 'Fey, Davina')",
        (OCD_FEY,),
    )
    conn.commit()
    done = commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=TZ
    )
    assert (done.changed, done.relinked) == (False, 1)
    assert (
        write_loose_votes(
            conn,
            [_vote("ocd-vote/loose")],
            jurisdiction_id=WA,
            session_identifier=BIENNIUM,
            run_id=run_id,
            raw_object_id=raw_id,
        )
        == 0
    )
    conn.commit()
    assert _rows(conn, linked) == [
        ("ocd-vote/bill", "Fey", True),
        ("ocd-vote/bill", "Nobody", False),
        ("ocd-vote/loose", "Fey", True),
        ("ocd-vote/loose", "Nobody", False),
    ]
    assert _rows(conn, "select changed_at from core.bills") == [changed_at]  # rule 4
