"""Maryland State Ethics Commission lobbying data (K-1005, decision 0887).

Registrations: one CSV per lobbying year (November to October) from the public access portal, a row
per registration of a lobbyist for an employer. It gives no amount.

Money: the Commission publishes each employer's total expenditures only as PDF tables, for each
half of a lobbying year and for the whole year. A total is loaded when its name means one employer
the year's registrations name (`joined`), as one row of that employer's own with `expenses`. A full
year's table stands alone; without one the halves published are added. The lobbyists' compensation
tables count the same money from the other side and are not read.

A lobbying year is filed under the calendar year it ends in, which holds its session, and its
rows start no earlier than 1 January of that year. The years offered are read from the portal and
the tables from the Commission's page, so none is written here. The CSV holds no address, phone or
email."""

from __future__ import annotations

import csv
import hashlib
import html
import io
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urljoin

import pypdf

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.base import (
    Fetched,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

PORTAL = "https://lobby-ethics.maryland.gov/public_access"
TOTALS = "https://ethics.maryland.gov/lobbyists/lobbying-report-totals/"
VERSION = "md-2"
COLUMNS = ("Form ID", "Lobbyist/Registrant", "Employer", "Registration Period")
EXPORT_CAP = 10_000  # the portal answers at most this many rows
UNREAD_MAX = 25  # lines that may be unreadable before a file is refused
_DATE = r"([A-Z][a-z]+ \d{1,2}, \d{4})"
_RANGE = re.compile(r"([A-Z][a-z]+ \d{1,2}, \d{4}) to ([A-Z][a-z]+ \d{1,2}, \d{4})")
_AMOUNT = re.compile(r"^(.*?)\s*\$([\d,]+\.\d\d)$")
_HEADINGS = re.compile(
    r"^(EMPLOYER EXPENDITURES|Employer Total Expenditures|REVISED\b.*|\(Revised.*\)"
    r"|\d{1,2}/\d{1,2}/\d{2,4}|[A-Z][a-z]+ \d{1,2}, \d{4}|Page \d+.*|\d+)$"
)


def export_url(option: str) -> str:
    return (
        f"{PORTAL}?export=true&filters%5Breport_type%5D=Lobbying+Registrations"
        "&filters%5Bdate_selection%5D=Lobbying+Year"
        f"&filters%5Bregistration_lobbying_year%5D={option}"
    )


def years(page: str) -> dict[int, str]:
    """The portal's lobbying years, by the calendar year each ends in, to the option's value."""
    select = re.search(
        r'<select[^>]*name="filters\[registration_lobbying_year\]"[^>]*>(.*?)</select>', page, re.S
    )
    out = {}
    for value, words in re.findall(
        r'<option value="(\d+)"[^>]*>([^<]*)', select[1] if select else ""
    ):
        found = re.fullmatch(r"\s*Nov (\d{4}) - Oct (\d{4})\s*", words)
        if not found or int(found[2]) != int(found[1]) + 1:
            raise SourceError(f"a lobbying year that cannot be read: {words!r}")
        out[int(found[2])] = value
    if not out:
        raise SourceError("no lobbying years on the portal page")
    return out


@dataclass(frozen=True)
class Table:
    """An employer expenditure table the Commission's page lists, with the dates stated there."""

    url: str
    start: date
    end: date

    @property
    def year(self) -> int:
        """The calendar year its lobbying year ends in."""
        return self.start.year + (self.start.month >= 11)

    @property
    def whole(self) -> bool:
        return (self.start, self.end) == (date(self.year - 1, 11, 1), date(self.year, 10, 31))

    @property
    def dates(self) -> str:
        return f"the table of {self.start} to {self.end}"


def _dates(first: str, final: str) -> tuple[date, date]:
    return datetime.strptime(first, "%B %d, %Y").date(), datetime.strptime(
        final, "%B %d, %Y"
    ).date()


def tables(page: str) -> list[Table]:
    """The employer expenditure tables, each with the dates of the heading it stands under:
    'Summary totals for November 1, 2024 through October 31, 2025'."""
    out: list[Table] = []
    dates: tuple[date, date] | None = None
    # Each link becomes a mark, which stripping the other tags leaves in its place.
    links: list[tuple[str, str]] = []

    def mark(found: re.Match[str]) -> str:
        links.append((found[1], found[2]))
        return f" \x00{len(links) - 1}\x00 "

    text = re.sub(r'<a[^>]*href="([^"]+?\.pdf)"[^>]*>(.*?)</a>', mark, page, flags=re.S | re.I)
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())
    for part in re.finditer(rf"Summary totals for {_DATE} through {_DATE}|\x00(\d+)\x00", text):
        if part[1]:
            dates = _dates(part[1], part[2])
            continue
        href, words = links[int(part[3])]
        label = " ".join(html.unescape(re.sub(r"<[^>]+>", "", words)).split())
        if not re.fullmatch(r"Employer Expenditures( ?\(Revised[^)]*\))?", label):
            continue
        # The page writes some addresses with a backslash and spaces, as a browser accepts.
        href = html.unescape(href).replace("\\", "/")
        url = quote(urljoin(TOTALS, href), safe=":/%?=&$,()'")
        if dates is None:
            raise SourceError(f"{url}: a table under no dates")
        out.append(Table(url, *dates))
    if not out:
        raise SourceError("no employer expenditure table on the totals page")
    return out


