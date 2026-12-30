"""K-497: Arizona's Request to Speak sign-ins as testimony records (decision 0548).

The answers are the `RequestToSpeakBySessionIDBillNum` ones recorded 2026-12-04 for the eight
fixture bills of the 57th Legislature's second session (ID 130). Before they were committed,
every person's first and last name was replaced with a placeholder (`Witness`, `W0001`, ...) and
every comment with `(withheld)`: the repository carries no name from a testimony record (rule 11).
No test calls the service: `ReplaySoap` fails on any call it was not given (rule 14).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.az_legservice import endpoints, testimony
from kestrel_ingest.adapters.az_legservice.parse import AZ, LOWER, TZ, UPPER
from kestrel_ingest.adapters.az_legservice.testimony import (
    SOURCE,
    committee_chamber,
    hearing_key,
    organizations,
    parse_sign_ins,
)
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.committee_refs import CommitteeRow
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, start_run

from fast.kit import count, run_events
from fast.test_k488_az_db import BILLS, FIX, SESSION, SID, T0, ReplaySoap, deliveries, in_session
from fast.test_k496_az_documents import snapshot

RTS = "RequestToSpeakBySessionIDBillNum"


def answer(bill: str) -> bytes:
    return (FIX / f"{RTS}-130-{bill}.xml").read_bytes()


# --- the parser --------------------------------------------------------------------------------

# bill: (sign-ins, individuals, distinct organizations, committee hearings)
EXPECTED = {
    "HB2001": (0, 0, 0, 0),
    "HB2003": (298, 296, 3, 3),
    "HB4161": (3, 0, 3, 1),
    "HCR2001": (697, 673, 17, 4),
    "HR2001": (0, 0, 0, 0),
    "SB1001": (23, 19, 3, 3),
    "SB1216": (22, 4, 12, 2),
    "SCM1001": (61, 59, 1, 3),
}


@pytest.mark.parametrize("bill", BILLS)
def test_each_recorded_answer(bill: str) -> None:
    signs = parse_sign_ins(answer(bill))
    got = (
        len(signs),
        sum(1 for s in signs if not s.orgs),
        len({o for s in signs for o in s.orgs}),
        len({(s.committee, s.day) for s in signs}),
    )
    assert got == EXPECTED[bill]


def test_a_sign_in_s_position_and_mode() -> None:
    signs = parse_sign_ins(answer("SB1001"))
    assert {s.position for s in signs} <= {"pro", "con", "other"}
    # Testified 1 is speaking; asking to speak (BeHeard) is not.
    assert sum(1 for s in signs if s.mode == "testify") == 9
    hb4161 = parse_sign_ins(answer("HB4161"))
    assert {(s.committee, s.day) for s in hb4161} == {("Appropriations", date(2026, 6, 10))}


def test_an_answer_of_another_shape_is_refused() -> None:
    with pytest.raises(testimony.ShapeChanged):
        parse_sign_ins(b"<html><body>504 Gateway Time-out</body></html>")


def test_organizations() -> None:
    assert organizations("Self", ("Ann", "Example")) == ()
    assert organizations("self", None) == ()
    # A city or town written surname-first stays one organization.
    assert organizations("APACHE JUNCTION, CITY OF", None) == ("APACHE JUNCTION, CITY OF",)
    assert organizations("GILBERT, TOWN OF, AZ FREE ENTERPRISE CLUB", None) == (
        "GILBERT, TOWN OF",
        "AZ FREE ENTERPRISE CLUB",
    )
    assert organizations(
        "CHISPA ARIZONA, A PROGRAM OF LEAGUE OF CONSERVATION VOTERS, INC", None
    ) == ("CHISPA ARIZONA, A PROGRAM OF LEAGUE OF CONSERVATION VOTERS, INC",)
    # 'Self' beside an organization leaves the organization.
    assert organizations("Self, AZCOPS", None) == ("AZCOPS",)


def test_an_organization_that_is_the_witness_s_name_is_an_individual() -> None:
    assert organizations("Ann Example", ("Ann", "Example")) == ()


# --- the committee's chamber --------------------------------------------------------------------


def _committee(cid: str, chamber: str, name: str) -> CommitteeRow:
    return CommitteeRow(cid, chamber, name, None, True, True)


COMMITTEES = [
    _committee("h-rules", LOWER, "Rules"),
    _committee("s-rules", UPPER, "Rules"),
    _committee("h-fed", LOWER, "Federalism, Military Affairs & Elections"),
    _committee("s-ji", UPPER, "Judiciary and Elections"),
]


def test_a_name_one_chamber_has_gives_that_chamber() -> None:
    assert committee_chamber("Judiciary and Elections", COMMITTEES, set(), LOWER) == UPPER
    assert (
        committee_chamber("Federalism, Military Affairs & Elections", COMMITTEES, set(), UPPER)
        == LOWER
    )


def test_a_name_both_chambers_have_follows_the_bill_s_actions() -> None:
    assert committee_chamber("Rules", COMMITTEES, {"s-rules"}, LOWER) == UPPER
    assert committee_chamber("Rules", COMMITTEES, {"h-rules"}, UPPER) == LOWER
    # No action names either: the bill's own chamber.
    assert committee_chamber("Rules", COMMITTEES, set(), UPPER) == UPPER
    assert committee_chamber("Unknown", COMMITTEES, set(), LOWER) == LOWER


def test_the_hearing_key() -> None:
    key = hearing_key(SESSION, LOWER, "Transportation & Infrastructure", date(2026, 1, 28))
    assert key.startswith(f"{SOURCE}/{SESSION}/{LOWER}/") and key.endswith("/2026-01-28")
    assert " " not in key


# --- no name in the repository ------------------------------------------------------------------


def test_the_fixtures_hold_placeholders_only() -> None:
    for bill in BILLS:
        text = answer(bill).decode("utf-8")
        assert set(re.findall(r'First_Name="([^"]*)"', text)) <= {"Witness"}
        assert all(re.fullmatch(r"W\d{4}", n) for n in re.findall(r'Last_name="([^"]*)"', text))
        assert set(re.findall(r'Comment="([^"]*)"', text)) <= {"(withheld)"}


# --- against a scratch database -----------------------------------------------------------------


def soap(**changed: bytes) -> ReplaySoap:
    routes: dict[str, bytes | Exception] = {
        endpoints.call_url(RTS, {"SessionID": SID, "BillNum": b}): changed.get(b, answer(b))
        for b in BILLS
    }
    return ReplaySoap(routes)


def table_counts(conn: Any) -> dict[str, int]:
    return {
        t: count(conn, f"select count(*) from core.{t}")
        for t in ("hearings", "hearing_items", "testimony", "testimony_counts", "bill_events")
    }


def individuals(conn: Any) -> int:
    return count(conn, "select coalesce(sum(individual_count), 0) from core.testimony_counts")


def _seeded(conn: Any, store: LocalRawStore) -> None:
    """All eight bills, written from their recorded BillInfo, standing and floor answers as a
    backfill (no events), in the session dated so that T0 is in session."""
    in_session(conn)
    for bill in BILLS:
        snap = snapshot(bill)
        run_id = start_run(conn, snap.source, AZ, "backfill")
        cur = conn.cursor()
        cur.execute(
            "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
            " values (%s, %s, %s, 1, %s, %s) returning id",
            (run_id, snap.source, f"https://example.test/{bill}", b"\x00" * 32, f"seed/{bill}"),
        )
        raw_id = int(cur.fetchone()[0])
        conn.commit()
        commit_snapshot(
            conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=TZ
        )


def test_a_backfill_writes_every_hearing_quietly(
    conn: Any, scratch_db: str, store: LocalRawStore
) -> None:
    _seeded(conn, store)
    events_before = count(conn, "select count(*) from core.bill_events")
    replay = soap()
    result = testimony.run(conn, replay, store, now=T0, backfill=SESSION)
    assert result is not None and result.status == "succeeded", result.errors
    assert run_events(conn, result.run_id) == [] and deliveries(scratch_db) == 0
    assert count(conn, "select count(*) from core.bill_events") == events_before
    assert len(replay.calls) == len(BILLS) and result.counts["calls"] == len(BILLS)
    assert result.counts["no_chamber"] == 0
    got = table_counts(conn)
    assert got["hearing_items"] == sum(e[3] for e in EXPECTED.values())
    assert 0 < got["hearings"] <= got["hearing_items"]
    assert individuals(conn) == sum(e[1] for e in EXPECTED.values())
    # Every answer stored raw first (rule 3), one object a bill.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 8
    assert (
        count(
            conn,
            "select count(*) from core.hearings where source_key like %s and status = 'held'",
            f"{SOURCE}/{SESSION}/%",
        )
        == got["hearings"]
    )
    state = load_cursor(conn, SOURCE, AZ).value["sessions"][SESSION]
    assert state["done"] is True and set(state["prints"]) == set(BILLS)


def test_the_same_answers_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    _seeded(conn, store)
    testimony.run(conn, soap(), store, now=T0, backfill=SESSION)
    before = table_counts(conn)
    # A named backfill of a session already read calls nothing.
    replay = soap()
    testimony.run(conn, replay, store, now=T0, backfill=SESSION)
    assert replay.calls == []
    # The next in-session start reads every bill again and finds the same bytes.
    again = testimony.run(conn, soap(), store, now=T0 + timedelta(hours=1))
    assert again is not None and again.status == "succeeded", again.errors
    assert run_events(conn, again.run_id) == []
    assert again.counts["same_answer"] == len(BILLS)
    assert table_counts(conn) == before
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 8


def test_a_changed_answer_replaces_the_bill_s_records(conn: Any, store: LocalRawStore) -> None:
    """HB 2003's answer without its Rules sign-ins: that item goes, the rest stay."""
    _seeded(conn, store)
    testimony.run(conn, soap(), store, now=T0, backfill=SESSION)
    before = table_counts(conn)
    cut = re.sub(rb'<RTS [^>]*CommitteeName="Rules"[^>]*/>', b"", answer("HB2003"))
    assert cut != answer("HB2003")
    result = testimony.run(conn, soap(HB2003=cut), store, now=T0 + timedelta(hours=1))
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["items_removed"] == 1 and result.counts["same_answer"] == len(BILLS) - 1
    assert table_counts(conn)["hearing_items"] == before["hearing_items"] - 1
    assert table_counts(conn)["bill_events"] == before["bill_events"]
    assert run_events(conn, result.run_id) == []


