"""Washington fiscal notes from OFM's fiscal note system (K-94, decision 0112), from recorded
fixtures only (AGENTS.md rule 14): the package list, the agency notes in five package PDFs,
backfill silence, idempotency, one event for a new package, history, removal, and a re-parse.

The fixtures in tests/fixtures/wa_ofm_fiscal were recorded once with
`python -m kestrel_ingest.fiscal.record`: the 2025-26 package list (the search's POST answer)
and the PDFs of packages 71639 (HB 1001), 76669 and 77398 (HB 2689, and a note on its proposed
substitute), 73811 (SB 5222), and 73576 (SB 5682).
"""

from __future__ import annotations

import gzip
import json
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fiscal import live, store
from kestrel_ingest.fiscal.listing import (
    FORM_TYPE,
    SEARCH_URL,
    SOURCE,
    _bill,
    biennium_of,
    parse_listing,
    pdf_url,
    search_body,
    search_ref,
    session_code,
    version_key,
)
from kestrel_ingest.fiscal.pdf import Word, _check, _table, parse_package
from kestrel_ingest.http import Response
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "wa_ofm_fiscal"
SRC = Path(__file__).parents[1] / "src" / "kestrel_ingest"
BIENNIUM = "2025-26"
WA = store.WA
PACKAGES = (71639, 76669, 77398, 73811, 73576)
BILLS = (("HB", 1001), ("HB", 2689), ("SB", 5222), ("SB", 5682))


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def rows() -> list[dict[str, Any]]:
    return list(json.loads(fixture(f"list-{BIENNIUM}.json.gz"))["data"])


def pdf(package_id: int) -> bytes:
    return fixture(f"package-{package_id}.pdf.gz")


# --- the list ---------------------------------------------------------------------------------


def test_the_manifest_names_the_real_requests() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    assert manifest[f"list-{BIENNIUM}.json.gz"] == {
        "url": SEARCH_URL,
        "body": search_body(BIENNIUM).decode(),
    }
    for package_id in PACKAGES:
        assert manifest[f"package-{package_id}.pdf.gz"] == {"url": pdf_url(package_id)}


def test_session_codes_and_bienniums() -> None:
    assert session_code("2025-26") == 69
    assert session_code("2027-28") == 70
    assert session_code("2001-02") == 57
    with pytest.raises(ValueError):
        session_code("2026-27")
    assert search_body("2025-26") == b"SessionYear=69&BillNumber=&BillTitle=&RequestType=bill"
    assert search_ref("2025-26").endswith(
        "/fnspublicsearch/dosearch#SessionYear=69&RequestType=bill"
    )
    assert biennium_of(date(2026, 11, 25)) == "2025-26"
    assert biennium_of(date(2027, 1, 1)) == "2027-28"
    assert live.bienniums(date(2026, 11, 25)) == ["2025-26"]
    assert live.bienniums(date(2027, 2, 1)) == ["2027-28", "2025-26"]
    assert live.bienniums(date(2027, 6, 1)) == ["2027-28"]


def test_every_listed_package_parses() -> None:
    body = json.dumps({"data": rows()}).encode()
    listing = parse_listing(body, BIENNIUM)
    assert listing.errors == []
    assert len(listing.packages) == 5728
    assert len({p.package_id for p in listing.packages}) == 5728


def test_package_rows() -> None:
    body = json.dumps({"data": rows()}).encode()
    by_id = {p.package_id: p for p in parse_listing(body, BIENNIUM).packages}
    hb1001 = by_id[71639]
    assert (hb1001.bill_type, hb1001.number, hb1001.version_key) == ("HB", 1001, "1001")
    assert (hb1001.status, hb1001.proposed, hb1001.amendment) == ("final", False, None)
    assert hb1001.title == "Fire protection projects"
    assert hb1001.published_on == date(2025, 1, 21)  # in Pacific time (rule 7)
    assert hb1001.url == "https://fnspublic.ofm.wa.gov/FNSPublicSearch/GetPDF?packageID=71639"
    proposed = by_id[77398]
    assert (proposed.bill_type, proposed.number, proposed.version_key) == ("HB", 2689, "2689-S")
    assert (proposed.proposed, proposed.amendment, proposed.status) == (True, "H-3601.2", "partial")
    assert proposed.published_on == date(2026, 3, 3)  # 03:01 UTC on March 4
    passed = by_id[77637]
    assert (passed.bill_type, passed.number, passed.version_key) == ("SB", 6355, "6355-S.PL")
    assert by_id[74096].version_key == "1385-S.E"  # ESHB 1385
    assert by_id[74219].version_key == "5284-S2.E"  # E2SSB 5284
    assert by_id[73990].version_key == "1788-S2"  # 2SHB 1788
    # A blank substitute notation on an SSB row: the label carries the mark.
    assert by_id[75792].version_key == "5574-S"  # SSB 5574
    assert by_id[76080].version_key == "5520-S"  # SSB 5520
    assert by_id[76745].version_key == "5520-S"


