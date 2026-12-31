"""K-224 (decision 0301): fiscal notes from Texas, Utah, Wyoming, and Maine, from recorded
fixtures only (AGENTS.md rule 14).

The fixtures in tests/fixtures/state_fiscal were recorded once with
`python -m kestrel_ingest.fiscal.state_record services/ingest/tests/fixtures/state_fiscal`.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fiscal import states_live
from kestrel_ingest.fiscal.html_tables import money
from kestrel_ingest.fiscal.rollup import load, roll_up
from kestrel_ingest.fiscal.state_notes import parse_me, parse_tx, parse_ut, parse_wy
from kestrel_ingest.http import Response
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "state_fiscal"
MANIFEST: dict[str, dict[str, Any]] = json.loads((FIXTURES / "manifest.json").read_text())
BY_URL = {v["url"]: (name, int(v["status"])) for name, v in MANIFEST.items()}


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def wy_html(name: str) -> str:
    return str(json.loads(body(name))["fiscalNoteHTML"])


# --- parsing ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cell", "value"),
    [
        ("$12,000", 12000),
        ("($9,900)", -9900),
        ("$(38,900)", -38900),
        ("-", 0),
        ("", 0),
        ("1,234", 1234),
        ("See below", None),
        ("($12", None),
    ],
)
def test_money(cell: str, value: int | None) -> None:
    assert money(cell) == value


def test_texas_note_flips_savings_cost_and_reads_fte() -> None:
    note = parse_tx(body("tx-hb00002e.htm.gz"), "E")
    assert note.version == "Engrossed"
    assert note.published_on is not None and note.published_on.isoformat() == "2025-05-14"
    (n,) = note.notes.notes
    assert n.agency == "Legislative Budget Board"
    assert (n.parse_status, n.impact) == ("parsed", "estimated")
    # "($75,567,163)" under "Probable Savings/(Cost)" is a cost: positive (decision 0301).
    assert n.amounts["FY 2026"]["General Revenue Fund 1"] == 75567163
    assert set(n.amounts) == {f"FY {y}" for y in range(2026, 2031)}
    assert n.fte == Decimal("27.0")
    # No revenue column is read as a cost.
    assert not any("Revenue Gain" in f for funds in n.amounts.values() for f in funds)


def test_texas_version_comes_from_the_in_re_line() -> None:
    assert parse_tx(body("tx-hb00002a.htm.gz"), "A").version == "Passed 2nd House"


def test_utah_note_adds_up_to_its_total() -> None:
    note = parse_ut(body("ut-2025-HB30.html.gz"))
    assert note.published_on is not None and note.published_on.isoformat() == "2025-01-10"
    (n,) = note.notes.notes
    assert n.parse_status == "parsed" and n.impact == "estimated"
    assert n.amounts["FY 2026"] == {"General Fund": 38900, "General Fund, One-time": 0}
    big = parse_ut(body("ut-2026-HB1.html.gz")).notes.notes[0]
    assert big.parse_status == "parsed"
    assert sum(big.amounts["FY 2027"].values()) == 9830412700  # "Total Expenditures"


def test_utah_total_mismatch_is_needs_review() -> None:
    html = body("ut-2025-HB30.html.gz").replace(b"$38,900</td>", b"$38,901</td>", 1)
    n = parse_ut(html).notes.notes[0]
    assert n.parse_status == "needs_review" and n.amounts == {}
    assert any("add up" in p for p in n.problems)


def test_wyoming_notes() -> None:
    cost = parse_wy(wy_html("wy-2025-HB2.json.gz"))
    assert cost.version == "25LSO-0057, 1.0" and cost.published_on is None
    assert cost.notes.notes[0].amounts["FY 2026"] == {"GAME & FISH FUND": 4876}
    # Only the expenditure table counts, not the series table or the revenue table.
    school = parse_wy(wy_html("wy-2025-HB18.json.gz")).notes.notes[0]
    assert school.amounts["FY 2027"] == {"PUBLIC SCHOOL FOUNDATION PROGRAM ACCOUNT": 274500}
    assert parse_wy(wy_html("wy-2025-HB3.json.gz")).notes.notes[0].impact == "indeterminate"
    assert parse_wy(wy_html("wy-2025-HB6.json.gz")).notes.notes[0].impact == "none"
    revenue = parse_wy(wy_html("wy-2025-HB4.json.gz")).notes.notes[0]
    assert revenue.parse_status == "needs_review"  # revenue only: never shown as zero cost


def test_maine_notes() -> None:
    note = parse_me(body("me-132-fn144902.htm.gz"))
    assert note.version.startswith("Bill as Amended by Committee Amendment")
    n = note.notes.notes[0]
    assert n.parse_status == "parsed" and n.amounts["FY 2025-26"] == {"General Fund": 12000}
    assert n.amounts["FY 2026-27"] == {"General Fund": 0}
    # A study cost in prose only: a person reads it, it is never zero.
    prose = parse_me(body("me-132-fn013202.htm.gz")).notes.notes[0]
    assert prose.parse_status == "needs_review"


def test_maine_page_links_its_html_notes() -> None:
    url = states_live.me_url("132", 1449)
    links = states_live.me_note_links(body("me-132-ld1449.html.gz"), url)
    assert [k for k, _ in links] == ["FN144902", "FN144903"]
    assert links[0][1].endswith("/legis/bills/bills_132nd/fiscalnotes/FN144902.htm")


# --- the runner, against a scratch database ---------------------------------------------------

BILLS = {
    "tx": ("89R", [("HB", 2)]),
    "ut": ("2025", [("HB", 30), ("HB", 9999)]),
    "wy": ("2025", [("HB", 2), ("HB", 3), ("HB", 4), ("HB", 6), ("HB", 18)]),
    "me": ("132", [("LD", 1449), ("LD", 132)]),
}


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


def seed(conn: Any) -> None:
    for abbr, (identifier, bills) in BILLS.items():
        ensure_state(conn, abbr)
        jurisdiction = states_live.SOURCES[
            {"tx": "tx-lbb", "ut": "ut-lfa", "wy": "wy-lso", "me": "me-ofpr"}[abbr]
        ].jurisdiction
        run_id = one(
            conn,
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
            " values ('seed', %s, 'backfill', 'succeeded', 't') returning id",
            jurisdiction,
        )
        session = one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date) values (%s, %s, %s, 'regular', true, current_date) returning id",
            jurisdiction,
            identifier,
            f"{identifier} session",
        )
        for bill_type, number in bills:
            one(
                conn,
                "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
                " identifier, title, stage, content_hash, changed_at, last_run_id)"
                " values (%s, %s, %s, %s, %s, 'A bill', 'introduced', %s, now() - interval"
                " '30 days', %s) returning id",
                jurisdiction,
                session,
                bill_type,
                number,
                f"{bill_type} {number}",
                f"{bill_type}{number}".encode(),
                run_id,
            )


class Site:
    """Answers the recorded URLs; anything else is a 404. `listing` stands in for the Texas
    FTP site's NLST: the recorded group, under the house_bills folder."""

    def __init__(self, drop: tuple[str, ...] = ()) -> None:
        self.drop = drop
        self.calls: list[str] = []

    def get(self, url: str) -> Response:
        self.calls.append(url)
        name, status = BY_URL.get(url, ("", 404))
        if not name or name in self.drop:
            return Response(url, 404, "text/html", b"not found")
        return Response(url, status, "text/html", body(name))

    def list(self, url: str) -> list[str]:
        self.calls.append(url)
        group = [v["url"] for v in MANIFEST.values() if str(v["url"]).endswith("HB00099")][0]
        if url.endswith("/house_bills"):
            return [group.split(states_live.TX_HOST, 1)[1]]
        if url == group:
            files = body("tx-listing.txt.gz").decode().split("\n")
            recorded = {str(v["url"]).split(states_live.TX_HOST, 1)[-1] for v in MANIFEST.values()}
            return [f for f in files if f in recorded and not any(d in f for d in self.drop)]
        return []


