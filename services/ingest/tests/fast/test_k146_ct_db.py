"""K-146: the Connecticut fast adapter against a scratch database (decision 0259).

The files were recorded once from `ftp.cga.ct.gov` (tests/fixtures/ct_cga). To keep each run
short, the tests serve five of the recorded bills: each CSV keeps its header and those bills' rows,
as the CGA wrote them. The "before" files are the same files with HB 5467's rows from May 6, 2026
on taken out, and without that day's Senate roll call: the bill as it stood the morning the Senate
passed it. The CGA keeps no history of its files, so the pair is made from the recording. No test
calls the live server (rule 14).

Checked here: a first run is a silent backfill that also stores the roll calls; an hour with no
change stores nothing; the same files twice write no events; a before and after pair writes
exactly the expected events; a file caught mid-write removes nothing; and a roll call whose bill
is not stored yet waits for it.
"""

from __future__ import annotations

import csv
import gzip
import io
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ct_cga.live import run_live
from kestrel_ingest.adapters.ct_cga.parse import CT, DATA_FILES, SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import FtpClient
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import kit
from fast.kit import FakeFtp

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "ct_cga"
EASTERN = ZoneInfo("America/New_York")
BILLS = {"HB05467", "SB00083", "SJ00011", "SJ00018", "HB05001"}
STAMP = "20260505180000"
NEXT_HOUR = "20260505190000"
MAY5 = datetime(2026, 5, 5, 14, 5, tzinfo=EASTERN)
JUNE2 = datetime(2026, 6, 2, 20, 5, tzinfo=EASTERN)
SENATE_411 = "/2026/vote/s/pdf/2026SV-00411-R00HB05467-SV.PDF"


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def subset(name: str, bills: set[str], drop: Any = None) -> bytes:
    """The recorded CSV with only `bills`' rows (and every row of a file with no bill column),
    minus rows `drop` names."""
    text = body(name).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    out = io.StringIO(newline="")
    writer = csv.DictWriter(
        out, fieldnames=reader.fieldnames or [], quoting=csv.QUOTE_ALL, lineterminator="\r\n"
    )
    writer.writeheader()
    for row in reader:
        if "bill_num" in row and row["bill_num"] not in bills:
            continue
        if drop is not None and drop(row):
            continue
        writer.writerow(row)
    return ("﻿" + out.getvalue()).encode()


def after_may5(row: dict[str, str]) -> bool:
    return row["bill_num"] == "HB05467" and row["act_date"][:10] >= "2026-05-06"


def files(
    *,
    stamp: str = STAMP,
    bills: set[str] = BILLS,
    before: bool = False,
    history: bytes | None = None,
) -> FakeFtp:
    served: dict[str, tuple[bytes, str]] = {}
    for name in DATA_FILES:
        drop = after_may5 if before and name == "bill_history.csv" else None
        data = subset(name, bills, drop)
        if name == "bill_history.csv" and history is not None:
            data = history
        served[f"/pub/data/{name}"] = (data, stamp)
    for kind in ("tob-h", "tob-s"):
        for path in body(f"{kind}.txt").decode().split():
            if any(b in path.replace("-", "") for b in bills):
                served[path] = (b"%PDF", stamp)
    for pdf in sorted((FIXTURES / "votes").glob("*.gz")):
        name = pdf.name[:-3]
        path = f"/2026/vote/{name[4].lower()}/pdf/{name}"
        if before and path == SENATE_411:
            continue
        served[path] = (gzip.decompress(pdf.read_bytes()), stamp)
    return FakeFtp(served)


def client(fake: FakeFtp) -> FtpClient:
    return FtpClient(
        "Kestrel/test (+https://k.example/bot; bot@k.example)", 0, connect=fake.connect
    )


def session_2026(conn: Any) -> None:
    ensure_state(conn, "ct")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-02-04', '2026-05-06') on conflict do nothing",
        (CT,),
    )
    conn.commit()


def raw_rows(conn: Any, run_id: int) -> int:
    return kit.count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)


def votes(conn: Any) -> int:
    return kit.count(conn, "select count(*) from core.votes where removed_at is null")


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    first = run_live(conn, client(files()), store, now=MAY5)
    kit.assert_silent_backfill(conn, first)
    assert first is not None
    assert first.counts["changed"] == 5 and first.counts["votes"] == 8
    assert votes(conn) == 8
    # Raw first (rule 3): five CSVs, two text listings, the fiscal note listing (K-478; empty in
    # this recording), and each roll call PDF.
    assert raw_rows(conn, first.run_id) == 5 + 2 + 1 + 8
    assert kit.count(conn, "select count(*) from core.bill_events") == 0
    assert load_cursor(conn, SOURCE, CT).value["vote_queue"] == {}


