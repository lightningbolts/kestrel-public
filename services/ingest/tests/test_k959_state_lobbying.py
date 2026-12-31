"""State lobbying for Colorado, Illinois and Texas (K-959, decision 0861), from recorded fixtures
only (AGENTS.md rule 14): `python -m kestrel_ingest.lobbying.states.record` with two Colorado
fiscal years (2023-2024, 2025-2026), Illinois 2025 and 2026, and Texas 2025 and 2026."""

from __future__ import annotations

import gzip
import io
import json
import re
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, live, record, texas
from kestrel_ingest.lobbying.states.colorado import Colorado, bill, position
from kestrel_ingest.lobbying.states.illinois import Illinois
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "states"
TODAY = date(2026, 12, 22)


class Site:
    """The recorded answers by URL. Texas files answer 304 to their own validator."""

    def __init__(self, state: str) -> None:
        manifest = json.loads((FIXTURES / state / "manifest.json").read_text())
        self.pages = {
            url: gzip.decompress((FIXTURES / state / name).read_bytes())
            for name, url in manifest.items()
        }
        self.asked: list[str] = []
        self.stamps: dict[str, str] = {}

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None,
        accept_gzip: bool = False,
    ) -> Response:  # fmt: skip
        self.asked.append(url)
        if url not in self.pages:
            assert url.endswith(".xlsx"), f"an unrecorded request: {url}"
            return Response(url, 404, "text/html", b"not found")
        stamp = self.stamps.get(url, "Tue, 22 Dec 2026 20:35:11 GMT")
        if url.endswith(".xlsx") and last_modified == stamp:
            return Response(url, 304, None, b"", None, stamp)
        return Response(url, 200, "application/json", self.pages[url], None, stamp)

    def urls(self, dataset: str, year: str) -> tuple[str, list[str]]:
        """One dataset's totals URL and its page URLs, in order, for one year."""
        found = {
            url: parse_qs(urlsplit(url).query) for url in self.pages
            if dataset in url and year in parse_qs(urlsplit(url).query)["$where"][0]
        }  # fmt: skip
        paged = sorted((int(q["$offset"][0]), url) for url, q in found.items() if "$offset" in q)
        (totals,) = [url for url, q in found.items() if "$offset" not in q]
        return totals, [url for _, url in paged]

    def settle(self, dataset: str, year: str) -> None:
        """Make the dataset's totals what its pages add up to, as the real source's are."""
        totals, paged = self.urls(dataset, year)
        rows = [row for url in paged for row in json.loads(self.pages[url])]
        columns = [c for c in json.loads(self.pages[totals])[0]]
        added = {c: str(sum(Decimal(r[c]) for r in rows)) for c in columns}
        self.pages[totals] = json.dumps([added]).encode()

    def edit(self, dataset: str, year: str, change: Any) -> None:
        """Change one dataset's rows for one year; its pages and totals follow."""
        _, paged = self.urls(dataset, year)
        rows = [row for url in paged for row in json.loads(self.pages[url])]
        change(rows)
        assert len(rows) < len(paged) * record.PAGE
        for n, url in enumerate(paged):
            part = rows[n * record.PAGE : (n + 1) * record.PAGE]
            self.pages[url] = json.dumps(part).encode()
        self.settle(dataset, year)


class CO(Colorado):
    def slices(self, floor: int, today: date) -> list[str]:
        self.today = today
        return ["2023-2024", "2025-2026"]


class IL(Illinois):
    def slices(self, floor: int, today: date) -> list[str]:
        return ["2025", "2026"]


def co() -> CO:
    return CO(page=record.PAGE, only=record.CO_ONLY, only_expenses=record.CO_ONLY_EXPENSES)


def il() -> IL:
    return IL(page=record.PAGE, only=record.IL_ONLY)


class TX(texas.Texas):
    def slices(self, floor: int, today: date) -> list[str]:
        return ["2025", "2026", "2027"]  # 2027 has no file yet


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    # This copy is the test's own: other files' lobbying rows leave it, so the counts are its own.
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
        for state in (co(), il(), TX()):
            ensure_state(c, state.abbr)
            for year in (2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026):
                add_session(c, state.jurisdiction, f"{year}A", "regular", date(year, 1, 10))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def query(conn: Any, sql: str, *args: Any) -> list[list[Any]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [list(r) for r in cur.fetchall()] if cur.description else []
    conn.commit()
    return out


def one(conn: Any, sql: str, *args: Any) -> Any:
    got = query(conn, sql, *args)
    return got[0][0] if got else None


def add_session(conn: Any, jid: str, identifier: str, kind: str, start: date) -> str:
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, %s, true, %s)"
        " on conflict (jurisdiction_id, identifier) do update set name = excluded.name"
        " returning id",
        (jid, identifier, identifier, kind, start),
    )
    return str(cur.fetchone()[0])


