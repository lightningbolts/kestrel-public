"""The agency notes inside one fiscal note package PDF (decision 0112).

A package PDF holds, in order: OFM's multiple agency summary (two pages), then each agency's
own note. This reads each agency note's first page:

* State agencies (form FNS063), the courts (FNS061, Judicial Impact Fiscal Note), and the
  Department of Revenue (FNS062) print the same Part I: the agency in the header, a "No Fiscal
  Impact" box, and an "Estimated (Operating) Expenditures from" table of accounts by fiscal
  year and biennium, with "FTE Staff Years" and "Total $" rows. The table's amounts, by
  biennium and account, are the note's `amounts`; its FTE in the first biennium is `fte`.
* Local governments (FNS060, from Commerce's local government fiscal note program) print a
  "No fiscal impacts" box and the impact as text. The note gives `local_impact`; its amounts
  are not read (the form has no fixed table), so a local note that prints amounts is marked
  needs_review.

The table is read by position, not by text order: pypdfium2 gives every character's box, and
each amount belongs to the column whose right edge is nearest its own (amounts are right
aligned, and a blank cell prints nothing). A table is trusted only when it adds up: each
row's two fiscal years equal its first biennium, and the accounts sum to the Total row in every
column. A table that does not add up keeps the amounts read but is marked needs_review, which
the bill page shows as "Not parsed" with the link (spec section 18).

The ten-year tax analyses (FNS066, FNS067) and the summary pages are not agency notes and are
skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

import pypdfium2 as pdfium

Form = Literal["state", "judicial", "revenue", "local"]
Impact = Literal["none", "indeterminate", "estimated"]
Status = Literal["parsed", "needs_review"]

_TITLES: tuple[tuple[str, Form], ...] = (
    ("Individual State Agency Fiscal Note", "state"),
    ("Judicial Impact Fiscal Note", "judicial"),
    ("Department of Revenue Fiscal Note", "revenue"),
)
LOCAL_AGENCY = "Local Government"
_BIENNIUM = re.compile(r"^\d{4}-\d{2}$")
_YEAR = re.compile(r"^\d{4}$")
# An account name ends with its code: '001-1', '26C-1', 'NEW-7', and once '108 -1'.
_ACCOUNT_CODE = re.compile(r"\b[0-9A-Z]{3} ?-[0-9A-Z]$", re.I)
_LOCAL_HEADS = {"COUNTY", "CITY"}  # the local tables on a judicial note (FNS061)
_NUMBER = re.compile(r"^\(?-?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d+)?\)?$")
# '103-Department of Commerce', 'SDF-School District Fiscal Note - SPI'
_AGENCY = re.compile(r"^([0-9A-Z]{2,4})-\s*(\S.*)$")
LINE_TOLERANCE = 2.5  # points between two words' bottoms on one printed line
WORD_GAP = 2.5  # points between two characters of one word
COLUMN_REACH = 40.0  # an amount's right edge is this close to its column header's, or nearer


@dataclass(frozen=True)
class Word:
    x0: float
    x1: float
    y: float  # bottom of the loose box; larger is higher on the page
    text: str


@dataclass(frozen=True)
class AgencyNote:
    agency: str  # 'Department of Commerce', or 'Local Government'
    agency_code: str | None  # OFM's agency number, '103'
    form: Form
    page: int  # the page of the note's Part I, from 1
    amounts: dict[str, dict[str, int]]  # {"2025-27": {"General Fund-State 001-1": 251141}}
    fte: Decimal | None  # FTE staff years in the first biennium
    local_impact: bool | None  # local notes only
    impact: Impact | None
    parse_status: Status
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class PackageNotes:
    notes: list[AgencyNote]
    pages: int
    problem: str | None = None  # why nothing could be read


def _words(page: pdfium.PdfPage) -> list[Word]:
    tp = page.get_textpage()
    try:
        words: list[Word] = []
        cur: list[object] | None = None
        for i in range(tp.count_chars()):
            ch = tp.get_text_range(i, 1)
            if not ch.strip():
                cur = None
                continue
            left, bottom, right, _top = tp.get_charbox(i, loose=True)
            if (
                cur is not None
                and abs(bottom - float(cur[2])) < LINE_TOLERANCE  # type: ignore[arg-type]
                and left - float(cur[1]) < WORD_GAP  # type: ignore[arg-type]
            ):
                cur[1] = right
                cur[3] = str(cur[3]) + ch
                continue
            cur = [left, right, bottom, ch]
            words.append(cur)  # type: ignore[arg-type]
        return [Word(float(w[0]), float(w[1]), float(w[2]), str(w[3])) for w in words]  # type: ignore[index]
    finally:
        tp.close()


def _lines(words: list[Word]) -> list[list[Word]]:
    """Words grouped into printed lines, top of the page first, each left to right."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: -w.y):
        if lines and abs(lines[-1][0].y - w.y) < LINE_TOLERANCE:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(line, key=lambda w: w.x0) for line in lines]


