"""New Jersey roll calls from njleg.state.nj.us (decision 0096), from recorded fixtures only
(AGENTS.md rule 14): parsing, vote sums, thresholds, name matching, backfill silence,
idempotency, live events, the history cutoff, retries, relinking, and Open States' copies.

The fixtures in tests/fixtures/nj_njleg were recorded once with
`python -m kestrel_ingest.adapters.nj_njleg.record`: the 2025 and 2026 floor vote zips of both
chambers, and the vote API's answer for five 2026 bills. The runner tests serve the zips cut
down to the bills they seed, keeping the files' own rows, names, and order.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.nj_njleg import live
from kestrel_ingest.adapters.nj_njleg.live import ADAPTER, NJ, Member, Roster, run_votes
from kestrel_ingest.adapters.nj_njleg.parse import (
    BillRef,
    floor_url,
    outcome,
    parse_bill,
    parse_floor_zip,
    parse_totals,
    session_years,
    totals_for,
    totals_url,
    vote_name,
    vote_snap,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "nj_njleg"
API_BILLS = ["A4071", "S2260", "A3318", "S420", "A4077"]  # 222nd Legislature, with API totals
OLD_BILLS = ["A3361", "A6319", "S4010"]  # 221st, read from the 2025 zips only
TODAY = date(2026, 11, 24)


def zip_bytes(name: str) -> bytes:
    return (FIXTURES / f"{name}.zip").read_bytes()


def totals_bytes(bill: str) -> bytes:
    return gzip.decompress((FIXTURES / f"totals-{bill}.json.gz").read_bytes())


def rolls(name: str, bills: list[str] | None = None) -> list[Any]:
    found = parse_floor_zip(zip_bytes(name), name[0])
    return [r for r in found if bills is None or r.bill.key in bills]


# --- parsing -----------------------------------------------------------------------------------


def test_sessions_bills_and_names() -> None:
    assert session_years("222") == (2026, 2027) and session_years("221") == (2024, 2025)
    with pytest.raises(ValueError):
        session_years("2026")
    assert parse_bill("A317   ") == BillRef("A", 317) and parse_bill("AJR12").key == "AJR12"
    with pytest.raises(ValueError):
        parse_bill("XB12")
    assert vote_name("Azzariti Jr., John V.") == ("azzariti", "john")
    assert vote_name("Muñoz, Nancy F.") == ("munoz", "nancy")
    assert vote_name("Pintor Marin, Eliana") == ("pintormarin", "eliana")


@pytest.mark.parametrize(("name", "seats"), [("A2026", 80), ("S2026", 40), ("A2025", 80)])
def test_every_roll_call_lists_each_member_once(name: str, seats: int) -> None:
    found = rolls(name)
    assert len(found) > 200
    for roll in found:
        assert len(roll.casts) == seats
        snap = vote_snap(roll, "222", {}, None)  # raises on a name listed twice
        assert {c.position for c in snap.casts} <= {"aye", "nay", "present", "not_voting"}
    keys = [r.source_key("222") for r in found]
    assert len(set(keys)) == len(keys)


def test_two_roll_calls_on_one_motion_split_in_file_order() -> None:
    # A4071 was tabled twice on March 23, 2026: the API gives Sequence_Numbers 22 and 23.
    tabled = [r for r in rolls("A2026", ["A4071"]) if r.action == "MOTION TAB MOTION"]
    assert [r.ordinal for r in tabled] == [1, 2]
    totals = parse_totals(totals_bytes("A4071"))
    snaps = [vote_snap(r, "222", {}, totals_for(r, totals)) for r in tabled]
    assert [s.day_seq for s in snaps] == [22, 23]
    assert [s.reported_counts for s in snaps] == [
        {"aye": 45, "nay": 18, "not_voting": 17, "present": 0},
        {"aye": 44, "nay": 20, "not_voting": 15, "present": 1},
    ]
    assert all(counts_match(s) is True for s in snaps)
    assert snaps[1].source_key == "nj-njleg:222:A:2026-03-23:A4071:motion-tab-motion:2"


def test_casts_add_up_to_the_printed_totals() -> None:
    checked = 0
    for bill in API_BILLS:
        totals = parse_totals(totals_bytes(bill))
        for roll in rolls("A2026", [bill]) + rolls("S2026", [bill]):
            snap = vote_snap(roll, "222", {}, totals_for(roll, totals))
            assert counts_match(snap) is True, snap.source_key
            checked += 1
    assert checked == sum(len(parse_totals(totals_bytes(b))) for b in API_BILLS)


def test_motions_thresholds_and_results() -> None:
    totals = parse_totals(totals_bytes("A4071"))
    by = {(r.house, r.action, r.ordinal): r for r in rolls("A2026", ["A4071"])}
    passage = vote_snap(by[("A", "3RDG FINAL PASSAGE", 1)], "222", {}, None)
    assert (passage.motion_kind, passage.threshold, passage.result) == (
        "passage",
        "majority_elected",
        "pass",
    )
    assert passage.chamber_id == "nj-lower" and passage.direction == 1
    assert passage.voted_on == date(2026, 3, 23) and passage.voted_at is None
    table = vote_snap(by[("A", "MOTION TAB MOTION", 1)], "222", {}, None)
    assert (table.motion_kind, table.threshold, table.result) == ("procedural", "other", None)
    assert totals  # the API lists both chambers' roll calls on the bill
    gov = [r for r in rolls("A2025", ["A3361"]) if r.action == "CONCUR GOV REC"]
    snap = vote_snap(gov[0], "221", {}, None)
    assert (snap.motion_kind, snap.threshold) == ("concurrence", "majority_elected")
    # A majority of the members elected is 41 of 80 and 21 of 40; two-thirds is 54 and 27.
    assert outcome("passage", "majority_elected", "nj-lower", 40) == "fail"
    assert outcome("passage", "majority_elected", "nj-lower", 41) == "pass"
    assert outcome("passage", "majority_elected", "nj-upper", 21) == "pass"
    assert outcome("override", "two_thirds_elected", "nj-lower", 53) == "fail"
    assert outcome("override", "two_thirds_elected", "nj-lower", 54) == "pass"
    assert outcome("override", "two_thirds_elected", "nj-upper", 27) == "pass"
    assert outcome("override", "two_thirds_elected", "nj-upper", 26) == "fail"


def test_names_match_one_serving_member() -> None:
    on = date(2026, 3, 23)
    roster = Roster(
        [
            Member("p-ed", "rodriguez", "ed", "nj-lower", date(2026, 1, 13), None),
            Member("p-gabe", "rodriguez", "gabe", "nj-lower", date(2024, 1, 9), None),
            Member("p-john", "azzariti", "john", "nj-lower", date(2024, 1, 9), None),
            Member("p-old", "allen", "john", "nj-lower", date(2020, 1, 1), date(2026, 1, 13)),
        ]
    )
    assert roster.by_name("Rodriguez, Ed", "nj-lower", on) == "p-ed"
    assert roster.by_name("Rodriguez, Gabriel", "nj-lower", on) == "p-gabe"
    assert roster.by_name("Azzariti Jr., John V.", "nj-lower", on) == "p-john"
    assert roster.by_name("Azzariti Jr., John V.", "nj-upper", on) is None
    assert roster.by_name("Allen, John", "nj-lower", on) is None  # left before the vote
    assert roster.by_name("Allen, John", "nj-lower", date(2026, 1, 12)) == "p-old"
    # Before Ed Rodriguez took his seat, the surname alone is enough.
    assert roster.by_name("Rodriguez, Gabriel", "nj-lower", date(2025, 6, 30)) == "p-gabe"


# --- the runner, against a scratch database ---------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    """A scratch copy of the migrated database, as kestrel_normalizer (rule 2)."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def slim(name: str, bills: list[str]) -> bytes:
    """The recorded zip with only these bills' rows, in the file's own order."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes(name))) as src, zipfile.ZipFile(out, "w") as dst:
        for member in src.namelist():
            rows = list(csv.reader(io.StringIO(src.read(member).decode("cp1252"))))
            text = io.StringIO()
            writer = csv.writer(text, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
            writer.writerows([rows[0], *(r for r in rows[1:] if r[0].strip() in bills)])
            # A fixed time keeps the bytes, and so the SHA-256, the same in every test.
            info = zipfile.ZipInfo(member, date_time=(2026, 1, 1, 0, 0, 0))
            dst.writestr(info, text.getvalue().encode("cp1252"))
    return out.getvalue()


ALL = API_BILLS + OLD_BILLS


class Site:
    """Answers GETs from the fixtures at their njleg URLs; anything else is a 404."""

    def __init__(self, bills: list[str] = ALL) -> None:
        self.routes: dict[str, bytes] = {}
        self.calls: list[str] = []
        for name in ("A2025", "S2025", "A2026", "S2026"):
            self.routes[floor_url(name[0], int(name[1:]))] = slim(name, bills)
        for bill in API_BILLS:
            self.routes[totals_url(bill, 2026)] = totals_bytes(bill)

    def get(self, url: str) -> Response:
        self.calls.append(url)
        if url in self.routes:
            return Response(url, 200, "application/octet-stream", self.routes[url])
        return Response(url, 404, "text/html", b"not found")


def expected(bills: list[str] = ALL) -> dict[str, int]:
    found = {
        "222": len(rolls("A2026", bills)) + len(rolls("S2026", bills)),
        "221": len([r for n in ("A2025", "S2025") for r in rolls(n, bills)]),
    }
    return found


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(one(conn, sql, *args))


SESSIONS = {"221": ("2024-01-09", OLD_BILLS), "222": ("2026-01-13", API_BILLS)}
NJ_VOTES = "select count(*) from core.votes where source_key like 'nj-njleg:%%'"


def seed(conn: Any, people: bool = True, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    ensure_state(conn, "nj")
    conn.commit()
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        NJ,
    )
    ids: dict[str, Any] = {}
    for session, (start, bills) in SESSIONS.items():
        session_id = one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date) values (%s, %s, %s, 'regular', true, %s) returning id",
            NJ,
            session,
            f"{session} Legislature",
            start,
        )
        for bill in bills:
            if bill in skip:
                continue
            ref = parse_bill(bill)
            ids[f"{session}/{bill}"] = one(
                conn,
                "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
                " base_number, identifier, title, stage, content_hash, changed_at, last_run_id)"
                " values (%s, %s, %s, %s, %s, %s, 'An act', 'introduced', %s, now(), %s)"
                " returning id",
                NJ,
                session_id,
                "nj-lower" if ref.bill_type.startswith("A") else "nj-upper",
                ref.bill_type,
                ref.number,
                f"{ref.bill_type} {ref.number}",
                f"{session}{bill}".encode(),
                run_id,
            )
    if people:
        add_people(conn)
    return ids


def add_people(conn: Any) -> None:
    for full, family, given, chamber, start in [
        ("Ed Rodriguez", "Rodriguez", "Ed", "nj-lower", "2026-01-13"),
        ("Gabe Rodriguez", "Rodriguez", "Gabe", "nj-lower", "2024-01-09"),
        ("Bob Auth", "Auth", "Bob", "nj-lower", "2014-01-14"),
    ]:
        person = one(
            conn,
            "insert into core.people (full_name, family_name, given_name, sort_name, links)"
            " values (%s, %s, %s, %s, '[]'::jsonb) returning id",
            full,
            family,
            given,
            f"{family}, {given}",
        )
        one(
            conn,
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, %s, 'Democratic', %s) returning id",
            person,
            chamber,
            start,
        )


def cursor_of(conn: Any) -> dict[str, Any]:
    value = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    return value if isinstance(value, dict) else json.loads(value)


def events(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " where k.type = 'vote.recorded' order by 1"
    )
    keys = [r[0] for r in cur.fetchall()]
    conn.commit()
    return keys


def live_cursor(conn: Any, cutoff: str = "2026-01-01T12:00:00+00:00") -> None:
    """Both Legislatures read by a backfill that started at `cutoff`, no file read yet."""
    value = {"sessions": {"221": cutoff, "222": cutoff}, "files": {}, "retry": {}, "skip": []}
    save_cursor(conn, ADAPTER, NJ, Cursor(value))
    conn.commit()


def test_the_first_run_backfills_each_legislature_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    results = run_votes(conn, Site(), store, today=TODAY)
    assert [r.status for r in results] == ["succeeded", "succeeded", "succeeded"]
    want = expected()
    assert count(conn, NJ_VOTES) == want["221"] + want["222"]
    assert count(conn, NJ_VOTES + " and source_key like 'nj-njleg:222:%%'") == want["222"]
    # The 222nd's roll calls carry the API's totals, and every one adds up (section 6).
    assert (
        count(conn, NJ_VOTES + " and source_key like 'nj-njleg:222:%%' and counts_match is true")
        == want["222"]
    )
    # The 221st's January 2026 roll calls, which Open States lacks, have no printed totals.
    assert count(conn, NJ_VOTES + " and voted_on = '2026-01-12'") > 0
    assert (
        count(
            conn,
            NJ_VOTES + " and source_key like 'nj-njleg:221:%%' and reported_counts <> '{}'::jsonb",
        )
        == 0
    )
    assert count(conn, "select count(*) from core.vote_tallies where casts_match is false") == 0
    assert events(conn) == []  # rule 5
    # Raw first (rule 3): four zips and five API answers.
    assert count(conn, "select count(*) from ingest.raw_objects where source = 'nj-njleg'") == 9
    # Two Rodriguezes serve in the Assembly; each printed name finds its own member.
    linked = (
        "select count(distinct c.name_raw) from core.vote_casts c"
        " join core.people p on p.id = c.person_id where p.given_name = %s"
    )
    assert one(conn, linked.replace("count(distinct c.name_raw)", "min(c.name_raw)"), "Ed") == (
        "Rodriguez, Ed"
    )
    assert one(conn, linked.replace("count(distinct c.name_raw)", "min(c.name_raw)"), "Gabe") == (
        "Rodriguez, Gabriel"
    )
    cursor = cursor_of(conn)
    assert sorted(cursor["sessions"]) == ["221", "222"] and cursor["retry"] == {}
    assert all(f["complete"] for f in cursor["files"].values())
    assert one(conn, "select seats from core.chambers where id = 'nj-lower'") == 80
    assert one(conn, "select seats from core.chambers where id = 'nj-upper'") == 40


def test_a_second_run_fetches_two_files_and_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run_votes(conn, Site(), store, today=TODAY)
    raw = count(conn, "select count(*) from ingest.raw_objects")
    site = Site()
    [again] = run_votes(conn, site, store, today=TODAY)
    assert again.status == "succeeded" and again.counts["votes_written"] == 0
    # The 221st is closed; the 222nd's 2027 files are not due. Its two zips are unchanged.
    assert site.calls == [floor_url("A", 2026), floor_url("S", 2026)]
    assert again.counts["files_unchanged"] == 2
    assert count(conn, "select count(*) from ingest.raw_objects") == raw
    assert events(conn) == []


def test_a_live_run_records_roll_calls_after_the_backfill(conn: Any, store: LocalRawStore) -> None:
    # The backfill started on May 1, 2026: the March roll calls (A4071, A3318, S420) are
    # history; the later ones (S2260 in May and June, A4077 in June) are new and announced.
    seed(conn)
    live_cursor(conn, "2026-05-01T12:00:00+00:00")
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "succeeded"
    later = [
        r
        for r in rolls("A2026", API_BILLS) + rolls("S2026", API_BILLS)
        if r.voted_on > date(2026, 5, 1)
    ]
    found = events(conn)
    assert found == sorted(r.source_key("222") for r in later)
    assert len(found) == run.counts["events"] and {k.split(":")[4] for k in found} == {
        "S2260",
        "A4077",
    }
    # The 221st is closed and has nothing to retry: a live run does not read it.
    assert count(conn, NJ_VOTES + " and source_key like 'nj-njleg:221:%%'") == 0


def test_a_missing_bill_waits_and_is_written_when_core_has_it(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn, skip=("A4077",))
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "partial"
    waiting = sorted(cursor_of(conn)["retry"])
    assert waiting and all(":A4077:" in k for k in waiting)
    assert not cursor_of(conn)["files"][floor_url("A", 2026)]["complete"]
    # The Open States load adds the bill: the same unchanged zip is parsed again, not stored.
    raw = count(conn, "select count(*) from ingest.raw_objects where url like '%%.zip'")
    session_id = one(conn, "select id from core.sessions where identifier = '222'")
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'nj-lower', 'A', 4077, 'A 4077', 'An act', 'introduced', 'x', now())"
        " returning id",
        NJ,
        session_id,
    )
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "succeeded" and run.counts["votes_written"] == len(waiting)
    assert count(conn, "select count(*) from ingest.raw_objects where url like '%%.zip'") == raw
    assert cursor_of(conn)["retry"] == {}
    assert all(f["complete"] for f in cursor_of(conn)["files"].values())


def test_a_failed_api_answer_is_retried_and_others_go_on(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    live_cursor(conn, "2026-12-01T12:00:00+00:00")  # everything is history: no alerts
    site = Site()
    site.routes.pop(totals_url("A3318", 2026))
    [run] = run_votes(conn, site, store, today=TODAY)
    assert run.status == "partial"
    retry = cursor_of(conn)["retry"]
    assert retry and all(":A3318:" in k and v["attempts"] == 1 for k, v in retry.items())
    assert count(conn, NJ_VOTES + " and source_key like '%%:A4071:%%'") == 6
    # Back again: only the waiting bill's API answer is fetched.
    site = Site()
    [run] = run_votes(conn, site, store, today=TODAY)
    assert run.status == "succeeded" and cursor_of(conn)["retry"] == {}
    assert [u for u in site.calls if "/api/" in u] == [totals_url("A3318", 2026)]
    assert events(conn) == []
    # A roll call that keeps failing is given up after the cap and reported.
    monkeypatch.setattr(live, "MAX_ATTEMPTS", 1)
    seed_again = Site()
    seed_again.routes.pop(totals_url("A4077", 2026))
    cur = conn.cursor()
    cur.execute("delete from core.votes where source_key like '%%:A4077:%%'")
    conn.commit()
    save_cursor(conn, ADAPTER, NJ, Cursor({**cursor_of(conn), "files": {}}))
    conn.commit()
    [run] = run_votes(conn, seed_again, store, today=TODAY)
    assert any("gave up" in e["error"] for e in run.errors)
    assert any(":A4077:" in k for k in cursor_of(conn)["skip"])


def test_members_added_later_are_linked_without_fetching_votes(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn, people=False)
    run_votes(conn, Site(), store, today=TODAY)
    linked = "select count(*) from core.vote_casts where person_id is not null"
    assert count(conn, linked) == 0
    add_people(conn)
    site = Site()
    [run] = run_votes(conn, site, store, today=TODAY)
    assert run.counts["casts_relinked"] > 0
    assert not [u for u in site.calls if "/api/" in u]
    assert count(conn, linked + " and party_at_vote = 'Democratic'") > 0
    # One person never holds two casts on one vote.
    assert (
        count(
            conn,
            "select count(*) from (select vote_id, person_id from core.vote_casts"
            " where person_id is not null group by 1, 2 having count(*) > 1) t",
        )
        == 0
    )
    assert events(conn) == []


def test_the_feed_retires_open_states_copy_without_a_second_alert(
    conn: Any, store: LocalRawStore
) -> None:
    # Open States stored A4071's Assembly passage of March 23, 2026 and announced it. The
    # feed's copy (same chamber, date, ayes, and nays) replaces it with no new vote.recorded.
    ids = seed(conn)
    session_id = one(conn, "select id from core.sessions where identifier = '222'")
    os_vote = one(
        conn,
        "insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind,"
        " threshold, record_kind, result, reported_counts, source_key) values (%s, 'nj-lower',"
        " %s, '2026-03-23', '3RDG FINAL PASSAGE', 'passage', 'other', 'roll_call', 'pass',"
        ' \'{"yes": 50, "no": 21, "other": 9}\'::jsonb, \'ocd-vote/a4071\') returning id',
        session_id,
        ids["222/A4071"],
    )
    live_cursor(conn)
    [run] = run_votes(conn, Site(), store, today=TODAY)
    assert run.status == "succeeded"
    assert one(conn, "select removed_at is not null from core.votes where id = %s", os_vote)
    passage = "nj-njleg:222:A:2026-03-23:A4071:3rdg-final-passage:1"
    assert count(conn, "select count(*) from core.votes where source_key = %s", passage) == 1
    found = events(conn)
    assert passage not in found and found  # the feed's other new roll calls are announced
    assert (
        count(
            conn,
            "select count(*) from core.votes where bill_id = %s and chamber_id = 'nj-lower'"
            " and voted_on = '2026-03-23' and removed_at is null and motion = '3RDG FINAL PASSAGE'",
            ids["222/A4071"],
        )
        == 1
    )


def test_the_cutoff_day_counts_as_history() -> None:
    run = live._Run.__new__(live._Run)
    run.kind = "live"
    run.cutoffs = {"222": datetime(2026, 3, 23, 23, 0, tzinfo=UTC).isoformat()}
    [roll] = [r for r in rolls("A2026", ["A4071"]) if r.action == "3RDG FINAL PASSAGE"]
    assert run.silent("222", roll)  # 7 PM Eastern on the vote's own day
    run.cutoffs = {"222": datetime(2026, 3, 23, 3, 0, tzinfo=UTC).isoformat()}
    assert not run.silent("222", roll)  # 11 PM Eastern the night before


def test_a_file_that_fails_in_a_closed_legislature_is_read_again(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    site = Site()
    broken = floor_url("A", 2025)
    site.routes.pop(broken)
    real_get = site.get

    def get(url: str) -> Response:
        if url == broken:
            site.calls.append(url)
            return Response(url, 503, "text/html", b"unavailable")
        return real_get(url)

    site.get = get  # type: ignore[method-assign]
    results = run_votes(conn, site, store, today=TODAY)
    assert results[0].status == "partial"
    assert cursor_of(conn)["files"][broken]["failed"] is True
    want = expected()
    assembly = NJ_VOTES + " and source_key like 'nj-njleg:221:A:%%'"
    assert count(conn, assembly) == 0

    # The file is back: the closed 221st is read again, and its roll calls stay history.
    site = Site()
    run_votes(conn, site, store, today=TODAY)
    assert broken in site.calls
    assert count(conn, NJ_VOTES + " and source_key like 'nj-njleg:221:%%'") == want["221"]
    assert not cursor_of(conn)["files"][broken].get("failed")
    assert events(conn) == []
    site = Site()
    run_votes(conn, site, store, today=TODAY)
    assert broken not in site.calls
