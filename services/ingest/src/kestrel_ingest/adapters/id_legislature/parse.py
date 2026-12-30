"""Idaho Legislature pages to list rows and BillSnapshots (K-155, decision 0245, rules 6 to 9).

The two pages are WordPress HTML with plain tables, read here with regular expressions. Both are
checked for the shape the parser knows, and anything else raises `ShapeChanged`: the runner then
stops instead of writing bad rows.

What the pages say, as read on 2026-11-27 (decision 0245):

* **The list page** has one `<tr id="bill<number>">` a measure, with four cells: the number,
  a short title, the status ('H Jud', 'S 14th Ord', 'LAW', 'ADOPTED', 'H FAILED') and a mark
  ('+' or nothing). The status changes when the day's journals post. The runner diffs it.
* **A bill number** is the type and four digits for a bill ('H0500', 'S1221') and three for a
  resolution or memorial ('HCR020', 'SJM106'). Idaho numbers each regular session afresh, and Open
  States names its Idaho sessions by year, so the key is (year, type, number): H 500 of 2026
  (rule 6). The 2025 session ended at H 488, and 2026 began at H 489.
* **A bill page** has three `bill-table` tables: the number and its sponsor ('by STATE AFFAIRS
  COMMITTEE', 'by MONKS AND RUBEL'), the title, and the history. A history row's date is MM/DD
  with no year (the session's year), and a row with no date is the day of the row above it.
* **The chamber** of a row is not printed. It starts in the origin chamber and changes where the
  text says the bill moved: a row that begins 'Received from the House' or 'Returned from Senate'
  is in the other chamber, and a row that ends sending the bill 'to Senate' or 'to House' moves
  the rows after it there.
* **Roll calls** are inline: 'PASSED - 68-0-2' (ayes, nays, absent and excused), then lines 'AYES
  – names', 'NAYS – names', 'Absent – names' or 'Absent and excused – names'. Names are last
  names, with a district or the acting member in brackets ('Crane(12)', 'Coho(Lenney)'), and the
  Speaker is 'Mr. Speaker'. They are kept as printed. When the names do not add up to the
  counts, the casts are left out and the vote fails the count check (section 6, vote sums).
  Unnamed counts ('Rules Suspended: Ayes 65 Nays 0 Abs/Excd 5') and voice votes write no vote.
* **Floor sponsors** are lines 'Floor Sponsor – Monks' (or 'Floor Sponsors – A, B') under the row
  of a chamber's vote: the member who carried the measure there. Each is a sponsor of kind 'floor'
  in the row's chamber, its name kept as printed, once per member and chamber (K-364, decision
  0434). The line stays out of the action's description.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import date

from kestrel_ingest.adapters.id_legislature.fiscal import fiscal_links
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "id-legislature"
ID = "ocd-jurisdiction/country:us/state:id/government"
TZ = "America/Boise"
HOUSE, SENATE = "id-lower", "id-upper"
HOST = "https://legislature.idaho.gov"

NUMBER = re.compile(r"^(?P<type>H|S|HCR|SCR|HJM|SJM|HJR|SJR|HR|SR|HP|SP)(?P<num>\d{3,4})$")
KINDS = {
    "": "bill",
    "CR": "concurrent resolution",
    "JM": "joint memorial",
    "JR": "joint resolution",
    "R": "resolution",
    "P": "proclamation",
}


class ShapeChanged(ValueError):
    """A page has a shape the parser does not know: stop, write nothing."""


@dataclass(frozen=True)
class ListRow:
    number: str  # 'H0500'
    title: str
    status: str  # 'LAW', 'H Jud'
    mark: str  # '+' or ''


def text_of(fragment: str) -> str:
    """Tags out, entities decoded, white space (with no-break spaces) collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def split_number(number: str) -> tuple[str, int]:
    m = NUMBER.match(number)
    if m is None:
        raise ShapeChanged(f"not an Idaho measure number: {number!r}")
    return m["type"], int(m["num"])


# --- the list page -----------------------------------------------------------------------------

_LIST_ROW = re.compile(r'<tr id="bill([A-Z]+\d+)"[^>]*>(.*?)</tr>', re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)


