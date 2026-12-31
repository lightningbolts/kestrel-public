"""K-154 Illinois fast adapter against a scratch database (decisions 0149, 0150 and 0188).

Every response is replayed from tests/fixtures/il_ilga, recorded once from ilga.gov and
ftp.ilga.gov on 2026-11-27 (manifest.json holds each file's ETag and Last-Modified). The Open
States rows of HB 1016 are the recorded tests/fixtures/openstates/il_104th_sponsors.json. No test
calls a live source (rule 14).

Checked here: a first run is a silent baseline (no events, no deliveries, no bill); a report
rebuilt with new rows writes exactly those bills' events; the same report and pages again write
nothing; the first write of a bill Open States holds takes it over and announces only the
actions of the day its change was seen; and Open States' copy committed after the takeover
writes nothing.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.il_ilga import live, parse
from kestrel_ingest.adapters.il_ilga.live import State, run_live
from kestrel_ingest.adapters.il_ilga.parse import IL, SOURCE
from kestrel_ingest.openstates.backfill import DumpManifest, backfill_state, ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import read_groups, read_orgs, read_session
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from wa_wslws.conftest import HOST, connect

from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
IL_DIR = FIXTURES / "il_ilga"
OS_DIR = FIXTURES / "openstates"
MANIFEST = json.loads((IL_DIR / "manifest.json").read_text())
GA = parse.Assembly(104, 18, 114)
TUE_MORNING = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)  # 9 AM Central
# 11:10 PM Central: 10 minutes after the Tuesday report's Last-Modified (05:00:06 UTC)
TUE_NIGHT = datetime(2026, 11, 25, 5, 10, tzinfo=UTC)
OS_DUMP = DumpManifest(
    url="https://data.openstates.org/postgres/monthly/2026-11-public.pgdump",
    sha256="00" * 32,
    bytes=1,
    object_key="openstates/postgres/2026-11-public.pgdump",
    fetched_at="2026-11-19T00:00:00+00:00",
)


# --- fixtures ------------------------------------------------------------------------------------


def body(name: str) -> bytes:
    return gzip.decompress((IL_DIR / f"{name}.gz").read_bytes())


def recorded(name: str, *, as_url: str | None = None) -> tuple[str, Recorded]:
    m = MANIFEST[name]
    media = str(m["media_type"] or "application/octet-stream")
    return as_url or str(m["url"]), Recorded(body(name), media, m["etag"], m["last_modified"])


def site(*, tuesday: str, bills: tuple[str, ...] = ()) -> ReplayHttp:
    """The site as it stood: `tuesday` is the fixture served as Tuesday's report (Thursday's
    empty one plays Tuesday morning, before any action was taken)."""
    routes = dict(
        [
            recorded("legislation.html"),
            recorded("report-Monday.pdf"),
            recorded(tuesday, as_url=parse.report_url("Tuesday")),
            recorded("xml-listing.html"),
            *(recorded(f"text-listing-{t}.html") for t in parse.TYPES),
            *(recorded(f"status-{c}.html") for c in bills),
        ]
    )
    return ReplayHttp(routes)


def deliveries(db: str) -> int:
    """As the local superuser: the normalizer's role cannot read `app` (rule 2)."""
    admin = pg8000.dbapi.connect(host=HOST, database=db, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


def cursor(conn: Any) -> State:
    return State.load(load_cursor(conn, SOURCE, IL).value)


def bills(conn: Any) -> list[str]:
    cur = conn.cursor()
    cur.execute(
        "select bill_type || ' ' || base_number from core.bills where jurisdiction_id = %s"
        " order by 1",
        (IL,),
    )
    out = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def ok(result: Any) -> Any:
    assert result is not None and result.status == "succeeded", result and result.errors
    return result


# --- the baseline, change detection, idempotency -------------------------------------------------


def test_first_run_is_a_silent_baseline(scratch_db: str, conn: Any, store: LocalRawStore) -> None:
    http = site(tuesday="report-Thursday.pdf")
    result = ok(run_live(conn, http, store, now=TUE_MORNING))
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    assert deliveries(scratch_db) == 0
    assert bills(conn) == []  # each bill moves to this adapter the first time it changes
    state = cursor(conn)
    assert state.ga == {"number": 104, "ga_id": 18, "session_id": 114}
    assert sorted(state.seen) == sorted(
        r.bill.code for r in parse.report(body("report-Monday.pdf")).rows
    )
    assert state.queue == {} and state.xml_todo == {}
    assert len(state.xml) == 12194  # every bill file; appointments (AM) and the like are not
    assert state.versions["HB"]["1016"] == ["", "ham001"]
    assert state.full_on == "2026-11-24"
    # Everything read is stored raw first (rule 3): /Legislation, two reports, 9 listings.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 12
    assert result.counts["report_rows"] == 9


def test_a_rebuilt_report_announces_its_bills_once(conn: Any, store: LocalRawStore) -> None:
    ok(run_live(conn, site(tuesday="report-Thursday.pdf"), store, now=TUE_MORNING))

    http = site(tuesday="report-Tuesday.pdf", bills=("HR1107", "HR1108"))
    result = ok(run_live(conn, http, store, now=TUE_NIGHT))
    assert run_kind(conn, result.run_id) == "live"
    # Each new resolution, once: its filing, its introduction, its sponsor, its text.
    assert run_events(conn, result.run_id) == [
        (code, kind)
        for code in ("HR 1107", "HR 1108")
        for kind in ("action.added", "bill.introduced", "sponsor.changed", "version.added")
    ]
    assert result.counts["reports_unchanged"] == 1  # Monday's answered 304
    assert parse.legislation_url() not in http.urls  # the full check ran this morning
    state = cursor(conn)
    assert state.queue == {}
    assert sorted(state.held) == ["HR1107", "HR1108"]
    assert bills(conn) == ["HR 1107", "HR 1108"]

    # The same reports again: two 304s and no request for any page.
    again = ok(run_live(conn, http, store, now=TUE_NIGHT.replace(minute=25)))
    assert run_events(conn, again.run_id) == []
    assert again.counts["reports_unchanged"] == 2

    # The same pages again (as a forced re-read would): nothing new.
    state = cursor(conn)
    for code in ("HR1107", "HR1108"):
        state.enqueue(code, datetime(2026, 11, 24).date())
    save_cursor(conn, SOURCE, IL, state.cursor())
    third = ok(run_live(conn, http, store, now=TUE_NIGHT.replace(minute=40)))
    assert third.counts["bills"] == 2
    assert run_events(conn, third.run_id) == []


def test_a_new_general_assembly_starts_over(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "MAX_XML", 0)  # reads no file and no page: only the reset
    monkeypatch.setattr(live, "MAX_PAGES", 0)
    ok(run_live(conn, site(tuesday="report-Thursday.pdf"), store, now=TUE_MORNING))
    state = cursor(conn)
    state.ga = {"number": 103, "ga_id": 17, "session_id": 112}
    state.held = {"HB1": "x"}
    state.full_on = "2026-11-23"
    save_cursor(conn, SOURCE, IL, state.cursor())
    ok(run_live(conn, site(tuesday="report-Thursday.pdf"), store, now=TUE_NIGHT))
    state = cursor(conn)
    assert state.ga["number"] == 104 and state.held == {}
    # Every file and report row is the new assembly's, so each is to be read.
    assert len(state.xml_todo) == 12194
    assert sorted(state.queue) == sorted(state.seen)


# --- the takeover from Open States ---------------------------------------------------------------

MARCH_27 = "2026-03-27"


def os_tables(db: str, *, without_day: str | None) -> dict[str, list[dict[str, Any]]]:
    """Load the recorded Open States rows into the scratch database's `os` schema, as the
    Open States runner would (rule 2: only it writes `os`; here the test plays it). With
    `without_day`, HB 1016's actions of that day are left out, as Open States held the bill
    before that day's scrape."""
    tables: dict[str, list[dict[str, Any]]] = json.loads(
        (OS_DIR / "il_104th_sponsors.json").read_text()
    )
    hb1016 = next(b["id"] for b in tables["opencivicdata_bill"] if b["identifier"] == "HB 1016")
    if without_day:
        tables["opencivicdata_billaction"] = [
            a
            for a in tables["opencivicdata_billaction"]
            if not (a["bill_id"] == hb1016 and a["date"] == without_day)
        ]
    owner = pg8000.dbapi.connect(host=HOST, database=db, user="kestrel", password="kestrel")
    try:
        cur = owner.cursor()
        cur.execute("select to_regclass('os.opencivicdata_bill') is not null")
        if not cur.fetchone()[0]:
            cur.execute((OS_DIR / "os_tables.sql").read_text())
        for table in tables:
            cur.execute(f"delete from os.{table}")
        for table, records in tables.items():
            cur.execute(
                f"insert into os.{table} select * from"
                f" json_populate_recordset(null::os.{table}, %s::json)",
                (json.dumps(records),),
            )
        owner.commit()
    finally:
        owner.close()
    return tables


def open_states_backfill(db: str, conn: Any) -> None:
    ensure_jurisdiction(conn, JURISDICTIONS["il"], {})
    conn.commit()
    source, target = connect(db), connect(db)
    try:
        backfill_state(source, target, JURISDICTIONS["il"], OS_DUMP, "test")
    finally:
        source.close()
        target.close()


def queued(conn: Any, code: str, on: str) -> None:
    """A cursor from the morning's baseline with `code` queued, as a report row or the nightly
    XML check would leave it, and both reports' validators current (they answer 304)."""
    state = State(
        ga={"number": 104, "ga_id": 18, "session_id": 114},
        validators={
            parse.report_url(day): {
                "etag": str(MANIFEST[f"report-{day}.pdf"]["etag"]),
                "last_modified": str(MANIFEST[f"report-{day}.pdf"]["last_modified"]),
            }
            for day in ("Monday", "Tuesday")
        },
        queue={code: {"on": on, "attempts": 0}},
        versions={
            t: {
                str(n): s
                for n, s in parse.text_versions(
                    GA, t, list(parse.listing(body(f"text-listing-{t}.html")))
                ).items()
            }
            for t in parse.TYPES
        },  # fmt: skip
        full_on="2026-11-24",
        checked_at="2026-11-23T15:00:00+00:00",
    )
    save_cursor(conn, SOURCE, IL, state.cursor())


def bill_rows(conn: Any, identifier: str) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute(
        "select b.id from core.bills b where b.jurisdiction_id = %s and b.identifier = %s",
        (IL, identifier),
    )
    (bill_id,) = cur.fetchone()
    out: dict[str, Any] = {}
    for name, sql in {
        "actions": "select count(*) from core.bill_actions where bill_id = %s",
        "versions": "select count(*) from core.bill_versions where bill_id = %s",
        "sponsors": "select count(*) from core.bill_sponsors where bill_id = %s",
        "sources": "select array_agg(source order by source) from core.bill_source_ids"
        " where bill_id = %s",
    }.items():
        cur.execute(sql, (bill_id,))
        out[name] = cur.fetchone()[0]
    conn.commit()
    return out


def test_takeover_announces_only_the_day_it_changed(
    scratch_db: str, conn: Any, store: LocalRawStore
) -> None:
    os_tables(scratch_db, without_day=MARCH_27)
    open_states_backfill(scratch_db, conn)
    before = bill_rows(conn, "HB 1016")
    assert before["sources"] == ["openstates"]
    queued(conn, "HB1016", MARCH_27)

    http = site(tuesday="report-Tuesday.pdf", bills=("HB1016",))
    result = ok(run_live(conn, http, store, now=TUE_MORNING))
    assert run_kind(conn, result.run_id) == "live"
    # Only March 27's two actions are news; versions and sponsors matched Open States' rows.
    assert run_events(conn, result.run_id) == [
        ("HB 1016", "action.added"),
        ("HB 1016", "action.added"),
    ]
    after = bill_rows(conn, "HB 1016")
    assert after["sources"] == ["il-ilga", "openstates"]
    assert after["actions"] == before["actions"] + 2
    assert after["versions"] == before["versions"]
    assert after["sponsors"] == before["sponsors"]
    assert cursor(conn).held.keys() == {"HB1016"}

    # Open States' own copy, now with March 27, committed live after the takeover: nothing new.
    tables = os_tables(scratch_db, without_day=None)
    assert any(a["date"] == MARCH_27 for a in tables["opencivicdata_billaction"])
    orgs = read_orgs(conn, IL)
    reads = [
        read_session(conn, JURISDICTIONS["il"], orgs, g)
        for g in read_groups(conn, JURISDICTIONS["il"])
    ]
    conn.rollback()
    (snap,) = [s for r in reads for s in r.bills if s.identifier == "HB 1016"]
    run_id = start_run(conn, "openstates", IL, "live")
    conn.commit()
    commit_snapshot(conn, snap, run_id=run_id, run_kind="live", raw_object_id=None,
                    timezone=parse.TZ)  # fmt: skip
    finish_run(conn, run_id, "succeeded", {}, [])
    assert run_events(conn, run_id) == []
    assert bill_rows(conn, "HB 1016")["actions"] == after["actions"]
