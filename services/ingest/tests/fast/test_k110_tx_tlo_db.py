"""K-110 Texas Legislature Online runner against a scratch database (decision 0230).

The files were recorded once from `ftp.legis.state.tx.us` (tests/fixtures/tx_tlo) and are served
here by the kit's in-memory FTP server through the real `FtpClient`. No test calls the TLC.

The 89th Legislature's first called session (891) ended on August 15, 2025, and its lists still
hold that day: `history.xml` (2:00 AM, the bills that changed on August 14) and
`history_periodic.xml` (the 10:00 AM batch: HB 164, HB 309, HB 84, HJR 20, SR 93, SR 95, SR 96).
The TLC keeps no history of a bill file, so the morning before that batch is made from the
recorded files inside the tests: the periodic list empty (`<bills />`, as on a quiet day), HB 309
not yet filed, and SR 95 and SR 96 without their August 15 actions.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.tx_tlo import live
from kestrel_ingest.adapters.tx_tlo.live import TexasAdapter, bill_ref, run_live
from kestrel_ingest.adapters.tx_tlo.parse import SOURCE, TX, TZ, parse_bill
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import FtpClient
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run, store_raw

from fast.kit import (
    FakeFtp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tx_tlo"
UA = "Kestrel/test (+https://k.example/bot; bot@k.example)"
MORNING = datetime(2025, 8, 15, 14, 30, tzinfo=UTC)  # 9:30 AM Central, before the 10 AM batch
LATER = datetime(2025, 8, 15, 15, 30, tzinfo=UTC)  # 10:30 AM Central
EMPTY = b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?><bills />'


# --- fixtures ------------------------------------------------------------------------------------


def recorded(session: str) -> dict[str, tuple[bytes, str]]:
    """Every recorded file of a session by its FTP path, with its MDTM time."""
    stamps = json.loads((FIXTURES / session / "stamps.json").read_text())
    return {
        s["path"]: (gzip.decompress((FIXTURES / session / f"{name}.gz").read_bytes()), s["mdtm"])
        for name, s in stamps.items()
    }


def path_of(files: dict[str, tuple[bytes, str]], bill_id: str) -> str:
    return next(p for p in files if p.endswith(f"/{bill_id}.xml"))


def cut(body: bytes, before: str) -> bytes:
    """A bill file without its actions dated `before` (M/D/YYYY) or later."""
    text = body.decode("utf-8")
    month, day, year = (int(x) for x in before.split("/"))
    limit = date(year, month, day)

    def keep(m: re.Match[str]) -> str:
        mm, dd, yy = (int(x) for x in m["date"].split("/"))
        return m[0] if date(yy, mm, dd) < limit else ""

    text = re.sub(r"<action><actionNumber>.*?<date>(?P<date>[\d/]+)</date>.*?</action>", keep, text)
    return text.encode("utf-8")


def morning(files: dict[str, tuple[bytes, str]]) -> dict[str, tuple[bytes, str]]:
    """The 891 files at 9:30 AM on August 15, before the 10 AM batch."""
    out = dict(files)
    periodic = "/bills/891/billhistory/history_periodic.xml"
    out[periodic] = (EMPTY, "20250815070003")
    out.pop(path_of(files, "HB 309"))
    for bill_id in ("SR 95", "SR 96"):
        p = path_of(files, bill_id)
        out[p] = (cut(files[p][0], "8/15/2025"), files[p][1])
    return out


def client(fake: FakeFtp) -> FtpClient:
    return FtpClient(UA, 0, connect=fake.connect)


def seed(conn: Any) -> None:
    """Texas and its 89th Legislature sessions, as Open States names them."""
    ensure_state(conn, "tx")
    cur = conn.cursor()
    for identifier, name, kind, start, end in (
        ("89R", "89th Legislature (2025)", "regular", "2025-01-14", "2025-06-02"),
        (
            "891",
            "89th Legislature, 1st Called Session (2025)",
            "special",
            "2025-07-21",
            "2025-08-15",
        ),
    ):
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
            " on conflict do nothing",
            (TX, identifier, name, kind, start, end),
        )
    conn.commit()


@pytest.fixture
def tx(conn: Any) -> Any:
    seed(conn)
    return conn


def tx_bills(conn: Any) -> int:
    return count(conn, "select count(*) from core.bills where jurisdiction_id = %s", TX)


# --- the required four: backfill silence, idempotency, change detection -------------------------


def test_a_first_run_is_a_silent_backfill_of_the_watched_session(
    tx: Any, store: LocalRawStore
) -> None:
    fake = FakeFtp(morning(recorded("891")))
    result = run_live(tx, client(fake), store, now=MORNING)
    assert_silent_backfill(tx, result)
    assert result is not None
    assert tx_bills(tx) == 16  # every 891 file that morning; 89R ended in June and is not read
    # Every delivery comes from one event, so no events means no deliveries (rule 5).
    state = load_cursor(tx, SOURCE, TX).value
    assert state["sessions"]["891"]["ready"] is True
    assert "backfill" not in state["sessions"]["891"]
    # The daily list's batch times are remembered, so its bills are not read a second time.
    assert state["sessions"]["891"]["seen"]["HB 305"] == "2025-08-15T02:00"
    # Raw first: the session folders (K-250), the two lists, the listing, and each bill file
    # (rule 3).
    raws = count(tx, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
    assert raws == 1 + 2 + 1 + 16
    # One login for the whole run, as anonymous with the rule 13 contact address.
    assert fake.login_args == ("anonymous", "bot@k.example")
    assert fake.commands.count("QUIT") == 1


def test_the_same_files_again_write_nothing(tx: Any, store: LocalRawStore) -> None:
    files = morning(recorded("891"))
    run_live(tx, client(FakeFtp(files)), store, now=MORNING)
    fake = FakeFtp(files)
    again = run_live(tx, client(fake), store, now=MORNING + timedelta(minutes=10))
    assert_idempotent(tx, again)
    assert again is not None and again.counts["lists_unchanged"] == 2
    assert not any(c.startswith("RETR") for c in fake.commands)  # two MDTMs, nothing fetched

    # A list rewritten with the same lines (a new MDTM) names nothing new: no bill is fetched.
    periodic = "/bills/891/billhistory/history_periodic.xml"
    files[periodic] = (EMPTY, "20250815140001")
    fake = FakeFtp(files)
    third = run_live(tx, client(fake), store, now=MORNING + timedelta(minutes=20))
    assert_idempotent(tx, third)
    assert [c for c in fake.commands if c.startswith("RETR")] == [f"RETR {periodic}"]


def test_the_ten_oclock_batch_writes_exactly_its_changes(tx: Any, store: LocalRawStore) -> None:
    files = recorded("891")
    run_live(tx, client(FakeFtp(morning(files))), store, now=MORNING)
    fake = FakeFtp(files)
    result = run_live(tx, client(fake), store, now=LATER)
    assert_changes(
        tx,
        result,
        [
            # HB 309 was filed at 10 AM: a new bill announces itself, its filing, its author,
            # and its introduced text.
            ("HB 309", "bill.introduced"),
            ("HB 309", "action.added"),
            ("HB 309", "sponsor.changed"),
            ("HB 309", "version.added"),
            # SR 95 and SR 96 were read and adopted: three actions and one stage change each.
            *[(sr, "action.added") for sr in ("SR 95", "SR 96") for _ in range(3)],
            ("SR 95", "stage.changed"),
            ("SR 96", "stage.changed"),
        ],
    )
    assert result is not None
    # Only the bills in the batch were read; HB 164, HB 84 and HJR 20 did not change.
    fetched = sorted(
        c.rsplit("/", 1)[1] for c in fake.commands if c.startswith("RETR /bills/891/billhistory/")
    )
    assert fetched == [
        "HB 164.xml", "HB 309.xml", "HB 84.xml", "HJR 20.xml",
        "SR 93.xml", "SR 95.xml", "SR 96.xml", "history_periodic.xml",
    ]  # fmt: skip
    assert result.counts["changed"] == 3
    assert result.counts["skipped"] == 1  # SR 93 is listed, but its file is gone
    stage = count(
        tx,
        "select count(*) from core.bills where jurisdiction_id = %s and stage = 'passed_origin'"
        " and identifier in ('SR 95', 'SR 96')",
        TX,
    )
    assert stage == 2
    # The next poll finds the same batch and reads nothing again.
    fake = FakeFtp(files)
    again = run_live(tx, client(fake), store, now=LATER + timedelta(minutes=10))
    assert_idempotent(tx, again)
    assert not any(c.startswith("RETR") for c in fake.commands)


def test_a_change_reaches_bill_events_within_the_hour(tx: Any, store: LocalRawStore) -> None:
    """In session every cron start polls (every 10 minutes), so a batch the TLC posts at 10:00
    is stored by the first start after it, well inside the 1-hour target."""
    files = recorded("891")
    run_live(tx, client(FakeFtp(morning(files))), store, now=MORNING)
    first_start = datetime(2025, 8, 15, 15, 3, tzinfo=UTC)  # 10:03 AM Central
    result = run_live(tx, client(FakeFtp(files)), store, now=first_start)
    assert result is not None and run_events(tx, result.run_id)
    posted = datetime(2025, 8, 15, 15, 0, 4, tzinfo=UTC)  # the list's MDTM, 10:00:04 AM Central
    assert first_start - posted < timedelta(hours=1)


# --- cadence, failures, and resuming ------------------------------------------------------------


def test_out_of_session_it_runs_at_its_idle_pace(tx: Any, store: LocalRawStore) -> None:
    files = recorded("891")
    after = datetime(2025, 8, 20, 15, 0, tzinfo=UTC)  # the session ended on August 15
    assert run_live(tx, client(FakeFtp(files)), store, now=after) is not None
    assert run_live(tx, client(FakeFtp(files)), store, now=after + timedelta(minutes=2)) is None
    later = after + timedelta(hours=24)
    assert run_live(tx, client(FakeFtp(files)), store, now=later) is not None


def test_a_stopped_backfill_resumes_where_it_stopped(
    tx: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = morning(recorded("891"))
    monkeypatch.setattr(live, "CHUNK", 5)
    real = live._Work.commit
    calls = {"n": 0}

    def stop_on_third(self: Any, refs: Any, kind: Any, *, quiet: bool) -> set[str]:
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("the worker stopped")
        return real(self, refs, kind, quiet=quiet)

    monkeypatch.setattr(live._Work, "commit", stop_on_third)
    with pytest.raises(RuntimeError):
        run_live(tx, client(FakeFtp(files)), store, now=MORNING)
    held = load_cursor(tx, SOURCE, TX).value["sessions"]["891"]["backfill"]
    assert held["done"] == 10 and tx_bills(tx) == 10

    monkeypatch.setattr(live._Work, "commit", real)
    fake = FakeFtp(files)
    result = run_live(tx, client(fake), store, now=MORNING + timedelta(minutes=10))
    assert result is not None and result.status == "succeeded"
    assert run_events(tx, result.run_id) == []  # still a backfill: silent
    assert tx_bills(tx) == 16
    bills_read = [c for c in fake.commands if c.startswith("RETR") and "/billhistory/" in c]
    assert len(bills_read) == 6  # only the six it had not reached; no lists, no listing again
    assert not any(c.startswith("NLST") for c in fake.commands)


def test_a_failing_bill_is_retried_and_the_run_is_partial(tx: Any, store: LocalRawStore) -> None:
    files = recorded("891")
    run_live(tx, client(FakeFtp(morning(files))), store, now=MORNING)
    broken = dict(files)
    p = path_of(files, "HB 309")
    broken[p] = (b"<billhistory", files[p][1])  # a truncated transfer
    result = run_live(tx, client(FakeFtp(broken)), store, now=LATER)
    assert result is not None and result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["891/HB 309"]
    assert load_cursor(tx, SOURCE, TX).value["retry"] == {
        "891/HB 309": {"attempts": 1, "quiet": False}
    }
    # The list has not changed since, but the next run reads HB 309 again and announces it.
    again = run_live(tx, client(FakeFtp(files)), store, now=LATER + timedelta(minutes=10))
    assert again is not None and again.status == "succeeded"
    assert ("HB 309", "bill.introduced") in run_events(tx, again.run_id)
    assert load_cursor(tx, SOURCE, TX).value["retry"] == {}


def test_a_list_cannot_send_the_runner_outside_the_session(tx: Any, store: LocalRawStore) -> None:
    files = morning(recorded("891"))
    run_live(tx, client(FakeFtp(files)), store, now=MORNING)
    periodic = "/bills/891/billhistory/history_periodic.xml"
    odd = (
        b'<?xml version="1.0" encoding="utf-8"?><bills>'
        b'<bill id="HB 2" path="/bills/89R/billhistory/house_bills/HB00001_HB00099/HB 2.xml"'
        b' timestamp="8/15/2025 10:00 AM" /></bills>'
    )
    files[periodic] = (odd, "20250815150004")
    fake = FakeFtp(files)
    result = run_live(tx, client(fake), store, now=LATER)
    assert result is not None and result.status == "partial"
    assert "odd path" in result.errors[0]["error"]
    assert not any("/89R/" in c for c in fake.commands)


# --- source precedence: taking over Open States's rows ------------------------------------------


def test_the_fast_adapter_takes_over_open_states_rows_without_alerts(
    tx: Any, store: LocalRawStore
) -> None:
    """Open States reads the same file and keeps the same action text, so its actions and
    version hash the same: the fast adapter adopts them, and announces nothing again."""
    files = recorded("89R")
    hb2 = files[path_of(files, "HB 2")][0]
    os_snap = parse_bill(hb2, "89R").model_copy(
        update={"source": "openstates", "source_key": "ocd-bill/tx-89r-hb2"}
    )
    run_id = start_run(tx, "openstates", TX, "backfill")
    part = RawPart("bill", "os://tx/89R/HB 2", datetime.now(UTC), 200, "application/json", hb2)
    ids = store_raw(tx, store, run_id, RawObject(RawRef("openstates", "89R/HB 2"), (part,)))
    commit_snapshot(
        tx, os_snap, run_id=run_id, run_kind="backfill", raw_object_id=ids["bill"], timezone=TZ
    )
    finish_run(tx, run_id, "succeeded", {}, [])
    actions = count(tx, "select count(*) from core.bill_actions")

    run_id = start_run(tx, SOURCE, TX, "live")
    result = run_refs(
        tx,
        TexasAdapter(live.TloFtp(client(FakeFtp(files)))),
        store,
        run_id,
        "live",
        [bill_ref("89R", "HB 2")],
        timezone=TZ,
    )
    finish_run(tx, run_id, "succeeded", dict(result.counts), result.errors)
    assert result.errors == [] and result.counts["changed"] == 1
    assert run_events(tx, run_id) == []
    assert count(tx, "select count(*) from core.bill_actions") == actions
    assert count(tx, "select count(*) from core.bill_versions where removed_at is null") == len(
        os_snap.versions
    )
    owners = count(
        tx,
        "select count(*) from core.bill_actions a join ingest.raw_objects r"
        " on r.id = a.raw_object_id where r.source = %s",
        SOURCE,
    )
    assert owners == actions  # every action is now the fast adapter's own