def parse_list(body: bytes) -> list[ListRow]:
    """Every measure on the status list page."""
    doc = body.decode("utf-8", errors="replace")
    if "Legislation by Bill Number" not in doc:
        raise ShapeChanged("status list: no 'Legislation by Bill Number' heading")
    rows = []
    for m in _LIST_ROW.finditer(doc):
        cells = [text_of(c) for c in _CELL.findall(m[2])]
        if len(cells) != 5 or cells[0] != m[1]:
            raise ShapeChanged(f"status list: row {m[1]} has {len(cells)} cells: {cells[:2]}")
        split_number(m[1])
        rows.append(ListRow(m[1], cells[1], cells[3], cells[4]))
    if not rows:
        raise ShapeChanged("status list: no measures")
    if len({r.number for r in rows}) != len(rows):
        raise ShapeChanged("status list: a measure is listed twice")
    return rows


# --- a bill page -------------------------------------------------------------------------------

_TABLE = re.compile(r'<table class="bill-table">(.*?)</table>', re.S)
_ROW = re.compile(r"<tr>(.*?)</tr>", re.S)
_LINK = re.compile(r'<a class="plain" id="([^"]+)" href="([^"]+)">(.*?)</a>', re.S)
_DAY = re.compile(r"^(\d{2})/(\d{2})$")
_RESULT = re.compile(r"\b(PASSED|FAILED|ADOPTED|CARRIED|LOST)\s*[-–]\s*(\d+)-(\d+)-(\d+)\b")
_ROLL_LINE = re.compile(r"^(AYES|NAYS|Absent and excused|Absent|Excused)\s*[–-]\s*(.*)$")
_DROP_LINE = re.compile(r"^(AYES|NAYS|Absent|Excused|Paired|Floor Sponsors?)\b")
_FLOOR = re.compile(r"^Floor Sponsors?\s*[–-]\s*(.*)$")
_ARRIVES = re.compile(r"^(?:received|returned) from (?:the )?(house|senate)\b", re.I)
_SENT = re.compile(r"\bto (?:the )?(house|senate)\b", re.I)
_REFERRED = re.compile(r"\breferred to:? (?!JRA?\b|14th|enrolling)(?P<name>[^;,]+)", re.I)
_SIGNED_ON = re.compile(r"\bsigned by governor on\b", re.I)
_CHAPTER = re.compile(r"\bSession Law Chapter (\d+)\b")
_EFFECTIVE = re.compile(r"\bEffective:\s*(\d{2})/(\d{2})/(\d{4})\b")
_POSITIONS = {
    "AYES": "aye",
    "NAYS": "nay",
    "Absent": "absent",
    "Absent and excused": "absent",
    "Excused": "absent",
}


@dataclass(frozen=True)
class _Row:
    acted_on: date
    lines: tuple[str, ...]  # the cell's lines, split at <br>

    @property
    def description(self) -> str:
        """The row without its roll call names and floor sponsor lines."""
        return " ".join(line for line in self.lines if not _DROP_LINE.match(line))


def _other(chamber: str) -> str:
    return SENATE if chamber == HOUSE else HOUSE


def _named(word: str) -> str:
    return HOUSE if word.lower() == "house" else SENATE


def classify(text: str) -> tuple[ActionClass, ...]:
    """Open Civic Data classes for one history row (the stage machine reads them)."""
    t = text.lower()
    out: list[ActionClass] = []
    if t.startswith("introduced"):
        out.append("introduction")
    if "read first time" in t:
        out.append("reading-1")
    if t.startswith("received from"):
        out.append("receipt")
    if _REFERRED.search(text):
        out.append("referral-committee")
    if t.startswith("reported out of committee"):
        out.append("committee-passage-favorable" if "do pass" in t else "committee-passage")
    if "read second time" in t:
        out.append("reading-2")
    m = _RESULT.search(text) or re.search(r"\b(PASSED|FAILED|ADOPTED)\b", text)
    if "read third time" in t or ("read in full" in t and m):
        out.append("reading-3")
    if m and not t.startswith(("received", "returned")):
        out.append("passage" if m[1] in ("PASSED", "ADOPTED", "CARRIED") else "failure")
    if re.match(r"^(?:reported )?delivered to governor\b", t):
        out.append("executive-receipt")
    if "line item veto" in t:
        out.append("executive-veto-line-item")
    if re.search(r"\bvetoed\b", t) and "line item" not in t:
        out.append("executive-veto")
    if _SIGNED_ON.search(text) or "line item vetoed by governor" in t:
        out.append("executive-signature")
    if "without signature" in t and "law" in t:
        out.append("became-law")
    return tuple(dict.fromkeys(out))