def add_bill(conn: Any, jid: str, session: str, bill_type: str, number: int) -> str:
    run = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        jid,
    )
    sid = one(
        conn, "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        jid, session,
    )  # fmt: skip
    if sid is None:
        sid = add_session(conn, jid, session, "special", date(int(session[:4]), 8, 1))
    return str(
        one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at, last_run_id)"
            " values (%s, %s, %s, %s, %s, 'A bill', 'introduced', %s, now(), %s) returning id",
            jid,
            sid,
            bill_type,
            number,
            f"{bill_type} {number}",
            f"{jid}{session}{bill_type}{number}".encode(),
            run,
        )  # fmt: skip
    )


def load(conn: Any, store: DirStore, state: Any, site: Site) -> Any:
    run = base.run_state(conn, site, store, state, TODAY)
    assert not run.errors, run.errors
    return run


def versions(conn: Any) -> list[list[Any]]:
    return query(conn, "select source_key, xmin::text from core.lobby_reports order by 1") + query(
        conn,
        "select org_id::text, bill_id::text, xmin::text from core.lobby_bill_links"
        " order by 1, 2",
    )  # fmt: skip


def recorded(site: Site, dataset: str) -> list[dict[str, Any]]:
    return [r for url, body in site.pages.items() if dataset in url and "offset" in url
            for r in json.loads(body)]  # fmt: skip


# --- pure parsing -----------------------------------------------------------------------------


def test_positions_are_normalized() -> None:
    assert position("Supporting 01/24/2025 to 06/30/2025") == "support"
    assert position("Opposing 03/19/2021 to 06/30/2021") == "oppose"
    assert position("Amending 02/20/2026 to 06/30/2026") == "amend"
    assert position("Monitoring") == "monitor"
    assert position("") == "other"


def test_a_colorado_number_states_its_type_and_session() -> None:
    feb = date(2026, 2, 1)
    assert bill("HB26-1158", feb) == {
        "bill": "HB26-1158", "session": "2026A", "type": "HB", "number": 1158,
    }  # fmt: skip
    assert bill("SB25-B004", date(2025, 8, 1))["session"] == "2025B"  # type: ignore[index]
    assert bill("SB26-001", feb)["number"] == 1  # type: ignore[index]
    # A later report that names an older bill keeps that bill's session.
    assert bill("HB24-1030", feb)["session"] == "2024A"  # type: ignore[index]
    assert bill("HB99-1001", feb)["session"] == "1999A"  # type: ignore[index]
    assert bill("1158", feb) is None


def test_the_code_tables_give_each_year_its_ranges() -> None:
    site = Site("tx")
    table = texas.codes(site.pages[texas.CODES_URL].decode())
    assert table["2026"]["LOBBCOMPEQZERO"] == (Decimal(0), Decimal(0))
    assert table["2026"]["LOBBCOMP01"] == (Decimal(0), Decimal("22889.99"))
    assert table["2026"]["LOBBCOMP02"] == (Decimal("22890"), Decimal("57219.99"))
    assert table["2026"]["LOBBCOMP13"] == (Decimal("1144330"), None)
    assert table["2025"]["LOBBCOMP02"] != table["2026"]["LOBBCOMP02"]
    assert texas.pay("10000.0", table["2026"]) == (Decimal("10000.0"), Decimal("10000.0"))
    assert texas.pay("LT99999", table["2026"]) is None


def test_the_floor_is_the_fifth_newest_regular_session(conn: Any) -> None:
    jid = co().jurisdiction
    add_session(conn, jid, "2026B", "special", date(2026, 8, 1))
    add_session(conn, jid, "2027A", "regular", date(2027, 1, 10))  # not begun
    assert base.floor_year(conn.cursor(), jid, TODAY) == 2022
    with pytest.raises(base.SourceError):
        base.floor_year(conn.cursor(), "nowhere", TODAY)


# --- Colorado ---------------------------------------------------------------------------------


