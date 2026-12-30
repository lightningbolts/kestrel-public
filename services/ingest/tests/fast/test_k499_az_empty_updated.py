"""K-499: a BillsUpdated answer that lists no bill is an empty list, not a changed shape
(decision 0550).

From 2026-12-05 04:25 UTC every production run of the Arizona adapter ended partial with
`ShapeChanged: BillsUpdated: records but no bill numbers`. Every BillsUpdated answer those runs
stored was the same 445 bytes: the envelope and an empty `<BILLS app=... SessionID="131">`
wrapper, because no 2027 bill had changed since the day before. The wrapper's attributes made it
a record of its own, with no bill number. `BillsUpdated-131-empty.xml` is that answer: the
recorded `BillsUpdated-130.xml` without its `Bill` rows and with SessionID 131, byte for byte the
stored payloads (their SHA-256, below, from `ingest.raw_objects`). No test calls the service
(rule 14).
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.az_legservice import parse as p
from kestrel_ingest.adapters.az_legservice.parse import AZ
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast.test_k488_az_db import FIX, SID, T0, backfilled, routes, run, url

EMPTY = FIX / "BillsUpdated-131-empty.xml"
# ingest.raw_objects.sha256 of all 13 BillsUpdated answers stored 2026-12-05 04:25-05:30 UTC.
STORED_SHA256 = "6a40274a00bdfe23c4ace86d236367cd09080f3c1f5fa254fc8887161b7d07c0"


def test_the_fixture_is_the_stored_answer() -> None:
    body = EMPTY.read_bytes()
    assert len(body) == 445 and hashlib.sha256(body).hexdigest() == STORED_SHA256


def test_an_answer_that_lists_no_bill_is_an_empty_list() -> None:
    assert p.bill_numbers(EMPTY.read_bytes(), "BillsUpdated") == []


def test_a_listing_with_bills_still_reads_them() -> None:
    body = (FIX / "BillsUpdated-130.xml").read_bytes()
    assert p.bill_numbers(body, "BillsUpdated") == ["HCR2001", "HR2001"]


def test_rows_without_bill_numbers_still_fail_beside_the_wrapper() -> None:
    body = EMPTY.read_bytes().replace(
        b"></BILLS>", b"><Bill><Measure>HB2001</Measure></Bill></BILLS>"
    )
    with pytest.raises(p.ShapeChanged):
        p.bill_numbers(body, "BillsUpdated")


def test_a_start_with_no_updated_bills_succeeds(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    soap = routes()
    for day in ("2026-06-10", "2026-06-11"):
        soap.routes[url("BillsUpdated", SessionID=SID, UpdatedDate=day)] = EMPTY.read_bytes()
    result = run(conn, store, soap, T0 + timedelta(hours=2))
    assert result is not None and result.status == "succeeded", result.errors
    assert result.counts["updated_unavailable"] == 0
    assert result.counts["updated_listed"] == 0


def test_an_empty_session_listing_after_a_full_one_keeps_the_bills(
    conn: Any, store: LocalRawStore
) -> None:
    """The same wrapper on `BillsBySessionID` is an empty list now, but a session's bills do
    not vanish: the start fails and the stored list stays."""
    backfilled(conn, store)
    soap = routes()
    soap.routes[url("BillsBySessionID", SessionID=SID)] = EMPTY.read_bytes().replace(
        b"BillsUpdated", b"BillsBySessionID"
    )
    with pytest.raises(p.ShapeChanged):
        run(conn, store, soap, T0 + timedelta(hours=2))
    held = load_cursor(conn, "az-legservice", AZ).value
    conn.commit()
    assert len(held["bills"]) == 7
