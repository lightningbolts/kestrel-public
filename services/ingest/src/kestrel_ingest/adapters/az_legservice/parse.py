"""Arizona legservice responses into a BillSnapshot (K-488, decision 0540).

Every response is a SOAP envelope whose `<Op>Result` holds untyped XML (the WSDL says only
`<s:any/>`). The shapes here are the recorded ones (`tests/fixtures/az_legservice`, recorded
2026-12-04 with `record.py`): `BillInfo` is one `BILL` element (`Bill_Number` and the dated
fields such as `House_1st_Read`, `Governor_Action`, with `SPONSOR`, `DOC` and `TRANSMIT_TO`
children), `StandingByBillNum` is one `S` element per committee referral, and
`FloorActionsByBill` is one `TRAN` element per floor action with its `VOTE`s. Listings and
`Sessions` are read as flat records whose field names match without regard to case or
underscores. A field this parser needs that is missing raises `ShapeChanged`, and the bill
fails with an error instead of writing a wrong row (decision 0149, section 1.9).

A bill is three calls: `BillInfo` (title, the dated reading fields, the governor's action,
transmittals, sponsors, documents), `StandingByBillNum` (committee reports) and
`FloorActionsByBill` (Committee of the Whole, third and final reading, concurrence).

`BillInfo`'s `DOC`s are the bill's current document list, the same list `DocumentsByBillNum`
builds up as a log of added, updated and deleted rows (checked on all eight recorded bills,
decision 0546). Type B are the versions, whose files the text worker fetches; type F are the
Joint Legislative Budget Committee's fiscal notes, written as link-only packages (`az-jlbc`).
Types A and P (adopted and proposed amendments) and S (summaries and fact sheets) are stored raw
with the bill and not written yet: no snapshot field holds them.

The service gives no chamber on a committee or floor row. A row's chamber is where the bill
was then: its own chamber until the first transmittal to the other, and so on (`TRANSMIT_TO`
carries the time). A floor row with a roll call is the Senate when 30 or fewer members voted
and the House otherwise (Arizona's chambers have 30 and 60 members), which also covers the
conference and final votes no transmittal records.

Identity (rule 6): Arizona numbers bills per session, so a bill is the Open States session
identifier ('58th-1st-regular'), its type and its number. Actions use the descriptions,
chambers and dates Open States stores for Arizona ('House First Reading.', 'DPA/SE',
'Transmit to Senate' on the sending chamber, 'Signed by Governor' with no chamber), so the
action hash (rule 8) dedupes the two sources (decision 0014). Roll calls stay with Open States
for now (decision 0540).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from kestrel_ingest.identity import BillKey
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    FiscalLinkSnap,
    SponsorSnap,
    VersionSnap,
)

SOURCE = "az-legservice"
AZ = "ocd-jurisdiction/country:us/state:az/government"
TZ = "America/Phoenix"
LOWER = "az-lower"
UPPER = "az-upper"
SITE = "https://www.azleg.gov"

# Type -> (chamber, Open States classification), as Kestrel stores Arizona's bills.
BILL_TYPES: dict[str, tuple[str, str]] = {
    "HB": (LOWER, "bill"),
    "SB": (UPPER, "bill"),
    "HCR": (LOWER, "concurrent resolution"),
    "SCR": (UPPER, "concurrent resolution"),
    "HJR": (LOWER, "joint resolution"),
    "SJR": (UPPER, "joint resolution"),
    "HR": (LOWER, "resolution"),
    "SR": (UPPER, "resolution"),
    "HCM": (LOWER, "concurrent memorial"),
    "SCM": (UPPER, "concurrent memorial"),
    "HM": (LOWER, "memorial"),
    "SM": (UPPER, "memorial"),
}
SIMPLE_TYPES = {"HR", "SR", "HM", "SM"}  # one chamber's measure
_NAME = re.compile(r"^(H|S)(B|CR|JR|R|CM|M)0*(\d{1,5})$")

# The dated fields of a bill: field -> (description, classes, chamber). 'origin' is the bill's
# own chamber. The descriptions are Open States's, word for word, so the hashes match.
DATED: dict[str, tuple[str, tuple[ActionClass, ...], str]] = {
    "house1stread": ("House First Reading.", ("reading-1",), LOWER),
    "house1stwaived": ("House First Reading Waived", ("reading-1",), LOWER),
    "house2ndread": ("House Second Reading", ("reading-2",), LOWER),
    "house2ndwaived": ("House Second Reading Waived.", ("reading-2",), LOWER),
    "houseconsentcalendardate": ("House Placed on Consent Calendar", (), LOWER),
    "requestforenactment": ("Request for Enactment", (), "origin"),
    "senate1stread": ("Senate First Reading", ("reading-1",), UPPER),
    "senate1stwaived": ("Senate First Reading Waived", ("reading-1",), UPPER),
    "senate2ndread": ("Senate Second Reading", ("reading-2",), UPPER),
    "senate2ndwaived": ("Senate Second Reading Waived", ("reading-2",), UPPER),
    "vetooverride": ("Veto Overridden", ("veto-override-passage",), "origin"),
}

# A committee or floor report's action code -> its classes (as Open States classifies them).
REPORTS: dict[str, ActionClass] = {
    "PASSED": "passage",
    "FAILED": "failure",
    "DPA/SE": "amendment-passage",
    "DPA": "amendment-passage",
    "DP": "passage",
    "FP": "passage",
    "INTRO": "introduction",
    "AMEND": "amendment-introduction",
    "W/D": "withdrawal",
}
BODIES = {"H": LOWER, "S": UPPER}
TRANSMIT = {"H": "House", "S": "Senate", "G": "Governor", "SS": "Secretary of State"}
GOVERNOR = {"S": True, "SIGNED": True, "V": False, "VETOED": False}  # Governor_Action
PRIMARY = {"P", "PZ"}  # SPONSOR Type: P prime, PZ prime (zero-cost), C cosponsor
COW = {"COW", "ADDCOW"}  # Committee of the Whole: a report, not a recorded passage
SENATE_SEATS = 30
Actor = Literal["chamber", "committee", "executive", "other"]


class ShapeChanged(ValueError):
    """A legservice response no longer has the shape this parser reads."""


# --- the envelope and its records -----------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _key(name: str) -> str:
    """A field name as records key it: 'Bill_Number', 'BillNumber' -> 'billnumber'."""
    return _local(name).replace("_", "")


@dataclass(frozen=True)
class Record:
    """One flat element of a result: its tag and its leaf fields (child elements and
    attributes), keyed in lower case without underscores."""

    tag: str
    fields: Mapping[str, str]

    def get(self, *names: str) -> str | None:
        for name in names:
            value = self.fields.get(_key(name))
            if value is not None and value.strip():
                return " ".join(value.split())
        return None

    def need(self, *names: str) -> str:
        value = self.get(*names)
        if value is None:
            raise ShapeChanged(f"no {'/'.join(names)} in a {self.tag} record")
        return value


def result(body: bytes, op: str) -> ET.Element:
    """The `<op>Result` element of a response. An empty result (no rows) is an element with
    no children."""
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise ShapeChanged(f"{op}: not XML: {e}") from None
    want = f"{op}result".lower()
    for el in root.iter():
        if _local(el.tag) == want:
            # Some ASP.NET services return the XML as escaped text in the result.
            text = (el.text or "").strip()
            if len(el) == 0 and text.startswith("<"):
                try:
                    inner = ET.fromstring(text)
                except ET.ParseError as e:
                    raise ShapeChanged(f"{op}: the result text is not XML: {e}") from None
                wrapper = ET.Element(el.tag)
                wrapper.append(inner)
                return wrapper
            return el
        if _local(el.tag) == "fault":
            raise ShapeChanged(f"{op}: a SOAP fault")
    raise ShapeChanged(f"no {op}Result in the response")


def _is_schema(el: ET.Element) -> bool:
    return el.tag.startswith("{http://www.w3.org/2001/XMLSchema}")


def records(el: ET.Element) -> list[Record]:
    """Every element under `el` that carries data of its own: leaf children or attributes,
    in document order. A DataSet's inline schema is skipped."""
    out: list[Record] = []

    def own(node: ET.Element) -> dict[str, str]:
        # xsi:nil and the DataSet's diffgram attributes are not data.
        return {
            _key(k): v
            for k, v in node.attrib.items()
            if not k.startswith(("{http://www.w3", "{urn:schemas-microsoft-com"))
        }

    def walk(node: ET.Element) -> None:
        if _is_schema(node):
            return
        leaves = {
            _key(c.tag): (c.text or "")
            for c in node
            if len(c) == 0 and not own(c) and not _is_schema(c)
        }
        attrs = own(node)
        if node is not el and (leaves or attrs):
            out.append(Record(_local(node.tag), {**attrs, **leaves}))
        for child in node:
            if len(child) > 0 or own(child):
                walk(child)

    walk(el)
    return out


