"""New York lobbying (K-996, decision 0886), from recorded fixtures only: `k996_record.py`."""

from __future__ import annotations

import copy
import gzip
import io
import json
import urllib.error
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import k996_record as rec
import pg8000.dbapi
import pytest
from kestrel_ingest import http
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, live
from kestrel_ingest.lobbying.states import new_york as ny
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_bill, add_session, one, query, versions

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "states" / "ny"
TODAY = date(2026, 12, 23)
C, P = ny.CLIENTS, ny.CORPORATIONS


class Portal:
    """The recorded answers by URL. `fails` are URLs left unanswered that many times, and `says`
    the URLs answered with another status or body, each once for every entry."""

    def __init__(self) -> None:
        manifest = json.loads((FIXTURES / "manifest.json").read_text())
        self.pages = {
            url: gzip.decompress((FIXTURES / name).read_bytes()) for name, url in manifest.items()
        }
        self.asked: list[str] = []
        self.fails: dict[str, int] = {}
        self.says: dict[str, list[tuple[int, bytes]]] = {}
        self.then: Callable[[str], None] = lambda url: None
        self.timeout = 180.0

    def get(self, url: str, **_: Any) -> Response:
        self.asked.append(url)
        if self.fails.get(url):
            self.fails[url] -= 1
            raise TimeoutError("The read operation timed out")
        if self.says.get(url):
            status, said = self.says[url].pop(0)
            return Response(url, status, "text/html", said)
        body = self.pages[url]
        self.then(url)
        return Response(url, 200, "application/json", body)

    def data(self) -> list[str]:
        return [u for u in self.asked if "/resource/" in u]

    def url(self, dataset: ny.Dataset, column: str) -> str:
        """The dataset's one page grouped by `column` (its own rows, not the counts)."""
        found = [
            u
            for u in self.pages
            if dataset.id in u and column in parse_qs(urlsplit(u).query).get("$group", [""])[0]
        ]
        assert len(found) == 1, found
        return found[0]

    def edit(self, dataset: ny.Dataset, column: str, change: Callable[[list[Any]], Any]) -> None:
        url = self.url(dataset, column)
        rows = json.loads(self.pages[url])
        self.pages[url] = json.dumps(change(rows) or rows).encode()

    def counts(self, dataset: ny.Dataset) -> str:
        (found,) = [
            u for u in self.pages
            if dataset.id in u and parse_qs(urlsplit(u).query).get("$group") == [ny.ID]
        ]  # fmt: skip
        return found

    def recount(self, dataset: ny.Dataset, add: dict[int, tuple[int, int, int]]) -> None:
        """Counts for more reports, in the counts page and in the portal's own totals."""
        url = self.counts(dataset)
        rows = json.loads(self.pages[url]) + [
            {ny.ID: str(n), ny.ROWS: str(a), "item_rows": str(b), "bill_rows": str(c)}
            for n, (a, b, c) in add.items()
        ]
        self.pages[url] = json.dumps(rows).encode()
        said = json.loads(self.pages[ny.totals_url(dataset.id)])
        sums = [sum(int(r[k]) for r in rows) for k in (ny.ROWS, "item_rows", "bill_rows")]
        for column in said["columns"]:
            of = column["cachedContents"]
            of["count"] = str(sums[0])
            if column["fieldName"] == dataset.item[0]:
                of["non_null"] = str(sums[1])
            if column["fieldName"] == dataset.focus:
                of["top"] = [{"item": "State Bill", "count": str(sums[2])}]
        self.pages[ny.totals_url(dataset.id)] = json.dumps(said).encode()

    def drop(self, dataset: ny.Dataset, number: int) -> None:
        """The dataset without one report: every page of its rows, the counts and the totals."""
        for url in [u for u in self.pages if dataset.id in u and "group=" in u]:
            rows = json.loads(self.pages[url])
            kept = [r for r in rows if int(r[ny.ID]) != number]
            self.pages[url] = json.dumps(kept).encode()
        self.recount(dataset, {})

    def restamp(self, dataset: ny.Dataset = C, when: str = "2099-01-20T00:00:00+0000") -> None:
        url = ny.stamp_url(dataset.id)
        self.pages[url] = json.dumps(
            {**json.loads(self.pages[url]), "dataUpdatedAt": when}
        ).encode()

    def heads(self, dataset: ny.Dataset, number: int) -> list[dict[str, Any]]:
        rows = json.loads(self.pages[self.url(dataset, dataset.pay)])
        return [r for r in rows if int(r[ny.ID]) == number]


def outside_lobbyists_only() -> Portal:
    """As recorded, but Uber, which names itself among its seven lobbyists, names only the six
    firms: the row of its expenses and bills is then the client's alone."""
    portal = Portal()

    def change(rows: list[Any]) -> None:
        for r in rows:
            if int(r[ny.ID]) == rec.UBER and r[C.lobbyist].upper().startswith("UBER"):
                r[C.lobbyist] = None

    portal.edit(C, C.pay, change)
    return portal


def loader() -> ny.NewYork:
    return ny.NewYork(span=rec.SPAN, only=rec.ONLY)


NY = ny.NewYork().jurisdiction


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    owner = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    owner.cursor().execute(
        "truncate core.lobby_reports, core.lobby_bill_links, core.lobby_sources,"
        " core.lobby_org_periods, core.lobby_filer_periods, core.lobby_jurisdiction_periods,"
        " ingest.cursors cascade"
    )
    owner.commit()
    owner.close()
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_state(c, "ny")
        for year in (2017, 2019, 2021, 2023, 2025):
            add_session(c, NY, f"{year}-{year + 1}", "regular", date(year, 1, 8))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def load(
    conn: Any, store: DirStore, portal: Portal, *, fails: bool = False, now: datetime | None = None
) -> Any:
    run = base.run_state(conn, portal, store, loader(), TODAY, now=now)
    assert bool(run.errors) == fails, run.errors
    return run