def test_a_blank_notation_takes_the_mark_from_the_label() -> None:
    def key(bill: str, sub: str = "", eng: str = "", qualifier: str = "") -> str:
        row = {
            "BillId": bill,
            "SustituteNotation": sub,
            "EngrossedNotation": eng,
            "Qualifier": qualifier,
        }
        return version_key(_bill(row), row)

    assert key("SSB 5574") == "5574-S"
    assert key("2SHB 1788") == "1788-S2"
    assert key("E2SSB 5284") == "5284-S2.E"
    assert key("2ESHB 1234") == "1234-S.E2"
    assert key("ESSB 6355", qualifier="PL") == "6355-S.PL"
    assert key("HB 1001") == "1001"
    by_label = {r["packageId"]: r for r in rows()}
    for package_id in (75792, 76080, 76745):
        assert not str(by_label[package_id].get("SustituteNotation") or "").strip()


def test_a_list_that_is_not_json_is_refused() -> None:
    from kestrel_ingest.fiscal.listing import ListingError

    with pytest.raises(ListingError):
        parse_listing(b"<html>error</html>", BIENNIUM)
    with pytest.raises(ListingError):
        parse_listing(b'{"rows": []}', BIENNIUM)
    bad = parse_listing(
        json.dumps({"data": [{"packageId": 1, "BillId": "XYZ"}]}).encode(), BIENNIUM
    )
    assert bad.packages == [] and bad.errors[0][0] == "1"


# --- the PDFs ---------------------------------------------------------------------------------


def amounts(package_id: int) -> dict[tuple[int, str], Any]:
    notes = parse_package(pdf(package_id))
    assert notes.problem is None
    return {(n.page, n.agency): n for n in notes.notes}


def test_state_agency_notes() -> None:
    notes = amounts(71639)
    assert list(notes) == [
        (3, "Department of Commerce"),
        (9, "Office of Financial Management"),
        (12, "Local Government"),
    ]
    commerce = notes[(3, "Department of Commerce")]
    assert (commerce.agency_code, commerce.form, commerce.parse_status) == (
        "103",
        "state",
        "parsed",
    )
    assert commerce.impact == "estimated"
    assert commerce.amounts == {
        "2025-27": {"General Fund-State 001-1": 251141},
        "2027-29": {"General Fund-State 001-1": 131836},
        "2029-31": {"General Fund-State 001-1": 127836},
    }
    ofm = notes[(9, "Office of Financial Management")]
    assert (ofm.impact, ofm.amounts, ofm.parse_status) == ("none", {}, "parsed")
    local = notes[(12, "Local Government")]
    assert (local.form, local.local_impact, local.impact) == ("local", True, "indeterminate")


def test_negative_amounts_and_two_accounts() -> None:
    dcyf = amounts(77398)[(9, "Department of Children, Youth, and Families")]
    assert dcyf.parse_status == "parsed"
    assert dcyf.fte == Decimal("9.7")
    assert dcyf.amounts["2025-27"] == {
        "General Fund-State 001-1": -93741000,
        "General Fund-Federal 001-2": -9046000,
    }
    assert dcyf.amounts["2029-31"] == {
        "General Fund-State 001-1": -462234000,
        "General Fund-Federal 001-2": 86000,
    }


def test_an_indeterminate_note() -> None:
    (note,) = parse_package(pdf(76669)).notes
    assert (note.agency_code, note.impact, note.amounts, note.parse_status) == (
        "307",
        "indeterminate",
        {},
        "parsed",
    )


def test_the_courts_note_reads_only_the_state_table() -> None:
    notes = amounts(73811)
    courts = notes[(3, "Administrative Office of the Courts")]
    assert (courts.form, courts.agency_code, courts.parse_status) == ("judicial", "055", "parsed")
    assert courts.amounts == {
        "2025-27": {"General Fund-State 001-1": 3910732},
        "2027-29": {"General Fund-State 001-1": 3903732},
        "2029-31": {"General Fund-State 001-1": 3903732},
    }
    assert courts.local_impact is False  # the county and city tables are empty
    ag = notes[(6, "Office of Attorney General")]
    assert ag.fte == Decimal("1.3")
    assert ag.amounts["2025-27"] == {"General Fund-State 001-1": 585000}
    # A local government note that prints amounts is not read: "Not parsed" with its link.
    local = notes[(16, "Local Government")]
    assert (local.parse_status, local.local_impact) == ("needs_review", True)