def test_colorado_reports_positions_and_links(conn: Any, store: DirStore) -> None:
    jid = co().jurisdiction
    site = Site("co")
    rows = recorded(site, "sche-yqzf")
    numbers = {
        year: sorted(
            {r["billnumber"] for r in rows if re.match(rf"HB{year}-\d+$", r["billnumber"])}
        )
        for year in ("24", "26")
    }
    old, new = numbers["24"][0], numbers["26"][0]
    old_number, new_number = int(old.split("-")[1]), int(new.split("-")[1])
    # The same number in two sessions: each report links the bill of the session it names.
    linked_old = add_bill(conn, jid, "2024A", "HB", old_number)
    add_bill(conn, jid, "2026A", "HB", old_number)
    linked_new = add_bill(conn, jid, "2026A", "HB", new_number)

    run = load(conn, store, co(), site)
    assert run.kind == "backfill" and run.counts["reports_added"] > 0
    assert run.counts["bill_refs"] > run.counts["bill_refs_matched"] > 0  # unmatched are counted
    links = query(
        conn,
        "select bill_id::text, extract(year from period_start)::int from core.lobby_bill_links",
    )
    assert linked_old in {link[0] for link in links} and linked_new in {link[0] for link in links}
    assert {year for bill_id, year in links if bill_id == linked_old} == {2024}
    kept = one(
        conn, "select count(*) from core.lobby_reports where %s = any(bills_as_written)", old
    )
    assert kept > 0

    words = {p["position"] for r in query(conn, "select positions from core.lobby_reports")
             for p in r[0]}  # fmt: skip
    assert {"support", "monitor"} <= words
    entry = one(
        conn,
        "select positions->0 from core.lobby_reports where jsonb_array_length(positions) > 0"
        " order by source_key limit 1",
    )
    assert set(entry) == {"session", "type", "number", "position", "as_written"}
    assert " to " in entry["as_written"]

    # Money: one exact monthly sum per lobbyist, client and month.
    want = sum(Decimal(r["incomeamount"]) for r in recorded(site, "dxfk-9ifj"))
    assert one(conn, "select sum(compensation) from core.lobby_reports") == want
    # A firm's pay to its own lobbyist is kept but marked: the firm reports its clients itself.
    marked = query(
        conn, "select distinct filer_state_id from core.lobby_reports where passed_through"
    )
    assert marked == [["20145020590"]]
    assert (
        one(conn, "select count(*) from core.lobby_reports where own_funds and org_id is null") > 0
    )
    assert one(conn, "select filer_key from core.lobby_reports limit 1").startswith("co-")
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_a_second_colorado_run_writes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, co(), Site("co"))
    before = versions(conn)
    cursor = query(conn, "select xmin::text from ingest.cursors where adapter = 'co-sos-lobby'")
    run = load(conn, store, co(), Site("co"))
    assert run.kind == "live" and run.counts["slices_unchanged"] == 2
    assert not any(
        k.startswith(("reports_", "bill_", "org_new")) and v for k, v in run.counts.items()
    )
    assert versions(conn) == before
    assert (
        query(conn, "select xmin::text from ingest.cursors where adapter = 'co-sos-lobby'")
        == cursor
    )


def test_amended_and_removed_rows(conn: Any, store: DirStore) -> None:
    load(conn, store, co(), Site("co"))
    total = one(conn, "select count(*) from core.lobby_reports")
    site = Site("co")

    def amend(rows: list[dict[str, Any]]) -> None:
        rows[0]["incomeamount"] = "1.00"

    site.edit("dxfk-9ifj", "2025-2026", amend)
    run = load(conn, store, co(), site)
    assert run.counts["reports_changed"] == 1 and not run.counts["reports_added"]

    def drop(rows: list[dict[str, Any]]) -> None:
        def who(row: dict[str, Any]) -> tuple[str, str, str]:
            return row["primarylobbyistid"], row["clientname"], row["reportmonth"]

        gone = who(rows[-1])
        rows[:] = [r for r in rows if who(r) != gone]

    site = Site("co")
    site.edit("sche-yqzf", "2025-2026", drop)
    site.edit("dxfk-9ifj", "2025-2026", drop)
    run = load(conn, store, co(), site)
    assert run.counts["reports_missed"] >= 1  # the first read that misses it (decision 0908)
    assert one(conn, "select count(*) from core.lobby_reports where removed_at is not null") == 0
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    run = base.run_state(conn, site, store, co(), TODAY, now=tomorrow)
    assert not run.errors and run.counts["reports_removed"] >= 1
    assert one(conn, "select count(*) from core.lobby_reports") == total  # marked, not deleted
    removed = one(conn, "select count(*) from core.lobby_reports where removed_at is not null")
    assert removed == run.counts["reports_removed"]
    # It comes back.
    load(conn, store, co(), Site("co"))
    assert one(conn, "select count(*) from core.lobby_reports where removed_at is not null") == 0


