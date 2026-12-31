"""K-327: each Congress bill's own short title, never a title for one of its parts (decision
0400), and the quiet re-normalize from stored raw payloads.

The fixtures are the real BILLSTATUS files for the 119th and 118th H.R. 1, recorded once from
govinfo bulk data on 2026-11-30 (AGENTS.md rule 14, tests/fixtures/k327/README.md). The
database tests use a scratch copy of the migrated database (KESTREL_DB_NAME) and connect as
kestrel_normalizer, the only writer of core (rule 2).
"""

from __future__ import annotations

import dataclasses
import gzip
import io
import os
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_congress
from kestrel_ingest.congress.billstatus import parse_bill, short_title_rank
from kestrel_ingest.congress.renormalize import ADAPTER, _write, run
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import write_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures"
K327 = FIXTURES / "k327"
K04 = FIXTURES / "k04" / "billstatus"
TODAY = date(2026, 11, 30)
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
BULK = "https://www.govinfo.gov/bulkdata/BILLSTATUS"
HOUSE, SENATE = "us-lower", "us-upper"


def fixture(name: str) -> bytes:
    return gzip.decompress((K327 / f"{name}.xml.gz").read_bytes())


def bill_xml(titles: list[tuple[str, str]], origin: str = "H") -> bytes:
    """A minimal BILLSTATUS file for H.R. 9999 (119th) with the given title items."""
    items = "".join(
        f"<item><titleType>{t}</titleType><title>{title}</title></item>" for t, title in titles
    )
    return (
        "<billStatus><bill><number>9999</number><type>HR</type><congress>119</congress>"
        f"<originChamberCode>{origin}</originChamberCode>"
        "<title>To provide for a test of short titles.</title>"
        f"<titles>{items}</titles></bill></billStatus>"
    ).encode()


# --- the parser -----------------------------------------------------------------------------


def test_119_hr_1_gets_its_own_short_title() -> None:
    snap = parse_bill(fixture("BILLSTATUS-119hr1"), TODAY)
    assert snap.identifier == "H.R. 1"
    assert snap.short_title == "One Big Beautiful Bill Act"


def test_118_hr_1_gets_its_own_short_title() -> None:
    snap = parse_bill(fixture("BILLSTATUS-118hr1"), TODAY)
    assert snap.short_title == "Lower Energy Costs Act"


def test_only_portion_short_titles_give_no_short_title() -> None:
    xml = bill_xml(
        [
            ("Display Title", "To provide for a test of short titles."),
            ("Short Titles as Enacted for portions of this bill", "Part A Act"),
            ("Short Title(s) as Passed House for portions of this bill", "Part B Act"),
            ("Short Titles for portions of this bill from ENR (Enrolled) bill text", "Part C Act"),
            ("Other Short Titles for portions of a bill", "Part D Act"),
            ("Official Title as Introduced", "To provide for a test of short titles."),
        ]
    )
    assert parse_bill(xml, TODAY).short_title is None


def test_enacted_beats_passed_and_first_listed_wins_within_a_type() -> None:
    xml = bill_xml(
        [
            ("Short Title(s) as Introduced", "Introduced Act"),
            ("Short Title(s) as Passed House", "Passed Act"),
            ("Short Titles as Enacted", "First Enacted Act"),
            ("Short Titles as Enacted", "Second Enacted Act"),
        ]
    )
    assert parse_bill(xml, TODAY).short_title == "First Enacted Act"


def test_later_chamber_passage_beats_origin_chamber_passage() -> None:
    titles = [
        ("Short Title(s) as Passed House", "House Act"),
        ("Short Title(s) as Passed Senate", "Senate Act"),
    ]
    assert parse_bill(bill_xml(titles, origin="H"), TODAY).short_title == "Senate Act"
    assert parse_bill(bill_xml(titles, origin="S"), TODAY).short_title == "House Act"


def test_an_as_type_beats_a_printed_text_type_of_the_same_rank() -> None:
    # The 118th H.R. 139: both types list the acronym and the full name, in opposite orders.
    xml = bill_xml(
        [
            ("Short Titles from RFS (Referred to Senate) bill text", "Stopping Home Office Act"),
            ("Short Titles from RFS (Referred to Senate) bill text", "SHOW UP Act of 2023"),
            ("Short Title(s) as Passed House", "SHOW UP Act of 2023"),
            ("Short Title(s) as Passed House", "Stopping Home Office Act"),
        ]
    )
    assert parse_bill(xml, TODAY).short_title == "SHOW UP Act of 2023"