def rows(body: bytes, op: str) -> list[Record]:
    return records(result(body, op))


def clean(text: str | None) -> str:
    return " ".join((text or "").split())


def parse_date(value: str | None) -> date | None:
    """'2026-01-12T00:00:00', '2026-01-12', '1/12/2026 12:00:00 AM'. A placeholder ('true',
    '0001-01-01') is no date."""
    if not value:
        return None
    value = value.strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", value)
    if m:
        out = date(int(m[1]), int(m[2]), int(m[3]))
    else:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", value)
        if not m:
            return None
        out = date(int(m[3]), int(m[1]), int(m[2]))
    return None if out.year < 1900 else out


def parse_time(value: str | None) -> datetime | None:
    """'2026-02-24T17:43:11.033' -> a naive Arizona time; anything else is no time."""
    if not value:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", value.strip())
    if not m:
        day = parse_date(value)
        return datetime(day.year, day.month, day.day) if day else None
    y, mo, d, h, mi, sec = (int(g) for g in m.groups())
    out = datetime(y, mo, d, h, mi, sec)
    return None if out.year < 1900 else out


# --- names and sessions ---------------------------------------------------------------------------


def split_name(name: str) -> tuple[str, int]:
    """'HB2001', 'HB 2001', 'hcr2001' -> ('HB', 2001)."""
    m = _NAME.match(name.replace(" ", "").upper())
    if not m:
        raise ShapeChanged(f"not an Arizona bill number: {name!r}")
    return m[1] + m[2], int(m[3])


