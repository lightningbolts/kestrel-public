"""K-400: the Alabama adapter reads ALISON on alaleg.gov (decision 0459).

On 2026-11-30 ALISON moved from alison.legislature.state.al.us to alaleg.gov and its GraphQL API
was rebuilt; the old host answers 308. The fixtures were recorded once from alaleg.gov on
2026-12-03 (rule 14; tests/fixtures/al_alison/README.md). Checked here:

- every request goes to alaleg.gov with `X-Requested-With: XMLHttpRequest` (the header the
  owner approved on 2026-12-03) and no Origin or Referer, and the stored raw object shows it;
- the site's test sessions make no session row and are never watched;
- a cursor written by the adapter before the move loads, and the next start is a live poll
  that finds nothing changed: the history digests and meeting digests carry over;
- the same raw payload processed twice writes no new events;
- an agenda item counts only for the meeting its own `meetingId` names;
- a prime sponsor stored under the old site's printed name keeps it.

Since K-432 (decision 0490) the sessions, the bills' own fields, the meetings and the agendas
come from the Legislature's REST API, so the tests of those read the REST fixtures; the
GraphQL requests left (the change list and `alBillParts`) still carry the header.

No test calls the live source.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live, rest
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor

from fast.al_fake import (
    ALL_BILLS,
    FIXTURES,
    FakeAlison,
    recorded,
    rest_agendas,
    rest_json,
    rest_meetings,
    sessions_body,
)
from fast.kit import assert_idempotent, count, run_events
from fast.test_k120_al_alison_db import (
    backfill,
    central,
    cursor,
    run,
    through_wednesday,
)

OLD_CURSOR = FIXTURES / "old-cursor.json"
SS1 = "2026SS1"


def old_cursor() -> dict[str, Any]:
    """The cursor the adapter saved before the move, after the K-120 story (the backfill on May
    4, the polls of May 6 and May 8, and Tuesday, May 12, at 10:00 AM Central)."""
    value: dict[str, Any] = json.loads(Path(OLD_CURSOR).read_text())
    return value


# --- the requests --------------------------------------------------------------------------------


class Recorder:
    """A client that records what `queries.post` sends."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, str] | None]] = []

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        self.sent.append((url, content_type, headers))
        return Response(url, 200, "application/json", b'{"data": {}}', None, None)


def test_a_query_goes_to_alaleg_with_the_header_and_stores_it() -> None:
    assert q.URL == "https://alaleg.gov/graphql"
    assert q.HEADERS == {"X-Requested-With": "XMLHttpRequest"}
    client = Recorder()
    variables = {"session": SS1, "since": "2026-05-11", "afterId": "0", "limit": 1000}
    request, headers, response = q.post(client, "alChanges", variables)
    assert client.sent == [(q.URL, "application/json", {"X-Requested-With": "XMLHttpRequest"})]
    sent = {k.lower() for k in json.loads(headers.body)}
    assert sent == {"content-type", "x-requested-with"}  # no Origin, no Referer
    assert json.loads(headers.body)["X-Requested-With"] == "XMLHttpRequest"
    assert (request.name, headers.name, response.name) == ("request", "headers", "response")
    assert {request.url, headers.url, response.url} == {q.URL}


def test_no_query_writes() -> None:
    assert all("mutation" not in text for text in q.QUERIES.values())
    # Only what the REST API lacks is asked of GraphQL (decision 0490).
    assert sorted(q.QUERIES) == ["alBillParts", "alChanges", "alHistories", "alNewBills"]


