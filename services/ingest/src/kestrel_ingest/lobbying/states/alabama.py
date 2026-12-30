"""Alabama Ethics Commission registered lobbyist lists (K-1061, decision 0926).

One PDF a year: each lobbyist's name, address and phone, then the principals they are registered
for. The current year's list is made when it is asked for; a finished year's is in the archive. A
row is one lobbyist, principal and year, with no amount and no bill: the lists state neither.

The lists are read by where each line stands and how it is set: a lobbyist's name is bold at the
left, the address is plain at the left, a principal is plain further right. Only the names and
principals are read. A name too long for its line ends in a space and goes on in the next one.

A block is a name, the address, the phone and then the principals. A plain line at the left after a
block's phone or a principal, or a bold one out of place, is a heading that cannot be read: the
list is refused, or its principals would be given to the lobbyist before.

A lobbyist is a name, and every block under one name is that lobbyist's: the lists hold nothing else
that lasts."""

from __future__ import annotations

import hashlib
import html
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urljoin

import pypdf

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.asking import Asking
from kestrel_ingest.lobbying.states.base import (
    Fetched,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

ARCHIVE = "https://ethics.alabama.gov/LobbyistList.aspx"
LOBBYISTS = "https://ethics.alabama.gov/lobbyists.aspx"  # links the current year's list
VERSION = "al-1"
UNREAD_MAX = 25
INDENT = 50  # how far right of the names a principal stands, at least
_HEADING = re.compile(r"(\d{4}) REGISTERED LOBBYIST LIST")
_PAGE = re.compile(r"(\d+) of (\d+)")
_PHONE = re.compile(r"\d{3}\D{0,3}\d{3}\D{0,3}\d{4}")
# The first page prints its letterhead and closing notice after the list, some of it where a
# principal would stand. From any of these on, only the page number is read.
_AFTER = ("STATE OF ALABAMA", "Commissioners", "This Lobbyist List is current")
_CURRENT = re.compile(r'\d{4}\s+Registered Lobbyist List\s*\(\s*<a\b[^>]*?href="([^"]+)"')
_LINK = re.compile(r'href="([^"]+\.pdf)"[^>]*>(.*?)</a>', re.S)

Pair = tuple[str, str]  # lobbyist, principal
Block = tuple[str, list[str]]


def _text(value: str) -> str:
    return " ".join(value.split())


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def current_link(page: str) -> str:
    """The list of the current year: the one link after its name, on the source's own site."""
    urls = {urljoin(LOBBYISTS, html.unescape(href)) for href in _CURRENT.findall(page)}
    url = urls.pop() if len(urls) == 1 else ""
    if not re.match(r"https://[\w-]+\.alabama\.gov/", url):
        raise SourceError(f"{LOBBYISTS}: the current list is not linked")
    return url


def archive_links(page: str) -> dict[int, str]:
    """Each finished year's list, by the year its link names."""
    out: dict[int, str] = {}
    for href, words in _LINK.findall(page):
        label = _text(re.sub(r"<[^>]+>", "", words))
        found = re.fullmatch(r"(\d{4}) Registered Lobbyist List", label)
        if found:
            out[int(found[1])] = urljoin(ARCHIVE, href)
    if not out:
        raise SourceError(f"{ARCHIVE}: no list is linked")
    return out


def pieces(body: bytes) -> Iterator[list[tuple[float, float, str, float, str]]]:
    """Each page's lines as (height, left, font, size, text), in the order they are printed."""
    if not body.startswith(b"%PDF") or b"%%EOF" not in body[-1024:]:
        raise SourceError("not a whole PDF")
    try:
        for page in pypdf.PdfReader(io.BytesIO(body)).pages:
            found: list[tuple[float, float, str, float, str]] = []

            def visit(
                text: str, cm: list[float], tm: list[float], font: Any, size: float,
                found: list[tuple[float, float, str, float, str]] = found,
            ) -> None:  # fmt: skip
                if text.strip():
                    x = tm[4] * cm[0] + cm[4]
                    y = tm[5] * cm[3] + cm[5]
                    name = str((font or {}).get("/BaseFont", ""))
                    found.append((y, x, name, size, text.rstrip("\r\n")))

            page.extract_text(visitor_text=visit)
            yield found
    except pypdf.errors.PyPdfError as err:
        raise SourceError(f"the PDF cannot be read: {err}") from err


def blocks(body: bytes) -> tuple[int, list[Block], int]:
    """The list's year, its lobbyists each with their principals, and how many lines stand where no
    line of the list does."""
    year = 0
    out: list[Block] = []
    unread = 0
    left = indent = 0.0
    open_line = False  # the last principal goes on
    phoned = False  # the block's phone has been passed
    pages = 0
    numbers: list[tuple[int, int]] = []
    for lines in pieces(body):
        pages += 1
        after = False
        for _, x, font, size, text in lines:
            words = _text(text)
            if found := _HEADING.fullmatch(words):
                year = int(found[1])
            elif (found := _PAGE.fullmatch(words)) and "Bold" in font:
                numbers.append((int(found[1]), int(found[2])))
            elif after or words.startswith(_AFTER):
                after = True
            elif "Bold" in font and round(size) == 10:
                if left and abs(x - left) > 2:
                    raise SourceError(f"page {pages}: a heading out of place")
                left, open_line, phoned = x, False, False
                out.append((words, []))
            elif not out:  # the letterhead
                continue
            elif x < left + 2:  # an address or a phone
                if phoned or out[-1][1]:
                    raise SourceError(f"page {pages}: a heading that cannot be read")
                open_line, phoned = False, bool(_PHONE.search(words))
            elif x >= left + INDENT and (not indent or abs(x - indent) <= 2):
                indent = x
                if open_line:
                    out[-1][1][-1] = f"{out[-1][1][-1]} {words}"
                else:
                    out[-1][1].append(words)
                open_line = text.endswith(" ")
            else:
                unread += 1
    if not year or not out:
        raise SourceError("not a registered lobbyist list")
    if numbers != [(n, pages) for n in range(1, pages + 1)]:
        raise SourceError(f"the list's page numbers do not run from 1 to {pages}")
    return year, out, unread


def pairs(found: list[Block]) -> list[tuple[str, str, str]]:
    """(lobbyist id, lobbyist, principal), each once, whatever order the blocks are in."""
    out: dict[tuple[str, str], tuple[str, str, str]] = {}
    for name, principals in sorted(found):
        for principal in sorted(principals):
            who = _id(name)
            out.setdefault((who, principal.casefold()), (who, name, principal))
    return sorted(out.values())


@dataclass
class Alabama:
    abbr: str = "al"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:al/government"
    source: str = "al-ethics-lobby"
    ends_when_refused: bool = True  # see live.py
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _asking: Asking = field(default_factory=Asking)
    _current: tuple[int, tuple[str, int, list[Block], int, int] | Exception] | None = field(
        default=None
    )
    _today: date = field(default_factory=date.today)

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _read_current(self, fetch: Fetcher) -> tuple[str, int, list[Block], int, int]:
        """Today's list, asked for once a run: address, year, blocks, unread lines, raw row."""
        if self._current is None or self._current[0] != fetch.run.id:
            try:
                url = self._asking.shared(fetch, LOBBYISTS, current_link)
                got = self._asking.get(fetch, url)
                self._current = (fetch.run.id, (url, *blocks(got.body), got.raw_id))
            except Exception as err:  # noqa: BLE001 - raised below, to this year and the others
                self._current = (fetch.run.id, err)
        held = self._current[1]
        if isinstance(held, Exception):
            raise SourceError(str(held)) from held
        return held

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        url, newest, found, unread, raw_id = self._read_current(fetch)
        if year != newest:
            if year > newest:
                return None
            links = self._asking.shared(fetch, ARCHIVE, archive_links)
            if year not in links:  # not filed there yet, or gone: stored rows stay
                return None
            url = links[year]
            got: Fetched = self._asking.get(fetch, url)
            stated, found, unread = blocks(got.body)
            raw_id = got.raw_id
            if stated != year:
                raise SourceError(f"{url}: the list of {stated}, not {year}")
        rows = pairs(found)
        fetch.run.counts["lines_unread"] += unread
        before: dict[str, int] = last.get("rows", {})
        if unread > UNREAD_MAX or unread and before:  # whose lines they were is not known
            raise SourceError(f"{year}: {unread} lines cannot be read; the stored rows stay")
        counted = {"registrations": len(rows)}
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        digest = digest_of(VERSION, repr(rows))
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        return Slice(
            digest,
            inventory.entry(counted, end, self._today),
            lambda: build(year, rows, url, raw_id),
        )


def build(year: int, rows: list[tuple[str, str, str]], url: str, raw_id: int) -> list[Report]:
    out = []
    for who, name, principal in rows:
        key = f"al:{year}:{who}:{_id(principal)}"
        out.append(
            Report(
                key,
                who,
                name,
                principal,
                date(year, 1, 1),
                date(year, 12, 31),
                url,
                raw_id=raw_id,
            )  # fmt: skip
        )
    return out
