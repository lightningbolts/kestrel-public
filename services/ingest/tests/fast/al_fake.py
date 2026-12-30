"""A stand-in for ALISON on alaleg.gov, its GraphQL API and its documented REST API, answering
from responses recorded once (rule 14; K-400, decision 0459; K-432, decision 0490).

The recorded `alBills` response holds every bill of Alabama's 2026 First Special Session as it
stood on 2026-12-03: the whole session, May 4 to May 12, each bill with its history rows and
every roll call's votes inside. `FakeAlison` serves that session as it stood at an earlier day
(`cut`): history rows dated after the cut are taken out, a bill first read after it is not
listed yet, and an act number, an enrolled or engrossed text appears only from the day its
history row says. ALISON keeps no history of its own, so the earlier days are made from the
recorded one, as the K-106 tests do with the House floor file.

Each query is answered by filtering the recorded rows the way the server filters them:
`alChanges` and `alHistories` by each bill's last action date and by instrument id,
`alBillParts` by bill number. A list asked for with `limit` and `offset` is answered a page at a
time in id order, as ALISON pages it (K-268, K-313). Every GraphQL request must carry the header
the site's pages send (`queries.HEADERS`), and nothing else.

The REST GETs (K-432) answer from the same bills at the cut: `/instruments/2026SS1` from the
recorded REST list, each bill's fields cut as above, and a null file URL left out as the API
leaves it; `/instruments/2026SS1/<number>` one of them, or 204. `/sessions` is the recorded
REST list. The API listed no synced meeting and no agenda item on 2026-12-03, out of session, so
`/meetings` and `/agendas` answer with the recorded GraphQL meetings of May 5 and 7 and their
agenda items, written in the REST shape (numbers for ids), beside the one custom meeting the
REST list held (it has no `linxId`, so it is not read).
"""

from __future__ import annotations

import copy
import gzip
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.adapters.al_alison import rest
from kestrel_ingest.adapters.al_alison.record import replay_key
from kestrel_ingest.http import Response

from fast.kit import Unrecorded

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "al_alison"
SESSION = "2026SS1"
ALL_BILLS = ["HB1", "HJR1", "HR2", "HR3", "SB1", "SB2", "SB3", "SJR2", "SR1"]
# The recorded meetings and agendas: the committee meetings of May 5 and May 7, 2026.
UPCOMING = {"from": "2026-05-04", "offset": 0, "limit": 1000}
AGENDA = {
    "meetings": ["2416", "2417", "2418", "2419", "2420", "2868", "2869", "2870", "2873", "2874"],
    "offset": 0,
    "limit": 1000,
}


def recorded(operation: str, variables: dict[str, Any], fixtures: Path = FIXTURES) -> bytes:
    """The recorded response to exactly this query."""
    index = json.loads((fixtures / "index.json").read_text())
    entry = index.get(replay_key(operation, variables))
    if entry is None:
        raise Unrecorded(f"no recorded {operation} for {variables} (rule 14)")
    return gzip.decompress((fixtures / entry["file"]).read_bytes())


def recorded_json(operation: str, variables: dict[str, Any]) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(recorded(operation, variables))
    return doc


def rest_json(path: str) -> Any:
    """A recorded REST answer."""
    return json.loads(recorded("GET", {"path": path}))


def special_session() -> list[dict[str, Any]]:
    """The recorded instruments of the whole 2026 First Special Session, history inside."""
    data = recorded_json("alBills", {"session": SESSION, "bills": ALL_BILLS})["data"]
    rows: list[dict[str, Any]] = data["instruments"]["data"]
    return rows


def confirmation() -> list[dict[str, Any]]:
    """The recorded instrument SCF13, a 2026 Regular Session confirmation (type CF)."""
    data = recorded_json("alBills", {"session": "2026RS", "bills": ["SCF13"]})["data"]
    rows: list[dict[str, Any]] = data["instruments"]["data"]
    return rows


def sessions_body() -> bytes:
    """The recorded REST session list with the site's `current` flag cleared and every session
    marked ended, so only the session whose dates cover the test's day is watched: in May 2026,
    the special session. (On 2026-12-03 the site still flagged the 2026 Regular Session current,
    which is too large to record whole, and the 2027 sessions had not ended.)"""
    doc = rest_json("sessions")
    for s in doc:
        s["current"] = False
        s["ended"] = True
    return json.dumps(doc).encode()


def rest_meetings() -> list[dict[str, Any]]:
    """The recorded synced meetings of May 5 and 7 in the REST shape, and the custom meeting
    the REST list held on 2026-12-03."""
    rows: list[dict[str, Any]] = recorded_json("alUpcoming", UPCOMING)["data"]["meetings"]["data"]
    out = [{**m, "id": int(m["id"]), "linxId": int(m["linxId"])} for m in rows]
    custom: list[dict[str, Any]] = rest_json("meetings")
    return out + custom