def test_an_empty_answer_removes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, co(), Site("co"))
    site = Site("co")
    for url in list(site.pages):
        if "2025-2026" in parse_qs(urlsplit(url).query)["$where"][0]:
            site.pages[url] = b"[]"
    run = base.run_state(conn, site, store, co(), TODAY)
    assert [e["where"] for e in run.errors] == ["2025-2026"]
    assert one(conn, "select count(*) from core.lobby_reports where removed_at is not null") == 0


def test_the_floor_drops_older_months(conn: Any, store: DirStore) -> None:
    reports = []
    state = co()
    fetch = base.Fetcher(
        conn, base.Run(conn, state.source, "backfill", state.jurisdiction), Site("co"), store,
        state.source,
    )  # fmt: skip
    reports = state.read("2023-2024", 2024, fetch, {}).build()
    assert reports and min(r.period_start for r in reports) >= date(2024, 1, 1)


# --- Illinois ---------------------------------------------------------------------------------


def test_illinois_registrations_have_no_money_and_no_bills(conn: Any, store: DirStore) -> None:
    run = load(conn, store, il(), Site("il"))
    assert run.counts["reports_added"] > 0
    assert query(
        conn,
        "select count(*) from core.lobby_reports where num_nonnulls(compensation,"
        " compensation_low, compensation_high, expenses) > 0 or positions <> '[]'",
    ) == [[0]]
    # An entity that lobbies for itself is its own client.
    assert (
        one(
            conn,
            "select count(*) from core.lobby_reports where client_state_id is null"
            " and client_name_raw = lobbyist_name and org_id is not null",
        )
        > 0
    )
    before = versions(conn)
    load(conn, store, il(), Site("il"))
    assert versions(conn) == before


# --- Texas ------------------------------------------------------------------------------------


def test_a_texas_range_stays_a_range(conn: Any, store: DirStore) -> None:
    run = load(conn, store, TX(), Site("tx"))
    assert run.counts["reports_added"] > 0
    assert one(conn, "select count(*) from core.lobby_reports where compensation is not null") == 0
    assert query(
        conn,
        "select compensation_low, compensation_high from core.lobby_reports"
        " where compensation_low = 22890 limit 1",
    ) == [[Decimal("22890.00"), Decimal("57219.99")]]
    assert one(conn, "select count(*) from core.lobby_reports where period_end < period_start") == 0
    before = versions(conn)
    site = Site("tx")
    run = load(conn, store, TX(), site)
    assert versions(conn) == before and run.counts["slices_unchanged"] == 3
    # Both files were asked conditionally; the same bytes under a new date write nothing.
    for url in site.pages:
        site.stamps[url] = "Wed, 23 Dec 2026 20:35:11 GMT"
    load(conn, store, TX(), site)
    assert versions(conn) == before


def test_no_address_phone_or_email_is_stored(conn: Any, store: DirStore) -> None:
    sites = [Site("co"), Site("il"), Site("tx")]
    for state, site in zip((co(), il(), TX()), sites, strict=True):
        load(conn, store, state, site)
    stored = json.dumps(
        query(conn, "select to_jsonb(r) from core.lobby_reports r")
        + query(conn, "select to_jsonb(o) from core.orgs o")
    )
    assert "REDACTED" not in stored and not re.search(r"[\w.]+@[\w-]+\.\w", stored)
    assert not re.search(r"\(\d{3}\)\s?\d{3}", stored)
    for site in sites[:2]:  # never asked for
        for url in site.asked:
            select = parse_qs(urlsplit(url).query)["$select"][0]
            assert not re.search(r"addr|zip|city|phone|email", select)
    assert not any(url.endswith(".zip") for url in sites[2].asked)


# --- the rollup -------------------------------------------------------------------------------


def test_the_rollup_totals_each_state_on_its_own(conn: Any, store: DirStore) -> None:
    for state, site in ((co(), Site("co")), (il(), Site("il")), (TX(), Site("tx"))):
        load(conn, store, state, site)
        rollups.register(conn, state.jurisdiction, state.source)
    rollups.refresh(conn)
    totals = {
        (jid, start.year): (spend, reports)
        for jid, start, spend, reports in query(
            conn,
            "select jurisdiction_id, period_start, spend, reports from"
            " core.lobby_jurisdiction_periods",
        )
    }
    want = query(
        conn,
        "select jurisdiction_id, extract(year from period_start)::int,"
        " sum(case when passed_through then expenses else"
        "   case when compensation is null and expenses is null then null"
        "   else coalesce(compensation, 0) + coalesce(expenses, 0) end end), count(*)"
        " from core.lobby_reports group by 1, 2",
    )
    assert totals == {(j, y): (spend, n) for j, y, spend, n in want}
    for (jid, _), (spend, _) in totals.items():
        assert (spend is not None) == (jid == co().jurisdiction)  # never 0 for no money
    assert query(conn, "select distinct basis from core.lobby_org_periods") == [["state-reports"]]
    assert one(
        conn, "select count(*) from core.lobby_org_periods where jurisdiction_id <> %s"
        " and spend is not null", co().jurisdiction,
    ) == 0  # fmt: skip
    assert (
        one(conn, "select count(*) from core.lobby_filer_periods where filer_key like 'co-%%'") > 0
    )


