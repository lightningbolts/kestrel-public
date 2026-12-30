"""The fiscal impact statements a Virginia bill history names (K-477, decision 0529).

The public history API the adapter reads for every bill (`GetPublicLegislationEventHistoryList
Async`) attaches to its events `BillHistoryReferences` rows, and those whose
`ActionReferenceType` is "Impact" are the bill's Fiscal Impact Statements: a PDF on
`lis.blob.core.windows.net` (no robots.txt), named by the version and the agency code
(`HB201S1F122`: the Senate substitute's statement from agency 122, the Department of Planning and
Budget), with `ReferenceText` "Fiscal Impact Statement from Department of Planning and Budget
(HB201)". One statement is repeated on every later event; it is read once. Kestrel links to each
and does not read it (decision 0301's link-only tier), so nothing more is fetched. A statement is
keyed by session and name ('20261/HB201S1F122'). Its label is the version it costs ('HB201S1'),
with the agency added when it is not the Department of Planning and Budget.

The bills Open States holds and the adapter does not (decision 0544) get their statements through
the page fill: the history of each is read once under its own LIS session code, the only answer
that carries its statements (the same bill read under a later code lists its events without
them). The history API takes a LegislationID, which no identifier gives, so `legislation_ids`
reads it from the history answers the raw store already holds: the runner's backfill walk asks
for every id from `SCAN_FROM` up, and each answer names the session and number of every event of
the bill (rule 3: no request). Open States' sessions map to LIS codes by `lis_code`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, OpenStatesBills, Reader, held
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

VA = "ocd-jurisdiction/country:us/state:va/government"
DPB = "Department of Planning and Budget"
_NAME = re.compile(r"^(?P<version>[A-Z]{2}\d+[A-Z0-9]*?)F\d+$")
_AGENCY = re.compile(r"\bfrom (?P<agency>.+?)\s*(?:\([^)]*\))?\s*$")
_HISTORY = "GetPublicLegislationEventHistoryListAsync"
_SESSION = re.compile(r"[?&]sessionCode=(\d+)")


@dataclass(frozen=True)
class Impact:
    """One "Impact" reference of a history event, as LIS gives it."""

    name: str  # 'HB201S1F122'
    text: str  # 'Fiscal Impact Statement from Department of Planning and Budget (HB201)'
    url: str
    modified: str  # '2026-02-22T15:17:49.547'


def impacts(row: Any) -> tuple[Impact, ...]:
    """The statements one history row names."""
    out = []
    for ref in (row.get("BillHistoryReferences") or ()) if isinstance(row, dict) else ():
        if not isinstance(ref, dict) or ref.get("ActionReferenceType") != "Impact":
            continue
        name = " ".join(str(ref.get("SponsorName") or "").split())
        url = ref.get("BillHistoryLink")
        if name and isinstance(url, str) and url.startswith("https://"):
            text = " ".join(str(ref.get("ReferenceText") or "").split())
            out.append(Impact(name, text, url, str(ref.get("ModificationDate") or "")))
    return tuple(out)


def links(found: Iterable[Impact], session: str) -> tuple[FiscalLinkSnap, ...]:
    """One link per statement, in the order they first appear, keyed under `session`."""
    out: dict[str, FiscalLinkSnap] = {}
    for i in found:
        key = f"{session}/{i.name}"
        if key in out:
            continue
        agency = _AGENCY.search(i.text)
        m = _NAME.match(i.name)
        label = m["version"] if m else i.name
        if agency and agency["agency"] != DPB:
            label = f"{label}, {agency['agency']}"
        try:
            published: date | None = date.fromisoformat(i.modified[:10])
        except ValueError:
            published = None
        out[key] = FiscalLinkSnap(
            source="va-dpb",
            source_key=key,
            title=i.text or "Fiscal Impact Statement",
            url=i.url,
            version_key=label,
            published_on=published,
        )
    return tuple(out.values())


def _live(row: Any) -> bool:
    return (
        isinstance(row, dict)
        and row.get("DeletionDate") is None
        and row.get("IsPublic", True) is not False
    )


def fiscal_links(rows: Any, session: str) -> tuple[FiscalLinkSnap, ...]:
    """The statements the bill's live history events name."""
    rows = rows if isinstance(rows, list) else []
    return links((i for r in rows if _live(r) for i in impacts(r)), session)


def history_links(body: bytes, session: str) -> tuple[str | None, tuple[FiscalLinkSnap, ...]]:
    """(bill number, statements) of one stored history answer read under `session`: the bill is
    the first event of that session's (a carried-over bill keeps its id), as the adapter reads
    it."""
    doc = json.loads(body)
    rows = doc.get("LegislationEvents") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return None, ()
    number = next(
        (
            str(r["LegislationNumber"]).strip().upper()
            for r in rows
            if isinstance(r, dict)
            and r.get("SessionCode") == session
            and isinstance(r.get("LegislationNumber"), str)
        ),
        None,
    )
    return number, fiscal_links(rows, session)


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.va_lis.parse import SOURCE

    # A history is fetched by LegislationID, which only the runner's cursor maps (for the
    # session it reads now), so every stored history's newest copy is read and names its bill.
    cur = conn.cursor()
    cur.execute(
        "select distinct on (url) id, url, object_key from ingest.raw_objects"
        " where source = %s and url like %s and http_status = 200"
        " order by url, fetched_at desc, id desc",
        (SOURCE, f"%{_HISTORY}%"),
    )
    rows = [(int(i), str(u), str(k)) for i, u, k in cur.fetchall()]
    conn.commit()
    for raw_id, url, object_key in rows:
        session = _SESSION.search(url)
        if session is None:
            continue
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(url, f"{type(e).__name__}: {e}")
            continue
        try:
            number, links = history_links(body, session[1])
        except ValueError as e:
            yield Missing(url, f"{type(e).__name__}: {e}")
            continue
        if number is not None:
            yield Found(f"{session[1]}/{number}", raw_id, links)


