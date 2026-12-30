"""K-313: every ALISON list is read a page at a time (decision 0386).

ALISON stopped a list asked for with no `limit` at 2,500 rows, while its `count` still gave the
total; on alaleg.gov it refuses a `limit` over 1,000 (decision 0459). K-268 paged the change
list; the backfill's bill list, the change list's new bills and meetings, and the agendas now go
through the same `Runner.pages`. The fake server answers a `limit` and `offset` a page at a time
in id order, as ALISON does (`meetings` and `instruments` take `limit`, `offset` and
`order: ["id", "ASC"]` on alaleg.gov too). With the page size below each list's total, every row
is read and the rows match the list read whole; a short page stops the run; a list that fits in
one page takes one request.

Since K-432 (decision 0490) the bill list, the meetings and the agendas come from the
Legislature's REST API, which answers each of them whole in one response, with no pages. The
GraphQL lists left, the change list's bills and new bills, are still paged; the tests of the
lists that moved check that each is one request instead.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor

from fast.al_fake import ALL_BILLS, SESSION, FakeAlison
from fast.kit import assert_silent_backfill, count, run_events
from fast.test_k120_al_alison_db import backfill, central, cursor, run

MAY_4 = date(2026, 5, 4)
BACKFILLED = [b for b in ALL_BILLS if b != "HR3"]  # HR 3 is not read until May 8
MEETINGS = ["2416", "2417", "2418", "2419", "2420"]  # all of them still ahead on May 4
RAW = "select count(*) from ingest.raw_objects where run_id = %s and source = 'al-alison'"


def raw_parts(fake: FakeAlison) -> int:
    """The raw objects a run's requests store (rule 3): a GraphQL query's request, headers and
    response; a REST GET's response."""
    gets = sum(op.startswith("GET ") for op, _ in fake.requests)
    return 3 * (len(fake.requests) - gets) + gets


def offsets(fake: FakeAlison, operation: str) -> list[int]:
    return [v["offset"] for op, v in fake.requests if op == operation]


def unpaged(fake: FakeAlison, operation: str, variables: dict[str, Any]) -> dict[str, Any]:
    """The fake's answer to the list read whole, with no limit: what the pages must add up to."""
    data: dict[str, Any] = json.loads(fake.answer(operation, variables))["data"]
    return data


@pytest.fixture
def page_of(monkeypatch: pytest.MonkeyPatch) -> Any:
    def set_page(size: int) -> None:
        monkeypatch.setattr(live, "PAGE", size)

    return set_page


def forget_new_bills(conn: Any) -> None:
    """Set the session's highest instrument id seen back to 0, so the change list's `newBills`
    holds the whole session, as it does when `afterId` is "0"."""
    value = cursor(conn)
    value["state"][SESSION]["max_id"] = "0"
    save_cursor(conn, live.SOURCE, live.AL, Cursor(value))
    conn.commit()


# --- the parser ----------------------------------------------------------------------------------


def test_the_change_list_gives_the_first_page_of_each_list() -> None:
    fake = FakeAlison(MAY_4)
    v = {"session": SESSION, "since": live.FULL_SINCE, "afterId": "0", "limit": 2}
    found = p.parse_changes(fake.answer("alChanges", v), 2)
    assert (len(found.new_bills), found.new_bills_count) == (2, 8)
    assert [n for _, n in found.new_bills] == ["SJR2", "HR2"]  # id order
    # Read with no limit, a list shorter than its count still stops the parser (K-268).
    doc = json.loads(fake.answer("alChanges", v))
    with pytest.raises(p.ShapeChanged, match="`changed` gave 2 of"):
        p.parse_changes(json.dumps(doc).encode())


def test_a_short_first_page_of_new_bills_raises() -> None:
    fake = FakeAlison(MAY_4, short={"alChanges.newBills": 0})
    v = {"session": SESSION, "since": live.FULL_SINCE, "afterId": "0", "limit": 2}
    with pytest.raises(
        p.ShapeChanged, match=r"`newBills` gave 1 of 2 rows from row 0 \(8 in all\)"
    ):
        p.parse_changes(fake.answer("alChanges", v), 2)


