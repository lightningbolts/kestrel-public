"""K-246: federal LD-1 and LD-2 filings from LDA.gov (decision 0324). Parses the recorded
fixtures in fixtures/us_lda (rule 14) and writes them to a scratch database: idempotency, change
detection, amendments, org matching, bill links, and backfill silence."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest import robots
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import lda
from kestrel_ingest.lobbying.lda_parse import (
    bill_mentions,
    congress_of_year,
    kind_of,
    parse_issue_codes,
    parse_page,
)
from kestrel_ingest.orgs import normalize_org_name
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIX = Path(__file__).parent / "fixtures" / "us_lda"


def fixture(name: str) -> bytes:
    return (FIX / name).read_bytes()


REPORTS = fixture("q3_2025_reports_page400.json")
REGISTRATIONS = fixture("q3_2025_page1_registrations.json")
JUMP = fixture("client_67281_2025.json")  # RR, 2A, Q3, Q4 for one client; H.R. 3633
RAGNAR_LAST = fixture("ragnar_2026_page5.json")
ISSUES = fixture("issue_codes.json")
EMPTY = json.dumps({"count": 0, "next": None, "previous": None, "results": []}).encode()


# Parsing -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("H.R. 1, the One Big Beautiful Bill Act; S. 1283 and HR 2189",
         [("HR", 1), ("S", 1283), ("HR", 2189)]),
        ("H.Res. 5; S.J.Res. 12; H. Con. Res. 14; S 1600", [("HRES", 5), ("SJRES", 12),
                                                            ("HCONRES", 14), ("S", 1600)]),
        ("H.R.1234/S.567 and H.R.1234 again", [("HR", 1234), ("S", 567)]),
        ("U.S. 1 tariffs, FY 2026, HHS 123, IRS 990, S.Amdt. 22, Sec. 3", []),
        ("H.R. 1,234 is not H.R. 1", [("HR", 1)]),
    ],
)  # fmt: skip
def test_bill_mentions(text: str, want: list[tuple[str, int]]) -> None:
    assert [(m.bill_type, m.base_number) for m in bill_mentions(text)] == want


@pytest.mark.parametrize(
    ("code", "want"),
    [("RR", ("registration", False, False)), ("RA", ("registration", True, False)),
     ("Q3", ("report", False, False)), ("3A", ("report", True, False)),
     ("Q1Y", ("report", False, True)), ("1T", ("termination", False, False)),
     ("2@Y", ("termination", True, True)), ("MM", ("report", False, False))],
)  # fmt: skip
def test_kind_of(code: str, want: tuple[str, bool, bool]) -> None:
    assert kind_of(code) == want


def test_congress_of_filing_year() -> None:
    assert [congress_of_year(y) for y in (2023, 2024, 2025, 2026, 2027)] == [
        118,
        118,
        119,
        119,
        120,
    ]
    assert lda.backfill_years(date(2026, 11, 28)) == [2023, 2024, 2025, 2026]
    assert lda.backfill_years(date(2027, 1, 5)) == [2025, 2026, 2027]


def test_reports_page_parses() -> None:
    page = parse_page(REPORTS)
    assert page.count == 21120 and len(page.filings) == 25 and not page.errors
    assert page.next_url and "page=401" in page.next_url
    f = next(f for f in page.filings if f.client.name.startswith("NEW YORK AND PRESBYTERIAN"))
    assert (f.kind, f.amendment, f.year, f.period) == ("report", False, 2025, "third_quarter")
    assert (f.period_start, f.period_end, f.congress) == (date(2025, 7, 1), date(2025, 9, 30), 119)
    assert str(f.expenses) == "90000.00" and f.income is None
    named = {(m.bill_type, m.base_number) for a in f.activities for m in a.mentions}
    assert {("HR", 1), ("HR", 3178), ("S", 1600)} <= named
    assert all(a.issue_code for a in f.activities)
    assert all(lb.last_name for a in f.activities for lb in a.lobbyists)


def test_registrations_page_parses() -> None:
    page = parse_page(REGISTRATIONS)
    assert len(page.filings) == 25 and not page.errors
    assert {f.kind for f in page.filings} == {"registration"}
    assert page.filings[0].posted_at.date() == date(2025, 4, 16)
    assert all(f.income is None and f.expenses is None for f in page.filings)


def test_page_drops_repeated_filings() -> None:
    data = json.loads(REPORTS)
    data["results"] = data["results"][:3] * 2  # filtered API pages repeat filings
    assert len(parse_page(json.dumps(data).encode()).filings) == 3


def test_issue_codes_and_robots() -> None:
    codes = dict(parse_issue_codes(ISSUES))
    assert codes["ENV"] == "Environment/Superfund" and len(codes) > 70
    rules = robots.parse(fixture("robots.txt").decode())
    assert rules.crawl_delay("Kestrel/1 (+https://x/bot; a@b.c)") == 4.0
    assert rules.can_fetch("Kestrel/1", lda.year_url(2025, 3))
    assert lda.MIN_INTERVAL > 4.0  # under the anonymous 15 a minute


@pytest.mark.parametrize(
    ("raw", "want"),
    [("The Boeing Company", "boeing"), ("PFIZER, INC.", "pfizer"),
     ("AT&T Services, Inc.", "at and t services"), ("Acme Holdings Co., L.L.C.", "acme holdings"),
     ("DB3, LLC (FKA THE DASCHLE GROUP)", "db3"),
     ("PATRIOT CLAIMS LLC, DBA VETCLAIMS", "patriot claims"),
     ("ASCENT ON BEHALF OF SBIR ADVISORS", "ascent on behalf of sbir advisors"),
     ("Société Générale S.A.", "societe generale"),
     ("U.S. Chamber of Commerce", "us chamber of commerce")],
)  # fmt: skip
def test_normalize_org_name(raw: str, want: str) -> None:
    assert normalize_org_name(raw) == want


# Database ------------------------------------------------------------------------------------


class FakeClient:
    """Answers each URL from a recorded page; anything else is an empty page."""

    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages
        self.asked: list[str] = []

    def get(self, url: str) -> Response:
        self.asked.append(url)
        if url == lda.ISSUES_URL:
            return Response(url, 200, "application/json", ISSUES)
        return Response(url, 200, "application/json", self.pages.get(url, EMPTY))


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        session = ensure_congress(c, 119)
        run_id = one(c, "insert into ingest.runs (adapter, jurisdiction_id, kind, status,"
                        " code_version) values ('seed', %s, 'backfill', 'succeeded', 't')"
                        " returning id", US)  # fmt: skip
        c.cursor().execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at, last_run_id)"
            " values (%s, %s, 'HR', 3633, 'H.R. 3633', 'CLARITY Act', 'introduced', 'x',"
            " now(), %s)",
            (US, session, run_id),
        )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)


def backfill(conn: Any, tmp_path: Path, page: bytes, year: int = 2025) -> list[Any]:
    client = FakeClient({lda.year_url(year, 1): page})
    return lda.run_all(conn, client, DirStore(tmp_path / "raw"), hours=1, years=[year], now=NOW)


def trimmed(page: bytes, n: int) -> bytes:
    data = json.loads(page)
    data["results"] = data["results"][:n]
    return json.dumps(data).encode()


def test_backfill_writes_filings_reports_and_links(conn: Any, tmp_path: Path) -> None:
    live, back = backfill(conn, tmp_path, JUMP)
    assert (live.kind, back.kind) == ("live", "backfill")
    assert not live.errors and not back.errors
    assert back.counts["added"] == 4
    # Every page was stored before it was read (rule 3).
    assert one(conn, "select count(*) from ingest.raw_objects where source = 'lda-gov'") == 3
    assert one(conn, "select count(*) from core.lda_filings") == 4
    assert one(conn, "select count(*) from core.lda_issue_codes") > 70
    # One report per LD-2 period: the 2A (Q2), Q3, and Q4. The registration makes none.
    reports = rows(conn, "select period_start::text, expenses::text, subjects, lobbyist_name"
                         " from core.lobby_reports where jurisdiction_id = %s"
                         " order by period_start", US)  # fmt: skip
    assert [(r[0], r[1], r[2]) for r in reports] == [
        ("2025-04-01", "120000.00", ["FIN"]),
        ("2025-07-01", "220000.00", ["FIN"]),
        ("2025-10-01", "230000.00", ["FIN", "TAX"]),
    ]
    # H.R. 3633 of the 119th Congress is stored, so each report links it for the client's org.
    links = rows(conn, "select l.period_start::text, b.identifier, l.evidence"
                       " from core.lobby_bill_links l join core.bills b on b.id = l.bill_id"
                       " order by 1")  # fmt: skip
    assert [(p, i) for p, i, _ in links] == [
        ("2025-04-01", "H.R. 3633"),
        ("2025-07-01", "H.R. 3633"),
        ("2025-10-01", "H.R. 3633"),
    ]
    ev = links[0][2] if isinstance(links[0][2], dict) else json.loads(links[0][2])
    assert ev["source"] == "lda" and ev["filings"][0]["url"].startswith("https://lda.gov/")
    assert one(conn, "select count(*) from core.lda_bill_mentions where bill_id is null") == 0
    # The client and registrant are orgs; the backfill writes no events and so no deliveries.
    assert one(conn, "select count(*) from core.lda_clients where org_id is null") == 0
    assert one(conn, "select count(*) from core.bill_events") == 0
    cursor = one(conn, "select cursor from ingest.cursors where adapter = %s", lda.ADAPTER)
    cursor = cursor if isinstance(cursor, dict) else json.loads(cursor)
    assert cursor["years"] == {"2025": {"done": True, "page": 1}}


def test_same_payload_twice_writes_nothing(conn: Any, tmp_path: Path) -> None:
    backfill(conn, tmp_path, JUMP)
    before = rows(conn, "select filing_uuid, changed_at from core.lda_filings order by 1")
    reports = rows(conn, "select id, last_run_id from core.lobby_reports order by 1")
    links = rows(conn, "select * from core.lobby_bill_links order by 1, 2, 3")
    # Read the same page again, as the live mode would.
    run = lda.Run(conn, lda.ADAPTER, "live", US)
    loader = lda.Loader(
        conn, run, FakeClient({lda.year_url(2025, 1): JUMP}), DirStore(tmp_path / "raw")
    )
    loader.page(lda.year_url(2025, 1))
    assert run.counts["unchanged"] == 4 and run.counts["added"] == 0
    assert run.counts["links_written"] == 0 and run.counts["links_removed"] == 0
    assert rows(conn, "select filing_uuid, changed_at from core.lda_filings order by 1") == before
    assert rows(conn, "select id, last_run_id from core.lobby_reports order by 1") == reports
    assert rows(conn, "select * from core.lobby_bill_links order by 1, 2, 3") == links


def test_new_filing_writes_exactly_its_rows(conn: Any, tmp_path: Path) -> None:
    backfill(conn, tmp_path, trimmed(JUMP, 3))  # RR, 2A, Q3
    assert one(conn, "select count(*) from core.lobby_reports") == 2
    assert one(conn, "select count(*) from core.lobby_bill_links") == 2
    run = lda.Run(conn, lda.ADAPTER, "live", US)
    loader = lda.Loader(conn, run, FakeClient({"u": JUMP}), DirStore(tmp_path / "raw"))
    loader.page("u")
    assert (run.counts["added"], run.counts["unchanged"]) == (1, 3)  # the Q4
    assert run.counts["links_written"] == 1 and run.counts["links_removed"] == 0
    assert one(conn, "select count(*) from core.lobby_reports") == 3
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_amendment_replaces_the_report(conn: Any, tmp_path: Path) -> None:
    backfill(conn, tmp_path, JUMP)
    data = json.loads(JUMP)
    q3 = next(r for r in data["results"] if r["filing_type"] == "Q3")
    amended = copy.deepcopy(q3)
    amended.update(filing_uuid=str(uuid.uuid4()), filing_type="3A",
                   dt_posted="2025-11-02T10:00:00-05:00", expenses="250000.00")  # fmt: skip
    amended["lobbying_activities"][0]["description"] = "Market structure; no bill named."
    data["results"] = [amended]
    run = lda.Run(conn, lda.ADAPTER, "live", US)
    loader = lda.Loader(
        conn, run, FakeClient({"u": json.dumps(data).encode()}), DirStore(tmp_path / "raw")
    )
    loader.page("u")
    assert run.counts["added"] == 1
    got = rows(
        conn, "select expenses::text from core.lobby_reports where period_start = '2025-07-01'"
    )
    assert got == [("250000.00",)]
    assert one(conn, "select count(distinct report_id) from core.lda_filings"
                     " where period_start = '2025-07-01'") == 1  # fmt: skip
    # The amendment names no bill, so the Q3 link goes; the other quarters keep theirs.
    assert run.counts["links_removed"] == 1
    assert [r[0] for r in rows(conn, "select period_start::text from core.lobby_bill_links"
                                     " order by 1")] == ["2025-04-01", "2025-10-01"]  # fmt: skip


def test_orgs_match_existing_names_and_queue_close_ones(conn: Any, tmp_path: Path) -> None:
    cur = conn.cursor()
    cur.execute("insert into core.orgs (name, normalized_name) values"
                " ('Jump Crypto Holdings', 'jump crypto holdings'),"
                " ('Ragnar Groups', 'ragnar groups')")  # fmt: skip
    conn.commit()
    existing = one(
        conn, "select id::text from core.orgs where normalized_name = 'jump crypto holdings'"
    )
    _, back = backfill(conn, tmp_path, JUMP)
    assert one(conn, "select org_id::text from core.lda_clients where id = 67281") == existing
    assert back.counts["orgs_existing"] == 1  # the client; the registrant is new
    _, back2 = backfill(conn, tmp_path, RAGNAR_LAST, year=2026)
    queued = rows(
        conn,
        "select q.normalized_name, o.normalized_name from core.org_match_queue q"
        " join core.orgs o on o.id = q.candidate_org_id where q.source = 'lda'",
    )
    assert ("ragnar group", "ragnar groups") in queued
    assert one(conn, "select count(*) from core.orgs where normalized_name = 'ragnar group'") == 1


def test_mentions_link_when_the_bill_arrives(conn: Any, tmp_path: Path) -> None:
    backfill(conn, tmp_path, REPORTS)
    unlinked = one(conn, "select count(*) from core.lda_bill_mentions where bill_id is null")
    assert unlinked > 0
    session = one(conn, "select id from core.sessions where identifier = '119'")
    run_id = one(conn, "select max(id) from ingest.runs")
    cur = conn.cursor()
    cur.execute("insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
                " identifier, title, stage, content_hash, changed_at, last_run_id)"
                " values (%s, %s, 'S', 1600, 'S. 1600', 'A bill', 'introduced', 'y', now(), %s)",
                (US, session, run_id))  # fmt: skip
    conn.commit()
    run = lda.Run(conn, lda.ADAPTER, "live", US)
    lda.Loader(conn, run, FakeClient({}), DirStore(tmp_path / "raw")).page("empty")
    assert run.counts["mentions_linked"] >= 1 and run.counts["links_written"] >= 1
    assert one(conn, "select count(*) from core.lobby_bill_links l join core.bills b"
                     " on b.id = l.bill_id where b.identifier = 'S. 1600'") >= 1  # fmt: skip


def test_backfill_resumes_and_live_reads_since_the_cursor(conn: Any, tmp_path: Path) -> None:
    pages = {lda.year_url(2026, 1): fixture("ragnar_2026_page4.json"),
             lda.year_url(2026, 2): RAGNAR_LAST}  # fmt: skip
    # Page 4 of the recorded list says there is a next page; page 5 says there is none.
    client = FakeClient(pages)
    raw = DirStore(tmp_path / "raw")
    first = lda.run_all(conn, client, raw, hours=0, years=[2026], now=NOW)
    assert [r.kind for r in first] == ["live", "backfill"]  # the deadline stops it at once
    assert first[1].counts["fetched"] == 0
    second = lda.run_all(conn, client, raw, hours=1, years=[2026], now=NOW)
    assert second[1].counts["added"] == 28 and not second[1].errors
    third = lda.run_all(conn, client, raw, hours=1, years=[2026], now=NOW)
    assert len(third) == 1  # the backfill is done; only the live read runs
    live_urls = [u for u in client.asked if "filing_dt_posted_after" in u]
    assert live_urls and all("2026-11-28T11%3A00%3A00%2B00%3A00" in u for u in live_urls)


class Spy:
    """A connection that keeps every statement its cursors run."""

    def __init__(self, inner: Any) -> None:
        self.inner, self.statements = inner, []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def cursor(self) -> Any:
        spy, real = self, self.inner.cursor()

        class Cursor:
            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

            def execute(self, sql: str, *args: Any) -> Any:
                spy.statements.append(sql)
                return real.execute(sql, *args)

        return Cursor()


# What only an alert needs (K-944): the event call, and the lookups made to fill it.
EVENT_WORK = ("record_follow_event", "select distinct al.lobbyist_id", "and period_start <> %s")


def test_a_backfill_does_no_event_work(conn: Any, tmp_path: Path) -> None:
    client = FakeClient({lda.year_url(2025, 1): JUMP})
    spy = Spy(conn)
    run = lda.run_backfill(spy, client, DirStore(tmp_path / "raw"), [2025], float("inf"))
    assert run is not None and run.counts["added"] == 4 and not run.errors
    assert not [s for s in spy.statements if any(w in s for w in EVENT_WORK)]