# --- the bills Open States holds (decision 0544) ------------------------------------------------

# The types DPB writes Fiscal Impact Statements on: bills, and joint resolutions (a constitutional
# amendment can carry one). Simple resolutions (HR, SR) do not, and cost no request.
NOTE_TYPES = frozenset({"HB", "SB", "HJ", "SJ"})
_TERM = re.compile(r"^(\d{4})-(\d{4})$")
_SPECIAL = re.compile(r"^(\d{4})S([1-8])$")
PAGES_FROM_STORE = True  # page_fill calls pages(conn, store)


def lis_code(session: str) -> str | None:
    """The LIS session code an Open States Virginia session's bills are read under.

    '2026-2027' -> '20261': the two-year term (decision 0389). Its second year's new bills are
    numbered above the first year's last and read by the adapter itself as they are filed (the
    hub), so a bill only Open States holds is a first-year bill. '2026' -> '20261', the regular
    session. '2026S1' -> '20262': LIS numbers the year's sessions 1 (regular), 2 (special session
    I), 3 (special session II)."""
    if m := _TERM.match(session):
        return f"{m[1]}1"
    if re.fullmatch(r"\d{4}", session):
        return f"{session}1"
    if m := _SPECIAL.match(session):
        return f"{m[1]}{int(m[2]) + 1}"
    return None


def open_states_key(session: str, bill_type: str, number: int) -> str | None:
    """The adapter's source key for an Open States bill: '<LIS code>/<type><number>'."""
    code = lis_code(session)
    return f"{code}/{bill_type}{number}" if code else None


def sessions(conn: Any) -> list[str]:
    """The latest two-year term with bills, and the special sessions of its years."""
    cur = conn.cursor()
    cur.execute(
        "select s.identifier from core.sessions s where s.jurisdiction_id = %s"
        " and s.kind = 'biennium' and exists (select 1 from core.bills b where b.session_id = s.id)"
        " order by s.identifier desc limit 1",
        (VA,),
    )
    row = cur.fetchone()
    if row is None:
        conn.commit()
        return []
    term = str(row[0])
    years = term.split("-")
    cur.execute(
        "select s.identifier from core.sessions s where s.jurisdiction_id = %s"
        " and s.kind = 'special' and left(s.identifier, 4) = any(%s)"
        " and exists (select 1 from core.bills b where b.session_id = s.id)"
        " order by s.identifier",
        (VA, years),
    )
    out = [term] + [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    return out


def legislation_ids(conn: Any, store: RawStore) -> dict[tuple[str, str], int]:
    """(LIS session code, bill number) -> LegislationID, from every history answer stored (the
    newest copy of each URL). An answer the store has lost, or that does not parse, names
    nothing."""
    from kestrel_ingest.adapters.va_lis.parse import SOURCE

    cur = conn.cursor()
    cur.execute(
        "select distinct on (url) object_key from ingest.raw_objects"
        " where source = %s and url like %s and http_status = 200"
        " order by url, fetched_at desc, id desc",
        (SOURCE, f"%{_HISTORY}%"),
    )
    keys = [str(k) for (k,) in cur.fetchall()]
    conn.commit()
    out: dict[tuple[str, str], int] = {}
    for object_key in keys:
        try:
            doc = json.loads(store.get(object_key))
        except Exception:  # noqa: BLE001 - a lost or broken answer names no bill
            continue
        rows = doc.get("LegislationEvents") if isinstance(doc, dict) else None
        for r in rows if isinstance(rows, list) else ():
            if not isinstance(r, dict):
                continue
            code, number = r.get("SessionCode"), r.get("LegislationNumber")
            lid = r.get("LegislationID")
            if isinstance(code, str) and isinstance(number, str) and isinstance(lid, int):
                out.setdefault((code, number.strip().upper()), lid)
    return out


def pages(conn: Any, store: RawStore) -> list[tuple[str, str]]:
    """(source key, history URL under the bill's own code) of every covered bill whose
    LegislationID the stored answers give: the page fill's list."""
    from kestrel_ingest.adapters.va_lis.parse import events_url

    ids = legislation_ids(conn, store)
    out = []
    for _, key in held(conn, READER):
        code, _, number = key.partition("/")
        lid = ids.get((code, number))
        if lid is not None:
            out.append((key, events_url(lid, code)))
    return out


def page_error(body: bytes) -> str | None:
    """Why a fetched 200 answer is not a bill history, or None: the page fill's check."""
    try:
        doc = json.loads(body)
    except ValueError:
        return "not a history answer (not JSON)"
    rows = doc.get("LegislationEvents") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not rows:
        return "not a history answer (no LegislationEvents)"
    return None


READER = Reader(
    "va-lis", VA, _read, OpenStatesBills(NOTE_TYPES, open_states_key, sessions=sessions)
)