# --- the backfill's bill list --------------------------------------------------------------------


def test_the_bill_list_is_one_rest_request_at_any_page_size(
    conn: Any, store: LocalRawStore, page_of: Any
) -> None:
    """The bill list comes whole from REST's `/instruments/{session}` (decision 0490): one
    request, whatever the GraphQL page size."""
    page_of(3)
    result, fake = run(conn, store, MAY_4, central(4, 21))
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 8
    assert fake.operations.count(f"GET /instruments/{SESSION}") == 1
    assert not [k for k in result.counts if k.endswith("_pages")]
    read = sorted(b for op, v in fake.requests if op == "alBillParts" for b in v["bills"])
    assert read == BACKFILLED
    assert cursor(conn)["state"][SESSION]["max_id"] == "34395402"
    # Every answer was stored before it was parsed (rule 3).
    assert count(conn, RAW, result.run_id) == raw_parts(fake)


def test_a_list_that_fits_one_page_sends_one_request(conn: Any, store: LocalRawStore) -> None:
    result, fake = run(conn, store, MAY_4, central(4, 21))
    assert result is not None and fake.operations.count(f"GET /instruments/{SESSION}") == 1
    forget_new_bills(conn)
    result, fake = run(conn, store, MAY_4, central(4, 21, 2))
    assert result is not None and result.status == "succeeded", result and result.errors
    # Eight new bills fit in one page; the day's first live poll sweeps (the REST bill list), and
    # the meetings and the agendas are one REST answer each.
    assert fake.operations[:4] == [
        "alChanges",
        f"GET /instruments/{SESSION}",
        "GET /meetings",
        "GET /agendas",
    ]
    assert not {"alHistories", "alNewBills"} & set(fake.operations)
    assert fake.operations.count("GET /agendas") == 1
    assert not [k for k in result.counts if k.endswith("_pages")]


def test_a_bill_list_of_an_unknown_shape_stops_the_backfill(
    conn: Any, store: LocalRawStore
) -> None:
    with pytest.raises(p.ShapeChanged, match=r"GET /instruments/2026SS1: the response is not a"):
        run(conn, store, MAY_4, central(4, 21), broken=f"GET /instruments/{SESSION}")
    assert "pending" not in cursor(conn).get("backfill", {}).get(SESSION, {})  # no list saved


# --- the change list's new bills, meetings and agenda --------------------------------------------


def test_a_paged_change_list_reads_every_new_bill_meeting_and_agenda_item(
    conn: Any, store: LocalRawStore, page_of: Any
) -> None:
    backfill(conn, store)
    forget_new_bills(conn)
    page_of(1)
    result, fake = run(conn, store, MAY_4, central(4, 21, 2))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert offsets(fake, "alNewBills") == [1, 2, 3, 4, 5, 6, 7]
    assert offsets(fake, "alHistories") == list(range(1, len(offsets(fake, "alHistories")) + 1))
    assert result.counts["new_bill_pages"] == 7
    assert fake.operations.count("GET /meetings") == fake.operations.count("GET /agendas") == 1

    # The pages hold what the lists read whole hold.
    v = {"session": SESSION, "since": live.FULL_SINCE, "afterId": "0"}
    whole = unpaged(fake, "alChanges", v)
    new = sorted(i["instrumentNbr"] for i in whole["newBills"]["data"])
    read = sorted(b for op, v in fake.requests if op == "alBillParts" for b in v["bills"])
    assert read == new == BACKFILLED  # every new bill was read again
    value = cursor(conn)
    assert [m["id"] for m in value["meetings_seen"]] == MEETINGS
    assert len(value["agenda_items"]) == 5
    assert {a["meeting_id"] for a in value["agenda_items"]} == set(MEETINGS)
    # The new bills moved the highest id seen; nothing had changed, so nothing was recorded.
    assert value["state"][SESSION]["max_id"] == "34395402"
    assert run_events(conn, result.run_id) == []
    # A paged list is read whole at every poll: no bytes of a first page stand for it. The
    # agendas are one whole answer, so equal bytes do stand for them.
    assert "changes_sha" not in value["state"][SESSION] and "agenda_sha" in value
    assert count(conn, RAW, result.run_id) == raw_parts(fake)


