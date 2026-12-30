"""Fiscal notes from legislatures other than Washington that print their amounts in HTML tables
(K-224, decision 0301): Texas (LBB), Utah (LFA), Wyoming (LSO), and Maine (OFPR).

Each parser reads one note into a `StateNote`: its date and version as printed, and one
`AgencyNote` (the office that wrote it) with the cost by fiscal year and fund. Amounts follow the
Washington convention: a cost is positive and a saving negative. Texas prints "Savings/(Cost)", so
its signs are flipped. Revenue tables are not read: the panel and the roll-up show cost.

A table is trusted only when every cell is a dollar figure, and, where the note prints a total,
the funds add up to it. A note whose figures cannot be trusted is `needs_review` (shown as not
parsed, never as zero). A note that says in words that it has no fiscal impact is `none`; one
that says the cost cannot be determined is `indeterminate`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from kestrel_ingest.fiscal.html_tables import Page, Table, decode, money, read
from kestrel_ingest.fiscal.pdf import AgencyNote, Impact, PackageNotes

Amounts = dict[str, dict[str, int]]


@dataclass(frozen=True)
class StateNote:
    published_on: date | None  # as printed; None when the note prints no date (Maine)
    version: str  # the version costed, as the source names it: 'Introduced'; '' when unnamed
    notes: PackageNotes


_NONE = re.compile(
    r"no (?:significant )?(?:fiscal|state fiscal)(?: or personnel)? (?:impact|implication)"
    r"|not (?:expected|anticipated) to have (?:a |any )?(?:significant )?fiscal impact"
    r"|no fiscal or personnel impact",
    re.I,
)
_INDETERMINATE = re.compile(
    r"indetermina|cannot be (?:determined|estimated)|unable to estimate", re.I
)


def _note(office: str, amounts: Amounts, fte: Decimal | None, text: str, *, trusted: bool,
          problems: tuple[str, ...] = ()) -> PackageNotes:  # fmt: skip
    """One office's note. `trusted` says the amounts were read cleanly."""
    impact: Impact | None
    status: str = "parsed"
    has_cost = any(v for funds in amounts.values() for v in funds.values())
    if not trusted:
        impact, status = None, "needs_review"
    elif has_cost:
        impact = "estimated"
    elif _INDETERMINATE.search(text):
        impact = "indeterminate"
    elif amounts or _NONE.search(text):
        impact = "none"
    else:  # prose only, with no figure and no plain statement: a person reads it
        impact, status = None, "needs_review"
        problems = (*problems, "no table and no statement of impact")
    note = AgencyNote(
        agency=office,
        agency_code=None,
        form="state",
        page=1,
        amounts=amounts if status == "parsed" else {},
        fte=fte if status == "parsed" else None,
        local_impact=None,
        impact=impact,
        parse_status=status,  # type: ignore[arg-type]
        problems=problems,
    )
    return PackageNotes([note], pages=1)


def _put(amounts: Amounts, year: str, fund: str, value: int) -> None:
    funds = amounts.setdefault(year, {})
    funds[fund] = funds.get(fund, 0) + value


def _fy(cell: str) -> str | None:
    """'FY2026', 'FY 2026', '2026' -> 'FY 2026'; Maine's 'FY 2025-26' stays a two-year label."""
    m = re.fullmatch(r"(?:FY\s*)?(\d{4})(?:-(\d{2}))?", cell.strip())
    if not m:
        return None
    return f"FY {m.group(1)}-{m.group(2)}" if m.group(2) else f"FY {m.group(1)}"


# --- Texas: the Legislative Budget Board ---------------------------------------------------------

