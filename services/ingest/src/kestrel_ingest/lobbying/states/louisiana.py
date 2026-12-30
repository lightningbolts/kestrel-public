"""Louisiana Board of Ethics: current lobbyists and the companies they represent (K-1022, decision
0890).

One CSV holds every current lobbyist, whom each represents, since when, and the category of pay. A
row here is one lobbyist, client and calendar year. The list is of today, so only the current year
is read, and only for lobbyists registered in it.

- The category is what the lobbyist is paid for lobbying (R.S. 24:53), a range and never one figure.
  It is loaded only where the list says that the client pays the lobbyist. Otherwise the client's
  own cost is not known, and the row has no amount.
- One who stops leaves the list at once, so a row the list no longer has is a registration that
  ended, not one that never was: it stays (`keep`) unless the load is told to remove it.
- The list gives no id, so a lobbyist is a name, middle name included. Only an address could tell
  two of one name apart, and an address, or a digest of one, is not kept. They count as one:
  each client's row stands, and a client they share has one row, with no pay added twice.

The file holds addresses and phones, which are never read. No bill is named."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.base import (
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

PAGE = "https://ethics.la.gov/LobbyistLists.aspx"
EXPORT = "https://ethics.la.gov/LobbyistListsExport?Branches=ExecLegLocal&SortBy=Lobbyist"
VERSION = "la-1"
UNREAD_MAX = 25
# The file's own spellings.
LAST, FIRST, MIDDLE = "LobbyistLastName", "LobbyistFirstName", "LobbyistMiddleName"
YEARS, CLIENT = "LobbyistRegisteredBranches", "RepresenationName"
DATES, PAY = "RepresenationDatesRegistered", "RepresentationPaymentCategory"
PAID = "RepresenationPaidByRepresenation"
COLUMNS = (LAST, FIRST, MIDDLE, YEARS, CLIENT, DATES, PAY, PAID)
_DAY = r"\d{2}/\d{2}/\d{4}"
_SPAN = re.compile(rf"Active: ({_DAY}) - ({_DAY}|current)")
_MONEY = r"\$([\d,]+)"
Pay = tuple[Decimal, Decimal | None]


def rows(body: bytes) -> list[dict[str, str]]:
    text = body.decode("utf-8-sig", "replace")
    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        header = next(reader, [])
        if missing := [c for c in COLUMNS if c not in header]:
            raise SourceError(f"the list has no column {', '.join(missing)}")
        if not text.endswith("\n"):
            raise SourceError("the list is cut")
        out = []
        for cells in reader:
            if len(cells) != len(header):
                raise SourceError(f"line {reader.line_num} has {len(cells)} cells")
            out.append(dict(zip(header, cells, strict=True)))
    except csv.Error as err:
        raise SourceError(f"the list cannot be read: {err}") from err
    return out


def pay(words: str) -> Pay | None:
    """'$25,000 - $49,999', '$24,999 or less' or '$250,000 or more' as its two ends."""
    words = _text(words)
    if found := re.fullmatch(rf"{_MONEY} - {_MONEY}", words):
        return _number(found[1]), _number(found[2])
    if found := re.fullmatch(rf"{_MONEY} or less", words):
        return Decimal(0), _number(found[1])
    if found := re.fullmatch(rf"{_MONEY} or more", words):
        return _number(found[1]), None
    return None


def span(words: str) -> tuple[date, date | None] | None:
    """'Active: 01/01/2026 - current'."""
    found = _SPAN.fullmatch(_text(words))
    if not found:
        return None
    try:
        start = datetime.strptime(found[1], "%m/%d/%Y").date()
        end = None if found[2] == "current" else datetime.strptime(found[2], "%m/%d/%Y").date()
    except ValueError:
        return None
    return (start, end) if end is None or start <= end else None


def years(words: str) -> set[int]:
    """'2027: Legislative, 2026: Legislative and Executive'."""
    return {int(y) for y in re.findall(r"\b(\d{4}):", words)}


def _number(digits: str) -> Decimal:
    return Decimal(digits.replace(",", ""))


def _text(value: str) -> str:
    return " ".join(value.split())


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def _person(row: dict[str, str]) -> str:
    last, given = _text(row[LAST]), _text(f"{row[FIRST]} {row[MIDDLE]}")
    return f"{last}, {given}" if last and given else last or given


def _pair(row: dict[str, str]) -> tuple[str, str]:
    return _person(row).casefold(), _text(row[CLIENT]).casefold()


def _readable(row: dict[str, str]) -> bool:
    """A category is needed only where the client pays: elsewhere it is not used."""
    return bool(
        _person(row) and _text(row[CLIENT]) and span(row[DATES]) and years(row[YEARS])
        and (row[PAID] == "No" or row[PAID] == "Yes" and pay(row[PAY]))
    )  # fmt: skip


def _about(year: int, bad: list[dict[str, str]]) -> Callable[[str], bool]:
    """Whether a stored row may be what a line that cannot be read is about."""
    asked = [(_person(r), _text(r[CLIENT])) for r in bad]

    def about(key: str) -> bool:
        _, _, who, client = key.split(":")
        return any(
            (not name or _id(name) == who) and (not of or _id(of) == client) for name, of in asked
        )

    return lambda key: key.startswith(f"la:{year}:") and about(key)


@dataclass
class Louisiana:
    abbr: str = "la"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:la/government"
    source: str = "la-ethics-lobby"
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _today: date = field(default_factory=date.today)

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        return [str(today.year)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        got = fetch.get(EXPORT)
        # What a normal load keeps, only --allow-loss removes, so the same bytes are read again for
        # it: its digest is its own.
        told = ("allow-loss",) if self.allow_loss else ()
        digest = digest_of(VERSION, slice_id, got.body, *told)
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        found = rows(got.body)
        bad = [r for r in found if not _readable(r)]
        unread = len(bad)
        # A pair with a line that cannot be read stays whole as stored: its other line would replace
        # it with less.
        pairs = {_pair(r) for r in bad}
        good = [r for r in found if _readable(r) and _pair(r) not in pairs]
        if not good or unread > UNREAD_MAX:
            raise SourceError(f"{year}: {len(good)} rows read and {unread} not")
        # The whole list: how many of it are registered this year grows through January.
        counted = {"current lobbyists": len(found)}
        inventory.check_rows(slice_id, last.get("rows", {}), counted, self.allow_loss)
        fetch.run.counts["lines_unread"] += unread
        return Slice(
            digest,
            inventory.entry(counted, end, self._today),
            lambda: self._build(year, good, got.raw_id, fetch),
            _about(year, bad) if self.allow_loss else inventory.keeping([f"la:{year}:"]),
        )

    def _build(
        self, year: int, found: list[dict[str, str]], raw_id: int, fetch: Fetcher
    ) -> list[Report]:
        first, final = self.period(str(year))
        out: dict[str, Report] = {}
        paid: dict[str, set[Pay]] = {}
        for row in found:
            days = span(row[DATES])
            assert days  # `_readable`
            start, end = max(days[0], first), min(days[1] or final, final)
            if year not in years(row[YEARS]) or start > end:
                fetch.run.counts["not_this_year"] += 1
                continue
            name, client = _person(row), _text(row[CLIENT])
            who = _id(name)
            key = f"la:{year}:{who}:{_id(client)}"
            if row[PAID] == "Yes" and (band := pay(row[PAY])):
                paid.setdefault(key, set()).add(band)
            if (rep := out.get(key)) is None:
                out[key] = Report(key, who, name, client, start, end, PAGE, raw_id=raw_id)
            else:
                rep.period_start = min(rep.period_start, start)
                rep.period_end = max(rep.period_end, end)
        for key, bands in paid.items():
            # Listed twice for one client: one category is one amount. Two are never added; the row
            # has the range that holds both.
            highs = [high for _, high in bands]
            out[key].compensation_low = min(low for low, _ in bands)
            out[key].compensation_high = None if None in highs else max(h for h in highs if h)
            fetch.run.counts["pay_unclear"] += len(bands) > 1
        return list(out.values())