def _vote(row: _Row, chamber: str, key: str) -> VoteSnap | None:
    """The row's named roll call, if it has one."""
    first = row.lines[0]
    m = _RESULT.search(first)
    if m is None:
        return None
    ayes, nays, absent = int(m[2]), int(m[3]), int(m[4])
    casts: list[CastSnap] = []
    for line in row.lines[1:]:
        roll = _ROLL_LINE.match(line)
        if roll is None:
            continue
        names = roll[2].strip()
        if names == "None":
            continue
        for name in (n.strip() for n in names.split(",")):
            if name:
                casts.append(CastSnap(name_raw=name, position=_POSITIONS[roll[1]]))  # type: ignore[arg-type]
    counted = {
        "aye": sum(c.position == "aye" for c in casts),
        "nay": sum(c.position == "nay" for c in casts),
        "absent": sum(c.position == "absent" for c in casts),
    }
    reported = {"aye": ayes, "nay": nays, "absent": absent}
    failed = counted != reported
    motion = first[: m.start()].rstrip(" –-") or first
    override = "override" in first.lower()
    return VoteSnap(
        source_key=key,
        day_seq=int(key.rsplit("/", 1)[1]),
        chamber_id=chamber,
        voted_on=row.acted_on,
        motion=motion,
        motion_kind="override" if override else "passage",
        threshold="two_thirds_present" if override else "other",
        result="pass" if m[1] in ("PASSED", "ADOPTED", "CARRIED") else "fail",
        reported_counts=reported,
        casts=() if failed else tuple(casts),
        count_failed=failed,
    )


def _rows(table: str, year: int) -> list[_Row]:
    rows: list[_Row] = []
    day: date | None = None
    for raw in _ROW.findall(table):
        cells = _CELL.findall(raw)
        if len(cells) != 4:
            raise ShapeChanged(f"history: a row has {len(cells)} cells")
        stamp = text_of(cells[1])
        if stamp:
            m = _DAY.match(stamp)
            if m is None:
                raise ShapeChanged(f"history: date {stamp!r} is not MM/DD")
            day = date(year, int(m[1]), int(m[2]))
        if day is None:
            raise ShapeChanged("history: the first row has no date")
        lines = tuple(t for t in (text_of(p) for p in re.split(r"<br ?/?>", cells[2])) if t)
        if lines:
            rows.append(_Row(day, lines))
    return rows


def _floor_sponsors(row: _Row) -> list[str]:
    """The names on the row's 'Floor Sponsor(s) – ...' lines, as printed."""
    names: list[str] = []
    for line in row.lines:
        if m := _FLOOR.match(line):
            names += [n.strip() for n in re.split(r",|\s+and\s+|&", m[1]) if n.strip()]
    return names


def _sponsors(by: str) -> tuple[SponsorSnap, ...]:
    """'STATE AFFAIRS COMMITTEE' is one sponsor; 'MONKS AND RUBEL' is two."""
    if "COMMITTEE" in by.upper():
        names = [by]
    else:
        names = [n for n in re.split(r",\s*|\s+AND\s+", by) if n.strip()]
    return tuple(
        SponsorSnap(name_raw=n.strip(), kind="primary", ordinal=i)
        for i, n in enumerate(names, start=1)
    )


def _with_floor(
    primaries: tuple[SponsorSnap, ...], floor: dict[tuple[str, str], None]
) -> tuple[SponsorSnap, ...]:
    """The bill's sponsors, then its floor sponsors in the chamber of their rows."""
    return primaries + tuple(
        SponsorSnap(name_raw=name, kind="floor", ordinal=i, chamber_id=chamber)
        for i, (name, chamber) in enumerate(floor, start=len(primaries) + 1)
    )


# Bumped whenever parse_bill changes what it reads or how, so every page is committed once more.
# Not bumped for floor sponsors (K-364, decision 0434): a live run would then commit every stored
# measure again and alert on each floor sponsor printed long ago as if newly added.
PAGE_DIGEST_VERSION = "1"