def rest_agendas() -> list[dict[str, Any]]:
    """The recorded agenda items of those meetings in the REST shape: one flat list."""
    rows = recorded_json("alAgenda", AGENDA)["data"]["meetings"]["data"]
    items = [a for m in rows for a in m["agendaItems"]]
    return [{**a, "id": int(a["id"]), "meetingId": int(a["meetingId"])} for a in items]


def rest_rows() -> dict[str, dict[str, Any]]:
    """The recorded REST instruments of the special session, and of SCF13, by number."""
    rows: list[dict[str, Any]] = rest_json(f"instruments/{SESSION}")
    out = {r["instrumentNbr"]: r for r in rows}
    out["SCF13"] = rest_json("instruments/2026RS/SCF13")
    return out


def as_rest(instrument: dict[str, Any], recorded_row: dict[str, Any]) -> dict[str, Any]:
    """A bill at the cut as REST lists it: its recorded REST row with the cut's fields, the id a
    number, and a null file URL left out."""
    out = {**recorded_row, **{k: instrument[k] for k in rest.BILL_FIELDS}}
    out["id"] = int(instrument["id"])
    for key in rest.OMITTED:
        if out.get(key) is None:
            out.pop(key, None)
    return out


def parts_of(instrument: dict[str, Any]) -> dict[str, Any]:
    """What `alBillParts` asks of a bill (`queries.PARTS`)."""
    return {k: instrument[k] for k in p.PARTS_SPEC}


def _first(rows: list[dict[str, Any]], matter: str) -> str | None:
    days = [r["calendarDate"] for r in rows if r["matter"] == matter]
    return min(days) if days else None


def brief(row: dict[str, Any]) -> dict[str, Any]:
    """A history row as the change list asks for it: the roll call's totals, not its votes."""
    summary = row.get("voteSummary")
    if summary is None:
        return row
    return {**row, "voteSummary": {k: v for k, v in summary.items() if k != "votes"}}