def test_a_year_that_leaves_the_code_page_keeps_its_ranges(conn: Any, store: DirStore) -> None:
    load(conn, store, TX(), Site("tx"))
    before = versions(conn)
    site = Site("tx")
    page = site.pages[texas.CODES_URL].decode()
    site.pages[texas.CODES_URL] = page.replace("<span>2025</span>", "<span>gone</span>").encode()
    assert "2025" not in texas.codes(site.pages[texas.CODES_URL].decode())
    load(conn, store, TX(), site)
    assert versions(conn) == before
    assert one(conn, "select count(*) from core.lobby_reports where compensation_low = 22890") > 0


def test_a_month_not_yet_begun_is_left_out(conn: Any, store: DirStore) -> None:
    state = co()
    fetch = base.Fetcher(
        conn, base.Run(conn, state.source, "backfill", state.jurisdiction), Site("co"), store,
        state.source,
    )  # fmt: skip
    state.today = date(2026, 2, 15)
    reports = state.read("2025-2026", 2023, fetch, {}).build()
    assert reports and max(r.period_start for r in reports) <= date(2026, 2, 15)


def test_links_follow_bills_that_arrive_later_and_go_with_their_rows(
    conn: Any, store: DirStore
) -> None:
    jid = co().jurisdiction
    load(conn, store, co(), Site("co"))
    assert one(conn, "select count(*) from core.lobby_bill_links") == 0
    written = next(
        r["billnumber"] for r in recorded(Site("co"), "sche-yqzf")
        if re.match(r"HB26-\d+$", r["billnumber"])
    )  # fmt: skip
    add_bill(conn, jid, "2026A", "HB", int(written.split("-")[1]))
    run = load(conn, store, co(), Site("co"))  # unchanged files, a new bill
    assert run.counts["bill_links_written"] > 0
    before = versions(conn)
    add_bill(conn, jid, "2026A", "HB", 9999)
    run = load(conn, store, co(), Site("co"))
    assert run.counts["bill_links_written"] == run.counts["bill_links_dropped"] == 0
    assert versions(conn) == before
    site = Site("co")
    for url, body in site.pages.items():
        if (
            "sche-yqzf" in url
            and "offset" in url
            and "2025-2026" in parse_qs(urlsplit(url).query)["$where"][0]
        ):
            rows = json.loads(body)
            for n, row in enumerate(rows):
                if row["billnumber"] == written:
                    row["billnumber"] = f"OTHER26 {n}"  # a group comes once
            site.pages[url] = json.dumps(rows).encode()
    run = load(conn, store, co(), site)
    assert run.counts["bill_links_dropped"] > 0
    assert one(conn, "select count(*) from core.lobby_bill_links") == 0


# --- incomplete answers -----------------------------------------------------------------------

INCOME, BILLS = "dxfk-9ifj", "sche-yqzf"


def refused(conn: Any, store: DirStore, state: Any, site: Site, where: str, words: str) -> None:
    """The year is left as it was, with one error on the run; the next whole answer loads."""
    before = versions(conn)
    run = base.run_state(conn, site, store, state, TODAY)
    assert [e["where"] for e in run.errors] == [where] and words in run.errors[0]["message"]
    assert versions(conn) == before


@pytest.mark.parametrize("dataset", [INCOME, BILLS, "synw-se9p"])
def test_an_empty_dataset_beside_others_changes_nothing(
    conn: Any, store: DirStore, dataset: str
) -> None:
    load(conn, store, co(), Site("co"))
    site = Site("co")
    totals, paged = site.urls(dataset, "2025-2026")
    for url in paged:
        site.pages[url] = b"[]"
    refused(conn, store, co(), site, "2025-2026", "do not add up")
    # The source's own totals say the same: still not applied.
    site.pages[totals] = b'[{"source_rows":"0"}]'
    refused(conn, store, co(), site, "2025-2026", "but rows of the rest")
    load(conn, store, co(), Site("co"))


