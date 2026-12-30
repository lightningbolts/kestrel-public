"""The adapter's copy of the pubinfo rows, one document per bill (decision 0160).

A nightly incremental zip holds only the rows that changed that day, but a BillSnapshot is the
whole bill. So the adapter keeps the bill's rows in `ingest.ca_pubinfo_bills`, one JSON
document per pubinfo bill, and rebuilds the snapshot from it. The lookup tables the rows point
at (motions, committees and floors, hearing agendas) are kept in `ingest.ca_pubinfo_codes`.

How an incremental changes a document, table by table. Each rule follows what the recorded
incrementals hold:

* `BILL_TBL`: one row per bill, replaced.
* `BILL_HISTORY_TBL`: an incremental resends the bill's whole history (every recorded
  incremental's rows for a bill equal the full dump's), so the history is replaced.
* `BILL_VERSION_TBL` by version id, `BILL_SUMMARY_VOTE_TBL` by roll call, `BILL_DETAIL_VOTE_TBL`
  by roll call and member, and `COMMITTEE_HEARING_TBL` by committee and date: added or
  replaced, never removed. A row the Legislature drops is removed only by the weekly full dump.
* `BILL_VERSION_AUTHORS_TBL`: a version's authors are replaced together.

The weekly full dump rebuilds every document from scratch (the Legislature's own Sunday
reload), and a bill whose snapshot then differs is a change the incrementals missed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from kestrel_ingest.adapters.ca_leginfo.pubinfo import Row

Doc = dict[str, Any]
Codes = dict[str, dict[str, Any]]  # kind ('motion', 'location', 'agenda') -> code -> value

# Columns no snapshot reads and that change on every resend.
_DROP = {
    "trans_uid",
    "trans_update",
    "trans_update_dt",
    "trans_update_date",
    "bill_xml",
    "display_lines",
}
# A version id: session start year, session number, measure, two-digit version, kind.
# '20250SB1690CHP' is SB 16 of 2025-26's regular session, version 90, chaptered.
_VERSION_ID = re.compile(r"^(?P<year>\d{4})(?P<num>\d)(?P<measure>[A-Z]+\d+?)\d{2}[A-Z]+$")


def _keep(row: Row) -> dict[str, str | None]:
    return {k: v for k, v in row.items() if k not in _DROP}


def bill_of_version(version_id: str) -> str | None:
    """The pubinfo bill id a version id belongs to: '20250SB1690CHP' -> '202520260SB16'."""
    m = _VERSION_ID.match(version_id)
    if m is None:
        return None
    year = int(m["year"])
    return f"{year}{year + 1}{m['num']}{m['measure']}"


def vote_key(row: Row) -> str:
    """One roll call: where, when, its sequence number that day, and the motion."""
    return "|".join(
        str(row[k] or "") for k in ("location_code", "vote_date_time", "vote_date_seq", "motion_id")
    )


def hearing_key(row: Row) -> str:
    return f"{row['location_code'] or ''}/{(row['hearing_date'] or '')[:10]}"


def agenda_key(committee_code: str | None, day: str | None) -> str:
    return f"{committee_code or ''}/{(day or '')[:10]}"


def empty_doc() -> Doc:
    return {
        "bill": None,
        "history": [],
        "versions": {},
        "authors": {},
        "votes": {},
        "casts": {},
        "hearings": {},
    }


def apply(docs: dict[str, Doc], tables: Mapping[str, list[Row]]) -> set[str]:
    """Apply one zip's rows to the documents in place, creating a document for a bill seen for
    the first time. Returns the bills whose rows the zip held."""
    touched: set[str] = set()

    def doc(bill_id: str) -> Doc:
        touched.add(bill_id)
        if bill_id not in docs:
            docs[bill_id] = empty_doc()
        return docs[bill_id]

    for row in tables.get("BILL_TBL", ()):
        doc(str(row["bill_id"]))["bill"] = _keep(row)
    history: dict[str, list[dict[str, str | None]]] = {}
    for row in tables.get("BILL_HISTORY_TBL", ()):
        history.setdefault(str(row["bill_id"]), []).append(_keep(row))
    for bill_id, rows in history.items():
        doc(bill_id)["history"] = sorted(rows, key=_history_order)
    for row in tables.get("BILL_VERSION_TBL", ()):
        doc(str(row["bill_id"]))["versions"][str(row["bill_version_id"])] = _keep(row)
    authors: dict[str, list[dict[str, str | None]]] = {}
    for row in tables.get("BILL_VERSION_AUTHORS_TBL", ()):
        authors.setdefault(str(row["bill_version_id"]), []).append(_keep(row))
    for version_id, rows in authors.items():
        owner = bill_of_version(version_id)
        if owner is not None:
            doc(owner)["authors"][version_id] = sorted(rows, key=_author_order)
    for row in tables.get("BILL_SUMMARY_VOTE_TBL", ()):
        doc(str(row["bill_id"]))["votes"][vote_key(row)] = _keep(row)
    for row in tables.get("BILL_DETAIL_VOTE_TBL", ()):
        casts = doc(str(row["bill_id"]))["casts"].setdefault(vote_key(row), {})
        casts[str(row["legislator_name"])] = [row["vote_code"], row["member_order"]]
    for row in tables.get("COMMITTEE_HEARING_TBL", ()):
        if row["bill_id"]:
            doc(str(row["bill_id"]))["hearings"][hearing_key(row)] = _keep(row)
    return touched


def build(tables: Mapping[str, list[Row]]) -> dict[str, Doc]:
    """Every bill's document from a full dump."""
    docs: dict[str, Doc] = {}
    apply(docs, tables)
    return docs


