"""The fiscal note a Maryland bill page names (K-464, decision 0517).

The page the adapter fetches for every bill (`Legislation/Details/<bill>?ys=<code>`) has an
"Analysis" row: the Department of Legislative Services' "Fiscal and Policy Note", a PDF under
`/<code>/fnotes/`, sometimes beside an Attorney General's letter or a commission report. Only the
note is taken. Kestrel links to it and does not read it (decision 0301's tier A-PDF, link only
until a parser lands), so nothing more is fetched.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin

from kestrel_ingest.adapters.md_mgaleg.endpoints import HOST
from kestrel_ingest.snapshot import FiscalLinkSnap

_NOTE = re.compile(r"/fnotes/[^/]+/(?P<stem>[a-z0-9]+)\.pdf$", re.IGNORECASE)


class _Analysis(HTMLParser):
    """The links of the <dd> after the <dt> that reads 'Analysis'."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.dt: list[str] | None = None
        self.armed = False  # the last <dt> read 'Analysis'
        self.in_dd = False
        self.link: tuple[str, list[str]] | None = None
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "dt":
            self.dt, self.armed, self.in_dd = [], False, False
        elif tag == "dd":
            self.in_dd = self.armed
        elif tag == "a" and self.in_dd:
            self.link = (dict(attrs).get("href") or "", [])

    def handle_endtag(self, tag: str) -> None:
        if tag == "dt" and self.dt is not None:
            self.armed = " ".join("".join(self.dt).split()) == "Analysis"
            self.dt = None
        elif tag == "dd":
            self.in_dd = self.armed = False
        elif tag == "a" and self.link is not None:
            self.links.append((self.link[0], " ".join("".join(self.link[1]).split())))
            self.link = None

    def handle_data(self, data: str) -> None:
        if self.dt is not None:
            self.dt.append(data)
        if self.link is not None:
            self.link[1].append(data)


def fiscal_links(page: bytes, code: str) -> tuple[FiscalLinkSnap, ...]:
    """The Fiscal and Policy Note the bill page names, keyed '<code>/<file stem>'."""
    parser = _Analysis()
    parser.feed(page.decode("utf-8", "replace"))
    out: dict[str, FiscalLinkSnap] = {}
    for href, text in parser.links:
        m = _NOTE.search(href)
        if not m:
            continue
        key = f"{code}/{m['stem'].lower()}"
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="md-dls",
                source_key=key,
                title=text or "Fiscal and Policy Note",
                url=urljoin(HOST + "/", href),
                # The panel heads a note with its version: DLS revises one note in place.
                version_key="Revised" if "(revised)" in text.lower() else None,
            ),
        )
    return tuple(out.values())