def test_a_wrapped_account_name_stays_with_its_own_row() -> None:
    # Package 73576, page 3: "Account-State 553-1" sits under its amounts.
    jlarc = amounts(73576)[(3, "Joint Legislative Audit and Review Committee")]
    assert jlarc.amounts["2025-27"] == {
        "Performance Audits of Government Account-State 553-1": 15100
    }


def _line(y: float, *cells: tuple[float, str]) -> list[Word]:
    return [Word(x1 - 5 * len(text), x1, y, text) for x1, text in cells]


def test_a_wrapped_account_name_before_another_account() -> None:
    # The 73576 layout, with a second account after the wrapped one: the continuation joins
    # the account above it, not the one below.
    cols = (300.0, 360.0, 420.0, 480.0, 540.0)
    head = _line(
        700,
        (60, "Account"),
        (290, "FY"),
        (300, "2026"),
        (350, "FY"),
        (360, "2027"),
        (420, "2025-27"),
        (480, "2027-29"),
        (540, "2029-31"),
    )

    def nums(y: float, label: str, *vals: str) -> list[Word]:
        return _line(y, (40 + 5 * len(label), label), *zip(cols, vals, strict=True))

    lines = [
        head,
        nums(
            688, "Performance Audits of Government", "10,000", "5,100", "15,100", "49,100", "8,800"
        ),
        _line(676, (115, "Account-State 553-1")),
        nums(664, "General Fund-State 001-1", "1,000", "1,000", "2,000", "2,000", "2,000"),
        nums(652, "Total $", "11,000", "6,100", "17,100", "51,100", "10,800"),
    ]
    table = _table(lines)
    assert table is not None and _check(table) == []
    assert [(name, vals["2025-27"]) for name, vals in table.rows] == [
        ("Performance Audits of Government Account-State 553-1", Decimal(15100)),
        ("General Fund-State 001-1", Decimal(2000)),
    ]


def test_a_department_of_revenue_note() -> None:
    dor = amounts(73576)[(6, "Department of Revenue")]
    assert (dor.form, dor.agency_code, dor.parse_status) == ("revenue", "140", "parsed")
    assert dor.fte == Decimal("0.2")
    assert dor.amounts["2025-27"] == {"GF-STATE-State 001-1": 59800}


def test_a_broken_pdf_fails() -> None:
    notes = parse_package(b"not a pdf")
    assert notes.notes == [] and notes.problem
    assert store.package_status(notes) == "failed"
    assert store.package_status(parse_package(pdf(71639))) == "parsed"
    assert store.package_status(parse_package(pdf(73811))) == "needs_review"


def test_the_alert_says_what_was_published() -> None:
    if EventLine is None or describe is None:
        pytest.skip("open-core mode")
    tz = ZoneInfo("America/Los_Angeles")

    def say(payload: dict[str, Any]) -> str:
        line = EventLine(1, "fiscal_note.added", payload, None, datetime.now(UTC), None)
        return describe(line, "wa", tz)

    assert say({"status": "final"}) == "Final fiscal note published"
    assert say({"status": "partial", "proposed": True, "amendment": "H-3601.2"}) == (
        "Partial fiscal note published on a proposed substitute"
    )
    assert say({"status": "revised", "amendment": "AMH CS H2077.1"}) == (
        "Revised fiscal note published on amendment AMH CS H2077.1"
    )


def test_only_the_fiscal_store_writes_the_fiscal_tables() -> None:
    write = re.compile(
        r"\b(?:insert\s+into|update|delete\s+from)\s+core\.(fiscal_note_packages|fiscal_notes)\b",
        re.I,
    )
    found = {
        p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if write.search(p.read_text())
    }
    assert found == {"fiscal/store.py"}


# --- the runner, against a scratch database ---------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    """A scratch copy of the migrated database, as kestrel_normalizer (rule 2)."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        seed(c)
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def raw_store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(one(conn, sql, *args))


def fetch(conn: Any, sql: str, *args: Any) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [list(r) for r in cur.fetchall()]
    conn.commit()
    return out