TX_OFFICE = "Legislative Budget Board"
TX_VERSIONS = {
    "I": "Introduced",
    "H": "House Committee Report",
    "E": "Engrossed",
    "S": "Senate Committee Report",
    "F": "Enrolled",
    "A": "Passed 2nd House",
    "C": "Conference Committee Report",
}
_TX_IN_RE = re.compile(r"\),\s*As (.+)$")
_TX_DATE = re.compile(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")
_TX_COST = re.compile(r"^Probable (Savings/\(Cost\)|\(Cost\)|Savings|Cost) from (.+)$", re.I)
_TX_FTE = re.compile(r"^Change in Number of State Employees", re.I)


def parse_tx(payload: bytes, version: str) -> StateNote:
    """One LBB note, `ftp://ftp.legis.state.tx.us/bills/89R/fiscalNotes/HTML/.../HB00002I.HTM`.
    The version is the one the note's "IN RE:" line names ('Introduced', 'Passed 2nd House'),
    or else the one the file name's last letter stands for (`version`)."""
    page = read(decode(payload))
    published = None
    printed = ""
    for t in page.tables[:2]:
        for row in t.rows:
            if row[:1] == ["IN RE:"] and len(row) > 1 and (m := _TX_IN_RE.search(row[1])):
                printed = m.group(1).strip()
            for cell in row:
                if published is None and _TX_DATE.match(cell):
                    published = datetime.strptime(cell, "%B %d, %Y").date()
    amounts: Amounts = {}
    fte: Decimal | None = None
    problems: list[str] = []
    tables = [t for t in page.tables if t.attrs.get("id", "").startswith("FiscImpOneTbl")]
    for t in tables:
        if not t.rows:
            continue
        head = t.rows[0]
        for row in t.rows[1:]:
            year = _fy(row[0]) if row else None
            if year is None or len(row) != len(head):
                problems.append(f"row {row!r} does not match the header")
                continue
            for col, cell in zip(head[1:], row[1:], strict=True):
                if _TX_FTE.match(col):
                    if fte is None:
                        try:
                            fte = Decimal(cell.replace(",", "")) if cell else None
                        except InvalidOperation:
                            problems.append(f"FTE {cell!r}")
                    continue
                m = _TX_COST.match(col)
                if not m:
                    continue  # a revenue column
                value = money(cell)
                if value is None:
                    problems.append(f"{col}: {cell!r}")
                    continue
                flip = "savings" in m.group(1).lower() or "(" in m.group(1)
                _put(amounts, year, m.group(2).strip(), -value if flip else value)
    text = page.text
    trusted = not problems
    if not tables and not _NONE.search(text) and _gr_table(page):
        # a net General Revenue table and no table by fund: the cost is there but not by fund
        trusted, problems = False, ["only the net General Revenue table"]
    notes = _note(TX_OFFICE, amounts, fte, text, trusted=trusted, problems=tuple(problems))
    return StateNote(published, printed or TX_VERSIONS.get(version.upper(), version), notes)


def _gr_table(page: Page) -> Table | None:
    return next((t for t in page.tables if t.attrs.get("id", "").startswith("GR_TABLE")), None)


# --- Utah: the Office of the Legislative Fiscal Analyst -------------------------------------------

UT_OFFICE = "Legislative Fiscal Analyst"
_UT_DATE = re.compile(r"\b(\d{4})/(\d{2})/(\d{2}) \d{2}:\d{2}\b")


def parse_ut(payload: bytes) -> StateNote:
    """One LFA note, `https://pf.utleg.gov/public-web/sessions/2025GS/fiscal-notes/HB0030.fn.html`.
    The note is the newest for the bill; it names no version."""
    page = read(decode(payload))
    dates = _UT_DATE.findall(page.text)
    published = date(*map(int, dates[-1])) if dates else None
    amounts: Amounts = {}
    problems: list[str] = []
    found = False
    for t in page.tables:
        if not t.rows or t.rows[0][:1] != ["Expenditures"]:
            continue
        found = True
        years = [_fy(c) for c in t.rows[0][1:]]
        total: list[int] | None = None
        sums = [0] * len(years)
        for row in t.rows[1:]:
            values = [money(c) for c in row[1:]]
            if len(values) != len(years) or None in values or None in years:
                problems.append(f"row {row!r}")
                continue
            if row[0].lower().startswith("total"):
                total = [v or 0 for v in values]
                continue
            for i, (y, v) in enumerate(zip(years, values, strict=True)):
                _put(amounts, y or "", row[0], v or 0)
                sums[i] += v or 0
        if total is not None and total != sums:
            problems.append(f"funds {sums} do not add up to the total {total}")
    if not found and not _NONE.search(page.text):
        problems.append("no Expenditures table")
    notes = _note(UT_OFFICE, amounts, None, page.text, trusted=not problems,
                  problems=tuple(problems))  # fmt: skip
    return StateNote(published, "", notes)


# --- Wyoming: the Legislative Service Office ------------------------------------------------------

WY_OFFICE = "Legislative Service Office"
_WY_VERSION = re.compile(r"\b(\d{2}LSO-\d{4}, \d+\.\d+)\b")


def parse_wy(note_html: str) -> StateNote:
    """One LSO note, from `fiscalNoteHTML` in
    `https://web.wyoleg.gov/LsoService/api/BillInformation/2025/HB0011`. The note prints its LSO
    draft and version ('25LSO-0057, 1.0'), not a date."""
    page = read(note_html)
    m = _WY_VERSION.search(page.text)
    amounts: Amounts = {}
    problems: list[str] = []
    for t in page.tables:
        years: list[str | None] | None = None
        block = ""
        for row in t.rows:
            cells = list(row)
            if len(cells) >= 2 and all(_fy(c) for c in cells[1:] if c) and any(cells[1:]):
                head = cells[0].upper()
                # The expenditure-by-series table repeats the same cost by budget series: skip it.
                years = None if "SERIES" in head else [_fy(c) for c in cells[1:]]
                block = ""
                continue
            if years is None or not cells or not cells[0]:
                continue
            label = cells[0]
            rest = cells[1:]
            if not any(rest):  # a heading row: 'NON-ADMINISTRATIVE IMPACT', 'Anticipated ...'
                if label.lower().startswith("anticipated"):
                    block = label.lower()
                continue
            if "expenditure" not in block:
                continue  # revenue
            values = [money(c) for c in rest]
            if None in values or len(values) != len(years):
                problems.append(f"row {row!r}")
                continue
            for y, v in zip(years, values, strict=True):
                if y:
                    _put(amounts, y, label, v or 0)
    if not amounts and _has_revenue(page):
        problems.append("a revenue table and no cost table")  # revenue is not read
    notes = _note(WY_OFFICE, amounts, None, page.text, trusted=not problems,
                  problems=tuple(problems))  # fmt: skip
    return StateNote(None, m.group(1) if m else "", notes)


def _has_revenue(page: Page) -> bool:
    return any("anticipated revenue" in c.lower() for t in page.tables for r in t.rows for c in r)


# --- Maine: the Office of Fiscal and Program Review ----------------------------------------------

ME_OFFICE = "Office of Fiscal and Program Review"
_ME_VERSION = re.compile(r"^Fiscal Note for (.+)$")
_ME_SECTIONS = ("Appropriations/Allocations", "Net Cost (Savings)")


def parse_me(payload: bytes) -> StateNote:
    """One OFPR note, `https://legislature.maine.gov/legis/bills/bills_132nd/fiscalnotes/FN144902.htm`.
    Its cost is the 'Appropriations/Allocations' section (every fund), or, when the note has none,
    'Net Cost (Savings)'. The note prints no date."""
    page = read(decode(payload))
    version = ""
    rows = [r for t in page.tables for r in t.rows]
    for r in rows:
        for c in r:
            m = _ME_VERSION.match(c)
            if m and not version:
                version = m.group(1).strip()
    sections: dict[str, Amounts] = {}
    problems: list[str] = []
    years: list[str | None] = []
    current: str | None = None
    other_table = False
    for r in rows:
        cells = [c for c in r if c != ""]
        if not cells:
            continue
        if all(_fy(c.replace("Projections", "").strip()) for c in cells) and len(cells) >= 2:
            years = [_fy(c.replace("Projections", "").strip()) for c in cells]
            continue
        if len(cells) == 1 and r[0]:  # a section heading in the first column
            current = cells[0] if cells[0] in _ME_SECTIONS else None
            continue
        if r[0] and r[0] not in _ME_SECTIONS and len(cells) > 1:
            current = None
            other_table = other_table or r[0].startswith(("Bond Issues", "Revenue"))
            continue
        if current is None or not years or len(cells) < 2:
            continue
        fund, figures = cells[0], cells[1:]
        values = [money(c) for c in figures]
        if None in values:
            if any(v is not None for v in values):
                problems.append(f"row {r!r}")
            continue  # prose under the heading
        if len(values) != len(years):
            problems.append(f"row {r!r} has {len(values)} figures for {len(years)} years")
            continue
        for y, v in zip(years, values, strict=True):
            if y:
                _put(sections.setdefault(current, {}), y, fund, v or 0)
    amounts = next((sections[s] for s in _ME_SECTIONS if s in sections), {})
    if not amounts and other_table:
        problems.append("a cost table other than appropriations (bonds, revenue)")
    notes = _note(ME_OFFICE, amounts, None, page.text, trusted=not problems,
                  problems=tuple(problems))  # fmt: skip
    return StateNote(None, version, notes)