def _text(line: list[Word]) -> str:
    return " ".join(w.text for w in line)


def _find(lines: list[list[Word]], pattern: str, start: int = 0) -> int | None:
    rx = re.compile(pattern)
    for i in range(start, len(lines)):
        if rx.search(_text(lines[i])):
            return i
    return None


def _checked(lines: list[list[Word]], label: str) -> bool:
    """Is the box before `label` ('No Fiscal Impact') marked with an X?"""
    i = _find(lines, re.escape(label))
    if i is None:
        return False
    line = lines[i]
    first = next(w for w in line if w.text == label.split()[0])
    near = [w for ln in lines[max(0, i - 1) : i + 2] for w in ln]
    return any(w.text == "X" and w.x1 <= first.x0 and abs(w.y - first.y) < 8 for w in near)


def _agency(lines: list[list[Word]], end: int) -> tuple[str | None, str | None]:
    """The agency printed after the header's "Agency:" label, on one or two lines."""
    for i in range(end):
        label = next((w for w in lines[i] if w.text.endswith("Agency:")), None)
        if label is None:
            continue
        parts = [
            w.text for ln in lines[i:end] for w in ln if w.x0 >= label.x1 - 1 and label.y - w.y < 30
        ]
        m = _AGENCY.match(" ".join(parts))
        if m is None:
            return None, None
        return m[2].strip(), m[1]
    return None, None


def _number(text: str) -> Decimal:
    negative = text.startswith("(") or text.startswith("-")
    value = Decimal(text.strip("()-").replace(",", "") or "0")
    return -value if negative else value


@dataclass
class _Table:
    columns: list[tuple[str, float]]  # (label, right edge), left to right
    rows: list[tuple[str, dict[str, Decimal]]] = field(default_factory=list)
    fte: dict[str, Decimal] | None = None
    total: dict[str, Decimal] | None = None
    problems: list[str] = field(default_factory=list)


def _columns(lines: list[list[Word]]) -> tuple[int, list[tuple[str, float]]] | None:
    """The first line with biennium headers ('2025-27'), with the fiscal years beside them.
    The headers of one table can sit up to a point apart, so the next line joins in."""
    for i, line in enumerate(lines):
        if not any(_BIENNIUM.match(w.text) for w in line):
            continue
        band = line + (lines[i + 1] if i + 1 < len(lines) else [])
        band = [w for w in band if abs(w.y - line[0].y) < 4]
        band.sort(key=lambda w: w.x0)
        cols: list[tuple[str, float]] = []
        for j, w in enumerate(band):
            if _BIENNIUM.match(w.text):
                cols.append((w.text, w.x1))
            elif _YEAR.match(w.text) and j and band[j - 1].text == "FY":
                cols.append((f"FY {w.text}", w.x1))
        last = i + 1 if any(w in lines[i + 1] for w in band) and i + 1 < len(lines) else i
        return last, cols
    return None


