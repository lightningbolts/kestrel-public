"""State lobbying for Kentucky (K-1099, decision 0948), from the Commission's own files cut to
whole records of eight employers (AGENTS.md rule 14). The files name no address, phone or email."""

from __future__ import annotations

import gzip
import hashlib
import json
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
from kestrel_ingest.lobbying.states import base, live
from kestrel_ingest.lobbying.states import kentucky as ky
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, query

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "states" / "ky"
TODAY = date(2026, 12, 24)
KY = ky.Kentucky()
PAY, PAY_PRIOR = "/LAComp.txt", "/LACompPrior.txt"
COSTS, COSTS_PRIOR = "/EmpExp2015.txt", "/EmpExp2015Prior.txt"
BILLS = "/lecbills2026.rtf"


class Site:
    """The recorded answers by URL, with validators as the real server answers them."""

    def __init__(self, validators: bool = True) -> None:
        manifest = json.loads((FIXTURES / "manifest.json").read_text())
        self.pages = {
            url: gzip.decompress((FIXTURES / name).read_bytes()) for name, url in manifest.items()
        }
        self.validators = validators
        self.asked: list[str] = []
        self.sent = 0

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None,
        accept_gzip: bool = False,
    ) -> Response:  # fmt: skip
        self.asked.append(url)
        if url not in self.pages:
            return Response(url, 404, "text/html", b"<html>File Not Found</html>")
        body = self.pages[url]
        tag = hashlib.sha256(body).hexdigest() if self.validators else None
        if etag and etag == tag:
            return Response(url, 304, "text/plain", b"", etag=tag)
        self.sent += len(body)
        return Response(url, 200, "text/plain", body, etag=tag)

    def edit(self, part: str, change: Callable[[bytes], bytes]) -> None:
        (url,) = [u for u in self.pages if u.endswith(part)]
        self.pages[url] = change(self.pages[url])

    def body(self, part: str) -> bytes:
        (url,) = [u for u in self.pages if u.endswith(part)]
        return self.pages[url]


# --- the parsers -------------------------------------------------------------------------------


def test_the_state_is_registered() -> None:
    assert live.STATES["ky"] is ky.Kentucky


def test_pay_is_read_with_names_wrapped_over_a_page() -> None:
    body = Site().body(PAY)
    rows = ky.pay_rows(body)
    names = {r.employer for r in rows}
    # "... of Ky., " and "Inc." stand on two lines with the column line between them.
    assert "WellCare Health Insurance Company of Ky., Inc." in names
    # A break that falls inside the name leaves no space: the source writes it so everywhere.
    assert "KY Assn. of Indep. Recovery Organizations(KAIROS)" in names
    assert b"Company of Ky., ;" in body and b"\r\n(KAIROS)\r\n" in body
    first = rows[0]
    assert (first.start, first.end) == (date(2026, 1, 1), date(2026, 1, 31))
    assert first.employer in names and first.agent == first.agent.strip()


def test_the_two_files_pay_agrees_and_a_published_total_is_met() -> None:
    site = Site()
    costs = ky.cost_rows(site.body(COSTS))
    ky.reconcile(ky.pay_rows(site.body(PAY)), costs, "2026")
    # September 2026 Ethics Reporter: "KY Chamber of Commerce $495,139" for January to August.
    chamber = [c for c in costs if c.employer == "KY Chamber of Commerce"]
    total = sum((c.pay + c.expenses for c in chamber), Decimal(0))
    assert round(total) == 495139


@pytest.mark.parametrize(
    ("words", "named"),
    [
        ("HB 380, SB 189.", {("HB", 380), ("SB", 189)}),
        ("HB 2, 304, 676, HJR 68 and SCR 9", {("HB", 2), ("HB", 304), ("HB", 676), ("HJR", 68),
                                             ("SCR", 9)}),
        ("HBs 8, 195 and 199", {("HB", 8), ("HB", 195), ("HB", 199)}),
        ("HB: 36, 135 SB:109", {("HB", 36), ("HB", 135), ("SB", 109)}),
        ("House Bill 5, H.B. 6, Senate Bills 7 & 8", {("HB", 5), ("HB", 6), ("SB", 7), ("SB", 8)}),
        ("HB 2, 30 meetings, 340B and $1,500", {("HB", 2)}),
        ("HB 1, 2,500 dollars; KRS 61.874; BR 123", {("HB", 1)}),
        ("SB 3, 2026 session", {("SB", 3)}),
        ("Any issues relating to taxation", set()),
    ],
)  # fmt: skip
def test_only_numbers_named_with_a_type_are_bills(words: str, named: set[Any]) -> None:
    assert ky.bills_in(words, 2026) == {(2026, kind, number) for kind, number in named}


