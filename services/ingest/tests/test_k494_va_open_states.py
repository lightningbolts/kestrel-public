"""K-494: the page fill gives the Virginia bills Open States holds their Fiscal Impact Statements
(decision 0544).

Open States holds most of Virginia's 2026 bills, and the adapter (reading 2027 since July) none
of them. A bill's statements come only in its history read under its own LIS session code, and
the history API takes a LegislationID, which the fill reads from the history answers the raw
store already holds (the runner's backfill walk, read under 20271). The fixtures are recorded LIS
answers (fixtures/va_lis, README); no test calls LIS (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fast.k478_kit import hold, packages
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from kestrel_ingest.adapters.va_lis import fiscal as va_fiscal
from kestrel_ingest.adapters.va_lis.live import VirginiaAdapter, ensure_session
from kestrel_ingest.adapters.va_lis.parse import (
    SOURCE,
    TZ,
    VA,
    BillRow,
    events_url,
    parse_bills_csv,
    parse_history,
    snapshot,
)
from kestrel_ingest.fiscal import link_fill, page_fill
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw
from kestrel_ingest.snapshot import BillSnapshot
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "va_lis"

# The bills Open States holds: LegislationID, LIS code, number, statements on the page.
OPEN_STATES = [
    (98900, "20261", "HB201", 3),
    (98950, "20261", "HB247", 3),
    (101300, "20261", "HJ148", 0),  # a joint resolution: read, none
    (102484, "20262", "SB4001", 0),  # special session I, as Open States' 2026S1
]
WALK = [98900, 98950, 101300, 102484, 102000]  # answers the backfill walk stored, under 20271


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def open_states(lid: int, code: str, number: str) -> BillSnapshot:
    """The bill as Open States wrote it, from its recorded history (no adapter key)."""
    events = parse_history(200, read(f"events-{lid}-{code}"))
    assert events is not None
    rows = parse_bills_csv(gzip.decompress((FIXTURES / "bills-20261.csv.gz").read_bytes()))
    row = rows.get(number) or BillRow(number, f"{number} title", "", "", None, "x")
    snap = snapshot("20261", row, events)
    update: dict[str, Any] = {"source": "openstates", "source_key": f"ocd-bill/{number}"}
    if code == "20262":
        update["session_identifier"] = "2026S1"
    return snap.model_copy(update=update)


def special_sessions(db: Any) -> None:
    cur = db.cursor()
    for identifier in ("2026S1", "2024S1"):
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, %s, %s, 'special', true) on conflict do nothing",
            (VA, identifier, f"{identifier} Special Session"),
        )
    db.commit()


def walk_answers(db: Any, raw: LocalRawStore) -> None:
    """The history answers the runner's 2027 backfill walk stored, one per id."""
    run_id = start_run(db, SOURCE, VA, "backfill")
    for lid in WALK:
        url = events_url(lid, "20271")
        part = RawPart(
            "legislation",
            url,
            datetime.now(UTC),
            200,
            "application/json",
            read(f"events-{lid}-20271"),
        )
        store_raw(db, raw, run_id, RawObject(RawRef(SOURCE, f"20271/{lid}"), (part,)))
    finish_run(db, run_id, "succeeded", {}, [])


def own_bill(db: Any, raw: LocalRawStore) -> None:
    """HB 68, carried over into 2027, as the adapter read it: its own bill, its page stored."""
    ensure_session(db, "20271")
    http = ReplayHttp({events_url(98700, "20271"): Recorded(read("events-98700-20271"))})
    bills = parse_bills_csv(gzip.decompress((FIXTURES / "bills-20271.csv.gz").read_bytes()))
    adapter = VirginiaAdapter(http, "20271", bills)
    run_id = start_run(db, SOURCE, VA, "backfill")
    result = run_refs(
        db, adapter, raw, run_id, "backfill", [adapter.ref(98700, "HB68")], timezone=TZ
    )
    finish_run(db, run_id, "succeeded", dict(result.counts), result.errors)
    assert not result.errors, result.errors


def held(db: Any, raw: LocalRawStore) -> None:
    ensure_session(db, "20261")
    special_sessions(db)
    snaps = [open_states(lid, code, n) for lid, code, n, _ in OPEN_STATES]
    # A simple resolution (no statements: no request), and a bill no stored answer names.
    snaps.append(open_states(102000, "20271", "SR120"))
    snaps.append(
        snaps[0].model_copy(
            update={"base_number": 9999, "identifier": "HB 9999", "source_key": "ocd-bill/HB9999"}
        )
    )
    hold(db, raw, [(s, "", None) for s in snaps], timezone=TZ)
    walk_answers(db, raw)
    own_bill(db, raw)


def site() -> ReplayHttp:
    return ReplayHttp(
        {
            events_url(lid, code): Recorded(read(f"events-{lid}-{code}"))
            for lid, code, _, _ in OPEN_STATES
        }
    )


