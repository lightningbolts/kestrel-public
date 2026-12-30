"""Tables and text out of a fiscal note's HTML, with the standard library only (K-224).

Each table is its attributes and its rows; each row is its cells' text with spaces collapsed. A
table inside a table is its own table. `money()` reads a dollar figure as printed.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser


@dataclass
class Table:
    attrs: dict[str, str]
    rows: list[list[str]] = field(default_factory=list)


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[Table] = []
        self.links: list[str] = []
        self.text: list[str] = []
        self._stack: list[tuple[Table, list[str] | None, list[str] | None]] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "table":
            self._stack.append((Table(a), None, None))
        elif tag == "tr" and self._stack:
            t, _, _ = self._stack[-1]
            self._stack[-1] = (t, [], None)
        elif tag in ("td", "th") and self._stack and self._stack[-1][1] is not None:
            t, row, _ = self._stack[-1]
            self._stack[-1] = (t, row, [])
        elif tag in ("br", "p", "div") and self._stack and self._stack[-1][2] is not None:
            self._stack[-1][2].append(" ")
        if tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3"):
            self.text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th") and self._stack:
            t, row, cell = self._stack[-1]
            if row is not None and cell is not None:
                row.append(" ".join("".join(cell).split()))
                self._stack[-1] = (t, row, None)
        elif tag == "tr" and self._stack:
            t, row, _ = self._stack[-1]
            if row is not None:
                t.rows.append(row)
            self._stack[-1] = (t, None, None)
        elif tag == "table" and self._stack:
            self.tables.append(self._stack.pop()[0])

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.text.append(data)
        if self._stack and self._stack[-1][2] is not None:
            self._stack[-1][2].append(data)


@dataclass(frozen=True)
class Page:
    tables: list[Table]
    links: list[str]
    text: str  # the page's text, one line per block, spaces collapsed


def read(body: str) -> Page:
    p = _Parser()
    p.feed(body)
    p.close()
    while p._stack:  # an unclosed table still counts
        p.tables.append(p._stack.pop()[0])
    lines = (" ".join(line.split()) for line in "".join(p.text).splitlines())
    return Page(p.tables, p.links, "\n".join(line for line in lines if line))


def decode(payload: bytes) -> str:
    """The page as text: UTF-8 when it is, else Windows-1252 (the Texas and Maine notes)."""
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload.decode("cp1252", errors="replace")


_MONEY = re.compile(r"^(\()?\s*-?\s*\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(\))?$")


def money(cell: str) -> int | None:
    """'$12,000' -> 12000, '($9,900)' and '$(38,900)' -> negative, '-' and '' -> 0, text -> None."""
    s = html.unescape(cell).replace("−", "-").replace(" ", "").strip()
    if s in ("", "-", "--", "$-", "$0", "0"):
        return 0
    neg = s.startswith("-") or s.startswith("$-")
    s = s.replace("$", "").lstrip("-")
    m = _MONEY.match(s)
    if not m or bool(m.group(1)) != bool(m.group(3)):
        return None
    n = int(m.group(2).replace(",", ""))
    return -n if (neg or m.group(1)) else n
