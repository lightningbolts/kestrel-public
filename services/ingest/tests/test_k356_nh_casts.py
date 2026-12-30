"""K-356: New Hampshire roll calls stored without casts (decision 0427).

The fixtures are the K-138 recording of the General Court's dump (tests/fixtures/nh_gencourt),
recorded once; no test calls the source (rule 14). In it, a Docket row for a "Special Order"
motion is dated as a notice, the day the clerk entered it, so its roll call did not meet the
summary row of the day it was taken: HB 1824's motion (entered June 23, roll call 150 of March
11, 151-180), HB 1704's (entered March 12, roll call 186 of March 11, 167-164) and HB 1708's
(entered June 24, roll call 201 of March 12, 156-195). Each was stored twice: the Docket's copy
with its totals only, and the summary row's copy with the names.

Left as they are: HB 1364's Docket row cites a 151-180 roll call the summary files under HB
1824, and HB 133's roll call of February 6, 2025 is a first-year roll call on a retained bill,
while the roll call files hold only the current year.
"""

from __future__ import annotations

import gzip
from collections import Counter
from typing import Any

import pytest
from fast import test_k138_nh_db as nhdb
from fast.kit import count, run_events, run_kind
from kestrel_ingest.adapters.nh_gencourt import fill, live
from kestrel_ingest.adapters.nh_gencourt import parse as p
from kestrel_ingest.adapters.nh_gencourt.parse import FILES, NH, SOURCE, Dump, parse_dump
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

# The scratch database fixtures of the Washington tests.
conn, scratch_db, store = wa_db.conn, wa_db.scratch_db, wa_db.store

BILLS = ("HB1824", "HB1704", "HB1708", "HB1364", "HB133")
NAMED = (
    "2026/H/HB1824/20260311/151-180",
    "2026/H/HB1704/20260311/167-164",
    "2026/H/HB1708/20260312/156-195",
)


def tally(key: str) -> tuple[int, int]:
    yeas, nays = key.rsplit("/", 1)[1].split("-")
    return int(yeas), int(nays)


LEFT = {"2026/H/HB1364/20260312/151-180", "2026/H/HB133/20250206/206-147"}


def recorded_dump() -> Dump:
    folder = nhdb.FIXTURES
    return Dump({k: gzip.decompress((folder / f"{v}.gz").read_bytes()) for k, v in FILES.items()})


def votes_of(bill: str) -> dict[str, Any]:
    snap = next(s for s in parse_dump(recorded_dump()) if s.source_key == f"2026/{bill}")
    return {v.source_key: v for v in snap.votes}


# --- the parser ------------------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(NAMED))
def test_a_special_order_roll_call_meets_the_summary_row_of_its_printed_day(key: str) -> None:
    bill = key.split("/")[2]
    held = votes_of(bill)
    v = held[key]
    assert v.motion.startswith("Special Order")  # the Docket's own row, not the summary's
    assert v.casts and not v.count_failed
    by = Counter(c.position for c in v.casts)
    assert (by["aye"], by["nay"]) == tally(key)  # the rest are excused or not voting
    assert set(by) <= {"aye", "nay", "excused", "not_voting"}
    # One roll call, one vote: no copy without casts under the day the row was entered.
    printed = key.rsplit("/", 1)[1]
    assert [k for k in held if k.endswith("/" + printed)] == [key]


def test_a_row_that_meets_its_own_day_keeps_it() -> None:
    held = votes_of("HB1704")
    # The Docket rows of March 11 meet roll calls of March 11; only the Special Order moved.
    assert "2026/H/HB1704/20260311/165-171" in held
    assert held["2026/H/HB1704/20260311/165-171"].casts


def test_what_the_dump_cannot_name_is_left_without_casts() -> None:
    for key in LEFT:
        v = votes_of(key.split("/")[2])[key]
        assert v.casts == () and not v.count_failed


# --- --fill-casts against a scratch database -----------------------------------------------------


def castless(conn: Any) -> set[str]:
    cur = conn.cursor()
    cur.execute(
        "select v.source_key from core.votes v where v.removed_at is null and not exists"
        " (select 1 from core.vote_casts c where c.vote_id = v.id)"
    )
    keys = {str(r[0]) for r in cur.fetchall()}
    conn.commit()
    return keys


def live_votes(conn: Any) -> int:
    return count(conn, "select count(*) from core.votes where removed_at is null")


def test_fill_casts_commits_the_corrected_bills_silently_and_once(
    nh: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = nhdb.dump(bills=BILLS)
    # Production as it stood: the dump was read before decision 0427.
    with monkeypatch.context() as m:
        m.setattr(p, "printed_day", lambda text, after: None)
        first = live.run_live(nh, nhdb.serve(files, "a"), store, now=nhdb.NOW)
    assert first is not None and first.status == "succeeded", first and first.errors
    before = castless(nh)
    assert before == LEFT | {
        "2026/H/HB1824/20260623/151-180",
        "2026/H/HB1704/20260312/167-164",
        "2026/H/HB1708/20260624/156-195",
    }
    named_before = live_votes(nh) - len(before)
    events = count(nh, "select count(*) from core.bill_events")

    dry = fill.run_fill(nh, store, dry_run=True)
    assert dry.counts["bills_changed"] == 3 and castless(nh) == before

    result = fill.run_fill(nh, store)
    assert result.status == "succeeded", result.errors
    assert run_kind(nh, result.run_id) == "backfill"
    assert result.counts["bills_committed"] == 3
    assert result.counts["votes_without_casts_after"] == len(LEFT)
    assert castless(nh) == LEFT
    # The named copies stay the live votes, each with its casts; nothing new was added.
    assert live_votes(nh) == named_before + len(LEFT)
    for key in NAMED:
        cur = nh.cursor()
        cur.execute(
            "select c.position, count(*) from core.vote_casts c join core.votes v"
            " on v.id = c.vote_id where v.source_key = %s and v.removed_at is null"
            " group by 1",
            (key,),
        )
        by = dict(cur.fetchall())
        nh.commit()
        assert (by.get("aye"), by.get("nay")) == tally(key)
    # Silent (rule 5): no event, so no delivery.
    assert run_events(nh, result.run_id) == []
    assert count(nh, "select count(*) from core.bill_events") == events

    again = fill.run_fill(nh, store)
    assert again.counts["bills_changed"] == 0 and again.counts["bills_unchanged"] == len(LEFT)
    assert run_events(nh, again.run_id) == []
    # The next poll, on the same files, commits nothing either.
    quiet = live.run_live(nh, nhdb.serve(files, "b"), store, now=nhdb.NOW)
    assert quiet is not None and quiet.counts["unchanged"] == 1
    assert run_events(nh, quiet.run_id) == []


def test_fill_casts_needs_a_finished_backfill(nh: Any, store: LocalRawStore) -> None:
    with pytest.raises(RuntimeError, match="first backfill"):
        fill.run_fill(nh, store, dry_run=True)


def test_the_live_runner_now_stores_one_named_vote(nh: Any, store: LocalRawStore) -> None:
    files = nhdb.dump(bills=BILLS)
    first = live.run_live(nh, nhdb.serve(files, "a"), store, now=nhdb.NOW)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert castless(nh) == LEFT
    assert load_cursor(nh, SOURCE, NH).value["backfill_open"] is False


def test_the_command_line_takes_only_a_dry_run() -> None:
    assert live.main(["--fill-casts", "extra"]) == 2
    assert live.main(["--fill-casts", "--dry-run", "extra"]) == 2


@pytest.fixture
def nh(conn: Any) -> Any:
    return nhdb.nh.__wrapped__(conn)  # type: ignore[attr-defined]