@pytest.mark.parametrize(
    ("title_type", "origin", "rank"),
    [
        ("Short Titles as Enacted", HOUSE, 0),
        ("Short Titles from ENR (Enrolled) bill text", HOUSE, 1),
        ("Short Title(s) as Passed Senate", HOUSE, 2),
        ("Short Title(s) from Engrossed Amendment Senate bill text", HOUSE, 2),
        ("Short Title(s) as Passed House", HOUSE, 3),
        ("Short Titles from RFS (Referred to Senate) bill text", HOUSE, 3),
        ("Short Titles from RFS (Referred to Senate) bill text", SENATE, 2),
        ("Short Title(s) as Reported to House", HOUSE, 4),
        ("Short Title(s) from PCS (Placed on Senate Calendar) bill text", HOUSE, 4),
        ("Short Title(s) as Introduced", HOUSE, 5),
        ("Other Short Titles", HOUSE, 6),
        ("Short Titles as Enacted for portions of this bill", HOUSE, None),
        ("Short Title(s) from Engrossed Amendment Senate for portions of this bill", HOUSE, None),
        ("Other Short Titles for portions of a bill", HOUSE, None),
        ("Display Title", HOUSE, None),
        ("Popular Titles", HOUSE, None),
        ("Official Title as Enacted", HOUSE, None),
    ],
)
def test_short_title_rank(title_type: str, origin: str, rank: int | None) -> None:
    assert short_title_rank(title_type, origin) == rank


# --- the quiet re-normalize -----------------------------------------------------------------