@pytest.mark.parametrize(
    ("session", "code"),
    [
        ("2026-2027", "20261"),
        ("2024-2025", "20241"),
        ("2026", "20261"),
        ("2026S1", "20262"),
        ("2024S2", "20243"),
        ("bogus", None),
    ],
)
def test_open_states_sessions_map_to_lis_codes(session: str, code: str | None) -> None:
    assert va_fiscal.lis_code(session) == code


def test_keys_are_the_adapter_s() -> None:
    assert va_fiscal.open_states_key("2026-2027", "HB", 201) == "20261/HB201"
    assert va_fiscal.open_states_key("2026S1", "SB", 4001) == "20262/SB4001"
    assert va_fiscal.NOTE_TYPES == {"HB", "SB", "HJ", "SJ"}


def test_the_term_and_its_special_sessions(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    held(conn, store)
    # 2024S1 has no bill here, and is not of the term's years.
    assert va_fiscal.sessions(conn) == ["2026-2027", "2026S1"]


def test_ids_come_from_the_stored_answers(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    held(conn, store)
    ids = va_fiscal.legislation_ids(conn, store)
    for lid, code, number, _ in OPEN_STATES:
        assert ids[(code, number)] == lid
    assert ids[("20271", "HB68")] == ids[("20261", "HB68")] == 98700
    # The pages: each bill under its own code; HB 68's is the runner's (stored); SR 120 is not a
    # type with statements, and HB 9999 has no stored answer, so neither costs a request.
    assert va_fiscal.pages(conn, store) == [
        ("20261/HB201", events_url(98900, "20261")),
        ("20261/HB247", events_url(98950, "20261")),
        ("20261/HJ148", events_url(101300, "20261")),
        ("20262/SB4001", events_url(102484, "20262")),
        ("20271/HB68", events_url(98700, "20271")),
    ]


def test_the_answer_read_under_a_later_code_names_no_statement() -> None:
    """Why each bill is fetched again: HB 247's walk answer (under 20271) carries none."""
    _, later = va_fiscal.history_links(read("events-98950-20271"), "20261")
    _, own = va_fiscal.history_links(read("events-98950-20261"), "20261")
    assert later == () and len(own) == 3


def test_the_page_fill_gives_open_states_bills_their_statements(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store)
    before = len(packages(conn, "va-dpb"))  # HB 68's, from the adapter's own read
    events = count(conn, "select count(*) from core.bill_events")
    http = site()

    dry = page_fill.run_page_fill(conn, http, store, SOURCE, dry_run=True)
    assert dry.counts["pages_missing"] == 4 and http.urls == []

    first = page_fill.run_page_fill(conn, http, store, SOURCE, limit=1)
    assert first.status == "succeeded", first.errors
    assert first.counts["pages_fetched"] == 1 and run_kind(conn, first.run_id) == "backfill"
    rest = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert rest.status == "succeeded", rest.errors
    assert rest.counts["pages_fetched"] == 3
    assert sorted(http.urls) == sorted(events_url(i, c) for i, c, _, _ in OPEN_STATES)
    notes = sum(n for *_, n in OPEN_STATES)
    assert len(packages(conn, "va-dpb")) == before + notes
    assert run_events(conn, first.run_id) == run_events(conn, rest.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events
    # Each new statement is on the bill Open States wrote, keyed by its own session.
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, p.source_key from core.fiscal_note_packages p"
        " join core.bills b on b.id = p.bill_id where p.source = 'va-dpb'"
        " and not exists (select 1 from core.bill_source_ids k where k.bill_id = b.id"
        "   and k.source = 'va-lis') order by p.source_key"
    )
    found = cur.fetchall()
    conn.commit()
    assert [k for _, k in found] == [
        "20261/HB201ERF122",
        "20261/HB201F122",
        "20261/HB201S1F122",
        "20261/HB247EF122",
        "20261/HB247ERF122",
        "20261/HB247F122",
    ]
    assert {b for b, _ in found} == {"HB 201", "HB 247"}

    again = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert again.counts["pages_fetched"] == 0 and again.counts["packages_written"] == 0
    assert len(http.urls) == 4
    fill = link_fill.run_fill(conn, store, SOURCE)
    assert fill.status == "succeeded", fill.errors
    assert fill.counts["packages_written"] == 0


def test_an_answer_that_is_not_a_history_fails_that_bill(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store)
    http = site()
    http.routes[events_url(98900, "20261")] = Recorded(b"<html>busy</html>", "text/html")
    result = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert result.status == "partial"
    assert [e["ref"] for e in result.errors] == ["20261/HB201"]
    # Stored (rule 3), and asked for again by the next run.
    assert page_fill.missing(conn, SOURCE, store) == [("20261/HB201", events_url(98900, "20261"))]


def test_page_error() -> None:
    assert va_fiscal.page_error(read("events-98950-20261")) is None
    assert va_fiscal.page_error(b"<html></html>") is not None
    assert va_fiscal.page_error(b'{"LegislationEvents": []}') is not None
    assert va_fiscal.page_error(read("events-102499-20271")) is not None  # ResourceNotFound


def test_the_page_list_needs_the_store(conn: Any) -> None:  # noqa: F811
    with pytest.raises(ValueError, match="raw store"):
        page_fill.missing(conn, SOURCE)