@pytest.mark.parametrize("dataset", [INCOME, BILLS])
@pytest.mark.parametrize("lost", ["row", "money", "page"])
def test_pages_that_do_not_add_up_change_nothing(
    conn: Any, store: DirStore, dataset: str, lost: str
) -> None:
    load(conn, store, co(), Site("co"))
    site = Site("co")
    _, paged = site.urls(dataset, "2025-2026")
    rows = json.loads(site.pages[paged[-1]])
    if lost == "row":
        rows = rows[:-1]
    elif lost == "page":
        rows = []
    elif dataset == INCOME:
        rows[0]["incomeamount"] = "0.01"
    else:
        rows[0]["source_rows"] = "2"
    site.pages[paged[-1]] = json.dumps(rows).encode()
    refused(conn, store, co(), site, "2025-2026", "do not add up")


def test_a_dataset_rewritten_between_two_pages_changes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, co(), Site("co"))
    site = Site("co")
    totals, paged = site.urls(BILLS, "2025-2026")
    assert len(paged) > 1
    rows = json.loads(site.pages[paged[1]])
    rows[-1] = json.loads(site.pages[paged[0]])[0]  # one shifted in, one lost: the count holds
    site.pages[paged[1]] = json.dumps(rows).encode()
    refused(conn, store, co(), site, "2025-2026", "came twice")

    class Moves(Site):
        def get(self, url: str, **how: Any) -> Response:
            answer = super().get(url, **how)
            if url == totals:
                self.pages[url] = b'[{"source_rows":"9999"}]'  # asked again after the last page
            return answer

    refused(conn, store, co(), Moves("co"), "2025-2026", "do not add up")


def test_a_short_illinois_answer_changes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, il(), Site("il"))
    site = Site("il")
    _, paged = site.urls("9xbi-x7x8", "2025")
    site.pages[paged[0]] = json.dumps(json.loads(site.pages[paged[0]])[:-1]).encode()
    refused(conn, store, il(), site, "2025", "do not add up")


def workbook(site: Site, year: str, change: Any) -> None:
    """Change the rows of one recorded Texas workbook."""
    url = texas.file_url(year)
    rows = texas.rows(site.pages[url])
    header = list(texas.COLUMNS)
    change(rows)
    site.pages[url] = record._workbook([header, *([r.get(h, "") for h in header] for r in rows)])
    site.stamps[url] = "Wed, 23 Dec 2026 20:35:11 GMT"


