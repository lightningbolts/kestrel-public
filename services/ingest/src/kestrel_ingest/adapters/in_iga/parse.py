"""IGA API payloads into a BillSnapshot (K-127, decision 0163).

A bill is two responses: the bill (`/{session}/bills/{name}`: title, origin chamber, authors and
sponsors, versions, the latest version's digest and subjects) and its actions (the bill's
`actions.link`, paged like every listing: `{"items": [...], "nextLink": ...}`).

Identity (rule 6): Indiana numbers its bills each year, so a bill is its session year ('2027',
the core.sessions identifier Open States uses), its type and its number. The API writes
concurrent and joint resolutions as HC, SC, HJ and SJ; the site and Open States write HCR, SCR,
HJR and SJR, and so does Kestrel, so both sources land on one row (decision 0014).

Roll calls are not read here. The API gives a roll call's yeas and nays but its member votes
only in a PDF, and the Open States Indiana run already reads those PDFs; it keeps adding the
roll calls (a secondary source adds the roll calls the primary lacks, decision 0014).

An action's date is the date part of the API's `date`, and an action that names the governor
has no chamber: the same date, chamber and text as Open States, so the action hash (rule 8)
dedupes the two. Every field this parser needs is checked as it is read: a missing one raises
`ShapeChanged` and the bill fails with an error instead of writing a wrong row.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date
from typing import Any, Literal

from kestrel_ingest.adapters.in_iga import endpoints
from kestrel_ingest.identity import BillKey
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "in-iga"
IN = "ocd-jurisdiction/country:us/state:in/government"
TZ = "America/Indiana/Indianapolis"
LOWER = "in-lower"
UPPER = "in-upper"

# The API's type letters -> Kestrel's (Open States's and the site's), the chamber, the kind.
BILL_TYPES: dict[str, tuple[str, str, str]] = {
    "HB": ("HB", LOWER, "bill"),
    "SB": ("SB", UPPER, "bill"),
    "HR": ("HR", LOWER, "resolution"),
    "SR": ("SR", UPPER, "resolution"),
    "HC": ("HCR", LOWER, "concurrent resolution"),
    "HCR": ("HCR", LOWER, "concurrent resolution"),
    "SC": ("SCR", UPPER, "concurrent resolution"),
    "SCR": ("SCR", UPPER, "concurrent resolution"),
    "HJ": ("HJR", LOWER, "joint resolution"),
    "HJR": ("HJR", LOWER, "joint resolution"),
    "SJ": ("SJR", UPPER, "joint resolution"),
    "SJR": ("SJR", UPPER, "joint resolution"),
}
SIMPLE_RESOLUTION_TYPES = {"HR", "SR"}
_NAME = re.compile(r"^([A-Z]{2,3})0*(\d+)$")
# A bill name anywhere in an agenda or calendar: 'HB1001', 'HB 1001', 'SJR 2'.
_NAME_IN_TEXT = re.compile(r"\b([HS](?:B|R|CR|JR|C|J))\s?0*([1-9]\d{0,3})\b")

# Action text -> classes, in order; the first match wins. Indiana's own wording: 'First
# reading: referred to Committee on Judiciary', 'Committee report: amend do pass, adopted',
# 'Third reading: passed; Roll Call 45: yeas 95, nays 0', 'Signed by the Governor'.
_ACTIONS: list[tuple[re.Pattern[str], tuple[ActionClass, ...]]] = [
    (re.compile(r"^signed by the governor", re.I), ("executive-signature",)),
    (re.compile(r"^vetoed by the governor", re.I), ("executive-veto",)),
    (re.compile(r"^(?:presented|sent|delivered) to the governor", re.I), ("executive-receipt",)),
    (re.compile(r"^veto overridden", re.I), ("veto-override-passage",)),
    (re.compile(r"^veto sustained", re.I), ("veto-override-failure",)),
    (re.compile(r"^public law \d+", re.I), ("became-law",)),
    (re.compile(r"^authored by\b", re.I), ("introduction",)),
    (
        re.compile(r"^first reading:.*\breferred to (?:the )?committee on\b", re.I),
        ("reading-1", "referral-committee"),
    ),
    (re.compile(r"^first reading:.*\badopted\b", re.I), ("reading-1", "passage")),
    (re.compile(r"^first reading\b", re.I), ("reading-1",)),
    (
        re.compile(r"^committee report:.*\bdo not pass\b", re.I),
        ("committee-passage-unfavorable",),
    ),
    (re.compile(r"^committee report:.*\bdo pass\b", re.I), ("committee-passage-favorable",)),
    (re.compile(r"^committee report\b", re.I), ("committee-passage",)),
    (re.compile(r"^second reading:.*\bamended\b", re.I), ("reading-2", "amendment-passage")),
    (re.compile(r"^second reading\b", re.I), ("reading-2",)),
    (re.compile(r"^reread second time\b", re.I), ("reading-2",)),
    (
        re.compile(r"^(?:third reading|reread third time):.*\bpassed\b", re.I),
        ("reading-3", "passage"),
    ),
    (
        re.compile(r"^(?:third reading|reread third time):.*\bfailed\b", re.I),
        ("reading-3", "failure"),
    ),
    (re.compile(r"^(?:third reading|reread third time)\b", re.I), ("reading-3",)),
    (re.compile(r"\bconcurred in (?:the )?(?:house|senate) amendments\b", re.I), ("concurrence",)),
    (re.compile(r"^(?:adopted|resolution adopted)\b", re.I), ("passage",)),
    (re.compile(r"^referred to the (?:house|senate)\b", re.I), ("receipt",)),
    (
        re.compile(
            r"^(?:recommitted|reassigned|referred|committed) to (?:the )?committee on\b", re.I
        ),
        ("referral-committee",),
    ),
    (re.compile(r"^(?:withdrawn|bill withdrawn)\b", re.I), ("withdrawal",)),
]
_COMMITTEE = re.compile(r"\bcommittee on (.+?)(?:\s+pursuant to\b.*)?$", re.I)
Actor = Literal["chamber", "committee", "executive", "other"]


class ShapeChanged(ValueError):
    """An IGA API response no longer has the shape this parser reads."""


def _get(obj: Any, *path: str) -> Any:
    for name in path:
        if not isinstance(obj, dict) or name not in obj:
            raise ShapeChanged(f"no {'.'.join(path)} in the IGA API response")
        obj = obj[name]
    return obj


def loads(body: bytes) -> Any:
    try:
        return json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from None


def clean(text: Any) -> str:
    return " ".join(str(text or "").split())


def session_year(today: date) -> str:
    """The session that covers today. Indiana's session of a year opens with Organization Day
    in November of the year before, and bills are filed for it from then, so from November 1
    the next year's session is followed."""
    return str(today.year + 1 if today.month >= 11 else today.year)