@dataclass
class FakeAlison:
    cut: date
    edits: dict[str, Any] = field(default_factory=dict)  # bill number -> fn(rows) -> rows
    operations: list[str] = field(default_factory=list)
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    headers: list[dict[str, str] | None] = field(default_factory=list)  # as each request sent
    broken: str | None = None  # an operation answered with an unknown shape
    confirmation: bool = False  # list the recorded Senate confirmation SCF13 too (K-199)
    # K-268 paging: an `alHistories` page from this offset comes back one bill short, as a
    # server that cut it off would answer.
    short_at: int | None = None
    # K-268 paging: these history rows (each naming its `instrumentNbr`) appear from the first
    # `alHistories` page on, as a row entered after the change list's first page would. A bill
    # the cut hides is listed from then on if one of them is its.
    added_mid_pass: list[dict[str, Any]] = field(default_factory=list)
    # K-313 paging: "operation.field" -> offset. That page of that list comes back one row
    # short, as a server that cut it off would answer.
    short: dict[str, int] = field(default_factory=dict)
    _pages_served: int = 0

    def get(self, url: str) -> Response:
        """A REST GET (K-432). No header but the client's own."""
        assert url.startswith(rest.BASE + "/"), url
        path = url[len(rest.BASE) + 1 :]
        operation = f"GET /{path}"
        self.operations.append(operation)
        self.requests.append((operation, {}))
        self.headers.append(None)
        if operation == self.broken:
            return Response(url, 200, "application/json", b'{"something": "else"}', None, None)
        status, out = self.answer_rest(path)
        return Response(url, status, "application/json", out, None, None)

    def answer_rest(self, path: str) -> tuple[int, bytes]:
        if path == "sessions":
            return 200, sessions_body()
        if path == "meetings":
            return 200, json.dumps(rest_meetings()).encode()
        if path == "agendas":
            listed = {i["instrumentNbr"] for i in self.instruments()}
            items = [a for a in rest_agendas() if a["instrumentNbr"] in listed]
            return 200, json.dumps(items).encode()
        recorded_rows = rest_rows()
        bills = {
            i["instrumentNbr"]: as_rest(i, recorded_rows[i["instrumentNbr"]])
            for i in self.instruments()
        }
        if path == f"instruments/{SESSION}":
            return 200, json.dumps(list(bills.values())).encode()
        prefix = f"instruments/{SESSION}/"
        if path.startswith(prefix):
            found = bills.get(path[len(prefix) :])
            return (200, json.dumps(found).encode()) if found else (rest.NO_CONTENT, b"")
        raise Unrecorded(path)

    def post(
        self, url: str, body: bytes, content_type: str, *, headers: dict[str, str] | None = None
    ) -> Response:
        assert url == q.URL and content_type == "application/json"
        assert headers == q.HEADERS, "every request carries the header, and only it"
        doc = json.loads(body)
        operation, variables = doc["operationName"], doc["variables"]
        assert doc["query"] == q.QUERIES[operation], "the query text is not the module's"
        self.operations.append(operation)
        self.requests.append((operation, variables))
        self.headers.append(headers)
        if operation == self.broken:
            out: bytes = json.dumps({"data": {"something": "else"}}).encode()
        else:
            out = self.answer(operation, variables)
        return Response(url, 200, "application/json", out, None, None)

    def close(self) -> None:
        pass

    # -- the data as it stood at the cut ---------------------------------------------------------

    def instruments(self) -> list[dict[str, Any]]:
        """The session's instruments at the cut, each with its history rows then."""
        found = copy.deepcopy(special_session())
        if self.confirmation:
            for r in copy.deepcopy(confirmation()):
                r["sessionAbbreviation"] = SESSION
                found.append(r)
        cut = self.cut.isoformat()
        added: dict[str, list[dict[str, Any]]] = {}
        if self._pages_served:
            for r in self.added_mid_pass:
                row = {k: v for k, v in r.items() if k != "instrumentNbr"}
                added.setdefault(r["instrumentNbr"], []).append(row)
        out = []
        for i in found:
            bill = i["instrumentNbr"]
            all_rows = i["history"]
            if (i["firstReadDate"] or i["prefiledDate"] or "") > cut and bill not in added:
                continue
            rows = [r for r in all_rows if r["calendarDate"] <= cut]
            if bill in self.edits:
                rows = self.edits[bill](rows)
            i["history"] = added.get(bill, []) + rows
            enacted = _first(all_rows, "Enacted")
            if enacted is None or enacted > cut:
                i["actNbr"] = None
                i["effectiveDateCertain"] = None
            enrolled = _first(all_rows, "Enrolled")
            if enrolled is None or enrolled > cut:
                i["enrolledFileUrl"] = None
            engrossed = _first(all_rows, "Engrossed")
            if engrossed is None or engrossed > cut:
                i["engrossedFileUrl"] = None
            out.append(i)
        return sorted(out, key=lambda i: int(i["id"]))

    def changed(self, since: str) -> list[dict[str, Any]]:
        """The bills whose last action is on or after `since`, as the change list gives them."""
        out = []
        for i in self.instruments():
            if not i["history"] or max(r["calendarDate"] for r in i["history"]) < since[:10]:
                continue
            history = [brief(r) for r in i["history"]]
            out.append({"id": i["id"], "instrumentNbr": i["instrumentNbr"], "history": history})
        return out

    def answer(self, operation: str, v: dict[str, Any]) -> bytes:
        assert v.get("session", SESSION) == SESSION, v
        if operation == "alHistories":
            self._pages_served += 1
        offset, limit = v.get("offset", 0), v.get("limit")
        out: dict[str, dict[str, Any]]
        if operation == "alBillParts":
            bills = set(v["bills"])
            found = [parts_of(i) for i in self.instruments() if i["instrumentNbr"] in bills]
            out = {"instruments": {"data": found, "count": len(found)}}
        elif operation == "alChanges":
            new = [_short(i) for i in self.instruments() if int(i["id"]) > int(v["afterId"])]
            out = {
                "changed": _paged(self.changed(v["since"]), 0, limit),
                "newBills": _paged(new, 0, limit),
            }
        elif operation == "alNewBills":
            new = [_short(i) for i in self.instruments() if int(i["id"]) > int(v["afterId"])]
            out = {"newBills": _paged(new, offset, limit)}
        elif operation == "alHistories":
            page = _paged(self.changed(v["since"]), offset, limit)
            if offset == self.short_at:
                page["data"] = page["data"][:-1]
            out = {"changed": page}
        else:
            raise Unrecorded(operation)
        for name, found_rows in out.items():
            if self.short.get(f"{operation}.{name}") == offset and limit is not None:
                found_rows["data"] = found_rows["data"][:-1]
        return json.dumps({"data": out}).encode()


def _short(i: dict[str, Any]) -> dict[str, Any]:
    return {"id": i["id"], "instrumentNbr": i["instrumentNbr"]}


def _paged(rows: list[dict[str, Any]], offset: int, limit: int | None) -> dict[str, Any]:
    """`limit` rows from `offset` in id order, and the count of them all. With no limit, every
    row."""
    ordered = sorted(rows, key=lambda r: int(r["id"]))
    if limit is None:
        return {"data": ordered, "count": len(rows)}
    return {"data": ordered[offset : offset + limit], "count": len(rows)}
