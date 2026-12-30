"""State lobbying for Nebraska (K-1021, decision 0889), from recorded fixtures only (AGENTS.md
rule 14): `python -m kestrel_ingest.lobbying.states.record` with --ne 2024 --ne 2026."""

from __future__ import annotations

import io
import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pypdf
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying.states import base, live, nebraska
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, one, query
from test_k1005_state_lobbying import ERROR_PAGE, Site

from scripts.testing import scratch_db as scratch_dbs

TODAY = date(2026, 12, 23)
NE = nebraska.Nebraska().jurisdiction
NOW = nebraska.url("Current", nebraska.EXPENSES)
ACTS = nebraska.url("Current", nebraska.ACTIVITY)
READ_LINES = nebraska.lines
CHANGED = b"\n%changed\n%%EOF\n"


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
        ensure_state(c, "ne")
        add_session(c, NE, "108", "regular", date(2023, 1, 4))
        add_session(c, NE, "109", "regular", date(2025, 1, 8))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, site: Site, today: date = TODAY) -> Any:
    return base.run_state(conn, site, store, nebraska.Nebraska(), today)


def load(conn: Any, store: DirStore, site: Site | None = None) -> Any:
    got = run(conn, store, site or Site("ne"))
    assert not got.errors, got.errors
    return got


T0 = datetime(2026, 12, 23, 17, tzinfo=UTC)


def at(conn: Any, store: DirStore, site: Site, hours: float) -> Any:
    """A run some hours after T0."""
    now = T0 + timedelta(hours=hours)
    got = base.run_state(conn, site, store, nebraska.Nebraska(_clock=lambda: now), TODAY, now=now)
    assert not got.errors, got.errors
    return got


def stored(conn: Any) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        NE,
    )


def refused(conn: Any, store: DirStore, site: Site, words: str) -> None:
    before = stored(conn)
    got = run(conn, store, site)
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn) == before


def reading(
    monkeypatch: pytest.MonkeyPatch, url: str, change: Callable[[list[str]], list[str]]
) -> Site:
    """A site whose PDF at `url` reads as `change` of its lines, under new bytes."""

    def lines(body: bytes, where: str, pages: int | None = None) -> list[str]:
        found = READ_LINES(body.removesuffix(CHANGED), where, pages)
        return change(found) if where == url and body.endswith(CHANGED) else found

    monkeypatch.setattr(nebraska, "lines", lines)
    site = Site("ne")
    site.edit(url.removeprefix(nebraska.HOST), lambda body: body + CHANGED)
    return site


def test_nebraska_is_registered() -> None:
    assert live.STATES["ne"] is nebraska.Nebraska


def test_a_row_per_lobbyist_principal_and_quarter(conn: Any, store: DirStore) -> None:
    site = Site("ne")
    load(conn, store, site)
    # Only the years a report holds: 2026 in the current folder, 2024 in the 108th's.
    assert query(
        conn,
        "select extract(year from period_start)::int, count(*) from core.lobby_reports"
        " group by 1 order by 1",
    ) == [[2024, 33], [2026, 32]]
    assert not [u for u in site.asked if "/107/" in u or "/109/" in u]
    assert query(
        conn,
        "select lobbyist_name, client_name_raw, period_start, period_end, compensation, expenses,"
        " passed_through, source_url from core.lobby_reports where client_name_raw = 'MasterCard'"
        " and period_start = '2026-04-01'",
    ) == [
        ["ABBOUD, CHRIS - PUBLIC AFFAIRS GROUP", "MasterCard", date(2026, 4, 1),
         date(2026, 6, 30), Decimal("17500.00"), Decimal("0.00"), False, NOW],
    ]  # fmt: skip


def test_the_rows_add_up_to_the_reports_lines(conn: Any, store: DirStore) -> None:
    load(conn, store)
    body = Site("ne").pages[NOW]
    read = nebraska.expenses(READ_LINES(body, NOW), NOW)
    paid = sum(v[nebraska.COMP] for b in read.blocks for v in b.quarters.values())
    assert paid == one(
        conn,
        "select sum(compensation) from core.lobby_reports where period_start >= '2026-01-01'",
    )


