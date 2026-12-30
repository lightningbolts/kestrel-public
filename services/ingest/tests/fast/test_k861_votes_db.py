"""The normalizer and the read-only audit must agree even without the os tables."""

from typing import Any

from kestrel_ingest.adapters.ca_leginfo.mirror import save_codes
from kestrel_ingest.adapters.hi_capitol.parse import parse_measure
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.coverage.vote_audit import AUDIT
from kestrel_ingest.pipeline.commit import write_votes
from kestrel_ingest.pipeline.committee_links import relink_jurisdiction
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.snapshot import VoteSnap
from test_k227_committee_links import (
    D1,
    assert_unresolved,
    committee,
    jur,
    query,
    quiet_state,
    session,
    vote_link,
)
from test_k343_votes_backfill import deliveries
from test_k861_vote_sources import MOTIONS

from fast.hi_fixtures import measure_page
from fast.test_k109_ca_parse import SB16, full, snap
from fast.test_k142_sd_parse import snapshot


def test_committee_votes_and_quiet_repair(conn: Any, scratch_db: str) -> None:
    sent = deliveries(scratch_db)
    for state, motion in MOTIONS.items():
        ensure_state(conn, state)
        sid = session(conn, jur(state), "2026", "2026-01-01", None)
        run = start_run(conn, "openstates", jur(state), "backfill")
        chamber = f"{state}-upper"
        name = {
            "hi": "Ways and Means",
            "tn": "Education",
            "pa": "Aging and Older Adult Services",
            "ok": "Public Health",
        }.get(state)
        expected = committee(conn, state, chamber, name) if name else None
        vote = VoteSnap(
            source_key=state,
            chamber_id=chamber,
            voted_on=D1,
            motion=motion,
            motion_kind="other",
            threshold="other",
        )
        write_votes(conn.cursor(), [vote], None, sid, {}, None, run)
        conn.commit()
        if expected:
            assert vote_link(conn, state) == expected
        else:
            assert_unresolved(conn, state, chamber)
        # Recreate the old writer's output, with only the original source fields.
        query(conn, "update core.votes set committee_id = null where source_key = %s", state)
        before = quiet_state(conn)
        assert (jur(state), "openstates", 1, 0, 0) in query(conn, AUDIT)
        assert relink_jurisdiction(conn, jur(state), commit=True) == {"vote_committees_linked": 1}
        assert (jur(state), "openstates", 0, 0, int(not expected)) in query(conn, AUDIT)
        assert relink_jurisdiction(conn, jur(state), commit=True) == {}
        assert quiet_state(conn) == before
        assert deliveries(scratch_db) == sent
        if expected:
            assert vote_link(conn, state) == expected
        else:
            assert_unresolved(conn, state, chamber)


def test_floor_exceptions_and_the_two_sd_do_pass_votes(conn: Any) -> None:
    ensure_state(conn, "sd")
    sid = session(conn, jur("sd"), "2026", "2026-01-01", None)
    run = start_run(conn, "sd-legislature", jur("sd"), "backfill")
    body = committee(conn, "sd", "sd-lower", "Agriculture and Natural Resources")
    member, floor = snapshot("HB 1001").votes[:2]
    motions = [
        "Adopt Conference Committee Report",
        "Committee of the Whole, Amd",
        "Committee of the Whole amendment",
        "Motion to withdraw from committee",
        "Motion to re-refer to Judiciary Committee",
        "Discharge the Committee on Education",
    ]
    votes = [member, floor] + [
        floor.model_copy(update={"motion": m, "source_key": m, "motion_kind": "committee"})
        for m in motions
    ]
    write_votes(conn.cursor(), votes, None, sid, {}, None, run)
    conn.commit()
    assert vote_link(conn, member.source_key) == body
    assert all(vote_link(conn, v.source_key) is None for v in votes[1:])
    assert (jur("sd"), "sd-legislature", 0, 0, 0) in query(conn, AUDIT)
    assert relink_jurisdiction(conn, jur("sd"), commit=True) == {}


