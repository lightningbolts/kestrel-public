"""K-116: the Virginia LIS parsers and hub transport, on fixtures recorded once (rule 14).

fixtures/va_lis/README.md says what each file is and how it was recorded. No test here reaches
LIS: the hub tests drive `HubConnection` with recorded answers.
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.va_lis import live
from kestrel_ingest.adapters.va_lis.hub import (
    HANDSHAKE,
    HubConnection,
    HubLost,
    hub_url,
    negotiate_url,
    read_frames,
)
from kestrel_ingest.adapters.va_lis.parse import (
    ShapeChanged,
    classify,
    history_fingerprints,
    parse_bills_csv,
    parse_events,
    parse_history,
    session_identifier,
    snapshot,
    split_number,
)
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "va_lis"


def read(name: str) -> bytes:
    body = (FIXTURES / name).read_bytes()
    return gzip.decompress(body) if name.endswith(".gz") else body


def rows(legislation_id: int, session: str) -> list[dict[str, Any]]:
    doc = json.loads(read(f"events-{legislation_id}-{session}.json.gz"))
    out: list[dict[str, Any]] = doc["LegislationEvents"]
    return out


def receive_event(event_rows: list[dict[str, Any]]) -> bytes:
    """A ReceiveEvent invocation as the SignalR JSON protocol frames it. The hub sent none out of
    session, so the frame is built around recorded event rows (fixtures README)."""
    msg = {"type": 1, "target": "ReceiveEvent", "arguments": [event_rows]}
    return json.dumps(msg).encode() + b"\x1e"


# --- the CSVs -----------------------------------------------------------------------------------


def test_bills_csv_gives_every_bill_with_its_title_patron_and_introduction() -> None:
    bills = parse_bills_csv(read("bills-20271.csv.gz"))
    assert len(bills) == 475
    hb68 = bills["HB68"]
    assert hb68.title.startswith("Real property; effect on rate when assessment results")
    assert (hb68.patron_id, hb68.patron_name, hb68.introduced_on) == (
        "H0308",
        "McNamara",
        date(2025, 12, 30),
    )
    assert bills["SB854"].introduced_on == date(2026, 11, 10)


def test_a_changed_csv_row_or_history_line_moves_that_bills_fingerprint_only() -> None:
    body = read("bills-20271.csv.gz")
    before = parse_bills_csv(body)
    edited = body.replace(b'"Left in Committee Finance","11/17/2026"', b'"",""', 1)
    after = parse_bills_csv(edited)
    moved = {n for n in before if before[n].fingerprint != after[n].fingerprint}
    assert len(moved) == 1
    history = read("history-20271.csv.gz")
    prints = history_fingerprints(history)
    assert len(prints) == 443
    line = b'"HB9","1/30/2026","H Assigned HRUL sub: Studies Subcommittee","001"'
    cut = b"\n".join(x for x in history.split(b"\n") if x.rstrip(b"\r") != line)
    assert cut != history
    changed = {n for n, fp in history_fingerprints(cut).items() if prints[n] != fp}
    assert changed == {"HB9"}


def test_a_changed_csv_header_stops_the_run() -> None:
    with pytest.raises(ShapeChanged):
        parse_bills_csv(b'"Bill","Title"\n"HB1","x"\n')
    with pytest.raises(ShapeChanged):
        history_fingerprints(b"Bill,When,What\n")


# --- the history API ----------------------------------------------------------------------------


def test_a_passed_bill_parses_into_its_whole_history() -> None:
    bills = parse_bills_csv(read("bills-20261.csv.gz"))
    events = parse_history(200, read("events-98900-20261.json.gz"))
    assert events is not None
    snap = snapshot("20261", bills["HB201"], events)
    assert (snap.source, snap.source_key, snap.session_identifier) == (
        "va-lis",
        "20261/HB201",
        "2026-2027",  # the 2026-2027 General Assembly (K-316, decision 0389)
    )
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HB", 201, "HB 201")
    assert snap.origin_chamber_id == "va-lower" and not snap.simple_resolution
    # Deleted rows (a "Rules suspended" entered twice, an "Approved by Governor" re-entered) are
    # left out: 36 rows, 4 deleted.
    assert len(events) == 36 and len(snap.actions) == 32
    by_text = {a.description: a for a in snap.actions}
    assert by_text["Read third time and passed House (62-Y 35-N 0-A)"].classification == (
        "reading-3",
        "passage",
    )
    assert by_text["Referred to Committee on Education and Health"].chamber_id == "va-upper"
    assert by_text["Referred to Committee on Education and Health"].committee_ref == (
        "Education and Health"
    )
    signed = by_text["Approved by Governor-Chapter 88 (effective 7/1/2026)"]
    assert (signed.chamber_id, signed.actor, signed.classification) == (
        None,
        "executive",
        ("executive-signature",),
    )
    assert [v.version_label for v in snap.versions][:1] == ["Introduced"]
    assert {v.version_label for v in snap.versions} >= {"Enrolled", "Chaptered"}
    assert all(v.url.startswith("https://lis.blob.core.windows.net/files/") for v in snap.versions)
    assert [s.name_raw for s in snap.sponsors] == ["Cohen"]
    state = bill_state(snap, date(2026, 11, 26))
    assert (state.stage, state.executive_action, state.enacted_on) == (
        "enacted",
        "signed",
        date(2026, 4, 6),
    )


def test_a_carried_over_bill_keeps_its_id_and_reads_under_its_new_session() -> None:
    events = parse_history(200, read("events-98700-20271.json.gz"))
    assert events is not None
    assert {e.legislation_id for e in events} == {98700}
    assert {e.session for e in events} == {"20261", "20271"}
    bills = parse_bills_csv(read("bills-20271.csv.gz"))
    snap = snapshot("20271", bills["HB68"], events)
    assert (snap.source_key, snap.session_identifier) == ("20271/HB68", "2026-2027")
    texts = [a.description for a in snap.actions]
    assert "Continued from last session" in texts
    # Read as 2027, LIS words the subcommittee's 2026 vote "continuing to 2028".
    assert "Subcommittee recommends continuing to 2028 (Voice Vote)" in texts
    assert texts[-1] == "Left in Committee Finance"
    assert snap.actions[-1].classification == ("committee-failure",)
    assert bill_state(snap, date(2026, 11, 26)).stage == "in_committee"


def test_a_missing_id_is_none_and_a_changed_shape_stops() -> None:
    assert parse_history(400, read("events-102499-20271.json.gz")) is None
    assert parse_history(204, b"") is None
    with pytest.raises(ShapeChanged):
        parse_history(200, b'{"Events": []}')
    row = rows(102475, "20271")[0]
    with pytest.raises(ShapeChanged):
        parse_events([{**row, "LegislationID": "102475"}])
    with pytest.raises(ShapeChanged):
        parse_events({"not": "a list"})


@pytest.mark.parametrize(
    ("text", "classes"),
    [
        ("Prefiled and ordered printed; Offered 01-13-2027 27100369D", ("introduction",)),
        ("Presented and ordered printed 26105241D", ("introduction",)),
        ("Referred to Committee for Courts of Justice", ("referral-committee",)),
        ("Rereferred to Finance and Appropriations", ("referral-committee",)),
        (
            "Reported from Commerce and Labor and rereferred to Finance and Appropriations"
            " (8-Y 5-N)",
            ("committee-passage", "referral-committee"),
        ),
        ("Reported from Education (14-Y 7-N)", ("committee-passage",)),
        ("Continued to 2027 in Finance", ("deferral",)),
        ("Left in Committee Transportation", ("committee-failure",)),
        ("Passed Senate with substitute (20-Y 18-N 0-A)", ("passage",)),
        ("Senate substitute agreed to by House (64-Y 33-N 0-A)", ("concurrence",)),
        ("Enrolled Bill communicated to Governor on March 10, 2026", ("executive-receipt",)),
        ("Approved by Governor-Chapter 88 (effective 7/1/2026)", ("executive-signature",)),
        ("Vetoed by Governor", ("executive-veto",)),
        ("Fiscal Impact Statement from Department of Planning and Budget (HB201)", ()),
    ],
)
def test_classify(text: str, classes: tuple[str, ...]) -> None:
    assert classify(text) == classes


def test_identity() -> None:
    assert split_number("HB68") == ("HB", 68)
    assert split_number("sj5") == ("SJ", 5)
    assert session_identifier("20271") == "2027"
    with pytest.raises(ValueError):
        session_identifier("20262")  # a special session: not mapped yet
    assert live.current_session(date(2026, 11, 26)) == "20271"
    assert live.current_session(date(2027, 2, 1)) == "20271"
    assert live.current_session(date(2027, 7, 1)) == "20281"


# --- the hub ------------------------------------------------------------------------------------


def test_hub_frames() -> None:
    shake = read_frames(read("poll-1-200.bin"))  # the recorded handshake answer, {} 0x1E
    assert (shake.rows, shake.other, shake.closed) == ([], 1, False)
    body = receive_event(rows(102475, "20271")[1:]) + b'{"type":6}\x1e'
    frames = read_frames(body)
    assert len(frames.rows) == 1 and frames.other == 1
    events = parse_events(frames.rows)
    assert [(e.number, e.description) for e in events] == [
        ("SB842", "Referred to Committee on Education and Health")
    ]
    closed = read_frames(b'{"type":7,"error":"Server is shutting down"}\x1e')
    assert closed.closed and closed.error == "Server is shutting down"
    assert read_frames(b'{"error":"Unsupported protocol"}\x1e').closed
    with pytest.raises(ShapeChanged):
        read_frames(b"<html>\x1e")


class ScriptedHub:
    """Answers the hub's requests in order, from recorded bodies."""

    def __init__(self, answers: list[tuple[str, str, int, bytes]]) -> None:
        self.answers = answers
        self.sent: list[tuple[str, str, bytes]] = []

    def _next(self, method: str, url: str, body: bytes) -> Response:
        self.sent.append((method, url, body))
        want_method, want_url, status, answer = self.answers.pop(0)
        assert (method, url) == (want_method, want_url)
        return Response(url, status, "text/plain", answer)

    def get(self, url: str) -> Response:
        return self._next("GET", url, b"")

    def post(self, url: str, body: bytes, content_type: str) -> Response:
        return self._next("POST", url, body)


def test_the_hub_connection_only_listens_and_survives_an_idle_504() -> None:
    negotiate = read("negotiate.json")
    token = json.loads(negotiate)["connectionToken"]
    poll = hub_url(token)
    message = receive_event(rows(102475, "20271"))
    hub = ScriptedHub(
        [
            ("POST", negotiate_url(), 200, negotiate),
            ("GET", poll, 200, b""),
            ("POST", poll, 200, b""),
            ("GET", poll, 200, read("poll-1-200.bin")),
            ("GET", poll, 504, read("poll-2-504.bin")),
            ("GET", poll, 200, message),
            ("GET", poll, 404, b"No Connection with that ID"),
        ]
    )
    conn = HubConnection(hub)
    conn.connect()
    assert conn.poll() == b"{}\x1e"
    assert conn.poll() is None  # the gateway cut an idle poll; the connection lives
    assert conn.poll() == message
    with pytest.raises(HubLost):
        conn.poll()
    # Only the transport's own requests: the negotiate and the protocol handshake are the two
    # POSTs, and no hub method is ever invoked (no type 1 message is sent).
    posts = [body for method, _, body in hub.sent if method == "POST"]
    assert posts == [b"", HANDSHAKE]
    assert conn.requests == 7