def chosen(year: int, listed: Iterable[Table]) -> list[Table]:
    """The tables a lobbying year's totals are read from: the full year's, or its halves."""
    mine = sorted({t for t in listed if t.year == year}, key=lambda t: (t.start, t.end))
    for table in mine:
        if not date(year - 1, 11, 1) <= table.start < table.end <= date(year, 10, 31):
            raise SourceError(f"{year}: {table.dates} is not inside its lobbying year")
    if whole := [t for t in mine if t.whole]:
        mine = whole
    following = date(year - 1, 11, 1)
    for table in mine:
        if table.start < following:
            raise SourceError(f"{year}: two expenditure tables cover the same dates")
        if table.start > following:
            raise SourceError(f"{year}: no expenditure table for the days before {table.dates}")
        following = table.end + timedelta(days=1)
    return mine


def _reader(body: bytes, url: str) -> pypdf.PdfReader:
    if b"%%EOF" not in body[-1024:]:
        raise SourceError(f"{url}: not a whole PDF")
    try:
        return pypdf.PdfReader(io.BytesIO(body))
    except Exception as err:  # noqa: BLE001 - pypdf raises many kinds
        raise SourceError(f"{url}: {err}") from err


def totals(table: Table, body: bytes) -> tuple[list[tuple[str, Decimal]], int]:
    """(employer, total) for each row, and how many lines could not be read."""
    out: list[tuple[str, Decimal]] = []
    unread = 0
    pages = [page.extract_text() for page in _reader(body, table.url).pages]
    found = _RANGE.search(" ".join(pages[0].split())) if pages else None
    if not found or "EMPLOYER EXPENDITURES" not in pages[0]:
        raise SourceError(f"{table.url}: not an employer expenditure table")
    if _dates(found[1], found[2]) != (table.start, table.end):
        raise SourceError(f"{table.url}: its heading says {found[0]}, not {table.dates}")
    for page in pages:
        for line in page.split("\n"):
            line = " ".join(line.split())
            amount = _AMOUNT.match(line)
            if amount and amount[1]:
                out.append((amount[1], Decimal(amount[2].replace(",", ""))))
            elif line and not _HEADINGS.match(line) and not _RANGE.search(line):
                unread += 1
    if not out or unread > UNREAD_MAX:
        raise SourceError(f"{table.url}: {len(out)} rows read and {unread} lines not")
    return out, unread


def rows(body: bytes, year: int) -> tuple[list[dict[str, str]], int]:
    """One lobbying year's registrations by header name, and how many lines could not be read."""
    text = body.decode("utf-8-sig", "replace")
    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        header = next(reader, [])
        if missing := [c for c in COLUMNS if c not in header]:
            raise SourceError(f"{year}: no column {', '.join(missing)}")
        if not text.endswith("\n"):
            raise SourceError(f"{year}: the file is cut")
        out, unread = [], 0
        for cells in reader:
            if len(cells) != len(header):
                unread += 1
                continue
            out.append(dict(zip(header, cells, strict=True)))
    except csv.Error as err:
        raise SourceError(f"{year}: {err}") from err
    if len(out) + unread >= EXPORT_CAP:
        raise SourceError(f"{year}: {len(out)} rows, at the portal's cap, so the list may be cut")
    if unread > UNREAD_MAX:
        raise SourceError(f"{year}: {unread} lines cannot be read")
    return out, unread


