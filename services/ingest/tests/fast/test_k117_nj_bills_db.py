"""K-117 New Jersey bills against a scratch database (decision 0234).

The "after" file is the legislature's `DB2026_TEXT.zip` as served at 06:02 UTC on 2026-11-27,
cut down to 41 bills (tests/fixtures/nj_njleg_bills). The "before" file is the same file with
the history rows of November 23, 2026 taken out, and the bills introduced that day left out,
which is how the file stood before that session day. No test calls the site (rule 14).

Checked here: the first run is a silent backfill; an unchanged file costs one 304 and writes
nothing; the same bytes under a new ETag write nothing; a before-and-after pair writes exactly
the expected events; the same payload twice writes no events; a bill that fails is retried and
written silently when it failed in the backfill; Open States' differently worded actions are
retired on the takeover, and Open States adds no actions afterwards.
"""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.nj_njleg import bills_live
from kestrel_ingest.adapters.nj_njleg.bills import NJ, SOURCE, text_zip_url
from kestrel_ingest.adapters.nj_njleg.bills_live import run_bills
from kestrel_ingest.adapters.nj_njleg.bills_record import _records
from kestrel_ingest.adapters.nj_njleg.parse import TZ, parse_bill
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot

from fast import kit
from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nj_njleg_bills"
URL = text_zip_url("222")
LAST_MODIFIED = "Fri, 27 Nov 2026 06:02:27 GMT"
NOW = datetime(2026, 11, 27, 6, 9, tzinfo=UTC)  # the cron start after the rebuild
DAY = "11/23/2026"


def after() -> bytes:
    return (FIXTURES / "DB2026_TEXT.zip").read_bytes()


def before() -> bytes:
    """The recorded file as it stood before November 23, 2026."""
    body = after()
    new_bills: set[tuple[str, str]] = set()
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        main = list(csv.DictReader(io.StringIO(z.read("MAINBILL.TXT").decode("cp1252"))))
        new_bills = {
            (r["BillType"].strip(), r["BillNumber"]) for r in main if r["IntroDate"].startswith(DAY)
        }
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as w:
            for info in z.infolist():
                records = _records(z.read(info).decode("cp1252"))
                header = next(csv.reader([records[0]]))
                kept = [records[0]]
                for record in records[1:]:
                    row = dict(zip(header, next(csv.reader(io.StringIO(record))), strict=True))
                    if (
                        "BillType" in row
                        and (row["BillType"].strip(), row["BillNumber"]) in new_bills
                    ):
                        continue
                    if info.filename == "BILLHIST.TXT" and row["DateAction"].startswith(DAY):
                        continue
                    kept.append(record)
                w.writestr(info, "".join(kept).encode("cp1252"))
    assert new_bills == {("S", "4866")}
    return out.getvalue()


# Each rebuild has its own ETag and Last-Modified, an hour apart.
REBUILT = {
    '"a"': LAST_MODIFIED,
    '"b"': "Fri, 27 Nov 2026 07:02:27 GMT",
    '"c"': "Fri, 27 Nov 2026 08:02:27 GMT",
}


def site(body: bytes, etag: str = '"a"') -> ReplayHttp:
    return ReplayHttp({URL: Recorded(body, "application/x-zip-compressed", etag, REBUILT[etag])})


def seed(conn: Any) -> None:
    ensure_state(conn, "nj")
    conn.commit()


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, now: datetime = NOW) -> Any:
    [result] = run_bills(conn, http, store, now=now)
    return result


def raw_count(conn: Any) -> int:
    return kit.count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def actions_of(conn: Any, bill: str, live_only: bool = True) -> list[str]:
    ref = parse_bill(bill)
    cur = conn.cursor()
    cur.execute(
        "select a.description from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " where b.bill_type = %s and b.base_number = %s"
        + (" and a.removed_at is null" if live_only else "")
        + " order by a.ordinal, a.description",
        (ref.bill_type, ref.number),
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


# --- tests ---------------------------------------------------------------------------------------


def test_the_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = run(conn, site(after()), store)
    kit.assert_silent_backfill(conn, result)
    assert result.counts["changed"] == 41 and result.counts["unknown_action_rows"] == 0
    assert kit.count(conn, "select count(*) from core.bills where jurisdiction_id = %s", NJ) == 41
    assert raw_count(conn) == 1
    assert kit.count(conn, "select count(*) from core.bill_events") == 0
    start = kit.count(
        conn,
        "select extract(day from start_date)::int from core.sessions"
        " where jurisdiction_id = %s and identifier = '222'",
        NJ,
    )
    assert start == 13  # January 13, 2026, the second Tuesday
    assert actions_of(conn, "A796")[-1] == "Approved P.L.2026, c.32."
    stage = kit.count(
        conn,
        "select count(*) from core.bills where bill_type = 'A' and base_number = 796"
        " and stage = 'enacted' and session_law_cite = 'P.L.2026, c.32'",
    )
    assert stage == 1


def test_an_unchanged_file_costs_one_304_and_writes_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, site(after()), store)
    http = site(after())
    result = run(conn, http, store)
    assert result.status == "succeeded" and kit.run_kind(conn, result.run_id) == "live"
    assert result.counts["files_unchanged"] == 1 and result.counts["requests"] == 1
    assert raw_count(conn) == 1 and kit.run_events(conn, result.run_id) == []