def _assign(nums: list[Word], columns: list[tuple[str, float]]) -> dict[str, Decimal] | None:
    out: dict[str, Decimal] = {}
    for w in nums:
        label, edge = min(columns, key=lambda c: abs(c[1] - w.x1))
        if abs(edge - w.x1) > COLUMN_REACH or label in out:
            return None
        out[label] = _number(w.text)
    return out


def _table(lines: list[list[Word]]) -> _Table | None:
    found = _columns(lines)
    if found is None:
        return None
    head, columns = found
    table = _Table(columns)
    left = min(edge for _, edge in columns) - 60
    pending: list[str] = []
    for line in lines[head + 1 :]:
        if line[0].text in _LOCAL_HEADS:
            break  # a judicial note's county and city tables follow the state one
        nums = [
            w
            for w in line
            if w.x0 > left and _NUMBER.match(w.text) and any(c.isdigit() for c in w.text)
        ]
        label = " ".join(w.text for w in line if w not in nums)
        if label == "Account" and not nums:
            continue
        if not nums:
            if "FTE Staff Years" in label or table.total is not None:
                continue  # a blank FTE row, or the notes under the table, is no account name
            if table.rows and not _ACCOUNT_CODE.search(table.rows[-1][0]):
                # The rest of the account above, printed under its amounts: its name is not
                # finished until its code ('553-1') is.
                name, vals = table.rows[-1]
                table.rows[-1] = (f"{name} {label}", vals)
            else:
                pending.append(label)  # an account name printed above its amounts
            continue
        values = _assign(nums, columns)
        if values is None:
            table.problems.append(f"amounts out of their columns: {_text(line)!r}")
            continue
        if label.startswith(("FTE Staff Years", "State FTE Staff Years")):
            table.fte = values
        elif label.startswith(("Total", "State Subtotal")):
            if pending and table.rows:  # an account name printed under its amounts
                name, vals = table.rows[-1]
                table.rows[-1] = (" ".join([name, *pending]), vals)
            pending = []
            table.total = values
        else:
            table.rows.append((" ".join([*pending, label]).strip(), values))
            pending = []
    return table


def _check(table: _Table) -> list[str]:
    problems = list(table.problems)
    fys = [c for c, _ in table.columns if c.startswith("FY")]
    biens = [c for c, _ in table.columns if _BIENNIUM.match(c)]
    if not biens:
        problems.append("no biennium columns")
        return problems
    for name, vals in [*table.rows, *([("Total", table.total)] if table.total else [])]:
        if len(fys) == 2 and any(c in vals for c in [*fys, biens[0]]):
            fy = vals.get(fys[0], Decimal(0)) + vals.get(fys[1], Decimal(0))
            if fy != vals.get(biens[0], Decimal(0)):
                problems.append(f"{name}: fiscal years {fy} do not add up to {biens[0]}")
    if table.rows and table.total is None:
        problems.append("no Total row")
    if table.total is not None:
        for col, _ in table.columns:
            summed = sum((v.get(col, Decimal(0)) for _, v in table.rows), Decimal(0))
            if summed != table.total.get(col, Decimal(0)):
                problems.append(
                    f"accounts sum to {summed} in {col}, Total says {table.total.get(col, 0)}"
                )
    if any(not name for name, _ in table.rows):
        problems.append("an account with no name")
    return problems


def _section(lines: list[list[Word]], start: str, end: str) -> list[list[Word]]:
    i = _find(lines, start)
    if i is None:
        return []
    j = _find(lines, end, i + 1)
    return lines[i + 1 : j if j is not None else len(lines)]


