"""State lobbying for Ohio, Maryland and Nevada (K-1005, decision 0887), from recorded fixtures
only (AGENTS.md rule 14): `python -m kestrel_ingest.lobbying.states.record` with 2025 and 2026 of
each."""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, live, maryland, nevada, ohio
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, one, query

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "states"
TODAY = date(2026, 12, 23)
OH, MD, NV = ohio.Ohio(), maryland.Maryland(), nevada.Nevada()
STATES: dict[str, type[base.State]] = {"oh": ohio.Ohio, "md": maryland.Maryland,
                                       "nv": nevada.Nevada}  # fmt: skip


class Site:
    """The recorded answers by URL."""

    def __init__(self, state: str) -> None:
        manifest = json.loads((FIXTURES / state / "manifest.json").read_text())
        self.pages = {
            url: gzip.decompress((FIXTURES / state / name).read_bytes())
            for name, url in manifest.items()
        }
        self.asked: list[str] = []

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None,
        accept_gzip: bool = False,
    ) -> Response:  # fmt: skip
        self.asked.append(url)
        assert url in self.pages, f"an unrecorded request: {url}"
        return Response(url, 200, "text/plain", self.pages[url])

    def url(self, part: str) -> str:
        found = [u for u in self.pages if part in u]
        assert len(found) == 1, found
        return found[0]

    def edit(self, part: str, change: Callable[[bytes], bytes]) -> None:
        url = self.url(part)
        self.pages[url] = change(self.pages[url])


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
        for state, sessions in (
            (OH, {"135": date(2023, 1, 2), "136": date(2025, 1, 6)}),
            (MD, {"2025": date(2025, 1, 8), "2026": date(2026, 1, 14)}),
            (NV, {"83": date(2025, 2, 3)}),
        ):
            ensure_state(c, state.abbr)
            for identifier, start in sessions.items():
                add_session(c, state.jurisdiction, identifier, "regular", start)
        # Ohio's years are loaded once their General Assembly has a bill.
        add_bill(c, OH.jurisdiction, "136", "HB", 1)
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, abbr: str, site: Site, today: date = TODAY) -> Any:
    return base.run_state(conn, site, store, STATES[abbr](), today)


def load(conn: Any, store: DirStore, abbr: str, site: Site | None = None) -> Any:
    got = run(conn, store, abbr, site or Site(abbr))
    assert not got.errors, got.errors
    return got


def stored(conn: Any, abbr: str) -> list[list[Any]]:
    """Every stored row and when it last changed: what a refused or unchanged run must not move."""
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


def rows_of(body: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))


def as_csv(rows: list[list[str]]) -> bytes:
    out = io.StringIO()
    csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n").writerows(rows)
    return out.getvalue().encode()


def turned(body: bytes) -> bytes:
    """The same rows with the columns in the opposite order."""
    return as_csv([row[::-1] for row in rows_of(body)])


def renamed(column: str) -> Callable[[bytes], bytes]:
    def change(body: bytes) -> bytes:
        rows = rows_of(body)
        rows[0] = ["Something else" if c == column else c for c in rows[0]]
        return as_csv(rows)

    return change


ERROR_PAGE = b"<html><body><h1>Please sign in</h1></body></html>"
# The state, one of its lists, and what refusing an error page in its place says.
LISTS = (
    ("oh", "StartingPeriodId=208", "no column"),
    ("md", "registration_lobbying_year%5D=2025", "no column"),
    ("nv", "LobbyistAndClients/83rd2025", "no list in the page"),
)


# --- every state -------------------------------------------------------------------------------


def test_every_state_is_registered() -> None:
    assert {abbr: live.STATES[abbr] for abbr in STATES} == STATES


@pytest.mark.parametrize(("abbr", "part", "words"), LISTS)
def test_an_error_page_answered_with_200_is_refused(
    conn: Any, store: DirStore, abbr: str, part: str, words: str
) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    site.edit(part, lambda _: ERROR_PAGE)
    refused(conn, store, abbr, site, words)


