"""K-939: lobbying rollups (decision 0840). Builds federal and Washington lobbying rows by hand in
a scratch database, with an amendment, own funds, a merged org, a firm that subcontracts, and a
Washington subcontractor who reports twice, then checks that every rollup counts each dollar once
and never adds federal and Washington money together."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import US, ensure_congress, ensure_state
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import rollups
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

Q1, Q2 = date(2025, 1, 1), date(2025, 4, 1)
Y25 = date(2025, 1, 1)


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_congress(c, 119)
        ensure_state(c, "wa")
        c.commit()
        # K-957: the rollup reads the sources each loader registers.
        rollups.register(c, US, "us-lda")
        rollups.register(c, WA, "wa-pdc")
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone() if cur.description else None
    conn.commit()
    return None if row is None else row[0]


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


def org(conn: Any, name: str, merged_into: str | None = None) -> str:
    return str(
        one(
            conn,
            "insert into core.orgs (name, normalized_name, merged_into)"
            " values (%s, %s, %s) returning id",
            name,
            name.lower(),
            merged_into,
        )
    )


def bill(conn: Any, jurisdiction: str, session: str, bill_type: str, n: int) -> str:
    run = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status,"
        " code_version) values ('seed', %s, 'backfill', 'succeeded', 't')"
        " returning id",
        jurisdiction,
    )
    return str(
        one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at,"
            " last_run_id) values (%s, %s, %s, %s, %s, 'A bill', 'introduced',"
            " 'x', now(), %s) returning id",
            jurisdiction,
            session,
            bill_type,
            n,
            f"{bill_type} {n}",
            run,
        )
    )


# Federal ---------------------------------------------------------------------------------------


def registrant(conn: Any, rid: int, name: str, org_id: str) -> None:
    one(
        conn,
        "insert into core.lda_registrants (id, name, org_id, content_hash)"
        " values (%s, %s, %s, 'x')",
        rid,
        name,
        org_id,
    )


def client(
    conn: Any, cid: int, rid: int, name: str, org_id: str, self_select: bool = False
) -> None:
    one(
        conn,
        "insert into core.lda_clients (id, registrant_id, name, org_id, self_select,"
        " content_hash) values (%s, %s, %s, %s, %s, 'x')",
        cid,
        rid,
        name,
        org_id,
        self_select,
    )


def filing(conn: Any, rid: int, cid: int, start: date, *, income: str | None = None,
           expenses: str | None = None, posted: str = "2025-04-15", ftype: str = "Q1",
           issue: str = "TAX", agencies: list[str] | None = None, kind: str = "report",
           no_activity: bool = False) -> str:  # fmt: skip
    fid = str(uuid.uuid4())
    period = {1: "first_quarter", 4: "second_quarter"}[start.month]
    end = date(start.year, start.month + 2, 31 if start.month == 1 else 30)
    one(
        conn,
        "insert into core.lda_filings (filing_uuid, filing_type, kind, amendment,"
        " no_activity, filing_year, filing_period, period_start, period_end, registrant_id,"
        " client_id, income, expenses, posted_at, document_url, content_hash)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'x')",
        fid,
        ftype,
        kind,
        ftype.endswith("A"),
        no_activity,
        start.year,
        period,
        start,
        end,
        rid,
        cid,
        None if income is None else Decimal(income),
        None if expenses is None else Decimal(expenses),
        datetime.fromisoformat(posted).replace(tzinfo=UTC),
        f"https://lda.gov/filings/{fid}/",
    )
    one(
        conn,
        "insert into core.lda_activities (filing_uuid, ordinal, issue_code, description,"
        " government_entities) values (%s, 1, %s, 'Taxes', %s)",
        fid,
        issue,
        agencies or ["HOUSE OF REPRESENTATIVES"],
    )
    return fid


# Washington ------------------------------------------------------------------------------------


def employment(conn: Any, reg: int, filer: str, employer: str, org_id: str,
               contractor: str | None = None) -> None:  # fmt: skip
    one(
        conn,
        "insert into core.lobby_employments (source_key, jurisdiction_id, registration_id,"
        " lobbyist_pdc_id, lobbyist_name, employer_pdc_id, employer_name_raw, org_id,"
        " contractor_pdc_id, year, content_hash, changed_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, 2025, 'x', now())",
        f"{reg}-2025",
        WA,
        reg,
        filer,
        f"Lobbyist {filer}",
        employer,
        f"Employer {employer}",
        org_id,
        contractor,
    )


def l2(conn: Any, filer: str, month: int, source: str, *, org_id: str | None,
       compensation: str | None = None, expenses: str | None = None, report: int,
       reg: int | None = None, own: bool = False, removed: bool = False,
       sub_payments: str | None = None, subjects: list[str] | None = None) -> str:  # fmt: skip
    start = date(2025, month, 1)
    key = f"pdc-l2:{filer}:{start.isoformat()}:{source}"
    one(
        conn,
        "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
        " lobbyist_name, period_start, period_end, compensation, expenses, subjects,"
        " source_key, filer_pdc_id, registration_id, own_funds, report_id,"
        " sub_lobbyist_payments, source_url, content_hash, removed_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'x', %s)",
        WA,
        org_id,
        f"Client of {filer}",
        f"Lobbyist {filer}",
        start,
        date(2025, month, 28),
        None if compensation is None else Decimal(compensation),
        None if expenses is None else Decimal(expenses),
        subjects or ["Health"],
        key,
        filer,
        reg,
        own,
        report,
        None if sub_payments is None else Decimal(sub_payments),
        f"https://my.pdc.wa.gov/l2/{report}",
        datetime.now(UTC) if removed else None,
    )
    return key


@pytest.fixture
def seeded(conn: Any) -> dict[str, str]:
    us_session = str(
        one(
            conn,
            "select id from core.sessions where jurisdiction_id = %s and identifier = '119'",
            US,
        )
    )
    wa_session = str(
        one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name,"
            " kind, bill_numbering) values (%s, '2025-2026', '2025-2026',"
            " 'biennium', true) returning id",
            WA,
        )
    )
    ids: dict[str, str] = {
        "hr": bill(conn, US, us_session, "HR", 3633),
        "hb": bill(conn, WA, wa_session, "HB", 1000),
    }
    # Federal: Acme hires Firm One, whose Q1 report is amended from 100,000 to 120,000. Acme
    # Corp, merged into Acme, hires Firm Three. Beacon files for itself (500,000) and also hires
    # Firm One (50,000, already inside its expenses). Firm One subcontracts Firm Two, which
    # names Firm One as its client in both quarters.
    ids["acme"] = org(conn, "Acme")
    ids["acme_corp"] = org(conn, "Acme Corp", ids["acme"])
    ids["beacon"] = org(conn, "Beacon")
    ids["firm1"], ids["firm2"], ids["firm3"] = (
        org(conn, f"Firm {n}") for n in ("One", "Two", "Three")
    )
    registrant(conn, 1, "Firm One", ids["firm1"])
    registrant(conn, 2, "Firm Two", ids["firm2"])
    registrant(conn, 3, "Firm Three", ids["firm3"])
    registrant(conn, 4, "Beacon", ids["beacon"])
    client(conn, 11, 1, "Acme", ids["acme"])
    client(conn, 12, 1, "Beacon", ids["beacon"])
    client(conn, 21, 2, "Firm One", ids["firm1"])
    client(conn, 31, 3, "Acme Corp", ids["acme_corp"])
    client(conn, 41, 4, "Beacon", ids["beacon"], self_select=True)
    original = filing(conn, 1, 11, Q1, income="100000", posted="2025-04-10")
    amended = filing(
        conn,
        1,
        11,
        Q1,
        income="120000",
        posted="2025-05-01",
        ftype="1A",
        agencies=["SENATE", "Treasury, Dept of"],
    )
    filing(conn, 1, 11, Q2, income="80000", posted="2025-07-15", ftype="Q2")
    filing(conn, 3, 31, Q1, income="10000")
    filing(conn, 4, 41, Q1, expenses="500000", issue="HCR")
    filing(conn, 1, 12, Q1, income="50000", issue="HCR")
    filing(conn, 2, 21, Q1, income="30000")
    filing(conn, 2, 21, Q2, income="30000", posted="2025-07-15", ftype="Q2")
    one(
        conn,
        "insert into core.lda_lobbyists (id, name, last_name, content_hash)"
        " values (77, 'Pat Doe', 'Doe', 'x')",
    )
    one(
        conn,
        "insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id,"
        " covered_position) values (%s, 1, 77, 'Chief of Staff, Rep. Smith')",
        amended,
    )
    for fid in (original, amended):  # the superseded filing named the bill too
        one(
            conn,
            "insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type,"
            " base_number, mention, bill_id) values (%s, 1, 119, 'HR', 3633, 'H.R. 3633', %s)",
            fid,
            ids["hr"],
        )
    # Washington: Evergreen employs firm P1 directly and S1 through P1 (a subcontract). S1
    # reports in January and February; P1's compensation already includes what it paid S1.
    # Evergreen North, merged into Evergreen, employs Q1. P1 also spends its own funds. An
    # amendment dropped one source, so that row has removed_at.
    ids["ever"] = org(conn, "Evergreen")
    ids["ever_north"] = org(conn, "Evergreen North", ids["ever"])
    employment(conn, 1001, "P1", "E1", ids["ever"])
    employment(conn, 1002, "S1", "E1", ids["ever"], contractor="P1")
    employment(conn, 1003, "Q1", "E2", ids["ever_north"])
    jan = l2(
        conn,
        "P1",
        1,
        "1001",
        org_id=ids["ever"],
        compensation="10000",
        expenses="500",
        report=501,
        reg=1001,
        sub_payments="3000",
    )
    l2(
        conn,
        "P1",
        2,
        "1001",
        org_id=ids["ever"],
        compensation="10000",
        report=502,
        reg=1001,
        sub_payments="3000",
    )
    l2(
        conn,
        "S1",
        1,
        "1002",
        org_id=ids["ever"],
        compensation="3000",
        expenses="100",
        report=601,
        reg=1002,
    )
    l2(conn, "S1", 2, "1002", org_id=ids["ever"], compensation="3000", report=602, reg=1002)
    q1 = l2(
        conn,
        "Q1",
        3,
        "1003",
        org_id=ids["ever_north"],
        compensation="1000",
        report=701,
        reg=1003,
        subjects=["Health", "Energy"],
    )
    l2(conn, "P1", 1, "P1", org_id=None, expenses="250", report=501, own=True)
    l2(
        conn,
        "P1",
        1,
        "9999",
        org_id=ids["ever"],
        compensation="7777",
        report=501,
        reg=9999,
        removed=True,
    )
    one(
        conn,
        "insert into core.lobby_employer_years (source_key, jurisdiction_id,"
        " employer_pdc_id, employer_name_raw, org_id, year, compensation, total_expenses,"
        " amounts, content_hash, changed_at) values ('E1-2025', %s, 'E1', 'Evergreen', %s,"
        " 2025, 20000, 25000, '{}', 'x', now())",
        WA,
        ids["ever"],
    )
    for org_id, key, report in ((ids["ever"], jan, 501), (ids["ever_north"], q1, 701)):
        one(
            conn,
            "insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)"
            " values (%s, %s, %s, 'report', %s::jsonb)",
            org_id,
            ids["hb"],
            date(2025, 1 if report == 501 else 3, 1),
            json.dumps({"reports": [{"source_key": key, "report_id": report, "url": "u"}]}),
        )
    return ids


def money(v: Any) -> Decimal | None:
    return None if v is None else Decimal(v)


def test_each_dollar_once(conn: Any, seeded: dict[str, str]) -> None:
    counts = rollups.refresh(conn)
    assert counts is not None
    period = {(str(o), j, p): (money(s), b, money(i), money(e), money(t)) for o, j, p, s, b, i, e, t
              in rows(conn, "select org_id, jurisdiction_id, period_start, spend, basis, income,"
                            " expenses, employer_total from core.lobby_org_periods")}  # fmt: skip
    # The amendment replaces the original, and the merged org's 10,000 lands on Acme.
    assert period[(seeded["acme"], US, Q1)][0] == Decimal("130000")
    assert period[(seeded["acme"], US, Q2)][0] == Decimal("80000")
    # Beacon files for itself: its expenses, never its expenses plus the firm's income.
    assert period[(seeded["beacon"], US, Q1)][:4] == (
        Decimal("500000"),
        "lda-expenses",
        Decimal("50000"),
        Decimal("500000"),
    )
    # Firm One as Firm Two's client is a subcontract, counted in neither quarter.
    assert period[(seeded["firm1"], US, Q1)][0] is None
    assert period[(seeded["firm1"], US, Q2)][0] is None
    # Washington: P1's compensation (20,000), P1's and S1's expenses (600), and the merged org's
    # 1,000. S1's 6,000 is inside P1's compensation; the dropped source and own funds are out.
    ever = period[(seeded["ever"], WA, Y25)]
    assert ever[0] == Decimal("21600")
    assert ever[1] == "pdc-l2"
    # The employer's own L-3 total_exp already holds its compensation: 25,000, not 45,000.
    assert ever[4] == Decimal("25000")
    assert not any(o in (seeded["acme_corp"], seeded["ever_north"]) for o, _, _ in period)

    totals = {
        (j, p): money(s)
        for j, p, s in rows(
            conn, "select jurisdiction_id, period_start, spend from core.lobby_jurisdiction_periods"
        )
    }
    assert totals[(US, Q1)] == Decimal("630000")
    assert totals[(US, Q2)] == Decimal("80000")
    assert totals[(WA, Y25)] == Decimal("21850")  # plus P1's own funds, once
    assert set(totals) == {(US, Q1), (US, Q2), (WA, Y25)}


def test_lobbyists_bills_and_summaries(conn: Any, seeded: dict[str, str]) -> None:
    rollups.refresh(conn)
    filers = {k: (money(c), n, r) for k, c, n, r in rows(
        conn, "select filer_key, compensation, clients, reports from core.lobby_filer_periods"
              " where period_start in (%s, %s)", Q1, Y25)}  # fmt: skip
    # A lobbyist's own page shows what it reported, subcontracted or not.
    assert filers["pdc-S1"] == (Decimal("6000"), 1, 2)
    assert filers["pdc-P1"][0] == Decimal("20000")
    assert filers["pdc-P1"][1] == 2  # Evergreen, and its own funds
    assert filers["lda-registrant-1"] == (Decimal("170000"), 2, 2)
    assert filers["lda-lobbyist-77"][1:] == (1, 1)

    by_bill = {
        str(o): (j, n, f)
        for o, j, n, f in rows(
            conn, "select org_id, jurisdiction_id, filing_count, filings from core.lobby_org_bills"
        )
    }
    # Only the amended filing stands for the report; the merged org's link lands on Evergreen.
    assert by_bill[seeded["acme"]][:2] == (US, 1)
    assert by_bill[seeded["ever"]][:2] == (WA, 2)
    filings = by_bill[seeded["ever"]][2]
    filings = json.loads(filings) if isinstance(filings, str) else filings
    assert [f["key"] for f in filings] == ["pdc-Q1", "pdc-P1"]

    summary = rows(
        conn,
        "select positions, agencies, issues, jurisdictions"
        " from core.lobby_org_summaries where org_id = %s",
        seeded["acme"],
    )[0]
    positions, agencies, issues, juris = (
        json.loads(v) if isinstance(v, str) else v for v in summary
    )
    assert positions == [
        {
            "key": "lda-lobbyist-77",
            "name": "Pat Doe",
            "position": "Chief of Staff, Rep. Smith",
            "last": "2025-01-01",
        }
    ]
    assert {a["name"] for a in agencies} >= {"SENATE", "Treasury, Dept of"}
    assert [i["code"] for i in issues] == ["TAX"]
    assert juris == [US]

    changes = one(
        conn,
        "select changes from core.lobby_jurisdiction_periods"
        " where jurisdiction_id = %s and period_start = %s",
        US,
        Q2,
    )
    changes = json.loads(changes) if isinstance(changes, str) else changes
    assert changes["basis"] == "quarter"
    top = {r["name"]: (r["now"], r["before"]) for r in changes["rows"]}
    assert top["Beacon"] == (None, 500000.0) or top["Beacon"] == (None, 500000)
    assert "Acme" in top


def test_unchanged_run_writes_nothing(conn: Any, seeded: dict[str, str]) -> None:
    assert rollups.refresh(conn) is not None
    assert rollups.refresh(conn) is None
    assert rollups.refresh(conn, force=True) is not None
    # A new filing changes the fingerprint, and the next run rewrites.
    filing(conn, 3, 31, Q2, income="5000", posted="2025-07-20", ftype="Q2")
    assert rollups.refresh(conn) is not None
    spend = one(
        conn,
        "select spend from core.lobby_org_periods where org_id = %s and period_start = %s",
        seeded["acme"],
        Q2,
    )
    assert Decimal(spend) == Decimal("85000")
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_a_merge_alone_rewrites(conn: Any, seeded: dict[str, str]) -> None:
    rollups.refresh(conn)
    # A reviewer merges Firm Three into Acme: no changed_at moves, but the rollup must follow.
    one(
        conn, "update core.orgs set merged_into = %s where id = %s", seeded["acme"], seeded["firm3"]
    )
    assert rollups.refresh(conn) is not None
    assert one(conn, "select count(*) from core.lobby_org_periods where org_id = %s",
               seeded["firm3"]) == 0  # fmt: skip


def test_the_recorded_sources_roll_up(conn: Any, tmp_path: Path) -> None:
    """The recorded LDA page and PDC datasets (rule 14) through their loaders, then the rollup:
    the per-organization figures never exceed the jurisdiction's total, and no row mixes the two
    jurisdictions."""
    from test_k245_pdc_lobbying import Site, seed_registrations
    from test_k245_pdc_lobbying import load as load_pdc
    from test_k246_lda import REPORTS, backfill

    backfill(conn, tmp_path, REPORTS)
    seed_registrations(conn, DirStore(tmp_path / "pdc"))
    load_pdc(conn, DirStore(tmp_path / "pdc"), Site())
    counts = rollups.refresh(conn, force=True)
    assert counts is not None
    assert counts["lobby_org_periods"] > 50 and counts["lobby_filer_periods"] > 50
    for j in (US, WA):
        for start, total, orgs_sum in rows(
            conn,
            "select p.period_start, p.spend, (select sum(o.spend) from core.lobby_org_periods o"
            "  where o.jurisdiction_id = p.jurisdiction_id and o.period_start = p.period_start)"
            " from core.lobby_jurisdiction_periods p where p.jurisdiction_id = %s",
            j,
        ):
            assert Decimal(orgs_sum or 0) <= Decimal(total or 0), (j, start)
    assert one(conn, "select count(*) from core.lobby_org_periods p join core.lobby_org_periods q"
                     " on q.org_id = p.org_id and q.period_start = p.period_start"
                     " and q.jurisdiction_id <> p.jurisdiction_id"
                     " where p.basis = 'pdc-l2' and q.basis = 'pdc-l2'") == 0  # fmt: skip


# Review fixes (K-939, second round) -------------------------------------------------------------


def spend_of(conn: Any, org_id: str, start: date) -> tuple[Decimal | None, str]:
    s, basis = rows(conn, "select spend, basis from core.lobby_org_periods where org_id = %s"
                          " and period_start = %s", org_id, start)[0]  # fmt: skip
    return money(s), basis


def self_filer(conn: Any, rid: int, name: str) -> tuple[str, int, int]:
    """An org that files for itself (registrant rid, client rid*10) and also hires Firm One."""
    o = org(conn, name)
    registrant(conn, rid, name, o)
    client(conn, rid * 10, rid, name, o, self_select=True)
    client(conn, rid * 10 + 1, 1, name, o)
    return o, rid * 10, rid * 10 + 1


def test_null_self_filed_expenses_keep_the_firms_income(conn: Any, seeded: dict[str, str]) -> None:
    # Null expenses on its own report: the firm's 40,000 stands, rather than nothing.
    o, own, hired = self_filer(conn, 5, "Cascade")
    filing(conn, 5, own, Q1)
    filing(conn, 1, hired, Q1, income="40000")
    # A no-activity report of its own gives no figure either.
    o2, own2, hired2 = self_filer(conn, 6, "Delta")
    filing(conn, 6, own2, Q1, no_activity=True)
    filing(conn, 1, hired2, Q1, income="15000")
    # A termination report with expenses is its report for the period: the guard holds.
    o3, own3, hired3 = self_filer(conn, 7, "Echo")
    filing(conn, 7, own3, Q1, expenses="90000", ftype="1T", kind="termination")
    filing(conn, 1, hired3, Q1, income="20000", ftype="1T", kind="termination")
    # A termination report with null expenses falls back to the firm's income too.
    o4, own4, hired4 = self_filer(conn, 8, "Foxtrot")
    filing(conn, 8, own4, Q1, ftype="1T", kind="termination")
    filing(conn, 1, hired4, Q1, income="12000", ftype="1T", kind="termination")
    rollups.refresh(conn)
    assert spend_of(conn, o, Q1) == (Decimal("40000"), "lda-income")
    assert spend_of(conn, o2, Q1) == (Decimal("15000"), "lda-income")
    assert spend_of(conn, o3, Q1) == (Decimal("90000"), "lda-expenses")
    assert spend_of(conn, o4, Q1) == (Decimal("12000"), "lda-income")
    # Beacon's expenses are not null, so its firm's income is still not added.
    assert spend_of(conn, seeded["beacon"], Q1) == (Decimal("500000"), "lda-expenses")
    total = one(conn, "select spend from core.lobby_jurisdiction_periods"
                      " where jurisdiction_id = %s and period_start = %s", US, Q1)  # fmt: skip
    assert Decimal(total) == Decimal("630000") + 40000 + 15000 + 90000 + 12000


def test_an_employer_relink_moves_its_l3_total(conn: Any, seeded: dict[str, str]) -> None:
    other = org(conn, "Evergreen Holdings")  # made first: a new org alone changes the inputs
    rollups.refresh(conn)
    # store.py relinks an employer year without moving changed_at.
    one(
        conn, "update core.lobby_employer_years set org_id = %s where source_key = 'E1-2025'", other
    )
    assert rollups.refresh(conn) is not None
    total = one(conn, "select employer_total from core.lobby_org_periods where org_id = %s"
                      " and jurisdiction_id = %s", seeded["ever"], WA)  # fmt: skip
    assert total is None


def test_an_unchanged_load_refreshes_read_times_and_rewrites_no_row(
    conn: Any, seeded: dict[str, str]
) -> None:
    one(conn, "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version,"
              " finished_at) values ('us-lda', %s, 'live', 'succeeded', 't',"
              " '2026-12-01T00:00:00Z')", US)  # fmt: skip
    rollups.refresh(conn)
    before = rows(conn, "select org_id, period_start, xmin::text from core.lobby_org_periods")
    one(conn, "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version,"
              " finished_at) values ('us-lda', %s, 'live', 'succeeded', 't',"
              " '2026-12-22T09:00:00Z')", US)  # fmt: skip
    assert rollups.refresh(conn) is None
    read = one(conn, "select read_at from core.lobby_sources where jurisdiction_id = %s", US)
    assert read == datetime(2026, 12, 22, 9, tzinfo=UTC)
    assert (
        rows(conn, "select org_id, period_start, xmin::text from core.lobby_org_periods") == before
    )


def test_a_loader_refreshes_at_most_once_in_min_hours(conn: Any, seeded: dict[str, str]) -> None:
    """The federal load runs hourly; a full pass must not follow each one (decision 0840)."""
    assert rollups.refresh_quietly(conn) is not None
    cur = conn.cursor()
    cur.execute("update core.lobby_reports set changed_at = now() + interval '1 minute'")
    conn.commit()
    assert rollups.refresh_quietly(conn) is None  # changed, but checked too recently
    cur.execute(
        "update ingest.cursors set updated_at = now() - make_interval(hours => %s)"
        " where adapter = %s",
        (rollups.MIN_HOURS + 1, rollups.ADAPTER),
    )
    conn.commit()
    assert rollups.refresh_quietly(conn) is not None  # the change waited, and was not lost
    # An unchanged check starts the wait again.
    cur.execute(
        "update ingest.cursors set updated_at = now() - make_interval(hours => %s)"
        " where adapter = %s",
        (rollups.MIN_HOURS + 1, rollups.ADAPTER),
    )
    conn.commit()
    assert rollups.refresh_quietly(conn) is None
    assert one(
        conn,
        "select updated_at > now() - interval '1 hour' from ingest.cursors where adapter = %s",
        rollups.ADAPTER,
    )


def test_a_new_filing_rewrites_only_the_rows_it_changes(conn: Any, seeded: dict[str, str]) -> None:
    rollups.refresh(conn)
    xmin = "select org_id::text, xmin::text from core.lobby_org_periods where jurisdiction_id = %s"
    before = dict(rows(conn, xmin, WA))
    us_before = dict(rows(conn, xmin, US))
    filing(conn, 3, 31, Q2, income="5000", posted="2025-07-20", ftype="Q2")
    assert rollups.refresh(conn) is not None
    assert dict(rows(conn, xmin, WA)) == before  # no Washington row was touched
    after = dict(rows(conn, xmin, US))
    assert after[seeded["beacon"]] == us_before[seeded["beacon"]]
    assert one(conn, "select count(*) from core.lobby_org_periods p where p.org_id = %s"
                     " and p.period_start = %s", seeded["acme"], Q2) == 1  # fmt: skip


def test_the_rollups_hold_no_foreign_key() -> None:
    """Decision 0686: no key-share locks on core.orgs or core.bills while a rollup is open."""
    sql = Path(__file__).parents[3] / "packages/schema/alembic/versions/k939_lobby_rollups.sql"
    assert " references " not in sql.read_text()


def test_bill_counts_per_jurisdiction_and_every_filing(conn: Any, seeded: dict[str, str]) -> None:
    # Seven Washington reports name HB 1000 for Evergreen: all seven are kept, not the newest five.
    for month in range(4, 11):
        key = l2(conn, "P1", month, "1001", org_id=seeded["ever"], compensation="100",
                 report=800 + month, reg=1001)  # fmt: skip
        one(
            conn,
            "insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)"
            " values (%s, %s, %s, 'report', %s::jsonb)",
            seeded["ever"],
            seeded["hb"],
            date(2025, month, 1),
            json.dumps({"reports": [{"source_key": key, "report_id": 800 + month, "url": "u"}]}),
        )
    rollups.refresh(conn)
    n, filings = rows(conn, "select filing_count, filings from core.lobby_org_bills"
                            " where org_id = %s", seeded["ever"])[0]  # fmt: skip
    filings = json.loads(filings) if isinstance(filings, str) else filings
    assert n == 9 and len(filings) == 9
    counts = one(
        conn, "select bill_counts from core.lobby_org_summaries where org_id = %s", seeded["acme"]
    )
    counts = json.loads(counts) if isinstance(counts, str) else counts
    assert counts == {"us": 1}


def test_no_correlated_scan_of_the_filer_bills() -> None:
    """Every filer aggregate is one set-based pass over an indexed, analyzed temp table."""
    text = Path(rollups.__file__).read_text()
    assert "from r_filer_bills b where b.key" not in text
    assert "create index on r_filer_bills" in text
    assert "analyze r_filer_bills" in text
