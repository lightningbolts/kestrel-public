"""Parse Virginia LIS payloads into bill snapshots (K-116, decision 0233).

Three official, free, keyless sources (decision 0092), each the Division of Legislative
Automated Systems' own:

* **The public history API**, `lis.virginia.gov/LegislationEvent/api/
  GetPublicLegislationEventHistoryListAsync?LegislationId=<id>&sessionCode=<code>`: every
  history event of one bill, with its time, chamber, committee, vote tally and text links. It is
  the only source of a bill's actions here, so a bill's action list never flips between two
  sources' wordings (the HISTORY.CSV text differs: it adds "Placed on ... Agenda" lines the
  public API hides). A bill carried over from the year before keeps its LegislationID, and the
  API words some events by the session code it is asked for ("continuing to 2027" read as
  2026, "to 2028" read as 2027), so a bill is always read under its own session's code.
* **The hub** (`hub.py`): each `ReceiveEvent` message carries the same event rows.
* **The blob CSVs**, `lis.blob.core.windows.net/lisfiles/<code>/BILLS.CSV` and `HISTORY.CSV`:
  every bill's title, patron and introduction date, and a per-bill fingerprint that shows which
  bills changed while the hub was away (gap fill).

LIS session codes are the year and a sequence: 20271 is the 2027 regular session, 20262 the
2026 special session I. Open States stores Virginia's regular sessions as '2026', '2027', so
the code maps to that identifier and this adapter's bills are the same core rows (decision
0014). Special sessions are not read yet (decision 0233).

The API is undocumented, behind the LIS web site: `parse_events` checks the shape of every row
and raises `ShapeChanged` instead of writing bad rows (decision 0149, section 1 rule 9).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast

from kestrel_ingest.adapters.va_lis.fiscal import Impact, impacts, links
from kestrel_ingest.openstates.numbering import year_key_session
from kestrel_ingest.snapshot import ActionClass, ActionSnap, BillSnapshot, SponsorSnap, VersionSnap

SOURCE = "va-lis"
TZ = "America/New_York"
VA = "ocd-jurisdiction/country:us/state:va/government"
API = "https://lis.virginia.gov"
BLOB = "https://lis.blob.core.windows.net/lisfiles"

# Measure types and the chamber that numbers them. HR and SR are one chamber's resolutions.
TYPES: dict[str, str] = {
    "HB": "va-lower",
    "HJ": "va-lower",
    "HR": "va-lower",
    "SB": "va-upper",
    "SJ": "va-upper",
    "SR": "va-upper",
}
SIMPLE = {"HR", "SR"}
CHAMBERS = {"H": "va-lower", "S": "va-upper"}
_NUMBER = re.compile(r"^(HB|HJ|HR|SB|SJ|SR)0*([1-9]\d*)$")


class NotABill(ValueError):
    pass


class ShapeChanged(ValueError):
    """The undocumented API changed shape: stop rather than write bad rows."""


def csv_url(session: str, file: str) -> str:
    return f"{BLOB}/{session}/{file}"


def events_url(legislation_id: int, session: str) -> str:
    return (
        f"{API}/LegislationEvent/api/GetPublicLegislationEventHistoryListAsync"
        f"?LegislationId={legislation_id}&sessionCode={session}"
    )


def bill_page(session: str, number: str) -> str:
    return f"{API}/bill-details/{session}/{number}"


def session_identifier(code: str) -> str:
    """'20271' -> '2027', the core.sessions identifier Open States uses for Virginia's regular
    session. A special session (a last digit above 1) has no mapping yet."""
    if not re.fullmatch(r"\d{4}1", code):
        raise ValueError(f"not a Virginia regular session code: {code!r}")
    return code[:4]


def split_number(number: str) -> tuple[str, int]:
    """'HB68' -> ('HB', 68)."""
    m = _NUMBER.match(number.strip().upper())
    if not m:
        raise NotABill(number)
    return m[1], int(m[2])


# --- the blob CSVs ----------------------------------------------------------------------------


@dataclass(frozen=True)
class BillRow:
    number: str  # 'HB68', as LIS writes it
    title: str
    patron_id: str
    patron_name: str
    introduced_on: date | None
    fingerprint: str  # a digest of the whole row: it moves when anything on the row moves


def _text(body: bytes) -> str:
    try:
        return body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return body.decode("cp1252", "replace")


def _us_date(text: str) -> date | None:
    text = text.strip()
    if not text:
        return None
    month, day, year = (int(p) for p in text.split("/"))
    return date(year, month, day)


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


BILLS_COLUMNS = ("Bill_id", "Bill_description", "Patron_id", "Patron_name", "Introduction_date")


def parse_bills_csv(body: bytes) -> dict[str, BillRow]:
    reader = csv.DictReader(io.StringIO(_text(body)))
    missing = [c for c in BILLS_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise ShapeChanged(f"BILLS.CSV lacks {missing}")
    out: dict[str, BillRow] = {}
    for row in reader:
        number = row["Bill_id"].strip().upper()
        try:
            split_number(number)
        except NotABill:
            continue
        out[number] = BillRow(
            number=number,
            title=" ".join(row["Bill_description"].split()),
            patron_id=row["Patron_id"].strip(),
            patron_name=" ".join(row["Patron_name"].split()),
            introduced_on=_us_date(row["Introduction_date"]),
            fingerprint=_digest(*(str(v or "") for v in row.values())),
        )
    return out


def history_fingerprints(body: bytes) -> dict[str, str]:
    """Per bill, a digest of its HISTORY.CSV rows, so a new line that leaves BILLS.CSV as it was
    (a fiscal impact statement, a subcommittee assignment) still shows the bill changed."""
    reader = csv.reader(io.StringIO(_text(body)))
    header = next(reader, [])
    if header[:3] != ["Bill_id", "History_date", "History_description"]:
        raise ShapeChanged(f"HISTORY.CSV header is {header[:4]}")
    rows: dict[str, list[str]] = defaultdict(list)
    for row in reader:
        if len(row) >= 3:
            rows[row[0].strip().upper()].append("\x1e".join(row))
    return {number: _digest(*lines) for number, lines in rows.items()}


# --- history events (the API and the hub) ---------------------------------------------------


@dataclass(frozen=True)
class TextLink:
    text_id: int
    label: str
    url: str


@dataclass(frozen=True)
class Event:
    event_id: int
    legislation_id: int
    number: str  # 'HB68'
    session: str  # the session code the event belongs to
    chamber_code: str | None  # 'H', 'S', or None (the Governor)
    actor_type: str | None  # 'House', 'Senate', 'Governor'
    event_code: str
    at: datetime  # Eastern wall time, as LIS gives it (no offset)
    description: str
    committee: str | None
    sequence: int
    live: bool  # public and not deleted
    texts: tuple[TextLink, ...] = ()
    impacts: tuple[Impact, ...] = ()  # its Fiscal Impact Statements (decision 0529)

    @property
    def fingerprint(self) -> str:
        return _digest(str(self.event_id), self.at.isoformat(), self.description, str(self.live))


_REQUIRED = {
    "LegislationEventID": int,
    "LegislationID": int,
    "LegislationNumber": str,
    "SessionCode": str,
    "EventCode": str,
    "EventDate": str,
    "Description": str,
}


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text[:19])


def _texts(row: dict[str, Any]) -> tuple[TextLink, ...]:
    out: list[TextLink] = []
    for ref in row.get("BillHistoryReferences") or ():
        if not isinstance(ref, dict) or ref.get("ActionReferenceType") != "PDF":
            continue
        text_id, url = ref.get("LegislationTextID"), ref.get("BillHistoryLink")
        if not isinstance(text_id, int) or not isinstance(url, str) or not url:
            continue
        label = " ".join(str(ref.get("ReferenceText") or ref.get("SponsorName") or "").split())
        out.append(TextLink(text_id, label or "Text", url))
    return tuple(out)


def parse_event(row: Any) -> Event:
    if not isinstance(row, dict):
        raise ShapeChanged(f"an event is a {type(row).__name__}, not an object")
    for key, kind in _REQUIRED.items():
        if not isinstance(row.get(key), kind):
            raise ShapeChanged(f"event field {key} is {row.get(key)!r}")
    chamber = row.get("ChamberCode")
    try:
        at = _when(row["EventDate"])
    except ValueError as e:
        raise ShapeChanged(f"EventDate {row['EventDate']!r}") from e
    return Event(
        event_id=row["LegislationEventID"],
        legislation_id=row["LegislationID"],
        number=row["LegislationNumber"].strip().upper(),
        session=row["SessionCode"],
        chamber_code=chamber if chamber in CHAMBERS else None,
        actor_type=row.get("ActorType") if isinstance(row.get("ActorType"), str) else None,
        event_code=row["EventCode"],
        at=at,
        description=" ".join(row["Description"].split()),
        committee=(row.get("CommitteeName") or None),
        sequence=int(row.get("Sequence") or 0),
        live=row.get("DeletionDate") is None and row.get("IsPublic", True) is not False,
        texts=_texts(row),
        impacts=impacts(row),
    )


def parse_events(rows: Any) -> list[Event]:
    if not isinstance(rows, list):
        raise ShapeChanged(f"events are a {type(rows).__name__}, not a list")
    return [parse_event(r) for r in rows]


def parse_history(status: int, body: bytes) -> list[Event] | None:
    """The history API's answer. None when LIS has no bill under the id: it answers 400 with
    `ResourceNotFound` (a missing id) or 204."""
    if status == 204 or not body.strip():
        return None
    doc = json.loads(body)
    if status == 400 and isinstance(doc, dict) and doc.get("ResourceNotFound"):
        return None
    if status != 200 or not isinstance(doc, dict) or "LegislationEvents" not in doc:
        raise ShapeChanged(f"history answered {status}: {body[:120]!r}")
    return parse_events(doc["LegislationEvents"])


# --- classification ---------------------------------------------------------------------------

# Virginia's history wording (HISTORY.CSV 20261, 65,000 lines), first match wins. A committee
# "Left in" or "Continued to" a later session is not a death on its own: Virginia carries a
# continued bill over, and "left in committee" in the first year can still be continued.
_RULES: tuple[tuple[re.Pattern[str], tuple[ActionClass, ...]], ...] = tuple(
    (re.compile(p, re.I), cast(tuple[ActionClass, ...], c))
    for p, c in (
        (
            r"^(prefiled and ordered printed|presented and ordered printed|presented\b)",
            ("introduction",),
        ),
        (r"^(referred to committee|rereferred to)", ("referral-committee",)),
        (
            r"^reported from .* (and rereferred|rereferred) to",
            ("committee-passage", "referral-committee"),
        ),
        (r"^reported from", ("committee-passage",)),
        (r"^(failed to report|reported from .* failed|left in )", ("committee-failure",)),
        (r"^continued to \S+ in", ("deferral",)),
        (r"^read first time", ("reading-1",)),
        (r"^constitutional reading dispensed \(on 1st reading\)", ("reading-1",)),
        (r"^read second time", ("reading-2",)),
        (r"^constitutional reading dispensed.*\(on 2nd reading\)", ("reading-2",)),
        (r"^read third time and passed", ("reading-3", "passage")),
        (r"^read third time and (defeated|failed)", ("reading-3", "failure")),
        (r"^read third time", ("reading-3",)),
        (r"^passed (house|senate)\b", ("passage",)),
        (r"^(defeated|failed to pass) (by|in)\b", ("failure",)),
        (
            r"^(house|senate) (substitute|amendments?) .*agreed to by (house|senate)",
            ("concurrence",),
        ),
        (r"^(house|senate) concurred in", ("concurrence",)),
        (r"^(house|senate) (rejected|refused)", ("failure",)),
        (r"^(agreed to by (house|senate))", ("passage",)),
        (r"^enrolled bill communicated to governor", ("executive-receipt",)),
        (r"^approved by governor", ("executive-signature",)),
        (r"^vetoed by governor", ("executive-veto",)),
        (r"^(passed|enacted)\b.*notwithstanding the objections", ("veto-override-passage",)),
        (
            r"^stricken from docket|^stricken at request of patron|^withdrawn by patron",
            ("withdrawal",),
        ),
        (r"^incorporated (by|into)", ("withdrawal",)),
    )
)


def classify(description: str) -> tuple[ActionClass, ...]:
    for pattern, classes in _RULES:
        if pattern.search(description):
            return classes
    return ()


def _actor(e: Event) -> str:
    if e.actor_type == "Governor":
        return "executive"
    if e.committee:
        return "committee"
    return "chamber" if e.chamber_code else "other"


# --- the snapshot -----------------------------------------------------------------------------


def snapshot(session: str, row: BillRow, events: list[Event]) -> BillSnapshot:
    """One bill: BILLS.CSV's fields and the history API's live events."""
    bill_type, number = split_number(row.number)
    live = sorted(
        (e for e in events if e.live),
        key=lambda e: (e.at.date(), e.sequence, e.event_id),
    )
    actions = tuple(
        ActionSnap(
            acted_on=e.at.date(),
            chamber_id=CHAMBERS.get(e.chamber_code or ""),
            actor=_actor(e),  # type: ignore[arg-type]
            description=e.description,
            classification=classify(e.description),
            committee_ref=e.committee,
        )
        for e in live
    )
    versions: dict[int, VersionSnap] = {}
    for e in live:
        for t in e.texts:
            versions.setdefault(
                t.text_id,
                VersionSnap(
                    source_version_key=f"text/{t.text_id}",
                    version_label=t.label,
                    version_date=e.at.date(),
                    url=t.url,
                    media_type="application/pdf",
                ),
            )
    chamber = TYPES[bill_type]
    sponsors = (
        (
            SponsorSnap(
                name_raw=row.patron_name,
                kind="primary",
                ordinal=1,
                source_member_id=row.patron_id or None,
                chamber_id=CHAMBERS.get(row.patron_id[:1]) if row.patron_id else None,
            ),
        )
        if row.patron_name
        else ()
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{row.number}",
        jurisdiction_id=VA,
        # The General Assembly continues a bill from the even year into the odd one under its
        # number, so a bill is keyed by the two-year term (decision 0389).
        session_identifier=year_key_session("va", int(session_identifier(session)), bill_type),
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id=chamber,
        title=row.title or f"{bill_type} {number}",
        introduced_on=row.introduced_on,
        actions=actions,
        versions=tuple(versions.values()),
        sponsors=sponsors,
        simple_resolution=bill_type in SIMPLE,
        fiscal_links=links((i for e in live for i in e.impacts), session),  # decision 0529
    )
