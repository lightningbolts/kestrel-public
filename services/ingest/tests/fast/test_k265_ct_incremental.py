"""K-265: a Connecticut run fetches only new or changed files (decision 0344).

The files are the K-146 recording (tests/fixtures/ct_cga), served by the same fake FTP server as
`test_k146_ct_db.py`. No test calls the live server (rule 14).

Checked here: a run with nothing new sends only the five MDTMs and the two vote folder listings;
an hourly rewrite with the same bytes reads only the files whose time moved; a new roll call PDF
is the one file fetched, and it is written; and a roll call whose counts failed is checked again
once a day, by MDTM, and written again when its PDF is corrected.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.ct_cga import live
from kestrel_ingest.adapters.ct_cga.parse import CT, SOURCE
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import kit
from fast.kit import FakeFtp
from fast.test_k146_ct_db import (
    MAY5,
    NEXT_HOUR,
    SENATE_411,
    STAMP,
    client,
    files,
    raw_rows,
    session_2026,
    votes,
)

LISTING_ONLY = [
    "MDTM /pub/data/bill_info.csv",
    "MDTM /pub/data/bill_history.csv",
    "MDTM /pub/data/committee.csv",
    "MDTM /pub/data/introducer.csv",
    "MDTM /pub/data/LegislatorDatabase.csv",
    "NLST /2026/vote/h/pdf",
    "NLST /2026/vote/s/pdf",
]


def sent(fake: FakeFtp) -> list[str]:
    """The FTP commands a run sent, less the login's own (CLNT) and QUIT."""
    return [c for c in fake.commands if not c.startswith(("CLNT", "QUIT"))]


def test_a_run_with_nothing_new_sends_only_the_listing_commands(
    conn: Any, store: LocalRawStore
) -> None:
    session_2026(conn)
    run_live(conn, files(), store, MAY5)
    fake = files()
    same = run_live(conn, fake, store, MAY5.replace(minute=15))
    kit.assert_idempotent(conn, same)
    assert sent(fake) == LISTING_ONLY
    assert same is not None and same.counts["requests"] == 7
    assert raw_rows(conn, same.run_id) == 0


def test_an_hourly_rewrite_reads_only_the_files_whose_time_moved(
    conn: Any, store: LocalRawStore
) -> None:
    session_2026(conn)
    run_live(conn, files(), store, MAY5)
    fake = files(stamp=NEXT_HOUR)
    roster = "/pub/data/LegislatorDatabase.csv"
    fake.files[roster] = (fake.files[roster][0], STAMP)  # type: ignore[index]
    rewritten = run_live(conn, fake, store, MAY5.replace(hour=15))
    kit.assert_idempotent(conn, rewritten)
    assert rewritten is not None and raw_rows(conn, rewritten.run_id) == 0
    commands = sent(fake)
    # Four moved files read (MDTM and RETR), the roster's MDTM only, the two bill text listings
    # and the fiscal note listing (K-478) to compare, and the two vote listings. The roster is
    # not read: no bytes changed.
    assert f"RETR {roster}" not in commands
    assert len(commands) == 4 * 2 + 1 + 3 + 2
    assert rewritten.counts["unchanged_files"] == 1
    assert load_cursor(conn, SOURCE, CT).value["stamps"]["bill_info.csv"] == NEXT_HOUR


def test_a_new_roll_call_file_is_fetched_and_written(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    kit.assert_silent_backfill(conn, run_live(conn, files(before=True), store, MAY5))
    assert votes(conn) == 7
    # The CGA posts Senate roll call 411; the bill files have not moved.
    fake = files(before=True)
    fake.files[SENATE_411] = files().files[SENATE_411]  # type: ignore[index]
    later = run_live(conn, fake, store, MAY5.replace(minute=15))
    assert sent(fake) == [*LISTING_ONLY, f"RETR {SENATE_411}"]
    assert later is not None and later.counts["votes"] == 1 and later.counts["requests"] == 8
    assert votes(conn) == 8
    assert raw_rows(conn, later.run_id) == 1  # the PDF, stored raw before it is parsed (rule 3)
    assert kit.run_events(conn, later.run_id) == [("HB 5467", "vote.recorded")]


def drop_one_cast(target: str) -> Any:
    """The real parser, less one cast of `target`'s roll call: its casts no longer add up."""
    real = live.parse_roll_call

    def parse(text: str, vf: Any) -> Any:
        rc = real(text, vf)
        return dataclasses.replace(rc, casts=rc.casts[1:]) if vf.path == target else rc

    return parse


def counts_match(conn: Any) -> bool:
    cur = conn.cursor()
    cur.execute(
        "select v.counts_match from core.votes v join ingest.raw_objects r"
        " on r.id = v.raw_object_id where r.url like %s and v.removed_at is null",
        (f"%{SENATE_411}",),
    )
    (value,) = cur.fetchone()
    conn.commit()
    return bool(value)


def test_a_roll_call_whose_counts_failed_is_checked_again_once_a_day(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_2026(conn)
    monkeypatch.setattr(live, "parse_roll_call", drop_one_cast(SENATE_411))
    first = run_live(conn, files(), store, MAY5)
    assert first is not None and first.counts["count_failed"] == 1
    assert not counts_match(conn)
    assert set(load_cursor(conn, SOURCE, CT).value["vote_recheck"]) == {SENATE_411}
    monkeypatch.undo()

    # Within the day: not checked again.
    fake = files()
    soon = run_live(conn, fake, store, MAY5.replace(minute=15))
    assert soon is not None and sent(fake) == LISTING_ONLY

    # A cursor from before K-265 has no rotation: it is read from core.votes.
    value = load_cursor(conn, SOURCE, CT).value
    value.pop("vote_recheck")
    save_cursor(conn, SOURCE, CT, Cursor(value))

    # A day on: the first check reads the PDF (no MDTM time known yet). Same bytes: not stored.
    day2 = MAY5 + timedelta(days=1, minutes=5)
    fake = files()
    again = run_live(conn, fake, store, day2)
    assert again is not None and again.counts["votes_rechecked"] == 1
    assert sent(fake)[-2:] == [f"MDTM {SENATE_411}", f"RETR {SENATE_411}"]
    assert raw_rows(conn, again.run_id) == 0
    kit.assert_idempotent(conn, again)

    # The next day: the MDTM has not moved, one command.
    day3 = day2 + timedelta(days=1, minutes=5)
    fake = files()
    third = run_live(conn, fake, store, day3)
    assert third is not None and sent(fake)[-1] == f"MDTM {SENATE_411}"
    assert f"RETR {SENATE_411}" not in sent(fake)

    # The CGA corrects the PDF: it is stored, written with every cast, and leaves the rotation.
    day4 = day3 + timedelta(days=1, minutes=5)
    fake = files()
    pdf, _ = fake.files[SENATE_411]
    fake.files[SENATE_411] = (pdf + b"\n", NEXT_HOUR)  # type: ignore[index]
    fixed = run_live(conn, fake, store, day4)
    assert fixed is not None and fixed.counts["votes_reread"] == 1
    assert raw_rows(conn, fixed.run_id) == 1
    assert counts_match(conn)
    assert load_cursor(conn, SOURCE, CT).value["vote_recheck"] == {}


def run_live(conn: Any, fake: FakeFtp, store: LocalRawStore, now: Any) -> Any:
    return live.run_live(conn, client(fake), store, now=now)