def canonical(name: str) -> str:
    bill_type, number = split_name(name)
    return f"{bill_type}{number}"


def bill_key(session: str, name: str) -> BillKey:
    bill_type, number = split_name(name)
    return BillKey(
        jurisdiction_id=AZ,
        session_identifier=session,
        chamber_id=BILL_TYPES[bill_type][0],
        bill_type=bill_type,
        base_number=number,
    )


BILL_FIELDS = ("billnumber", "billnum", "number", "billno")
# The listing elements that hold the rows (`<BILLS app="ALIS_XML_Bills" SessionID="131">`).
_WRAPPERS = frozenset({"bills"})


def bill_numbers(body: bytes, op: str) -> list[str]:
    """The bill numbers of a listing (`BillsBySessionID`, `BillsUpdated`), canonical, in order,
    once each. A listing with records but no bill numbers has changed shape. The `BILLS`
    wrapper carries attributes of its own (app, version, SessionID), so it reads as a record;
    it is not a row, and a listing of no bill is only the wrapper (decision 0550)."""
    found = [r for r in rows(body, op) if r.tag.lower() not in _WRAPPERS]
    names: list[str] = []
    for rec in found:
        value = rec.get(*BILL_FIELDS)
        if value is None:
            continue
        try:
            names.append(canonical(value))
        except ShapeChanged:
            continue  # a number of a kind Kestrel does not track (a nomination, say)
    if found and not names:
        raise ShapeChanged(f"{op}: records but no bill numbers")
    return list(dict.fromkeys(names))


_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10,
}  # fmt: skip
_TENS = {"fiftieth": 50, "fifty": 50, "sixtieth": 60, "sixty": 60, "fortieth": 40, "forty": 40}