def _span(words: str) -> tuple[date, date] | None:
    """'11/01/25-10/31/26'."""
    try:
        first, final = (datetime.strptime(p.strip(), "%m/%d/%y").date() for p in words.split("-"))
    except ValueError:
        return None
    return (first, final) if first <= final else None


def _readable(row: dict[str, str]) -> bool:
    """Whether a registration says who lobbies for whom, and when."""
    named = all(row[c].strip() for c in ("Form ID", "Lobbyist/Registrant", "Employer"))
    return named and _span(row["Registration Period"]) is not None


def _text(value: str) -> str:
    return " ".join(value.split())


def _name(name: str) -> str:
    """An employer's identity in a year: its name without case or repeated spaces."""
    return _text(name).casefold()


def _key(name: str) -> str:
    """A name without case, spacing or punctuation."""
    return re.sub(r"[^a-z0-9]+", "", name.casefold())


# How a total's name finds a registered employer's, the closest first.
_FORMS: tuple[Callable[[str], str], ...] = (_name, lambda n: _name(n).replace(" ", ""), _key)


def joined(
    pairs: list[tuple[str, Decimal]], employers: Iterable[str]
) -> tuple[dict[str, Decimal], int, int]:
    """One table's totals by the registered employer (`_name`) each means, how many mean none, and
    how many may mean more than one. 'A&B Consulting' and 'AB Consulting' are two employers, so a
    form without punctuation joins only where it is one employer's, and never a second total to an
    employer that has one: no table read lists a name twice."""
    names = {_name(e) for e in employers}
    known: list[dict[str, list[str]]] = []
    for form in _FORMS:
        known.append({})
        for name in names:
            known[-1].setdefault(form(name), []).append(name)
    unknown = unclear = 0
    claims: dict[str, list[tuple[int, Decimal]]] = {}
    for name, amount in pairs:
        for rank, form in enumerate(_FORMS):
            if meant := known[rank].get(form(name)):
                if len(meant) == 1:
                    claims.setdefault(meant[0], []).append((rank, amount))
                else:
                    unclear += 1
                break
        else:
            unknown += 1
    out: dict[str, Decimal] = {}
    for employer, found in claims.items():
        closest = min(rank for rank, _ in found)
        best = [amount for rank, amount in found if rank == closest]
        if len(best) == 1:
            out[employer] = best[0]
        unclear += len(found) - (len(best) == 1)
    return out, unknown, unclear


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


