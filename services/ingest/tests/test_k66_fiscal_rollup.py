"""K-66 fiscal roll-up (spec section 18, B5; decision 0248): fixture notes sum to the expected
totals, notes that did not parse are counted on their own line and never as zero, and each total
lists the notes behind it.

The session totals come from the recorded OFM fixtures (tests/fixtures/wa_ofm_fiscal, K-94): the
expected figures below were added up by hand from the agency notes in those five PDFs. The
workspace, list, and client roll-ups use the K-16 seed with notes written as the superuser.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from k16_seed import Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.fiscal import rollup
from kestrel_ingest.fiscal.rollup import BillFiscal, Note, Package, roll_up

try:
    from kestrel_ingest.insights.compute import compute_all
except ModuleNotFoundError:
    compute_all = None  # type: ignore[assignment]
from test_wa_ofm_fiscal import Site, conn, fetch, raw_store, run  # noqa: F401  (fixtures)

SRC = Path(__file__).parents[1] / "src" / "kestrel_ingest"


def note(pkg: int, page: int, agency: str, amounts: dict[str, dict[str, int]], **kw: Any) -> Note:
    return Note(
        pkg, page, agency, amounts, kw.get("status", "parsed"), kw.get("impact", "estimated")
    )


def by(lines: list[dict[str, Any]], line: str, biennium: str = "", label: str = "") -> Any:
    found = [x for x in lines if (x["line"], x["biennium"], x["label"]) == (line, biennium, label)]
    return found[0] if found else None


# --- the rules, on plain values ---------------------------------------------------------------


def test_parsed_notes_sum_by_biennium_fund_and_agency() -> None:
    a = BillFiscal(
        "a",
        True,
        Package(1, "parsed"),
        (
            note(1, 3, "Commerce", {"2025-27": {"General Fund-State 001-1": 100, "Other 02": 5}}),
            note(1, 7, "OFM", {"2025-27": {"General Fund-State  001-1": 20}}),
        ),
    )
    b = BillFiscal(
        "b", True, Package(2, "parsed"), (note(2, 2, "Commerce", {"2027-29": {"Other 02": 7}}),)
    )
    lines = roll_up([a, b, a])  # a bill listed twice counts once
    assert by(lines, "total", "2025-27")["amount"] == 125
    assert by(lines, "total", "2025-27")["notes"] == ["1:3", "1:7"]
    assert by(lines, "total", "2027-29")["amount"] == 7
    assert by(lines, "fund", "2025-27", "General Fund-State 001-1")["amount"] == 120
    assert by(lines, "agency", "2025-27", "Commerce")["amount"] == 105
    assert by(lines, "agency", "2025-27", "Commerce")["bill_ids"] == ["a"]
    # Bienniums in order; each one's total first.
    assert [(x["line"], x["biennium"]) for x in lines][0] == ("total", "2025-27")


def test_a_note_that_did_not_parse_is_its_own_line_and_never_zero() -> None:
    bills = [
        BillFiscal(
            "a",
            True,
            Package(1, "needs_review"),
            (
                note(1, 3, "Courts", {"2025-27": {"GF-S": 50}}),
                note(1, 9, "Local Government", {}, status="needs_review"),
            ),
        ),
        BillFiscal("b", True, Package(2, "pending")),
        BillFiscal("c", True, Package(3, "failed"), (note(3, 1, "X", {}, status="failed"),)),
    ]
    lines = roll_up(bills)
    unparsed = by(lines, "not_parsed")
    assert unparsed["bill_ids"] == ["a", "b", "c"]
    assert unparsed["notes"] == ["1:9", "2", "3:1"]
    assert unparsed["amount"] is None  # a count, never a zero
    # Only the note that parsed is in the total.
    assert by(lines, "total", "2025-27")["amount"] == 50
    assert by(lines, "total", "2025-27")["notes"] == ["1:3"]


def test_indeterminate_no_impact_no_note_and_other_states() -> None:
    bills = [
        BillFiscal(
            "a", True, Package(1, "parsed"), (note(1, 3, "DCYF", {}, impact="indeterminate"),)
        ),
        BillFiscal("b", True, Package(2, "parsed"), (note(2, 3, "OFM", {}, impact="none"),)),
        BillFiscal("c", True),
        BillFiscal("d", False),
    ]
    lines = roll_up(bills)
    assert by(lines, "indeterminate")["notes"] == ["1:3"]
    assert by(lines, "indeterminate")["amount"] is None
    assert by(lines, "no_impact")["bill_ids"] == ["b"]
    assert by(lines, "no_note")["bill_ids"] == ["c"]
    assert by(lines, "outside")["bill_ids"] == ["d"]
    assert not [x for x in lines if x["line"] == "total"]


def test_only_the_rollup_writes_the_rollup_table() -> None:
    write = re.compile(r"\b(?:insert\s+into|update|delete\s+from)\s+core\.fiscal_rollups\b", re.I)
    found = {
        p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if write.search(p.read_text())
    }
    assert found == {"fiscal/rollup.py"}


# --- a session, from the recorded OFM fixtures --------------------------------------------------


def stored(c: Any) -> list[dict[str, Any]]:
    rows = fetch(
        c,
        "select r.line, r.biennium, r.label, r.amount, r.notes, r.note_count, r.bill_count,"
        " array(select b.identifier from core.bills b where b.id = any(r.bill_ids)"
        " order by b.identifier) from core.fiscal_rollups r",
    )
    return [
        {
            "line": r[0],
            "biennium": r[1],
            "label": r[2],
            "amount": r[3],
            "notes": list(r[4]),
            "note_count": r[5],
            "bill_count": r[6],
            "bills": list(r[7]),
        }
        for r in rows
    ]


def test_fixture_notes_sum_to_the_expected_session_totals(conn: Any, raw_store: Any) -> None:  # noqa: F811
    run(conn, raw_store, Site(), date(2026, 3, 2))
    assert rollup.write_sessions(conn, datetime(2026, 3, 2, 20, tzinfo=UTC)) > 0
    lines = stored(conn)

    # Counted: 71639 (HB 1001), 73576 (SB 5682), 73811 (SB 5222), 76669 (HB 2689). Package 77398
    # is a proposed substitute of HB 2689, so its -93,741,000 is left out.
    total = {x["biennium"]: x for x in lines if x["line"] == "total"}
    assert {b: x["amount"] for b, x in total.items()} == {
        # 251,141 + 15,100 + 59,800 + 3,910,732 + 585,000 + 504,366
        "2025-27": 5_326_139,
        # 131,836 + 49,100 + 49,400 + 3,903,732 + 72,000 + 68,207
        "2027-29": 4_274_275,
        # 127,836 + 8,800 + 49,400 + 3,903,732 + 72,000 + 0
        "2029-31": 4_161_768,
    }
    # Each total names its notes ("<package>:<page>") and bills.
    assert total["2025-27"]["notes"] == [
        "71639:3",
        "73576:3",
        "73576:6",
        "73811:3",
        "73811:6",
        "73811:11",
    ]
    assert total["2025-27"]["note_count"] == 6
    assert total["2025-27"]["bills"] == ["HB 1001", "SB 5222", "SB 5682"]

    fund = by(lines, "fund", "2025-27", "General Fund-State 001-1")
    assert fund["amount"] == 251_141 + 3_910_732 + 585_000 + 504_366
    assert by(lines, "fund", "2025-27", "GF-STATE-State 001-1")["amount"] == 59_800  # as printed
    commerce = by(lines, "agency", "2025-27", "Department of Commerce")
    assert commerce["amount"] == 251_141 + 504_366
    assert commerce["bills"] == ["HB 1001", "SB 5222"]

    # SB 5222's local government note did not add up: its own line, with no amount.
    unparsed = by(lines, "not_parsed")
    assert unparsed["notes"] == ["73811:16"]
    assert unparsed["bills"] == ["SB 5222"]
    assert unparsed["amount"] is None
    indeterminate = by(lines, "indeterminate")
    assert indeterminate["notes"] == ["71639:12", "76669:3"]
    assert indeterminate["bills"] == ["HB 1001", "HB 2689"]
    assert by(lines, "no_impact")["notes"] == ["71639:9", "73576:10"]
    assert by(lines, "no_note") is None  # every seeded bill has a package

    # Every note a line names is a stored note.
    refs = {f"{p}:{g}" for p, g in fetch(conn, "select package_id, page from core.fiscal_notes")}
    assert {r for x in lines for r in x["notes"]} <= refs


def test_a_second_roll_up_of_the_same_notes_writes_nothing(conn: Any, raw_store: Any) -> None:  # noqa: F811
    run(conn, raw_store, Site(), date(2026, 3, 2))
    first = datetime(2026, 3, 2, 20, tzinfo=UTC)
    assert rollup.write_sessions(conn, first) > 0
    assert rollup.write_sessions(conn, datetime(2026, 3, 3, 20, tzinfo=UTC)) == 0
    assert fetch(conn, "select distinct computed_at from core.fiscal_rollups") == [[first]]


# --- a workspace, its lists, and its clients --------------------------------------------------


@pytest.fixture
def data(scratch: str) -> Iterator[Seed]:  # noqa: F811
    s = seed(scratch, n=6)
    try:
        yield s
    finally:
        s.conn.close()


def package(s: Seed, pkg: int, bill: str, on: str, *, status: str = "parsed", **kw: Any) -> None:
    s.conn.cursor().execute(
        "insert into core.fiscal_note_packages (package_id, bill_id, version_key, proposed,"
        " amendment, status, title, published_on, source_url, content_hash, changed_at,"
        " parse_status) values (%s, %s, '1000', %s, %s, 'final', 't', %s, %s, '\\x00', now(), %s)",
        (pkg, bill, kw.get("proposed", False), kw.get("amendment"), on,
         f"https://fnspublic.ofm.wa.gov/FNSPublicSearch/GetPDF?packageID={pkg}", status),
    )  # fmt: skip


def agency_note(
    s: Seed, pkg: int, page: int, bill: str, amount: int, status: str = "parsed"
) -> None:
    s.conn.cursor().execute(
        "insert into core.fiscal_notes (bill_id, agency, published_on, amounts, source_url,"
        " parse_status, package_id, page, impact) values (%s, 'Department of Commerce',"
        " '2026-02-01', %s::jsonb, 'https://fnspublic.ofm.wa.gov/', %s, %s, %s, 'estimated')",
        (bill, json.dumps({"2025-27": {"General Fund-State 001-1": amount}} if status == "parsed"
                          else {}), status, pkg, page),
    )  # fmt: skip


def fiscal(s: Seed, client: str | None) -> list[dict[str, Any]]:
    cur = s.conn.cursor()
    cur.execute(
        "select rows from app.ws_panels where workspace_id = %s and client_id is not distinct"
        " from %s and panel = 'fiscal'",
        (s.workspace, client),
    )
    v = cur.fetchone()[0]
    return json.loads(v) if isinstance(v, str) else v


def scope(rows: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return next(r for r in rows if r["scope"] == name)["lines"]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "packages/schema/drizzle").exists(),
    reason="open-core mode: requires app schema",
)
def test_workspace_list_and_client_roll_ups(data: Seed, scratch: str) -> None:  # noqa: F811
    if compute_all is None:
        pytest.skip("open-core mode")
    b = data.bills  # even bills are Acme Timber's, odd ones Basin Growers' (k16_seed)
    package(data, 1, b[0], "2026-01-10")
    agency_note(data, 1, 3, b[0], 999)  # an older estimate of b[0]: not counted
    package(data, 2, b[0], "2026-02-10")
    agency_note(data, 2, 3, b[0], 1_000)
    package(data, 3, b[0], "2026-03-01", amendment="AMH APP H1.1")  # an amendment: not counted
    agency_note(data, 3, 3, b[0], 50)
    package(data, 4, b[1], "2026-02-10", status="needs_review")
    agency_note(data, 4, 2, b[1], 0, status="needs_review")
    package(data, 5, b[2], "2026-02-10", status="pending")
    package(data, 6, b[3], "2026-02-10")
    agency_note(data, 6, 4, b[3], 250)

    worker = connect(scratch, "kestrel_ingest")
    try:
        totals = compute_all(worker, datetime.now(UTC))
    finally:
        worker.close()
    assert totals["fiscal_panels"] == 3  # the workspace, and each of two clients

    whole = fiscal(data, None)
    lines = scope(whole, "workspace")
    assert by(lines, "total", "2025-27")["amount"] == 1_250
    assert by(lines, "total", "2025-27")["notes"] == ["2:3", "6:4"]
    unparsed = by(lines, "not_parsed")
    assert unparsed["bill_ids"] == sorted([b[1], b[2]]) and unparsed["notes"] == ["4:2", "5"]
    assert by(lines, "no_note")["bill_ids"] == sorted(b[4:6])
    lists = [r for r in whole if r["scope"] == "list"]
    assert [(r["list_id"], r["name"]) for r in lists] == [(data.watchlist, "Session bills")]
    assert lists[0]["lines"] == lines

    acme = fiscal(data, data.client)
    assert by(scope(acme, "client"), "total", "2025-27")["amount"] == 1_000
    assert by(scope(acme, "client"), "not_parsed")["bill_ids"] == [b[2]]
    assert scope(acme, "client_lists") == scope(acme, "client")
    basin = fiscal(data, data.other_client)
    assert by(scope(basin, "client"), "total", "2025-27")["amount"] == 250
    assert by(scope(basin, "client"), "not_parsed")["notes"] == ["4:2"]

    # A client guest reads their client's row only (row-level security, rule 15).
    guest = data.user("Guest")
    data.member(guest, "guest", data.client)
    web = connect(scratch, "kestrel_web")
    try:
        cur = web.cursor()
        cur.execute("select set_config('app.user_id', %s, true)", (guest,))
        cur.execute(
            "select client_id from app.ws_panels where workspace_id = %s and panel = 'fiscal'",
            (data.workspace,),
        )
        assert [str(r[0]) for r in cur.fetchall()] == [data.client]
        web.rollback()
    finally:
        web.close()