def test_bills_go_on_the_first_quarter_and_link(conn: Any, store: DirStore) -> None:
    add_bill(conn, NE, "109", "LB", 1071)
    conn.commit()
    got = load(conn, store)
    rows = query(
        conn,
        "select period_start, bills_as_written, positions from core.lobby_reports"
        " where client_name_raw = 'Completely Kids' and period_start >= '2026-01-01'"
        " order by period_start",
    )
    assert "LB1071" in rows[0][1] and all(r[1] == [] for r in rows[1:])
    assert {"session": "109", "type": "LB", "number": 1071, "position": "other",
            "as_written": "neutral"} in rows[0][2]  # fmt: skip
    assert got.counts["bill_links"] > 0


def test_a_second_run_writes_only_its_run_log(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before, cursor = stored(conn), query(conn, "select cursor from ingest.cursors")
    again = load(conn, store)
    assert stored(conn) == before and query(conn, "select cursor from ingest.cursors") == cursor
    assert not again.counts["reports_added"] and not again.counts["reports_changed"]


def test_nothing_stored_holds_a_contact_and_no_event_is_written(conn: Any, store: DirStore) -> None:
    load(conn, store)
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "@" not in text and not re.search(r"\(\d{3}\)\s?\d{3}-\d{4}", text)
    assert one(conn, "select count(*) from core.bill_events") == 0


@pytest.mark.parametrize("url", [NOW, ACTS])
def test_an_error_page_and_a_cut_file_are_refused(conn: Any, store: DirStore, url: str) -> None:
    load(conn, store)
    for change in (lambda _: ERROR_PAGE, lambda body: body[: len(body) * 2 // 3]):
        site = Site("ne")
        site.edit(url.removeprefix(nebraska.HOST), change)
        refused(conn, store, site, "not a whole PDF")


def test_a_moved_column_is_refused(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    site = reading(
        monkeypatch,
        NOW,
        lambda found: [s.replace("Comp Reimb Tot Rec", "Reimb Comp Tot Rec") for s in found],
    )
    refused(conn, store, site, "not the columns")


def test_a_line_that_cannot_be_read_keeps_the_stored_block(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)

    def spoil(found: list[str]) -> list[str]:
        at = next(i for i, s in enumerate(found) if s == "MasterCard")
        return [*found[: at + 1], found[at + 1].replace("8,750.00", "8,75O.00"), *found[at + 2 :]]

    before = stored(conn)
    got = run(conn, store, reading(monkeypatch, NOW, spoil))
    assert not got.errors, got.errors
    assert got.counts["lines_unread"] == 1 and got.counts["reports_kept"] == 2
    assert stored(conn) == before


def test_a_report_that_lost_lines_is_refused(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)

    def half(found: list[str]) -> list[str]:
        ends = [i for i, s in enumerate(found) if s.startswith("Total ")]
        return found[: ends[len(ends) // 2] + 1]

    refused(conn, store, reading(monkeypatch, NOW, half), "may be cut")


def test_a_report_of_another_year_is_refused(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    site = reading(
        monkeypatch,
        nebraska.url("108", nebraska.EXPENSES),
        lambda found: [s.replace(", 2024", ", 2023") for s in found],
    )
    refused(conn, store, site, "it reports 2023, not 2024")


def _reprinted(body: bytes) -> bytes:
    """The same PDF in other bytes."""
    return body.removesuffix(CHANGED) + b"\n" + CHANGED


def _second_block(found: list[str], total: str = "Total 9") -> list[str]:
    """MasterCard's block a second time, under the same lobbyist, by default with a wrong total."""
    at = next(i for i, s in enumerate(found) if s == "MasterCard")
    end = next(i for i in range(at, len(found)) if found[i].startswith("Total "))
    bad = [*found[at:end], found[end].replace("Total ", total)]
    return [*found[: end + 1], *bad, *found[end + 1 :]]


def test_no_block_of_an_unreadable_pair_replaces_its_rows(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store, reading(monkeypatch, NOW, lambda found: _second_block(found, "Total ")))
    before = stored(conn)
    paid = "select compensation from core.lobby_reports where client_name_raw = 'MasterCard'"
    assert one(conn, f"{paid} and period_start = '2026-04-01'") == Decimal("35000.00")

    site = reading(monkeypatch, NOW, lambda found: _second_block(found))
    site.pages[NOW] = _reprinted(site.pages[NOW])
    got = run(conn, store, site)
    assert not got.errors and got.counts["lines_unread"] == 1
    assert stored(conn) == before


def _without(found: list[str], principal: str) -> list[str]:
    at = found.index(principal)
    end = next(i for i in range(at, len(found)) if found[i].startswith("Total "))
    return [*found[:at], *found[end + 1 :]]


def test_a_pair_goes_only_when_a_second_read_lacks_it(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    before = stored(conn)
    site = reading(monkeypatch, NOW, lambda found: _without(found, "MasterCard"))
    got = at(conn, store, site, 0)
    assert got.counts["reports_missed"] == 2 and stored(conn) == before
    site.pages[NOW] = _reprinted(site.pages[NOW])
    at(conn, store, site, 19)  # another report, too soon
    assert stored(conn) == before
    got = at(conn, store, site, 20)  # the same report is a second read (decision 0908)
    assert got.counts["reports_removed"] == 2


def test_a_pair_that_is_back_stays(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    before = stored(conn)
    short = reading(monkeypatch, NOW, lambda found: _without(found, "MasterCard"))
    at(conn, store, short, 0)
    assert at(conn, store, Site("ne"), 20).counts["reports_back"] == 2
    assert at(conn, store, short, 40).counts["reports_missed"] == 2
    assert stored(conn) == before


def test_a_principal_written_another_way_is_counted_twice_until_the_second_read(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No filing is named, so a new row of one pair never takes another pair's away at once."""
    assert not hasattr(nebraska.Nebraska(), "filing")
    load(conn, store)
    rows = "select count(*) from core.lobby_reports where removed_at is null"
    before = one(conn, rows)
    site = reading(
        monkeypatch,
        NOW,
        lambda found: ["Mastercard Inc" if s == "MasterCard" else s for s in found],
    )
    got = at(conn, store, site, 0)
    assert got.counts["reports_added"] == got.counts["reports_missed"] == 2
    assert not got.counts["reports_removed"] and one(conn, rows) == before + 2
    assert at(conn, store, site, 20).counts["reports_removed"] == 2 and one(conn, rows) == before


def test_bills_gone_from_the_statement_go_at_the_second_read(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    before = stored(conn)
    named = (
        "select count(*) from core.lobby_reports where client_name_raw = 'Completely Kids'"
        " and period_start = '2026-01-01' and positions <> '[]'"
    )
    assert one(conn, named) == 1
    site = reading(
        monkeypatch, ACTS, lambda found: [s for s in found if "Completely Kids" not in s]
    )
    assert at(conn, store, site, 0).counts["bills_kept"] == 1
    kept = query(conn, "select cursor, xmin::text from ingest.cursors")
    at(conn, store, site, 19)
    assert stored(conn) == before
    assert query(conn, "select cursor, xmin::text from ingest.cursors") == kept
    got = at(conn, store, site, 20)
    assert got.counts["reports_changed"] == 1 and one(conn, named) == 0
    at(conn, store, site, 40)
    after = stored(conn), query(conn, "select cursor, xmin::text from ingest.cursors")
    at(conn, store, site, 60)
    assert (stored(conn), query(conn, "select cursor, xmin::text from ingest.cursors")) == after


def test_names_written_another_way_keep_the_bills(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    before = stored(conn)
    bills = "select count(*) from core.lobby_reports where positions <> '[]'"
    assert one(conn, bills) > 0

    def turned(found: list[str]) -> list[str]:
        return [re.sub(r"^((?:LB|LR)\S+) (\w+), (\w+)", r"\1 \3 \2", s) for s in found]

    got = run(conn, store, reading(monkeypatch, ACTS, turned))
    assert got.errors and "matched pairs" in got.errors[0]["message"] or got.counts["bills_kept"]
    assert stored(conn) == before


def test_a_quarter_that_begins_is_read_from_the_same_report(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site("ne")
    assert not run(conn, store, site, date(2026, 3, 31)).errors
    count = "select count(*) from core.lobby_reports where period_start >= '2026-01-01'"
    first = one(conn, count)
    assert not run(conn, store, site, date(2026, 4, 1)).errors
    assert one(conn, count) > first > 0


def _printed(*numbers: int, at: str = "10/20/2026 02:56 pm") -> list[list[str]]:
    office = "Lobbyist Registration, Room 2014 State Capitol, Lincoln NE 68509 (402) 471-2608"
    return [["a line", f"{at} {office} {n}"] for n in numbers]


def test_every_printed_page_is_there() -> None:
    nebraska.check_pages(_printed(1, 2, 3), "x")
    for numbers in ((1, 3), (2, 3), (1, 2, 2), (2, 1)):
        with pytest.raises(base.SourceError, match="is missing"):
            nebraska.check_pages(_printed(*numbers), "x")
    with pytest.raises(base.SourceError, match="another printing"):
        nebraska.check_pages(_printed(1) + _printed(1, 2, at="10/21/2026 02:56 pm")[1:], "x")
    with pytest.raises(base.SourceError, match="page 2 is missing"):
        nebraska.check_pages([*_printed(1), ["a line"]], "x")


@pytest.mark.parametrize("url", [NOW, ACTS])
def test_a_report_without_a_middle_page_is_refused(conn: Any, store: DirStore, url: str) -> None:
    load(conn, store)
    site = Site("ne")

    def first_and_last(body: bytes) -> bytes:
        reader, out, one_pdf = pypdf.PdfReader(io.BytesIO(body)), io.BytesIO(), pypdf.PdfWriter()
        for page in (reader.pages[0], reader.pages[0], reader.pages[-1]):
            one_pdf.add_page(page)
        one_pdf.write(out)
        return out.getvalue()

    site.edit(url.removeprefix(nebraska.HOST), first_and_last)
    refused(conn, store, site, "page 2 is missing")


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_ends_the_run_at_once(conn: Any, store: DirStore, status: int) -> None:
    class Refuses(Site):
        def get(self, url: str, **kw: Any) -> Response:
            self.asked.append(url)
            return Response(url, status, "text/html", b"no")

    site = Refuses("ne")
    got = run(conn, store, site)
    assert got.errors and len(site.asked) == 1


# --- the text of a report -----------------------------------------------------------------------

TOP = [
    "CLERK OF THE LEGISLATURE'S OFFICE",
    "109TH LEGISLATURE SESSION R2",
    "QUARTERLY REPORTS OF LOBBYISTS AND PRINCIPALS",
    "JANUARY 1ST THRU DECEMBER 31ST, 2026",
    nebraska.HEADER,
]


def amounts(comp: str, total: str = "0.00", wide: str = "") -> str:
    values = [comp, *["0.00"] * 20, total]
    return wide or " ".join(values)


def test_wide_amounts_that_run_together_and_a_principal_called_total_wine() -> None:
    # The columns of a wide pay and reimbursement touch in the report's text.
    wide = "117,000.00300.00 117,300.00 " + " ".join(["0.00"] * 19)
    read = nebraska.expenses(
        [
            *TOP,
            "SALAZAR, ANAHí",
            "Total Wine (Lobbyist Exempt 01/03/2019)",
            f"1 04/30/2026 {wide}",
            f"Total {wide}",
        ],
        "x",
    )
    [block] = read.blocks
    assert (block.lobbyist, block.principal, block.bad) == ("SALAZAR, ANAHí", "Total Wine", False)
    assert block.quarters[1][:2] == [Decimal("117000.00"), Decimal("300.00")]


def test_a_total_that_is_not_the_lines_marks_the_block() -> None:
    read = nebraska.expenses(
        [*TOP, "DOE, JANE", "Acme", f"1 04/30/2026 {amounts('5.00')}", f"Total {amounts('6.00')}"],
        "x",
    )
    assert read.blocks[0].bad


def test_a_block_with_no_total_is_marked_when_the_next_begins() -> None:
    first = [*TOP, "DOE, JANE", "Acme", f"1 04/30/2026 {amounts('5.00')}"]
    line = [f"1 04/30/2026 {amounts('7.00')}", f"Total {amounts('7.00')}"]
    for after in (["Other Client", *line], ["ROE, RICHARD", "Other Client", *line]):
        read = nebraska.expenses([*first, *after], "x")
        assert [(b.principal, b.bad) for b in read.blocks] == [
            ("Acme", True),
            ("Other Client", False),
        ]


def test_two_lobbyists_of_one_name_stay_two() -> None:
    line = [f"1 04/30/2026 {amounts('5.00')}", f"Total {amounts('5.00')}"]
    text = [*TOP, "DOE, JANE", "Acme", *line, "Best", *line, "DOE, JANE", "Acme", *line]
    read = nebraska.expenses(text, "x")
    who = [nebraska._who(b) for b in read.blocks]
    assert who[0] == who[1] and who[2] == f"{who[0]}-2"
    assert {b.lobbyist for b in read.blocks} == {"DOE, JANE"}  # shown as the source writes it


def test_a_bill_cell_that_wrapped_and_a_special_session() -> None:
    year, named, unread = nebraska.activity(
        [
            "STATEMENT OF ACTIVITY",
            "SECOND REGULAR SESSION - 2024",
            "Bill Lobbyist Name Principal Name Position",
            "S1",
            "LR10C",
            "A",
            "Abraham, Christine K. League of Nebraska Municipalities oppose",
            "LB20CA Loontjer, Pat Gambling with the Good Life oppose",
            "S1 LB2CAMines, Mick Husch Blackwell Strategies LLC oppose",
        ],
        "x",
    )
    assert (year, unread) == (2024, 0)
    assert [(n.special, n.bill_type, n.number) for n in named] == [
        ("1", "LRCA", 10),
        ("", "LBCA", 20),
        ("1", "LBCA", 2),
    ]
    assert named[-1].pair == "mines, mick husch blackwell strategies llc"


def test_a_bill_cell_printed_below_its_special_session_row() -> None:
    _, named, unread = nebraska.activity(
        [
            "STATEMENT OF ACTIVITY",
            "SECOND REGULAR SESSION - 2024",
            "Bill Lobbyist Name Principal Name Position",
            "S1 Abraham, Christine K. League of Nebraska Municipalities oppose",
            "LR10C",
            "A",
            "S1 Bonkiewicz, Luke Nebraska Association of County Officials support",
            "LR10C",
            "A",
            "LB1 Mueller Robak Millard Public Schools oppose",
        ],
        "x",
    )
    assert unread == 0
    assert [(n.special, n.bill_type, n.number, n.position) for n in named] == [
        ("1", "LRCA", 10, "oppose"),
        ("1", "LRCA", 10, "support"),
        ("", "LB", 1, "oppose"),
    ]
    assert named[1].pair.startswith("bonkiewicz, luke")
    assert not any(n.pair != n.pair.strip() for n in named)


def test_an_unchanged_run_reads_one_page_and_parses_nothing(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    load(conn, store)
    read: list[int | None] = []

    def lines(body: bytes, where: str, pages: int | None = None) -> list[str]:
        read.append(pages)
        return READ_LINES(body, where, pages)

    monkeypatch.setattr(nebraska, "lines", lines)
    load(conn, store)
    assert read == [1]


@pytest.mark.parametrize(
    ("heading", "principal"),
    [
        ("MACDONALD, LINDSAY HARR", "Lindsay Harr MacDonald"),
        ("BAIRD HOLM, LLP", "Baird Holm LLP"),
        ("MUELLER ROBAK", "Mueller Robak, LLC"),
    ],
)
def test_a_firm_headed_like_a_person_is_still_the_principal(heading: str, principal: str) -> None:
    assert nebraska._firm(heading) == nebraska._firm(principal)
    assert nebraska._firm(principal) != nebraska._firm("Lindsay Corporation")
