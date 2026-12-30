"""Federal rules (K-942, decision 0843): the Federal Register and the CFR.

Parser tests read the recorded fixtures in fixtures/k942_federal_rules (README there): daily
Register responses with the selected documents, their full-text XML, and govinfo's ECFR root,
Title 3 folder, and Title 3 XML. Database tests replay the files under their real URLs through
the real LiveGetter on a copy of the migrated database; no test calls a source (rule 14). They
check parsed fields, agencies with parents, RIN-then-docket rulemakings, authority and Public
Law links, corrections and reopened comment periods moving a rulemaking's next date, that a
second pass writes nothing (rule 4), and that backfill runs write no events (rule 5).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_congress, ensure_us
from kestrel_ingest.http import Response
from kestrel_ingest.rules import load, store, us_cfr, us_fr
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "k942_federal_rules"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())
US = store.US
DAY = date(2026, 12, 22)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def listing(day: date) -> Any:
    name = f"fr-{day.isoformat()}.json"
    return us_fr.parse_page(fixture(name))


# --- parser fixtures --------------------------------------------------------------------------


def test_proposed_final_correction_and_multi_agency_parse() -> None:
    page = listing(DAY)
    kept = [us_fr.to_filing(d) for d in page.documents if us_fr.is_rule_related_notice(d)]
    by = {f.document_number: f for f in kept}
    assert set(by) == {"2026-26074", "2026-26085", "2026-26073", "2026-25981", "2026-26084"}
    assert [d.document_number for d in page.documents if not us_fr.is_rule_related_notice(d)] == [
        "2026-26034",
        "2026-26083",
    ]

    proposed = by["2026-26074"]
    assert proposed.kind == "proposed"
    assert proposed.action == "Notice of proposed rulemaking."
    assert proposed.title.startswith("Reducing Bureaucracy and Burden in the Child Care")
    assert proposed.comments_close_on == date(2027, 2, 22)
    assert proposed.publication_date == DAY
    assert proposed.regulation_id_numbers == ("0970-AD29",)
    assert [ref.cite for ref in proposed.cfr_references] == ["45 CFR part 98", "45 CFR part 99"]
    assert [(a.id, a.name, a.parent_id) for a in proposed.agencies] == [
        (221, "Health and Human Services Department", None)
    ]
    assert us_fr.parse_authority_xml(fixture("fr-full-2026-26074.xml")) == us_fr.Authority(
        us_codes=("42 U.S.C. 618", "42 U.S.C. 5858")
    )

    final = by["2026-26085"]
    assert (final.kind, final.effective_on, final.comments_close_on) == (
        "final",
        date(2027, 1, 1),
        None,
    )
    assert [ref.cite for ref in final.cfr_references] == ["12 CFR part 1003"]
    assert us_fr.parse_authority_xml(fixture("fr-full-2026-26085.xml")).us_codes == (
        "12 U.S.C. 2803",
        "12 U.S.C. 2804",
        "12 U.S.C. 2805",
        "12 U.S.C. 5512",
        "12 U.S.C. 5581",
    )

    correction = by["2026-26073"]
    assert (correction.kind, correction.action, correction.effective_on) == (
        "final",
        "Temporary final rule; Correction.",
        date(2027, 1, 21),
    )
    assert correction.regulation_id_numbers == ("0694-AK51",)
    assert correction.docket_ids == ("Docket No. 261210-0008",)
    assert [(a.name, a.parent_id) for a in correction.agencies] == [
        ("Commerce Department", None),
        ("Industry and Security Bureau", 54),
    ]
    assert [ref.cite for ref in correction.cfr_references] == ["15 CFR part 700"]
    assert us_fr.parse_authority_xml(fixture("fr-full-2026-26073.xml")).us_codes == (
        "50 U.S.C. 4501",
        "42 U.S.C. 5195",
        "50 U.S.C. 3816",
        "10 U.S.C. 2538",
        "50 U.S.C. 82",
    )

    extended = by["2026-25981"]
    assert (extended.kind, extended.comments_close_on) == (
        "proposed",
        date(2027, 1, 19),
    )
    assert extended.action == "Proposed rule; correction and extension of comment period."
    assert extended.regulation_id_numbers == ("3076-AA32",)

    docket_only = by["2026-26084"]
    assert docket_only.kind == "proposed"
    assert docket_only.regulation_id_numbers == ()
    assert docket_only.docket_ids == ("Docket No.: FAA-2026-2732",)

    multi = us_fr.to_filing(listing(date(2026, 11, 30)).documents[0])
    assert multi.document_number == "2026-24344"
    assert multi.kind == "final"
    assert [(a.id, a.name, a.parent_id) for a in multi.agencies] == [
        (497, "Treasury Department", None),
        (80, "Comptroller of the Currency", 497),
        (188, "Federal Reserve System", None),
        (573, "Consumer Financial Protection Bureau", None),
    ]
    assert multi.regulation_id_numbers == ("1557-AF58", "7100-AH35")
    assert multi.docket_ids == ("Docket No. OCC-2026-0760", "Docket No. R-1905")
    assert [ref.cite for ref in multi.cfr_references] == [
        "12 CFR part 34",
        "12 CFR part 226",
        "12 CFR part 1026",
    ]
    authority = us_fr.parse_authority_xml(fixture("fr-full-2026-24344.xml"))
    assert "12 U.S.C. 93a" in authority.us_codes
    assert "12 U.S.C. 1701j-3" in authority.us_codes
    assert "12 U.S.C. 2603" in authority.us_codes
    assert authority.public_laws == (
        us_fr.PublicLaw(111, 24),
        us_fr.PublicLaw(111, 203),
    )


def test_withdrawal_and_comment_extension_parse() -> None:
    withdrawn = us_fr.to_filing(listing(date(2026, 11, 13)).documents[0])
    assert withdrawn.kind == "withdrawal"
    assert withdrawn.document_number == "2026-23123"
    assert withdrawn.regulation_id_numbers == ("0563-AC75",)
    assert withdrawn.docket_ids == ("Docket ID FCIC-21-0007",)
    assert [ref.cite for ref in withdrawn.cfr_references] == ["7 CFR part 457"]
    assert [(a.name, a.parent_id) for a in withdrawn.agencies] == [
        ("Agriculture Department", None),
        ("Federal Crop Insurance Corporation", 12),
    ]

    notice = listing(date(2026, 11, 18)).documents[0]
    assert us_fr.is_rule_related_notice(notice)
    extension = us_fr.to_filing(notice)
    assert extension.kind == "notice"
    assert extension.comments_close_on == date(2026, 12, 16)
    assert extension.regulation_id_numbers == ("1557-ZA18", "3064-ZA58", "3133-ZA54")
    assert extension.docket_ids == (
        "Docket ID OCC-2026-0793",
        "Docket No. OP-1881",
        "Docket No. NCUA-2026-1684",
    )
    assert len(extension.agencies) == 5
    assert us_fr.parse_authority_xml(fixture("fr-full-2026-23123.xml")) == us_fr.Authority()


def test_authority_citations_read_ranges_lists_and_laws() -> None:
    assert us_fr.authority_cites(
        "Authority: 12 U.S.C. 2603-2605, 5412(b)(2)(B); Pub. L. 111-24, section 2, 123 Stat. 1734."
    ) == us_fr.Authority(
        us_codes=(
            "12 U.S.C. 2603",
            "12 U.S.C. 2604",
            "12 U.S.C. 2605",
            "12 U.S.C. 5412",
        ),
        public_laws=(us_fr.PublicLaw(111, 24),),
    )
    assert us_fr.authority_cites(
        "44 U.S.C. 1506; sec. 6, E.O. 10530, 19 FR 2709; 5 U.S.C. 552."
    ).us_codes == ("44 U.S.C. 1506", "5 U.S.C. 552")


def test_cfr_title_3_parses_nodes_sections_and_authority() -> None:
    folders = us_cfr.parse_root(fixture("cfr-root.json"))
    assert len(folders) == 49
    title3 = next(f for f in folders if f.title == 3)
    assert title3.last_modified == "20-May-2024 17:04"
    folder = us_cfr.parse_folder(fixture("cfr-title-3.json"))
    assert folder.name == "ECFR-title3.xml"
    assert folder.link == "https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml"

    events = list(us_cfr.iter_title(fixture("cfr-title-3.xml"), 3))
    nodes = [e for e in events if isinstance(e, us_cfr.Node)]
    sections = [e for e in events if isinstance(e, us_cfr.Section)]
    assert len(nodes) == 6
    assert len(sections) == 27
    by_cite = {n.cite: n for n in nodes}
    assert by_cite["3 CFR"].level == "title"
    assert by_cite["3 CFR"].heading == "The President"
    assert by_cite["3 CFR"].parent_cite is None
    assert by_cite["3 CFR ch. I"].parent_cite == "3 CFR"
    assert by_cite["3 CFR ch. I"].heading == "EXECUTIVE OFFICE OF THE PRESIDENT"
    assert by_cite["3 CFR part 100"].parent_cite == "3 CFR ch. I"
    assert by_cite["3 CFR part 100"].heading == "STANDARDS OF CONDUCT"
    assert by_cite["3 CFR part 103-199"].heading == "PARTS 103-199 [RESERVED]"
    assert by_cite["3 CFR"].official_url == "https://www.ecfr.gov/current/title-3"

    secs = {s.cite: s for s in sections}
    assert list(secs) == [
        "3 CFR 100.1",
        "3 CFR 101.1",
        "3 CFR 101.2",
        "3 CFR 101.4",
        "3 CFR 101.5",
        "3 CFR 101.6",
        "3 CFR 101.7",
        "3 CFR 101.8",
        "3 CFR 102.101",
        "3 CFR 102.102",
        "3 CFR 102.103",
        "3 CFR 102.104-102.109",
        "3 CFR 102.110",
        "3 CFR 102.111",
        "3 CFR 102.112-102.129",
        "3 CFR 102.130",
        "3 CFR 102.131-102.139",
        "3 CFR 102.140",
        "3 CFR 102.141-102.148",
        "3 CFR 102.149",
        "3 CFR 102.150",
        "3 CFR 102.151",
        "3 CFR 102.152-102.159",
        "3 CFR 102.160",
        "3 CFR 102.161-102.169",
        "3 CFR 102.170",
        "3 CFR 102.171-102.999",
    ]
    first = secs["3 CFR 100.1"]
    assert first.title == "Ethical conduct standards and financial disclosure regulations."
    assert first.body.startswith("Employees of the Executive Office of the President")
    assert first.node.parent_cite == "3 CFR part 100"
    assert first.node.official_url == (
        "https://www.ecfr.gov/current/title-3/chapter-I/part-100/section-100.1"
    )
    assert by_cite["3 CFR part 100"].statute_refs == ("5 U.S.C. 7301",)
    assert by_cite["3 CFR part 101"].statute_refs == ("5 U.S.C. 552",)
    assert by_cite["3 CFR part 102"].statute_refs == ("29 U.S.C. 794",)
    assert by_cite["3 CFR part 103-199"].statute_refs == ()
    assert secs["3 CFR 102.104-102.109"].title == "[Reserved]"
    assert us_cfr.statute_refs(by_cite["3 CFR part 100"]) == {("5 U.S.C. 7301", "authority")}


# --- database tests ---------------------------------------------------------------------------


class FakeClient:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.fail: dict[str, Any] = {}
        self.requests: list[str] = []

    def get(self, url: str, *, headers: dict[str, str] | None = None) -> Response:
        self.requests.append(url)
        how = self.fail.get(url)
        if how == "raise":
            raise OSError("connection reset by peer")
        if isinstance(how, int):
            return Response(url, how, "text/html", b"<html>Server Error</html>")
        body = self.files.get(url)
        if body is None:
            return Response(url, 404, "text/html", b"<html>Not Found</html>")
        return Response(url, 200, "text/xml", body)

    def fetched(self, name: str) -> bool:
        url = next(u for u, f in MANIFEST.items() if f == name)
        return url in self.requests


def source() -> dict[str, bytes]:
    return {url: fixture(name) for url, name in MANIFEST.items()}


def cfr_source() -> dict[str, bytes]:
    files = source()
    root = json.loads(fixture("cfr-root.json"))
    root["files"] = [f for f in root["files"] if f.get("cfrTitle") == 3]
    files[us_cfr.ROOT] = json.dumps(root).encode()
    return files


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_us(c)
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


TABLES = (
    "rule_codes",
    "rule_nodes",
    "rule_texts",
    "rule_statute_refs",
    "agencies",
    "rulemakings",
    "rule_filings",
    "rule_filing_agencies",
    "rule_filing_sections",
    "rule_filing_statutes",
    "rule_filing_bills",
    "rule_hearings",
    "rule_events",
)


def snapshot(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    return {t: sorted(rows(conn, f"select * from core.{t}"), key=repr) for t in TABLES}


def events(conn: Any) -> list[tuple[str, str]]:
    return sorted(rows(conn, "select type, subject from core.rule_events"))


def run_fr(
    conn: Any,
    tmp: Path,
    client: FakeClient,
    day: date,
    kind: str = "backfill",
    *,
    force: bool = False,
    dry_run: bool = False,
    errors: bool = False,
    live_window: bool = False,
) -> Run:
    run = Run(conn, us_fr.ADAPTER, kind, US)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, us_fr.ADAPTER, client)
    load.load_fr(
        conn,
        run,
        get,
        since=None if live_window else day,
        until=None if live_window else day,
        force=force,
        dry_run=dry_run,
        today=day,
    )
    run.finish()
    conn.commit()
    if not errors:
        assert run.errors == [], run.errors
    return run


def run_cfr(
    conn: Any,
    tmp: Path,
    client: FakeClient,
    kind: str = "backfill",
    *,
    dry_run: bool = False,
    errors: bool = False,
) -> Run:
    run = Run(conn, us_cfr.ADAPTER, kind, US)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, us_cfr.ADAPTER, client)
    load.load_cfr(conn, run, get, dry_run=dry_run, today=DAY)
    run.finish()
    conn.commit()
    if not errors:
        assert run.errors == [], run.errors
    return run


def seed_links(conn: Any) -> dict[str, Any]:
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('test', %s, 'backfill', 'succeeded', 't') returning id",
        (US,),
    )
    run_id = cur.fetchone()[0]
    ids: dict[str, Any] = {}
    for cite in (
        "42 U.S.C. 618",
        "5 U.S.C. 7121",
        "12 U.S.C. 2803",
        "12 U.S.C. 93a",
    ):
        cur.execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite,"
            " sort_key, source_url, official_url, depth)"
            " values (%s, %s, 'section', null, %s, 'x', 'y', 1) returning id",
            (US, cite, cite),
        )
        ids[cite] = cur.fetchone()[0]
    session = ensure_congress(conn, 111)
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
        " identifier, title, stage, session_law_cite, content_hash, changed_at, last_run_id)"
        " values (%s, %s, 'HR', 3590, 'H.R. 3590', 'An Act', 'enacted', 'Public Law 111-24',"
        " %s, now(), %s) returning id",
        (US, session, b"x", run_id),
    )
    ids["Public Law 111-24"] = cur.fetchone()[0]
    conn.commit()
    return ids


def test_register_documents_load_with_links_agencies_and_rulemakings(
    conn: Any, tmp_path: Path
) -> None:
    seed_links(conn)
    client = FakeClient(source())
    run = run_fr(conn, tmp_path, client, DAY, "backfill")
    assert events(conn) == []  # backfill silence (rule 5)
    assert run.counts["walk_complete"] == 1

    filings = {
        r[0]: r[1:]
        for r in rows(
            conn,
            "select f.document_number, f.kind, f.action, a.name, f.published_on,"
            " f.comments_close_on, f.effective_on, f.comment_url, f.regulation_id_numbers,"
            " f.docket_ids, r.key, r.stage, r.next_kind, r.next_on"
            " from core.rule_filings f left join core.agencies a on a.id = f.agency_id"
            " left join core.rulemakings r on r.id = f.rulemaking_id",
        )
    }
    assert set(filings) == {"2026-26074", "2026-26085", "2026-26073", "2026-25981", "2026-26084"}
    proposed = filings["2026-26074"]
    assert proposed[:6] == (
        "proposed",
        "Notice of proposed rulemaking.",
        "Health and Human Services Department",
        DAY,
        date(2027, 2, 22),
        None,
    )
    assert proposed[7] == ["0970-AD29"]
    assert proposed[8] == []
    assert proposed[9:] == ("0970-AD29", "proposed", "comments_close", date(2027, 2, 22))
    correction = filings["2026-26073"]
    assert correction[0] == "final"
    assert correction[1] == "Temporary final rule; Correction."
    assert correction[2] == "Industry and Security Bureau"
    assert correction[7] == ["0694-AK51"]
    assert correction[8] == ["Docket No. 261210-0008"]
    assert correction[9:] == ("0694-AK51", "final", "effective", date(2027, 1, 21))
    assert filings["2026-26085"][5] == date(2027, 1, 1)
    assert filings["2026-26084"][9:] == (
        "Docket No.: FAA-2026-2732",
        "proposed",
        "comments_close",
        date(2027, 1, 29),
    )
    assert filings["2026-25981"][9:] == (
        "3076-AA32",
        "proposed",
        "comments_close",
        date(2027, 1, 19),
    )

    # Agencies have their parents; a sub-agency named with its parent is the lead agency.
    assert rows(
        conn,
        "select a.name, p.name from core.agencies a left join core.agencies p on p.id = a.parent_id"
        " where a.name in ('Commerce Department', 'Industry and Security Bureau',"
        " 'Transportation Department', 'Federal Aviation Administration') order by a.name",
    ) == [
        ("Commerce Department", None),
        ("Federal Aviation Administration", "Transportation Department"),
        ("Industry and Security Bureau", "Commerce Department"),
        ("Transportation Department", None),
    ]
    assert rows(
        conn,
        "select a.name, fa.ordinal from core.rule_filing_agencies fa"
        " join core.agencies a on a.id = fa.agency_id"
        " join core.rule_filings f on f.id = fa.filing_id"
        " where f.document_number = '2026-26073' order by fa.ordinal",
    ) == [("Commerce Department", 1), ("Industry and Security Bureau", 2)]

    # CFR references and U.S.C. authority citations are stored; stored cites link.
    assert rows(
        conn,
        "select f.document_number, s.cite, s.action from core.rule_filing_sections s"
        " join core.rule_filings f on f.id = s.filing_id where s.code = 'cfr' order by 1, 2",
    ) == [
        ("2026-25981", "29 CFR part 1404", "amends"),
        ("2026-26073", "15 CFR part 700", "amends"),
        ("2026-26074", "45 CFR part 98", "amends"),
        ("2026-26074", "45 CFR part 99", "amends"),
        ("2026-26084", "14 CFR part 193", "amends"),
        ("2026-26085", "12 CFR part 1003", "amends"),
    ]
    assert rows(
        conn,
        "select s.cite, s.statute_node_id is not null from core.rule_filing_statutes s"
        " join core.rule_filings f on f.id = s.filing_id"
        " where f.document_number = '2026-26074' order by s.cite",
    ) == [("42 U.S.C. 5858", False), ("42 U.S.C. 618", True)]
    assert rows(conn, "select count(*) from core.rule_filing_bills") == [(0,)]
    assert rows(
        conn, "select count(*) from core.rule_filing_statutes where cite like '%U.S.C%'"
    ) == [(12,)]
    assert rows(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == [
        (len(client.requests),)
    ]


def test_multi_agency_document_links_every_agency_and_public_law(conn: Any, tmp_path: Path) -> None:
    ids = seed_links(conn)
    client = FakeClient(source())
    run_fr(conn, tmp_path, client, date(2026, 11, 30), "backfill")
    assert events(conn) == []
    assert rows(
        conn,
        "select f.document_number, a.name, p.name, fa.ordinal"
        " from core.rule_filing_agencies fa"
        " join core.rule_filings f on f.id = fa.filing_id"
        " join core.agencies a on a.id = fa.agency_id"
        " left join core.agencies p on p.id = a.parent_id"
        " order by fa.ordinal",
    ) == [
        ("2026-24344", "Treasury Department", None, 1),
        ("2026-24344", "Comptroller of the Currency", "Treasury Department", 2),
        ("2026-24344", "Federal Reserve System", None, 3),
        ("2026-24344", "Consumer Financial Protection Bureau", None, 4),
    ]
    assert rows(
        conn,
        "select a.name from core.rule_filings f join core.agencies a on a.id = f.agency_id",
    ) == [("Comptroller of the Currency",)]
    assert rows(
        conn,
        "select b.bill_id, b.how, b.cited from core.rule_filing_bills b"
        " join core.rule_filings f on f.id = b.filing_id",
    ) == [(ids["Public Law 111-24"], "session_law", "Public Law 111-24")]
    assert rows(
        conn,
        "select f.document_number, r.key, r.stage, r.next_kind, r.next_on"
        " from core.rule_filings f join core.rulemakings r on r.id = f.rulemaking_id",
    ) == [("2026-24344", "1557-AF58", "final", "effective", date(2027, 1, 1))]
    assert rows(
        conn,
        "select s.cite, s.statute_node_id is not null from core.rule_filing_statutes s"
        " where s.cite = '12 U.S.C. 93a'",
    ) == [("12 U.S.C. 93a", True)]


def test_rule_related_notice_withdrawal_and_reopened_comment_period(
    conn: Any, tmp_path: Path
) -> None:
    client = FakeClient(source())
    run_fr(conn, tmp_path, client, date(2026, 11, 18), "backfill")
    assert events(conn) == []
    assert rows(
        conn,
        "select f.kind, f.source_kind, r.key, r.stage, r.next_kind, r.next_on"
        " from core.rule_filings f join core.rulemakings r on r.id = f.rulemaking_id",
    ) == [("notice", "Notice", "1557-ZA18", "proposed", "comments_close", date(2026, 12, 16))]
    assert rows(
        conn,
        "select count(*) from core.rule_filing_agencies fa"
        " join core.rule_filings f on f.id = fa.filing_id where f.document_number = '2026-23416'",
    ) == [(5,)]

    run_fr(conn, tmp_path, client, date(2026, 11, 13), "backfill")
    assert rows(
        conn,
        "select f.kind, s.cite, s.action, r.key, r.stage, r.next_on"
        " from core.rule_filings f join core.rulemakings r on r.id = f.rulemaking_id"
        " join core.rule_filing_sections s on s.filing_id = f.id"
        " where f.document_number = '2026-23123'",
    ) == [("withdrawal", "7 CFR part 457", "mentions", "0563-AC75", "withdrawn", None)]

    # RIN 3076-AA32: the proposal on 12/4, then the correction/extension on 12/22 moves the
    # rulemaking's next date from Jan 4 to Jan 19 and stays proposed.
    run_fr(conn, tmp_path, client, date(2026, 12, 4), "backfill")
    assert rows(
        conn,
        "select r.key, r.stage, r.next_kind, r.next_on, r.filing_count, f.document_number"
        " from core.rulemakings r join core.rule_filings f on f.rulemaking_id = r.id"
        " where r.key = '3076-AA32'",
    ) == [("3076-AA32", "proposed", "comments_close", date(2027, 1, 4), 1, "2026-24660")]
    client.requests.clear()
    live = run_fr(conn, tmp_path, client, DAY, "live")
    assert ("filing.published", "2026-25981") in events(conn)
    assert len(events(conn)) == 5
    assert live.counts["events_filing.published"] == 5
    assert rows(
        conn,
        "select r.key, r.stage, r.next_kind, r.next_on, r.filing_count"
        " from core.rulemakings r where r.key = '3076-AA32'",
    ) == [("3076-AA32", "proposed", "comments_close", date(2027, 1, 19), 2)]


def test_register_second_pass_writes_nothing_and_backfill_is_silent(
    conn: Any, tmp_path: Path
) -> None:
    seed_links(conn)
    client = FakeClient(source())
    run_fr(conn, tmp_path, client, DAY, "backfill")
    before = snapshot(conn)
    client.requests.clear()
    run = run_fr(conn, tmp_path, client, DAY, "live")
    assert snapshot(conn) == before
    assert events(conn) == []
    assert run.counts["filings_unchanged"] == 5
    assert not client.fetched("fr-full-2026-26074.xml")  # no full-text fetch when metadata is same
    client.requests.clear()
    forced = run_fr(conn, tmp_path, client, DAY, "live", force=True)
    assert snapshot(conn) == before
    assert client.fetched("fr-full-2026-26074.xml")
    assert events(conn) == []
    assert forced.counts["filings_unchanged"] == 5


def test_register_change_writes_exactly_its_event_and_updates_next_date(
    conn: Any, tmp_path: Path
) -> None:
    seed_links(conn)
    client = FakeClient(source())
    run_fr(conn, tmp_path, client, DAY, "backfill")
    assert events(conn) == []
    changed = json.loads(fixture("fr-2026-12-22.json"))
    for doc in changed["results"]:
        if doc["document_number"] == "2026-26074":
            doc["comments_close_on"] = "2027-03-01"
    client.files[us_fr.list_url(DAY, DAY)] = json.dumps(changed).encode()
    run_fr(conn, tmp_path, client, DAY, "live")
    assert events(conn) == [("filing.changed", "2026-26074")]
    assert rows(
        conn,
        "select comments_close_on from core.rule_filings where document_number = '2026-26074'",
    ) == [(date(2027, 3, 1),)]
    assert rows(
        conn,
        "select next_kind, next_on from core.rulemakings where key = '0970-AD29'",
    ) == [("comments_close", date(2027, 3, 1))]
    run_fr(conn, tmp_path, client, DAY, "live")
    assert events(conn) == [("filing.changed", "2026-26074")]


def test_register_forced_read_links_a_bill_stored_since(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run_fr(conn, tmp_path, client, date(2026, 11, 30), "backfill")
    assert rows(conn, "select count(*) from core.rule_filing_bills") == [(0,)]
    ids = seed_links(conn)
    run_fr(conn, tmp_path, client, date(2026, 11, 30), "live", force=True)
    assert rows(
        conn,
        "select b.bill_id, b.how from core.rule_filing_bills b"
        " join core.rule_filings f on f.id = b.filing_id"
        " where f.document_number = '2026-24344'",
    ) == [(ids["Public Law 111-24"], "session_law")]
    assert events(conn) == []


def test_register_dry_run_reads_listing_only(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(source())
    run = run_fr(conn, tmp_path, client, DAY, "backfill", dry_run=True)
    assert run.counts["would_fetch"] == 5
    assert run.counts["notices_skipped"] == 2
    assert rows(conn, "select count(*) from core.rule_filings") == [(0,)]
    assert rows(conn, "select count(*) from core.agencies") == [(0,)]
    assert client.requests == [us_fr.list_url(DAY, DAY)]


def test_cfr_title_loads_and_second_pass_writes_nothing(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(cfr_source())
    run = run_cfr(conn, tmp_path, client, "backfill")
    assert events(conn) == []
    assert run.counts["walk_complete"] == 1
    assert rows(
        conn, "select code, name, short, source, time_zone, section_count from core.rule_codes"
    ) == [("cfr", "Code of Federal Regulations", "CFR", "us-cfr", "America/New_York", 27)]
    assert rows(
        conn,
        "select count(*) from core.rule_nodes where code = 'cfr'",
    ) == [(33,)]
    assert rows(
        conn,
        "select level, parent_cite, heading, section_count, child_count, source_stamp"
        " from core.rule_nodes where code = 'cfr' and cite = '3 CFR'",
    ) == [("title", None, "The President", 27, 1, "20-May-2024 17:04")]
    assert rows(
        conn,
        "select parent_cite, heading, section_count, child_count from core.rule_nodes"
        " where code = 'cfr' and cite = '3 CFR ch. I'",
    ) == [("3 CFR", "EXECUTIVE OFFICE OF THE PRESIDENT", 27, 4)]
    assert rows(
        conn,
        "select heading, parent_cite, section_count, child_count from core.rule_nodes"
        " where code = 'cfr' and cite = '3 CFR part 100'",
    ) == [("STANDARDS OF CONDUCT", "3 CFR ch. I", 1, 1)]
    assert rows(
        conn,
        "select r.title, r.body, r.history, r.as_of, r.url from core.rule_texts r"
        " where r.code = 'cfr' and r.cite = '3 CFR 100.1'",
    ) == [
        (
            "Ethical conduct standards and financial disclosure regulations.",
            "Employees of the Executive Office of the President are subject to the executive"
            " branch-wide standards of ethical conduct at 5 CFR part 2635, and the executive"
            " branch-wide financial disclosure regulations at 5 CFR part 2634.",
            None,
            DAY,
            "https://www.govinfo.gov/bulkdata/ECFR/title-3/ECFR-title3.xml",
        )
    ]
    assert rows(
        conn,
        "select cite, statute_jurisdiction_id, statute_cite, kind from core.rule_statute_refs"
        " where code = 'cfr' order by cite, statute_cite",
    ) == [
        ("3 CFR part 100", US, "5 U.S.C. 7301", "authority"),
        ("3 CFR part 101", US, "5 U.S.C. 552", "authority"),
        ("3 CFR part 102", US, "29 U.S.C. 794", "authority"),
    ]
    assert rows(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == [
        (len(client.requests),)
    ]

    before = snapshot(conn)
    client.requests.clear()
    second = run_cfr(conn, tmp_path, client, "live")
    assert snapshot(conn) == before
    assert events(conn) == []
    assert client.requests == [us_cfr.ROOT]  # only the root listing; no title refetched
    assert second.counts["walk_complete"] == 1


def test_cfr_changed_title_writes_its_event_and_removes_a_missing_section(
    conn: Any, tmp_path: Path
) -> None:
    files = cfr_source()
    client = FakeClient(files)
    run_cfr(conn, tmp_path, client, "backfill")
    assert events(conn) == []
    root = json.loads(files[us_cfr.ROOT])
    for item in root["files"]:
        if item.get("cfrTitle") == 3:
            item["formattedLastModifiedTime"] = "23-Dec-2026 12:00"
    client.files[us_cfr.ROOT] = json.dumps(root).encode()
    xml_url = next(url for url, name in MANIFEST.items() if name == "cfr-title-3.xml")
    xml = files[xml_url].decode()
    old = "Employees of the Executive Office of the President are subject to"
    new = "Employees of the Executive Office of the President shall be subject to"
    assert old in xml
    xml = xml.replace(old, new, 1)
    xml = re.sub(r'<DIV8 N="§ 101\.8".*?</DIV8>', "", xml, count=1, flags=re.S)
    client.files[xml_url] = xml.encode()
    run_cfr(conn, tmp_path, client, "live")
    assert events(conn) == [("section.changed", "3 CFR 100.1")]
    assert rows(
        conn,
        "select removed_at is not null from core.rule_nodes where cite = '3 CFR 101.8'",
    ) == [(True,)]
    assert rows(conn, "select section_count from core.rule_codes where code = 'cfr'") == [(26,)]
    before = snapshot(conn)
    client.requests.clear()
    run_cfr(conn, tmp_path, client, "live")
    assert snapshot(conn) == before
    assert events(conn) == [("section.changed", "3 CFR 100.1")]
    assert client.requests == [us_cfr.ROOT]


def test_cfr_dry_run_counts_changed_titles(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(cfr_source())
    run = run_cfr(conn, tmp_path, client, "backfill", dry_run=True)
    assert run.counts["would_fetch"] == 1
    assert rows(conn, "select count(*) from core.rule_nodes") == [(0,)]
    assert client.requests == [us_cfr.ROOT]


# --- review fixes -----------------------------------------------------------------------------


def owner_sql(conn: Any, sql: str) -> None:
    cur = conn.cursor()
    cur.execute("select current_database()")
    name = cur.fetchone()[0]
    conn.commit()
    admin = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    try:
        admin.autocommit = True
        admin.cursor().execute(sql)
    finally:
        admin.close()


def listing_page(docs: list[dict[str, Any]]) -> bytes:
    return json.dumps({"count": len(docs), "results": docs, "next_page_url": None}).encode()


def fixture_docs(day: date) -> list[dict[str, Any]]:
    return json.loads(fixture(f"fr-{day.isoformat()}.json"))["results"]


def empty_page() -> bytes:
    return listing_page([])


def test_a_rolled_back_agency_insert_is_not_cached(conn: Any, tmp_path: Path) -> None:
    """Finding 9: an agency inserted in an item that rolls back is inserted again next time."""
    files = source()
    url = us_fr.list_url(DAY, DAY)
    docs = json.loads(files[url])["results"]
    for doc in docs:
        if doc["document_number"] in ("2026-26074", "2026-26085"):
            doc["agencies"] = [
                {"id": 221, "name": "Health and Human Services Department", "parent_id": None}
            ]
    files[url] = listing_page(docs)
    owner_sql(
        conn,
        "create function public.fail_26074_sections() returns trigger language plpgsql as $$"
        " begin"
        "  if exists (select 1 from core.rule_filings"
        "             where id = new.filing_id and document_number = '2026-26074') then"
        "   raise exception 'forced child write failure';"
        "  end if;"
        "  return new;"
        " end $$;"
        " create trigger fail_26074_sections before insert on core.rule_filing_sections"
        "  for each row execute function public.fail_26074_sections()",
    )
    client = FakeClient(files)
    run = run_fr(conn, tmp_path, client, DAY, "backfill", errors=True)
    assert [e["where"] for e in run.errors] == ["2026-26074"]
    assert rows(conn, "select document_number from core.rule_filings order by 1") == [
        ("2026-25981",),
        ("2026-26073",),
        ("2026-26084",),
        ("2026-26085",),
    ]
    assert rows(
        conn,
        "select a.name from core.rule_filings f join core.agencies a on a.id = f.agency_id"
        " where f.document_number = '2026-26085'",
    ) == [("Health and Human Services Department",)]


def test_missing_full_text_url_keeps_verified_links(conn: Any, tmp_path: Path) -> None:
    """Finding 7: an unavailable full text does not erase stored authority and bill links; a
    verified replacement with no authority does."""
    ids = seed_links(conn)
    files = source()
    day = date(2026, 11, 30)
    client = FakeClient(files)
    run_fr(conn, tmp_path, client, day, "backfill")
    link_sql = (
        "select s.cite, s.statute_node_id, b.bill_id from core.rule_filings f"
        " left join core.rule_filing_statutes s on s.filing_id = f.id"
        " left join core.rule_filing_bills b on b.filing_id = f.id"
        " where f.document_number = '2026-24344' order by 1, 3"
    )
    before = rows(conn, link_sql)
    assert ("12 U.S.C. 93a", ids["12 U.S.C. 93a"], ids["Public Law 111-24"]) in before

    docs = fixture_docs(day)
    for doc in docs:
        doc.pop("full_text_xml_url", None)
    client.files[us_fr.list_url(day, day)] = listing_page(docs)
    run_fr(conn, tmp_path, client, day, "live")
    assert rows(conn, link_sql) == before
    assert rows(
        conn,
        "select f.document_number, b.bill_id from core.rule_filing_bills b"
        " join core.rule_filings f on f.id = b.filing_id",
    ) == [("2026-24344", ids["Public Law 111-24"])]

    # A fetched full text containing no authority is a verified replacement and clears the links.
    client.files[us_fr.list_url(day, day)] = json.dumps(
        json.loads(fixture("fr-2026-11-30.json"))
    ).encode()
    xml_url = next(u for u, n in MANIFEST.items() if n == "fr-full-2026-24344.xml")
    xml = client.files[xml_url]
    client.files[xml_url] = xml.replace(b"<AUTH>", b"<NOAUTH>").replace(b"</AUTH>", b"</NOAUTH>")
    assert b"<AUTH>" not in client.files[xml_url]
    run_fr(conn, tmp_path, client, day, "live", force=True)
    assert rows(conn, "select count(*) from core.rule_filing_bills") == [(0,)]
    assert rows(conn, "select count(*) from core.rule_filing_statutes") == [(0,)]


def test_a_failed_document_on_the_oldest_live_day_is_retried(conn: Any, tmp_path: Path) -> None:
    """Finding 6: a failed full-text fetch on the oldest live day stays outstanding."""
    seed_links(conn)
    files = source()
    client = FakeClient(files)
    day = date(2026, 12, 4)
    run_fr(conn, tmp_path, client, day, "backfill")
    assert rows(
        conn, "select title from core.rule_filings where document_number = '2026-24660'"
    ) == [("Federal Sector Labor Arbitration",)]

    docs = fixture_docs(day)
    docs[0]["title"] = "Federal Sector Labor Arbitration, Corrected"
    client.files[us_fr.list_url(day, day)] = listing_page(docs)
    live_day = date(2026, 12, 10)
    client.files[us_fr.list_url(date(2026, 12, 4), live_day)] = listing_page(docs)
    xml_url = next(u for u, n in MANIFEST.items() if n == "fr-full-2026-24660.xml")
    client.fail[xml_url] = 500
    run_fr(conn, tmp_path, client, live_day, "live", errors=True, live_window=True)
    assert rows(
        conn, "select title from core.rule_filings where document_number = '2026-24660'"
    ) == [("Federal Sector Labor Arbitration",)]

    client.fail.clear()
    next_day = date(2026, 12, 11)
    client.files[us_fr.list_url(date(2026, 12, 5), next_day)] = empty_page()
    client.requests.clear()
    run = run_fr(conn, tmp_path, client, next_day, "live", live_window=True)
    assert us_fr.list_url(day, day) in client.requests
    assert rows(
        conn, "select title from core.rule_filings where document_number = '2026-24660'"
    ) == [("Federal Sector Labor Arbitration, Corrected",)]
    assert run.errors == []


def test_a_failed_publication_window_is_retried(conn: Any, tmp_path: Path) -> None:
    """Finding 6: an incomplete publication window is persisted and retried."""
    seed_links(conn)
    files = source()
    client = FakeClient(files)
    day = date(2026, 12, 4)
    live_day = date(2026, 12, 10)
    failed_window = us_fr.list_url(day, live_day)
    client.fail[failed_window] = 500
    client.files[us_fr.list_url(date(2026, 12, 5), live_day)] = empty_page()
    run_fr(conn, tmp_path, client, live_day, "live", errors=True, live_window=True)
    assert rows(conn, "select count(*) from core.rule_filings") == [(0,)]
    client.fail.clear()
    client.files[failed_window] = fixture("fr-2026-12-04.json")
    next_day = date(2026, 12, 11)
    client.files[us_fr.list_url(date(2026, 12, 5), next_day)] = empty_page()
    client.requests.clear()
    run = run_fr(conn, tmp_path, client, next_day, "live", live_window=True)
    assert failed_window in client.requests
    assert rows(conn, "select document_number from core.rule_filings") == [("2026-24660",)]
    assert run.errors == []


def test_corrected_rin_refreshes_both_rulemakings(conn: Any, tmp_path: Path) -> None:
    """Finding 5: moving a filing to a new RIN refreshes the old rulemaking and removes it when
    empty."""
    seed_links(conn)
    client = FakeClient(source())
    dec4 = date(2026, 12, 4)
    dec22 = date(2026, 12, 22)
    run_fr(conn, tmp_path, client, dec4, "backfill")
    docs22 = fixture_docs(dec22)
    client.files[us_fr.list_url(dec22, dec22)] = listing_page(docs22)
    run_fr(conn, tmp_path, client, dec22, "backfill")
    assert rows(
        conn,
        "select r.key, r.filing_count, r.next_on from core.rulemakings r where r.key = '3076-AA32'",
    ) == [("3076-AA32", 2, date(2027, 1, 19))]

    docs22 = fixture_docs(dec22)
    for doc in docs22:
        if doc["document_number"] == "2026-25981":
            doc["regulation_id_numbers"] = ["9999-BB01"]
    client.files[us_fr.list_url(dec22, dec22)] = listing_page(docs22)
    run_fr(conn, tmp_path, client, dec22, "backfill")
    got = rows(
        conn,
        "select r.key, r.filing_count, r.next_on, f.document_number"
        " from core.rulemakings r join core.rule_filings f on f.rulemaking_id = r.id"
        " where r.key in ('3076-AA32', '9999-BB01') order by r.key",
    )
    assert got == [
        ("3076-AA32", 1, date(2027, 1, 4), "2026-24660"),
        ("9999-BB01", 1, date(2027, 1, 19), "2026-25981"),
    ]
    assert rows(conn, "select count(*) from core.rulemakings where key = '3076-AA32'") == [(1,)]


def test_a_corrected_identifier_splits_a_merged_rulemaking(conn: Any, tmp_path: Path) -> None:
    """Finding 5: removing the identifier that joined two groups recalculates membership."""
    seed_links(conn)
    client = FakeClient(source())
    dec4 = date(2026, 12, 4)
    dec22 = date(2026, 12, 22)
    a, b, c = "1111-AA11", "2222-BB22", "3333-CC33"
    doc4 = fixture_docs(dec4)[0]
    doc4["regulation_id_numbers"] = [a]
    client.files[us_fr.list_url(dec4, dec4)] = listing_page([doc4])
    run_fr(conn, tmp_path, client, dec4, "backfill")

    docs22 = fixture_docs(dec22)
    join = next(d for d in docs22 if d["document_number"] == "2026-25981")
    other = next(d for d in docs22 if d["document_number"] == "2026-26073")
    join["regulation_id_numbers"] = [a, b]
    other["regulation_id_numbers"] = [b]
    client.files[us_fr.list_url(dec22, dec22)] = listing_page([other, join])
    run_fr(conn, tmp_path, client, dec22, "backfill")
    assert rows(
        conn,
        "select array_agg(f.document_number order by f.document_number)"
        " from core.rule_filings f join core.rulemakings r on r.id = f.rulemaking_id"
        " where r.key = %s",
        a,
    ) == [(["2026-24660", "2026-25981", "2026-26073"],)]
    # A past event of a filing that the correction moves to another rulemaking.
    conn.cursor().execute(
        "insert into core.rule_events (jurisdiction_id, type, subject, dedupe_key, filing_id,"
        " rulemaking_id, occurred_on, payload, run_id)"
        " select f.jurisdiction_id, 'filing.published', f.document_number, 'published', f.id,"
        " f.rulemaking_id, f.published_on, '{}'::jsonb, (select max(id) from ingest.runs)"
        " from core.rule_filings f where f.document_number = '2026-26073'"
    )
    conn.commit()

    join["regulation_id_numbers"] = [c]
    client.files[us_fr.list_url(dec22, dec22)] = listing_page([other, join])
    run_fr(conn, tmp_path, client, dec22, "backfill")
    got = rows(
        conn,
        "select r.key, f.document_number from core.rule_filings f"
        " join core.rulemakings r on r.id = f.rulemaking_id"
        " where f.document_number in ('2026-24660', '2026-25981', '2026-26073') order by 1",
    )
    assert got == [
        (a, "2026-24660"),
        (b, "2026-26073"),
        (c, "2026-25981"),
    ]
    assert rows(
        conn,
        "select r.key from core.rule_events e join core.rulemakings r on r.id = e.rulemaking_id"
        " where e.subject = '2026-26073'",
    ) == [(b,)]


def _minimal_cfr_title(section_cite: str = "100.1") -> bytes:
    number = section_cite.removeprefix("100.")
    return (
        '<?xml version="1.0" encoding="UTF-8" ?>'
        "<DLPSTEXTCLASS><HEADER><FILEDESC><TITLESTMT><TITLE>Title 3: The President</TITLE>"
        '</TITLESTMT><PUBLICATIONSTMT><IDNO TYPE="title">3</IDNO></PUBLICATIONSTMT>'
        "</FILEDESC></HEADER><TEXT><BODY><ECFRBRWS>"
        '<DIV1 N="1" NODE="3:1" TYPE="TITLE"><HEAD>Title 3</HEAD>'
        '<DIV3 N="I" NODE="3:1.0.1" TYPE="CHAPTER"><HEAD>CHAPTER I</HEAD>'
        '<DIV5 N="100" NODE="3:1.0.1.1.1" TYPE="PART"><HEAD>PART 100</HEAD>'
        f'<DIV8 N="§ {section_cite}" NODE="x" TYPE="SECTION">'
        f"<HEAD>§ {section_cite} Test.</HEAD><P>Body {number}.</P></DIV8>"
        "</DIV5></DIV3></DIV1></ECFRBRWS></BODY></TEXT></DLPSTEXTCLASS>"
    ).encode()


def _touch_cfr_root(client: FakeClient, stamp: str = "23-Dec-2026 12:00") -> None:
    root = json.loads(client.files[us_cfr.ROOT])
    for item in root["files"]:
        if item.get("cfrTitle") == 3:
            item["formattedLastModifiedTime"] = stamp
    client.files[us_cfr.ROOT] = json.dumps(root).encode()


def _cfr_xml_url() -> str:
    return next(url for url, name in MANIFEST.items() if name == "cfr-title-3.xml")


def test_cfr_rejects_unavailable_empty_and_wrong_identity_titles(conn: Any, tmp_path: Path) -> None:
    """Finding 1: an unexpected, empty, or wrong-title XML cannot wipe a title or its stamp."""
    for bad in (
        b"<Error>Unavailable</Error>",
        b"<DLPSTEXTCLASS><ECFRBRWS><DIV1 TYPE='TITLE' NODE='3:1'/></ECFRBRWS></DLPSTEXTCLASS>",
        fixture("cfr-title-3.xml").replace(
            b'<IDNO TYPE="title">\n3</IDNO>', b'<IDNO TYPE="title">\n4</IDNO>'
        ),
    ):
        with pytest.raises(us_cfr.CfrParseError):
            list(us_cfr.iter_title(bad, 3))

    client = FakeClient(cfr_source())
    run_cfr(conn, tmp_path, client, "backfill")
    live = (
        "select count(*) from core.rule_nodes where code = 'cfr'"
        " and level = 'section' and removed_at is null"
    )
    assert rows(conn, live) == [(27,)]
    stamp_sql = "select source_stamp from core.rule_nodes where code = 'cfr' and cite = '3 CFR'"
    stamp = rows(conn, stamp_sql)

    _touch_cfr_root(client)
    client.files[_cfr_xml_url()] = b"<Error>Unavailable</Error>"
    run = run_cfr(conn, tmp_path, client, "live", errors=True)
    assert run.errors
    assert rows(conn, live) == [(27,)]
    assert rows(conn, stamp_sql) == stamp
    assert events(conn) == []

    client.files[_cfr_xml_url()] = _minimal_cfr_title("100.1")
    run = run_cfr(conn, tmp_path, client, "live", errors=True)
    assert run.errors
    assert rows(conn, live) == [(27,)]
    assert rows(conn, stamp_sql) == stamp
    assert events(conn) == []


def test_cfr_truncated_parse_publishes_no_partial_changes_or_events(
    conn: Any, tmp_path: Path
) -> None:
    """Finding 4: a title whose XML fails near EOF commits no earlier changes or events."""
    client = FakeClient(cfr_source())
    run_cfr(conn, tmp_path, client, "backfill")
    xml = fixture("cfr-title-3.xml")
    old = b"Employees of the Executive Office of the President are subject to"
    new = b"Employees of the Executive Office of the President shall be subject to"
    assert old in xml
    xml = xml.replace(old, new, 1)
    marker = xml.index(b"</ECFRBRWS>")
    client.files[_cfr_xml_url()] = xml[: marker - 500]
    _touch_cfr_root(client)
    run = run_cfr(conn, tmp_path, client, "live", errors=True)
    assert run.errors
    assert events(conn) == []
    body = rows(conn, "select body from core.rule_texts where cite = '3 CFR 100.1'")[0][0]
    assert "Employees of the Executive Office of the President are subject to" in body
    assert rows(
        conn,
        "select source_stamp from core.rule_nodes where code = 'cfr' and cite = '3 CFR'",
    ) == [("20-May-2024 17:04",)]


def test_cfr_removed_part_and_authority_refs_are_reconciled(conn: Any, tmp_path: Path) -> None:
    """Finding 13: removing a whole part also removes its sections, node, and authority rows."""
    client = FakeClient(cfr_source())
    run_cfr(conn, tmp_path, client, "backfill")
    xml = fixture("cfr-title-3.xml").decode()
    removed = re.sub(r'<DIV5 N="100".*?</DIV5>', "", xml, count=1, flags=re.S)
    assert removed != xml
    client.files[_cfr_xml_url()] = removed.encode()
    _touch_cfr_root(client)
    run_cfr(conn, tmp_path, client, "live")
    assert rows(
        conn,
        "select level, removed_at is not null from core.rule_nodes"
        " where code = 'cfr' and cite = '3 CFR part 100'",
    ) == [("chapter", True)]
    assert rows(
        conn,
        "select removed_at is not null from core.rule_nodes"
        " where code = 'cfr' and cite = '3 CFR 100.1'",
    ) == [(True,)]
    assert rows(
        conn,
        "select cite from core.rule_statute_refs where code = 'cfr' order by cite",
    ) == [("3 CFR part 101",), ("3 CFR part 102",)]
    assert rows(conn, "select section_count from core.rule_codes where code = 'cfr'") == [(26,)]
