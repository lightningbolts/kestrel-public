"""State lobbying for Oregon and Louisiana (K-1022, decision 0890), from recorded fixtures only
(AGENTS.md rule 14): `python -m kestrel_ingest.lobbying.states.record` with Oregon's 2025 and 2026
and Louisiana's 2026."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, live, louisiana, oregon, record
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_session, one, query
from test_k1005_state_lobbying import ERROR_PAGE, Site, as_csv, renamed, rows_of, turned

from scripts.testing import scratch_db as scratch_dbs

TODAY = date(2026, 12, 23)
OR, LA = oregon.Oregon(), louisiana.Louisiana()
STATES: dict[str, type[base.State]] = {"or": oregon.Oregon, "la": louisiana.Louisiana}
SESSIONS = ((OR, "2025", date(2025, 1, 21)), (OR, "2026", date(2026, 2, 2)),
            (LA, "2026", date(2026, 3, 9)))  # fmt: skip


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    owner = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    owner.cursor().execute(
        "truncate core.lobby_reports, core.lobby_bill_links, core.lobby_sources,"
        " core.lobby_org_periods, core.lobby_filer_periods, core.lobby_jurisdiction_periods cascade"
    )
    owner.commit()
    owner.close()
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for state, identifier, start in SESSIONS:
            ensure_state(c, state.abbr)
            add_session(c, state.jurisdiction, identifier, "regular", start)
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, abbr: str, site: Site | None = None, **how: Any) -> Any:
    state = STATES[abbr]()
    if how.get("allow_loss"):  # as live.py sets it
        state.allow_loss = True  # type: ignore[attr-defined]
    return base.run_state(conn, site or Site(abbr), store, state, TODAY, **how)


def load(conn: Any, store: DirStore, abbr: str, site: Site | None = None, **how: Any) -> Any:
    got = run(conn, store, abbr, site, **how)
    assert not got.errors, got.errors
    return got


def stored(conn: Any, abbr: str) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        STATES[abbr]().jurisdiction,
    )


def refused(conn: Any, store: DirStore, abbr: str, site: Site, words: str) -> None:
    before = stored(conn, abbr)
    got = run(conn, store, abbr, site)
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn, abbr) == before


# --- Oregon's answers --------------------------------------------------------------------------


def where(site: Site, result: str, filer: str, year: int) -> str:
    """The recorded address of one list."""
    period = "2024-2025" if year < 2026 else "2026-2027"
    url = oregon.list_url(result, filer, period, year, 1)
    assert url in site.pages
    return url


def said(site: Site, result: str, filer: str, year: int) -> dict[str, Any]:
    got: dict[str, Any] = json.loads(site.pages[where(site, result, filer, year)])
    return got


def say(site: Site, result: str, filer: str, year: int, got: dict[str, Any]) -> None:
    site.pages[where(site, result, filer, year)] = json.dumps(got).encode()


def total_of(got: dict[str, Any], label: str) -> Decimal:
    found = oregon._stated(got["jsonExtra"], label)
    assert found is not None
    return found


REGISTERED = (oregon.REGISTERED, oregon.LOBBYIST, 2026)
SPENT = (oregon.SPENT, oregon.CLIENT, 2026)
OWN = (oregon.SPENT, oregon.LOBBYIST, 2025)


# --- both states -------------------------------------------------------------------------------


def test_both_are_registered() -> None:
    assert {abbr: live.STATES[abbr] for abbr in STATES} == STATES


def list_of(abbr: str, site: Site) -> str:
    return where(site, *SPENT) if abbr == "or" else louisiana.EXPORT


@pytest.mark.parametrize(("abbr", "words"), [("or", "not a whole answer"), ("la", "no column")])
def test_an_error_page_answered_with_200_is_refused(
    conn: Any, store: DirStore, abbr: str, words: str
) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    site.pages[list_of(abbr, site)] = ERROR_PAGE
    refused(conn, store, abbr, site, words)


@pytest.mark.parametrize("abbr", STATES)
def test_a_cut_answer_is_refused(conn: Any, store: DirStore, abbr: str) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    url = list_of(abbr, site)
    # Oregon's is cut after its length is stated, Louisiana's in the middle of a line.
    body = site.pages[url]
    if abbr == "or":
        got = json.loads(body)
        body = json.dumps({k: got[k] for k in ("total", "rows", "jsonExtra")}).encode()
    site.pages[url] = body[: len(body) * 2 // 3]
    refused(conn, store, abbr, site, "not a whole answer" if abbr == "or" else "cut")


@pytest.mark.parametrize("abbr", STATES)
def test_a_second_run_writes_only_its_run_log(conn: Any, store: DirStore, abbr: str) -> None:
    load(conn, store, abbr)
    before = stored(conn, abbr)
    cursor = query(conn, "select cursor, updated_at from ingest.cursors")
    again = load(conn, store, abbr)
    assert again.counts["slices_unchanged"] == (2 if abbr == "or" else 1)
    assert stored(conn, abbr) == before
    assert query(conn, "select cursor, updated_at from ingest.cursors") == cursor
    assert not any(again.counts[k] for k in ("reports_added", "reports_changed"))


@pytest.mark.parametrize("abbr", STATES)
def test_nothing_stored_holds_a_contact_and_no_event_is_written(
    conn: Any, store: DirStore, abbr: str
) -> None:
    load(conn, store, abbr)
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "REDACTED" not in text and "@" not in text
    assert not re.search(r"\b\d{3}-\d{3}-\d{4}\b", text)
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_the_rollup_gives_each_state_its_totals_and_moves_no_other(
    conn: Any, store: DirStore
) -> None:
    totals = (
        "select to_jsonb(p) - 'updated_at' from core.lobby_jurisdiction_periods p"
        " where jurisdiction_id = %s order by period_start"
    )
    load(conn, store, "or")
    rollups.register(conn, OR.jurisdiction, OR.source)
    conn.commit()
    rollups.refresh(conn, place=OR.jurisdiction)
    first = query(conn, totals, OR.jurisdiction)
    load(conn, store, "la")
    rollups.register(conn, LA.jurisdiction, LA.source)
    conn.commit()
    rollups.refresh(conn, place=LA.jurisdiction)
    assert query(conn, totals, OR.jurisdiction) == first
    site = Site("or")
    for year, row in zip((2025, 2026), (r[0] for r in first), strict=True):
        clients = said(site, oregon.SPENT, oregon.CLIENT, year)
        own = said(site, oregon.SPENT, oregon.LOBBYIST, year)["rows"]
        spent = sum((total_of(clients, f"Exp Q{q}") for q in oregon.QUARTERS), Decimal(0))
        spent += sum(
            Decimal(str(r["TotalExpenditures"])) for r in own if r["TotalExpenditures"] > 0
        )
        assert Decimal(str(row["spend"])) == spent > 0
    # The year so far ends with the newest quarter reported, never with a registration.
    assert first[1][0]["changes"]["through"] == "2026-07-31"
    place = query(conn, totals, LA.jurisdiction)
    assert len(place) == 1 and place[0][0]["spend"] is None and place[0][0]["spend_low"] is not None


# --- Oregon ------------------------------------------------------------------------------------


def test_oregon_a_client_has_a_row_for_each_quarter_it_reported(conn: Any, store: DirStore) -> None:
    site = Site("or")
    got = said(site, *SPENT)
    filed = {r["FilerID"]: r for r in said(site, oregon.FILERS, oregon.CLIENT, 2026)["rows"]}
    client = got["rows"][0]
    # A quarter not reported is no row, though the list says $0.00; a report of nothing is 0.
    filed_row = filed[client["FilerID"]]
    filed_row.update(Q1Filed="", Q2Filed="Filed", Q3Filed="Amended", Q4Filed="")
    client.update(Q1Exp=0.0, Q2Exp=0.0, Q3Exp=1234.56, Q4Exp=0.0)
    got["jsonExtra"] = json.dumps(
        [
            {
                "Key": f"Exp Q{q}",
                "Value": f"${sum(Decimal(str(r[f'Q{q}Exp'])) for r in got['rows']):,}",
            }
            for q in oregon.QUARTERS
        ]
    )
    say(site, *SPENT, got)
    say(site, oregon.FILERS, oregon.CLIENT, 2026, {
        **said(site, oregon.FILERS, oregon.CLIENT, 2026), "rows": list(filed.values()),
    })  # fmt: skip
    load(conn, store, "or", site)
    name = " ".join(client["BusinessName"].split())
    assert query(
        conn,
        "select period_start, period_end, expenses, compensation, own_funds, lobbyist_name,"
        " client_name_raw, client_state_id from core.lobby_reports where source_key like %s"
        " order by period_start",
        f"or:2026:c:{client['FilerID']}:%",
    ) == [
        [date(2026, 4, 1), date(2026, 6, 30), Decimal(0), None, False, name, name,
         str(client["FilerID"])],
        [date(2026, 7, 1), date(2026, 9, 30), Decimal("1234.56"), None, False, name, name,
         str(client["FilerID"])],
    ]  # fmt: skip


def test_oregon_a_lobbyists_own_spending_is_the_years_net_and_no_clients(
    conn: Any, store: DirStore
) -> None:
    site = Site("or")
    rows = said(site, *OWN)["rows"]
    below = [r for r in rows if r["TotalExpenditures"] < 0]
    above = [r for r in rows if r["TotalExpenditures"] > 0]
    assert below and above  # both are in the recording
    got = load(conn, store, "or", site)
    found = query(
        conn,
        "select filer_state_id, expenses, own_funds, org_id from core.lobby_reports"
        " where source_key like 'or:2025:l:%'",
    )
    amounts = {r[0]: r[1] for r in found}
    assert all(r[2] and r[3] is None for r in found)
    for row in above:
        assert amounts[f"l{row['FilerID']}"] == Decimal(str(row["TotalExpenditures"]))
    assert not any(f"l{row['FilerID']}" in amounts for row in below)
    assert got.counts["net_below_zero"] >= len(below)
    assert min(amounts.values()) == 0


def test_oregon_a_registration_is_a_row_for_each_year_it_stood(conn: Any, store: DirStore) -> None:
    site = Site("or")
    got = said(site, oregon.REGISTERED, oregon.LOBBYIST, 2024)
    base_row = next(r for r in got["rows"] if r["RegistrationStatus"] == "Expired")
    none = "/Date(-62135568000000)/"

    def at(day: str) -> str:
        return f"/Date({int(datetime.fromisoformat(day).timestamp() * 1000)})/"

    def row(client: str, status: str, made: str, ended: str | None = None) -> dict[str, Any]:
        dates = {"RegistrationDate": at(made), "DateTerminated": at(ended) if ended else none}
        return {**base_row, "BusinessName": client, "RegistrationStatus": status, **dates}

    got["rows"] += [
        row("Test Whole", "Expired", "2024-01-05T12:00:00-08:00"),
        row("Test Ended", "Terminated", "2024-01-05T12:00:00-08:00", "2024-06-01T12:00:00-07:00"),
        # 11:30 PM Pacific on the last day of 2024 is 2025 in UTC.
        row("Test Night", "Terminated", "2024-01-05T12:00:00-08:00", "2024-12-31T23:30:00-08:00"),
        row("Test Again", "Terminated", "2025-02-01T12:00:00-08:00", "2025-03-01T12:00:00-08:00"),
        row("Test Again", "Terminated", "2025-05-01T12:00:00-07:00", "2025-06-01T12:00:00-07:00"),
        row("Test Unconfirmed", "Unconfirmed", "2025-02-01T12:00:00-08:00"),
    ]
    got["total"] = len(got["rows"])
    say(site, oregon.REGISTERED, oregon.LOBBYIST, 2024, got)
    load(conn, store, "or", site)
    assert query(
        conn,
        "select client_name_raw, period_start, period_end, expenses, compensation"
        " from core.lobby_reports where client_name_raw like 'Test %' order by 1, 2",
    ) == [
        ["Test Again", date(2025, 1, 1), date(2025, 6, 1), None, None],
        ["Test Whole", date(2025, 1, 1), date(2025, 12, 31), None, None],
    ]


def test_oregon_a_long_list_is_read_in_pages(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site("or")
    whole = {url: json.loads(b) for url, b in site.pages.items() if "GetGridData" in url}
    lists = [(oregon.REGISTERED, oregon.LOBBYIST, "2024-2025", 2024)]
    lists += [(oregon.REGISTERED, oregon.LOBBYIST, "2026-2027", 2026)]
    lists += [
        (*k, p, y) for k in oregon.LISTS for p, y in (("2024-2025", 2025), ("2026-2027", 2026))
    ]
    old = {asked: whole[oregon.list_url(*asked, 1)] for asked in lists}
    load(conn, store, "or")
    before = stored(conn, "or")
    monkeypatch.setattr(oregon, "PAGE", 7)
    for asked, got in old.items():
        for at in range(max(1, -(-len(got["rows"]) // 7))):
            part = {**got, "rows": got["rows"][at * 7 : at * 7 + 7]}
            site.pages[oregon.list_url(*asked, at + 1)] = json.dumps(part).encode()
    load(conn, store, "or", site)
    assert stored(conn, "or") == before
    # A page that repeats the one before it hides the rows it should have had.
    first, second = (oregon.list_url(*lists[1], n) for n in (1, 2))
    site.pages[second] = site.pages[first]
    got = run(conn, store, "or", site)
    assert [e["where"] for e in got.errors] == ["2026"]
    assert re.search("listed twice|rows, and the list says", got.errors[0]["message"])
    assert stored(conn, "or") == before


def change(site: Site, asked: tuple[str, str, int], edit: Callable[[dict[str, Any]], None]) -> Site:
    got = said(site, *asked)
    edit(got)
    say(site, *asked, got)
    return site


@pytest.mark.parametrize(
    ("asked", "edit", "words"),
    [
        (SPENT, lambda g: [r.pop("Q3Exp") for r in g["rows"]], "no column Q3Exp"),
        (REGISTERED, lambda g: [r.pop("FilerID") for r in g["rows"]], "no column FilerID"),
        (SPENT, lambda g: g["rows"][0].update(Year=2019), "of 2019"),
        (REGISTERED, lambda g: g["rows"][0].update(RegistrationPeriod="2018-2019"), "2018-2019"),
        (SPENT, lambda g: g["rows"][0].update(Q1Exp=99999999.0), "Exp Q1 is"),
        (SPENT, lambda g: g["rows"].pop(), "and the list says"),
        (SPENT, lambda g: g.update(rows=[], total=0), "do not name the same filers"),
        (REGISTERED, lambda g: g.update(rows=[], total=0), "an empty list"),
    ],
)
def test_oregon_an_answer_that_is_not_what_was_asked_changes_nothing(
    conn: Any, store: DirStore, asked: Any, edit: Any, words: str
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    got = run(conn, store, "or", change(Site("or"), asked, edit))
    assert [e["where"] for e in got.errors] == ["2026"]
    assert words in got.errors[0]["message"]
    assert stored(conn, "or") == before


def test_oregon_a_status_not_seen_before_keeps_the_stored_row(conn: Any, store: DirStore) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")

    def edit(got: dict[str, Any]) -> None:
        next(r for r in got["rows"] if r["RegistrationStatus"] == "Active").update(
            RegistrationStatus="Suspended"
        )

    got = load(conn, store, "or", change(Site("or"), REGISTERED, edit))
    assert got.counts["lines_unread"] == 1 and got.counts["reports_kept"] == 1
    assert not got.counts["reports_missed"] and not got.counts["reports_removed"]
    assert stored(conn, "or") == before


def test_oregon_a_year_no_longer_offered_keeps_its_rows(conn: Any, store: DirStore) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    site = Site("or")
    site.pages[oregon.SEARCH] = site.pages[oregon.SEARCH].replace(b"<option>2025</option>", b"")
    got = run(conn, store, "or", site)
    assert "not offered any more" in got.errors[0]["message"]
    assert stored(conn, "or") == before


FILED = (oregon.FILERS, oregon.CLIENT, 2026)


def of(got: dict[str, Any], filer: int) -> dict[str, Any]:
    row: dict[str, Any] = next(r for r in got["rows"] if r["FilerID"] == filer)
    return row


def summed(got: dict[str, Any]) -> None:
    """State the clients' sums the rows now have, as the agency does: a null adds nothing."""
    got["jsonExtra"] = json.dumps([
        {"Key": f"Exp Q{q}",
         "Value": f"${sum(Decimal(str(r[f'Q{q}Exp'] or 0)) for r in got['rows']):,.2f}"}
        for q in oregon.QUARTERS
    ])  # fmt: skip