def seed(conn: Any) -> None:
    ensure_state(conn, "wa")
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-wslws', %s, 'backfill', 'succeeded', 't') returning id",
        WA,
    )
    session = one(
        conn,
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025-2026', '2025-2026 Regular Session', 'biennium', true) returning id",
        WA,
    )
    for bill_type, number in BILLS:
        bill = one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at, last_run_id)"
            " values (%s, %s, %s, %s, %s, 'A bill', 'introduced', %s, now(), %s) returning id",
            WA,
            session,
            bill_type,
            number,
            f"{bill_type} {number}",
            f"{bill_type}{number}".encode(),
            run_id,
        )
        one(
            conn,
            "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal,"
            " url) values (%s, %s, 'Original', 1, 'https://lawfilesext.leg.wa.gov/') returning id",
            bill,
            str(number),
        )


class Site:
    """Answers the recorded list (kept to `packages`) and PDFs; anything else is a 404."""

    def __init__(self, packages: tuple[int, ...] = PACKAGES) -> None:
        self.packages = packages
        self.calls: list[str] = []

    def post(self, url: str, body: bytes, content_type: str) -> Response:
        self.calls.append(url)
        if (url, body, content_type) == (SEARCH_URL, search_body(BIENNIUM), FORM_TYPE):
            kept = [r for r in rows() if r["packageId"] in self.packages]
            return Response(url, 200, "application/json", json.dumps({"data": kept}).encode())
        return Response(url, 404, "text/html", b"not found")

    def get(self, url: str) -> Response:
        self.calls.append(url)
        m = re.fullmatch(r".*packageID=(\d+)", url)
        if m and (FIXTURES / f"package-{m[1]}.pdf.gz").exists():
            return Response(url, 200, "application/pdf", pdf(int(m[1])))
        return Response(url, 404, "text/html", b"not found")


def run(conn: Any, raw_store: DirStore, site: Site, day: date, **kw: Any) -> Any:
    return live.run_biennium(conn, site, raw_store, BIENNIUM, day=day, **kw)


def events(conn: Any) -> int:
    return count(conn, "select count(*) from core.event_keys where type = 'fiscal_note.added'")


def test_the_first_read_is_a_silent_backfill(conn: Any, raw_store: DirStore) -> None:
    site = Site()
    first = run(conn, raw_store, site, date(2026, 3, 2))
    assert first.kind == "backfill"
    assert first.errors == []
    assert first.counts["listed"] == 5 and first.counts["added"] == 5
    assert first.counts["pdf_fetched"] == 5
    assert events(conn) == 0  # rule 5
    assert count(conn, "select count(*) from ingest.jobs where kind = 'match_event'") == 0
    # Every payload was stored with its raw_objects row (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 6
    assert count(conn, "select count(*) from core.fiscal_notes") == 14
    statuses = dict(fetch(conn, "select package_id, parse_status from core.fiscal_note_packages"))
    assert statuses == {
        71639: "parsed",
        76669: "parsed",
        77398: "parsed",
        73811: "needs_review",
        73576: "parsed",
    }
    cur = conn.cursor()
    cur.execute(
        "select n.amounts, n.fte, n.source_url, n.form, n.impact, n.agency_code, b.identifier,"
        " n.version_id is not null from core.fiscal_notes n join core.bills b on b.id = n.bill_id"
        " where n.package_id = 77398 and n.page = 9"
    )
    got = cur.fetchone()
    assert (json.loads(got[0]) if isinstance(got[0], str) else got[0])["2025-27"] == {
        "General Fund-State 001-1": -93741000,
        "General Fund-Federal 001-2": -9046000,
    }
    assert Decimal(str(got[1])) == Decimal("9.70")
    assert got[2] == pdf_url(77398) + "#page=9"
    assert got[3:] == ["state", "estimated", "307", "HB 2689", False]  # a proposed substitute
    # The original HB 2689 note links to its version.
    assert (
        count(
            conn,
            "select count(*) from core.fiscal_note_packages where package_id = 76669"
            " and version_id is not null",
        )
        == 1
    )
    assert one(conn, "select cursor from ingest.cursors where adapter = %s", SOURCE) in (
        {"bienniums": {BIENNIUM: {"first_read_on": "2026-03-02"}}},
        json.dumps({"bienniums": {BIENNIUM: {"first_read_on": "2026-03-02"}}}),
    )


