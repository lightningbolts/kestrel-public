# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""Alerts for new state lobbying filings (K-1098, decision 0948), on recorded fixtures only
(AGENTS.md rule 14), with rows added to them as a source would add a filing. No live source and no
real message."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.alerts import match, rule_match
from kestrel_ingest.backfill import db as backfill_db
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import alerts, base, colorado, live
from kestrel_ingest.lobbying.states.north_carolina import NorthCarolina
from test_k959_state_lobbying import BILLS, CO, add_bill, add_session, co, il, one, query
from test_k959_state_lobbying import Site as CoSite
from test_k1005_state_lobbying import OH, as_csv, rows_of
from test_k1005_state_lobbying import Site as OhioSite
from test_k1006_state_lobbying import IA, PAGE1
from test_k1006_state_lobbying import Site as IowaSite

from .conftest import HOST, connect
from .test_k08_alerts import App, admin, dispatcher  # noqa: F401 (admin, dispatcher are fixtures)

INCOME = "dxfk-9ifj"
DAY = date(2026, 7, 10)  # June 2026, the fixtures' last month, is the newest report due


@pytest.fixture
def db(scratch_db: str) -> Iterator[Any]:
    owner = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    owner.cursor().execute(
        "truncate core.lobby_reports, core.lobby_bill_links, core.lobby_sources,"
        " core.lobby_org_periods, core.lobby_filer_periods, core.lobby_jurisdiction_periods cascade"
    )
    owner.commit()
    owner.close()
    c = connect(scratch_db)
    try:
        for abbr in ("co", "il", "ia", "oh"):
            ensure_state(c, abbr)
        for state in (co(), il()):
            for year in (2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026):
                add_session(c, state.jurisdiction, f"{year}A", "regular", date(year, 1, 10))
        add_session(c, IA.jurisdiction, "2025-2026", "biennium", date(2025, 1, 13))
        for identifier, year in (("135", 2023), ("136", 2025)):  # Ohio's General Assemblies
            add_session(c, OH.jurisdiction, identifier, "regular", date(year, 1, 6))
        add_bill(c, co().jurisdiction, "2026A", "HB", 9998)
        add_bill(c, co().jurisdiction, "2026A", "HB", 9999)
        add_bill(c, IA.jurisdiction, "2025-2026", "HF", 2801)
        add_bill(c, OH.jurisdiction, "136", "HB", 1)
        c.commit()
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


# --- Rows added to the Colorado fixtures -------------------------------------------------------


def filing(
    site: CoSite,
    client: str,
    lobbyist: str = "900001",
    month: str = "June",
    bill: str | None = "HB26-9998",
    position: str = "Supporting 06/01/2026 to 06/30/2026",
    amount: str = "100.00",
) -> CoSite:
    who = {"primarylobbyistid": lobbyist, "lobbyistname": f"Lobbyist {lobbyist}"}
    site.edit(
        INCOME,
        "2025-2026",
        lambda rows: rows.append(
            {**who, "lobbyistfirmname": "", "clientname": client, "reportmonth": month,
             "incomeamount": amount, "source_rows": "1"}
        ),
    )  # fmt: skip
    if bill:
        site.edit(
            BILLS,
            "2025-2026",
            lambda rows: rows.append(
                {**who, "clientname": client, "reportmonth": month, "billnumber": bill,
                 "position": position, "source_rows": "1"}
            ),
        )  # fmt: skip
    return site


def run(
    conn: Any, store: DirStore, site: Any, state: Any = None, day: date = DAY,
    scheduled: bool = True, **kw: Any,
) -> Any:  # fmt: skip
    got = base.run_state(conn, site, store, state or co(), day, scheduled=scheduled, **kw)
    assert not got.errors, got.errors
    return got


def started(conn: Any, store: DirStore) -> None:
    """Loaded by hand, then the schedule's first run: both silent."""
    run(conn, store, CoSite("co"), scheduled=False)
    run(conn, store, CoSite("co"))
    assert events(conn) == ([], [])