def run(conn: Any, raw_store: DirStore, site: Site, source: str, **kw: Any) -> Any:
    s = states_live.SOURCES[source]
    session = BILLS[s.state][0]
    return states_live.run_session(conn, s, site, raw_store, session, **kw)


def events(conn: Any) -> int:
    return count(conn, "select count(*) from core.event_keys where type = 'fiscal_note.added'")


@pytest.mark.parametrize(
    ("source", "packages", "parsed"),
    [("tx-lbb", 3, 3), ("ut-lfa", 1, 1), ("wy-lso", 5, 4), ("me-ofpr", 3, 2)],
)
def test_first_read_is_a_silent_backfill_then_nothing_changes(
    conn: Any, raw_store: DirStore, source: str, packages: int, parsed: int
) -> None:
    site = Site()
    first = run(conn, raw_store, site, source)
    assert first.kind == "backfill" and first.errors == []
    assert events(conn) == 0  # rule 5
    assert count(conn, "select count(*) from core.fiscal_note_packages where source = %s",
                 source) == packages  # fmt: skip
    assert count(conn, "select count(*) from core.fiscal_note_packages where source = %s"
                 " and parse_status = 'parsed'", source) == parsed  # fmt: skip
    assert count(conn, "select count(*) from core.fiscal_note_packages where package_id"
                 " < 1000000000") == 0  # fmt: skip
    # Every payload was stored with its raw_objects row before it was parsed (rule 3); the
    # Texas listings are stored as one object.
    fetches = [c for c in site.calls if not c.startswith("ftp") or c.lower().endswith(".htm")]
    stored = count(conn, "select count(*) from ingest.raw_objects where source = %s",
                   states_live.SOURCES[source].adapter)  # fmt: skip
    assert stored == len(fetches) + (source == "tx-lbb")
    # An HTML note links to its page, with no PDF page anchor.
    anchored = "select count(*) from core.fiscal_notes where source_url like '%#page=%'"
    assert count(conn, anchored) == 0
    changed = one(conn, "select max(changed_at) from core.fiscal_note_packages")
    # The same payloads again write nothing (rules 4 and idempotency).
    second = run(conn, raw_store, site, source, now=datetime.now(UTC) + timedelta(days=8))
    assert second.kind == "live" and second.errors == []
    assert second.counts["added"] == 0 and second.counts["changed"] == 0
    assert events(conn) == 0
    assert one(conn, "select max(changed_at) from core.fiscal_note_packages") == changed