def test_a_second_read_of_the_same_list_writes_nothing(conn: Any, raw_store: DirStore) -> None:
    run(conn, raw_store, Site(), date(2026, 3, 2))
    before = fetch(
        conn, "select package_id, changed_at, parsed_at from core.fiscal_note_packages order by 1"
    )
    notes = count(conn, "select count(*) from core.fiscal_notes")
    site = Site()
    second = run(conn, raw_store, site, date(2026, 3, 4))
    assert second.kind == "live"
    assert second.counts["unchanged"] == 5 and second.counts["added"] == 0
    assert site.calls == [SEARCH_URL]  # every PDF was read already
    assert events(conn) == 0
    after = fetch(
        conn, "select package_id, changed_at, parsed_at from core.fiscal_note_packages order by 1"
    )
    assert after == before
    assert count(conn, "select count(*) from core.fiscal_notes") == notes


def test_a_new_package_on_a_later_read_records_one_event(conn: Any, raw_store: DirStore) -> None:
    without = tuple(p for p in PACKAGES if p != 77398)
    run(conn, raw_store, Site(without), date(2026, 3, 2))
    assert events(conn) == 0
    later = run(conn, raw_store, Site(), date(2026, 3, 4))
    assert later.counts["added"] == 1 and later.counts["events"] == 1
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key, b.identifier, e.occurred_on, e.payload from core.event_keys k"
        " join core.bills b on b.id = k.bill_id join core.bill_events e on e.event_id = k.id"
        " where k.type = 'fiscal_note.added'"
    )
    key, bill, on, payload = cur.fetchone()
    payload = json.loads(payload) if isinstance(payload, str) else payload
    assert (key, bill, on) == ("ofm-fiscal-note:77398", "HB 2689", date(2026, 3, 3))
    assert payload["status"] == "partial" and payload["proposed"] is True
    assert payload["url"] == pdf_url(77398)
    assert count(conn, "select count(*) from ingest.jobs where kind = 'match_event'") == 1
    # The same list again: no second event.
    run(conn, raw_store, Site(), date(2026, 3, 5))
    assert events(conn) == 1


def test_a_package_found_late_is_history(conn: Any, raw_store: DirStore) -> None:
    without = tuple(p for p in PACKAGES if p != 77398)
    run(conn, raw_store, Site(without), date(2026, 3, 2))
    later = run(conn, raw_store, Site(), date(2026, 11, 25))  # published March 3
    assert later.counts["added"] == 1 and later.counts["history"] == 1
    assert events(conn) == 0


def test_a_package_that_leaves_the_list_is_marked_removed(conn: Any, raw_store: DirStore) -> None:
    run(conn, raw_store, Site(), date(2026, 3, 2))
    run(conn, raw_store, Site(tuple(p for p in PACKAGES if p != 71639)), date(2026, 3, 4))
    assert one(
        conn,
        "select removed_at is not null from core.fiscal_note_packages where package_id = 71639",
    )
    back = run(conn, raw_store, Site(), date(2026, 3, 5))
    assert back.counts["changed"] == 1 and events(conn) == 0
    assert not one(
        conn,
        "select removed_at is not null from core.fiscal_note_packages where package_id = 71639",
    )


def test_a_missing_pdf_shows_as_failed(conn: Any, raw_store: DirStore) -> None:
    site = Site()
    site.get = lambda url: Response(url, 404, "text/html", b"gone")  # type: ignore[method-assign]
    first = run(conn, raw_store, site, date(2026, 3, 2))
    assert first.counts["pdf_failed"] == 5
    assert (
        count(conn, "select count(*) from core.fiscal_note_packages where parse_status = 'failed'")
        == 5
    )
    assert count(conn, "select count(*) from core.fiscal_notes") == 0


def test_the_pdf_limit_leaves_the_rest_due(conn: Any, raw_store: DirStore) -> None:
    first = run(conn, raw_store, Site(), date(2026, 3, 2), pdf_limit=2)
    assert first.counts["pdf_fetched"] == 2
    assert (
        count(conn, "select count(*) from core.fiscal_note_packages where parse_status = 'pending'")
        == 3
    )
    run(conn, raw_store, Site(), date(2026, 3, 3))
    assert (
        count(conn, "select count(*) from core.fiscal_note_packages where parse_status = 'pending'")
        == 0
    )


def test_a_reparse_reads_stored_pdfs_and_writes_nothing_new(conn: Any, raw_store: DirStore) -> None:
    from kestrel_ingest.backfill.runs import Run

    run(conn, raw_store, Site(), date(2026, 3, 2))
    ids = fetch(conn, "select id from core.fiscal_notes order by id")
    again = Run(conn, SOURCE, "live", WA)
    live.reparse(conn, again, raw_store, 10)
    again.finish()
    conn.commit()
    assert again.errors == []
    assert again.counts["pdf_parsed"] == 4 and again.counts["pdf_needs_review"] == 1
    assert fetch(conn, "select id from core.fiscal_notes order by id") == ids