def ref_key(session: str, name: str) -> str:
    return f"{session}/{name}"


def split_name(name: str) -> tuple[str, int]:
    """'HB1001' -> ('HB', 1001); 'HC0001' -> ('HCR', 1)."""
    m = _NAME.match(name.replace(" ", "").upper())
    if not m or m[1] not in BILL_TYPES:
        raise ShapeChanged(f"not an Indiana bill name: {name!r}")
    return BILL_TYPES[m[1]][0], int(m[2])


def canonical(name: str) -> str:
    """The name the runner keys a bill by: 'HB1001', 'HCR1'."""
    bill_type, number = split_name(name)
    return f"{bill_type}{number}"


def bill_key(session: str, name: str) -> BillKey:
    bill_type, number = split_name(name)
    chamber = next(c for t, c, _ in BILL_TYPES.values() if t == bill_type)
    return BillKey(
        jurisdiction_id=IN,
        session_identifier=session,
        chamber_id=chamber,
        bill_type=bill_type,
        base_number=number,
    )


# --- listings -------------------------------------------------------------------------------------


def listing_page(body: bytes) -> tuple[list[tuple[str, str]], str | None]:
    """One page of `/{session}/bills`: (canonical name, link) pairs and the next page's link."""
    data = loads(body)
    items = _get(data, "items")
    if not isinstance(items, list):
        raise ShapeChanged("items is not a list")
    out = [(canonical(str(_get(i, "billName"))), str(_get(i, "link"))) for i in items]
    nxt = data.get("nextLink") if isinstance(data, dict) else None
    return out, (str(nxt) if nxt and items else None)


