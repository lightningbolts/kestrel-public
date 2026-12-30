"""K-244 (decision 0321): allies and opponents on the workspace dashboard, from committee
sign-ins, written by the insights job. Organizations only (rule 11)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from k16_seed import WA, Seed, connect, one, scratch, seed  # noqa: F401  (scratch is a fixture)
from kestrel_ingest.insights.compute import compute_all

NOW = datetime(2026, 2, 3, 18, 0, tzinfo=UTC)


@pytest.fixture
def data(scratch: str) -> Iterator[Seed]:  # noqa: F811
    s = seed(scratch, n=8)
    try:
        yield s
    finally:
        s.conn.close()


@pytest.fixture
def worker(scratch: str) -> Iterator[Any]:  # noqa: F811
    c = connect(scratch, "kestrel_ingest")
    try:
        yield c
    finally:
        c.close()


def rows_of(conn: Any, workspace: str, client: str | None) -> tuple[Any, Any]:
    cur = conn.cursor()
    cur.execute(
        "select rows, sources from app.ws_panels where workspace_id = %s"
        " and client_id is not distinct from %s and panel = 'allies'",
        (workspace, client),
    )
    r = cur.fetchone()
    if r is None:
        return None, None
    return tuple(json.loads(v) if isinstance(v, str) else v for v in r)


def test_allies_and_opponents(data: Seed, worker: Any) -> None:
    # The seed's positions: b0 support and b4 support (Acme Timber), b1 oppose and b3 support if
    # amended (Basin Growers), b2 monitor (Acme Timber).
    b = data.bills
    hearings: list[str] = []
    for n, at in enumerate(("2026-01-20T18:00:00Z", "2026-01-27T18:00:00Z")):
        hearings.append(
            str(
                one(
                    data.conn,
                    "insert into core.hearings (jurisdiction_id, session_id, chamber_id,"
                    " starts_at, source_key, content_hash) values (%s, %s, 'wa-lower', %s, %s,"
                    " '\\x00') returning id",
                    (WA, data.session_id, at, f"k244-h{n}-{uuid.uuid4().hex[:6]}"),
                )
            )
        )
    items: dict[tuple[int, int], str] = {}

    def item(h: int, bill: str) -> str:
        key = (h, b.index(bill))
        if key not in items:
            items[key] = str(
                one(
                    data.conn,
                    "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)"
                    " values (%s, %s, %s, 'public_hearing') returning id",
                    (hearings[h], len(items) + 1, bill),
                )
            )
        return items[key]

    def org(name: str, merged_into: str | None = None) -> str:
        return str(
            one(
                data.conn,
                "insert into core.orgs (name, normalized_name, merged_into) values (%s, %s, %s)"
                " returning id",
                (name, f"{name.lower()}-{uuid.uuid4().hex[:6]}", merged_into),
            )
        )

    union = org("Timber Workers Union")
    local = org("Timber Workers Local 12", merged_into=union)
    rivers = org("Rivers Council")
    monitor_only = org("Ports Alliance")
    neutral = org("League of Cities")
    cur = data.conn.cursor()
    for h, bill, who, position in (
        (1, b[0], union, "pro"),  # same side as Acme's support
        (1, b[1], union, "con"),  # same side as Basin's oppose
        (0, b[4], union, "con"),  # an older sign-in the newer one replaces
        (1, b[4], union, "pro"),
        (1, b[3], local, "con"),  # counts as the union it was merged into: the other side
        (1, b[0], rivers, "con"),
        (1, b[3], rivers, "pro"),
        (1, b[2], monitor_only, "pro"),  # a monitored bill has no side
        (1, b[0], neutral, "other"),  # an "other" sign-in takes no side
    ):
        cur.execute(
            "insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode,"
            " source_key, last_run_id) values (%s, %s, %s, %s, 'testify', %s, %s)",
            (item(h, bill), bill, who, position, f"k244-{uuid.uuid4().hex}", data.run_id),
        )

    totals = compute_all(worker, NOW)
    assert totals["ally_rows"] == 4

    acme, srcs = rows_of(data.conn, data.workspace, data.client)
    by = {r["name"]: r for r in acme}
    assert set(by) == {"Timber Workers Union", "Rivers Council"}
    assert by["Timber Workers Union"]["same_bill_ids"] == sorted([b[0], b[4]])
    assert by["Timber Workers Union"]["other_bill_ids"] == []
    assert by["Rivers Council"]["other_bill_ids"] == [b[0]]
    assert by["Timber Workers Union"]["identifier_by_bill"][b[0]] == "WA HB 1000"
    assert acme[0]["name"] == "Timber Workers Union"  # most bills in common first
    assert srcs and srcs[0]["adapter"]

    basin, _ = rows_of(data.conn, data.workspace, data.other_client)
    by = {r["name"]: r for r in basin}
    assert by["Timber Workers Union"]["same_bill_ids"] == [b[1]]
    assert by["Timber Workers Union"]["other_bill_ids"] == [b[3]]
    assert by["Rivers Council"]["same_bill_ids"] == [b[3]]

    # Organizations only: the rows hold no other fields, and no person's name (rule 11).
    for r in acme + basin:
        assert set(r) == {"org_id", "name", "same_bill_ids", "other_bill_ids", "identifier_by_bill"}