def test_a_cut_texas_file_changes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, TX(), Site("tx"))
    url = texas.file_url("2025")
    site = Site("tx")
    site.stamps[url] = "Wed, 23 Dec 2026 20:35:11 GMT"
    whole = site.pages[url]
    site.pages[url] = whole[: len(whole) // 2]
    refused(conn, store, TX(), site, "2025", "not the expected workbook")
    # A sheet that skips a row number, or states more rows than it holds.
    with zipfile.ZipFile(io.BytesIO(whole)) as book:
        sheet = book.read("xl/worksheets/sheet1.xml").decode()
    for broken in (
        re.sub(r'<row r="3">.*?</row>', "", sheet, count=1, flags=re.S),
        sheet.replace("<sheetData>", '<dimension ref="A1:N9999"/><sheetData>'),
    ):
        assert broken != sheet
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as book:
            book.writestr("xl/worksheets/sheet1.xml", broken)
        site.pages[url] = out.getvalue()
        refused(conn, store, TX(), site, "2025", "rows are missing")


def test_a_year_that_lost_a_third_waits_for_the_option(conn: Any, store: DirStore) -> None:
    load(conn, store, TX(), Site("tx"))
    stored = one(conn, "select count(*) from core.lobby_reports where period_start < '2026-01-01'")

    def cut(rows: list[dict[str, str]]) -> None:
        del rows[len(rows) // 2 :]

    site = Site("tx")
    workbook(site, "2025", cut)
    refused(conn, store, TX(), site, "2025", "more than a third")
    run = base.run_state(conn, site, store, TX(), TODAY, allow_loss=True)
    assert not run.errors and run.counts["reports_removed"] * 3 > stored


# --- stopped loads ----------------------------------------------------------------------------


class Killed(BaseException):
    """The process ends here."""


class DiesAfterOneBatch:
    """A connection whose process ends once the first changed batch has committed."""

    def __init__(self, real: Any) -> None:
        self.real, self.batches = real, 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def cursor(self) -> Any:
        outer, cur = self, self.real.cursor()

        class Cursor:
            def __getattr__(self, name: str) -> Any:
                return getattr(cur, name)

            def execute(self, sql: str, args: Any = ()) -> Any:
                outer.batches += sql == base._UPSERT
                return cur.execute(sql, args)

        return Cursor()

    def commit(self) -> None:
        self.real.commit()
        if self.batches == 1:
            self.batches = 2
            raise Killed


def contents(conn: Any) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, encode(content_hash, 'hex'), removed_at is null"
        " from core.lobby_reports order by 1",
    ) + query(conn, "select org_id::text, bill_id::text, period_start, evidence::text"
                    " from core.lobby_bill_links order by 1, 2, 3")  # fmt: skip


def rebill(rows: list[dict[str, Any]], old: str, new: str) -> None:
    for row in rows:
        if row["billnumber"] == old:
            row["billnumber"] = new


@pytest.fixture
def linked(conn: Any, store: DirStore) -> tuple[str, str]:
    """Colorado loaded with two bills: one its reports name, and one they do not."""
    written = next(r["billnumber"] for r in recorded(Site("co"), BILLS)
                   if re.match(r"HB26-\d+$", r["billnumber"]))  # fmt: skip
    add_bill(conn, co().jurisdiction, "2026A", "HB", int(written.split("-")[1]))
    add_bill(conn, co().jurisdiction, "2026A", "HB", 9998)
    load(conn, store, co(), Site("co"))
    assert one(conn, "select count(*) from core.lobby_bill_links") > 0
    return written, "HB26-9998"


def test_a_load_stopped_before_the_links_writes_them_next_time(
    conn: Any, store: DirStore, linked: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site("co")
    site.edit(BILLS, "2025-2026", lambda rows: rebill(rows, *linked))
    real = base.link_bills

    def stop(cur: Any, jurisdiction: str) -> dict[str, int]:
        raise Killed

    monkeypatch.setattr(base, "link_bills", stop)
    with pytest.raises(Killed):
        base.run_state(conn, site, store, co(), TODAY)
    monkeypatch.setattr(base, "link_bills", real)
    run = load(conn, store, co(), site)
    assert run.counts["bill_links_written"] > 0 and run.counts["bill_links_dropped"] > 0
    names = query(
        conn,
        "select distinct b.base_number from core.lobby_bill_links l join core.bills b"
        " on b.id = l.bill_id",
    )
    assert names == [[9998]]
    before = versions(conn)
    run = load(conn, store, co(), site)
    assert run.counts["slices_unchanged"] == 2 and "bill_links" not in run.counts
    assert versions(conn) == before


def test_links_stopped_halfway_are_written_though_the_source_now_fails(
    conn: Any, store: DirStore, linked: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site("co")
    site.edit(BILLS, "2025-2026", lambda rows: rebill(rows, *linked))
    with monkeypatch.context() as patch:
        patch.setattr(base, "link_bills", lambda *_: (_ for _ in ()).throw(Killed()))
        with pytest.raises(Killed):
            base.run_state(conn, site, store, co(), TODAY)
    site.pages[site.urls(INCOME, "2025-2026")[0]] = b"{}"
    run = base.run_state(conn, site, store, co(), TODAY)
    assert len(run.errors) == 1 and run.counts["bill_links_dropped"] > 0


def test_a_stopped_batch_is_undone_when_the_source_goes_back(
    conn: Any, store: DirStore, linked: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base, "BATCH", 2)
    before = contents(conn)
    site = Site("co")

    def raise_pay(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            row["incomeamount"] = str(Decimal(row["incomeamount"]) + 1)

    site.edit(INCOME, "2025-2026", raise_pay)
    with pytest.raises(Killed):
        base.run_state(DiesAfterOneBatch(conn), site, store, co(), TODAY)
    assert contents(conn) != before
    load(conn, store, co(), Site("co"))
    assert contents(conn) == before


def test_a_stopped_texas_file_is_asked_for_whole(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, TX(), Site("tx"))
    monkeypatch.setattr(base, "BATCH", 2)
    before = contents(conn)
    site = Site("tx")

    def other_pay(rows: list[dict[str, str]]) -> None:
        for row in rows:
            row["Amount"] = "LOBBCOMP05"

    workbook(site, "2025", other_pay)
    with pytest.raises(Killed):
        base.run_state(DiesAfterOneBatch(conn), site, store, TX(), TODAY)
    assert contents(conn) != before
    # The old file is back under its old date: a conditional request would answer 304.
    load(conn, store, TX(), Site("tx"))
    assert contents(conn) == before


def test_a_stopped_first_load_is_still_a_first_load(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(base, "BATCH", 2)
    with pytest.raises(Killed):
        base.run_state(DiesAfterOneBatch(conn), Site("co"), store, co(), TODAY)
    assert load(conn, store, co(), Site("co")).kind == "backfill"


# --- the calendar moves, the pages do not -----------------------------------------------------


def test_a_month_that_begins_is_loaded_from_the_same_pages(conn: Any, store: DirStore) -> None:
    february = "select count(*) from core.lobby_reports where period_start = '2026-02-01'"
    run = base.run_state(conn, Site("co"), store, co(), date(2026, 1, 15))
    assert not run.errors and one(conn, february) == 0
    before = versions(conn)
    run = base.run_state(conn, Site("co"), store, co(), date(2026, 1, 31))
    assert run.counts["slices_unchanged"] == 2 and versions(conn) == before
    run = base.run_state(conn, Site("co"), store, co(), date(2026, 2, 1))
    assert not run.errors and one(conn, february) > 0
    assert run.counts["slices_unchanged"] == 1  # the year that ended is not read again


def test_rows_older_than_a_new_floor_stay(conn: Any, store: DirStore) -> None:
    load(conn, store, co(), Site("co"))
    before = versions(conn)
    for year in (2027, 2028):
        add_session(conn, co().jurisdiction, f"{year}A", "regular", date(year, 1, 10))
    conn.commit()
    today = date(2028, 1, 20)
    assert base.floor_year(conn.cursor(), co().jurisdiction, today) == 2024
    run = base.run_state(conn, Site("co"), store, co(), today)
    assert not run.errors and versions(conn) == before


# --- one load at a time -----------------------------------------------------------------------


def test_state_loads_take_turns(conn: Any) -> None:
    other = pg8000.dbapi.connect(
        host=HOST,
        database=one(conn, "select current_database()"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        assert live.wait_turn(other)
        assert not live.wait_turn(conn, wait=0.05, pause=0.01)
    finally:
        other.close()  # the load before this one ends
    assert live.wait_turn(conn, wait=5, pause=0.05)


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_schedule_lines_share_one_lock() -> None:
    crontab = Path(__file__).parents[3] / "infra" / "cron" / "crontab"
    lines = [ln for ln in crontab.read_text().splitlines() if "lobbying.states.live" in ln]
    assert len(lines) == len(live.STATES)
    for line in lines:
        assert "flock -w 82800 /tmp/kestrel-state-lobbying.lock" in line
        assert line.index("flock") < line.index("slot.sh")  # it waits without a slot


def test_no_page_waits_for_a_migration_to_read_a_table() -> None:
    """A revision that locks a table against readers holds that lock until it commits, so it may
    not read a page's table after that: no index build and no check of stored rows."""
    versions_ = Path(__file__).parents[3] / "packages" / "schema" / "alembic" / "versions"
    chain = []
    for path in versions_.glob("k959_*.py"):
        words = dict(re.findall(r'^(revision|down_revision) = "(\w+)"', path.read_text(), re.M))
        chain.append((words["down_revision"], words["revision"]))
    after = dict(chain)
    order = [new for old, new in chain if old not in after.values()]  # the first of ours
    assert len(order) == 1
    while order[-1] in after:
        order.append(after[order[-1]])
    assert len(order) == len(chain)
    text = {name: re.sub(r"--.*", "", (versions_ / f"{name}.sql").read_text()) for name in order}
    build = next(i for i, name in enumerate(order) if "create index" in text[name])
    locked = next(i for i, name in enumerate(order)
                  if "alter table core.lobby_reports" in text[name])  # fmt: skip
    assert build < locked
    pages = ("lobby_reports", "lobby_org_periods", "lobby_filer_periods",
             "lobby_jurisdiction_periods")  # fmt: skip
    for name in order:
        exclusive = [
            s for s in text[name].split(";")
            if "add column" in s and any(f"core.{t}" in s for t in pages)
        ]  # fmt: skip
        if not exclusive:
            continue
        assert "create index" not in text[name] and " validate " not in text[name]
        for statement in exclusive:
            assert " check (" not in statement or "not valid" in statement
        # All the locks before the first change, and let go of well inside deadlock_timeout (1 s).
        locks = text[name][: text[name].index("alter table")]
        assert "lock table" in locks and all(f"core.{t}" in locks for t in pages)
        wait = re.search(r"lock_timeout = '(\d+)ms'", locks)
        assert wait and int(wait[1]) * len(pages) < 1000