def action_page(body: bytes) -> tuple[list[dict[str, Any]], str | None]:
    data = loads(body)
    items = _get(data, "items")
    if not isinstance(items, list):
        raise ShapeChanged("actions.items is not a list")
    nxt = data.get("nextLink") if isinstance(data, dict) else None
    return items, (str(nxt) if nxt and items else None)


def actions_link(body: bytes) -> str | None:
    """The bill's actions link, or None for an empty (vehicle) bill."""
    data = loads(body)
    if not data:
        return None
    return str(_get(data, "actions", "link"))


# --- the day's agendas and calendars (hints) ------------------------------------------------------


def _strings(obj: Any) -> Iterator[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _dates(today: date) -> tuple[str, ...]:
    return (
        today.isoformat(),
        f"{today.month:02d}/{today.day:02d}/{today.year}",
        f"{today.month}/{today.day}/{today.year}",
    )


def todays_items(body: bytes, today: date) -> tuple[list[str], str | None]:
    """The links of a meeting or calendar listing's items that carry today's date in any of
    the forms the API might use, and the next page. The listing's shape is unverified (decision
    0163), so this reads any item with a `link` and a date string, and nothing else."""
    data = loads(body)
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ShapeChanged("the listing has no items")
    forms = _dates(today)
    links = [
        str(item["link"])
        for item in items
        if isinstance(item, dict)
        and item.get("link")
        and any(s.startswith(forms) for s in _strings(item))
    ]
    nxt = data.get("nextLink") if isinstance(data, dict) else None
    return links, (str(nxt) if nxt and items else None)


def bills_named(body: bytes) -> set[str]:
    """Every bill name in one meeting or calendar: its agenda, whatever its shape."""
    out: set[str] = set()
    for text in _strings(loads(body)):
        for m in _NAME_IN_TEXT.finditer(text.upper()):
            prefix = m[1]
            if prefix in BILL_TYPES:
                out.add(f"{BILL_TYPES[prefix][0]}{int(m[2])}")
    return out


# --- one bill -------------------------------------------------------------------------------------


def classify(text: str) -> tuple[ActionClass, ...]:
    for pattern, classes in _ACTIONS:
        if pattern.search(text):
            return classes
    return ()


def _chamber(item: dict[str, Any]) -> str:
    name = str(_get(item, "chamber", "name")).lower()
    if name == "house":
        return LOWER
    if name == "senate":
        return UPPER
    raise ShapeChanged(f"unknown chamber {name!r}")


def _action(item: dict[str, Any], first: bool) -> ActionSnap | None:
    text = clean(_get(item, "description"))
    raw_date = item.get("date")
    if not raw_date or not text:
        return None
    classes = classify(text)
    if first and "introduction" not in classes and ("reading-1" in classes or not classes):
        classes = ("introduction", *classes)
    executive = "governor" in text.lower()
    committee = _COMMITTEE.search(text) if "referral-committee" in classes else None
    actor: Actor = (
        "executive"
        if executive
        else "committee"
        if any(c.startswith("committee-passage") for c in classes)
        else "chamber"
    )
    return ActionSnap(
        acted_on=date.fromisoformat(str(raw_date).replace("T", " ").split()[0]),
        chamber_id=None if executive else _chamber(item),
        actor=actor,
        description=text,
        classification=classes,
        committee_ref=clean(committee[1]) if committee else None,
    )


def _person(p: dict[str, Any]) -> tuple[str, str | None]:
    name = clean(f"{p.get('firstName') or ''} {p.get('lastName') or ''}")
    link = str(p.get("link") or "").rstrip("/")
    return name, (link.rsplit("/", 1)[-1] or None) if link else None


def _sponsors(bill: dict[str, Any], origin: str) -> list[SponsorSnap]:
    other = UPPER if origin == LOWER else LOWER
    out: list[SponsorSnap] = []
    seen: set[tuple[str, str]] = set()
    for block, kind, chamber in (
        ("authors", "primary", origin),
        ("coauthors", "cosponsor", origin),
        ("sponsors", "primary", other),
        ("cosponsors", "cosponsor", other),
    ):
        for p in bill.get(block) or []:
            name, member = _person(p)
            if not name or (name, chamber) in seen:
                continue
            seen.add((name, chamber))
            out.append(
                SponsorSnap(
                    name_raw=name,
                    kind=kind,  # type: ignore[arg-type]
                    ordinal=len(out) + 1,
                    source_member_id=member,
                    chamber_id=chamber,
                )
            )
    return out


def _version_date(v: dict[str, Any]) -> date | None:
    for name in ("filed", "created", "printed", "date"):
        value = v.get(name)
        if isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value[:10])
    return None


