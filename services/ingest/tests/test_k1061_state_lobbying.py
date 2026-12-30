"""State lobbying for Idaho and Alabama (K-1061, decision 0926), from real answers cut down with
addresses, phones, emails and third parties' names replaced (AGENTS.md rule 14)."""

from __future__ import annotations

import gzip
import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import PoliteClient, Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import alabama, base, idaho, live
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, one, query
from test_k1005_state_lobbying import ERROR_PAGE, FIXTURES
from test_k1005_state_lobbying import Site as Recorded

from scripts.testing import scratch_db as scratch_dbs

TODAY = date(2026, 12, 24)
ID, AL = idaho.Idaho(), alabama.Alabama()
STATES: dict[str, type[base.State]] = {"id": idaho.Idaho, "al": alabama.Alabama}


class Site(Recorded):
    """Idaho's searches are posts: the address names the list, the export's body the year."""

    def __init__(self, state: str) -> None:
        manifest = json.loads((FIXTURES / state / "manifest.json").read_text())
        manifest.pop("note", None)  # what the reduction changed in the answers
        self.pages = {
            url: gzip.decompress((FIXTURES / state / name).read_bytes())
            for name, url in manifest.items()
        }
        self.asked: list[str] = []
        self.caps: list[int | None] = []

    def post(
        self, url: str, body: bytes, content_type: str, *, max_bytes: int | None = None
    ) -> Response:
        self.caps.append(max_bytes)
        if url == idaho.EXPORT:
            year = json.loads(body)["parameters"][1]["value"]
            url = f"{url}#bills-{year}"
        else:
            # A page over 10,000 gets no rows from the lobbyist index, whatever it states.
            assert url != idaho.LOBBYISTS or json.loads(body)["pageSize"] <= 10_000
            url += "#lobbyists" if url == idaho.LOBBYISTS else "#expenditures"
        self.asked.append(url)
        assert url in self.pages, f"an unrecorded request: {url}"
        return Response(url.partition("#")[0], 200, "application/json", self.pages[url])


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
        for state in (ID, AL):
            ensure_state(c, state.abbr)
            add_session(c, state.jurisdiction, "2025", "regular", date(2025, 1, 13))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, abbr: str, site: Site | None = None) -> Any:
    return base.run_state(conn, site or Site(abbr), store, STATES[abbr](), TODAY)


def load(conn: Any, store: DirStore, abbr: str, site: Site | None = None) -> Any:
    got = run(conn, store, abbr, site)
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


def spent(conn: Any, employer: str, year: int) -> Decimal | None:
    got: Decimal | None = one(
        conn,
        "select sum(expenses) from core.lobby_reports where jurisdiction_id = %s"
        " and client_name_raw = %s and extract(year from period_start) = %s",
        ID.jurisdiction,
        employer,
        year,
    )
    return got


def test_both_are_registered() -> None:
    assert {abbr: live.STATES[abbr] for abbr in STATES} == STATES


# --- both states -------------------------------------------------------------------------------

AL_CURRENT = (
    "https://ethics-form.alabama.gov/entity/FileUpload2015/RegisteredLobbyist/"
    "WebDataLobbyistsPDF_2010.aspx"
)
LIST = {"id": f"{idaho.EXPENDITURES}#expenditures", "al": AL_CURRENT}


@pytest.mark.parametrize(("abbr", "words"), [("id", "not the search"), ("al", "not a whole PDF")])
def test_an_error_page_answered_with_200_is_refused(
    conn: Any, store: DirStore, abbr: str, words: str
) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    site.pages[LIST[abbr]] = ERROR_PAGE
    refused(conn, store, abbr, site, words)