@dataclass
class Maryland:
    abbr: str = "md"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:md/government"
    source: str = "md-ethics-lobby"
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    # One run's reading of the two index pages, shared by its years.
    _index: tuple[int, dict[int, str], list[Table]] | None = field(default=None)
    _today: date = field(default_factory=date.today)

    def slices(self, floor: int, today: date) -> list[str]:
        # A lobbying year starts in November and is filed under the next calendar year.
        self._today = today
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _read_index(self, fetch: Fetcher) -> tuple[dict[int, str], list[Table]]:
        if self._index is None or self._index[0] != fetch.run.id:
            offered = years(fetch.get(PORTAL).body.decode("utf-8", "replace"))
            listed = tables(fetch.get(TOTALS).body.decode("utf-8", "replace"))
            self._index = (fetch.run.id, offered, listed)
        return self._index[1], self._index[2]

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        offered, listed = self._read_index(fetch)
        if year not in offered:  # the portal keeps four years: an older one keeps its stored rows
            return None
        mine = chosen(year, listed)
        before = self._comparable(last.get("rows", {}), mine)
        inventory.check_offered(
            slice_id, before, ["registrations", *(t.dates for t in mine)], self.allow_loss
        )
        page = fetch.get(export_url(offered[year]))
        bodies = [(t, fetch.get(t.url)) for t in mine]
        digest = digest_of(VERSION, page.body, *(p for t, b in bodies for p in (t.dates, b.body)))
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        return self._changed(slice_id, digest, page, bodies, before, last.get("rows", {}), fetch)

    @staticmethod
    def _comparable(before: dict[str, int], mine: list[Table]) -> dict[str, int]:
        """Last time's lists. A full year's table takes the place of its halves, and lists at least
        the employers of either."""
        whole = [t for t in mine if t.whole and t.dates not in before]
        halves = [n for what, n in before.items() if what != "registrations"]
        if not whole or not halves:
            return before
        return {"registrations": before.get("registrations", 0), whole[0].dates: max(halves)}

    def _changed(
        self, slice_id: str, digest: str, page: Fetched, bodies: list[tuple[Table, Fetched]],
        before: dict[str, int], stored: dict[str, int], fetch: Fetcher,
    ) -> Slice:  # fmt: skip
        year = int(slice_id)
        found, unread = rows(page.body, year)
        good = [r for r in found if _readable(r)]
        unread += len(found) - len(good)
        read = [(t, *totals(t, got.body), got.raw_id) for t, got in bodies]
        counted = {"registrations": len(good) + unread}
        counted.update({t.dates: len(pairs) + lines for t, pairs, lines, _ in read})
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        lines = sum(n for _, _, n, _ in read)
        fetch.run.counts["lines_unread"] += unread
        fetch.run.counts["total_lines_unread"] += lines
        # A line that cannot be read does not say whose it is. No registration is removed because of
        # one. A total is found through the registrations and may be the sum of two tables, so
        # with a line missing from any of them the stored totals stay as they are.
        had_totals = {k: n for k, n in stored.items() if k != "registrations"}
        held = bool((unread or lines) and any(had_totals.values()))
        if held:
            fetch.run.counts["totals_kept"] += 1
            counted = {"registrations": counted["registrations"], **had_totals}
        marks = ([f"md:{year}:r:"] if unread else []) + ([f"md:{year}:a:"] if held else [])
        return Slice(
            digest,
            inventory.entry(counted, self.period(slice_id)[1], self._today),
            lambda: self._build(year, good, page.raw_id, [] if held else read, fetch),
            inventory.keeping(marks),
        )

    def _build(
        self, year: int, found: list[dict[str, str]], raw_id: int,
        read: list[tuple[Table, list[tuple[str, Decimal]], int, int]], fetch: Fetcher,
    ) -> list[Report]:  # fmt: skip
        first = date(year, 1, 1)
        out: dict[str, Report] = {}
        spelled: dict[str, Counter[str]] = {}
        for row in found:
            who, employer = _text(row["Lobbyist/Registrant"]), _text(row["Employer"])
            span = _span(row["Registration Period"])
            assert span  # `_readable`
            spelled.setdefault(_name(employer), Counter())[employer] += 1
            start = max(span[0], first)
            key = f"md:{year}:r:{_text(row['Form ID'])}"
            out[key] = Report(
                key, f"l-{_id(who)}", who, employer, start, max(span[1], start), PORTAL,
                raw_id=raw_id,
            )  # fmt: skip
        # Every total says through which day the tables read go, so half a year shows as one.
        through = max((t.end for t, *_ in read), default=first)
        for table, pairs, _, table_id in read:
            amounts, unknown, unclear = joined(pairs, spelled)
            fetch.run.counts["totals_unjoined"] += unknown
            fetch.run.counts["totals_unclear"] += unclear
            for name, amount in amounts.items():
                employer = min(spelled[name].items(), key=lambda i: (-i[1], i[0]))[0]
                key = f"md:{year}:a:{_id(name)}"
                rep = out.get(key)
                if rep is None:
                    out[key] = Report(
                        key, f"e-{_id(name)}", employer, employer, first, through, table.url,
                        expenses=amount, raw_id=table_id,
                    )  # fmt: skip
                else:  # the other half
                    rep.expenses = (rep.expenses or Decimal(0)) + amount
        return list(out.values())
