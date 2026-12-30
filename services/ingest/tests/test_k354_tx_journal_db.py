"""K-354: the Texas journal runner attaches members' casts to the roll calls Open States stored
wrongly (decision 0425), against a scratch database.

Open States' copies are seeded as production holds them:

* HB 491 (House, April 25, 2025, Record 561): {yes 132, no 0, "not voting" 1} with casts
  {aye 132, absent 18, not_voting 2}: the list labels "Present" and "Absent" became names.
* SB 293 (House, June 2, 2025, Record 4171): {yes 114, no 26, "not voting" 4} with casts
  {aye 114, nay 26, absent 7, not_voting 5}.
* SB 1394 (Senate, April 8, 2025): two 30-0 roll calls with no casts, and a 29-1 one the
  journal does not have.

The journals come from tests/fixtures/tx_tlo/journals (README.md, "Journals"); no test calls
the live source (rule 14)."""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.tx_tlo.journal import (
    JOURNAL_SOURCE,
    house_url,
    run_backfill,
    run_live,
    senate_url,
)
from kestrel_ingest.adapters.tx_tlo.journals import parse_journal
from kestrel_ingest.adapters.tx_tlo.parse import LOWER, TX, UPPER
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.sessions import ensure_session
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import (
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, CastSnap, VoteSnap
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "tx_tlo" / "journals"
APR8, APR25, JUN2 = date(2025, 4, 8), date(2025, 4, 25), date(2025, 6, 2)
LATER = datetime(2026, 12, 1, 15, tzinfo=UTC)
DAY50, DAY81, DAY82 = house_url("89R", 50), house_url("89R", 81), house_url("89R", 82)
SENATE, SENATE_CONT = senate_url("89R", APR8), senate_url("89R", APR8, True)


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def routes() -> dict[str, Recorded]:
    out: dict[str, Recorded] = {}
    statuses = json.loads((FIXTURES / "statuses.json").read_text())
    for url, status in statuses.items():
        out[url] = Recorded(fixture(url.rsplit("/", 1)[-1]), "text/html", status=status)
    return out


def journal_casts(name: str, chamber_id: str, record: int | None, bill: str) -> list[CastSnap]:
    journal = parse_journal(fixture(name), chamber_id)
    for rc in journal.roll_calls:
        if (
            (record is None or rc.record == record)
            and rc.bill
            and (f"{rc.bill.bill_type} {rc.bill.number}" == bill)
        ):
            return list(rc.casts)
    raise AssertionError(bill)


def as_open_states(casts: list[CastSnap]) -> tuple[CastSnap, ...]:
    """What Open States made of a House roll call: the "Present, not voting" and "Absent,
    Excused" labels as two more names, and every absent or excused member absent."""
    out = [CastSnap(name_raw="Present", position="not_voting")]
    if any(c.position in ("absent", "excused") for c in casts):
        out.append(CastSnap(name_raw="Absent", position="absent"))
    for c in casts:
        position = "absent" if c.position == "excused" else c.position
        out.append(CastSnap(name_raw=c.name_raw, position=position))
    return tuple(out)


# --- seeding ------------------------------------------------------------------------------------


def _split(raw: str) -> tuple[str, str]:
    """(given, family) of a printed name: 'Bell, C.' and 'A. Hinojosa' carry an initial."""
    m = re.fullmatch(r"(.+), ([A-Z])\.", raw)
    if m:
        return f"{m[2]}ex", m[1]
    m = re.fullmatch(r"([A-Z])\. (.+)", raw)
    if m:
        return f"{m[1]}ex", m[2]
    return "Pat", raw


def seed_members(db: Any, chamber_id: str, names: set[str]) -> None:
    cur = db.cursor()
    for raw in sorted(names):
        if raw.startswith("Mr. "):
            continue
        given, family = _split(raw)
        cur.execute(
            "insert into core.people (full_name, given_name, family_name, sort_name)"
            " values (%s, %s, %s, %s) returning id",
            (f"{given} {family}", given, family, f"{family}, {given}"),
        )
        person = cur.fetchone()[0]
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, %s, 'Republican', '2025-01-01')",
            (person, chamber_id),
        )
    db.commit()