@pytest.mark.parametrize(("abbr", "words"), [("id", "not the search"), ("al", "not a whole PDF")])
def test_a_cut_answer_is_refused(conn: Any, store: DirStore, abbr: str, words: str) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    body = site.pages[LIST[abbr]]
    site.pages[LIST[abbr]] = body[: len(body) * 2 // 3]
    refused(conn, store, abbr, site, words)


@pytest.mark.parametrize("abbr", STATES)
def test_a_second_run_writes_only_its_run_log(conn: Any, store: DirStore, abbr: str) -> None:
    load(conn, store, abbr)
    before = stored(conn, abbr)
    cursor = query(conn, "select cursor, updated_at from ingest.cursors")
    again = load(conn, store, abbr)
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
    assert not re.search(r"\b\d{3}-\d{3}-\d{4}\b|P\.? ?O\.? Box", text)
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_the_rollup_gives_each_state_its_totals_and_moves_no_other(
    conn: Any, store: DirStore
) -> None:
    totals = (
        "select to_jsonb(p) - 'updated_at' from core.lobby_jurisdiction_periods p"
        " where jurisdiction_id = %s order by period_start"
    )
    load(conn, store, "id")
    rollups.register(conn, ID.jurisdiction, ID.source)
    conn.commit()
    rollups.refresh(conn, place=ID.jurisdiction)
    first = query(conn, totals, ID.jurisdiction)
    load(conn, store, "al")
    rollups.register(conn, AL.jurisdiction, AL.source)
    conn.commit()
    rollups.refresh(conn, place=AL.jurisdiction)
    assert first and query(conn, totals, AL.jurisdiction)
    assert query(conn, totals, ID.jurisdiction) == first


# --- Idaho -------------------------------------------------------------------------------------


def test_idaho_adds_up_to_the_agencys_employer_totals(conn: Any, store: DirStore) -> None:
    got = load(conn, store, "id")
    assert got.counts["lines_unread"] == 0
    # The totals the agency's employer search states, read on 2026-12-24.
    assert spent(conn, "Modern Ag Alliance", 2025) == Decimal("621019.38")
    assert spent(conn, "AARP Idaho", 2025) == Decimal("1750.00")
    assert spent(conn, "AARP Idaho", 2026) == 0
    assert spent(conn, "Citizens Alliance of Idaho Inc.", 2026) == Decimal("16237.00")
    # Its 2025 total adds two 48-hour notices that the August report holds again.
    assert spent(conn, "Citizens Alliance of Idaho Inc.", 2025) == Decimal("202028.77") - Decimal(
        "13766.39"
    )
    # It states 88,403.79 and 304.99: 50,000 of notices dated 2026 stand in its 2025.
    both = [spent(conn, "Idaho Health Care Association", y) for y in (2025, 2026)]
    assert sum(x or 0 for x in both) == Decimal("88708.78")


def test_idaho_rows(conn: Any, store: DirStore) -> None:
    load(conn, store, "id")
    registrations = query(
        conn,
        "select count(*), count(compensation), count(expenses) from core.lobby_reports"
        " where source_key like %s",
        "id:%:r:%",
    )[0]
    assert registrations[0] > 0 and registrations[1:] == [0, 0]
    bills = one(
        conn,
        "select count(*) from core.lobby_reports where jurisdiction_id = %s"
        " and positions::text like %s",
        ID.jurisdiction,
        '%"session": "2025"%',
    )
    assert bills > 0
    assert one(conn, "select count(compensation) from core.lobby_reports") == 0


def test_idaho_gives_a_first_years_number_in_a_second_years_report_to_that_bill(
    conn: Any, store: DirStore
) -> None:
    """K-1097: bills are numbered through the two years. H0559 is of 2026; S1240 stands for a bill
    whose number the session of 2025 gave, and S1267 for the first one after it."""
    jid = ID.jurisdiction
    add_session(conn, jid, "2026", "regular", date(2026, 1, 12))
    old = add_bill(conn, jid, "2025", "S", 1240)
    new = [add_bill(conn, jid, "2026", "S", 1267), add_bill(conn, jid, "2026", "H", 559)]
    load(conn, store, "id")

    def named(number: int) -> list[list[Any]]:
        return query(
            conn,
            "select distinct p->>'session' from core.lobby_reports r,"
            " jsonb_array_elements(r.positions) p where r.jurisdiction_id = %s"
            " and r.period_start >= '2026-01-01' and p->>'type' in ('S', 'H')"
            " and (p->>'number')::int = %s",
            jid,
            number,
        )

    assert named(1240) == [["2025"]]
    assert named(1267) == named(559) == [["2026"]]
    linked = query(
        conn,
        "select distinct bill_id::text from core.lobby_bill_links"
        " where period_start >= '2026-01-01'",
    )
    assert sorted(x[0] for x in linked) == sorted([old, *new])


def test_idaho_reads_a_report_name_as_its_time() -> None:
    assert idaho.period_of("2025 February Lobbyist Report (Executive)", None) == (
        date(2025, 2, 1),
        date(2025, 2, 28),
    )
    assert idaho.period_of("2025 Annual Report", None) == (date(2025, 1, 1), date(2025, 12, 31))
    half = "2025 Semi-Annual Lobbyist Report"
    assert idaho.period_of(half, date(2025, 7, 30)) == (date(2025, 1, 1), date(2025, 6, 30))
    assert idaho.period_of(half, date(2026, 1, 20)) == (date(2025, 7, 1), date(2025, 12, 31))
    assert idaho.period_of(half, None) is None
    assert idaho.period_of("2025 Smarch Lobbyist Report", None) is None


def renamed_key(old: str) -> Any:
    return lambda body: body.replace(f'"{old}"'.encode(), b'"somethingElse"')


@pytest.mark.parametrize(
    ("list_", "change", "words"),
    [
        ("lobbyists", renamed_key("lobbyistName"), "a column is gone"),
        ("expenditures", renamed_key("transactionAmount"), "a column is gone"),
        ("bills-2025", lambda b: b.replace(b"Bill Information", b"Bills"), "not the bills"),
        ("bills-2025", lambda b: b[:-40], "cut"),
    ],
)
def test_idaho_refuses_a_moved_column_or_a_cut_download(
    conn: Any, store: DirStore, list_: str, change: Any, words: str
) -> None:
    load(conn, store, "id")
    site = Site("id")
    site.edit(f"#{list_}", change)
    refused(conn, store, "id", site, words)


def test_idaho_refuses_a_list_shorter_than_it_says(conn: Any, store: DirStore) -> None:
    load(conn, store, "id")
    site = Site("id")

    def short(body: bytes) -> bytes:
        got = json.loads(body)
        got["data"]["totalItems"] += 1
        return json.dumps(got).encode()

    site.edit("#expenditures", short)
    refused(conn, store, "id", site, "of the")


def lists(site: Site, change: Callable[[list[dict[str, Any]]], None], list_: str) -> None:
    """Change one search answer's rows, its counts kept true."""

    def edit(body: bytes) -> bytes:
        got = json.loads(body)
        rows = got["data"]["items"]
        change(rows)
        got["data"]["totalItems"] = len(rows)
        if list_ == "expenditures":
            for row in rows:
                row["totalRows"] = len(rows)
        return json.dumps(got).encode()

    site.edit(f"#{list_}", edit)


# Modern Ag Alliance's April 2025 report is this one line; its March report is four.
APRIL_LINE, MARCH_LINE = 58380, 47490


def month(conn: Any, start: str) -> list[list[Any]]:
    """(employer, expenses, content hash, removed) of Modern Ag's rows of one month."""
    return query(
        conn,
        "select client_name_raw, expenses, content_hash, removed_at is not null"
        " from core.lobby_reports where jurisdiction_id = %s and period_start = %s"
        " and client_name_raw like 'Modern Ag%%' order by client_name_raw",
        ID.jurisdiction,
        date.fromisoformat(start),
    )


def test_idaho_removes_a_gone_report_only_at_a_second_read_20_hours_on(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "id")
    site = Site("id")

    def gone(rows: list[dict[str, Any]]) -> None:
        rows[:] = [r for r in rows if r["expenditureID"] != APRIL_LINE]

    lists(site, gone, "expenditures")
    start = datetime.now(UTC)
    seen = []
    for hours in (0, 1, 21):
        got = base.run_state(
            conn, site, store, idaho.Idaho(), TODAY, now=start + timedelta(hours=hours)
        )
        assert not got.errors, got.errors
        seen.append(
            (
                got.counts["reports_missed"],
                got.counts["reports_removed"],
                month(conn, "2025-04-01")[0][3],
            )
        )
    assert seen == [(1, 0, False), (0, 0, False), (0, 1, True)]


@pytest.mark.parametrize(
    ("line", "start"), [(MARCH_LINE, "2025-03-01"), (APRIL_LINE, "2025-04-01")]
)
def test_idaho_keeps_a_report_whole_when_a_line_cannot_be_read(
    conn: Any, store: DirStore, line: int, start: str
) -> None:
    load(conn, store, "id")
    before = month(conn, start)
    site = Site("id")

    def unreadable(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["expenditureID"] == line:
                row["transactionAmount"] = None

    lists(site, unreadable, "expenditures")
    at = datetime.now(UTC)
    for hours in (0, 21):
        got = base.run_state(
            conn, site, store, idaho.Idaho(), TODAY, now=at + timedelta(hours=hours)
        )
        assert not got.errors, got.errors
        assert got.counts["lines_unread"] == 1
        assert month(conn, start) == before


def test_idaho_stores_no_report_that_would_leave_a_line_out(conn: Any, store: DirStore) -> None:
    site = Site("id")

    def unreadable(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["expenditureID"] == MARCH_LINE:
                row["transactionAmount"] = None

    lists(site, unreadable, "expenditures")
    load(conn, store, "id", site)
    assert month(conn, "2025-03-01") == []
    assert month(conn, "2025-04-01")


def test_idaho_refuses_a_line_nobody_can_be_given(conn: Any, store: DirStore) -> None:
    load(conn, store, "id")
    site = Site("id")

    def unowned(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["expenditureID"] == MARCH_LINE:
                row["employerName"] = ""

    lists(site, unowned, "expenditures")
    before = stored(conn, "id")
    got = run(conn, store, "id", site)
    assert any("whose" in e["message"] for e in got.errors), got.errors
    assert [r for r in stored(conn, "id") if ":2025:" in r[0]] == [
        r for r in before if ":2025:" in r[0]
    ]


def test_idaho_replaces_a_corrected_employer_name_in_the_same_read(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "id")
    total = spent(conn, "Modern Ag Alliance", 2025)
    site = Site("id")

    def corrected(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["expenditureID"] == APRIL_LINE:
                row["employerName"] = "Modern Ag Alliance LLC"

    lists(site, corrected, "expenditures")
    load(conn, store, "id", site)
    assert [(r[0], r[3]) for r in month(conn, "2025-04-01")] == [
        ("Modern Ag Alliance", True),
        ("Modern Ag Alliance LLC", False),
    ]
    assert total == one(
        conn,
        "select sum(expenses) from core.lobby_reports where removed_at is null"
        " and client_name_raw like 'Modern Ag%%' and period_start < '2026-01-01'",
    )


def test_idaho_refuses_an_answer_whose_rows_state_more_rows(conn: Any, store: DirStore) -> None:
    load(conn, store, "id")
    site = Site("id")

    def short(body: bytes) -> bytes:
        got = json.loads(body)
        got["data"]["items"].pop()
        got["data"]["totalItems"] -= 1
        return json.dumps(got).encode()

    site.edit("#expenditures", short)
    refused(conn, store, "id", site, "of the")


def test_idaho_refuses_a_registration_with_fewer_employers_than_stated(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "id")
    site = Site("id")

    def short(rows: list[dict[str, Any]]) -> None:
        rows[0]["numberOfEmployers"] = len(rows[0]["childRecords"]) + 13

    lists(site, short, "lobbyists")
    refused(conn, store, "id", site, "employers")


def test_idaho_names_a_lobbyist_the_same_whoever_else_is_listed() -> None:
    def filers(*regs: idaho.Registration) -> dict[str, str]:
        rows = idaho.build(2025, list(regs), [], [], (1, 2, 3))
        return {r.source_key: str(r.filer_state_id) for r in rows}

    one_ = idaho.Registration(2025, "7", "Roe, Pat", "A")
    two = idaho.Registration(2025, "8", "Roe, Pat", "B")
    alone = filers(one_)
    both = filers(two, one_)
    assert both.items() >= alone.items()
    assert len(set(both.values())) == 1


def test_idaho_reads_no_more_than_its_cap(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, "id")
    site = Site("id")
    load(conn, store, "id", site)
    assert site.caps and set(site.caps) == {idaho.MOST_BYTES}
    monkeypatch.setattr(idaho, "MOST_BYTES", 1000)
    refused(conn, store, "id", Site("id"), "bytes")


def test_a_post_can_be_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    client = PoliteClient("Kestrel/0 (+https://example.org/bot; bot@example.org)")
    seen: dict[str, Any] = {}
    monkeypatch.setattr(client, "allowed", lambda url: True)
    monkeypatch.setattr(client, "_raw_get", lambda *a, **how: seen.update(how))
    client.post("https://example.org/x", b"{}", "application/json", max_bytes=5)
    assert seen["max_bytes"] == 5


# --- Alabama -----------------------------------------------------------------------------------


def test_alabama_reads_the_current_and_a_finished_years_list(conn: Any, store: DirStore) -> None:
    got = load(conn, store, "al")
    assert got.counts["lines_unread"] == 0
    assert query(
        conn,
        "select extract(year from period_start)::int, count(*), count(compensation),"
        " count(expenses) from core.lobby_reports group by 1 order by 1",
    ) == [[2025, 55, 0, 0], [2026, 57, 0, 0]]
    names = {
        r[0]
        for r in query(
            conn,
            "select client_name_raw from core.lobby_reports where lobbyist_name = %s"
            " and period_start = '2025-01-01'",
            "Adams and Reese LLP",
        )
    }
    # A name that runs over its line is one principal.
    assert (
        "Association of Health Information Outsourcing Services (AHIOS) c/o MultiState"
        " Associates LLC" in names
    )


def test_alabama_follows_its_own_link_to_the_current_list(conn: Any, store: DirStore) -> None:
    load(conn, store, "al")
    site = Site("al")
    moved = "https://ethics-form.alabama.gov/lists/current.aspx"
    page = site.pages[alabama.LOBBYISTS]
    site.pages[alabama.LOBBYISTS] = page.replace(AL_CURRENT.encode(), moved.encode())
    site.pages[moved] = site.pages.pop(AL_CURRENT)
    assert not run(conn, store, "al", site).errors
    for href in (b"https://example.com/list.aspx", b"https://alabama.gov.example.com/list.aspx"):
        site.pages[alabama.LOBBYISTS] = page.replace(AL_CURRENT.encode(), href)
        refused(conn, store, "al", site, "not linked")
    site.pages[alabama.LOBBYISTS] = b"<html><body>Moved</body></html>"
    refused(conn, store, "al", site, "not linked")


def test_alabama_refuses_a_moved_column(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, "al")
    whole = alabama.pieces

    def moved(body: bytes) -> Any:
        for page in whole(body):
            yield [
                (y, x - 140 if "Roman" in f and 200 < x < 240 else x, f, s, t)
                for y, x, f, s, t in page
            ]

    monkeypatch.setattr(alabama, "pieces", moved)
    before = stored(conn, "al")
    got = run(conn, store, "al")
    assert got.errors
    assert stored(conn, "al") == before


def test_alabama_takes_one_name_as_one_lobbyist_in_any_order() -> None:
    blocks = [("Pat Roe", ["A"]), ("PAT ROE", ["B"])]
    rows = alabama.pairs(blocks)
    assert [(r[0], r[2]) for r in rows] == [(r[0], r[2]) for r in alabama.pairs(blocks[::-1])]
    assert len({r[0] for r in rows}) == 1 and len(rows) == 2


def page(*lines: tuple[float, str, str]) -> list[tuple[float, float, str, float, str]]:
    """A list page: (left, font, words) top to bottom, under its heading and over its number."""
    bold = "/Times-Bold"
    out = [(600.0, 189.0, bold, 14.0, "2026 REGISTERED LOBBYIST LIST")]
    out += [
        (500.0 - n, x, f, 10.0 if f == bold else 8.0, words)
        for n, (x, f, words) in enumerate(lines)
    ]
    return [*out, (45.0, 267.0, bold, 8.0, "1 of 1")]


NAME = (74.0, "/Times-Bold", "Pat Roe")
LOST = (74.0, "/Times-Roman", "Sam Doe")  # a heading that lost its bold
STREET = (74.0, "/Times-Roman", "1 Main")
PHONE = (74.0, "/Times-Roman", "334-000-0000")
PRINCIPAL = (230.0, "/Times-Roman", "Acme")


@pytest.mark.parametrize(
    "lines",
    [
        (NAME, STREET, PHONE, PRINCIPAL, LOST, STREET, PHONE, PRINCIPAL),
        (NAME, STREET, PHONE, LOST, STREET, PHONE, PRINCIPAL),  # after one with no principal
    ],
)
def test_alabama_gives_no_principal_to_the_lobbyist_before(
    monkeypatch: pytest.MonkeyPatch, lines: tuple[tuple[float, str, str], ...]
) -> None:
    monkeypatch.setattr(alabama, "pieces", lambda _: iter([page(*lines)]))
    with pytest.raises(base.SourceError, match="heading"):
        alabama.blocks(b"")