def _state_note(lines: list[list[Word]], form: Form, page: int) -> AgencyNote:
    part = _find(lines, r"^Part I:") or len(lines)
    agency, code = _agency(lines, part)
    problems: list[str] = []
    if agency is None:
        problems.append("no agency in the header")
    none = _checked(lines, "No Fiscal Impact")
    spend = _section(
        lines,
        r"^Estimated (?:Operating )?Expenditures from",
        r"^Estimated Capital Budget|^The (?:cash receipts|revenue) and expenditure"
        r"|^Check applicable",
    )
    text = " ".join(_text(ln) for ln in spend)
    indeterminate = "indeterminate" in text
    amounts: dict[str, dict[str, int]] = {}
    fte: Decimal | None = None
    table = _table(spend) if spend and not re.fullmatch(r"\s*NONE\s*", text) else None
    if spend and table is None and not re.search(r"\bNONE\b", text) and not indeterminate:
        problems.append("expenditures not read")
    if table is not None:
        problems += _check(table)
        biens = [c for c, _ in table.columns if _BIENNIUM.match(c)]
        for name, vals in table.rows:
            for b in biens:
                if b in vals:
                    amounts.setdefault(b, {})[" ".join(name.split())] = int(vals[b])
        if table.fte and biens and biens[0] in table.fte:
            fte = table.fte[biens[0]]
    local: bool | None = None
    heads = [i for i, ln in enumerate(spend) if ln[0].text in _LOCAL_HEADS]
    if heads:  # a judicial note: any county or city amount is a local impact
        rest = [w for ln in spend[heads[0] :] for w in ln]
        local = any(
            _NUMBER.match(w.text) and any(c in "123456789" for c in w.text) and w.x0 > 200
            for w in rest
            if not _BIENNIUM.match(w.text) and not _YEAR.match(w.text)
        )
    impact: Impact | None
    if amounts and any(v for b in amounts.values() for v in b.values()):
        impact = "estimated"
    elif indeterminate:
        impact = "indeterminate"
    elif none or re.search(r"\bNONE\b", text) or amounts:
        impact = "none"  # the box, NONE, or a table of zeros
    else:
        impact = None
    return AgencyNote(
        agency=agency or "",
        agency_code=code,
        form=form,
        page=page,
        amounts=amounts,
        fte=fte,
        local_impact=local,
        impact=impact,
        parse_status="needs_review" if problems else "parsed",
        problems=tuple(problems),
    )


def _local_note(lines: list[list[Word]], page: int) -> AgencyNote:
    none = _checked(lines, "No fiscal impacts.")
    estimates = _section(lines, r"^Estimated revenue impacts", r"^Part III")
    text = " ".join(_text(ln) for ln in estimates)
    amounts_printed = bool(re.search(r"\d{1,3},\d{3}|\$\s?\d", text))
    indeterminate = "indeterminate" in text
    problems = ["local government amounts are not read"] if amounts_printed else []
    impact: Impact | None = (
        "none"
        if none
        else "estimated"
        if amounts_printed
        else "indeterminate"
        if indeterminate
        else None
    )
    return AgencyNote(
        agency=LOCAL_AGENCY,
        agency_code=None,
        form="local",
        page=page,
        amounts={},
        fte=None,
        local_impact=not none,
        impact=impact,
        parse_status="needs_review" if problems else "parsed",
        problems=tuple(problems),
    )


def _kind(text: str) -> Form | None:
    if "Part I: Estimates" in text:
        for title, form in _TITLES:
            if title in text:
                return form
    if "LOCAL GOVERNMENT FISCAL NOTE" in text and "Part II: Estimates" in text:
        return "local"
    return None


def parse_package(pdf: bytes) -> PackageNotes:
    """Every agency note in one package PDF."""
    try:
        doc = pdfium.PdfDocument(pdf)
    except pdfium.PdfiumError as e:
        return PackageNotes([], 0, f"not a readable PDF: {e}")
    try:
        notes: list[AgencyNote] = []
        for n in range(len(doc)):
            page = doc[n]
            try:
                tp = page.get_textpage()
                try:
                    kind = _kind(tp.get_text_range())
                finally:
                    tp.close()
                if kind is None:
                    continue
                lines = _lines(_words(page))
                note = (
                    _local_note(lines, n + 1)
                    if kind == "local"
                    else _state_note(lines, kind, n + 1)
                )
                notes.append(note)
            finally:
                page.close()
        problem = None if notes else "no agency note found"
        return PackageNotes(notes, len(doc), problem)
    finally:
        doc.close()