def _main(body: bytes) -> str:
    """The page up to `</main>`: everything `parse_bill` reads."""
    doc = body.decode("utf-8", errors="replace")
    end = doc.find("</main>")
    return doc[: end if end >= 0 else len(doc)]


def page_digest(body: bytes) -> str:
    """A digest of exactly what `parse_bill` reads: the three bill tables and the version links
    (K-274, decision 0352). The page's WordPress frame (a nonce in the header) is left out, so
    two fetches of an unchanged measure give the same digest, and so the same snapshot."""
    doc = _main(body)
    h = hashlib.sha256(PAGE_DIGEST_VERSION.encode())
    for table in _TABLE.findall(doc):
        h.update(b"\x1e" + table.encode())
    for link in _LINK.findall(doc):
        h.update(b"\x1d" + "\x1f".join(link).encode())
    return h.hexdigest()[:20]


def parse_bill(body: bytes, year: int, number: str) -> BillSnapshot:
    doc = _main(body)
    tables = _TABLE.findall(doc)
    if len(tables) != 3:
        raise ShapeChanged(f"{number}: {len(tables)} bill tables, not 3")
    head = [text_of(c) for c in _CELL.findall(tables[0])]
    if len(head) != 3 or head[0] != number or not head[2].startswith("by "):
        raise ShapeChanged(f"{number}: heading {head!r}")
    title = text_of(tables[1])
    if not title:
        raise ShapeChanged(f"{number}: no title")
    bill_type, base = split_number(number)
    origin = HOUSE if bill_type.startswith("H") else SENATE
    kind = KINDS[bill_type[1:]]

    actions: list[ActionSnap] = []
    votes: list[VoteSnap] = []
    chamber = origin
    chapter = effective = None
    floor: dict[tuple[str, str], None] = {}  # (name, chamber), in the order first printed
    for row in _rows(tables[2], year):
        text = row.description
        arrives = _ARRIVES.match(text)
        if arrives:
            chamber = _other(_named(arrives[1]))
        classes = classify(text)
        referred = _REFERRED.search(text)
        actions.append(
            ActionSnap(
                acted_on=row.acted_on,
                chamber_id=chamber,
                description=text,
                classification=classes,
                actor="committee" if text.lower().startswith("reported out of") else "chamber",
                committee_ref=referred["name"].strip() if referred else None,
            )
        )
        vote = _vote(row, chamber, f"{year}/{number}/{len(actions)}")
        if vote is not None:
            votes.append(vote)
        for name in _floor_sponsors(row):
            floor.setdefault((name, chamber), None)
        if m := _CHAPTER.search(text):
            chapter = f"{year} Idaho Session Laws, chapter {int(m[1])}"
        if m := _EFFECTIVE.search(text):
            effective = effective or date(int(m[3]), int(m[1]), int(m[2]))
        if sent := _SENT.findall(text):  # 'Title apvd – to Senate': the next rows are there
            chamber = _named(sent[-1])

    versions = []
    for vid, href, label in _LINK.findall(doc):
        name = text_of(label)
        if not vid.startswith(number) or vid.endswith(("SOP", "LegCo")):
            continue
        versions.append(
            VersionSnap(
                source_version_key=vid,
                version_label=name,
                url=href if href.startswith("http") else HOST + href,
                media_type="application/pdf" if href.endswith(".pdf") else None,
            )
        )

    return BillSnapshot(
        source=SOURCE,
        source_key=f"{year}/{number}",
        jurisdiction_id=ID,
        session_identifier=str(year),
        bill_type=bill_type,
        base_number=base,
        identifier=f"{bill_type} {base}",
        origin_chamber_id=origin,
        title=title,
        classification=(kind,),
        introduced_on=actions[0].acted_on if actions else None,
        effective_on=effective if chapter else None,
        session_law_cite=chapter,
        actions=tuple(actions),
        versions=tuple(versions),
        sponsors=_with_floor(_sponsors(head[2][3:]), floor),
        votes=tuple(votes),
        fiscal_links=fiscal_links(body, year, number),
        simple_resolution=kind == "resolution",
    )