def _suffix(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def _number(word: str) -> int | None:
    """'58th', '58', 'Fifty-eighth', 'Fiftieth', 'First' -> the number."""
    word = word.lower().strip()
    m = re.match(r"^(\d+)(?:st|nd|rd|th)?$", word)
    if m:
        return int(m[1])
    if word in _ORDINALS:
        return _ORDINALS[word]
    if word in _TENS:
        return _TENS[word]
    tens, _, ones = word.partition("-")
    if tens in _TENS and ones in _ORDINALS:
        return _TENS[tens] + _ORDINALS[ones]
    return None


_LEG = re.compile(r"\b(\d+(?:st|nd|rd|th)?|[A-Za-z]+(?:-[A-Za-z]+)?)\s+Legislature\b", re.I)
_SESS = re.compile(r"\b(\d+(?:st|nd|rd|th)|[A-Za-z]+)\s+(Regular|Special)\s+Session\b", re.I)


def session_identifier(rec: Record) -> str | None:
    """The Open States identifier of a `Sessions` record ('58th-1st-regular'), from its
    legislature and session fields or its name ('Fifty-eighth Legislature - First Regular
    Session'). None when the record does not say."""
    code = re.match(r"^(\d+)([RS])$", (rec.get("session") or "").upper())
    leg_text = rec.get("legislature") or ""
    if code and leg_text.isdigit():
        n_leg, n_sess = int(leg_text), int(code[1])
        kind = "regular" if code[2] == "R" else "special"
        return f"{n_leg}{_suffix(n_leg)}-{n_sess}{_suffix(n_sess)}-{kind}"
    text = " ".join(rec.fields.values())
    leg = None
    if rec.get("legislature"):
        leg = _number(rec.get("legislature") or "")
    if leg is None:
        m = _LEG.search(text)
        leg = _number(m[1]) if m else None
    m = _SESS.search(text)
    if leg is None or not m:
        return None
    nth = _number(m[1])
    if nth is None:
        return None
    return f"{leg}{_suffix(leg)}-{nth}{_suffix(nth)}-{m[2].lower()}"


def sessions(body: bytes) -> dict[str, int]:
    """Open States session identifier -> the service's SessionID, from `Sessions`."""
    out: dict[str, int] = {}
    for rec in rows(body, "Sessions"):
        sid = rec.get("sessionid", "session_id", "id")
        ident = session_identifier(rec)
        if sid and sid.isdigit() and ident:
            out[ident] = int(sid)
    if not out:
        raise ShapeChanged("Sessions: no session with an ID and a name")
    return out


def legislature(year: int) -> int:
    """The Legislature that sits in a year: 2025 and 2026 are the 57th."""
    return (year - 1913) // 2 + 1


def regular_session(today: date) -> tuple[str, int]:
    """The regular session to follow (its identifier and calendar year). Bills for a January
    session are prefiled from mid-November, so from December 1 the next year's is followed."""
    year = today.year + 1 if today.month == 12 else today.year
    leg = legislature(year)
    nth = 1 if year % 2 else 2
    return f"{leg}{_suffix(leg)}-{nth}{_suffix(nth)}-regular", year


def session_name(identifier: str) -> str:
    """'58th-1st-regular' -> '58th Legislature - First Regular Session', as Open States names
    Arizona's sessions."""
    leg, nth, kind = identifier.split("-")
    word = {v: k for k, v in _ORDINALS.items()}[int(nth[:-2])].capitalize()
    return f"{leg} Legislature - {word} {kind.capitalize()} Session"


# --- one bill -------------------------------------------------------------------------------------


def _fields(el: ET.Element) -> dict[str, str]:
    """An element's attributes and leaf children, keyed as records key them."""
    out = {_key(k): v for k, v in el.attrib.items()}
    for child in el:
        if len(child) == 0 and not child.attrib:
            out[_key(child.tag)] = child.text or ""
    return out


def _elements(root: ET.Element, tag: str) -> list[ET.Element]:
    return [el for el in root.iter() if _local(el.tag) == tag.lower()]


def _rec(el: ET.Element) -> Record:
    return Record(_local(el.tag), _fields(el))


def session_start(year: int) -> date:
    """A regular session opens on the second Monday of January (Ariz. Const. art. 4, pt. 2,
    sec. 3)."""
    first = date(year, 1, 1)
    return first + timedelta(days=(7 - first.weekday()) % 7 + 7)


def _filed(bill: Record, origin: str, session_year: int) -> list[ActionSnap]:
    """'Prefiled.' for a bill introduced before its session opened, as Open States stores it.
    A bill introduced during the session has no filing action there."""
    when = parse_date(bill.get("introduceddate"))
    if when is None or when >= session_start(session_year):
        return []
    return [
        ActionSnap(
            acted_on=when, chamber_id=origin, description="Prefiled.", classification=("filing",)
        )
    ]


def _date_actions(bill: Record, origin: str) -> list[ActionSnap]:
    out: list[ActionSnap] = []
    for name, value in bill.fields.items():
        spec = DATED.get(name)
        when = parse_date(value) if spec else None
        if spec is None or when is None:
            continue
        description, classes, chamber = spec
        out.append(
            ActionSnap(
                acted_on=when,
                chamber_id=origin if chamber == "origin" else chamber,
                description=description,
                classification=classes,
            )
        )
    return out


def _governor(bill: Record) -> list[ActionSnap]:
    signed = GOVERNOR.get((bill.get("governoraction") or "").upper())
    when = parse_date(bill.get("governoractiondate"))
    if signed is None or when is None:
        return []
    return [
        ActionSnap(
            acted_on=when,
            chamber_id=None,
            actor="executive",
            description="Signed by Governor" if signed else "Vetoed by Governor",
            classification=("executive-signature",) if signed else ("executive-veto",),
        )
    ]


def _moves(bill_el: ET.Element) -> list[tuple[datetime, str]]:
    """Each transmittal to the other chamber: when, and the chamber it went to."""
    out = []
    for el in _elements(bill_el, "transmit_to"):
        rec = _rec(el)
        when, body = parse_time(rec.get("date")), (rec.get("body") or "").upper()
        if when is not None and body in BODIES:
            out.append((when, BODIES[body]))
    return sorted(out)


def _where(when: datetime, origin: str, moves: list[tuple[datetime, str]]) -> str:
    """The chamber that held the bill at a time: its own, until the transmittals move it."""
    chamber = origin
    for moved, to in moves:
        if moved <= when:
            chamber = to
    return chamber


def _transmits(bill_el: ET.Element) -> list[ActionSnap]:
    """'Transmit to Senate' on the House (the sender), as Open States stores them; to the
    Governor or the Secretary of State with no chamber."""
    out: list[ActionSnap] = []
    for el in _elements(bill_el, "transmit_to"):
        rec = _rec(el)
        when, body = parse_date(rec.get("date")), (rec.get("body") or "").upper()
        if when is None or body not in TRANSMIT:
            continue
        executive = body in ("G", "SS")
        out.append(
            ActionSnap(
                acted_on=when,
                chamber_id=None if executive else (UPPER if body == "H" else LOWER),
                actor="executive" if executive else "chamber",
                description=f"Transmit to {TRANSMIT[body]}",
                classification=("executive-receipt",) if executive else (),
            )
        )
    return out


def _committees(
    root: ET.Element, origin: str, moves: list[tuple[datetime, str]]
) -> list[ActionSnap]:
    """Committee reports (`StandingByBillNum`). A referral with no report date or an action
    Open States does not classify (C&P, PFC, a held bill) writes nothing, as there. The
    chamber is where the bill was when the committee got it."""
    out: list[ActionSnap] = []
    for el in _elements(root, "s"):
        rec = _rec(el)
        code = (rec.get("action") or "").upper()
        when = parse_time(rec.get("reportdate"))
        if code not in REPORTS or when is None:
            continue
        assigned = parse_time(rec.get("assigneddate")) or when
        category = REPORTS[code]
        out.append(
            ActionSnap(
                acted_on=when.date(),
                chamber_id=_where(assigned, origin, moves),
                description=code,
                classification=("committee-passage",) if category == "passage" else (category,),
                committee_ref=rec.need("committeename"),
            )
        )
    return out


def _floor(root: ET.Element, origin: str, moves: list[tuple[datetime, str]]) -> list[ActionSnap]:
    """Floor actions (`FloorActionsByBill`): the Committee of the Whole (no classification
    for its 'DP', which is no passage), third reading (passage and reading-3), final reading,
    concurrence and motions."""
    out: list[ActionSnap] = []
    for el in _elements(root, "tran"):
        rec = _rec(el)
        code = (rec.get("action") or "").upper()
        when = parse_time(rec.get("actiondate"))
        if code not in REPORTS or when is None:
            continue
        short = (rec.get("cmteshortname") or "").upper()
        voters = {v.get("MemID") or v.get("MemName") for v in _elements(el, "vote")}
        if voters:
            chamber = UPPER if len(voters) <= SENATE_SEATS else LOWER
        else:
            chamber = _where(when, origin, moves)
        category = REPORTS[code]
        classes: tuple[ActionClass, ...] = (
            () if short in COW and category == "passage" else (category,)
        )
        if short == "THIRD":
            classes = (*classes, "reading-3")
        out.append(
            ActionSnap(
                acted_on=when.date(),
                chamber_id=chamber,
                description=code,
                classification=classes,
            )
        )
    return out


def _sponsors(bill_el: ET.Element, origin: str) -> list[SponsorSnap]:
    out: list[SponsorSnap] = []
    seen: set[str] = set()
    found = [_rec(el) for el in _elements(bill_el, "sponsor")]
    found.sort(key=lambda r: int(r.get("displayorder") or 0))
    for rec in found:
        name = rec.get("membername")
        if not name or name in seen:
            continue
        seen.add(name)
        kind: Literal["primary", "cosponsor"] = (
            "primary" if (rec.get("type") or "").upper() in PRIMARY else "cosponsor"
        )
        out.append(
            SponsorSnap(
                name_raw=name,
                kind=kind,
                ordinal=len(out) + 1,
                source_member_id=rec.get("memberid"),
                chamber_id=origin,
            )
        )
    return out


def _versions(bill_el: ET.Element) -> list[VersionSnap]:
    """The bill's text versions: BillInfo's `DOC`s of type B, one per description, the PDF
    when there is one."""
    chosen: dict[str, Record] = {}
    for el in _elements(bill_el, "doc"):
        rec = _rec(el)
        label = rec.get("description")
        if (rec.get("documenttype") or "").upper() != "B" or not label or not rec.get("url"):
            continue
        held = chosen.get(label)
        if held is None or (rec.get("documentformat") or "").upper() == "PDF":
            chosen[label] = rec
    out = []
    for label, rec in chosen.items():
        path = rec.need("url")
        pdf = (rec.get("documentformat") or "").upper() == "PDF"
        out.append(
            VersionSnap(
                source_version_key=label,
                version_label=label,
                version_date=parse_date(rec.get("lastupdated")),
                url=_document_url(path),
                media_type="application/pdf" if pdf else "text/html",
            )
        )
    return out


def _document_url(path: str) -> str:
    return path if path.startswith("http") else f"{SITE}/{path.lstrip('/')}"


_FISCAL_LABEL = re.compile(r"^\s*fiscal note\s*:?\s*(?P<rest>.*?)\s*$", re.I)


def _fiscal(bill_el: ET.Element, session: str, versions: list[VersionSnap]) -> list[FiscalLinkSnap]:
    """The Joint Legislative Budget Committee's fiscal notes: BillInfo's `DOC`s of type F
    ('FISCAL NOTE: Introduced', `legtext/57leg/2R/fiscal/SB1216.DOCX.pdf`), one per file, the
    PDF when there is one. A note is keyed by its session and file name without the format
    ('57th-2nd-regular/sb1216.docx'), so the PDF and the HTML copy are one note."""
    chosen: dict[str, Record] = {}
    for el in _elements(bill_el, "doc"):
        rec = _rec(el)
        path = rec.get("url")
        if (rec.get("documenttype") or "").upper() != "F" or not path:
            continue
        stem = path.rsplit("/", 1)[-1].lower()
        stem = stem.rsplit(".", 1)[0] if "." in stem else stem
        held = chosen.get(stem)
        if held is None or (rec.get("documentformat") or "").upper() == "PDF":
            chosen[stem] = rec
    labels = {v.version_label.lower(): v.version_label for v in versions}
    out = []
    for stem, rec in chosen.items():
        label = clean(rec.get("description")) or "Fiscal note"
        found = _FISCAL_LABEL.match(label)
        rest = found["rest"] if found else ""
        out.append(
            FiscalLinkSnap(
                source="az-jlbc",
                source_key=f"{session}/{stem}",
                title=f"Fiscal note: {rest}" if rest else "Fiscal note",
                url=_document_url(rec.need("url")),
                # 'Introduced' costs the 'Introduced Version' when the bill lists one.
                version_key=labels.get(f"{rest} version".lower()) if rest else None,
                published_on=parse_date(rec.get("lastupdated")),
            )
        )
    return out


def info_versions(info_body: bytes) -> tuple[VersionSnap, ...]:
    """The text versions one stored BillInfo answer names (for the past-session backfill)."""
    found = _elements(result(info_body, "BillInfo"), "bill")
    return tuple(_versions(found[0])) if found else ()


def fiscal_links(info_body: bytes, session: str) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes one stored BillInfo answer names (for `fiscal.READER`)."""
    found = _elements(result(info_body, "BillInfo"), "bill")
    if not found:
        return ()
    return tuple(_fiscal(found[0], session, _versions(found[0])))


def _ordered(actions: list[ActionSnap]) -> list[ActionSnap]:
    """Date order, stable; one action for rows with the same date, chamber and text (the hash
    would collapse them anyway), carrying every row's classes: a miscellaneous 'PASSED' and
    the third reading's on one day are one passage on third reading."""
    merged: dict[tuple[date, str | None, str], ActionSnap] = {}
    for a in sorted(actions, key=lambda a: a.acted_on):
        mark = (a.acted_on, a.chamber_id, a.description)
        held = merged.get(mark)
        if held is None:
            merged[mark] = a
        else:
            classes = tuple(dict.fromkeys((*held.classification, *a.classification)))
            merged[mark] = held.model_copy(update={"classification": classes})
    return list(merged.values())


def parse_bill(
    info_body: bytes,
    standing_body: bytes,
    floor_body: bytes,
    *,
    session: str,
    session_year: int,
    today: date,
) -> BillSnapshot | None:
    """One bill's three responses as one snapshot. None when BillInfo is empty (a number the
    Legislature lists but has no bill for)."""
    found = _elements(result(info_body, "BillInfo"), "bill")
    if not found:
        return None
    bill_el = found[0]
    bill = _rec(bill_el)
    key = bill_key(session, bill.need("billnumber"))
    origin = key.chamber_id
    moves = _moves(bill_el)
    actions = _ordered(
        [
            *_filed(bill, origin, session_year),
            *_date_actions(bill, origin),
            *_committees(result(standing_body, "StandingByBillNum"), origin, moves),
            *_floor(result(floor_body, "FloorActionsByBill"), origin, moves),
            *_transmits(bill_el),
            *_governor(bill),
        ]
    )
    identifier = f"{key.bill_type} {key.base_number}"
    versions = _versions(bill_el)
    introduced = next(
        (
            a.acted_on
            for a in actions
            if {"filing", "introduction", "reading-1"} & set(a.classification)
        ),
        None,
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{session}/{key.bill_type}{key.base_number}",
        jurisdiction_id=AZ,
        session_identifier=session,
        bill_type=key.bill_type,
        base_number=key.base_number,
        identifier=identifier,
        origin_chamber_id=origin,
        title=clean(bill.get("shorttitle")) or identifier,
        description=None,
        classification=(BILL_TYPES[key.bill_type][1],),
        introduced_on=introduced,
        actions=tuple(actions),
        versions=tuple(versions),
        sponsors=tuple(_sponsors(bill_el, origin)),
        fiscal_links=tuple(_fiscal(bill_el, session, versions)),
        simple_resolution=key.bill_type in SIMPLE_TYPES,
        # Arizona bills do not carry over: a bill short of final dies with its session's year.
        session_ended=today.year > session_year,
    )
