"""North Carolina Secretary of State lobbyist principal compilation reports (K-1006, decision
0903).

Each year's report lists every principal: a row of its own expense report, then a row for each of
its lobbyists. The page offers a year as a workbook or only as a PDF, and both are read.

The money is what a principal paid its lobbyists (by law one figure for lobbying and other work)
and its reportable lobbying expenditures, on its own row, and whatever a lobbyist's row under it
states besides: the agency's totals add both, and each row is loaded under that principal.
Contracts and business relationships with officials, which the report's Total also adds, are not
lobbying spending and are left out. A blank amount is unknown and a printed 0 is 0. A lobbyist's
row with nothing but zeros and blanks is a registration, which states no amount.

A file is refused unless its columns are those of a year already understood, every page of a PDF
holds the table, and its rows add up to the total it prints. The years and their files are the
ones the page links. A file that says its year must say the link's, and one that does not say is
taken for one year only."""

from __future__ import annotations

import ctypes
import hashlib
import html
import io
import re
import zipfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urljoin
from xml.etree import ElementTree

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from kestrel_ingest.lobbying.states import files, inventory
from kestrel_ingest.lobbying.states.asking import Asking
from kestrel_ingest.lobbying.states.base import (
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)
from kestrel_ingest.pipeline.runs import load_cursor

PAGE = "https://www.sosnc.gov/divisions/lobbying/compilation_reports"
VERSION = "nc-1"
PRINCIPAL = "Principal's Expenses"
EXPENSES = ("OT", "TL", "EN", "FB", "ME", "GI", "Solicitation", "Direct Event", "Reim. Event")
COMPENSATION = ("Compensation", "Cumulative Compensation", "Comp New Law")
NOT_SPENDING = ("Contracts",)
TOTAL = "Total"
COLUMNS = (*EXPENSES, *COMPENSATION, *NOT_SPENDING, TOTAL)
_CODES = ("OT", "TL", "EN", "FB", "ME", "GI")
# Every column of a report, in order, as the reports so far print them. The compensation column's
# name varies. A heading that went missing would drop its figures and still leave Total right, so
# any other set of columns is refused until someone has looked at it.
LAYOUTS = (
    (*_CODES, "Contracts", "Solicitation", "Direct Event", "Reim. Event", "", TOTAL),  # to 2019
    (*_CODES, "Contracts", "Direct Event", "Reim. Event", "", TOTAL),  # 2020, 2023, 2025
    (*_CODES, "Contracts", "Direct Event", "", TOTAL),  # 2021, 2024
    (*_CODES, "Direct Event", "", TOTAL),  # 2022
)
CENT = Decimal("0.01")

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_LINK = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_NAMED = re.compile(r"^(\d{4}) Principal Compilation Report(?: Final)? ?\((Excel|PDF)\)$")
_NOT_TABLE = re.compile(r"^(Principal Compilation Report|Principal$|Term:|Page \d+ of \d+)")
_FOOT = re.compile(r"\s*Page (\d+) of (\d+)")
LEVEL = 3.0  # points two pieces of one line may differ in height
INDENT = 4.0  # and in left edge within one column


class TotalsError(SourceError):
    """A whole file whose rows do not add up to its own printed totals."""


@dataclass(frozen=True)
class File:
    url: str
    pdf: bool


def offered(page: str) -> dict[int, File]:
    """The principal compilation report of each year the page links, a workbook before a PDF."""
    out: dict[int, File] = {}
    for href, words in _LINK.findall(page):
        label = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", words)).split())
        if found := _NAMED.match(label):
            year, pdf = int(found[1]), found[2] == "PDF"
            if year not in out or (out[year].pdf and not pdf):
                out[year] = File(urljoin(PAGE, html.unescape(href)), pdf)
    if not out:
        raise SourceError("no principal compilation report linked on the page")
    return out


@dataclass
class Line:
    principal: str
    lobbyist: str  # empty on the principal's own row
    cells: list[Decimal | None]  # by the file's columns; None is blank


@dataclass
class Table:
    year: int | None  # as the file states it
    columns: list[str]
    lines: list[Line]
    footer: dict[str, Decimal | None]