def test_an_hour_with_no_change_stores_nothing(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    run_live(conn, client(files()), store, now=MAY5)
    # Same stamps: one MDTM per file, no transfer.
    fake = files()
    same = run_live(conn, client(fake), store, now=MAY5.replace(minute=15))
    kit.assert_idempotent(conn, same)
    assert same is not None and same.counts["unchanged_files"] == 1
    assert raw_rows(conn, same.run_id) == 0
    assert not any(c.startswith("RETR /pub") for c in fake.commands)
    # The CGA rewrites every file on the hour with the same bytes: read, not stored (rule 4).
    rewritten = run_live(conn, client(files(stamp=NEXT_HOUR)), store, now=MAY5.replace(hour=15))
    kit.assert_idempotent(conn, rewritten)
    assert rewritten is not None and raw_rows(conn, rewritten.run_id) == 0
    assert load_cursor(conn, SOURCE, CT).value["stamps"]["bill_info.csv"] == NEXT_HOUR


def test_the_same_files_twice_write_no_new_events(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    run_live(conn, client(files()), store, now=MAY5)
    # The cursor forgets every bill and file it held, so every bill is committed again from
    # the same bytes.
    value = load_cursor(conn, SOURCE, CT).value
    save_cursor(conn, SOURCE, CT, Cursor({**value, "bills": {}, "shas": {}, "stamps": {}}))
    again = run_live(conn, client(files()), store, now=MAY5.replace(hour=15))
    kit.assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged"] == 5


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    session_2026(conn)
    kit.assert_silent_backfill(conn, run_live(conn, client(files(before=True)), store, now=MAY5))
    assert votes(conn) == 7
    after = run_live(conn, client(files(stamp=NEXT_HOUR)), store, now=JUNE2)
    kit.assert_changes(conn, after, EXPECTED_AFTER)
    assert votes(conn) == 8
    cur = conn.cursor()
    cur.execute(
        "select stage, last_action_on from core.bills where bill_type = 'HB' and base_number = 5467"
    )
    assert tuple(cur.fetchone()) == ("enacted", date(2026, 6, 2))
    conn.commit()


# HB 5467 from May 6 on: the Senate adopts the House amendment and passes the bill, the House
# concurs (as the CGA lists it), the Public Act number, transmittal to the Secretary of the
# State and the Governor, and the signature; its three stage changes (passed both, to the
# Governor, enacted) and the enactment itself; and the Senate's roll call 411.
EXPECTED_AFTER = [
    *[("HB 5467", "action.added")] * 7,
    ("HB 5467", "bill.enacted"),
    ("HB 5467", "stage.changed"),
    ("HB 5467", "stage.changed"),
    ("HB 5467", "stage.changed"),
    ("HB 5467", "vote.recorded"),
]


def test_a_file_caught_mid_write_removes_nothing(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    run_live(conn, client(files()), store, now=MAY5)
    full = subset("bill_history.csv", BILLS)
    half = full[: len(full) // 2].rsplit(b"\r\n", 1)[0] + b"\r\n"
    cut = run_live(
        conn, client(files(stamp=NEXT_HOUR, history=half)), store, now=MAY5.replace(hour=15)
    )
    assert cut is not None and cut.status == "partial"
    assert "mid-write" in cut.errors[0]["error"]
    assert kit.run_events(conn, cut.run_id) == []
    assert (
        kit.count(conn, "select count(*) from core.bill_actions where removed_at is not null") == 0
    )
    # The next start reads the whole file again and finds nothing new.
    whole = run_live(
        conn, client(files(stamp=NEXT_HOUR)), store, now=MAY5.replace(hour=15, minute=15)
    )
    kit.assert_idempotent(conn, whole)


def test_a_roll_call_waits_for_its_bill(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    first = run_live(conn, client(files(bills=BILLS - {"SJ00018"})), store, now=MAY5)
    assert first is not None and first.status == "succeeded"
    assert first.counts["votes_waiting"] == 1 and votes(conn) == 7
    queue = load_cursor(conn, SOURCE, CT).value["vote_queue"]
    assert queue == {"/2026/vote/h/pdf/2026HV-00003-R00SJ00018-HV.PDF": 1}
    later = run_live(conn, client(files(stamp=NEXT_HOUR)), store, now=MAY5.replace(hour=15))
    assert later is not None and later.counts["votes"] == 1 and votes(conn) == 8
    # SJ 18 is new to core, so it is announced; its roll call was taken before the backfill
    # and records no event.
    events = kit.run_events(conn, later.run_id)
    assert ("SJ 18", "bill.introduced") in events
    assert {bill for bill, _ in events} == {"SJ 18"}
    assert ("SJ 18", "vote.recorded") not in events


def test_out_of_session_the_runner_reads_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    session_2026(conn)
    summer = datetime(2026, 7, 1, 9, 5, tzinfo=EASTERN)
    assert run_live(conn, client(files()), store, now=summer) is not None
    assert run_live(conn, client(files()), store, now=summer.replace(minute=15)) is None
    assert run_live(conn, client(files()), store, now=summer.replace(day=2)) is not None