def spender() -> int:
    """A client of 2026 with an amount in its second quarter."""
    return next(int(r["FilerID"]) for r in said(Site("or"), *SPENT)["rows"] if r["Q2Exp"] > 0)


def withdrawn(client: int) -> Site:
    """The client's second quarter gone from both lists."""

    def spent(got: dict[str, Any]) -> None:
        of(got, client).update(Q2Exp=0.0)
        summed(got)

    site = change(Site("or"), SPENT, spent)
    return change(site, FILED, lambda got: of(got, client).update(Q2Filed=""))


GONE = "select count(*) from core.lobby_reports where removed_at is not null"
NOON = datetime.fromisoformat("2026-12-23T12:00:00+00:00")


def test_oregon_a_withdrawn_report_goes_after_the_second_read(conn: Any, store: DirStore) -> None:
    load(conn, store, "or")
    client = spender()
    got = load(conn, store, "or", withdrawn(client), now=NOON)
    assert got.counts["reports_missed"] == 1 and one(conn, GONE) == 0
    got = load(conn, store, "or", withdrawn(client), now=NOON + timedelta(hours=21))
    assert got.counts["reports_removed"] == 1 and one(conn, GONE) == 1


def test_oregon_allow_loss_removes_what_an_unchanged_answer_lacks(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "or")
    client = spender()
    load(conn, store, "or", withdrawn(client), now=NOON)
    got = load(conn, store, "or", withdrawn(client), now=NOON + timedelta(hours=1), allow_loss=True)
    assert got.counts["reports_removed"] == 1 and one(conn, GONE) == 1