def _known(columns: list[str]) -> None:
    if tuple("" if c in COMPENSATION else c for c in columns) not in LAYOUTS:
        raise SourceError(f"unknown columns: {', '.join(columns)}")


def _amount(value: str) -> Decimal | None:
    text = value.strip().replace("$", "").replace(",", "")
    if not text:
        return None
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text).quantize(CENT)
    except InvalidOperation as err:
        raise SourceError(f"an amount that cannot be read: {value!r}") from err


def _sum(values: Iterable[Decimal | None]) -> Decimal | None:
    """The amounts that are stated, added; None when none is."""
    stated = [v for v in values if v is not None]
    return sum(stated, Decimal(0)) if stated else None


def _term(words: str) -> int | None:
    """The year a file says it is of: some years' files do not say."""
    found = re.search(r"Term:\s*(\d{4})", words)
    return int(found[1]) if found else None


def workbook(body: bytes) -> Table:
    try:
        book = zipfile.ZipFile(io.BytesIO(body))
        shared = [
            "".join(t.text or "" for t in item.iter(f"{_NS}t"))
            for item in ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
        ]
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as err:
        raise SourceError(f"not the expected workbook: {err}") from err
    grid: list[dict[str, str]] = []
    for row in sheet.iter(f"{_NS}row"):
        cells = {}
        for c in row.findall(f"{_NS}c"):
            value = c.find(f"{_NS}v")
            if value is not None and value.text is not None:
                text = shared[int(value.text)] if c.get("t") == "s" else value.text
                cells[str(c.get("r")).rstrip("0123456789")] = text.strip()
        if any(cells.values()):
            grid.append(cells)
    at = next((i for i, r in enumerate(grid) if "OT" in r.values()), None)
    if at is None:
        raise SourceError("no column headings in the workbook")
    head = {col: name for col, name in grid[at].items() if name and col not in ("A", "B")}
    _known(list(head.values()))
    year = _term(" ".join(v for r in grid[:at] for v in r.values()))
    rows, footer = grid[at + 1 : -1], grid[-1] if len(grid) > at + 1 else {}
    if footer.get("B") or not all(footer.get(c) for c in head):
        raise SourceError("the workbook does not end with its totals: it may be cut")
    lines, principal = [], ""
    for entry in rows:
        for column, said in entry.items():  # one year has a 0 one column off, which adds nothing
            if column not in ("A", "B", *head) and _amount(said):
                raise SourceError(f"figures in column {column}, which has no heading")
        name, second = entry.get("A", ""), entry.get("B", "")
        amounts = [_amount(entry.get(c, "")) for c in head]
        if name and second == PRINCIPAL:
            principal = name
            lines.append(Line(principal, "", amounts))
        elif not name and second and principal:
            lines.append(Line(principal, second, amounts))
        elif name or second:
            raise SourceError(f"a row that cannot be read: {name!r}, {second!r}")
    totals = {n: _amount(footer.get(c, "")) for c, n in head.items()}
    return Table(year, list(head.values()), lines, totals)


# One piece of text on a page: its left edge, its height above the bottom, and its words.
Piece = tuple[float, float, str]