def _versions(bill: dict[str, Any], year: int, origin: str, resolution: bool) -> list[VersionSnap]:
    out = []
    for v in _get(bill, "versions") or []:
        print_name = str(_get(v, "printVersionName"))
        out.append(
            VersionSnap(
                source_version_key=print_name,
                version_label=clean(v.get("stageVerbose")) or print_name,
                version_date=_version_date(v),
                url=endpoints.version_pdf(
                    year, origin, resolution, str(_get(v, "billName")), print_name
                ),
                media_type="application/pdf",
            )
        )
    return out


def parse_bill(
    bill_body: bytes, action_bodies: list[bytes], *, session: str, today: date
) -> BillSnapshot | None:
    """The bill and its action pages as one snapshot. None for an empty (vehicle) bill."""
    bill = loads(bill_body)
    if not bill:
        return None
    if not isinstance(bill, dict):
        raise ShapeChanged("the bill is not an object")
    name = str(_get(bill, "billName"))
    key = bill_key(session, name)
    origin_word = str(_get(bill, "originChamber")).lower()
    origin = {"house": LOWER, "senate": UPPER}.get(origin_word)
    if origin != key.chamber_id:
        raise ShapeChanged(f"{name}: origin chamber {origin_word!r} does not match its type")
    kind = next(k for t, _, k in BILL_TYPES.values() if t == key.bill_type)
    resolution = kind != "bill"
    year = int(bill.get("year") or session)
    latest = bill.get("latestVersion") or {}

    items: list[dict[str, Any]] = []
    for body in action_bodies:
        page, _ = action_page(body)
        items.extend(page)
    actions: list[ActionSnap] = []
    for item in items:
        if not isinstance(item, dict):
            raise ShapeChanged("an action is not an object")
        action = _action(item, first=not actions)
        if action is not None:
            actions.append(action)
    title = clean(bill.get("description"))
    if not title or "NoneNone" in title:
        title = clean(latest.get("shortDescription"))
    identifier = f"{key.bill_type} {key.base_number}"
    subjects = tuple(
        dict.fromkeys(clean(s.get("entry")) for s in latest.get("subjects") or [] if s.get("entry"))
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=ref_key(session, f"{key.bill_type}{key.base_number}"),
        jurisdiction_id=IN,
        session_identifier=session,
        bill_type=key.bill_type,
        base_number=key.base_number,
        identifier=identifier,
        origin_chamber_id=origin,
        title=title or identifier,
        description=clean(latest.get("digest")) or None,
        classification=(kind,),
        subjects=subjects,
        introduced_on=actions[0].acted_on if actions else None,
        actions=tuple(actions),
        versions=tuple(_versions(bill, year, origin_word, resolution)),
        sponsors=tuple(_sponsors(bill, origin)),
        simple_resolution=key.bill_type in SIMPLE_RESOLUTION_TYPES,
        # Indiana bills do not carry over: a bill short of final dies with its year.
        session_ended=today.year > int(session),
    )