def test_oregon_allow_loss_reads_a_year_that_rests() -> None:
    class Asked(Exception):
        pass

    class Fetch:
        run = type("Run", (), {"id": 1, "counts": Counter()})()

        def get(self, url: str, **_: Any) -> Any:
            raise Asked

    state = oregon.Oregon()
    state.slices(2022, TODAY)
    last = {"digest": "x", "checked": "2026-4", "rows": {}}
    assert state.read("2022", 2022, Fetch(), last) is None  # type: ignore[arg-type]
    state.allow_loss = True
    with pytest.raises(Asked):
        state.read("2022", 2022, Fetch(), last)  # type: ignore[arg-type]


def test_oregon_an_amount_that_cannot_be_read_keeps_the_stored_one(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    client = spender()

    def blank(got: dict[str, Any]) -> None:
        of(got, client).update(Q2Exp=None)
        summed(got)

    got = load(conn, store, "or", change(Site("or"), SPENT, blank), now=NOON)
    assert got.counts["lines_unread"] == 1 and got.counts["reports_kept"] == 1
    assert stored(conn, "or") == before
    # Nor does a second read, or --allow-loss, take it.
    load(conn, store, "or", change(Site("or"), SPENT, blank), now=NOON + timedelta(hours=30))
    load(conn, store, "or", change(Site("or"), SPENT, blank), allow_loss=True)
    assert stored(conn, "or") == before


def test_oregon_a_lobbyists_total_that_cannot_be_read_keeps_the_stored_one(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")

    def blank(got: dict[str, Any]) -> None:
        next(r for r in got["rows"] if r["TotalExpenditures"] > 0).update(TotalExpenditures=None)
        ours = sum(Decimal(str(r["TotalExpenditures"] or 0)) for r in got["rows"])
        got["jsonExtra"] = json.dumps([{"Key": "Total Net Expenditures", "Value": f"${ours:,.2f}"}])

    for hours in (0, 30):
        site = change(Site("or"), OWN, blank)
        got = load(conn, store, "or", site, now=NOON + timedelta(hours=hours))
    assert got.counts["lines_unread"] == 1 or got.counts["slices_unchanged"]
    assert stored(conn, "or") == before


def test_oregon_an_amount_with_no_filed_report_keeps_the_stored_row(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    client = spender()
    site = change(Site("or"), FILED, lambda got: of(got, client).update(Q2Filed=""))
    got = load(conn, store, "or", site)
    assert got.counts["lines_unread"] == 1 and got.counts["reports_kept"] == 1
    assert not got.counts["reports_missed"]
    assert stored(conn, "or") == before


@pytest.mark.parametrize("filer", [oregon.CLIENT, oregon.LOBBYIST])
def test_oregon_a_quarter_nobody_filed_that_has_amounts_is_refused(
    conn: Any, store: DirStore, filer: str
) -> None:
    def blank(got: dict[str, Any]) -> None:
        for row in got["rows"]:
            row.update({f"Q{q}Filed": "" for q in ((1,) if filer == oregon.CLIENT else (1, 2, 3))})

    site = change(Site("or"), (oregon.FILERS, filer, 2026), blank)
    first = run(conn, store, "or", site)  # also the first time the year is read
    assert [e["where"] for e in first.errors] == ["2026"]
    assert "no report filed" in first.errors[0]["message"]
    load(conn, store, "or")
    before = stored(conn, "or")
    assert [e["where"] for e in run(conn, store, "or", site).errors] == ["2026"]
    assert stored(conn, "or") == before


def test_oregon_a_quarter_with_far_fewer_reports_is_refused(conn: Any, store: DirStore) -> None:
    """The lobbyists' quarters blank while their totals stay: no amount contradicts it."""
    load(conn, store, "or")
    before = stored(conn, "or")
    asked = (oregon.FILERS, oregon.LOBBYIST, 2026)

    def blank(got: dict[str, Any]) -> None:
        for row in got["rows"]:
            row.update(Q1Filed="")

    site = change(Site("or"), asked, blank)
    got = run(conn, store, "or", site)
    assert [e["where"] for e in got.errors] == ["2026"] and "Q1" in got.errors[0]["message"]
    assert stored(conn, "or") == before


@pytest.mark.parametrize("asked", [REGISTERED, SPENT, FILED, (oregon.SPENT, oregon.LOBBYIST, 2026)])
def test_oregon_an_empty_list_is_refused_the_first_time_too(
    conn: Any, store: DirStore, asked: tuple[str, str, int]
) -> None:
    site = change(Site("or"), asked, lambda g: g.update(rows=[], total=0))
    got = run(conn, store, "or", site)
    assert [e["where"] for e in got.errors] == ["2026"]
    assert (
        one(conn, "select count(*) from core.lobby_reports where period_start >= '2026-01-01'") == 0
    )


def test_oregon_both_expenditure_lists_can_be_empty_only_until_a_quarter_ends(
    conn: Any, store: DirStore
) -> None:
    site = Site("or")
    for result, filer in oregon.LISTS:
        change(site, (result, filer, 2026), lambda g: g.update(rows=[], total=0))
    late = base.run_state(conn, site, store, oregon.Oregon(), date(2026, 4, 1))
    assert "an empty list" in late.errors[0]["message"]
    early = base.run_state(conn, site, store, oregon.Oregon(), date(2026, 3, 31))
    assert not early.errors
    kinds = query(conn, "select distinct split_part(source_key, ':', 3) from core.lobby_reports"
                  " where source_key like 'or:2026:%'")  # fmt: skip
    assert kinds == [["r"]]


def test_oregon_a_filer_with_two_filing_records_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store, "or")

    def twice(got: dict[str, Any]) -> None:
        got["rows"].insert(0, {**got["rows"][0], "Q1Filed": "", "Q2Filed": "", "Q3Filed": ""})
        got["total"] += 1

    before = stored(conn, "or")
    got = run(conn, store, "or", change(Site("or"), FILED, twice))
    assert [e["where"] for e in got.errors] == ["2026"]
    assert "named twice" in got.errors[0]["message"]
    assert stored(conn, "or") == before


def paged(site: Site, asked: tuple[str, str, int], size: int) -> list[str]:
    """The list cut into pages of `size`: their addresses. `oregon.PAGE` must be `size`."""
    result, filer, year = asked
    period = "2024-2025" if year < 2026 else "2026-2027"
    whole = json.loads(next(
        b for u, b in site.pages.items()
        if f"ResultType%22%3A%22{result}%22" in u and f"FilerType%22%3A%22{filer}%22" in u
        and period in u and f"FromYear%22%3A%22{year}%22" in u
    ))  # fmt: skip
    urls = []
    for at in range(-(-len(whole["rows"]) // size)):
        urls.append(oregon.list_url(result, filer, period, year, at + 1))
        part = {**whole, "rows": whole["rows"][at * size : at * size + size]}
        site.pages[urls[-1]] = json.dumps(part).encode()
    return urls


def all_paged(size: int) -> tuple[Site, list[str]]:
    """Every list in pages, and the pages of the 2026 registrations."""
    site = Site("or")
    for year in (2025, 2026):
        for result, filer in oregon.LISTS:
            paged(site, (result, filer, year), size)
    paged(site, (oregon.REGISTERED, oregon.LOBBYIST, 2024), size)
    return site, paged(site, REGISTERED, size)


def test_oregon_a_registration_on_two_pages_with_two_statuses_is_refused(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    monkeypatch.setattr(oregon, "PAGE", 20)
    site, (first, second) = all_paged(20)
    moved = next(r for r in json.loads(site.pages[first])["rows"]
                 if r["RegistrationStatus"] == "Active")  # fmt: skip
    page = json.loads(site.pages[second])
    # It moved past the edge between the two requests, and another row went to the first page.
    page["rows"][0] = {**moved, "RegistrationStatus": "Terminated",
                       "DateTerminated": moved["RegistrationDate"]}  # fmt: skip
    site.pages[second] = json.dumps(page).encode()
    got = run(conn, store, "or", site)
    assert [e["where"] for e in got.errors] == ["2026"]
    assert "listed twice" in got.errors[0]["message"]
    assert stored(conn, "or") == before


def answering(site: Site, change_page: Callable[[str, int, dict[str, Any]], None]) -> Site:
    """The site, with each answer to a list changed by its address and how often it was asked."""
    ask = site.get

    def get(url: str, **how: Any) -> Any:
        got = ask(url, **how)
        if "GetGridData" not in url:
            return got
        page = json.loads(got.body)
        change_page(url, site.asked.count(url), page)
        return replace(got, body=json.dumps(page).encode())

    site.get = get  # type: ignore[method-assign]
    return site


def test_oregon_a_list_that_never_holds_still_is_refused(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One row went and another came: the length is the same, and no row is on two pages."""
    load(conn, store, "or")
    before = stored(conn, "or")
    monkeypatch.setattr(oregon, "PAGE", 20)
    site, (first, _) = all_paged(20)

    def came(url: str, times: int, page: dict[str, Any]) -> None:
        if url == first:
            page["rows"][3]["BusinessName"] = f"Came {times}"

    got = run(conn, store, "or", answering(site, came))
    assert [e["where"] for e in got.errors] == ["2026"]
    assert "changed while it was read" in got.errors[0]["message"]
    assert site.asked.count(first) == 2 * oregon.TRIES
    assert stored(conn, "or") == before


def test_oregon_a_list_that_moved_once_is_read_again(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    monkeypatch.setattr(oregon, "PAGE", 20)
    site, (first, second) = all_paged(20)
    hidden = json.loads(site.pages[second])["rows"][0]

    def edge(url: str, times: int, page: dict[str, Any]) -> None:
        # The first time, rows of one name fall on the two pages in two orders.
        if url == first and times == 1:
            page["rows"][5] = hidden

    load(conn, store, "or", answering(site, edge))
    assert site.asked.count(first) == 3
    assert stored(conn, "or") == before


def test_oregon_the_order_of_a_list_is_no_change(conn: Any, store: DirStore) -> None:
    load(conn, store, "or")
    cursor = query(conn, "select cursor, updated_at from ingest.cursors")
    got = load(
        conn, store, "or", answering(Site("or"), lambda url, times, page: page["rows"].reverse())
    )
    assert got.counts["slices_unchanged"] == 2
    assert query(conn, "select cursor, updated_at from ingest.cursors") == cursor


@pytest.mark.parametrize("status", [401, 403, 429])
@pytest.mark.parametrize("at", [0, 3])
def test_oregon_a_refusal_ends_the_runs_requests(
    conn: Any, store: DirStore, status: int, at: int
) -> None:
    load(conn, store, "or")
    before = stored(conn, "or")
    site = Site("or")
    ask = site.get

    def get(url: str, **how: Any) -> Any:
        got = ask(url, **how)
        return replace(got, status=status, body=b"no") if len(site.asked) == at + 1 else got

    site.get = get  # type: ignore[method-assign]
    got = run(conn, store, "or", site)
    assert len(site.asked) == at + 1 == got.counts["requests"]
    assert [e["where"] for e in got.errors] == ["2025", "2026"]
    assert all(f"HTTP {status}" in e["message"] for e in got.errors)
    assert stored(conn, "or") == before


class Answers:
    """The recorder's source: what it asks, and what it saves."""

    def __init__(self, site: Site) -> None:
        self.site, self.asked, self.saved = site, Counter[str](), dict[str, bytes]()

    def body(self, url: str) -> bytes:
        self.asked[url] += 1
        assert self.asked[url] < 5, "the same page again and again"
        return self.site.pages[url]

    def save(self, url: str, body: bytes) -> None:
        self.saved[url] = body


def test_the_recorder_reads_each_page_and_refuses_a_short_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(oregon, "PAGE", 20)
    site, (first, second) = all_paged(20)
    rec = Answers(site)
    record.record_oregon(rec, ["2026"])  # type: ignore[arg-type]
    assert rec.asked[second] == 1
    kept = json.loads(rec.saved[first])
    assert 0 < kept["total"] == len(kept["rows"]) <= 34
    page = json.loads(site.pages[first])
    page["rows"] = page["rows"][:10]
    site.pages[first] = json.dumps(page).encode()
    rec = Answers(site)
    with pytest.raises(base.SourceError):
        record.record_oregon(rec, ["2026"])  # type: ignore[arg-type]
    assert not any("GetGridData" in url for url in rec.saved)


def test_what_changed_compares_only_the_oregon_organizations_with_both_years(
    conn: Any, store: DirStore
) -> None:
    """Ten organizations with a large amount and none the year before do not hide the eleventh."""
    load(conn, store, "or")
    cur = conn.cursor()

    def report(n: int, year: int, amount: int | None) -> None:
        org = f"00000000-0000-4022-8000-{n:012d}"
        cur.execute("insert into core.orgs (id, name, normalized_name) values (%s, %s, %s)"
                    " on conflict do nothing", (org, f"Test Org {n}", f"test org {n}"))  # fmt: skip
        cur.execute(
            "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
            " lobbyist_name, period_start, period_end, expenses, source_key, filer_key,"
            " filer_state_id, source_url, content_hash) values (%s, %s, %s, %s, %s, %s, %s, %s,"
            " %s, %s, 'https://example.test', 'x')",
            (OR.jurisdiction, org, f"Test Org {n}", f"Test Org {n}", date(year, 1, 1),
             date(year, 3, 31), amount, f"or:{year}:c:9{n:04d}:1", f"or-c9{n:04d}", f"c9{n:04d}"),
        )  # fmt: skip

    for n in range(1, 11):
        report(n, 2026, 900_000 + n)
        report(n, 2025, None)
    report(11, 2025, 100_000)
    report(11, 2026, 150_000)
    conn.commit()
    rollups.register(conn, OR.jurisdiction, OR.source)
    rollups.refresh(conn, place=OR.jurisdiction)
    rows = one(
        conn,
        "select changes->'rows' from core.lobby_jurisdiction_periods"
        " where jurisdiction_id = %s and period_start = '2026-01-01'",
        OR.jurisdiction,
    )
    assert rows[0]["name"] == "Test Org 11"
    assert (rows[0]["now"], rows[0]["before"]) == (150_000, 100_000)
    assert all(r["now"] is not None and r["before"] is not None for r in rows)
    # Nothing changed: nothing is written.
    was = query(conn, "select ctid::text, xmin::text from core.lobby_jurisdiction_periods")
    assert rollups.refresh(conn, place=OR.jurisdiction) is None
    assert query(conn, "select ctid::text, xmin::text from core.lobby_jurisdiction_periods") == was


def test_the_rollup_compares_both_years_where_the_page_says_so() -> None:
    labels = (Path(__file__).parents[3] / "apps/web/lib/data/lobbyingLabels.ts").read_text()
    line = next(x for x in labels.splitlines() if "const comparesBothYears" in x)
    assert set(re.findall(r'place === "(\w\w)"', line)) == {
        re.sub(r".*state:(\w\w)/.*", r"\1", j) for j in rollups.BOTH_YEARS
    }


# --- Louisiana ---------------------------------------------------------------------------------


def la_rows(change_rows: Callable[[list[dict[str, str]]], list[dict[str, str]]]) -> Site:
    site = Site("la")
    table = rows_of(site.pages[louisiana.EXPORT])
    found = change_rows([dict(zip(table[0], r, strict=True)) for r in table[1:]])
    site.pages[louisiana.EXPORT] = as_csv([table[0], *([r[h] for h in table[0]] for r in found)])
    return site


def test_louisiana_pay_is_the_category_and_only_where_the_client_pays(
    conn: Any, store: DirStore
) -> None:
    site = Site("la")
    named = rows_of(site.pages[louisiana.EXPORT])
    like = dict(zip(named[0], named[1], strict=True))
    like[louisiana.YEARS] = "2027: Legislative, 2026: Legislative"
    like[louisiana.DATES], like[louisiana.PAID] = "Active: 03/01/2026 - current", "Yes"
    made = [
        {**like, louisiana.CLIENT: "Test Least", louisiana.PAY: "$24,999 or less"},
        {**like, louisiana.CLIENT: "Test Middle", louisiana.PAY: "$50,000 - $99,999",
         louisiana.DATES: "Active: 02/01/2019 - 06/30/2026"},
        {**like, louisiana.CLIENT: "Test Most", louisiana.PAY: "$250,000 or more"},
        {**like, louisiana.CLIENT: "Test Not Paid", louisiana.PAID: "No"},
        {**like, louisiana.CLIENT: "Test Next Year", louisiana.YEARS: "2027: Legislative"},
        # Listed twice: one category is one amount, and two are not added but span both.
        {**like, louisiana.CLIENT: "Test Twice", louisiana.PAY: "$25,000 - $49,999"},
        {**like, louisiana.CLIENT: "Test Twice", louisiana.PAY: "$25,000 - $49,999",
         louisiana.DATES: "Active: 01/15/2026 - current"},
        {**like, louisiana.CLIENT: "Test Unclear", louisiana.PAY: "$25,000 - $49,999"},
        {**like, louisiana.CLIENT: "Test Unclear", louisiana.PAY: "$50,000 - $99,999"},
        # Two lines that disagree on who pays: the pay that is given stands.
        {**like, louisiana.CLIENT: "Test Who Pays", louisiana.PAY: "$25,000 - $49,999"},
        {**like, louisiana.CLIENT: "Test Who Pays", louisiana.PAID: "No"},
    ]  # fmt: skip
    got = load(conn, store, "la", la_rows(lambda rows: rows + made))
    assert query(
        conn,
        "select client_name_raw, period_start, period_end, compensation_low, compensation_high,"
        " compensation, expenses from core.lobby_reports where client_name_raw like 'Test %'"
        " order by 1",
    ) == [
        ["Test Least", date(2026, 3, 1), date(2026, 12, 31), 0, 24999, None, None],
        ["Test Middle", date(2026, 1, 1), date(2026, 6, 30), 50000, 99999, None, None],
        ["Test Most", date(2026, 3, 1), date(2026, 12, 31), 250000, None, None, None],
        ["Test Not Paid", date(2026, 3, 1), date(2026, 12, 31), None, None, None, None],
        ["Test Twice", date(2026, 1, 15), date(2026, 12, 31), 25000, 49999, None, None],
        ["Test Unclear", date(2026, 3, 1), date(2026, 12, 31), 25000, 99999, None, None],
        ["Test Who Pays", date(2026, 3, 1), date(2026, 12, 31), 25000, 49999, None, None],
    ]
    assert got.counts["pay_unclear"] == 1 and got.counts["not_this_year"] >= 1


def test_louisiana_a_namesake_changes_nobodys_id_and_doubles_no_pay(
    conn: Any, store: DirStore
) -> None:
    """The list gives no id, so a lobbyist is the name. A second person of one name, at another
    address, comes and goes."""
    live_rows = (
        "select source_key, filer_key, compensation_low, compensation_high from core.lobby_reports"
        " where removed_at is null order by 1"
    )
    load(conn, store, "la")
    before = query(conn, live_rows)

    def namesake(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        like = {**rows[0], "LobbyistStreet": "Elsewhere", louisiana.PAID: "Yes",
                louisiana.PAY: "$25,000 - $49,999", louisiana.YEARS: "2026: Legislative",
                louisiana.DATES: "Active: 02/01/2026 - current"}  # fmt: skip
        return [*rows, {**rows[0], "LobbyistStreet": "Elsewhere"},
                {**like, louisiana.CLIENT: "Test Namesake"}]  # fmt: skip

    load(conn, store, "la", la_rows(namesake))
    found = query(conn, live_rows)
    assert [r for r in found if r in before] == before and len(found) == len(before) + 1
    load(conn, store, "la")  # gone again: its own registration stays, as anyone's does
    assert query(conn, live_rows) == found


def test_louisiana_one_who_left_the_list_keeps_the_years_row(conn: Any, store: DirStore) -> None:
    load(conn, store, "la")
    before = stored(conn, "la")
    now = datetime.fromisoformat("2026-12-23T12:00:00+00:00")
    for hours in (0, 30):
        site = la_rows(lambda rows: rows[1:])
        got = load(conn, store, "la", site, now=now + timedelta(hours=hours))
        assert not got.counts["reports_removed"] and not got.counts["reports_missed"]
    assert stored(conn, "la") == before


def test_louisiana_columns_are_found_by_name(conn: Any, store: DirStore) -> None:
    load(conn, store, "la")
    before = stored(conn, "la")
    moved = Site("la")
    moved.edit("LobbyistListsExport", turned)
    load(conn, store, "la", moved)
    assert stored(conn, "la") == before
    missing = Site("la")
    missing.edit("LobbyistListsExport", renamed(louisiana.PAY))
    refused(conn, store, "la", missing, f"no column {louisiana.PAY}")


def test_louisiana_a_shorter_list_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store, "la")
    refused(conn, store, "la", la_rows(lambda rows: rows[: len(rows) // 2]), "may be cut")


def test_louisiana_an_unread_line_removes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, "la")
    before = stored(conn, "la")

    def damage(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        return [{**rows[0], louisiana.PAY: "a new category"}, *rows[1:]]

    got = load(conn, store, "la", la_rows(damage))
    assert got.counts["lines_unread"] == 1
    assert stored(conn, "la") == before


def test_louisiana_an_unread_line_of_a_pair_listed_twice_keeps_its_row(
    conn: Any, store: DirStore
) -> None:
    def twice(second: str) -> Site:
        def add(rows: list[dict[str, str]]) -> list[dict[str, str]]:
            like = {**rows[0], louisiana.CLIENT: "Test Twice"}
            like[louisiana.YEARS] = "2026: Legislative"
            return [*rows, {**like, louisiana.DATES: "Active: 06/01/2026 - current"},
                    {**like, louisiana.DATES: second}]  # fmt: skip

        return la_rows(add)

    load(conn, store, "la", twice("Active: 01/15/2026 - current"))
    before = stored(conn, "la")
    got = load(conn, store, "la", twice("since January"))
    assert got.counts["lines_unread"] == 1
    assert stored(conn, "la") == before


def test_louisiana_allow_loss_works_on_an_unchanged_list(conn: Any, store: DirStore) -> None:
    load(conn, store, "la")
    site = la_rows(lambda rows: rows[1:])
    load(conn, store, "la", site)
    assert one(conn, GONE) == 0
    got = load(conn, store, "la", site, allow_loss=True)
    assert got.counts["reports_removed"] == 1 and one(conn, GONE) == 1
    after = stored(conn, "la")
    load(conn, store, "la", site)
    load(conn, store, "la", site, allow_loss=True)
    assert stored(conn, "la") == after


@pytest.mark.parametrize(
    "damage",
    [
        {louisiana.PAY: "a new category", louisiana.PAID: "Yes"},
        {louisiana.DATES: "since January"},
        {louisiana.DATES: "", louisiana.CLIENT: ""},
        {louisiana.DATES: "", louisiana.LAST: "", louisiana.FIRST: "", louisiana.MIDDLE: ""},
    ],
)
def test_louisiana_allow_loss_keeps_a_line_that_cannot_be_read(
    conn: Any, store: DirStore, damage: dict[str, str]
) -> None:
    load(conn, store, "la")
    before = stored(conn, "la")
    site = la_rows(lambda rows: [{**rows[0], **damage}, *rows[1:]])
    got = load(conn, store, "la", site, allow_loss=True)
    assert got.counts["lines_unread"] == 1
    assert stored(conn, "la") == before


def test_louisiana_a_registration_the_client_does_not_pay_needs_no_category(
    conn: Any, store: DirStore
) -> None:
    def unpaid(rows: list[dict[str, str]]) -> list[dict[str, str]]:
        like = {**rows[0], louisiana.PAID: "No", louisiana.PAY: "",
                louisiana.YEARS: "2026: Legislative",
                louisiana.DATES: "Active: 02/01/2026 - current"}  # fmt: skip
        return [*rows, *({**like, louisiana.CLIENT: f"Test Unpaid {n}"} for n in range(30))]

    got = load(conn, store, "la", la_rows(unpaid))
    assert got.counts["lines_unread"] == 0
    assert query(
        conn,
        "select count(*)::int, count(compensation_low)::int from core.lobby_reports"
        " where client_name_raw like 'Test Unpaid %'",
    ) == [[30, 0]]


def test_the_recordings_hold_no_contact() -> None:
    rows = list(csv.DictReader(io.StringIO(Site("la").pages[louisiana.EXPORT].decode())))
    private = [c for c in rows[0] if re.search(r"(Street|City|State|Zip|Phone)$", c)]
    assert len(private) == 9 and all(r[c] in ("", "REDACTED") for r in rows for c in private)
    text = b"".join(Site("or").pages.values()).decode()
    assert "@" not in text and not re.search(r"\b\d{3}-\d{3}-\d{4}\b", text)
