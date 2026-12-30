"""The Legislation Listing and the session folder listings (K-147, decision 0382).

The site is not an API, so each reader checks the page's shape and raises `ShapeChanged` when a
part it reads is missing: the runner then stops instead of writing bad rows (decision 0149,
section 1).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime

SOURCE = "nm-nmlegis"
NM = "ocd-jurisdiction/country:us/state:nm/government"
TZ = "America/Denver"

# Measure types and their names as the roll call PDFs spell them out.
TYPES = {
    "HB": "HOUSE BILL",
    "SB": "SENATE BILL",
    "HJR": "HOUSE JOINT RESOLUTION",
    "SJR": "SENATE JOINT RESOLUTION",
    "HJM": "HOUSE JOINT MEMORIAL",
    "SJM": "SENATE JOINT MEMORIAL",
    "HCR": "HOUSE CONCURRENT RESOLUTION",
    "SCR": "SENATE CONCURRENT RESOLUTION",
    "HM": "HOUSE MEMORIAL",
    "SM": "SENATE MEMORIAL",
    "HR": "HOUSE RESOLUTION",
    "SR": "SENATE RESOLUTION",
}
_TYPE_ALT = "|".join(sorted(TYPES, key=len, reverse=True))
BILL_ID = re.compile(rf"^\*?(?P<type>{_TYPE_ALT})\s*(?P<num>[1-9]\d*)$")

Bill = tuple[int, str, int]  # (year, 'HB', 9)


class ShapeChanged(ValueError):
    """A page answered with a shape the parser does not know: stop, write nothing."""


def clean(text: str | None) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def split_id(text: str) -> tuple[str, int]:
    """'*HB 1' -> ('HB', 1). The star marks an emergency clause, not a part of the key."""
    m = BILL_ID.match(clean(text))
    if not m:
        raise ShapeChanged(f"unknown measure id {text!r}")
    return m["type"], int(m["num"])


# --- the search form ---------------------------------------------------------------------------

_HIDDEN = ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION")
_SESSIONS = re.compile(
    r'<select name="ctl00\$MainContent\$ddlSessionStart"[^>]*>(.*?)</select>', re.S
)
_OPTION = re.compile(r'<option[^>]*value="([^"]*)"[^>]*>([^<]*)</option>')


def form_fields(body: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """The form's hidden fields, and its sessions by name ('2026 Regular' -> '72')."""
    text = body.decode("utf-8", "replace")
    hidden = {}
    for name in _HIDDEN:
        m = re.search(rf'name="{re.escape(name)}"[^>]*value="([^"]*)"', text)
        if not m:
            raise ShapeChanged(f"legislation listing form: no {name}")
        hidden[name] = html.unescape(m[1])
    m = _SESSIONS.search(text)
    if not m:
        raise ShapeChanged("legislation listing form: no session list")
    sessions = {clean(name): value for value, name in _OPTION.findall(m[1])}
    if not sessions:
        raise ShapeChanged("legislation listing form: an empty session list")
    return hidden, sessions


# --- the listing -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ListRow:
    bill_type: str
    number: int
    title: str
    actions: str  # the coded action string, '[1] HAFC-HAFC- DP - PASSED/H (54-2) ...'
    session: str  # '2026 Regular'


_GRID = re.compile(r'<table[^>]*id="MainContent_gridViewLegislation"[^>]*>(.*?)</table>', re.S)
_ROW = re.compile(
    r'linkBillID_(?P<i>\d+)"[^>]*>(?P<id>[^<]+)</a>'
    r'.*?lblTitle_(?P=i)">(?P<title>.*?)</span>'
    r'.*?lblActions_(?P=i)">(?P<actions>.*?)</span>'
    r'.*?lblSession_(?P=i)">(?P<session>.*?)</span>',
    re.S,
)


def grid_bytes(body: bytes) -> bytes:
    """The result table alone: the frame around it carries the view state, which changes."""
    start = body.find(b'id="MainContent_gridViewLegislation"')
    end = body.find(b"</table>", start)
    if start < 0 or end < 0:
        raise ShapeChanged("legislation listing: no result table")
    return body[start:end]


def parse_list(body: bytes, session: str) -> list[ListRow]:
    """Every row of one session's listing. Raises ShapeChanged on another shape, on a row of
    another session, and on a page that holds the most rows a page can (a second page)."""
    text = body.decode("utf-8", "replace")
    grid = _GRID.search(text)
    if not grid:
        if "No results found" in text:
            return []
        raise ShapeChanged("legislation listing: no result table")
    if "Page$" in grid[1]:
        raise ShapeChanged("legislation listing: the answer is paged")
    rows = []
    for m in _ROW.finditer(grid[1]):
        bill_type, number = split_id(m["id"])
        if clean(m["session"]) != session:
            raise ShapeChanged(f"legislation listing: {m['id']} is of {clean(m['session'])!r}")
        rows.append(ListRow(bill_type, number, clean(m["title"]), clean(m["actions"]), session))
    if len(rows) != grid[1].count("linkBillID_"):
        raise ShapeChanged("legislation listing: a row the parser cannot read")
    return rows


# --- the folder listings -----------------------------------------------------------------------


@dataclass(frozen=True)
class FolderEntry:
    name: str  # 'HB0009HVOTE.PDF'
    modified: datetime  # Mountain wall-clock time, as the server prints it
    size: int

    @property
    def stamp(self) -> str:
        return f"{self.modified.isoformat(timespec='minutes')} {self.size}"


_ENTRY = re.compile(
    r"(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+(?P<time>\d{1,2}:\d{2}\s+[AP]M)\s+(?P<size>\d+|&lt;dir&gt;)"
    r'\s+<A HREF="[^"]*">(?P<name>[^<]+)</A>',
    re.I,
)


def parse_folder(body: bytes) -> list[FolderEntry]:
    """The files of one IIS directory listing (folders left out)."""
    text = body.decode("utf-8", "replace")
    if "[To Parent Directory]" not in text:
        raise ShapeChanged("folder listing: not an IIS directory listing")
    out = []
    for m in _ENTRY.finditer(text):
        if not m["size"].isdigit():
            continue
        when = datetime.strptime(f"{m['date']} {' '.join(m['time'].split())}", "%m/%d/%Y %I:%M %p")
        out.append(FolderEntry(html.unescape(m["name"]), when, int(m["size"])))
    return out


_FILE_BILL = re.compile(rf"^(?P<type>{_TYPE_ALT})0*(?P<num>[1-9]\d*)", re.I)


def file_bill(name: str) -> tuple[str, int] | None:
    """'HB0009HVOTE.PDF' -> ('HB', 9); 'HJM02HVOTE.PDF' -> ('HJM', 2); '010.084.PDF' -> None.
    The longest type wins: 'HJM' before 'HM'."""
    m = _FILE_BILL.match(name)
    if not m:
        return None
    return m["type"].upper(), int(m["num"])