@pytest.mark.parametrize(
    ("short", "message"),
    [
        ({"alChanges.newBills": 0}, r"alChanges: `newBills` gave 0 of 1 rows from row 0"),
        ({"alNewBills.newBills": 2}, r"alNewBills: `newBills` gave 0 of 1 rows from row 2"),
        ({"alHistories.changed": 1}, r"alHistories: `changed` gave 0 of 1 rows from row 1"),
    ],
)
def test_a_short_page_stops_the_poll(
    conn: Any, store: LocalRawStore, page_of: Any, short: dict[str, int], message: str
) -> None:
    backfill(conn, store)
    forget_new_bills(conn)
    before = cursor(conn)
    page_of(1)
    with pytest.raises(p.ShapeChanged, match=message):
        run(conn, store, MAY_4, central(4, 21, 2), short=short)
    assert cursor(conn) == before  # nothing moved


# --- a count that moves mid-pass -----------------------------------------------------------------


class Scripted:
    """Answers `alNewBills` pages from a list that grows by one bill after the first page."""

    def __init__(self, bills: list[str], grow_after: int) -> None:
        self.bills = bills
        self.grow_after = grow_after
        self.offsets: list[int] = []

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        assert headers == q.HEADERS
        v = json.loads(body)["variables"]
        self.offsets.append(v["offset"])
        bills = self.bills + (["HB99"] if len(self.offsets) > self.grow_after else [])
        rows = [{"id": str(100 + i), "instrumentNbr": b} for i, b in enumerate(bills)]
        page = rows[v["offset"] : v["offset"] + v["limit"]]
        out = {"data": {"newBills": {"data": page, "count": len(rows)}}}
        return Response(url, 200, "application/json", json.dumps(out).encode(), None, None)


def runner(client: Any) -> live.Runner:
    ctx = SimpleNamespace(
        client=client, counts=Counter(),
        sink=lambda raw: {"request": 1, "headers": 2, "response": 3},
        today=MAY_4,
    )  # fmt: skip
    return live.Runner(ctx, {}, central(4, 21))  # type: ignore[arg-type]


def test_a_bill_added_mid_pass_reads_the_list_again(page_of: Any) -> None:
    page_of(2)
    client = Scripted(["HB1", "HB2", "HB3"], grow_after=1)
    r = runner(client)
    variables = {"session": SESSION, "afterId": "0"}
    rows = r.pages("alNewBills", variables, "new", "newBills", None, "new_bill")
    assert client.offsets == [0, 2, 0, 2]  # the count moved under the second page: start again
    assert [n for _, n in p.bill_ids(rows)] == ["HB1", "HB2", "HB3", "HB99"]
    assert r.ctx.counts["new_bill_passes_restarted"] == 1


def test_a_count_that_keeps_moving_stops_the_run(page_of: Any) -> None:
    page_of(2)

    class Moving(Scripted):
        def post(
            self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
        ) -> Response:
            self.bills = [*self.bills, f"HB{len(self.bills) + 1}"]
            return super().post(url, body, content_type, headers=headers)

    r = runner(Moving(["HB1", "HB2", "HB3"], grow_after=99))
    with pytest.raises(p.ShapeChanged, match="count kept moving over 3 passes"):
        variables = {"session": SESSION, "afterId": "0"}
        r.pages("alNewBills", variables, "new", "newBills", None, "new_bill")


def test_the_queries_page_in_id_order() -> None:
    for operation in ("alNewBills", "alHistories"):
        text = q.QUERIES[operation]
        assert "limit: $limit" in text and "offset: $offset" in text, operation
        assert 'order: ["id", "ASC"]' in text, operation
    changes = q.QUERIES["alChanges"]
    assert changes.count("limit: $limit") == 2 and changes.count("offset: 0") == 2
    assert changes.count('order: ["id", "ASC"]') == 2
