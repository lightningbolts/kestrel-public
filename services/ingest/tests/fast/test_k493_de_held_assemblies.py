"""K-493: the Delaware adapter holds the General Assembly that has the bills (decision 0543).

Production's first run, on 2026-11-28, read the All Legislation page after the November election.
The page already selected the 154th General Assembly (2027-2028), which had no bill, so the
backfill paged an empty list, committed nothing, and left the cursor with no legislation ids.
The 153rd's 1,299 bills stayed Open States' alone, with no fast reads and no fiscal notes.

Checked here, on the site as recorded (fixtures/de_legis, current General Assembly 154): a first
run backfills the 153rd too, silently; a cursor from before K-493 (the empty 154th read, no
`held`) backfills the 153rd on its next start; a bill Open States already holds gains the
adapter's key, not a second row (rule 6); an amended bill ('HB 472 w/ HA 1') is listed; and the
fiscal fill then links the 153rd's notes. No test calls the live source (rule 14).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.de_legis import parse
from kestrel_ingest.adapters.de_legis.live import held_gas, run
from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.de_fixtures import body, site
from fast.kit import Recorded, assert_idempotent, assert_silent_backfill, count, run_kind

DE = parse.DE
NOV27 = date(2026, 11, 27)  # the day the fixtures and production's daily record were read
LIST_153 = parse.all_legislation_url(153, 1)
LISTED = [
    "HB 500", "HB 481", "HB 480", "HB 479", "HB 478", "HB 477", "HB 476", "HB 475", "HB 474",
    "HB 473", "HB 472", "HB 471", "HB 470", "HB 469", "HB 468", "HB 467", "HB 466", "HB 465",
    "HB 464", "HB 463",
]  # fmt: skip

# HB 463, HB 469 and HB 473's fiscal notes; HB 475's fee impact statement; and the fee impact
# statement of HB 468, an amended bill the list filter dropped before K-493.
NOTES = ["153/655455", "153/655472", "153/655681", "153/655964", "153/656162"]


def evening(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 20, tzinfo=UTC) + timedelta(hours=5)


def recorded_site() -> Any:
    """The site as recorded on 2026-11-27, uncut: the All Legislation page selects the 154th,
    whose list is empty. The 153rd's list is its recorded first page, its total cut to that
    page's twenty rows (the other 98 pages were not recorded)."""
    s = site()
    doc = json.loads(body("POST", LIST_153))
    doc["Total"] = len(doc["Data"])
    s.routes[LIST_153] = Recorded(json.dumps(doc).encode())
    return s


def bills(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.identifier = '153' order by b.base_number desc",
        (DE,),
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def packages(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select source_key from core.fiscal_note_packages where source = 'de-cg' order by 1"
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


# --- parsing ------------------------------------------------------------------------------------


def test_an_amended_bill_is_listed_under_its_number() -> None:
    total, listed = parse.all_legislation(body("POST", LIST_153))
    assert total == 1964
    assert [b.code.identifier for b in listed] == LISTED
    amended = next(b for b in listed if b.code.identifier == "HB 472")
    assert (amended.legislation_id, amended.display) == (143508, "HB 472 w/ HA 1")


def test_the_assembly_before_is_held_until_the_new_one_sits() -> None:
    assert held_gas(154, NOV27) == [154, 153]
    assert held_gas(154, date(2027, 1, 11)) == [154, 153]
    assert held_gas(154, date(2027, 1, 12)) == [154]  # the second Tuesday of January 2027
    assert held_gas(153, date(2026, 1, 12)) == [153]


# --- against a scratch database -----------------------------------------------------------------


def test_a_first_run_after_the_election_backfills_the_assembly_with_the_bills(
    conn: Any, store: LocalRawStore
) -> None:
    result = run(conn, recorded_site(), store, now=evening(NOV27))
    assert_silent_backfill(conn, result)
    assert bills(conn) == LISTED
    state = load_cursor(conn, parse.SOURCE, DE).value
    assert state["ga"] == 154 and state["held"] == [153, 154] and state["backfill"] is None
    assert len(state["ids"]) == 20 and state["ids"]["153/HB 472"] == 143508
    # Both lists were read raw first (rule 3).
    for ga in (153, 154):
        url = parse.all_legislation_url(ga, 1)
        assert count(conn, "select count(*) from ingest.raw_objects where url = %s", url) == 1

    again = run(conn, recorded_site(), store, now=evening(NOV27) + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert again is not None and run_kind(conn, again.run_id) == "live"


def test_the_cursor_that_read_only_the_empty_assembly_backfills_the_153rd(
    conn: Any, store: LocalRawStore
) -> None:
    # Production's cursor as K-493 found it: the empty 154th read, no `held`, no `ids`.
    before = Cursor(
        {
            "ga": 154,
            "day": NOV27.isoformat(),
            "feeds": parse.feed_links(body("GET", parse.RSS_PAGE)),
            "seen": {},
            "retry": {},
            "backfill": None,
            "index_on": NOV27.isoformat(),
            "checked_at": evening(NOV27).isoformat(),
        }
    )
    save_cursor(conn, parse.SOURCE, DE, before)
    conn.commit()
    result = run(conn, recorded_site(), store, now=evening(NOV27) + timedelta(minutes=5))
    assert_silent_backfill(conn, result)
    assert bills(conn) == LISTED
    assert load_cursor(conn, parse.SOURCE, DE).value["held"] == [153, 154]


def test_a_bill_open_states_holds_gains_the_adapters_key_not_a_second_row(
    conn: Any, store: LocalRawStore
) -> None:
    from kestrel_ingest.adapters.de_legis.live import ensure_ga

    ensure_ga(conn, 153)
    cur = conn.cursor()
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " select %s, s.id, %s, 'HB', 469, 'HB 469', 'An Act', 'introduced', '\\x00', now()"
        " from core.sessions s where s.jurisdiction_id = %s and s.identifier = '153'"
        " returning id",
        (DE, parse.LOWER, DE),
    )
    held = cur.fetchone()[0]
    cur.execute(
        "insert into core.bill_source_ids (source, source_key, bill_id)"
        " values ('openstates', 'ocd-bill/de-153-hb469', %s)",
        (held,),
    )
    conn.commit()
    run(conn, recorded_site(), store, now=evening(NOV27))
    assert bills(conn).count("HB 469") == 1
    cur.execute("select source from core.bill_source_ids where bill_id = %s order by 1", (held,))
    assert [r[0] for r in cur.fetchall()] == ["de-legis", "openstates"]
    conn.commit()


def test_the_fill_then_links_the_153rds_fiscal_notes(conn: Any, store: LocalRawStore) -> None:
    run(conn, recorded_site(), store, now=evening(NOV27))
    # The backfill's snapshots carry the notes already (decision 0521); the fill finds every
    # bill's stored page by the id map the backfill saved, and has nothing left to write.
    assert packages(conn) == NOTES
    dry = link_fill.run_fill(conn, store, "de-legis", dry_run=True)
    assert dry.counts["bills_with_payload"] == 20 and dry.counts["bills_with_note"] == 5
    result = link_fill.run_fill(conn, store, "de-legis")
    assert result.status == "succeeded", result.errors
    assert result.counts["packages_written"] == 0
    assert packages(conn) == NOTES