def test_a_new_texas_note_after_the_first_read_is_one_event(conn: Any, raw_store: DirStore) -> None:
    run(conn, raw_store, Site(drop=("HB00002F",)), "tx-lbb",
        now=datetime(2025, 5, 20, 15, tzinfo=UTC))  # fmt: skip
    assert events(conn) == 0
    # The 'F' note is dated May 24, 2025, after the first read: one event.
    later = run(conn, raw_store, Site(), "tx-lbb", now=datetime(2025, 5, 25, 15, tzinfo=UTC))
    assert later.kind == "live" and later.counts["added"] == 1 and events(conn) == 1


def test_a_texas_note_found_late_is_history(conn: Any, raw_store: DirStore) -> None:
    run(conn, raw_store, Site(drop=("HB00002F",)), "tx-lbb",
        now=datetime(2025, 5, 20, 15, tzinfo=UTC))  # fmt: skip
    # Found ten days after its May 24 date: history, no event (rule 5).
    later = run(conn, raw_store, Site(), "tx-lbb", now=datetime(2025, 6, 3, 15, tzinfo=UTC))
    assert later.counts["added"] == 1 and later.counts["history"] == 1
    assert events(conn) == 0


def test_a_new_wyoming_note_after_the_first_read_is_one_event(
    conn: Any, raw_store: DirStore
) -> None:
    run(conn, raw_store, Site(drop=("wy-2025-HB18.json.gz",)), "wy-lso")
    assert events(conn) == 0
    later = run(conn, raw_store, Site(), "wy-lso", now=datetime.now(UTC) + timedelta(days=8))
    assert later.counts["added"] == 1
    assert events(conn) == 1
    again = run(conn, raw_store, Site(), "wy-lso", now=datetime.now(UTC) + timedelta(days=16))
    assert again.counts["added"] == 0 and events(conn) == 1


def test_a_backlog_keeps_the_session_a_backfill(conn: Any, raw_store: DirStore) -> None:
    first = run(conn, raw_store, Site(), "wy-lso", limit=2)
    assert first.kind == "backfill" and first.counts["more_due"] == 1
    second = run(conn, raw_store, Site(), "wy-lso", limit=2)
    assert second.kind == "backfill"  # notes found while catching up are history (rule 5)
    third = run(conn, raw_store, Site(), "wy-lso", limit=2)
    assert third.kind == "backfill" and third.counts["more_due"] == 0
    assert run(conn, raw_store, Site(), "wy-lso").kind == "live"
    assert events(conn) == 0


def test_tier_a_bills_count_in_the_roll_up(conn: Any, raw_store: DirStore) -> None:
    run(conn, raw_store, Site(), "wy-lso")
    cur = conn.cursor()
    cur.execute("select id::text from core.bills where jurisdiction_id like '%state:wy%'")
    lines = roll_up(load(cur, [r[0] for r in cur.fetchall()]))
    conn.commit()
    kinds = {r["line"] for r in lines}
    assert "outside" not in kinds
    total = {r["biennium"]: r["amount"] for r in lines if r["line"] == "total"}
    assert total["FY 2026"] == 4876 + 0
    assert any(r["line"] == "not_parsed" for r in lines)  # HB 4's revenue-only note
    assert any(r["line"] == "indeterminate" for r in lines)  # HB 3


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_crontab_runs_every_state_source_once_under_its_own_lock() -> None:
    root = Path(__file__).resolve().parents[3]
    lines = [
        line
        for line in (root / "infra" / "cron" / "crontab").read_text().splitlines()
        if "kestrel_ingest.fiscal.states_live" in line and not line.startswith("#")
    ]
    named = [line.split("--source ")[1].split()[0] for line in lines]
    assert sorted(named) == sorted(states_live.SOURCES)
    locks = {line.split("flock -n ")[1].split()[0] for line in lines}
    assert len(locks) == len(lines) and "/tmp/kestrel-fiscal.lock" not in locks