def admin(database: str, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    conn = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute(sql, args)
        return [tuple(r) for r in cur.fetchall()] if cur.description else []
    finally:
        conn.close()


@pytest.fixture
def scratch() -> Iterator[tuple[str, Any]]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin("postgres", f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield name, c
    finally:
        c.close()
        scratch_dbs.release(name)


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


def stored(conn: Any, store: LocalRawStore, run_id: int, url: str, body: bytes) -> int:
    part = RawPart("billstatus", url, datetime.now(UTC), 200, "application/xml", body)
    ids = store_raw(conn, store, run_id, RawObject(RawRef("govinfo-billstatus", url, {}), (part,)))
    return ids["billstatus"]


def seed(conn: Any, store: LocalRawStore) -> None:
    """Store the payloads the way the backfill and live runs do, and write the bills as the
    old parser did: each H.R. 1 with the short title of one of its parts. The 118th H.R. 1
    comes from a bulk zip, with an unaffected bill beside it; the 119th from a single file."""
    ensure_congress(conn, 118)
    ensure_congress(conn, 119)
    ensure_congress(conn, 117)
    conn.commit()
    run_id = start_run(conn, "govinfo-billstatus", None, "backfill")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("BILLSTATUS-118hr1.xml", fixture("BILLSTATUS-118hr1"))
        z.writestr("BILLSTATUS-117hr9426.xml", (K04 / "BILLSTATUS-117hr9426.xml").read_bytes())
    zipped = stored(conn, store, run_id, f"{BULK}/118/hr/BILLSTATUS-118-hr.zip", buf.getvalue())
    single = stored(
        conn, store, run_id, f"{BULK}/119/hr/BILLSTATUS-119hr1.xml", fixture("BILLSTATUS-119hr1")
    )
    conn.commit()
    old = {
        "H.R. 1/118": "Transparency, Accountability, Permitting, and Production of American"
        " Resources Act",
        "H.R. 1/119": "FEHB Protection Act of 2025",
    }
    for raw_id, xml in (
        (zipped, fixture("BILLSTATUS-118hr1")),
        (zipped, (K04 / "BILLSTATUS-117hr9426.xml").read_bytes()),
        (single, fixture("BILLSTATUS-119hr1")),
    ):
        snap = parse_bill(xml, TODAY)
        key = f"{snap.identifier}/{snap.session_identifier}"
        snap = snap.model_copy(update={"short_title": old.get(key, snap.short_title)})
        write_snapshot(
            conn,
            snap,
            run_id=run_id,
            run_kind="backfill",
            raw_object_id=raw_id,
            timezone="America/New_York",
        )
        conn.commit()
    finish_run(conn, run_id, "succeeded", {}, [])
    conn.commit()


TITLES = (
    "select s.identifier, b.identifier, b.short_title, b.changed_at from core.bills b"
    " join core.sessions s on s.id = b.session_id"
    " where b.jurisdiction_id = 'ocd-jurisdiction/country:us/government'"
    " order by s.identifier, b.identifier"
)


def test_dry_run_reports_the_changes_and_writes_nothing(
    scratch: tuple[str, Any], tmp_path: Path
) -> None:
    _, conn = scratch
    store = LocalRawStore(tmp_path / "raw")
    seed(conn, store)
    before = rows(conn, TITLES)
    runs = rows(conn, "select count(*) from ingest.runs")

    result = run(conn, store, [], today=TODAY, dry_run=True)

    assert result.counts["short_title_changed"] == 2
    assert result.counts["unchanged"] == 1
    assert result.run_id is None
    assert {(c.session, c.identifier, c.new) for c in result.changes} == {
        ("118", "H.R. 1", "Lower Energy Costs Act"),
        ("119", "H.R. 1", "One Big Beautiful Bill Act"),
    }
    assert rows(conn, TITLES) == before
    assert rows(conn, "select count(*) from ingest.runs") == runs


def test_real_run_fixes_short_titles_with_no_events_or_deliveries(
    scratch: tuple[str, Any], tmp_path: Path
) -> None:
    name, conn = scratch
    store = LocalRawStore(tmp_path / "raw")
    seed(conn, store)
    events = rows(conn, "select count(*) from core.bill_events")[0][0]
    deliveries = admin(
        name,
        "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
    )[0][0]
    raws = rows(conn, "select count(*) from ingest.raw_objects")[0][0]

    result = run(conn, store, [], today=TODAY)

    assert result.counts["bills_written"] == 2
    titles = {(s, i): t for s, i, t, _ in rows(conn, TITLES)}
    assert titles[("118", "H.R. 1")] == "Lower Energy Costs Act"
    assert titles[("119", "H.R. 1")] == "One Big Beautiful Bill Act"
    # Rules 3 and 5: no new crawl, no events, no deliveries; the run is a backfill.
    assert rows(conn, "select count(*) from ingest.raw_objects")[0][0] == raws
    assert rows(conn, "select count(*) from core.bill_events")[0][0] == events
    assert rows(conn, "select count(*) from core.bill_events where run_id = %s", result.run_id) == [
        (0,)
    ]
    assert (
        admin(
            name,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )[0][0]
        == deliveries
    )
    assert rows(
        conn, "select adapter, kind, status from ingest.runs where id = %s", result.run_id
    ) == [(ADAPTER, "backfill", "succeeded")]

    # A second run finds nothing left to change and writes nothing (rule 4).
    after = rows(conn, TITLES)
    again = run(conn, store, [], today=TODAY)
    assert again.counts["short_title_changed"] == 0
    assert rows(conn, TITLES) == after


def test_one_congress_and_a_bill_rewritten_since_the_read(
    scratch: tuple[str, Any], tmp_path: Path
) -> None:
    _, conn = scratch
    store = LocalRawStore(tmp_path / "raw")
    seed(conn, store)
    result = run(conn, store, ["119"], today=TODAY, dry_run=True)
    assert result.counts["bills"] == 1  # only the named Congress is read
    [change] = result.changes
    assert change.identifier == "H.R. 1"
    # A live run moved the bill to a newer raw object after the read: the write is skipped.
    moved = dataclasses.replace(change, raw_object_id=change.raw_object_id + 1000)
    snap = parse_bill(fixture("BILLSTATUS-119hr1"), TODAY)
    assert _write(conn, snap, moved, 1) is False
    titles = {(s, i): t for s, i, t, _ in rows(conn, TITLES)}
    assert titles[("119", "H.R. 1")] == "FEHB Protection Act of 2025"