def test_a_year_written_against_a_bill_is_its_session() -> None:
    got = ky.bills_in("2024 HB 446 and HB239 from 2022, then SB 5", 2026)
    assert got == {(2024, "HB", 446), (2022, "HB", 239), (2026, "SB", 5)}


def test_the_bills_file_gives_each_employers_words_by_period() -> None:
    words = ky.bill_text(Site().body(BILLS))
    assert words["AARP", date(2026, 1, 1)] == "HB 380"
    assert words["AARP", date(2026, 2, 1)].startswith("Senior issues, Medicaid HB 2")
    costs = {(c.employer, c.start) for c in ky.cost_rows(Site().body(COSTS))}
    assert set(words) <= costs  # no words are given to an employer that filed no such report


# --- what a review found ------------------------------------------------------------------------

WELLCARE = (
    b"Abell Kelley ;01/01/2026 01/31/2026;"
    b"WellCare Health Insurance Company of Ky., Inc.;$1,000.00\r\n"
)
MEGAN = b"Arnold Megan ;01/01/2026 01/31/2026;KY Chamber of Commerce;$67.71"
# The sums of each fixture's amounts, added up without the parser.
TOTALS = {
    "Prior": (Decimal("740336.96"), Decimal("24197.05")),
    "": (Decimal("608035.67"), Decimal("108772.34")),
}


@pytest.mark.parametrize("suffix", TOTALS)
def test_the_parsers_give_the_fixtures_own_totals(suffix: str) -> None:
    site = Site()
    pays = ky.pay_rows(site.body(f"/LAComp{suffix}.txt"))
    costs = ky.cost_rows(site.body(f"/EmpExp2015{suffix}.txt"))
    assert (sum(p.amount for p in pays), sum(c.expenses for c in costs)) == TOTALS[suffix]


def test_an_agents_payment_is_read_to_the_cent() -> None:
    assert MEGAN in Site().body(PAY)
    (amount,) = [
        p.amount
        for p in ky.pay_rows(Site().body(PAY))
        if (p.agent, p.employer, p.start)
        == ("Arnold Megan", "KY Chamber of Commerce", date(2026, 1, 1))
    ]
    assert amount == Decimal("67.71")


def test_one_missing_payment_is_refused() -> None:
    """$1,000 of $608,036 is within the year's allowance, but not within that employer's."""
    site = Site()
    assert WELLCARE in site.body(PAY)
    site.edit(PAY, lambda b: b.replace(WELLCARE, b""))
    with pytest.raises(base.SourceError, match="WellCare"):
        ky.reconcile(ky.pay_rows(site.body(PAY)), ky.cost_rows(site.body(COSTS)), "2026")


def nine_pages(body: bytes) -> bytes:
    pages = body.split(b"\\sect\\sectd")
    assert len(pages) > 10
    return b"\\sect\\sectd".join(pages[:9])


def test_a_bills_file_cut_after_a_page_is_refused() -> None:
    cut = nine_pages(Site().body(BILLS)).removesuffix(b"\\par\\pard")
    assert cut.endswith(b"Page }\n")
    with pytest.raises(base.SourceError, match="not a whole RTF"):
        ky.bill_text(cut)


def test_a_bills_list_short_by_a_tenth_is_refused(conn: Any, store: DirStore) -> None:
    load(conn, store)
    site = Site()
    whole = len(ky.bill_text(site.body(BILLS)))
    site.edit(BILLS, lambda b: nine_pages(b) + b"\\sect\\sectd}")
    assert (whole, len(ky.bill_text(site.body(BILLS)))) == (40, 36)
    refused(conn, store, site, "bills has 36 rows and had 40")


def test_kentuckys_own_way_of_writing_a_session_is_read() -> None:
    words = ky.bill_text(Site().body("/lecbills2025.rtf"))
    ours = " ".join(v for (employer, _), v in words.items() if employer == "7-Eleven")
    assert "RS25sb100; RS25hb11" in ours
    assert {(2025, "SB", 100), (2025, "HB", 11)} <= ky.bills_in(ours, 2025)
    got = ky.bills_in("rs26 hb282; RS24HB19, rs24sjr149 Hb 79, senate bill 89", 2026)
    assert got == {(2026, "HB", 282), (2024, "HB", 19), (2024, "SJR", 149), (2026, "HB", 79),
                   (2026, "SB", 89)}  # fmt: skip