def codes_of(tables: Mapping[str, list[Row]]) -> Codes:
    """The lookup rows a zip holds."""
    codes: Codes = {"motion": {}, "location": {}, "agenda": {}}
    for row in tables.get("BILL_MOTION_TBL", ()):
        codes["motion"][str(row["motion_id"])] = row["motion_text"]
    for row in tables.get("LOCATION_CODE_TBL", ()):
        codes["location"][f"{row['session_year']}/{row['location_code']}"] = {
            "type": row["location_type"],
            "description": row["description"],
            "long_description": row["long_description"],
        }
    agendas: dict[str, list[dict[str, str | None]]] = {}
    for row in tables.get("COMMITTEE_AGENDA_TBL", ()):
        agendas.setdefault(agenda_key(row["committee_code"], row["agenda_date"]), []).append(
            {
                "time": row["agenda_time"],
                "building_type": row["building_type"],
                "room_num": row["room_num"],
            }
        )
    for key, rows in agendas.items():
        codes["agenda"][key] = sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))
    return codes


def merge_codes(into: Codes, more: Codes) -> None:
    for kind, values in more.items():
        into.setdefault(kind, {}).update(values)


def used_codes(docs: Iterable[Doc], codes: Codes) -> Codes:
    """Only the motions and agendas the documents use (the motion table goes back to 2002),
    and every location."""
    motions: set[str] = set()
    agendas: set[str] = set()
    for d in docs:
        motions.update(v["motion_id"] for v in d["votes"].values() if v.get("motion_id"))
        agendas.update(
            agenda_key(h["location_code"], h["hearing_date"]) for h in d["hearings"].values()
        )
    return {
        "motion": {k: v for k, v in codes.get("motion", {}).items() if k in motions},
        "location": dict(codes.get("location", {})),
        "agenda": {k: v for k, v in codes.get("agenda", {}).items() if k in agendas},
    }


def _history_order(row: Mapping[str, Any]) -> tuple[str, int, int]:
    return (
        str(row.get("action_date") or ""),
        int(row.get("action_sequence") or 0),
        int(row.get("bill_history_id") or 0),
    )


def _author_order(row: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(str(row.get(k) or "") for k in ("type", "contribution", "house", "name"))


# --- the tables --------------------------------------------------------------------------------


def load_docs(
    conn: Any, bill_ids: Iterable[str] | None = None, *, session_years: Iterable[str] = ()
) -> dict[str, Doc]:
    """Stored documents: the named bills, or every bill of the named session years."""
    cur = conn.cursor()
    if bill_ids is None:
        cur.execute(
            "select bill_id, doc from ingest.ca_pubinfo_bills where session_year = any(%s)",
            (list(session_years),),
        )
    else:
        cur.execute(
            "select bill_id, doc from ingest.ca_pubinfo_bills where bill_id = any(%s)",
            (list(bill_ids),),
        )
    out = {str(r[0]): (r[1] if isinstance(r[1], dict) else json.loads(r[1])) for r in cur}
    return out


def save_docs(conn: Any, docs: Mapping[str, Doc]) -> None:
    """Upsert documents inside the caller's transaction."""
    cur = conn.cursor()
    for bill_id, d in docs.items():
        cur.execute(
            "insert into ingest.ca_pubinfo_bills (bill_id, session_year, doc)"
            " values (%s, %s, %s::jsonb) on conflict (bill_id) do update"
            " set doc = excluded.doc, session_year = excluded.session_year, updated_at = now()"
            " where ca_pubinfo_bills.doc is distinct from excluded.doc",
            (bill_id, bill_id[:8], json.dumps(d, sort_keys=True)),
        )


def load_codes(conn: Any) -> Codes:
    cur = conn.cursor()
    cur.execute("select kind, code, value from ingest.ca_pubinfo_codes")
    codes: Codes = {"motion": {}, "location": {}, "agenda": {}}
    for kind, code, value in cur.fetchall():  # psycopg decodes jsonb; a motion is a string
        codes.setdefault(str(kind), {})[str(code)] = value
    return codes


def save_codes(conn: Any, codes: Codes) -> None:
    cur = conn.cursor()
    for kind, values in codes.items():
        for code, value in values.items():
            cur.execute(
                "insert into ingest.ca_pubinfo_codes (kind, code, value)"
                " values (%s, %s, %s::jsonb) on conflict (kind, code) do update"
                " set value = excluded.value where ca_pubinfo_codes.value is distinct from"
                " excluded.value",
                (kind, code, json.dumps(value, sort_keys=True)),
            )


def bills_with_hearings(conn: Any, agenda_keys: Iterable[str]) -> set[str]:
    """Bills with a hearing on one of these committee days: an agenda change moves their time."""
    keys = sorted(agenda_keys)
    if not keys:
        return set()
    cur = conn.cursor()
    cur.execute("select bill_id from ingest.ca_pubinfo_bills where doc->'hearings' ?| %s", (keys,))
    return {str(r[0]) for r in cur.fetchall()}