def test_the_same_bytes_under_a_new_etag_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, site(after()), store)
    result = run(conn, site(after(), etag='"b"'), store)
    assert result.counts["files_unchanged"] == 1
    assert raw_count(conn) == 1 and kit.run_events(conn, result.run_id) == []


def test_a_rebuild_that_changed_no_bill_table_writes_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    """The 07:02 rebuild of the same night, recorded too: new bytes and validators, and only
    LEGBIO (the member biographies, not read) changed."""
    seed(conn)
    run(conn, site(after()), store)
    rebuilt = (FIXTURES / "DB2026_TEXT.0702.zip").read_bytes()
    assert rebuilt != after()
    result = run(conn, site(rebuilt, etag='"b"'), store)
    assert result.counts["files_unchanged"] == 1 and result.counts["requests"] == 1
    assert raw_count(conn) == 1 and kit.run_events(conn, result.run_id) == []


def test_a_new_session_day_writes_exactly_its_events(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    kit.assert_silent_backfill(conn, run(conn, site(before()), store))
    result = run(conn, site(after(), etag='"b"'), store)
    kit.assert_changes(
        conn,
        result,
        [
            # Received in the Senate from the Assembly: a new action and a new stage each.
            ("A 1406", "action.added"),
            ("A 1406", "stage.changed"),
            ("A 3389", "action.added"),
            ("A 3389", "stage.changed"),
            ("A 425", "action.added"),
            ("A 425", "stage.changed"),
            # Introduced and referred that day, with its sponsors and its first text.
            ("S 4866", "action.added"),
            ("S 4866", "bill.introduced"),
            ("S 4866", "sponsor.changed"),
            ("S 4866", "stage.changed"),
            ("S 4866", "version.added"),
        ],
    )
    assert result.counts["changed"] == 4 and raw_count(conn) == 2
    assert actions_of(conn, "A1406")[-1] == (
        "Received in the Senate, Referred to Senate Judiciary Committee"
    )


def test_the_same_payload_twice_writes_no_events(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, site(before()), store)
    run(conn, site(after(), etag='"b"'), store)
    # The cursor forgets the file, as after a failed bill: the next run reads and parses it
    # again, and every bill's snapshot is the one already committed.
    cur = conn.cursor()
    cur.execute(
        "update ingest.cursors set cursor = cursor - 'validators'"
        " || jsonb_build_object('sessions', jsonb_build_object('222',"
        " (cursor->'sessions'->'222') - 'sha' - 'bills' || jsonb_build_object('backfilled',"
        " cursor->'sessions'->'222'->'backfilled')))"
        " where adapter = %s",
        (SOURCE,),
    )
    conn.commit()
    result = run(conn, site(after(), etag='"c"'), store)
    kit.assert_idempotent(conn, result)
    assert result.counts["unchanged"] == 41 and result.counts["changed"] == 0


def test_a_failed_bill_is_retried_and_stays_silent(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(conn)
    real = bills_live.commit_snapshot

    def flaky(c: Any, snap: BillSnapshot, **kw: Any) -> Any:
        if snap.source_key == "222/S4866":
            raise RuntimeError("database hiccup")
        return real(c, snap, **kw)

    monkeypatch.setattr(bills_live, "commit_snapshot", flaky)
    first = run(conn, site(after()), store)
    assert first.status == "partial" and first.errors[0]["ref"] == "222/S4866"
    monkeypatch.setattr(bills_live, "commit_snapshot", real)
    # The same file and ETag: the runner dropped the validators, so it reads the file again.
    retry = run(conn, site(after()), store)
    assert retry.status == "succeeded" and kit.run_kind(conn, retry.run_id) == "live"
    assert retry.counts["changed"] == 1 and kit.run_events(conn, retry.run_id) == []
    assert actions_of(conn, "S4866")
    # Once written, the next unchanged file costs a 304.
    assert run(conn, site(after()), store).counts["files_unchanged"] == 1


def _open_states_a425(conn: Any, store: LocalRawStore, extra: tuple[ActionSnap, ...] = ()) -> None:
    """A425 as Open States wrote it: its own words for the first two actions."""
    run_id = start_run(conn, "openstates", NJ, "backfill")
    part = RawPart("bill", "https://example.test/os/A425", NOW, 200, "application/json", b"{}")
    ids = store_raw(conn, store, run_id, RawObject(RawRef("openstates", "A425"), (part,)))
    snap = BillSnapshot(
        source="openstates",
        source_key="ocd-bill/a425",
        jurisdiction_id=NJ,
        session_identifier="222",
        bill_type="A",
        base_number=425,
        identifier="A 425",
        origin_chamber_id="nj-lower",
        title="An Open States title",
        actions=(
            ActionSnap(
                acted_on=date(2026, 1, 13),
                chamber_id="nj-lower",
                description="Introduced in the Assembly, Referred to Assembly Health Committee",
                classification=("introduction", "referral-committee"),
            ),
            ActionSnap(
                acted_on=date(2026, 5, 11),
                chamber_id="nj-lower",
                description="Reported out of Assembly Committee, 2nd Reading in Assembly",
                classification=("committee-passage",),
            ),
            *extra,
        ),
    )
    commit_snapshot(
        conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=ids["bill"], timezone=TZ
    )
    finish_run(conn, run_id, "succeeded", {}, [])


def test_open_states_actions_are_retired_on_the_takeover(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, site(before()), store)  # the backfill: every other bill
    bills_live.ensure_session(conn, "222")
    cur = conn.cursor()
    cur.execute(
        "delete from core.bills where bill_type = 'A' and base_number = 425"
    )  # A425 came from Open States first
    conn.commit()
    _open_states_a425(conn, store)
    result = run(conn, site(after(), etag='"b"'), store)
    assert result.status == "succeeded", result.errors
    events = [e for e in kit.run_events(conn, result.run_id) if e[0] == "A 425"]
    # Only the action after Open States' last one (May 11) is news; the rest were announced in
    # Open States' words already.
    texts = actions_of(conn, "A425")
    assert "Introduced in the Assembly, Referred to Assembly Health Committee" not in texts
    assert texts[0] == "Introduced, Referred to Assembly Health Committee"
    assert texts[-1] == (
        "Received in the Senate, Referred to Senate Health, Human Services and Senior Citizens"
        " Committee"
    )
    later = [t for t in texts]
    added = kit.count(
        conn,
        "select count(*) from core.bill_events e join core.event_keys k on k.id = e.event_id"
        " join core.bills b on b.id = e.bill_id where e.run_id = %s and k.type = 'action.added'"
        " and b.base_number = 425",
        result.run_id,
    )
    after_may = kit.count(
        conn,
        "select count(*) from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " where b.base_number = 425 and b.bill_type = 'A' and a.removed_at is null"
        " and a.acted_on > '2026-05-11'",
    )
    assert added == after_may and 0 < added < len(later)
    assert ("A 425", "bill.introduced") not in events
    # Open States runs again with a new action in its own words: it adds nothing.
    _open_states_a425(
        conn,
        store,
        (
            ActionSnap(
                acted_on=date(2026, 11, 23),
                chamber_id="nj-upper",
                description="Received in the Senate, Referred to Senate Health Committee",
                classification=("receipt", "referral-committee"),
            ),
        ),
    )
    assert actions_of(conn, "A425") == texts


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_cron_line_is_a_poller() -> None:
    """K-762 (decision 0726): the runner stays up an hour and probes the file every 15 seconds in
    session, so a rebuilt file (about 2 past the hour) is seen as soon as it lands. It takes no
    kc-slot slot. Out of session its idle pace is still hourly (decision 0461). The owner turned
    the line on when the jobs moved back to Kestrel-1 (decision 0388); test_k315_crontab.py
    checks which lines are on."""
    crontab = (Path(__file__).resolve().parents[4] / "infra" / "cron" / "crontab").read_text()
    [line] = [x for x in crontab.splitlines() if "nj_njleg.bills_live" in x]
    assert line.startswith("* * * * * flock -n /tmp/kestrel-nj-bills.lock ")
    assert "slot.sh" not in line
    assert "nj_njleg.bills_live --hours 1 >>" in line