def stored(conn: Any, client: str) -> list[list[Any]]:
    """Filer, start, pay, expenses, passed on, and how many bills: the rows of one client."""
    return query(
        conn,
        "select lobbyist_name, period_start, compensation, expenses, passed_through,"
        " cardinality(bill_numbers) from core.lobby_reports"
        " where client_name_raw ilike %s and removed_at is null order by 2, 1",
        client + "%",
    )


def total(conn: Any) -> Decimal:
    return one(
        conn,
        "select sum(coalesce(compensation, 0) + coalesce(expenses, 0)) from core.lobby_reports"
        " where removed_at is null",
    )


# --- pure parsing -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("S1234A", {("S", 1234)}),
        ("A.5678", {("A", 5678)}),
        ("s.1168-a", {("S", 1168)}),
        ("S. 03397-A", {("S", 3397)}),
        ("A2034A-support", {("A", 2034)}),
        ("S2011-Support on Civil Service and Pensions Agenda", {("S", 2011)}),
        ("A10139, S9041", {("A", 10139), ("S", 9041)}),
        ("S8307-C/A8807-C Part Q", {("S", 8307), ("A", 8807)}),
        ("Senate Bill No. 88", {("S", 88)}),
        ("S.B. 1234", {("S", 1234)}),
        ("Intro 0118", set()),
        ("Medicaid 2024 budget", set()),
        ("Long Term Care Advocacy Project", set()),
        ("S0", set()),
        ("S123 A.456", {("S", 123), ("A", 456)}),
        ("S123 A456", {("S", 123), ("A", 456)}),
        ("S123 A 456", {("S", 123), ("A", 456)}),
        ("S123 A.B. 456", {("S", 123), ("A", 456)}),
        ("S123-A.456", {("S", 123), ("A", 456)}),
        ("S123A.456", {("S", 123), ("A", 456)}),
        ("A123 S No. 456", {("A", 123), ("S", 456)}),
        ("S123 A", {("S", 123)}),
        ("S123-A A456-B", {("S", 123), ("A", 456)}),
    ],
)
def test_a_bill_is_read_without_its_print(written: str, said: set[tuple[str, int]]) -> None:
    assert ny.bills(written) == said


def test_periods_and_sessions() -> None:
    assert ny.period("2024", "Jan/June") == (date(2024, 1, 1), date(2024, 6, 30))
    assert ny.period("2024", "July/Dec") == (date(2024, 7, 1), date(2024, 12, 31))
    assert ny.period("2024", "Jan/Feb") == (date(2024, 1, 1), date(2024, 2, 29))
    assert ny.period(None, "Jan/Feb") is None
    assert ny.period("2024", "Annual") is None
    assert ny.session(date(2024, 7, 1)) == "2023-2024"
    assert ny.session(date(2025, 1, 1)) == "2025-2026"


def test_chunks_hold_every_report_once() -> None:
    sizes = {n: 700_000 for n in range(1, 8)} | {9: 5_000_000, 10: 1}
    got = list(ny.chunks(sizes))
    assert [n for part in got for n in part] == sorted(sizes)
    assert all(len(p) == 1 or sum(sizes[n] for n in p) <= ny.CHUNK_ROWS for p in got)


# --- the load ---------------------------------------------------------------------------------