def os_bill(db: Any, bill_type: str, number: int, votes: tuple[VoteSnap, ...]) -> None:
    ident = f"{bill_type} {number}"
    origin = LOWER if bill_type.startswith("H") else UPPER
    snap = BillSnapshot(
        source="openstates",
        source_key=f"ocd-bill/tx-{bill_type.lower()}{number}",
        jurisdiction_id=TX,
        session_identifier="89R",
        bill_type=bill_type,
        base_number=number,
        identifier=ident,
        origin_chamber_id=origin,
        title=f"{ident} as Open States names it",
        classification=("bill",),
        introduced_on=date(2025, 1, 20),
        actions=(ActionSnap(acted_on=date(2025, 1, 20), chamber_id=origin, description="Filed"),),
        votes=votes,
    )
    run_id = start_run(db, "openstates", TX, "live")
    raw = RawObject(
        RawRef("openstates", f"tx/{bill_type}{number}", {}),
        (
            RawPart(
                "legislation",
                "os://tx",
                datetime(2025, 6, 3, tzinfo=UTC),
                200,
                "application/json",
                ident.encode(),
            ),
        ),
    )
    ids = store_raw(db, LocalRawStore(Path("/tmp")), run_id, raw)
    commit_snapshot(
        db,
        snap,
        run_id=run_id,
        run_kind="live",
        raw_object_id=ids["legislation"],
        timezone="America/Chicago",
    )
    finish_run(db, run_id, "succeeded", {}, [])


def os_vote(
    key: str, chamber_id: str, day: date, motion: str, counts: dict[str, int], **kw: Any
) -> VoteSnap:
    return VoteSnap(
        source_key=key,
        chamber_id=chamber_id,
        voted_on=day,
        motion=motion,
        motion_kind="passage",
        direction=1,
        threshold="other",
        result="pass",
        reported_counts=counts,
        **kw,
    )


HB491 = os_vote(
    "ocd-vote/tx-hb491",
    LOWER,
    APR25,
    "final passage",
    {"yes": 132, "no": 0, "not voting": 1},
    casts=as_open_states(journal_casts("89RDAY50FINAL.HTM", LOWER, 561, "HB 491")),
)
SB293 = os_vote(
    "ocd-vote/tx-sb293",
    LOWER,
    JUN2,
    "final passage",
    {"yes": 114, "no": 26, "not voting": 4},
    casts=as_open_states(journal_casts("89RDAY81FINAL.HTM", LOWER, 4171, "SB 293")),
)
SB1394_MOTION = os_vote("ocd-vote/tx-sb1394-m", UPPER, APR8, "suspend", {"yes": 30, "no": 0})
SB1394_PASSED = os_vote("ocd-vote/tx-sb1394-p", UPPER, APR8, "final passage", {"yes": 30, "no": 0})
# A roll call the journal does not print: it stays as it is, and is never fetched for again.
SB1394_OTHER = os_vote("ocd-vote/tx-sb1394-x", UPPER, APR8, "other", {"yes": 29, "no": 1})


def prepare(db: Any, *, house: bool = True) -> None:
    ensure_state(db, "tx")
    ensure_session(
        db, TX, "89R", "89th Legislature (2025)", "regular", date(2025, 1, 14), date(2025, 6, 2)
    )
    db.commit()
    for name, chamber_id in (
        ("89RDAY50FINAL.HTM", LOWER),
        ("89RSJ04-08-F.HTM", UPPER),
    ):
        journal = parse_journal(fixture(name), chamber_id)
        names = {c.name_raw for rc in journal.roll_calls for c in rc.casts}
        seed_members(db, chamber_id, names | set(journal.roster))
    if house:
        os_bill(db, "HB", 491, (HB491,))
        os_bill(db, "SB", 293, (SB293,))
    os_bill(db, "SB", 1394, (SB1394_MOTION, SB1394_PASSED, SB1394_OTHER))


def index_cursor(db: Any) -> None:
    """What an earlier run learned: House day 50 is April 25, and days 1 to 80 were read."""
    save_cursor(
        db, JOURNAL_SOURCE, TX, Cursor({"89R": {"house": {DAY50: "2025-04-25"}, "house_days": 80}})
    )
    db.commit()


