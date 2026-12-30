"""The history table of a Maryland bill page (`Legislation/Details/<bill>?ys=<code>`).

The page shows the table twice, once for phones (`detailsHistoryMobile`) and once for wider
screens (`detailsHistory`). Only `detailsHistory` is read: five cells per row, Chamber, Calendar
Date, Legislative Date, Action, and Proceedings. A row with no chamber and no dates is an
attachment to the history: a bill text ('Text - First - ...') or a committee vote ('Vote - House -
Committee - ...'), each a link.

The page is the Assembly's own and undocumented, so its shape is checked (decision 0149,
section 1 rule 9): a page with no history table, or a row that is not five cells, raises
`ShapeChanged` instead of writing a bill with a wrong history.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser


class ShapeChanged(ValueError):
    """The source's page or file no longer has the shape this adapter reads."""


@dataclass(frozen=True)
class Link:
    href: str
    text: str


@dataclass(frozen=True)
class Row:
    chamber: str  # 'House', 'Senate', 'Post Passage', or '' for an attachment row
    calendar_on: date | None
    legislative_on: date | None
    action: str  # the action cell's text, spaces collapsed
    links: tuple[Link, ...]  # the action cell's links


def _space(text: str) -> str:
    return " ".join(text.split())


def _date(text: str) -> date | None:
    text = text.strip()
    if not text:
        return None
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if not m:
        raise ShapeChanged(f"not a history date: {text!r}")
    return date(int(m[3]), int(m[1]), int(m[2]))


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0  # table nesting inside detailsHistory; 0 when outside it
        self.found = False
        self.in_body = False
        self.rows: list[list[tuple[str, list[Link]]]] = []
        self.cell: list[str] | None = None
        self.cell_links: list[Link] = []
        self.link: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "table":
            if self.depth:
                self.depth += 1
            elif a.get("id") == "detailsHistory":
                self.depth = 1
                self.found = True
            return
        if self.depth != 1:
            return
        if tag == "tbody":
            self.in_body = True
        elif tag == "tr" and self.in_body:
            self.rows.append([])
        elif tag == "td" and self.in_body and self.rows:
            self.cell, self.cell_links = [], []
        elif tag == "a" and self.cell is not None:
            self.link = (a.get("href") or "", [])

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self.depth:
            self.depth -= 1
            return
        if self.depth != 1:
            return
        if tag == "tbody":
            self.in_body = False
        elif tag == "a" and self.link is not None:
            href, parts = self.link
            self.cell_links.append(Link(href, _space("".join(parts))))
            self.link = None
        elif tag == "td" and self.cell is not None:
            self.rows[-1].append((_space("".join(self.cell)), self.cell_links))
            self.cell = None

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)
            if self.link is not None:
                self.link[1].append(data)


def parse_history(html: bytes) -> list[Row]:
    table = _Table()
    table.feed(html.decode("utf-8", errors="replace"))
    if not table.found:
        raise ShapeChanged("the bill page has no detailsHistory table")
    rows: list[Row] = []
    for cells in table.rows:
        if len(cells) != 5:
            raise ShapeChanged(f"a history row has {len(cells)} cells, not 5")
        chamber, calendar, legislative = cells[0][0], cells[1][0], cells[2][0]
        action, links = cells[3]
        if not re.fullmatch(r"[A-Za-z ]*", chamber):
            raise ShapeChanged(f"not a chamber in the history: {chamber!r}")
        rows.append(Row(chamber, _date(calendar), _date(legislative), action, tuple(links)))
    return rows


_VOTE_PDF = re.compile(r"^/\d{4}(?:RS|S\d)/votes(?:_comm)?/", re.I)


def vote_links(rows: list[Row]) -> list[str]:
    """Every roll call PDF the history links, floor ('/2026RS/votes/house/0062.pdf') and
    committee ('/2026RS/votes_comm/hb0001_ent.pdf'), once each, in history order."""
    out: list[str] = []
    for row in rows:
        for link in row.links:
            if _VOTE_PDF.match(link.href) and link.href.lower().endswith(".pdf"):
                if link.href not in out:
                    out.append(link.href)
    return out