def test_recorded_codes_relink_without_a_scrape_or_cast_rewrite(conn: Any) -> None:
    hi = parse_measure(measure_page("HB328"), "HB", 328, 2026)
    agr = next(v for v in hi.votes if ":AGR:" in v.source_key)
    ca = snap(SB16)
    appr = next(v for v in ca.votes if ":CS61|" in v.source_key)
    for state, writer, vote, name in [
        ("hi", "hi-capitol", agr, "Agriculture"),
        ("ca", "ca-leginfo", appr, "Appropriations"),
    ]:
        ensure_state(conn, state)
        sid = session(conn, jur(state), "2025-2026", "2025-01-01", None)
        run = start_run(conn, writer, jur(state), "backfill")
        write_votes(conn.cursor(), [vote], None, sid, {}, None, run)
        conn.commit()
        assert_unresolved(conn, vote.source_key, vote.chamber_id)
        before = quiet_state(conn)
        casts = query(conn, "select id, position from core.vote_casts order by id")
        if state == "ca":
            save_codes(conn, full()[1])
        body = committee(conn, state, vote.chamber_id, name)
        assert relink_jurisdiction(conn, jur(state), commit=True) == {"vote_committees_linked": 1}
        assert vote_link(conn, vote.source_key) == body
        assert relink_jurisdiction(conn, jur(state), commit=True) == {}
        assert query(conn, "select id, position from core.vote_casts order by id") == casts
        assert quiet_state(conn) == before


def test_standalone_source_keys_and_unavailable_organizations(conn: Any) -> None:
    ensure_state(conn, "ok")
    sid = session(conn, jur("ok"), "2026", "2026-01-01", None)
    run = start_run(conn, "openstates", jur("ok"), "backfill")
    body = committee(conn, "ok", "ok-lower", "Public Health")
    query(conn, "update core.committees set source_key = 'ok-health' where id = %s", body)
    votes = [
        VoteSnap(
            source_key=key,
            committee_source_key="ok-health",
            chamber_id=chamber,
            voted_on=D1,
            motion="Adopt Amendment",
            motion_kind="amendment",
            threshold="other",
        )
        for key, chamber in [("known", "ok-lower"), ("wrong-chamber", "ok-upper")]
    ]
    write_votes(conn.cursor(), votes, None, sid, {}, None, run)
    conn.commit()
    assert vote_link(conn, "known") == body
    assert_unresolved(conn, "wrong-chamber", "ok-upper")


def test_full_chamber_wording_stays_on_the_floor(conn: Any, scratch_db: str) -> None:
    """Montana's floor "Do Pass" (motion kind other), Maine's accepted reports and "Shall the"
    questions had the whole chamber voting on 2026-12-14. None is a committee vote (0771)."""
    sent = deliveries(scratch_db)
    seated: dict[str, tuple[str, str]] = {}
    for state, writer, key, motion, kind in [
        ("mt", "openstates", "mt-floor", "Do Pass", "other"),
        ("me", "me-legislature", "rollcall/1", "OTP-AM", "committee"),
        ("me", "openstates", "me-acc", "ACC MAJ OTP AS AMENDED REP", "committee"),
        (
            "vt",
            "openstates",
            "vt-shall",
            "Shall the bill be amended as the Committee recommends?",
            "other",
        ),
    ]:
        if state not in seated:
            ensure_state(conn, state)
            seated[state] = (
                session(conn, jur(state), "2026", "2026-01-01", None),
                committee(conn, state, f"{state}-lower", "Appropriations"),
            )
        sid, body = seated[state]
        run = start_run(conn, writer, jur(state), "backfill")
        vote = VoteSnap(
            source_key=key,
            chamber_id=f"{state}-lower",
            voted_on=D1,
            motion=motion,
            motion_kind=kind,
            threshold="majority_voting",
        )
        write_votes(conn.cursor(), [vote], None, sid, {}, None, run)
        conn.commit()
        assert vote_link(conn, key) is None
        # The old writer linked Maine's to the bill's referral (0308); the relink clears it.
        query(conn, "update core.votes set committee_id = %s where source_key = %s", body, key)
        if state == "me":
            assert (jur("me"), writer, 0, 1, 0) in query(conn, AUDIT)
            relinked = relink_jurisdiction(conn, jur(state), commit=True)
            assert relinked.get("floor_votes_unlinked") == 1
            assert vote_link(conn, key) is None
        query(conn, "update core.votes set committee_id = null where source_key = %s", key)
        assert relink_jurisdiction(conn, jur(state), commit=True) == {}
        assert vote_link(conn, key) is None
    assert deliveries(scratch_db) == sent