@pytest.mark.parametrize(
    ("words", "named"),
    [
        ("2025 HB 2 2024 SB 3", {(2025, "HB", 2), (2024, "SB", 3)}),
        ("HB 5 2025 HB 6", {(2026, "HB", 5), (2025, "HB", 6)}),
        ("HB 2 of 2024 SB 3", {(2024, "HB", 2), (2026, "SB", 3)}),
    ],
)
def test_a_year_before_a_bill_belongs_to_that_bill(words: str, named: set[Any]) -> None:
    assert ky.bills_in(words, 2026) == named


@pytest.mark.parametrize(
    ("part", "old", "new", "parse"),
    [
        (PAY, b"01/01/2026 01/31/2026", b"01/01/2026 02/28/2026", ky.pay_rows),
        (COSTS, b"01/01/2026  -  01/31/2026", b"01/01/2026  -  02/28/2026", ky.cost_rows),
        (BILLS, b"01/01/2026  to  01/31/2026", b"01/01/2026  to  02/28/2026", ky.bill_text),
    ],
)
def test_a_period_that_is_not_one_of_kentuckys_is_refused(
    part: str, old: bytes, new: bytes, parse: Callable[[bytes], Any]
) -> None:
    body = Site().body(part)
    assert old in body
    with pytest.raises(base.SourceError, match="not a reporting period"):
        parse(body.replace(old, new, 1))


# --- loading -----------------------------------------------------------------------------------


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
        ensure_state(c, "ky")
        for year in (2022, 2023, 2024, 2025, 2026):
            add_session(c, KY.jurisdiction, f"{year}RS", "regular", date(year, 1, 4))
        add_bill(c, KY.jurisdiction, "2026RS", "HB", 380)
        add_bill(c, KY.jurisdiction, "2026RS", "SB", 189)
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, site: Site, today: date = TODAY) -> Any:
    return base.run_state(conn, site, store, ky.Kentucky(), today)


def load(conn: Any, store: DirStore, site: Site | None = None) -> Any:
    got = run(conn, store, site or Site())
    assert not got.errors, got.errors
    return got


def stored(conn: Any) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        KY.jurisdiction,
    )


def refused(conn: Any, store: DirStore, site: Site, words: str) -> None:
    before = stored(conn)
    got = run(conn, store, site)
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn) == before


def test_pay_is_stored_once_and_bills_stand_on_the_employers_report(
    conn: Any, store: DirStore
) -> None:
    site = Site()
    got = load(conn, store, site)
    assert got.counts["bill_entries_without_report"] == 0
    # Six files, each asked for once; no year but the two published is looked for again.
    assert sorted(site.asked) == sorted(site.pages)
    agents = query(
        conn,
        "select count(*), sum(compensation), count(expenses), count(*) filter (where"
        " cardinality(bill_numbers) > 0) from core.lobby_reports where filer_state_id like 'a-%'",
    )[0]
    employers = query(
        conn,
        "select count(*), count(compensation), sum(expenses) from core.lobby_reports"
        " where filer_state_id like 'e-%'",
    )[0]
    pays = ky.pay_rows(site.body(PAY)) + ky.pay_rows(site.body(PAY_PRIOR))
    costs = ky.cost_rows(site.body(COSTS)) + ky.cost_rows(site.body(COSTS_PRIOR))
    assert agents == [len(pays), sum(p.amount for p in pays), 0, 0]
    assert employers == [len(costs), 0, sum(c.expenses for c in costs)]
    assert query(
        conn,
        "select b.base_number from core.lobby_bill_links l join core.bills b on b.id = l.bill_id"
        " where l.period_start = date '2026-01-01' and b.base_number = 380 limit 1",
    ) == [[380]]


def test_the_rollup_totals_each_year_and_touches_no_other_place(conn: Any, store: DirStore) -> None:
    load(conn, store)
    others = query(
        conn,
        "select count(*) from core.lobby_jurisdiction_periods where jurisdiction_id <> %s",
        KY.jurisdiction,
    )
    rollups.register(conn, KY.jurisdiction, KY.source)
    conn.commit()
    rollups.refresh(conn, place=KY.jurisdiction)
    site = Site()
    want = sum(
        [p.amount for p in ky.pay_rows(site.body(PAY))]
        + [c.expenses for c in ky.cost_rows(site.body(COSTS))],
        Decimal(0),
    )
    assert query(
        conn,
        "select spend, reports_no_amount from core.lobby_jurisdiction_periods"
        " where jurisdiction_id = %s and period_start = date '2026-01-01'",
        KY.jurisdiction,
    ) == [[want, 0]]
    assert (
        query(
            conn,
            "select count(*) from core.lobby_jurisdiction_periods where jurisdiction_id <> %s",
            KY.jurisdiction,
        )
        == others
    )