def test_every_request_of_a_run_carries_the_header_and_is_stored_with_it(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    result, fake = run(conn, store, date(2026, 5, 6), central(6, 21))
    assert result is not None and result.status == "succeeded", result and result.errors
    sent_by = list(zip([op for op, _ in fake.requests], fake.headers, strict=True))
    graphql = [h for op, h in sent_by if not op.startswith("GET ")]
    assert graphql and all(h == q.HEADERS for h in graphql)
    # A REST GET carries no header of its own (decision 0490).
    assert all(h is None for op, h in sent_by if op.startswith("GET "))
    sent = json.dumps(q.headers_sent(), sort_keys=True, separators=(",", ":")).encode()
    cur = conn.cursor()
    cur.execute(
        "select url, object_key from ingest.raw_objects where run_id = %s and sha256 = %s"
        " and source = 'al-alison'",
        (result.run_id, hashlib.sha256(sent).digest()),
    )
    rows = cur.fetchall()
    conn.commit()
    assert len(rows) == len(graphql)  # one headers part per GraphQL request
    assert {url for url, _ in rows} == {q.URL}
    assert json.loads(store.get(rows[0][1])) == {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }
    # The roll calls' copy under their own source keeps the headers part too.
    votes = count(
        conn,
        "select count(*) from ingest.raw_objects where run_id = %s and sha256 = %s"
        " and source = 'al-alison-votes'",
        result.run_id,
        hashlib.sha256(sent).digest(),
    )
    assert votes == 1


# --- test sessions -------------------------------------------------------------------------------


def test_the_recorded_test_sessions_are_never_read() -> None:
    rows = rest_json("sessions")
    tests = {
        r["abbreviation"]: r["name"] for r in rows if r["abbreviation"] in ("2026OS", "2026OS2")
    }
    assert tests == {"2026OS": "**Orgs Test**", "2026OS2": "Orgtest"}
    assert all(p.is_test_session(a, n) for a, n in tests.items())
    september = date(2026, 9, 1)
    body = json.dumps(rows).encode()
    found = {s.abbreviation for s in rest.parse_sessions(body, september)}
    assert not found & set(tests)
    # Even flagged current, a test session is not watched.
    for r in rows:
        r["current"] = r["abbreviation"] in tests
        r["ended"] = True
    sessions = rest.parse_sessions(json.dumps(rows).encode(), september)
    assert p.watched(sessions, date(2026, 9, 1)) == []


@pytest.mark.parametrize(
    ("abbreviation", "name", "test"),
    [
        ("2026OS", "**Orgs Test**", True),
        ("2026OS2", "Orgtest", True),
        ("2030OS3", "2030 Organizational Session", True),
        ("2027OS", "2027 Organizational Session", False),
        ("2026RS", "2026 Regular Session", False),
        ("2026SS1", "2026 First Special Session", False),
    ],
)
def test_the_test_session_rule(abbreviation: str, name: str, test: bool) -> None:
    assert p.is_test_session(abbreviation, name) is test


def test_a_run_inside_the_test_sessions_dates_makes_no_session_row(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On September 1, 2026, both test sessions' dates cover the day, and the site flags them
    current. No core.sessions row is made for them, and nothing is watched."""

    def flagged() -> bytes:
        doc = json.loads(sessions_body())
        for r in doc:
            r["current"] = r["abbreviation"] in ("2026OS", "2026OS2")
        return json.dumps(doc).encode()

    monkeypatch.setattr("fast.al_fake.sessions_body", flagged)
    result, fake = run(conn, store, date(2026, 9, 1), central(1, 12, month=9))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert fake.operations == ["GET /sessions"]
    assert (
        count(
            conn,
            "select count(*) from core.sessions where jurisdiction_id = %s"
            " and (name ilike '%%test%%' or start_date = '2026-08-18')",
            p.AL,
        )
        == 0
    )
    assert cursor(conn)["watch"] == []


# --- a cursor saved before the move --------------------------------------------------------------


def test_the_old_digests_match_the_new_site() -> None:
    """Every history digest the old cursor holds is the digest of the same bill's rows read from
    alaleg.gov: the move changes no bill's digest, so no bill is read again for it."""
    state = old_cursor()["state"][SS1]
    batch = p.parse_bills(recorded("alBills", {"session": SS1, "bills": ALL_BILLS}))
    assert {n: p.history_digest(batch.histories[n]) for n in state["full"]} == state["full"]
    window = {
        n: p.history_digest([r for r in batch.histories[n] if r["calendarDate"] >= state["since"]])
        for n in state["window"]
    }
    assert window == state["window"]
    # The meetings from REST digest as the ones from GraphQL did.
    listed = rest.parse_meetings(json.dumps(rest_meetings()).encode(), date(2026, 5, 4))
    meetings = {m.id: m for m in listed.meetings}
    assert {i: meetings[i].digest() for i in old_cursor()["meeting_digests"]} == old_cursor()[
        "meeting_digests"
    ]


def test_a_file_url_on_the_new_host_digests_as_on_the_old() -> None:
    row = {k: None for k in p.HISTORY_SPEC} | {
        "instrumentNbr": "SB361",
        "sessionAbbreviation": "2026RS",
        "calendarDate": "2026-04-08",
        "amdSubFileUrl": "https://alaleg.gov/files/pdf/SearchableInstruments/2026RS/x.pdf",
    }
    old = {**row, "amdSubFileUrl": row["amdSubFileUrl"].replace(p.NEW_FILES, p.OLD_FILES)}
    assert p.history_digest([row]) == p.history_digest([old])
    assert p.history_digest([row]) != p.history_digest([{**row, "amdSubFileUrl": None}])


def test_an_old_cursor_loads_and_the_next_start_is_live(conn: Any, store: LocalRawStore) -> None:
    # The database as the K-120 story leaves it, then the cursor the old adapter saved there.
    backfill(conn, store)
    run(conn, store, date(2026, 5, 6), central(6, 21))
    run(conn, store, date(2026, 5, 7), central(8, 8))
    run(conn, store, date(2026, 5, 8), central(8, 21))
    run(conn, store, date(2026, 5, 12), central(12, 10))
    save_cursor(conn, live.SOURCE, live.AL, Cursor(old_cursor()))
    conn.commit()
    result, fake = run(conn, store, date(2026, 5, 12), central(12, 10, 2))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts.get("changed", 0) == 0
    assert_idempotent(conn, result)
    cur = conn.cursor()
    cur.execute("select kind from ingest.runs where id = %s", (result.run_id,))
    assert cur.fetchone()[0] == "live"
    conn.commit()
    # The session list is under an hour old; the change list finds no bill to read again, and no
    # meeting lies ahead (so no agenda is read).
    assert fake.operations == ["alChanges", "GET /meetings"]
    value = cursor(conn)
    assert value["state"][SS1]["max_id"] == "34398283" and value["backfill"] == {}


def test_a_meeting_kept_before_the_move_loads() -> None:
    kept = {
        "id": "2419",
        "title": "County and Municipal Government Standing Meeting",
        "starts_at": "2026-05-07T14:00:00+00:00",
        "body": "Senate",
        "committee": "County and Municipal Government (Senate)",
        "location": "Finance and Taxation",
        "agenda_url": None,
    }
    m = live._meeting(kept)
    assert m.site_id is None and m.digest() == old_cursor()["meeting_digests"]["2419"]


# --- idempotency ---------------------------------------------------------------------------------


def test_the_same_raw_payload_twice_writes_no_new_events(conn: Any, store: LocalRawStore) -> None:
    through_wednesday(conn, store)
    events = count(conn, "select count(*) from core.bill_events")
    value = cursor(conn)
    state = value["state"][SS1]
    state["full"], state["window"], state["full_on"] = {}, {}, None
    save_cursor(conn, live.SOURCE, live.AL, Cursor(value))
    conn.commit()
    again, fake = run(conn, store, date(2026, 5, 6), central(6, 21, 2))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["unchanged"] == 8
    assert count(conn, "select count(*) from core.bill_events") == events
    # The bills' answer was the same bytes as Wednesday's.
    cur = conn.cursor()
    cur.execute(
        "select count(distinct run_id) from ingest.raw_objects r"
        " where r.source = 'al-alison' and r.sha256 in (select sha256 from ingest.raw_objects"
        " where run_id = %s and source = 'al-alison' and url = %s)",
        (again.run_id, q.URL),
    )
    assert cur.fetchone()[0] >= 2
    conn.commit()
    assert "alBillParts" in fake.operations


# --- agendas -------------------------------------------------------------------------------------


def test_an_agenda_item_counts_only_for_its_own_meeting() -> None:
    """REST lists agenda items flat, each naming its meeting by `linxId` (decision 0490). An item
    of a meeting not asked for is left out, and an item listed twice counts once."""
    items = rest_agendas()
    stray = copy.deepcopy(items[0])
    other = {**stray, "id": 9999, "meetingId": 7777}
    body = json.dumps([*items, stray, other]).encode()
    found = rest.parse_agendas(body, ["2416", "2417"])
    assert [(a.meeting_id, a.bill) for a in found] == [("2416", "SB1"), ("2417", "HB1")]


def test_the_hearing_keys_keep_the_old_meeting_ids() -> None:
    listed = rest.parse_meetings(json.dumps(rest_meetings()).encode(), date(2026, 5, 4))
    meetings = {m.id: m for m in listed.meetings}
    items = rest.parse_agendas(json.dumps(rest_agendas()).encode(), meetings)
    keys = {h.source_key for h in p.hearings(items, meetings)}
    assert keys == {f"al-alison/meeting/{i}" for i in ("2416", "2417", "2418", "2419", "2420")}


# --- sponsors ------------------------------------------------------------------------------------


class OldPrint(FakeAlison):
    """The session with SB 2's prime sponsor printed as the old site printed it."""

    def instruments(self) -> list[dict[str, Any]]:
        out = super().instruments()
        for i in out:
            if i["instrumentNbr"] == "SB2":
                i["sponsor"]["lastNameFirstInitial"] = "Smitherman"
        return out


def test_a_prime_sponsor_stored_under_the_old_print_keeps_its_row(
    conn: Any, store: LocalRawStore
) -> None:
    """SB 2's sponsor matches no person here, so its row is keyed by name: the new print,
    "Smitherman (R)", would replace it with a removal and an addition. The stored name is a
    printed form of the same member, so it is kept, and no event is written."""
    first = live.run_live(conn, OldPrint(date(2026, 5, 4)), store, now=central(4, 21))
    assert first is not None and first.status == "succeeded", first and first.errors

    def primary() -> list[tuple[str, Any]]:
        cur = conn.cursor()
        cur.execute(
            "select s.name_raw, s.removed_on from core.bill_sponsors s"
            " join core.bill_source_ids i on i.bill_id = s.bill_id"
            " where i.source = 'al-alison' and i.source_key = '2026SS1/SB2' and s.kind = 'primary'"
        )
        rows = [tuple(r) for r in cur.fetchall()]
        conn.commit()
        return rows

    assert primary() == [("Smitherman", None)]
    value = cursor(conn)
    value["state"][SS1]["retry"] = ["SB2"]
    save_cursor(conn, live.SOURCE, live.AL, Cursor(value))
    conn.commit()
    result, fake = run(conn, store, date(2026, 5, 4), central(4, 21, 2))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert next(v for op, v in fake.requests if op == "alBillParts")["bills"] == ["SB2"]
    assert run_events(conn, result.run_id) == []
    assert primary() == [("Smitherman", None)]