def test_no_name_or_comment_reaches_a_table(conn: Any, store: LocalRawStore) -> None:
    _seeded(conn, store)
    testimony.run(conn, soap(), store, now=T0, backfill=SESSION)
    cur = conn.cursor()
    cur.execute(
        "select table_name, column_name from information_schema.columns where table_schema ="
        " 'core' and table_name in ('hearings', 'hearing_items', 'testimony',"
        " 'testimony_counts', 'orgs') and data_type in ('text', 'character varying', 'citext')"
    )
    columns = cur.fetchall()
    conn.commit()
    for table, column in columns:
        hits = count(
            conn,
            f"select count(*) from core.{table} where {column}::text ~ %s",
            r"\mWitness\M|\mW[0-9]{4}\M|\(withheld\)",
        )
        assert hits == 0, f"core.{table}.{column}"


def test_a_live_start_reads_recent_bills_then_the_longest_unread(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seeded(conn, store)
    testimony.run(conn, soap(), store, now=T0, backfill=SESSION)
    # The session is in progress at T0 and read in full: a live start, capped per run.
    monkeypatch.setattr(testimony, "PER_RUN", 3)
    replay = soap()
    result = testimony.run(conn, replay, store, now=T0 + timedelta(hours=1))
    assert result is not None and result.status == "succeeded", result.errors
    assert len(replay.calls) == 3
    assert result.counts["same_answer"] == 3
    assert run_events(conn, result.run_id) == []


def test_out_of_session_with_no_backfill_nothing_is_due(conn: Any, store: LocalRawStore) -> None:
    _seeded(conn, store)
    assert testimony.run(conn, soap(), store, now=T0 + timedelta(days=200)) is None


def test_without_credentials_the_source_is_skipped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(endpoints, "credentials", lambda: None)
    assert testimony.main([]) == 0
    assert "skipped: no credentials" in capsys.readouterr().out


def test_the_command_line_takes_only_a_backfill_session(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert testimony.main(["--wrong"]) == 2
    assert testimony.main(["--backfill"]) == 2