def vote_row(db: Any, key: str) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select v.id::text, v.removed_at is not null, v.replaced_by::text, v.motion,"
        " v.counts_match, v.reported_counts, r.source, v.last_run_id"
        " from core.votes v left join ingest.raw_objects r on r.id = v.raw_object_id"
        " where v.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    assert row is not None, key
    return tuple(row)


def replacement(db: Any, key: str) -> tuple[Any, ...]:
    """The journal's row that took over the stored vote `key`."""
    old = vote_row(db, key)
    assert old[1] is True and old[2] is not None, key
    cur = db.cursor()
    cur.execute("select source_key from core.votes where id = %s", (old[2],))
    new_key = cur.fetchone()[0]
    db.commit()
    return vote_row(db, new_key)


def casts(db: Any, vote_id: str) -> tuple[Counter[str], int]:
    cur = db.cursor()
    cur.execute(
        "select position, count(*), count(*) filter (where person_id is null)"
        " from core.vote_casts where vote_id = %s group by position",
        (vote_id,),
    )
    rows = cur.fetchall()
    db.commit()
    return Counter({r[0]: int(r[1]) for r in rows}), sum(int(r[2]) for r in rows)


def snapshot(db: Any) -> dict[str, int]:
    return {
        t: count(db, f"select count(*) from {t}")  # noqa: S608 - fixed table names
        for t in ("core.bill_events", "core.votes", "core.vote_casts", "ingest.raw_objects")
    }


# --- tests --------------------------------------------------------------------------------------


def test_the_stored_house_copies_fail_the_count_check(conn: Any) -> None:  # noqa: F811
    prepare(conn)
    assert vote_row(conn, HB491.source_key)[4] is False
    assert vote_row(conn, SB293.source_key)[4] is False
    assert casts(conn, vote_row(conn, SB1394_PASSED.source_key)[0])[0] == Counter()