def events(conn: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(organization events, bill events) as their payloads."""
    org = query(conn, "select payload from core.follow_events where type like 'org.%' order by id")
    bill = query(
        conn,
        "select payload from core.bill_events where type = 'lobbying.reported' order by event_id",
    )
    return [r[0] for r in org], [r[0] for r in bill]


def names(payloads: list[dict[str, Any]], key: str = "client") -> list[str]:
    return sorted(p[key] for p in payloads)


# --- What alerts -------------------------------------------------------------------------------


def test_a_new_filing_alerts_its_organization_and_its_bill_once(db: Any, store: DirStore) -> None:
    started(db, store)
    got = run(db, store, filing(CoSite("co"), "Acme Test Org"))
    assert (got.counts["org_events"], got.counts["lobbying_events"]) == (1, 1)
    [org], [bill] = events(db)
    assert org["client"] == "Acme Test Org" and org["filers"] == ["Lobbyist 900001"]
    assert org["filerKeys"] == ["co-900001"] and org["count"] == 1
    bill_id = one(db, "select id::text from core.bills where identifier = 'HB 9998'")
    assert org["billIds"] == [bill_id]  # its first filing that names the bill
    assert bill["orgCount"] == 1 and bill["orgs"][0]["name"] == "Acme Test Org"
    assert bill["orgs"][0]["position"] == "support"
    assert bill["sourceLabel"] == "Colorado lobbying"
    assert "Lobbyist 900001" not in json.dumps(bill)  # rule 11
    sql = "select count(*) from core.lobby_bill_links where bill_id = %s"
    assert one(db, sql, bill_id) == 1
    assert one(db, "select count(*) from ingest.jobs where kind = 'match_event'") == 1
    # The same bytes again, and again with one other row changed: nothing new.
    run(db, store, filing(CoSite("co"), "Acme Test Org"))
    assert events(db) == ([org], [bill])


def test_two_filings_on_one_day_are_one_event(db: Any, store: DirStore) -> None:
    started(db, store)
    site = filing(CoSite("co"), "Acme Test Org")
    run(db, store, site)
    both = filing(filing(CoSite("co"), "Acme Test Org"), "Acme Test Org", lobbyist="900002")
    got = run(db, store, both)
    assert got.counts["org_events_extended"] == 1 and got.counts["lobbying_events_extended"] == 0
    [org], [bill] = events(db)
    assert org["count"] == 2 and org["filerKeys"] == ["co-900001", "co-900002"]
    assert bill["orgCount"] == 1
    # And two in one run, of another organization and on the same bill.
    more = filing(filing(both, "Beta Test Org", lobbyist="900003"), "Beta Test Org", "900004")
    run(db, store, more)
    orgs, [bill] = events(db)
    assert [o["count"] for o in orgs] == [2, 2] and bill["orgCount"] == 2


def test_a_position_the_source_does_not_state_is_left_out(db: Any, store: DirStore) -> None:
    oh = OH
    run(db, store, OhioSite("oh"), oh, scheduled=False, day=date(2026, 9, 1))
    run(db, store, OhioSite("oh"), oh, day=date(2026, 9, 1))
    site = OhioSite("oh")

    def add(body: bytes) -> bytes:
        rows = rows_of(body)
        rows += [[rows[1][0], "Zeta Test Org", "Ann", "Agent", "HB 1"]]
        return as_csv(rows)

    site.edit("StartingPeriodId=208", add)
    got = run(db, store, site, oh, day=date(2026, 9, 1))
    print("DBG", dict(got.counts), events(db))
    [org], [bill] = events(db)
    assert org["client"] == "Zeta Test Org"
    assert [o["name"] for o in bill["orgs"]] == ["Zeta Test Org"]
    assert "position" not in bill["orgs"][0]


def test_a_choice_made_in_another_workspace_adds_no_line(
    db: Any, store: DirStore, admin: Any, dispatcher: Any
) -> None:
    started(db, store)
    run(db, store, filing(CoSite("co"), "Acme Test Org", bill=None))
    org = one(db, "select id::text from core.orgs where name = 'Acme Test Org'")
    app = App(admin)
    user = app.user()
    cur = admin.cursor()
    chosen: dict[str, str] = {}
    for kind in ("org.filing", "org.bill"):
        ws = app.workspace(user)
        chosen[ws] = kind
        cur.execute(
            "insert into app.rule_follows (workspace_id, kind, target, added_by, added_at)"
            " values (%s, 'org', %s, %s, now() - interval '1 day')",
            (ws, org, user),
        )
        cur.execute(
            "insert into app.alert_rules"
            " (workspace_id, user_id, scope, event_types, channel, cadence)"
            " values (%s, %s, %s::jsonb, %s::text[], 'in_app', 'instant')",
            (ws, user, json.dumps({"rule_kind": "org", "rule_target": org}), [kind]),
        )
    site = filing(CoSite("co"), "Acme Test Org", bill=None)
    run(db, store, filing(site, "Acme Test Org", "900002"))
    rule_match.match_pending(dispatcher)
    sql = "select workspace_id::text, types from app.rule_deliveries where user_id = %s"
    cur.execute(sql, (user,))
    [(ws, types)] = cur.fetchall()
    assert types == [chosen[ws]]


def test_iowa_says_the_position_it_states(db: Any, store: DirStore) -> None:
    day = date(2026, 12, 23)
    run(db, store, IowaSite("ia"), IA, day=day, scheduled=False)
    run(db, store, IowaSite("ia"), IA, day=day)
    site = IowaSite("ia")

    def newer(body: bytes) -> bytes:
        first = re.search(rb'<tr class="decRow">.*?</tr>\s*', body, re.S)[0]  # type: ignore[index]
        later = first.replace(b"10/05/2026 09:44 AM", b"12/01/2026 09:00 AM")
        later = later.replace(b"<td>For</td>", b"<td>Against</td>")
        later = later.replace(b"Mid-American Carpenters Regional Council", b"Eta Test Org")
        return later + body.replace(body.split(b"</tr>")[-2] + b"</tr>", b"")

    site.edit(PAGE1, newer)
    got = run(db, store, site, IA, day=day)
    assert got.counts["reports_added"] == 1
    [org], [bill] = events(db)
    assert bill["orgs"][0]["name"] == "Eta Test Org" and bill["orgs"][0]["position"] == "oppose"


# --- What stays silent --------------------------------------------------------------------------


def test_a_run_by_hand_a_first_load_and_a_reload_are_silent(
    db: Any, store: DirStore, admin: Any
) -> None:
    run(db, store, filing(CoSite("co"), "First Load Org"), scheduled=False)  # a first load
    run(db, store, CoSite("co"))
    run(db, store, filing(CoSite("co"), "By Hand Org", "900005"), scheduled=False)
    assert events(db) == ([], [])
    # What a run by hand stored is old to the schedule.
    run(db, store, filing(CoSite("co"), "By Hand Org", "900005"))
    # A reload: the cursor cleared, the run "live" or not.
    cur = admin.cursor()
    cur.execute("delete from ingest.cursors where adapter = %s", (co().source,))
    run(db, store, filing(CoSite("co"), "Reload Org", "900006"))
    assert events(db) == ([], [])


def test_the_first_scheduled_run_is_silent_and_the_next_is_not(db: Any, store: DirStore) -> None:
    run(db, store, CoSite("co"), scheduled=False)
    run(db, store, filing(CoSite("co"), "Early Org"))  # the first scheduled run, with news
    assert events(db) == ([], [])
    run(db, store, filing(filing(CoSite("co"), "Early Org"), "Later Org", "900002"))
    assert names(events(db)[0]) == ["Later Org"]


def forget(conn: Any, slice_id: str) -> None:
    """The cursor without this slice: the next run reads it as one never read."""
    query(
        conn,
        "update ingest.cursors set cursor = cursor #- array['slices', %s] where adapter = %s",
        slice_id,
        co().source,
    )


def test_a_slice_never_read_is_silent_on_the_first_scheduled_run(db: Any, store: DirStore) -> None:
    run(db, store, CoSite("co"), scheduled=False)
    forget(db, "2025-2026")
    run(db, store, filing(CoSite("co"), "First Run Org"))
    assert events(db) == ([], [])


def test_a_changed_loader_version_is_silent_once(
    db: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    started(db, store)
    monkeypatch.setattr(colorado, "VERSION", "co-test")
    run(db, store, filing(CoSite("co"), "Reparsed Org"))
    assert events(db) == ([], [])
    run(db, store, filing(filing(CoSite("co"), "Reparsed Org"), "Next Org", "900002"))
    assert names(events(db)[0]) == ["Next Org"]


def test_a_cursor_with_no_version_is_silent_once(db: Any, store: DirStore) -> None:
    started(db, store)
    query(
        db,
        "update ingest.cursors set cursor = jsonb_set(cursor, '{slices,2025-2026}',"
        " (cursor->'slices'->'2025-2026') - 'alerts') where adapter = %s",
        co().source,
    )
    run(db, store, filing(CoSite("co"), "Unstamped Org"))
    assert events(db) == ([], [])
    run(db, store, filing(filing(CoSite("co"), "Unstamped Org"), "Next Org", "900002"))
    assert names(events(db)[0]) == ["Next Org"]


def test_an_old_period_is_quiet(db: Any, store: DirStore) -> None:
    started(db, store)
    got = run(db, store, filing(CoSite("co"), "Late Org", month="April", bill=None))
    assert got.counts["reports_added"] == 1
    assert events(db) == ([], [])
    run(db, store, filing(CoSite("co"), "May Org", "900002", month="May", bill=None))
    assert names(events(db)[0]) == ["May Org"]  # May's reports are due on 15 June


def test_a_changed_row_an_amendment_and_a_row_back_are_quiet(db: Any, store: DirStore) -> None:
    run(db, store, filing(CoSite("co"), "Kept Org"), scheduled=False)
    run(db, store, filing(CoSite("co"), "Kept Org"))
    # A changed row: another amount and another bill.
    changed = filing(CoSite("co"), "Kept Org", amount="200.00", bill="HB26-9999")
    got = run(db, store, changed)
    assert got.counts["reports_changed"] == 1
    # An amendment that adds a client to a month already reported.
    got = run(db, store, filing(changed, "Added Org", bill=None))
    assert got.counts["reports_added"] == 1
    # Missed, removed, and back.
    run(db, store, CoSite("co"))
    run(db, store, CoSite("co"), now=datetime.now(UTC) + timedelta(days=1))
    assert one(db, "select count(*) from core.lobby_reports where removed_at is not null") >= 1
    run(db, store, filing(CoSite("co"), "Kept Org"))
    assert events(db) == ([], [])


def test_a_corrected_employer_name_is_not_a_new_filing(db: Any, store: DirStore) -> None:
    run(db, store, filing(CoSite("co"), "Mispelt Org"), scheduled=False)
    run(db, store, filing(CoSite("co"), "Mispelt Org"))
    got = run(db, store, filing(CoSite("co"), "Misspelt Organization"))
    assert got.counts["reports_added"] == 1 and got.counts["reports_removed"] == 1
    assert events(db) == ([], [])


def test_a_corrected_name_is_quiet_where_the_state_names_no_filing(
    db: Any, store: DirStore
) -> None:
    day = date(2026, 9, 1)

    def site(client: str) -> OhioSite:
        out = OhioSite("oh")

        def add(body: bytes) -> bytes:
            rows = rows_of(body)
            return as_csv([*rows, [rows[1][0], client, "Ann", "Agent", "HB 1"]])

        out.edit("StartingPeriodId=208", add)
        return out

    run(db, store, site("Theta Test Org"), OH, day=day, scheduled=False)
    run(db, store, site("Theta Test Org"), OH, day=day)
    got = run(db, store, site("Theta Test Organisation"), OH, day=day)
    assert got.counts["reports_added"] == 1
    assert events(db) == ([], [])


def test_a_registration_replaced_is_quiet_and_one_added_alerts(db: Any, store: DirStore) -> None:
    """Illinois: a lobbyist's year is one filing, and a client added to it is a registration."""
    state = il()
    day = date(2026, 12, 22)

    def site(change: Any = None) -> CoSite:
        out = CoSite("il")
        if change:
            out.edit("9xbi-x7x8", "2026", change)
        return out

    def add(client: str, number: str) -> Any:
        def change(rows: list[dict[str, Any]]) -> None:
            like = next(r for r in rows if r.get("client_name"))
            rows.append({**like, "client_id": number, "client_name": client, "source_rows": "1"})

        return change

    run(db, store, site(), state, day=day, scheduled=False)
    run(db, store, site(), state, day=day)
    run(db, store, site(add("New Client Org", "990001")), state, day=day)
    assert names(events(db)[0]) == ["New Client Org"]

    def correct(rows: list[dict[str, Any]]) -> None:
        add("New Client Organization", "990002")(rows)

    run(db, store, site(correct), state, day=day)
    assert names(events(db)[0]) == ["New Client Org"]

    def respell(rows: list[dict[str, Any]]) -> None:
        correct(rows)
        row = next(r for r in rows if r.get("client_name"))
        row["client_name"] += " Incorporated"  # the same registration, so the same source key

    got = run(db, store, site(respell), state, day=day)
    assert got.counts["reports_changed"] == 1
    assert names(events(db)[0]) == ["New Client Org"]


def test_a_link_made_because_its_bill_came_later_is_quiet(db: Any, store: DirStore) -> None:
    started(db, store)
    site = filing(CoSite("co"), "Early Bill Org", bill="HB26-7777")
    run(db, store, site)
    [org], bills = events(db)
    assert bills == [] and org["billIds"] == []
    add_bill(db, co().jurisdiction, "2026A", "HB", 7777)
    db.commit()
    # An old report arrives too, so the slice is read and written again.
    got = run(db, store, filing(site, "Old Report Org", "900007", month="April", bill=None))
    assert got.counts["bill_links_written"] >= 1
    assert events(db) == ([org], [])


def test_an_implausible_number_of_new_filings_records_none(
    db: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    started(db, store)
    monkeypatch.setattr(alerts, "FLOOD_FLOOR", 1)
    monkeypatch.setattr(alerts, "FLOOD_SHARE", 0)
    site = filing(filing(CoSite("co"), "One Org"), "Two Org", "900002")
    got = run(db, store, site)
    assert got.counts["reports_added"] == 2 and got.counts["alerts_over_limit"] == 2
    assert events(db) == ([], [])


class Killed(BaseException):
    """The process ends here."""


def test_a_run_stopped_before_its_events_records_them_next_time(
    db: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    started(db, store)
    real = alerts.record

    def stop(*args: Any) -> None:
        real(*args)  # everything written, nothing committed
        raise Killed

    monkeypatch.setattr(alerts, "record", stop)
    with pytest.raises(Killed):
        run(db, store, filing(CoSite("co"), "Stopped Org"))
    assert events(db) == ([], [])
    sql = "select count(*) from core.lobby_reports where client_name_raw = 'Stopped Org'"
    assert one(db, sql) == 0
    monkeypatch.setattr(alerts, "record", real)
    run(db, store, filing(CoSite("co"), "Stopped Org"))
    orgs, bills = events(db)
    assert names(orgs) == ["Stopped Org"] and len(bills) == 1


def test_a_stopped_first_read_of_a_new_year_keeps_its_events(
    db: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    started(db, store)
    forget(db, "2025-2026")
    real = alerts.record

    def stop(*args: Any) -> None:
        raise Killed

    monkeypatch.setattr(alerts, "record", stop)
    with pytest.raises(Killed):
        run(db, store, filing(CoSite("co"), "New Year Org"))
    monkeypatch.setattr(alerts, "record", real)
    run(db, store, filing(CoSite("co"), "New Year Org"))
    assert names(events(db)[0]) == ["New Year Org"]


class OneYear(CO):
    """A state with one slice, as Louisiana and Tennessee are."""

    def slices(self, floor: int, today: date) -> list[str]:
        self.today = today
        return ["2025-2026"]


def test_a_stopped_run_of_a_one_slice_state_keeps_its_events(
    db: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def one_year() -> OneYear:
        like = co()
        return OneYear(page=like.page, only=like.only, only_expenses=like.only_expenses)

    run(db, store, CoSite("co"), one_year(), scheduled=False)
    run(db, store, CoSite("co"), one_year())
    real = alerts.record

    def stop(*args: Any) -> None:
        raise Killed

    monkeypatch.setattr(alerts, "record", stop)
    with pytest.raises(Killed):
        run(db, store, filing(CoSite("co"), "Stopped Org"), one_year())
    monkeypatch.setattr(alerts, "record", real)
    got = run(db, store, filing(CoSite("co"), "Stopped Org"), one_year())
    assert got.kind == "live"
    assert names(events(db)[0]) == ["Stopped Org"]


def test_a_run_stopped_after_its_events_sends_them_once(
    db: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    started(db, store)
    real = base.link_bills

    def stop(cur: Any, jurisdiction: str) -> dict[str, int]:
        raise Killed

    monkeypatch.setattr(base, "link_bills", stop)
    with pytest.raises(Killed):
        run(db, store, filing(CoSite("co"), "Stopped Org"))
    before = events(db)
    assert len(before[0]) == 1 and len(before[1]) == 1
    monkeypatch.setattr(base, "link_bills", real)
    run(db, store, filing(CoSite("co"), "Stopped Org"))
    assert events(db) == before


# --- A follow and a bill rule -------------------------------------------------------------------


def test_a_filing_reaches_an_organization_follow_and_a_bill_rule(
    db: Any, store: DirStore, admin: Any, dispatcher: Any
) -> None:
    started(db, store)
    run(db, store, filing(CoSite("co"), "Acme Test Org", bill=None))  # makes the organization
    org = one(db, "select id::text from core.orgs where name = 'Acme Test Org'")
    bill = one(db, "select id::text from core.bills where identifier = 'HB 9998'")
    query_admin = admin.cursor()
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    query_admin.execute(
        "insert into app.rule_follows (workspace_id, kind, target, added_by, added_at)"
        " values (%s, 'org', %s, %s, now() - interval '1 day')",
        (ws, org, user),
    )
    query_admin.execute(
        "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)"
        " values (%s, %s, %s::jsonb, '{org.filing,org.bill}', 'in_app', 'instant')",
        (ws, user, json.dumps({"rule_kind": "org", "rule_target": org})),
    )
    watch = app.watchlist(ws, user)
    app.item(ws, watch, bill, user)
    app.rule(ws, user, {"watchlists": [watch]}, ["lobbying.reported"], channel="in_app")
    both = filing(filing(CoSite("co"), "Acme Test Org", bill=None), "Acme Test Org", "900002")
    # The first filing's day event is matched only after the second run extended nothing.
    run(db, store, both)
    rule_match.match_pending(dispatcher)
    [event] = query(db, "select event_id from core.bill_events where type = 'lobbying.reported'")
    match.match_event(dispatcher, event[0])
    cur = admin.cursor()
    cur.execute("select detail from app.rule_deliveries")
    [(detail,)] = cur.fetchall()
    assert "New lobbying filing" in detail or "new lobbying filings" in detail
    assert "Newly named bill: HB 9998" in detail
    cur.execute("select count(*) from app.deliveries where user_id = %s", (user,))
    assert cur.fetchone()[0] == 1


def test_a_name_that_ends_in_a_full_stop_gets_no_second_one() -> None:
    lines = ["2 new lobbying filings for Apple Inc.", "Newly named bill: HB 9998"]
    assert rule_match.sentences(lines) == (
        "2 new lobbying filings for Apple Inc. Newly named bill: HB 9998"
    )
    assert rule_match.sentences(lines[:1]) == lines[0]


def test_a_lobbyists_follower_hears_of_filings_and_not_of_others_bills(
    db: Any, store: DirStore, admin: Any, dispatcher: Any
) -> None:
    started(db, store)
    app = App(admin)
    user = app.user()
    ws = app.workspace(user)
    cur = admin.cursor()
    cur.execute(
        "insert into app.rule_follows (workspace_id, kind, target, added_by, added_at)"
        " values (%s, 'lobbyist', 'co-900001', %s, now() - interval '1 day')",
        (ws, user),
    )
    cur.execute(
        "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)"
        " values (%s, %s, %s::jsonb, '{org.filing,org.bill}', 'in_app', 'instant')",
        (ws, user, json.dumps({"rule_kind": "lobbyist", "rule_target": "co-900001"})),
    )
    # The followed lobbyist names no bill; another of the same organization does.
    site = filing(CoSite("co"), "Acme Test Org", bill=None)
    run(db, store, filing(site, "Acme Test Org", lobbyist="900002"))
    rule_match.match_pending(dispatcher)
    cur.execute("select detail, types from app.rule_deliveries")
    [(detail, types)] = cur.fetchall()
    assert types == ["org.filing"] and "Newly named" not in detail


# --- The reporting periods ----------------------------------------------------------------------


def report(start: date, end: date, **kw: Any) -> base.Report:
    return base.Report("k", "f", "L", "C", start, end, "u", **kw)


@pytest.mark.parametrize(
    ("start", "end", "amount", "today", "news"),
    [
        # A month is due 15 days after it ends.
        ((2026, 5, 1), (2026, 5, 31), 1, (2026, 7, 15), True),
        ((2026, 5, 1), (2026, 5, 31), 1, (2026, 7, 16), False),
        # A quarter is news until the next one is due.
        ((2026, 7, 1), (2026, 9, 30), 1, (2027, 2, 14), True),
        ((2026, 4, 1), (2026, 6, 30), 1, (2026, 12, 26), False),
        ((2025, 10, 1), (2025, 12, 31), 1, (2026, 12, 26), False),
        # A half year.
        ((2026, 1, 1), (2026, 6, 30), 1, (2026, 12, 26), True),
        ((2025, 7, 1), (2025, 12, 31), 1, (2026, 12, 26), False),
        # A year, and a registration however late it began: its own year or the next.
        ((2025, 1, 1), (2025, 12, 31), 1, (2026, 12, 31), True),
        ((2025, 9, 1), (2025, 12, 31), None, (2026, 12, 31), True),
        ((2024, 1, 1), (2024, 12, 31), 1, (2026, 1, 1), False),
        ((2027, 1, 1), (2027, 12, 31), None, (2026, 12, 26), True),
    ],
)
def test_current_periods(
    start: tuple[int, int, int], end: tuple[int, int, int], amount: int | None,
    today: tuple[int, int, int], news: bool,
) -> None:  # fmt: skip
    rep = report(date(*start), date(*end), compensation=None if amount is None else Decimal(1))
    assert alerts.current(rep, date(*today)) is news


def test_every_state_loader_has_a_version() -> None:
    import sys

    for abbr, state in live.STATES.items():
        assert getattr(sys.modules[state.__module__], "VERSION", ""), abbr


def test_only_the_schedule_passes_the_flag() -> None:
    crontab = Path(__file__).resolve().parents[4] / "infra" / "cron" / "crontab"
    lines = crontab.read_text().splitlines()
    scheduled = [x for x in lines if "lobbying.states.live" in x and not x.startswith("#")]
    assert scheduled and all(" --scheduled " in x for x in scheduled)
    root = crontab.parents[2]
    elsewhere = [
        p for p in (root / "infra").rglob("*.sh") if "--scheduled" in p.read_text(errors="ignore")
    ]
    assert elsewhere == []


# --- Iowa: each declaration is a filing --------------------------------------------------------

IA_DAY = date(2026, 12, 23)


def declare(
    site: IowaSite, bill: str = "HF 2801", position: str = "For",
    when: str = "12/01/2026 09:00 AM", client: str = "Eta Test Org", comment: str = "",
) -> IowaSite:  # fmt: skip
    """One more declaration at the top of the list, as the newest."""

    def newer(body: bytes) -> bytes:
        rows = re.findall(rb'<tr class="decRow">.*?</tr>\s*', body, re.S)
        row = rows[0]
        row = re.sub(rb"10/05/2026 09:44 AM|\d\d/\d\d/2026 \d\d:\d\d [AP]M", when.encode(), row)
        row = re.sub(rb">(HF|SF|HSB) \d+<", f">{bill}<".encode(), row)
        row = re.sub(
            rb"<td>(For|Against|Undecided|Withdrawn|)</td>", f"<td>{position}</td>".encode(), row
        )
        row = re.sub(
            rb"<td>(Mid-American Carpenters Regional Council|(?i:t?h?eta test org)[^<]*)</td>",
            f"<td>{client}</td>".encode(),
            row,
        )
        cell = f"<td class='center'>{comment}</td>".encode()
        row = re.sub(rb"<td class='center'>.*?</td>", cell, row)
        return body.replace(rows[0], row + rows[0], 1).replace(rows[-1], b"", 1)

    site.edit(PAGE1, newer)
    return site


def iowa_run(conn: Any, store: DirStore, site: Any, day: date = IA_DAY, **kw: Any) -> Any:
    return run(conn, store, site, IA, day=day, **kw)


def iowa_started(conn: Any, store: DirStore) -> IowaSite:
    """December's first declaration stored, silently."""
    add_bill(conn, IA.jurisdiction, "2025-2026", "SF", 2)
    conn.commit()
    site = declare(IowaSite("ia"))
    iowa_run(conn, store, site, scheduled=False)
    iowa_run(conn, store, site)
    assert events(conn) == ([], [])
    return site


def bill_of(conn: Any, identifier: str) -> str:
    return str(one(conn, f"select id::text from core.bills where identifier = '{identifier}'"))


def test_a_second_declaration_in_a_month_alerts_once_and_names_only_its_bill(
    db: Any, store: DirStore
) -> None:
    site = iowa_started(db, store)
    declare(site, bill="SF 2", when="12/02/2026 09:00 AM")
    got = iowa_run(db, store, site)
    assert (got.counts["reports_added"], got.counts["reports_changed"]) == (0, 1)
    [org], [bill] = events(db)
    assert org["billIds"] == [bill_of(db, "SF 2")] and org["count"] == 1
    assert bill["orgs"][0]["name"] == "Eta Test Org" and bill["orgs"][0]["position"] == "support"
    sql = "select bill_id::text from core.bill_events where type = 'lobbying.reported'"
    assert [r[0] for r in query(db, sql)] == [bill_of(db, "SF 2")]
    iowa_run(db, store, site)  # the same list again
    assert events(db) == ([org], [bill])


def test_a_changed_position_alerts(db: Any, store: DirStore) -> None:
    site = iowa_started(db, store)
    iowa_run(db, store, declare(site, position="Against", when="12/02/2026 09:00 AM"))
    [org], [bill] = events(db)
    assert org["billIds"] == [] and org["count"] == 1
    assert bill["orgs"][0]["position"] == "oppose"


def test_a_new_study_bill_alerts_its_organization_alone(db: Any, store: DirStore) -> None:
    site = iowa_started(db, store)
    iowa_run(db, store, declare(site, bill="HSB 12", when="12/02/2026 09:00 AM"))
    [org], bills = events(db)
    assert org["billIds"] == [] and bills == []


def test_a_re_read_a_comment_and_a_client_name_change_are_quiet(db: Any, store: DirStore) -> None:
    site = iowa_started(db, store)
    declare(site, bill="HSB 12", when="12/01/2026 10:00 AM")  # a study bill already stored
    iowa_run(db, store, site, scheduled=False)
    declare(site, when="12/02/2026 09:00 AM", comment="Amended comment")  # said again
    got = iowa_run(db, store, site)
    assert got.counts["reports_added"] == 0
    declare(site, when="12/03/2026 09:00 AM", client="ETA TEST ORG")
    got = iowa_run(db, store, site)
    assert got.counts["reports_changed"] == 1
    assert events(db) == ([], [])


def test_a_reload_and_an_old_month_are_quiet(db: Any, store: DirStore, admin: Any) -> None:
    site = iowa_started(db, store)
    declare(site, bill="SF 2", when="12/02/2026 09:00 AM")
    admin.cursor().execute("delete from ingest.cursors where adapter = %s", (IA.source,))
    got = iowa_run(db, store, site)  # a reload
    assert got.counts["reports_changed"] >= 1 and events(db) == ([], [])
    declare(site, bill="HJR 5", when="12/03/2026 09:00 AM")
    got = iowa_run(db, store, site, day=date(2027, 3, 1))  # December is old by then
    assert got.counts["reports_changed"] >= 1 and events(db) == ([], [])


def test_a_declaration_the_source_leaves_unsure_is_quiet(db: Any, store: DirStore) -> None:
    site = iowa_started(db, store)
    declare(site, bill="SF 2", when="12/02/2026 09:00 AM")
    declare(site, bill="SF 2", position="", when="12/03/2026 09:00 AM")  # cannot be read
    got = iowa_run(db, store, site)
    assert got.counts["positions_unsure"] == 1 and got.counts["reports_changed"] == 1
    assert events(db) == ([], [])


# --- The limit ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("loader", "rows", "kept"),
    [
        (NorthCarolina, 4829, 4829),  # a year's report, published whole
        (NorthCarolina, 6036, 6036),
        (NorthCarolina, 6037, 0),
        (CO, 3219, 3219),
        (CO, 3220, 0),
    ],
)
def test_the_limit_of_a_slice_that_arrives_whole(loader: type, rows: int, kept: int) -> None:
    state = loader()
    before = {"2025": {"alerts": alerts.version_of(loader), "size": 4829}}
    gate = alerts.Gate(state, before, True, "live", date(2026, 7, 10))
    added = [
        (base.Report(f"k{n}", "f", "L", "C", date(2026, 1, 1), date(2026, 12, 31), "u"), {})
        for n in range(rows)
    ]
    counts: Any = {"alerts_over_limit": 0}
    got = gate.news(
        "2026", added, entries=[], live=0, counts=counts, replaced=lambda _: False
    )  # fmt: skip
    assert len(got) == kept and counts["alerts_over_limit"] == rows - kept


# --- The rollup an alert's page reads ----------------------------------------------------------


@pytest.fixture
def rolled(db: Any, scratch_db: str, store: DirStore, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Loaded, past the first scheduled run, and rolled up a moment ago."""
    monkeypatch.setattr(backfill_db, "connect", lambda **_: connect(scratch_db))
    started(db, store)
    base.refresh_rollups(db, co())
    assert rolled_at(db) is not None
    return db


def rolled_at(conn: Any) -> Any:
    return one(
        conn,
        f"select max(updated_at) from ingest.cursors where adapter = '{rollups.ADAPTER}'",
    )


def on_pages(conn: Any, client: str) -> tuple[int, int, int]:
    """What the organization's, the bill's and the lobbyist's pages read of a client's filing."""
    org = f"(select id from core.orgs where name = '{client}')"
    return (
        one(conn, f"select count(*) from core.lobby_org_periods where org_id = {org}"),
        one(conn, f"select count(*) from core.lobby_org_bills where org_id = {org}"),
        one(conn, "select count(*) from core.lobby_filer_summaries where filer_key = 'co-900001'"),
    )


def test_a_run_that_wrote_a_row_rolls_up_at_once(rolled: Any, store: DirStore) -> None:
    run(rolled, store, filing(CoSite("co"), "Acme Test Org"))
    assert on_pages(rolled, "Acme Test Org") == (0, 0, 0)  # the gap the alert may arrive in
    base.refresh_rollups(rolled, co())
    assert on_pages(rolled, "Acme Test Org") == (1, 1, 1)


def test_a_run_that_wrote_only_links_rolls_up_at_once(rolled: Any, store: DirStore) -> None:
    site = filing(CoSite("co"), "Early Bill Org", bill="HB26-7777")
    run(rolled, store, site)
    base.refresh_rollups(rolled, co())
    assert on_pages(rolled, "Early Bill Org")[:2] == (1, 0)
    add_bill(rolled, co().jurisdiction, "2026A", "HB", 7777)
    rolled.commit()
    got = run(rolled, store, site)
    assert got.counts["reports_added"] == 0 and got.counts["bill_links_written"] >= 1
    base.refresh_rollups(rolled, co())
    assert on_pages(rolled, "Early Bill Org")[:2] == (1, 1)


def test_a_run_that_wrote_nothing_waits(rolled: Any, store: DirStore) -> None:
    before = rolled_at(rolled)
    run(rolled, store, CoSite("co"))
    base.refresh_rollups(rolled, co())
    assert rolled_at(rolled) == before


@pytest.mark.parametrize("failure", [RuntimeError, Killed])
def test_a_rollup_that_failed_or_was_stopped_is_made_by_the_next_run(
    rolled: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch, failure: type[BaseException]
) -> None:
    run(rolled, store, filing(CoSite("co"), "Acme Test Org"))
    real = rollups._refresh_place

    def fail(*args: Any, **kw: Any) -> bool:
        raise failure("no")

    monkeypatch.setattr(rollups, "_refresh_place", fail)
    if failure is Killed:
        with pytest.raises(Killed):
            base.refresh_rollups(rolled, co())
    else:
        base.refresh_rollups(rolled, co())
    monkeypatch.setattr(rollups, "_refresh_place", real)
    site = filing(CoSite("co"), "Acme Test Org")
    got = run(rolled, store, site)  # writes nothing
    assert got.counts["reports_added"] == 0
    base.refresh_rollups(rolled, co(), checked=False)
    assert on_pages(rolled, "Acme Test Org") == (1, 1, 1)
    before = rolled_at(rolled)
    base.refresh_rollups(rolled, co())  # and then the note is gone
    assert rolled_at(rolled) == before


def test_a_slice_the_schedule_never_parsed_still_counts_for_the_limit(
    db: Any, store: DirStore
) -> None:
    """A year loaded by hand and unchanged since: a new year published whole is measured
    against it."""
    started(db, store)
    cursor = one(db, f"select cursor from ingest.cursors where adapter = '{co().source}'")
    cursor = json.loads(cursor) if isinstance(cursor, str) else cursor
    sql = (
        "select count(*) from core.lobby_reports where jurisdiction_id = '{}'"
        " and removed_at is null and period_start between '{}' and '{}'"
    )
    sizes = {k: e["size"] for k, e in cursor["slices"].items() if "digest" in e}
    assert sizes == {k: one(db, sql.format(co().jurisdiction, *co().period(k))) for k in sizes}
    assert max(sizes.values()) > 0


def test_a_new_row_alerts_only_on_the_entries_the_source_vouches_for(
    db: Any, store: DirStore
) -> None:
    site = iowa_started(db, store)
    theta = "Theta Test Org"
    declare(site, bill="SF 2", when="12/02/2026 09:00 AM", client=theta)
    declare(site, bill="SF 2", position="", when="12/03/2026 09:00 AM", client=theta)
    got = iowa_run(db, store, site)
    assert got.counts["reports_added"] == 1 and events(db) == ([], [])


def test_a_new_row_keeps_its_sure_entries(db: Any, store: DirStore) -> None:
    site = iowa_started(db, store)
    theta = "Theta Test Org"
    declare(site, bill="HF 2801", when="12/02/2026 09:00 AM", client=theta)
    declare(site, bill="SF 2", when="12/02/2026 10:00 AM", client=theta)
    declare(site, bill="SF 2", position="", when="12/03/2026 09:00 AM", client=theta)
    iowa_run(db, store, site)
    [org], [bill] = events(db)
    assert org["billIds"] == [bill_of(db, "HF 2801")] and org["count"] == 1
    assert bill["orgs"][0]["name"] == theta


# --- The writes are made in sets ---------------------------------------------------------------


class Counted:
    """A cursor that counts its statements."""

    def __init__(self, cur: Any) -> None:
        self.cur, self.n = cur, 0

    def execute(self, *args: Any) -> Any:
        self.n += 1
        return self.cur.execute(*args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.cur, name)


def publication(conn: Any, store: DirStore, orgs: int) -> tuple[Any, list[alerts.New]]:
    """`orgs` new organizations, each naming its own bill."""
    for n in range(orgs):
        add_bill(conn, co().jurisdiction, "2026A", "SB", n + 1)
    cur = conn.cursor()
    cur.execute(
        "insert into core.orgs (name, normalized_name) select 'Set Org ' || n, 'set org ' || n"
        " from generate_series(1, %s::int) n returning id::text, name",
        (orgs,),
    )
    made = cur.fetchall()
    conn.commit()
    got = Run(conn, co().source, "live", co().jurisdiction)
    raw = record_raw(
        conn, store, got.id, co().source, "https://example.invalid/x", b"x", 200, "text/plain"
    )
    added = []
    for i, (org, name) in enumerate(made):
        rep = base.Report(
            f"co:set:{i}", f"set{i}", "A Lobbyist", name, date(2026, 6, 1), date(2026, 6, 30),
            "https://example.invalid/x",
            positions=[{"session": "2026A", "type": "SB", "number": i + 1}],
            bills={f"SB{i + 1}"}, raw_id=raw.id,
        )  # fmt: skip
        added.append((rep, {**rep.row("co"), "org_id": org}))
    conn.commit()
    return got, added


@pytest.mark.parametrize("orgs", [3, 1201])
def test_the_statements_grow_by_one_per_five_hundred_rows_only(
    db: Any, store: DirStore, orgs: int
) -> None:
    got, added = publication(db, store, orgs)
    sets = -(-orgs // 500)
    cur = Counted(db.cursor())
    cur.execute(base._UPSERT, (co().jurisdiction, got.id, base._payload([r for _, r in added])))
    cur.n = 0
    alerts.record(cur, got, co(), base.filing, added)
    db.commit()
    assert (got.counts["org_events"], got.counts["lobbying_events"]) == (orgs, orgs)
    # Bills, place, names, named pairs, links, backfill, days; a set of each kind of event.
    assert cur.n == 7 + 2 * sets
    assert one(db, "select count(*) from ingest.jobs where kind = 'match_event'") == orgs
    cur.n = 0
    alerts.record(cur, got, co(), base.filing, added)  # every event is already there
    db.commit()
    assert cur.n <= 7 + 4 * sets
    assert got.counts["org_events_same"] == orgs
    assert events(db)[0][0]["count"] == 1
    # A second filing of each extends them: a read and a write more per set.
    more = [(replace(r, source_key=f"{r.source_key}b"), dict(row)) for r, row in added]
    cur.n = 0
    alerts.record(cur, got, co(), base.filing, more)
    db.commit()
    assert cur.n <= 7 + 5 * sets
    assert got.counts["org_events_extended"] == orgs
    assert {p["count"] for p in events(db)[0]} == {2}