@pytest.mark.parametrize(("abbr", "part", "words"), LISTS)
def test_a_cut_answer_is_refused(
    conn: Any, store: DirStore, abbr: str, part: str, words: str
) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    site.edit(part, lambda body: body[: len(body) * 2 // 3])
    refused(conn, store, abbr, site, "cut" if words == "no column" else "the list is cut")


@pytest.mark.parametrize("abbr", STATES)
def test_a_second_run_writes_only_its_run_log(conn: Any, store: DirStore, abbr: str) -> None:
    load(conn, store, abbr)
    before = stored(conn, abbr)
    cursor = query(conn, "select cursor, updated_at from ingest.cursors")
    again = load(conn, store, abbr)
    assert stored(conn, abbr) == before
    assert query(conn, "select cursor, updated_at from ingest.cursors") == cursor
    assert not any(again.counts[k] for k in ("reports_added", "reports_changed", "bill_links"))


@pytest.mark.parametrize("abbr", STATES)
def test_nothing_stored_holds_a_contact_and_no_event_is_written(
    conn: Any, store: DirStore, abbr: str
) -> None:
    load(conn, store, abbr)
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "REDACTED" not in text and "@" not in text
    assert not re.search(r"\b\d{3}-\d{3}-\d{4}\b", text)
    assert one(conn, "select count(*) from core.bill_events") == 0


# --- Ohio --------------------------------------------------------------------------------------


def test_ohio_reads_one_row_per_employer_agent_and_period(conn: Any, store: DirStore) -> None:
    add_bill(conn, OH.jurisdiction, "136", "HB", 994)
    conn.commit()
    site = Site("oh")
    got = load(conn, store, "oh", site)
    pairs = set()
    for url, body in site.pages.items():
        if "CsvExport" in url:
            pairs |= {(r[0], r[1], r[2], r[3]) for r in rows_of(body)[1:]}
    assert len(stored(conn, "oh")) == len(pairs) > 20
    # The employer's own report, and one of its agents'.
    assert query(
        conn,
        "select lobbyist_name, client_name_raw, period_start, period_end, compensation, expenses,"
        " own_funds, bills_as_written, positions from core.lobby_reports"
        " where client_name_raw = '2U' and period_start = '2026-05-01'"
        " and lobbyist_name in ('2U', 'Ryan Stenger') order by lobbyist_name",
    ) == [
        ["2U", "2U", date(2026, 5, 1), date(2026, 8, 31), None, None, False,
         ["HB 944", "HB 994"] + (["SB 462"]), [
             {"session": "136", "type": "HB", "number": 944},
             {"session": "136", "type": "HB", "number": 994},
             {"session": "136", "type": "SB", "number": 462},
         ]],
        ["Ryan Stenger", "2U", date(2026, 5, 1), date(2026, 8, 31), None, None, False,
         ["SB 462"], [{"session": "136", "type": "SB", "number": 462}]],
    ]  # fmt: skip
    # A bill links to each organization and period that names it.
    assert got.counts["bill_links"] > 0
    assert one(conn, "select count(*) from core.lobby_bill_links") == got.counts["bill_links"]


def test_ohio_leaves_out_what_is_not_a_bill(conn: Any, store: DirStore) -> None:
    site = Site("oh")

    def add(body: bytes) -> bytes:
        rows = rows_of(body)
        label = rows[1][0]
        rows += [
            [label, "Test Employer", "Ann", "Agent", bill]
            for bill in ("JC 3301-1-01 A rule", "CB DNR item 4", "HCR 7 A resolution")
        ]
        return as_csv(rows)

    site.edit("StartingPeriodId=208", add)
    load(conn, store, "oh", site)
    assert query(
        conn,
        "select bills_as_written from core.lobby_reports where client_name_raw = 'Test Employer'",
    ) == [[["HCR 7"]]]


def test_ohio_columns_are_found_by_name(conn: Any, store: DirStore) -> None:
    load(conn, store, "oh")
    before = stored(conn, "oh")
    moved = Site("oh")
    for value in (200, 202, 204, 206, 208, 210):
        moved.edit(f"StartingPeriodId={value}&", turned)
    load(conn, store, "oh", moved)
    assert stored(conn, "oh") == before
    missing = Site("oh")
    missing.edit("StartingPeriodId=208", renamed("Agent L Name"))
    refused(conn, store, "oh", missing, "no column Agent L Name")


def test_ohio_a_bad_line_removes_nothing(conn: Any, store: DirStore) -> None:
    load(conn, store, "oh")
    before = stored(conn, "oh")
    site = Site("oh")

    def damage(body: bytes) -> bytes:
        rows = rows_of(body)
        lost = rows[1][1]
        rows = [r for r in rows if r[1] != lost]
        return as_csv([*rows, ["only", "three", "cells"]])

    site.edit("StartingPeriodId=208", damage)
    got = load(conn, store, "oh", site)
    assert got.counts["lines_unread"] == 1 and not got.counts["reports_removed"]
    assert [r[0] for r in stored(conn, "oh")] == [r[0] for r in before]
    assert all(r[3] is None for r in stored(conn, "oh"))


def test_ohio_an_empty_period_is_not_everyone_leaving(conn: Any, store: DirStore) -> None:
    load(conn, store, "oh")
    site = Site("oh")
    site.edit("StartingPeriodId=208", lambda body: as_csv(rows_of(body)[:1]))
    refused(conn, store, "oh", site, "an empty list")


# --- Maryland ----------------------------------------------------------------------------------


def totals_of(conn: Any, year: int, client: str = "1/ST Racing MD LLC") -> list[list[Any]]:
    return query(
        conn,
        "select expenses, compensation, period_start, period_end, lobbyist_name, source_url"
        " from core.lobby_reports where source_key like %s and client_name_raw = %s"
        " and removed_at is null",
        f"md:{year}:a:%",
        client,
    )


def test_maryland_registrations_carry_no_money_and_totals_are_the_employers(
    conn: Any, store: DirStore
) -> None:
    site = Site("md")
    # An employer with a total and no registration: its total is counted and not loaded.
    site.edit(
        "registration_lobbying_year%5D=2025",
        lambda body: as_csv([r for r in rows_of(body) if r[3] != "1199 SEIU"]),
    )
    got = load(conn, store, "md", site)
    assert not totals_of(conn, 2026, "1199 SEIU")
    registrations = sum(
        len(rows_of(body)) - 1 for url, body in site.pages.items() if "export=true" in url
    )
    assert (
        one(
            conn,
            "select count(*) from core.lobby_reports where source_key like 'md:%:r:%'"
            " and compensation is null and expenses is null",
        )
        == registrations
    )
    # A full year's table stands alone, whatever halves are published beside it.
    [(amount, pay, start, end, filer, url)] = totals_of(conn, 2025)
    assert (amount, pay, start, end, filer) == (
        Decimal("224415.00"), None, date(2025, 1, 1), date(2025, 10, 31), "1/ST Racing MD LLC",
    )  # fmt: skip
    assert "LY%202025" in url
    # A year with only its first half published holds that half.
    [(amount, _, start, end, _, _)] = totals_of(conn, 2026)
    assert (amount, start, end) == (Decimal("118476.00"), date(2026, 1, 1), date(2026, 4, 30))
    # A stated zero is a row with 0; a total whose employer is not registered is left out.
    assert got.counts["totals_unjoined"] > 0
    assert one(conn, "select count(*) from core.lobby_reports where expenses = 0") > 0
    # A lobbying year starts in November: its rows start no earlier than its calendar year.
    assert (
        one(
            conn,
            "select count(*) from core.lobby_reports where source_key like 'md:2026:%'"
            " and period_start < '2026-01-01'",
        )
        == 0
    )


def test_maryland_adds_the_halves_where_no_full_year_is_listed(conn: Any, store: DirStore) -> None:
    site = Site("md")
    site.edit(
        "lobbying-report-totals",
        lambda body: re.sub(rb'<a href="[^"]*LY%202025[^"]*">[^<]*</a>', b"", body),
    )
    load(conn, store, "md", site)
    [(amount, _, _, end, _, _)] = totals_of(conn, 2025)
    assert (amount, end) == (Decimal("224415.00"), date(2025, 10, 31))  # 134,387 and 90,028
    # The full year arrives: the same row takes its figure, and none is counted twice.
    load(conn, store, "md")
    [(amount, _, _, _, _, url)] = totals_of(conn, 2025)
    assert amount == Decimal("224415.00") and "LY%202025" in url


def test_maryland_columns_are_found_by_name(conn: Any, store: DirStore) -> None:
    load(conn, store, "md")
    before = stored(conn, "md")
    moved = Site("md")
    for value in (2024, 2025):
        moved.edit(f"registration_lobbying_year%5D={value}", turned)
    load(conn, store, "md", moved)
    assert stored(conn, "md") == before
    missing = Site("md")
    missing.edit("registration_lobbying_year%5D=2025", renamed("Employer"))
    refused(conn, store, "md", missing, "no column Employer")


def test_maryland_a_bad_period_keeps_that_registration(conn: Any, store: DirStore) -> None:
    load(conn, store, "md")
    site = Site("md")

    def damage(body: bytes) -> bytes:
        rows = rows_of(body)
        rows[1][rows[0].index("Registration Period")] = "soon"
        return as_csv(rows)

    site.edit("registration_lobbying_year%5D=2025", damage)
    got = load(conn, store, "md", site)
    assert got.counts["lines_unread"] == 1 and not got.counts["reports_removed"]
    assert all(r[3] is None for r in stored(conn, "md"))


def test_maryland_refuses_an_empty_list_a_capped_one_and_a_page_without_tables(
    conn: Any, store: DirStore
) -> None:
    load(conn, store, "md")
    empty = Site("md")
    empty.edit("registration_lobbying_year%5D=2025", lambda body: as_csv(rows_of(body)[:1]))
    refused(conn, store, "md", empty, "an empty list")
    capped = Site("md")
    capped.edit(
        "registration_lobbying_year%5D=2025",
        lambda body: as_csv([rows_of(body)[0], *[rows_of(body)[1]] * maryland.EXPORT_CAP]),
    )
    refused(conn, store, "md", capped, "cap")
    bare = Site("md")
    bare.edit("lobbying-report-totals", lambda _: ERROR_PAGE)
    refused(conn, store, "md", bare, "no employer expenditure table")
    cut = Site("md")
    cut.edit("LY%202025", lambda body: body[: len(body) // 2])
    refused(conn, store, "md", cut, "not a whole PDF")


# --- Nevada ------------------------------------------------------------------------------------


def test_nevada_spending_is_the_lobbyists_and_never_a_clients(conn: Any, store: DirStore) -> None:
    load(conn, store, "nv")
    assert query(
        conn,
        "select expenses, period_start, period_end, own_funds, org_id, compensation,"
        " client_name_raw from core.lobby_reports where lobbyist_name = 'Anderson, Christopher'"
        " and own_funds",
    ) == [
        [Decimal("7953.00"), date(2025, 2, 1), date(2025, 6, 30), True, None, None,
         "Anderson, Christopher"],
    ]  # fmt: skip
    # Who lobbies for whom carries no money; a lobbyist with several clients has one row for each.
    assert query(
        conn,
        "select count(*), count(org_id), count(expenses), count(compensation)"
        " from core.lobby_reports where lobbyist_name = 'Anderson, Christopher'"
        " and not own_funds and period_start = '2025-01-01'",
    ) == [[13, 13, 0, 0]]
    # The interim's lobbyists are the year after their session's.
    assert (
        one(conn, "select count(*) from core.lobby_reports where period_start = '2026-01-01'") > 0
    )
    # "No Expenditures Reported" is a stated zero.
    assert query(
        conn,
        "select expenses from core.lobby_reports where lobbyist_name = 'Ableser, Edward'"
        " and own_funds",
    ) == [[Decimal("0.00")]]


def test_nevada_a_report_not_submitted_is_not_a_zero(conn: Any, store: DirStore) -> None:
    site = Site("nv")

    def missing(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["FullNameLastFirst"] == "Ableser, Edward":
                row["Expenditures"] = row["Expenditures"].replace(nevada.NOTHING, nevada.NOT_FILED)

    nv_edit(site, "LobbyistExpenditures/83rd2025", missing)
    got = load(conn, store, "nv", site)
    assert not got.counts["lines_unread"]
    assert not query(
        conn,
        "select 1 from core.lobby_reports where lobbyist_name = 'Ableser, Edward' and own_funds",
    )


def nv_edit(site: Site, part: str, change: Callable[[list[dict[str, Any]]], None]) -> None:
    def apply(body: bytes) -> bytes:
        text = body.decode()
        at = text.index(nevada.MARK) + len(nevada.MARK)
        rows, end = json.JSONDecoder().raw_decode(text, at)
        change(rows)
        return (text[:at] + json.dumps(rows) + text[end:]).encode()

    site.edit(part, apply)


def test_nevada_reads_fields_by_name_and_refuses_an_empty_list(conn: Any, store: DirStore) -> None:
    load(conn, store, "nv")
    before = stored(conn, "nv")

    def reorder(rows: list[dict[str, Any]]) -> None:
        rows[:] = [dict(reversed(list(r.items()))) for r in reversed(rows)]

    moved = Site("nv")
    nv_edit(moved, "LobbyistAndClients/83rd2025", reorder)
    load(conn, store, "nv", moved)
    assert stored(conn, "nv") == before

    def rename(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            row["Clients"] = row.pop("Employers")

    missing = Site("nv")
    nv_edit(missing, "LobbyistAndClients/83rd2025", rename)
    refused(conn, store, "nv", missing, "no column Employers")
    empty = Site("nv")
    nv_edit(empty, "LobbyistExpenditures/83rd2025", list.clear)
    refused(conn, store, "nv", empty, "an empty list")


def test_nevada_an_unreadable_amount_keeps_the_lobbyists_months(conn: Any, store: DirStore) -> None:
    load(conn, store, "nv")

    def damage(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if row["FullNameLastFirst"] == "Anderson, Christopher":
                row["Expenditures"] = row["Expenditures"].replace("$6703", "about six")

    site = Site("nv")
    nv_edit(site, "LobbyistExpenditures/83rd2025", damage)
    got = load(conn, store, "nv", site)
    assert got.counts["lines_unread"] == 1 and not got.counts["reports_removed"]
    assert one(
        conn,
        "select expenses from core.lobby_reports where lobbyist_name = 'Anderson, Christopher'"
        " and own_funds and removed_at is null",
    ) == Decimal("7953.00")


def test_nevada_session_years() -> None:
    assert [nevada.year_of(s) for s in ("83rd2025", "36th2025Special", "Interim2025", "new")] == [
        2025, 2025, 2026, None,
    ]  # fmt: skip


# --- what an outside review found (decision 0887) -------------------------------------------------


def expenses(conn: Any, key: str, name: str) -> list[Any]:
    """The live amounts of one name among the rows whose key starts so."""
    return [
        row[0]
        for row in query(
            conn,
            "select expenses from core.lobby_reports where source_key like %s"
            " and removed_at is null and lobbyist_name = %s order by expenses",
            f"{key}%",
            name,
        )
    ]


def whole(conn: Any, abbr: str) -> list[list[Any]]:
    """Every live row with what it says, and every link: what damage must not lessen."""
    return query(
        conn,
        "select source_key, expenses, positions, bills_as_written from core.lobby_reports"
        " where jurisdiction_id = %s and removed_at is null order by 1",
        STATES[abbr]().jurisdiction,
    ) + query(conn, "select org_id, bill_id, period_start, evidence from core.lobby_bill_links"
              " order by 1, 2, 3")  # fmt: skip


def cut_lines(keep: float) -> Callable[[bytes], bytes]:
    """A file cut right after a line: what is left is a whole, shorter file."""
    return lambda body: b"".join(
        body.splitlines(keepends=True)[: int(len(body.splitlines()) * keep)]
    )


def expenditure_pdf(dates: str, rows: list[tuple[str, str]]) -> bytes:
    """A one-page table as the Commission prints one."""
    lines = ["EMPLOYER EXPENDITURES", dates, *(f"{name} ${amount}" for name, amount in rows)]
    shown = " ".join("({}) Tj T*".format(re.sub(r"([()\\\\])", r"\\\1", line)) for line in lines)
    text = f"BT /F1 9 Tf 12 TL 40 780 Td {shown} ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, at = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % n for n in at)
    return out + (
        b"xref\n0 6\n0000000000 65535 f \n" + table
        + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % len(out)
    )  # fmt: skip


LAST_YEAR = "November 1, 2024 to October 31, 2025"


def md_register(site: Site, *employers: str) -> None:
    """One more registration for each, in the lobbying year that ends in 2025."""

    def add(body: bytes) -> bytes:
        rows = rows_of(body)
        for n, employer in enumerate(employers):
            row = list(rows[1])
            row[rows[0].index("Form ID")] = f"T-{n}"
            row[rows[0].index("Employer")] = employer
            rows.append(row)
        return as_csv(rows)

    site.edit("registration_lobbying_year%5D=2024", add)


def test_maryland_two_employers_apart_only_in_punctuation_keep_their_own_totals(
    conn: Any, store: DirStore
) -> None:
    site = Site("md")
    md_register(site, "A&B Consulting", "AB Consulting", "Solo, Inc.", "C&D Group", "CD Group")
    paid = [
        ("A&B CONSULTING", "100,000.00"), ("AB Consulting", "200,000.00"),
        # One registered employer's name but for the comma.
        ("Solo Inc.", "300.00"),
        # May be either of two, so it is neither's.
        ("C.D. Group", "7.00"),
    ]  # fmt: skip
    site.edit("LY%202025", lambda _: expenditure_pdf(LAST_YEAR, paid))
    got = load(conn, store, "md", site)
    assert expenses(conn, "md:2025:a:", "A&B Consulting") == [Decimal("100000.00")]
    assert expenses(conn, "md:2025:a:", "AB Consulting") == [Decimal("200000.00")]
    assert expenses(conn, "md:2025:a:", "Solo, Inc.") == [Decimal("300.00")]
    assert not expenses(conn, "md:2025:a:", "C&D Group") + expenses(conn, "md:2025:a:", "CD Group")
    assert got.counts["totals_unclear"] == 1


def test_maryland_a_name_listed_twice_in_one_table_is_not_added(conn: Any, store: DirStore) -> None:
    site = Site("md")
    md_register(site, "Solo, Inc.", "Other LLC")
    paid = [("Solo, Inc.", "300.00"), ("Solo, Inc.", "300.00"), ("Other LLC", "5.00")]
    site.edit("LY%202025", lambda _: expenditure_pdf(LAST_YEAR, paid))
    got = load(conn, store, "md", site)
    assert not expenses(conn, "md:2025:a:", "Solo, Inc.")
    assert expenses(conn, "md:2025:a:", "Other LLC") == [Decimal("5.00")]
    assert got.counts["totals_unclear"] == 2


def without_links(*parts: str) -> Callable[[bytes], bytes]:
    def change(body: bytes) -> bytes:
        text = body.decode()
        for part in parts:
            text, count = re.subn(rf'<a href="[^"]*{part}[^"]*">[^<]*</a>', "", text)
            assert count == 1
        return text.encode()

    return change


def test_maryland_a_half_never_replaces_the_full_year(conn: Any, store: DirStore) -> None:
    load(conn, store, "md")
    halves = Site("md")
    halves.edit("lobbying-report-totals", without_links("LY%202025"))
    refused(conn, store, "md", halves, "the table of 2024-11-01 to 2025-10-31 not offered")
    half = Site("md")
    half.edit("lobbying-report-totals", without_links("LY%202025", "5-1-25%20to"))
    refused(conn, store, "md", half, "the table of 2024-11-01 to 2025-10-31 not offered")


def test_maryland_a_published_half_is_not_lost(conn: Any, store: DirStore) -> None:
    site = Site("md")
    site.edit("lobbying-report-totals", without_links("LY%202025"))
    load(conn, store, "md", site)
    site.edit("lobbying-report-totals", without_links("5-1-25%20to"))
    refused(conn, store, "md", site, "the table of 2025-05-01 to 2025-10-31 not offered")


@pytest.mark.parametrize(
    ("first", "words"),
    [
        ("June 1, 2025", "no expenditure table for the days before"),
        ("April 1, 2025", "cover the same dates"),
    ],
)
def test_maryland_halves_must_follow_each_other(
    conn: Any, store: DirStore, first: str, words: str
) -> None:
    load(conn, store, "md")
    site = Site("md")
    site.edit("lobbying-report-totals", without_links("LY%202025"))
    site.edit("lobbying-report-totals", lambda body: body.replace(b"May 1, 2025", first.encode()))
    refused(conn, store, "md", site, words)


def test_maryland_a_table_of_other_dates_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store, "md")
    site = Site("md")
    first_half = site.pages[site.url("11_1_24")]
    site.edit("LY%202025", lambda _: first_half)
    refused(conn, store, "md", site, "its heading says")


def test_maryland_an_unreadable_registration_costs_no_total(conn: Any, store: DirStore) -> None:
    load(conn, store, "md")
    before = whole(conn, "md")
    for column, bad in (("Registration Period", "soon"), ("Employer", ""), ("Form ID", " ")):
        site = Site("md")

        def damage(body: bytes, column: str = column, bad: str = bad) -> bytes:
            rows = rows_of(body)
            at = rows[0].index("Employer")
            # Every registration of one employer that has a total.
            for row in rows[1:]:
                if row[at] == "1/ST Racing MD LLC":
                    row[rows[0].index(column)] = bad
            return as_csv(rows)

        site.edit("registration_lobbying_year%5D=2024", damage)
        got = load(conn, store, "md", site)
        assert got.counts["lines_unread"] and got.counts["totals_kept"] == 1
        assert whole(conn, "md") == before
    # With the line mended the year is read as before.
    assert not load(conn, store, "md").counts["totals_kept"]
    assert whole(conn, "md") == before


@pytest.mark.parametrize(
    ("abbr", "part", "keep"),
    [("oh", "StartingPeriodId=208", 0.93), ("md", "registration_lobbying_year%5D=2024", 0.9)],
)
def test_a_file_cut_between_two_lines_is_refused(
    conn: Any, store: DirStore, abbr: str, part: str, keep: float
) -> None:
    load(conn, store, abbr)
    site = Site(abbr)
    site.edit(part, cut_lines(keep))
    refused(conn, store, abbr, site, "may be cut")
    # Looked at and found true, it can be applied by hand.
    state: Any = STATES[abbr]()
    state.allow_loss = True
    got = base.run_state(conn, site, store, state, TODAY, allow_loss=True)
    assert not got.errors and got.counts["reports_removed"] + got.counts["reports_changed"]


def test_ohio_a_period_no_longer_offered_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store, "oh")
    site = Site("oh")
    site.pages[ohio.SEARCH] = re.sub(
        rb'<option value="206">[^<]*</option>', b"", site.pages[ohio.SEARCH]
    )
    refused(conn, store, "oh", site, "Jan-Apr26 not offered")


def test_ohio_a_damaged_line_costs_no_bill_of_its_report(conn: Any, store: DirStore) -> None:
    for number in (944, 994):
        add_bill(conn, OH.jurisdiction, "136", "HB", number)
    conn.commit()
    load(conn, store, "oh")
    before = whole(conn, "oh")
    links = one(conn, "select count(*) from core.lobby_bill_links")
    for bad in (["2U", "too", "few"], None):
        site = Site("oh")

        def damage(body: bytes, bad: list[str] | None = bad) -> bytes:
            rows = rows_of(body)
            at = next(i for i, r in enumerate(rows) if r[1] == "2U" and r[4].startswith("HB 944"))
            rows[at] = bad or [*rows[at][:4], "HB"]
            return as_csv(rows)

        site.edit("StartingPeriodId=208", damage)
        got = load(conn, store, "oh", site)
        assert got.counts["lines_unread"] == 1 and got.counts["periods_kept"] == 1
        assert whole(conn, "oh") == before
        assert one(conn, "select count(*) from core.lobby_bill_links") == links > 0


def test_ohio_a_first_load_takes_what_can_be_read(conn: Any, store: DirStore) -> None:
    site = Site("oh")
    site.edit("StartingPeriodId=208", lambda body: as_csv([*rows_of(body), ["three", "cells", ""]]))
    got = load(conn, store, "oh", site)
    assert got.counts["lines_unread"] == 1 and not got.counts["periods_kept"]
    assert (
        one(conn, "select count(*) from core.lobby_reports where period_start = '2026-05-01'") > 0
    )


def test_ohio_a_year_waits_for_its_general_assemblys_bills(conn: Any, store: DirStore) -> None:
    conn.cursor().execute("delete from core.bills where jurisdiction_id = %s", (OH.jurisdiction,))
    conn.commit()
    site = Site("oh")
    got = load(conn, store, "oh", site)
    assert not site.asked and not stored(conn, "oh")
    assert got.counts["years_without_bills"] == 4
    add_bill(conn, OH.jurisdiction, "136", "HB", 994)
    conn.commit()
    load(conn, store, "oh")
    before = stored(conn, "oh")
    assert before
    # A year already stored stays, bills or none.
    conn.cursor().execute("delete from core.lobby_bill_links")
    conn.cursor().execute("delete from core.bills where jurisdiction_id = %s", (OH.jurisdiction,))
    conn.commit()
    load(conn, store, "oh")
    assert stored(conn, "oh") == before


def test_nevada_a_list_of_another_session_is_refused(conn: Any, store: DirStore) -> None:
    for before in (False, True):
        if before:
            load(conn, store, "nv")
        site = Site("nv")
        regular = site.pages[site.url("LobbyistExpenditures/83rd2025")]
        site.edit("LobbyistExpenditures/36th2025Special", lambda _, page=regular: page)
        kept = stored(conn, "nv")
        got = run(conn, store, "nv", site)
        assert [e["where"] for e in got.errors] == ["2025"]
        assert "rows of 83rd2025, not 36th2025Special" in got.errors[0]["message"]
        assert [r for r in stored(conn, "nv") if r[0].startswith("nv:2025:")] == [
            r for r in kept if r[0].startswith("nv:2025:")
        ]


def test_nevada_two_lobbyists_of_one_name_stay_two(conn: Any, store: DirStore) -> None:
    site = Site("nv")
    line = (
        "<div class='row'><div class='col-sm-3'>Feb</div><div class='col-sm-7'>Dinner</div>"
        "<div class='col-sm-2 text-right'>${}</div></div>"
    )

    def add(rows: list[dict[str, Any]]) -> None:
        for number, paid in ((90001, 500), (90002, 800)):
            row = {**rows[0], "LobbyistId": number, "FullNameLastFirst": "Smith, John"}
            if "Employers" in row:
                row["Employers"] = "<b>Shared Client</b>, REDACTED <br/>"
            else:
                row["Expenditures"] = line.format(paid)
            rows.append(row)

    for kind in ("LobbyistAndClients", "LobbyistExpenditures"):
        nv_edit(site, f"{kind}/83rd2025", add)
    load(conn, store, "nv", site)
    assert expenses(conn, "nv:2025:x:", "Smith, John") == [Decimal("500.00"), Decimal("800.00")]
    assert query(
        conn,
        "select count(*), count(distinct filer_key) from core.lobby_reports"
        " where client_name_raw = 'Shared Client'",
    ) == [[2, 2]]
    # A name one lobbyist of each session has is one filer across them.
    assert (
        one(
            conn,
            "select count(distinct filer_key) from core.lobby_reports"
            " where lobbyist_name = 'Anderson, Christopher'",
        )
        == 1
    )


def test_nevada_a_list_no_longer_linked_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store, "nv")
    site = Site("nv")
    site.pages[nevada.INDEX] = re.sub(
        rb'<a href="/Lobbyist/Report/LobbyistExpenditures/36th2025Special">[^<]*</a>',
        b"",
        site.pages[nevada.INDEX],
    )
    refused(conn, store, "nv", site, "LobbyistExpenditures:36th2025Special not offered")


@pytest.mark.parametrize("abbr", STATES)
def test_an_unchanged_answer_is_not_parsed(
    conn: Any, store: DirStore, abbr: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, abbr)

    def parsed(*_: Any) -> None:
        raise AssertionError("parsed again")

    for module, name in (
        (ohio, "rows"),
        (maryland, "rows"),
        (maryland, "totals"),
        (nevada, "grid"),
    ):
        monkeypatch.setattr(module, name, parsed)
    load(conn, store, abbr)


@pytest.mark.parametrize(
    ("abbr", "part"),
    [("oh", "StartingPeriodId=200&"), ("md", "lobbying_year%5D=2024"), ("nv", "83rd2025")],
)
def test_a_closed_year_is_asked_for_once_a_quarter(
    conn: Any, store: DirStore, abbr: str, part: str
) -> None:
    def asked(day: date) -> bool:
        site = Site(abbr)
        got = run(conn, store, abbr, site, day)
        assert not got.errors, got.errors
        return any(part in url for url in site.asked)

    # 2025 is asked for each week for two years after it ends.
    assert asked(TODAY) and asked(date(2027, 12, 26))
    before = whole(conn, abbr)
    # Then by the first run of each quarter: not by the others, which leave its rows alone.
    assert asked(date(2028, 1, 2))
    assert not asked(date(2028, 1, 9)) and not asked(date(2028, 3, 26))
    assert asked(date(2028, 4, 2)) and not asked(date(2028, 4, 9))
    assert whole(conn, abbr) == before


# --- the rollup --------------------------------------------------------------------------------


def test_the_rollup_gives_each_states_totals_and_no_other_places(
    conn: Any, store: DirStore
) -> None:
    for abbr in STATES:
        load(conn, store, abbr)
    rollups.register(conn, MD.jurisdiction, MD.source)
    rollups.refresh(conn, place=MD.jurisdiction)
    other = query(
        conn,
        "select jurisdiction_id, period_start, spend, reports from core.lobby_jurisdiction_periods"
        " where jurisdiction_id <> %s order by 1, 2",
        NV.jurisdiction,
    )
    rollups.register(conn, NV.jurisdiction, NV.source)
    rollups.refresh(conn, place=NV.jurisdiction)
    rollups.register(conn, OH.jurisdiction, OH.source)
    rollups.refresh(conn, place=OH.jurisdiction)
    conn.commit()
    spend = one(
        conn,
        "select sum(spend) from core.lobby_jurisdiction_periods where jurisdiction_id = %s",
        NV.jurisdiction,
    )
    assert spend == one(
        conn,
        "select sum(expenses) from core.lobby_reports where jurisdiction_id = %s",
        NV.jurisdiction,
    )
    # No organization has a Nevada amount, and no Ohio period has one at all.
    assert (
        one(
            conn,
            "select count(spend) from core.lobby_org_periods where jurisdiction_id in (%s, %s)",
            NV.jurisdiction,
            OH.jurisdiction,
        )
        == 0
    )
    assert (
        one(
            conn,
            "select count(spend) from core.lobby_jurisdiction_periods where jurisdiction_id = %s",
            OH.jurisdiction,
        )
        == 0
    )
    assert query(
        conn,
        "select jurisdiction_id, period_start, spend, reports"
        " from core.lobby_jurisdiction_periods where jurisdiction_id = %s order by 1, 2",
        MD.jurisdiction,
    ) == [row for row in other if row[0] == MD.jurisdiction]