def test_the_backfill_replaces_the_stored_copies_with_casts_that_add_up(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    index_cursor(conn)
    before = snapshot(conn)
    http = ReplayHttp(routes())
    result = run_backfill(conn, http, store, "89R", now=LATER)

    assert result.status == "succeeded", result.errors
    # The Senate's April 8 journal and its continuation (not posted); the House walk from the
    # day after the last one known (81, then 82: not posted); then day 50 from the index.
    assert http.urls == [SENATE, SENATE_CONT, DAY81, DAY82, DAY50]
    assert result.counts["journals_read"] == 3
    assert result.counts["votes_written"] == 4
    # No events, so no deliveries (rule 5); one raw row per journal, stored before parsing.
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    after = snapshot(conn)
    assert after["core.bill_events"] == before["core.bill_events"]
    assert after["ingest.raw_objects"] == before["ingest.raw_objects"] + 3

    # HB 491: the journal's row keeps Open States' motion, stores the tally as printed, and
    # its 150 casts add up to it.
    hb491 = replacement(conn, HB491.source_key)
    assert hb491[6] == JOURNAL_SOURCE and hb491[3] == "final passage"
    assert hb491[5] == {"aye": 132, "nay": 0, "not voting": 1}
    assert hb491[4] is True
    by_position, unlinked = casts(conn, hb491[0])
    assert by_position == Counter({"aye": 132, "excused": 9, "absent": 8, "not_voting": 1})

    sb293 = replacement(conn, SB293.source_key)
    assert sb293[5] == {"aye": 114, "nay": 26, "not voting": 4} and sb293[4] is True
    assert casts(conn, sb293[0])[0] == Counter(
        {"aye": 114, "nay": 26, "excused": 6, "not_voting": 4}
    )

    # SB 1394 in the Senate: both cast-less roll calls now name all 31 senators, linked.
    for key in (SB1394_MOTION.source_key, SB1394_PASSED.source_key):
        row = replacement(conn, key)
        assert row[4] is True and row[5] == {"aye": 30, "nay": 0}
        by_position, unlinked = casts(conn, row[0])
        assert by_position == Counter({"aye": 30, "excused": 1})
        assert unlinked == 0
    assert replacement(conn, SB1394_MOTION.source_key)[3] == "suspend"

    # The 29-1 roll call the journal lacks stays as it was; the journal adds none of its own.
    other = vote_row(conn, SB1394_OTHER.source_key)
    assert other[1] is False and other[2] is None
    assert count(conn, "select count(*) from core.votes where source_key like 'tx-journal/%%'") == 4

    # The index now knows day 81 and the continuation that is not posted.
    value = load_cursor(conn, JOURNAL_SOURCE, TX).value["89R"]
    conn.commit()
    assert value["house"] == {DAY50: "2025-04-25", DAY81: "2025-06-02"}
    assert value["house_days"] == 81
    assert set(value["missing"]) == {SENATE_CONT}
    # Every senator, for a later journal that continues a day after a recess.
    assert len(value["senate_roster"]) == 31


def test_a_second_backfill_fetches_and_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    index_cursor(conn)
    run_backfill(conn, ReplayHttp(routes()), store, "89R", now=LATER)
    first = snapshot(conn)

    http = ReplayHttp(routes())
    again = run_backfill(conn, http, store, "89R", now=LATER)
    assert again.status == "succeeded", again.errors
    # The 29-1 roll call still needs a journal: the stored copy is read back, nothing fetched.
    assert http.urls == []
    assert again.counts["journals_stored"] == 1
    assert again.counts["votes_written"] == 0
    assert run_events(conn, again.run_id) == []
    assert snapshot(conn) == first


def test_a_senate_backfill_reads_only_the_senate(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    index_cursor(conn)
    http = ReplayHttp(routes())
    result = run_backfill(conn, http, store, "89R", chambers=(UPPER,), now=LATER)
    assert result.status == "succeeded", result.errors
    assert http.urls == [SENATE, SENATE_CONT]
    assert vote_row(conn, HB491.source_key)[1] is False


def test_a_dry_run_stores_and_writes_nothing(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn)
    index_cursor(conn)
    before = snapshot(conn)
    cursor = load_cursor(conn, JOURNAL_SOURCE, TX).value
    conn.commit()
    result = run_backfill(conn, ReplayHttp(routes()), store, "89R", dry_run=True, now=LATER)
    assert result.status == "succeeded", result.errors
    assert result.counts["roll_calls_matched"] == 4
    assert snapshot(conn) == before
    assert load_cursor(conn, JOURNAL_SOURCE, TX).value == cursor
    conn.commit()


def test_the_daily_run_attaches_casts_without_an_event_and_asks_again_for_a_new_journal(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn, house=False)
    before = snapshot(conn)
    now = datetime(2025, 4, 9, 15, tzinfo=UTC)
    http = ReplayHttp(routes())
    result = run_live(conn, http, store, now=now)
    assert result.status == "succeeded", result.errors
    assert http.urls == [SENATE, SENATE_CONT]
    assert run_kind(conn, result.run_id) == "live"
    # The roll calls were announced by Open States: no event, even on a live run.
    assert run_events(conn, result.run_id) == []
    assert snapshot(conn)["core.bill_events"] == before["core.bill_events"]
    assert replacement(conn, SB1394_PASSED.source_key)[4] is True
    # The continuation of a day this recent may still be posted: it is not marked missing.
    assert load_cursor(conn, JOURNAL_SOURCE, TX).value["89R"]["missing"] == {}
    conn.commit()

    http = ReplayHttp(routes())
    run_live(conn, http, store, now=datetime(2025, 4, 10, 15, tzinfo=UTC))
    assert http.urls == [SENATE_CONT]


def test_a_failed_fetch_is_an_error_and_is_tried_again(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    prepare(conn, house=False)
    failing = routes()
    failing[SENATE] = Recorded(b"", "text/html", status=503)
    result = run_backfill(conn, ReplayHttp(failing), store, "89R", now=LATER)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == [SENATE]
    assert SENATE not in load_cursor(conn, JOURNAL_SOURCE, TX).value["89R"]["missing"]
    conn.commit()
    http = ReplayHttp(routes())
    run_backfill(conn, http, store, "89R", now=LATER)
    assert http.urls[0] == SENATE
    assert vote_row(conn, SB1394_PASSED.source_key)[1] is True