def _words(obj: Any, text: Any) -> str:
    """A text object's own words. (The words inside its box would take a neighbor's clipped ones
    with them.)"""
    size = pdfium_c.FPDFTextObj_GetText(obj.raw, text.raw, None, 0)
    buffer = (ctypes.c_ushort * (size // 2 + 1))()
    pdfium_c.FPDFTextObj_GetText(obj.raw, text.raw, buffer, size)
    return bytes(buffer)[: max(size - 2, 0)].decode("utf-16-le", "replace").strip()


def _pages(body: bytes) -> list[list[Piece]]:
    """Each page's text. A page number, where the file prints them, must be the page's own, and a
    picture may be a page of the table that nobody can read, so a file with one is refused."""
    if b"%%EOF" not in body[-1024:]:
        raise SourceError("not a whole PDF")
    kinds = [pdfium_c.FPDF_PAGEOBJ_TEXT, pdfium_c.FPDF_PAGEOBJ_IMAGE]
    out: list[list[Piece]] = []
    numbers: list[set[tuple[int, int]]] = []
    try:
        document = pdfium.PdfDocument(body)
        for page in document:
            text = page.get_textpage()
            found: list[Piece] = []
            numbers.append(set())
            for obj in page.get_objects(filter=kinds, max_depth=3):
                if obj.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
                    raise SourceError(f"page {len(out) + 1} holds a picture, not only the table")
                left, bottom = obj.get_bounds()[:2]
                words = _words(obj, text)
                numbers[-1] |= {(int(n), int(of)) for n, of in _FOOT.findall(words)}
                if words := _FOOT.sub("", words).strip():
                    found.append((left, bottom, words))
            out.append(found)
        document.close()
    except pdfium.PdfiumError as err:
        raise SourceError(f"the PDF cannot be read: {err}") from err
    if any(numbers):
        for at, stated in enumerate(numbers, 1):
            if stated != {(at, len(out))}:
                raise SourceError(f"page {at} of {len(out)} is not numbered so: pages are missing")
    return out


def _lines(pieces: list[Piece]) -> list[list[Piece]]:
    """The pieces in rows of equal height, top first, each left to right."""
    out: list[list[Piece]] = []
    for piece in sorted(pieces, key=lambda p: (-p[1], p[0])):
        if out and out[-1][0][1] - piece[1] <= LEVEL:
            out[-1].append(piece)
        else:
            out.append([piece])
    return [sorted(line) for line in out]


@dataclass
class _Row:
    lobbyist: list[str]  # the label column's words: 'Principal's Expenses' on the principal's row
    figures: list[str]
    principal: list[str]  # the principal's name, shared by its block's rows


def _extend(name: list[str], more: list[str]) -> None:
    """Add to a principal's name what a later page shows of it. That page may draw the whole name
    again, its end, or only the rest."""
    have, add = " ".join(name).split(), " ".join(more)
    if not add or f" {add} " in f" {' '.join(have)} ":
        return
    shared = next((k for k in range(min(len(have), len(more)), 0, -1) if have[-k:] == more[:k]), 0)
    name[:] = [*have, *more[shared:]]


def printed(pages: list[list[Piece]]) -> Table:
    """The table as printed. A row's figures stand level with the first line of its label; the
    principal's name stands in its own column beside its block. Some years print the columns on
    two facing pages: the second page's figures complete the first's rows in order."""
    # The table runs from the first page to its totals. One year's file has blank pages after them.
    held = [any(w.startswith("$") for _, _, w in page) for page in pages]
    if True not in held:
        raise SourceError("no page of the PDF holds the table")
    end = len(held) - held[::-1].index(True)
    if False in held[:end]:
        raise SourceError(f"page {held.index(False) + 1} holds no table that can be read")
    if at := next((i for i, page in enumerate(pages[end:], end + 1) if page), 0):
        raise SourceError(f"page {at}, after the totals, holds something else")
    pages = pages[:end]
    columns: list[str] = []
    for page in pages[:2]:
        for _, _, heading in sorted(p for p in page if p[2] in COLUMNS):
            if heading not in columns:
                columns.append(heading)
    marks = sorted(x for page in pages for x, _, t in page if t.startswith("Principal's"))
    _known(columns)
    if not marks:
        raise SourceError("no principal's row in the PDF")
    label_at, width = marks[len(marks) // 2], len(columns)
    rows: list[_Row] = []
    totals: list[str] = []
    short = 0  # the first row still waiting for its second page
    name: list[str] = []  # the current principal's
    for page in pages:
        stated = {words for _, _, words in page if words in COLUMNS}
        lines_of = [p for p in page if p[2] not in COLUMNS and not _NOT_TABLE.match(p[2])]
        if TOTAL in stated and "OT" not in stated:  # the second of two facing pages
            for line in _lines(lines_of):
                figures = [w for _, _, w in line if w.startswith("$")]
                if not figures:
                    continue
                if short < len(rows) and len(rows[short].figures) + len(figures) <= width:
                    rows[short].figures += figures
                    short += len(rows[short].figures) == width
                else:
                    totals += figures
            continue
        levelled = _lines([p for p in lines_of if p[2].startswith("$")])
        texts = [p for p in lines_of if not p[2].startswith("$")]
        level = [line[0][1] + LEVEL for line in levelled]  # each row's top, the highest first

        def under(y: float, level: list[float] = level) -> int:
            """The row of figures level with or just above a height; -1 above the page's first."""
            return sum(top >= y for top in level) - 1

        labels: list[list[str]] = [[] for _ in levelled]
        for x, y, said in sorted(texts, key=lambda p: (-p[1], p[0])):
            if x < label_at - INDENT:
                continue
            if (at := under(y)) >= 0:
                labels[at].append(said)
            elif rows:  # a name the page before cut
                rows[-1].lobbyist.append(said)
        opened: dict[int, list[str]] = {}  # each block opened here: its row, its name
        first = name  # the principal the page continues
        for at, (line, label) in enumerate(zip(levelled, labels, strict=True)):
            beside = any(x < label_at - INDENT and under(y) == at for x, y, _ in texts)
            if not label and beside:
                label = ["Principal's Expenses"]  # one row prints a name and no label
            if not label:
                totals += [w for _, _, w in line]
                continue
            if label[0].startswith("Principal's"):
                name = opened[at] = []
            elif not name and not opened and not rows:
                raise SourceError(f"a lobbyist before any principal: {label[0]!r}")
            if totals:
                raise SourceError("rows after the totals: pages are missing or out of order")
            rows.append(_Row(label, [w for _, _, w in line], name))
        carried: list[str] = []  # words above this page's first principal
        for x, y, said in sorted(texts, key=lambda p: -p[1]):
            if x >= label_at - INDENT:
                continue
            row_at = under(y)
            block = [n for i, n in opened.items() if i <= row_at]
            (block[-1] if block else carried).extend(said.split())
        _extend(first, carried)
    if len(totals) != width or any(len(r.figures) != width for r in rows):
        raise SourceError("rows or totals are not of the columns' width: the file may be cut")
    lines_out = []
    for row in rows:
        named = " ".join(" ".join(row.lobbyist).split())
        principal = " ".join(" ".join(row.principal).split())
        lobbyist = "" if named.startswith("Principal's") else named
        if not principal or not named:
            raise SourceError("a row without a name: the layout changed")
        lines_out.append(Line(principal, lobbyist, [_amount(v) for v in row.figures]))
    footer = {c: _amount(v) for c, v in zip(columns, totals, strict=True)}
    year = _term(" ".join(w for _, _, w in pages[0]))
    return Table(year, columns, lines_out, footer)


def checked(table: Table, pdf: bool) -> None:
    """The rows add up to what the file prints. A PDF's totals are all of one making, so each
    column must agree. A workbook's Total is a formula; its other totals are typed in and one
    year's are stale, so only Total is compared."""
    if not any(not line.lobbyist for line in table.lines):
        raise SourceError("no principals in the report")
    for at, column in enumerate(table.columns):
        if pdf or column == TOTAL:
            added, shown = _sum(line.cells[at] for line in table.lines), table.footer[column]
            if added is None or shown is None or abs(added - shown) > CENT:
                raise TotalsError(f"{column} adds to {added}, not the {shown} shown")


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def build(table: Table, year: int, url: str, raw_id: int, counts: Counter[str]) -> list[Report]:
    first, final = date(year, 1, 1), date(year, 12, 31)
    spent = [i for i, c in enumerate(table.columns) if c in EXPENSES]
    paid = [i for i, c in enumerate(table.columns) if c in COMPENSATION]
    if len(paid) != 1:
        raise SourceError(f"{year}: {len(paid)} compensation columns")
    out: dict[str, Report] = {}
    seen: Counter[str] = Counter()  # principals listed under one name
    who = ""  # the current principal's key part
    for line in table.lines:
        principal = " ".join(line.principal.split())
        if not line.lobbyist:
            seen[_id(principal)] += 1
            who = _id(principal) + (f"-{seen[_id(principal)]}" if seen[_id(principal)] > 1 else "")
            key = f"nc:{year}:p:{who}"
            out[key] = Report(
                key, f"p-{_id(principal)}", principal, principal, first, final, url,
                compensation=line.cells[paid[0]],
                expenses=_sum(line.cells[i] for i in spent), raw_id=raw_id,
            )  # fmt: skip
            continue
        name = " ".join(line.lobbyist.split())
        pay, costs = line.cells[paid[0]], _sum(line.cells[i] for i in spent)
        if pay or any(line.cells[i] for i in spent):
            counts["lobbyist_rows_with_amounts"] += 1
        else:
            pay = costs = None  # a registration
        key = f"nc:{year}:l:{who}:{_id(name)}"
        if key in out:  # listed twice under one principal
            rep = out[key]
            rep.compensation = _sum((rep.compensation, pay))
            rep.expenses = _sum((rep.expenses, costs))
            continue
        out[key] = Report(
            key, f"l-{_id(name)}", name, principal, first, final, url,
            compensation=pay, expenses=costs, raw_id=raw_id,
        )  # fmt: skip
    return list(out.values())


@dataclass
class NorthCarolina:
    abbr: str = "nc"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:nc/government"
    source: str = "nc-sos-lobby"
    whole_slices = True  # a year's report is published once, whole (decision 0956)
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _asking: Asking = field(default_factory=Asking)
    _taken: tuple[Any, dict[str, str]] = field(default=(None, {}))  # a run's files, by year

    def filing(self, source_key: str) -> str:
        """One principal's report for the year: its own row and its lobbyists', which are
        `nc:<year>:p:<who>` and `nc:<year>:l:<who>:<lobbyist>`."""
        state, year, _, who = source_key.split(":")[:4]
        return f"{state}:{year}:{who}"

    def slices(self, floor: int, today: date) -> list[str]:
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _only(self, slice_id: str, digest: str, fetch: Fetcher) -> None:
        """Refuse a file that does not say its year and is already another year's."""
        if self._taken[0] != fetch.run.id:
            saved = load_cursor(fetch.conn, self.source, self.jurisdiction).value
            fetch.conn.commit()
            held = {
                y: e.get("digest", "") for y, e in saved.get("slices", {}).items() if e.get("rows")
            }
            self._taken = (fetch.run.id, held)
        others = [y for y, d in self._taken[1].items() if d == digest and y != slice_id]
        if others:
            raise SourceError(
                f"{slice_id}: the file does not say its year and is the one loaded for {others[0]}"
            )
        self._taken[1][slice_id] = digest

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        file = self._asking.shared(fetch, PAGE, offered).get(int(slice_id))
        if file is None:  # not published yet, or no longer linked: stored rows stay
            return None
        known = last if last.get("url") == file.url else {}
        got = self._asking.get(
            fetch, file.url, etag=known.get("etag"), last_modified=known.get("modified")
        )
        if got.status == 304:
            return None
        digest = digest_of(VERSION, got.body)
        state: dict[str, Any] = {"url": file.url, **files.validators(got)}
        before: dict[str, int] = last.get("rows", {})
        if digest == last.get("digest"):
            return Slice(digest, {**state, "rows": before}, lambda: [])  # never built
        table = workbook(got.body) if not file.pdf else printed(_pages(got.body))
        if table.year not in (None, int(slice_id)):
            raise SourceError(f"{slice_id}: the file is of {table.year}")
        try:
            checked(table, file.pdf)
        except TotalsError:
            if before:
                raise
            # Never loaded: it stays unloaded, and is not asked about again until it changes.
            fetch.run.counts["years_totals_wrong"] += 1
            return Slice(digest, {**state, "rows": {}}, lambda: [])
        counted = Counter("lobbyists" if x.lobbyist else "principals" for x in table.lines)
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        if table.year is None:
            self._only(slice_id, digest, fetch)
        return Slice(
            digest,
            {**state, "rows": dict(counted)},
            lambda: build(table, int(slice_id), file.url, got.raw_id, fetch.run.counts),
        )