@pytest.mark.parametrize("validators", [True, False])
def test_an_unchanged_second_run_writes_only_its_run_log(
    conn: Any, store: DirStore, validators: bool
) -> None:
    load(conn, store, Site(validators))
    before = stored(conn)
    cursor = query(conn, "select cursor, updated_at from ingest.cursors")
    site = Site(validators)
    again = load(conn, store, site)
    assert stored(conn) == before
    assert query(conn, "select cursor, updated_at from ingest.cursors") == cursor
    assert not any(again.counts[k] for k in ("reports_added", "reports_changed", "bill_links"))
    if validators:
        assert site.sent == 0 and len(site.asked) == 6


def test_one_changed_file_reads_its_year_again(conn: Any, store: DirStore) -> None:
    load(conn, store)
    site = Site()
    assert b".00\r\n" in site.body(PAY)
    site.edit(PAY, lambda b: b.replace(b".00\r\n", b".25\r\n", 1))
    got = load(conn, store, site)
    assert (got.counts["reports_changed"], got.counts["reports_added"]) == (1, 0)


ERROR_PAGE = b"<html><body><h1>Please sign in</h1></body></html>\r\n"


@pytest.mark.parametrize(
    ("part", "words"),
    [(COSTS, "cannot be read"), (PAY, "not the list"), (BILLS, "not a whole RTF")],
)
def test_an_error_page_answered_with_200_is_refused(
    conn: Any, store: DirStore, part: str, words: str
) -> None:
    load(conn, store)
    site = Site()
    site.edit(part, lambda _: ERROR_PAGE)
    refused(conn, store, site, words)


def cut_at_a_line(body: bytes) -> bytes:
    lines = body.split(b"\r\n")
    return b"\r\n".join(lines[: len(lines) * 2 // 3]) + b"\r\n"


@pytest.mark.parametrize("part", [PAY, COSTS, BILLS])
def test_a_cut_answer_is_refused(conn: Any, store: DirStore, part: str) -> None:
    load(conn, store)
    site = Site()
    site.edit(part, lambda body: body[: len(body) * 2 // 3])
    refused(conn, store, site, "cut" if part != BILLS else "RTF")


@pytest.mark.parametrize(
    ("part", "words"), [(PAY, "differ by"), (COSTS, "differ by"), (BILLS, "RTF")]
)
def test_a_list_cut_at_a_line_end_is_refused(
    conn: Any, store: DirStore, part: str, words: str
) -> None:
    """A first load has no earlier count to compare with: the files check each other."""
    site = Site()
    site.edit(part, cut_at_a_line)
    got = run(conn, store, site)
    assert [e for e in got.errors if words in e["message"]], got.errors
    assert not query(conn, "select 1 from core.lobby_reports where period_start >= '2026-01-01'")


def moved_costs(body: bytes) -> bytes:
    lines = [line.split(b";") for line in body.split(b"\r\n") if line]
    return b"".join(b";".join([*c[:2], c[6], *c[2:6]]) + b"\r\n" for c in lines)


@pytest.mark.parametrize(
    ("part", "change", "words"),
    [
        (COSTS, moved_costs, "does not add up"),
        (PAY, lambda b: b.replace(b"Report Period;Employer", b"Employer;Report Period"), "not the"),
        (BILLS, lambda b: b.replace(b"posx5459", b"posx6000"), "out of place"),
    ],
)
def test_a_moved_column_is_refused(
    conn: Any, store: DirStore, part: str, change: Callable[[bytes], bytes], words: str
) -> None:
    load(conn, store)
    site = Site()
    site.edit(part, change)
    refused(conn, store, site, words)


def test_a_year_the_commission_no_longer_publishes_keeps_its_rows(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    before = stored(conn)
    # The next year's files: this year's move to "Prior", and last year's are gone.
    site = Site()
    for current, prior in ((PAY, PAY_PRIOR), (COSTS, COSTS_PRIOR)):
        moved = site.body(current)
        site.edit(prior, lambda _, moved=moved: moved)
        year = lambda b: b.replace(b"/2026", b"/2027")  # noqa: E731
        site.edit(current, year)
    got = run(conn, store, site, date(2027, 3, 1))
    assert all("2027" in e["where"] for e in got.errors), got.errors  # no bills file yet, or rows
    kept = {row[0]: row for row in stored(conn)}
    assert all(kept[row[0]] == row for row in before)