def test_a_repeated_amount_is_counted_once(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    heads = portal.heads(C, rec.UBER)
    assert len(heads) == 7 and {h[ny.ROWS] for h in heads} == {"86"}  # 602 rows, one report
    rows = stored(conn, "UBER TECHNOLOGIES")
    assert len(rows) == 7
    assert sum(r[2] for r in rows) == sum(Decimal(h[C.pay]) for h in heads) == 256330
    # The report's expenses repeat beside every lobbyist and belong to the client alone.
    assert [(r[0], r[3]) for r in rows if r[3]] == [
        ("UBER TECHNOLOGIES, INC. AND AFFILIATES", Decimal(6850))
    ]


def test_bills_of_several_lobbyists_belong_to_the_client(conn: Any, store: DirStore) -> None:
    load(conn, store, Portal())
    named = [r[0] for r in stored(conn, "UBER TECHNOLOGIES") if r[5]]
    assert named == ["UBER TECHNOLOGIES, INC. AND AFFILIATES"]
    # One lobbyist: the report's bills are that lobbyist's.
    ((name, _, _, _, _, bills),) = stored(conn, "NEW YORK STATE ENERGY COALITION")
    assert name == "DICKINSON & AVELLA, PLLC" and bills == 28


def filing(number: int, client: str, months: str = "Jan/June", **pay: Any) -> ny.Filing:
    when = ny.period(2020, months)
    assert when is not None
    found = ny.Filing(number, *when, client, 0, C)
    for who, paid in pay.items():
        for amount in paid if isinstance(paid, list) else [paid]:
            found.pays(who.replace("_", " "), amount)
    return found


def built(*found: ny.Filing) -> list[base.Report]:
    return ny.reports(ny.newest(found), lambda name, n: None)


def expense(entry: int, amount: str, repaid: str = "No", rows: int = 12) -> dict[str, Any]:
    return {
        ny.ID: "1", C.item[0]: amount, C.item[1]: "2020-05-08T00:00:00.000", C.repaid: repaid,
        "entry": f"-{entry}-", ny.ROWS: str(rows),
    }  # fmt: skip


def read_one(rows: list[dict[str, Any]], dataset: ny.Dataset = C) -> ny.Filing:
    """One report with these expense groups, through the loader's own reading."""
    head = {
        ny.ID: "1", "reporting_year": "2020", "reporting_period": "Jan/June",
        dataset.client: "Acme", dataset.lobbyist: "Firm", dataset.pay: "10", ny.ROWS: "99",
    }  # fmt: skip
    held = sum(int(r[ny.ROWS]) for r in rows)

    class Answers(ny.Portal):
        def stated(self, dataset: ny.Dataset) -> ny.Size:
            return ny.Size(99, held, 0)

        def counted(self, dataset: ny.Dataset) -> dict[int, ny.Size]:
            return {1: ny.Size(99, held, 0)}

        def rows(self, asked: str, times: int) -> Any:
            return [(r, 1) for r in (rows if "not+null" in asked else [head])]

    run = SimpleNamespace(counts=Counter())
    (found,) = Answers(SimpleNamespace(run=run), {}, 10).read(dataset)  # type: ignore[arg-type]
    return found


def test_equal_expenses_are_each_counted() -> None:
    # Two expenses of $500 on one day, each repeated over 12 rows: the source gives each an id.
    ids = (1562870509071, 1562870524846)
    assert read_one([expense(i, "500") for i in ids]).expenses() == 1000
    # One expense of 24 rows is one, and so is one whose rows came in two groups.
    assert read_one([expense(ids[0], "500", rows=24)]).expenses() == 500
    assert read_one([expense(ids[0], "500"), expense(ids[0], "500")]).expenses() == 500
    with pytest.raises(ny.SourceError, match="expense id of another form"):
        read_one([expense(7, "500")])
    # As recorded: the two $8 rides of one report have two ids.
    rows = json.loads(Portal().pages[Portal().url(C, C.item[0])])
    eights = [r for r in rows if int(r[ny.ID]) == rec.REPEATED and r[C.item[0]] == "8"]
    assert len(eights) == len({r["entry"] for r in eights}) > 1


def test_equal_expenses_of_a_corporation_are_never_overstated() -> None:
    def group(first: int, last: int) -> dict[str, Any]:
        return {
            ny.ID: "1", P.item[0]: "500", ny.ROWS: "36",
            "first_id": f"1-49984-1000011-13-{first}-0-0-0-0-0",
            "last_id": f"1-60714-1000011-87-{last}-0-0-0-0-0",
        }  # fmt: skip

    one_, two = 1784046056076, 1784046056077
    assert read_one([group(one_, one_)], P).expenses() == 500
    assert read_one([group(one_, two)], P).expenses() == 1000


def test_an_expense_paid_back_to_a_lobbyist_is_counted_once() -> None:
    """The Commission's own 2024 figure for its largest client, $11,479,165, is reached only with
    the $8,295,163 marked "Yes". The separate column that repeats such expenses is never read."""
    no, yes = expense(1562870509071, "500"), expense(1562870524846, "300", "Yes")
    assert read_one([no, yes]).expenses() == 800
    assert read_one([no]).expenses() == 500
    assert read_one([yes]).expenses() == 300
    assert not [u for u in Portal().pages if "current_period_reimbursement" in u]


def test_missing_pay_is_not_zero() -> None:
    assert ny.money(None) is None and ny.money(" ") is None and ny.money("0") == 0
    (none,), (zero,) = built(filing(1, "Acme", Firm=None)), built(filing(1, "Acme", Firm="0"))
    assert none.compensation is None and none.expenses is None
    assert zero.compensation == 0
    # A missing amount beside a stated one leaves what is stated.
    ((known, missing),) = [built(filing(1, "Acme", A=[None, "5"], B=None))]
    assert (known.compensation, missing.compensation) == (5, None)


def test_one_payment_under_two_spellings_is_one() -> None:
    twice = filing(1, "Acme", ACME_CONSULTING=20000)
    twice.pays("Acme Consulting", 20000)
    twice.pays("Acme Consulting,", 20000)
    assert [r.compensation for r in built(twice)] == [20000]
    # Two amounts are two agreements.
    twice.pays("Acme Consulting", 5000)
    assert [r.compensation for r in built(twice)] == [25000]


def test_a_client_that_writes_its_name_another_way_is_one_client() -> None:
    def stand(*found: ny.Filing) -> list[int]:
        return sorted(f.number for f in ny.newest(found))

    # Only the punctuation differs: the later report stands, whatever it says.
    assert stand(filing(1, "ACME & SONS, LLC.", FIRM=10), filing(2, "Acme and Sons LLC", X=30)) == [
        2
    ]
    # The legal form differs: the later one repeats a lobbyist's pay, or both stand.
    assert stand(filing(2, "Acme Inc.", FIRM_LLC=10, B=5), filing(1, "THE ACME CO", FIRM=10)) == [2]
    assert stand(filing(1, "Acme Inc.", FIRM=10), filing(2, "Acme LLC", FIRM=20)) == [1, 2]
    assert stand(filing(1, "Acme Inc.", FIRM=0), filing(2, "Acme LLC", FIRM=0)) == [1, 2]
    # Every version counts: the second repeats the first's pay, and the third replaces both.
    chain = [filing(1, "Acme Inc.", X=10000), filing(2, "Acme LLC", X=10000)]
    assert stand(*chain, filing(3, "Acme LLC", X=12000)) == [3]
    assert stand(*chain, filing(3, "ACME INC", X=12000)) == [3]
    assert sum(r.compensation or 0 for r in built(*chain, filing(3, "Acme LLC", X=12000))) == 12000
    # The last one drops the lobbyist that linked them.
    assert stand(*chain, filing(3, "Acme LLC", Y=7)) == [3]
    # One name with and without a space is one client, although only one of them shows a legal form.
    assert stand(filing(1, "ACME CO", X=5), filing(2, "ACMECO", X=5)) == [2]
    spaced = [filing(1, "ACME CO", X=5), filing(2, "ACMECO", Y=6), filing(3, "Acme LLC", X=5)]
    assert stand(*spaced) == [3]
    # Other words name another company, even at the same pay.
    towns = ("LIBERTY (New York Water) Corp.", "LIBERTY (ST. LAWRENCE GAS) CORP.")
    assert stand(filing(1, towns[0], FIRM=10), filing(2, towns[1], FIRM=10)) == [1, 2]


def test_an_amendment_replaces(conn: Any, store: DirStore) -> None:
    portal = Portal()
    first, last = (portal.heads(C, n)[0] for n in rec.AMENDED)
    assert (first[C.pay], last[C.pay]) == ("14583", "87498")
    load(conn, store, portal)
    ((_, start, pay, *_),) = stored(conn, "NEW YORK STATE ENERGY COALITION")
    assert (start, pay) == (date(2024, 1, 1), Decimal(87498))
    # An amendment that arrives later changes the same row, and one that drops a lobbyist
    # removes that row.
    before = {r[0] for r in versions(conn)}
    gone = "PARKPOINT STRATEGIES LLC"

    def amend(rows: list[Any]) -> list[Any]:
        new = [copy.deepcopy(r) for r in rows if int(r[ny.ID]) == rec.UBER]
        for r in new:
            r[ny.ID] = "900000"
        return rows + [r for r in new if r[C.lobbyist] != gone]

    portal.edit(C, C.pay, amend)
    portal.recount(C, {900000: (6 * 86, 0, 0)})
    (ends,) = [u for u in portal.pages if C.id in u and "max%28" in u]
    portal.pages[ends] = portal.pages[ends].replace(str(rec.UBER).encode(), b"900000")
    # The new id widens the last range: the same rows under the new URL.
    for url in list(portal.pages):
        portal.pages[url.replace(f"and+{rec.UBER}", "and+900000")] = portal.pages[url]
    portal.restamp()
    run = load(conn, store, portal)
    assert run.counts["reports_removed"] == 1 and run.counts["reports_added"] == 0
    assert gone not in {r[0] for r in stored(conn, "UBER TECHNOLOGIES")}
    assert {r[0] for r in versions(conn)} == before


FIRST = datetime(2026, 12, 23, 9, tzinfo=UTC)
LOST = "STATEWIDE PUBLIC AFFAIRS"


def without_one_report(conn: Any, store: DirStore) -> Portal:
    """Loaded whole, and read again after the source lost one report."""
    load(conn, store, Portal(), now=FIRST - timedelta(days=1))
    assert len(stored(conn, LOST)) == 1
    portal = Portal()
    portal.drop(C, rec.FIRM)
    portal.restamp()
    run = load(conn, store, portal, now=FIRST)
    assert (run.counts["reports_missed"], run.counts["reports_removed"]) == (1, 0)
    assert len(stored(conn, LOST)) == 1
    return portal


def test_a_filing_is_a_client_a_period_and_a_dataset() -> None:
    firms = built(filing(1, "Acme", Firm_A=10, Firm_B=20))
    assert len(firms) == 2 and len({r.source_key for r in firms}) == 2
    assert len({loader().filing(r.source_key) for r in firms}) == 1
    others = built(filing(2, "Acme", "July/Dec", Firm_A=10), filing(3, "Other", Firm_A=10))
    assert len({loader().filing(r.source_key) for r in [*firms, *others]}) == 3


def test_a_lost_report_waits_for_a_second_read(conn: Any, store: DirStore) -> None:
    """The datasets change about twice a year, so the second read is an unchanged stamp."""
    portal = without_one_report(conn, store)
    before = versions(conn)
    portal.asked.clear()
    run = load(conn, store, portal, now=FIRST + timedelta(hours=19))
    assert not portal.data() and run.counts["reports_removed"] == 0
    assert versions(conn) == before and len(stored(conn, LOST)) == 1
    run = load(conn, store, portal, now=FIRST + timedelta(hours=21))
    assert not portal.data() and run.counts["reports_removed"] == 1
    assert stored(conn, LOST) == []
    # And only once: a later day has nothing left to remove.
    run = load(conn, store, portal, now=FIRST + timedelta(days=2))
    assert run.counts["reports_removed"] == 0


def test_a_lost_report_missing_from_a_second_whole_read_goes(conn: Any, store: DirStore) -> None:
    portal = without_one_report(conn, store)
    portal.restamp(when="2099-02-20T00:00:00+0000")
    run = load(conn, store, portal, now=FIRST + timedelta(days=1))
    assert portal.data() and run.counts["reports_removed"] == 1
    assert stored(conn, LOST) == []


def test_a_report_that_comes_back_stays(conn: Any, store: DirStore) -> None:
    without_one_report(conn, store)
    portal = Portal()
    portal.restamp(when="2099-02-20T00:00:00+0000")
    run = load(conn, store, portal, now=FIRST + timedelta(hours=10))
    assert (run.counts["reports_back"], run.counts["reports_removed"]) == (1, 0)
    run = load(conn, store, portal, now=FIRST + timedelta(days=3))
    assert run.counts["reports_removed"] == 0 and len(stored(conn, LOST)) == 1


def test_a_portal_that_does_not_answer_confirms_nothing(conn: Any, store: DirStore) -> None:
    portal = without_one_report(conn, store)
    portal.fails = {ny.stamp_url(C.id): 3}
    run = load(conn, store, portal, fails=True, now=FIRST + timedelta(days=1))
    assert run.counts["reports_removed"] == 0 and len(stored(conn, LOST)) == 1


def test_pay_a_client_already_reports_is_passed_on(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    ((name, _, pay, _, passed, _),) = stored(conn, "STATEWIDE PUBLIC AFFAIRS")
    assert (name, pay, passed) == ("HODES & LANDY, INC.", Decimal(22500), True)
    assert not any(r[4] for r in stored(conn, "METROPOLITAN COLLEGE"))
    # Without the client's own payment to the firm, nothing else holds that money.
    portal = Portal()

    def unpaid(rows: list[Any]) -> None:
        for r in rows:
            if int(r[ny.ID]) == rec.ITS_CLIENT:
                r[C.pay] = "0"

    portal.edit(C, C.pay, unpaid)
    portal.restamp()
    load(conn, store, portal)
    assert not any(r[4] for r in stored(conn, "STATEWIDE PUBLIC AFFAIRS"))


def test_a_public_corporation(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    rows = stored(conn, "Rochester Genesee")
    assert [(r[0], r[1], r[2]) for r in rows if r[1].year == 2024] == [
        ("O'Donnell & Associates, LLC", date(2024, 7, 1), Decimal(15914)),
        ("OSTROFF ASSOCIATES, INC.", date(2024, 7, 1), Decimal(10610)),
        ("Rochester Genesee Transportation Authority", date(2024, 7, 1), Decimal(1398)),
    ]
    assert (
        one(conn, "select count(*) from core.lobby_reports where lobbyist_name like 'Employee%%'")
        == 0
    )


def test_a_second_run_asks_and_writes_nothing(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    before = versions(conn)
    raw = one(conn, "select count(*) from ingest.raw_objects")
    portal.asked.clear()
    run = load(conn, store, portal)
    assert portal.data() == [] and len(portal.asked) == 2
    assert versions(conn) == before
    assert run.counts["slices_unchanged"] == 10
    assert one(conn, "select count(*) from ingest.raw_objects") - raw <= 2
    # Rewritten with the same content: read once, whole, and no row written.
    portal.restamp()
    portal.asked.clear()
    run = load(conn, store, portal)
    assert len(portal.data()) == len(set(portal.data())) > 0
    assert versions(conn) == before
    assert run.counts["reports_changed"] == run.counts["reports_added"] == 0
    portal.asked.clear()
    load(conn, store, portal)
    assert portal.data() == []


def test_a_dataset_rewritten_between_two_pages_is_refused(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    before = versions(conn)
    # The rows no longer add up to the counts taken first, and do not when asked again.
    portal.edit(C, C.pay, lambda rows: rows[1:])
    portal.restamp()
    run = load(conn, store, portal, fails=True)
    assert "changed while it was read" in run.errors[0]["message"]
    assert versions(conn) == before
    # Every page is whole, but the stamp moved before the last.
    portal = Portal()
    portal.restamp()
    last = portal.url(C, C.number)
    portal.then = lambda url: portal.restamp(C, "2099-01-21T00:00:00+0000") if url == last else None
    run = load(conn, store, portal, fails=True)
    assert "rewrote a dataset while it was read" in run.errors[0]["message"]
    assert versions(conn) == before
    # One reading serves every year, a refused one too.
    assert len(portal.data()) == len(set(portal.data()))


@pytest.mark.parametrize("page", ["counts", "expenses", "bills", "headings"])
@pytest.mark.parametrize("dataset", [C, P], ids=["clients", "corporations"])
def test_a_short_answer_is_never_the_truth(
    conn: Any, store: DirStore, page: str, dataset: ny.Dataset
) -> None:
    portal = Portal()
    load(conn, store, portal)
    before = versions(conn)
    if page == "expenses" and dataset is P:
        return  # the two recorded corporations itemize none, so nothing is asked
    url = {
        "counts": lambda: portal.counts(dataset),
        "expenses": lambda: portal.url(dataset, dataset.item[0]),
        "bills": lambda: portal.url(dataset, dataset.number),
        "headings": lambda: portal.url(dataset, dataset.pay),
    }[page]()
    whole = json.loads(portal.pages[url])
    for day, short in ((20, []), (22, whole[:-1])):
        # Once: it is asked again, and the answer that adds up is taken.
        portal.restamp(dataset, f"2099-01-{day}T00:00:00+0000")
        portal.says = {url: [(200, json.dumps(short).encode())]}
        run = load(conn, store, portal)
        assert run.counts["answers_short"] == 1 and versions(conn) == before
        # Always: no year changes.
        portal.restamp(dataset, f"2099-01-{day + 1}T00:00:00+0000")
        portal.says = {url: [(200, json.dumps(short).encode())] * 9}
        run = load(conn, store, portal, fails=True)
        assert len(run.errors) == 10 and versions(conn) == before
        portal.says = {}


def test_a_dataset_must_hold_what_the_portal_states(conn: Any, store: DirStore) -> None:
    portal = Portal()
    said = json.loads(portal.pages[ny.totals_url(C.id)])
    said["columns"][0]["cachedContents"]["count"] = "1"
    portal.pages[ny.totals_url(C.id)] = json.dumps(said).encode()
    run = load(conn, store, portal, fails=True)
    assert "the portal states" in run.errors[0]["message"]
    assert one(conn, "select count(*) from core.lobby_reports") == 0


@pytest.mark.parametrize(
    "page", [b"<html>Service unavailable</html>", b'{"error": tr', b"\x1f\x8bno"]
)
def test_a_stored_error_page_is_asked_again(conn: Any, store: DirStore, page: bytes) -> None:
    portal = Portal()
    url, last = portal.url(C, C.pay), portal.url(P, P.number)
    portal.says = {url: [(200, page)] * 2 * ny.LONE_TIMES}
    load(conn, store, portal, fails=True)
    portal.says = {}
    portal.fails = {last: 0}
    portal.asked.clear()
    run = load(conn, store, portal)
    assert url in portal.asked and run.counts["answers_unreadable"] == 1
    assert run.counts["reports_added"] > 0


@pytest.mark.parametrize("status", [401, 403, 429])
@pytest.mark.parametrize("at", ["stamp", "totals", "page"])
def test_a_refusal_ends_the_run(conn: Any, store: DirStore, status: int, at: str) -> None:
    portal = Portal()
    url = {
        "stamp": ny.stamp_url(C.id),
        "totals": ny.totals_url(C.id),
        "page": portal.url(C, C.pay),
    }[at]
    portal.says = {url: [(status, b"no")] * 99}
    run = load(conn, store, portal, fails=True)
    assert len(run.errors) == 10 and "refuses" in run.errors[0]["message"]
    assert portal.asked[-1] == url and portal.asked.count(url) == 1


def test_a_429_without_a_wait_is_asked_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def refuse(request: Any, timeout: float, **_: Any) -> Any:
        asked.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 429, "no", headers, io.BytesIO(b""))

    headers = Message()
    monkeypatch.setattr(http, "_open", refuse)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    client = http.PoliteClient("test", min_interval=0)
    with ny.one_refusal(client):
        assert client._raw_get("https://x.example/a").status == 429
    assert len(asked) == 1
    # Every other caller waits and asks again, as before.
    client._raw_get("https://x.example/a")
    assert len(asked) == 1 + 1 + len(http.RETRY_429)


def test_an_unanswered_query_is_asked_again(conn: Any, store: DirStore) -> None:
    portal = Portal()
    portal.fails = {portal.url(C, C.pay): 1, ny.stamp_url(C.id): 1}
    run = load(conn, store, portal)
    assert run.counts["queries_repeated"] == 1
    assert total(conn) > 0
    assert portal.timeout == 180.0  # as the caller set it


def test_a_stopped_reading_is_carried_on(conn: Any, store: DirStore) -> None:
    portal = Portal()
    last = portal.url(P, P.number)
    portal.fails = {last: 99}
    load(conn, store, portal, fails=True)
    assert one(conn, "select count(*) from core.lobby_reports") == 0
    had = [u for u in portal.data() if u != last and u in portal.pages]  # answered
    portal.fails.clear()
    portal.asked.clear()
    run = load(conn, store, portal)
    assert not set(had) & set(portal.asked) and last in portal.asked
    assert run.counts["answers_kept"] == len(set(had))
    assert run.counts["reports_added"] > 0


def test_a_stored_page_that_does_not_add_up_is_read_afresh(conn: Any, store: DirStore) -> None:
    portal = Portal()
    whole = portal.pages[portal.url(C, C.pay)]
    portal.edit(C, C.pay, lambda rows: rows[1:])
    run = load(conn, store, portal, fails=True)
    assert "changed while it was read" in run.errors[0]["message"]
    # The dataset's own date never moves, so the wrong page stays the newest stored one.
    portal.pages[portal.url(C, C.pay)] = whole
    portal.asked.clear()
    run = load(conn, store, portal)
    assert portal.url(C, C.pay) in portal.asked and run.counts["reports_added"] > 0


def test_a_range_that_was_halved_is_not_asked_whole_again(monkeypatch: pytest.MonkeyPatch) -> None:
    stored: dict[str, Any] = {}
    asked = []

    def where(asked_url: str) -> tuple[int, int]:
        words = parse_qs(urlsplit(asked_url).query)["$where"][0].split()
        return int(words[2]), int(words[4])

    class Answers(ny.Portal):
        def kept(self, asked_url: str) -> Any:
            return stored.get(asked_url)

        def rows(self, asked_url: str, times: int) -> Any:
            if asked_url in stored:
                return stored[asked_url]
            low, high = where(asked_url)
            asked.append((low, high))
            if high - low > 2:  # too wide for this portal
                return None
            return stored.setdefault(asked_url, [({ny.ID: n}, 1) for n in range(low, high + 1)])

    portal = Answers(None, {}, 10)  # type: ignore[arg-type]
    first = portal.ask(C, [ny.ID], 1, 10, "", list(range(1, 11)))
    assert [r[ny.ID] for r, _ in first] == list(range(1, 11)) and (1, 10) in asked
    asked.clear()
    assert portal.ask(C, [ny.ID], 1, 10, "", list(range(1, 11))) == first
    assert asked == []


def test_a_reading_that_failed_is_not_begun_by_the_next_year(conn: Any, store: DirStore) -> None:
    portal = Portal()

    def stop(url: str) -> None:
        if url == portal.url(C, C.pay):
            raise RuntimeError("not one of FAILURES")

    portal.then = stop
    run = load(conn, store, portal, fails=True)
    assert len(portal.data()) == len(set(portal.data())) and len(run.errors) == 10


def test_a_portal_that_stays_silent_changes_nothing(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    before = versions(conn)
    portal.restamp()
    portal.fails = {u: 99 for u in portal.pages if "/resource/" in u}
    load(conn, store, portal, fails=True)
    assert len(portal.asked) < 100
    assert versions(conn) == before


def test_a_full_answer_is_asked_in_halves(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = []
    rows = [{ny.ID: str(n), ny.ROWS: "1"} for n in range(1, 11)]

    class Answers(ny.Portal):
        def rows(self, asked_url: str, times: int) -> Any:
            words = parse_qs(urlsplit(asked_url).query)["$where"][0].split()
            low, high = int(words[2]), int(words[4])
            asked.append((low, high))
            return [(r, 1) for r in rows if low <= int(r[ny.ID]) <= high][: ny.PAGE]

    monkeypatch.setattr(ny, "PAGE", 4)
    portal = Answers(None, {}, 10)  # type: ignore[arg-type]
    got = portal.ask(C, [ny.ID], 1, 10, "", list(range(1, 11)))
    assert [int(r[ny.ID]) for r, _ in got] == list(range(1, 11))
    assert (1, 10) in asked and max(b - a for a, b in asked[-2:]) < 4


def test_a_very_large_report_is_asked_for_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    heads = Portal().heads(C, rec.UBER)
    size = sum(int(h[ny.ROWS]) for h in heads)
    asked = []

    class Answers(ny.Portal):
        def rows(self, asked_url: str, times: int) -> Any:
            group = parse_qs(urlsplit(asked_url).query)["$group"][0].split(",")
            asked.append(group)
            counted: dict[tuple[Any, ...], int] = {}
            for h in heads:
                key = tuple(h[c] for c in group)
                counted[key] = counted.get(key, 0) + int(h[ny.ROWS])
            pairs = counted.items()
            return [(dict(zip(group, k, strict=True)) | {ny.ROWS: str(n)}, 1) for k, n in pairs]

    fetch = SimpleNamespace(run=SimpleNamespace(counts=Counter()))
    portal = Answers(fetch, {}, 10)  # type: ignore[arg-type]
    whole = portal.headings(C, [rec.UBER], {rec.UBER: size})
    monkeypatch.setattr(ny, "CHUNK_ROWS", 10)
    parts = portal.headings(C, [rec.UBER], {rec.UBER: size})
    assert max(len(group) for group in asked[1:]) <= 4
    assert sum(int(row[ny.ROWS]) for row, _ in parts) == size
    a, b = (ny.filings(C, got, lambda _: None)[rec.UBER] for got in (whole, parts))
    assert a.canonical() == b.canonical()
    with pytest.raises(ny.SourceError, match="changed while it was read"):
        portal.headings(C, [rec.UBER], {rec.UBER: size + 1})


def test_bills_link_by_number_and_session(conn: Any, store: DirStore) -> None:
    portal = Portal()
    said = [
        ny.text(r[C.number]) for r in json.loads(portal.pages[portal.url(C, C.number)])
        if int(r[ny.ID]) == rec.AMENDED[1]
    ]  # fmt: skip
    kind, number = sorted(b for w in said for b in ny.bills(w))[0]
    right = add_bill(conn, NY, "2023-2024", kind, number)
    add_bill(conn, NY, "2025-2026", kind, number)  # the same number, another legislature
    conn.commit()
    run = load(conn, store, portal)
    linked = query(conn, "select distinct bill_id::text from core.lobby_bill_links")
    assert linked == [[right]]
    assert run.counts["bill_refs_matched"] >= 1
    assert run.counts["bill_refs"] > run.counts["bill_refs_matched"]
    assert run.counts["bill_entries"] >= run.counts["bill_entries_unread"]
    # The filer's words are kept, and no position is.
    ((words, positions),) = query(
        conn,
        "select bills_as_written, positions from core.lobby_reports"
        " where client_name_raw ilike 'NEW YORK STATE ENERGY COALITION%%'",
    )
    assert sorted(set(said)) == words
    assert all(set(p) == {"session", "type", "number"} for p in positions)


def test_no_payee_or_employee_is_stored(conn: Any, store: DirStore) -> None:
    portal = Portal()
    load(conn, store, portal)
    # Whom an expense was paid to is asked of the corporations alone, and no stored row has a place
    # for it. What it was for is in no stored row either.
    clients = [u for u in portal.asked if C.id in u]
    assert clients and not [u for u in clients if "paid_to" in u or "purpose" in u]
    row = ny.reports([read_one([expense(1562870509071, "5")])], lambda name, n: None)[0].row("ny")
    assert not [k for k in row if "paid_to" in k or "address" in k or "phone" in k]
    staff = {h[P.staff] for h in portal.heads(P, rec.CORPORATIONS[0])}
    rows = json.dumps(query(conn, "select to_jsonb(r)::text from core.lobby_reports r"))
    assert staff and not [name for name in staff if name in rows]


def test_the_rollup_totals_new_york_alone(conn: Any, store: DirStore) -> None:
    ensure_state(conn, "co")
    co = "ocd-jurisdiction/country:us/state:co/government"
    conn.commit()
    query(
        conn,
        "insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start,"
        " period_end, spend, reports, orgs, filers, bills)"
        " values (%s, '2024-01-01', '2024-12-31', 5, 1, 1, 1, 0)"
        " returning reports",
        co,
    )
    load(conn, store, Portal())
    rollups.refresh_quietly(source=(NY, "ny-coelig-lobby"), conn=conn)
    got = query(
        conn,
        "select jurisdiction_id, extract(year from period_start)::int, spend"
        " from core.lobby_jurisdiction_periods order by 1, 2",
    )
    expected = query(
        conn,
        "select extract(year from period_start)::int, sum(coalesce(expenses, 0)"
        " + case when passed_through then 0 else coalesce(compensation, 0) end)"
        " from core.lobby_reports where removed_at is null group by 1 order by 1",
    )
    assert [r[1:] for r in got if r[0] == NY] == expected
    assert [r for r in got if r[0] == co] == [[co, 2024, Decimal(5)]]
    assert query(conn, "select distinct positions::text from core.lobby_org_bills") in (
        [],
        [["[]"]],
    )


def test_a_report_of_several_lobbyists_is_one_report(conn: Any, store: DirStore) -> None:
    load(conn, store, outside_lobbyists_only())
    rollups.refresh_quietly(source=(NY, "ny-coelig-lobby"), conn=conn)
    ((reports, filers, listed, missing),) = query(
        conn,
        "select reports, filers, filer_list, reports_no_amount from core.lobby_org_periods"
        " where name ilike 'UBER TECHNOLOGIES%%'",
    )
    assert (reports, filers, missing) == (1, 6, 0)
    # The client's row of expenses is not a lobbyist, in the list or on a page of its own.
    assert len(listed) == 6 and not [f for f in listed if f["name"].startswith("UBER")]
    names = [r[0] for r in query(conn, "select name from core.lobby_filer_summaries")]
    assert names and not [n for n in names if n.startswith("UBER")]
    # Its bills are still filed by it, with no lobbyist to link, for the months the report states.
    ((filings,),) = query(
        conn,
        "select filings from core.lobby_org_summaries s join core.orgs o on o.id = s.org_id"
        " where o.name ilike 'UBER TECHNOLOGIES%%'",
    )
    assert [f["filer"][:4] for f in filings if f["key"] is None] == ["UBER"]
    assert {(f["start"], f["end"]) for f in filings} == {("2024-07-01", "2024-12-31")}


def test_a_missing_amount_shows_and_a_zero_does_not(conn: Any, store: DirStore) -> None:
    for pay, missing in ((None, 1), ("0", 0)):
        portal = Portal()

        def change(rows: list[Any], pay: str | None = pay) -> None:
            for r in rows:
                if int(r[ny.ID]) == rec.AMENDED[1]:
                    r[C.pay] = pay

        portal.edit(C, C.pay, change)
        portal.restamp(when=f"2099-01-2{missing}T00:00:00+0000")
        load(conn, store, portal)
        rollups.register(conn, NY, "ny-coelig-lobby")
        conn.commit()
        rollups.refresh(conn, force=True)
        got = query(
            conn,
            "select reports_no_amount, spend from core.lobby_org_periods"
            " where name ilike 'NEW YORK STATE ENERGY COALITION%%'",
        )
        assert got == [[missing, None if missing else 0]]


def test_a_comparison_stops_where_every_period_has_ended(conn: Any, store: DirStore) -> None:
    """The corporation's report ends in August and the clients' in December: a year whose newest
    reports are the corporation's compares the months both have reached."""
    load(conn, store, Portal())
    rollups.refresh_quietly(source=(NY, "ny-coelig-lobby"), conn=conn)
    ends = query(
        conn,
        "select extract(year from period_start)::int, period_end - period_start > 100,"
        " max(period_end) from core.lobby_reports where removed_at is null group by 1, 2",
    )
    got = query(
        conn,
        "select extract(year from period_start)::int, changes->>'through'"
        " from core.lobby_jurisdiction_periods where changes->>'through' is not null",
    )
    assert got and len({long for _, long, _ in ends}) == 2
    for year, through in got:
        assert through == str(min(end for y, _, end in ends if y == year))


def test_no_other_place_moves(conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The rule for a report over several rows is New York's alone: Colorado's rows, with keys that
    look like New York's, give the same rows and digests with the rule and without it."""
    ensure_state(conn, "co")
    co = "ocd-jurisdiction/country:us/state:co/government"
    org = one(
        conn, "insert into core.orgs (name, normalized_name) values ('Acme', 'acme') returning id"
    )
    for kind in ("x:y:2024:aa:aa", "x:y:2024:aa:bb"):
        query(
            conn,
            "insert into core.lobby_reports (jurisdiction_id, org_id, source_key, filer_key,"
            " lobbyist_name, client_name_raw, period_start, period_end, source_url, content_hash,"
            " expenses) values (%s, %s, %s, 'co-' || right(%s, 2), 'Firm', 'Acme', '2024-05-01',"
            " '2024-05-31', 'https://x.example', '\\x00', 5) returning 1",
            co, org, kind, kind,
        )  # fmt: skip
    conn.commit()
    tables = ("lobby_org_periods", "lobby_filer_periods", "lobby_jurisdiction_periods")

    def rows() -> list[Any]:
        rollups.refresh(conn, force=True)
        out = [query(conn, f"select to_jsonb(t) - 'updated_at' from core.{t} t") for t in tables]
        digests = "select kind, key, encode(digest, 'hex') from core.lobby_rollup_digests"
        return [*(sorted(o, key=str) for o in out), sorted(query(conn, digests))]

    rollups.register(conn, co, "co-sos-lobby")
    conn.commit()
    monkeypatch.setattr(rollups, "SPLIT_REPORTS", ())
    without = rows()
    query(conn, "delete from core.lobby_rollup_digests returning 1")
    conn.commit()
    monkeypatch.setattr(rollups, "SPLIT_REPORTS", ("ny",))
    assert rows() == without and without[0] and without[3]


def test_new_york_is_registered() -> None:
    assert live.STATES["ny"] is ny.NewYork
