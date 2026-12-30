"""Iowa Legislature lobbyist declarations (K-1006, decision 0903).

A lobbyist declares a position (For, Against, Undecided, Withdrawn) for a client on a bill. The
declarations page lists one General Assembly's declarations newest first, 50 to a page, and a
change of position is a new declaration beside the old one. A report row here is one lobbyist,
client and calendar month: the bills declared that month, each with its latest position. No amount
is stated.

The newest General Assembly is read a little at a time: only the pages down to the newest
declaration already stored, merged into the stored rows. A whole read, which also drops what the
source no longer lists, is made the first time, once a quarter, and once after the General
Assembly ends; after that it is not asked for again. When a whole read lacks stored declarations,
the page's own search by bill must agree that they are gone (`_confirm`), or the read is refused.
A row it lacks is then noted, and goes when another whole read lacks it too (decision 0908). That
read is made once, by the first run 20 hours or more after the note (`_owed`), also when the
General Assembly has ended.

The site now and then answers a list page with a server error and the same page a moment later, so
such a page is asked for again after a pause (`WAITS`), a limited number of times in a run.

The General Assemblies and their dates are the ones the page lists, so none is written here. A
study bill (HSB, SSB) is kept as written and links to nothing: the bill it became has another
number."""

from __future__ import annotations

import hashlib
import html
import re
import time
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.asking import Asking
from kestrel_ingest.lobbying.states.base import (
    HELD,
    MISSED,
    Fetched,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
    is_due,
)

HOST = "https://www.legis.iowa.gov"
PAGE = f"{HOST}/lobbyist/reports/declarations"
VERSION = "ia-1"
PAGE_ROWS = 50
ZONE = ZoneInfo("America/Chicago")
OVERLAP = timedelta(days=2)  # read this far past the newest declaration stored
UNREAD_MAX = 25  # rows that may be unreadable before a read is refused
MAX_PAGES = 6000
SERVER_ERRORS = (500, 502, 503, 504)
WAITS = (10.0, 60.0, 300.0)  # seconds before a failed page is asked for again
AGAIN_MAX = 40  # and the times a run asks again: past that the site is down, not slow
SEARCH_BILLS = 10  # the bills one search by bill takes
SEARCHES = 20  # and the searches a run may make before it believes a removal
HEADINGS = ("Bill", "LSB Number", "Lobbyist", "Declaration", "Client", "Date", "Comments")
NONE_LISTED = b"No declarations in the system"
POSITIONS = {
    "For": "support",
    "Against": "oppose",
    "Undecided": "undecided",
    "Withdrawn": "withdrawn",
}
KINDS = ("HF", "SF", "HJR", "SJR", "HCR", "SCR", "HR", "SR")  # bills; HSB and SSB are drafts

_ROW = re.compile(rb'<tr class="decRow">(.*?)</tr>', re.S)
_CELL = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S)
_BILL = re.compile(r"^([A-Z]+) ?0*(\d+)$")
_WHEN = re.compile(rb'<td class="effDate">\s*([^<]*?)\s*</td>')
_LAST_ROW = re.compile(rb"</tr>\s*$")


@dataclass(frozen=True)
class Assembly:
    number: int
    start: date
    end: date

    @property
    def session(self) -> str:
        """core.sessions' identifier: '2025-2026'."""
        return f"{self.start.year}-{self.start.year + 1}"


def assemblies(page: str) -> list[Assembly]:
    """The General Assemblies the declarations page offers, after its columns are checked."""
    heads = tuple(
        " ".join(re.sub(r"<[^>]+>", " ", h).split())
        for h in re.findall(r"<th\b[^>]*>(.*?)</th>", page, re.S)
    )
    if heads != HEADINGS:
        raise SourceError(f"the declarations table has columns {heads}")
    found = {
        int(n): Assembly(int(n), _day(a), _day(b))
        for n, a, b in re.findall(
            r"General Assembly: (\d+)(?:&nbsp;|\s)*<span[^>]*>\((\d\d/\d\d/\d{4}) - "
            r"(\d\d/\d\d/\d{4})\)",
            page,
        )
    }
    if not found:
        raise SourceError("no General Assembly on the declarations page")
    return sorted(found.values(), key=lambda a: a.number)


def _day(words: str) -> date:
    return datetime.strptime(words, "%m/%d/%Y").date()


def _when(words: str) -> datetime:
    return datetime.strptime(words, "%m/%d/%Y %I:%M %p")


def page_url(ga: int, index: int, as_of: str) -> str:
    query = {"action": "search", "ga": ga, "index": index, "loadAll": "false", "date": as_of}
    return f"{PAGE}?{urlencode(query)}"


@dataclass(frozen=True)
class Page:
    rows: int
    newest: datetime | None
    oldest: datetime | None


def bills_url(ga: int, bills: list[tuple[str, int]], as_of: str) -> str:
    """The page's search by bill: every declaration on up to ten bills, in one answer."""
    named = ",".join(f"{kind}{number}" for kind, number in bills)
    query = {"action": "search", "ga": ga, "index": 1, "loadAll": "true", "date": as_of}
    return f"{PAGE}?{urlencode(query)}&ba={named}"


def look(body: bytes, ga: int, most: int = PAGE_ROWS) -> Page:
    """What a page holds, without reading its rows: a whole answer, of the right General
    Assembly, in order."""
    rows = body.count(b'<tr class="decRow">')
    if not rows:
        if NONE_LISTED not in body:
            raise SourceError("neither declarations nor the empty list")
        return Page(0, None, None)
    if not _LAST_ROW.search(body) or len(_ROW.findall(body)) != rows or rows > most:
        raise SourceError("a declarations page that is cut or of another shape")
    if any(found != str(ga).encode() for found in re.findall(rb"[?&]ga=(\d+)", body)):
        raise SourceError(f"declarations of another General Assembly than {ga}")
    try:
        whens = [_when(w.decode()) for w in _WHEN.findall(body)]
    except ValueError as err:
        raise SourceError(f"a declaration date that cannot be read: {err}") from err
    if len(whens) != rows:
        raise SourceError("the date column is not where it was")
    if whens != sorted(whens, reverse=True):
        raise SourceError("the declarations are not newest first")
    return Page(rows, whens[0], whens[-1])


@dataclass(frozen=True)
class Declaration:
    when: datetime
    kind: str
    number: int
    person: str
    lobbyist: str
    position: str  # as the source states it
    client: str


def _text(cell: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", cell)).split())


@dataclass(frozen=True)
class Unread:
    """What can still be told of a row that cannot be read; None is unknown."""

    when: datetime
    bill: tuple[str, int] | None
    person: str | None
    client: str | None

    def may_follow(self, item: Declaration) -> bool:
        """Whether it may be a later word in the same row: lobbyist, client, month and bill."""
        return (
            self.when >= item.when
            and (self.when.year, self.when.month) == (item.when.year, item.when.month)
            and self.bill in (None, (item.kind, item.number))
            and self.person in (None, item.person)
            and self.client in (None, _id(item.client))
        )


def declarations(body: bytes) -> tuple[list[Declaration], list[Unread]]:
    """A page's declarations, and its rows that could not be read."""
    out, unread = [], []
    for row in _ROW.findall(body):
        cells = _CELL.findall(row.decode("utf-8", "replace"))
        whole = len(cells) == len(HEADINGS)
        person = re.search(r"personID=(\d+)", cells[2]) if whole else None
        bill = _BILL.match(_text(cells[0])) if whole else None
        if not (person and bill and all(_text(cells[i]) for i in (2, 3, 4))):
            when = _WHEN.search(row)
            assert when  # `look` has read every row's
            client = _text(cells[4]) if whole else ""
            unread.append(
                Unread(
                    _when(when[1].decode()),
                    (bill[1], int(bill[2])) if bill else None,
                    person[1] if person else None,
                    _id(client) if client else None,
                )
            )
            continue
        out.append(
            Declaration(
                _when(_text(cells[5])),
                bill[1],
                int(bill[2]),
                person[1],
                _text(cells[2]),
                _text(cells[3]),
                _text(cells[4]),
            )  # fmt: skip
        )
    return out, unread


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


@dataclass
class _Row:
    report: Report
    bills: dict[tuple[str, int], list[Declaration]] = field(default_factory=dict)  # the latest


def _key(ga: Assembly, item: Declaration) -> str:
    day = item.when
    return f"ia:{ga.number}:{day.year}:{day.month:02d}:{item.person}:{_id(item.client)}"


def build(found: list[Declaration], ga: Assembly, raw_id: int, floor: int) -> list[Report]:
    """One row per lobbyist, client and month, each bill at its latest position of the month.
    Declarations of one minute that differ are all kept, as the source states no order."""
    out: dict[str, _Row] = {}
    for item in found:  # newest first
        day = item.when.date()
        if day.year < floor:
            continue
        key = _key(ga, item)
        row = out.get(key)
        if row is None:
            url = f"{PAGE}?personID={item.person}&ga={ga.number}"
            report = Report(
                key, item.person, item.lobbyist, item.client, day.replace(day=1), day, url,
                raw_id=raw_id,
            )  # fmt: skip
            row = out[key] = _Row(report)
        row.report.bills.add(f"{item.kind} {item.number}")
        latest = row.bills.setdefault((item.kind, item.number), [item])
        if item.when == latest[0].when and item not in latest:
            latest.append(item)
    for row in out.values():
        stated = {
            (kind, number, one.position)
            for (kind, number), latest in row.bills.items()
            for one in latest
            if kind in KINDS
        }
        row.report.positions = [
            {"session": ga.session, "type": kind, "number": number,
             "position": POSITIONS.get(word, "other"), "as_written": word}
            for kind, number, word in sorted(stated)
        ]  # fmt: skip
    return [row.report for row in out.values()]


def merged(
    cur: Any, reports: list[Report], unsure: Collection[tuple[str, str, int]] = ()
) -> list[Report]:
    """`reports`, not the whole list or not all of it readable, laid over their stored rows: a bill
    read now takes its position from now, every other one stays. `unsure` names the bills whose
    latest declaration may be one that cannot be read. They keep their stored position, and have
    none where none is stored. A removed row is not a stored one: its bills do not come back."""
    cur.execute(
        "select source_key, positions, bills_as_written, period_end from core.lobby_reports"
        " where source_key = any(%s) and removed_at is null",
        ([r.source_key for r in reports],),
    )
    stored = {str(r[0]): r[1:] for r in cur.fetchall()}
    for rep in reports:
        rep.unsure = {f"{kind} {number}" for key, kind, number in unsure if key == rep.source_key}
        rep.positions = [
            p for p in rep.positions if (rep.source_key, p["type"], p["number"]) not in unsure
        ]
        if rep.source_key not in stored:
            continue
        positions, bills, end = stored[rep.source_key]
        read = {(p["type"], p["number"]) for p in rep.positions}
        rep.positions = rep.positions + [
            p for p in positions if (p["type"], p["number"]) not in read
        ]
        rep.bills |= set(bills)
        rep.period_end = max(rep.period_end, end)
    return reports


def _quarter(day: date) -> str:
    return f"{day.year}-{(day.month + 2) // 3}"


@dataclass
class Iowa:
    abbr: str = "ia"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:ia/government"
    source: str = "ia-legis-lobby"
    entry_filings = True  # each declaration on a bill is a filing (decision 0956)
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _asking: Asking = field(default_factory=Asking)
    _today: date = field(default_factory=date.today)
    _clock: Callable[[], datetime] = lambda: datetime.now(ZONE)
    _sleep: Callable[[float], None] = time.sleep
    _again: int = 0  # pages asked for again in this run
    _now: datetime = field(init=False)  # when the run began: a load waits for its turn

    def slices(self, floor: int, today: date) -> list[str]:
        """The first year of each General Assembly from the floor year on."""
        self._today = today
        self._again = 0
        self._now = self._clock()
        return [str(y) for y in range(floor, today.year + 1, 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        # Declarations are made before a General Assembly convenes and after it adjourns. Another
        # one's rows in these years are told apart by their keys (`keep`).
        return date(int(slice_id) - 1, 1, 1), date(int(slice_id) + 2, 12, 31)

    def _held(self, session: str, fetch: Fetcher) -> bool:
        cur = fetch.conn.cursor()
        cur.execute(
            "select exists (select 1 from core.bills b join core.sessions s on s.id = b.session_id"
            " where s.jurisdiction_id = %s and s.identifier = %s)",
            (self.jurisdiction, session),
        )
        found = bool(cur.fetchone()[0])
        fetch.conn.commit()
        return found

    def _as_of(self) -> str:
        """One moment for a whole run, so a page and a search by bill are of the same list."""
        return self._now.astimezone(ZONE).strftime("%m/%d/%Y %H:%M:%S")

    def _owed(self, last: dict[str, Any]) -> str | None:
        """The time of the newest note that calls for another whole read, or None. Each note calls
        for one: where that read holds the row back (a line of it cannot be read), the next
        quarter's decides, or the list would be read whole every day."""
        asked = last.get("asked")
        notes = [
            first
            for first in {**last.get(MISSED, {}), **last.get(HELD, {})}
            if self.allow_loss
            or is_due(first, self._now)
            and (asked is None or datetime.fromisoformat(first) > datetime.fromisoformat(asked))
        ]
        return max(notes, key=datetime.fromisoformat, default=None)

    def _gone(
        self, fetch: Fetcher, slice_id: str, floor: int, ga: Assembly, found: list[Declaration]
    ) -> set[tuple[str, int]]:
        """The bills with a stored declaration that the list no longer holds."""
        listed: dict[tuple[str, str], set[str]] = {}
        for item in found:
            listed.setdefault((_key(ga, item), f"{item.kind} {item.number}"), set()).add(
                item.position
            )
        start, end = self.period(slice_id)
        cur = fetch.conn.cursor()
        cur.execute(
            "select source_key, bills_as_written, positions from core.lobby_reports"
            " where jurisdiction_id = %s and filer_key is not null and removed_at is null"
            " and period_start between %s and %s",
            (self.jurisdiction, max(start, date(floor, 1, 1)), end),
        )
        gone = set()
        for key, bills, positions in cur.fetchall():
            if not key.startswith(f"ia:{ga.number}:"):
                continue
            gone |= {bill for bill in bills if (key, bill) not in listed}
            for p in positions:
                bill = f"{p['type']} {p['number']}"
                if p["as_written"] not in listed.get((key, bill), ()):
                    gone.add(bill)
        fetch.conn.commit()
        return {(kind, int(number)) for kind, number in (bill.split() for bill in gone)}

    def _confirm(
        self, fetch: Fetcher, slice_id: str, floor: int, ga: Assembly, found: list[Declaration]
    ) -> None:
        """Refuse a whole read that lost stored declarations, unless the search by bill gives the
        same declarations for those bills. A list that ended early agrees with nothing else, and a
        source that answers nothing at all is caught by one more bill, which must still be there."""
        gone = sorted(self._gone(fetch, slice_id, floor, ga, found))
        if not gone or self.allow_loss:
            return
        share = SEARCH_BILLS - 1
        if len(gone) > share * SEARCHES:
            raise SourceError(
                f"{slice_id}: declarations on {len(gone)} bills are gone, too many to check one by"
                " one; the stored rows stay (--allow-loss applies it)"
            )
        by_bill: dict[tuple[str, int], set[Declaration]] = {}
        for item in found:
            by_bill.setdefault((item.kind, item.number), set()).add(item)
        for at in range(0, len(gone), share):
            asked = gone[at : at + share]
            still = next((b for b in by_bill if b not in asked), None)
            if still is None:
                raise SourceError(f"{slice_id}: no listed bill to check a removal against")
            asked = [*asked, still]
            body = self._asking.get(fetch, bills_url(ga.number, asked, self._as_of())).body
            look(body, ga.number, most=PAGE_ROWS * MAX_PAGES)
            held, unread = declarations(body)
            fetch.run.counts["removals_checked"] += len(asked) - 1
            if unread or set(held) != set().union(*(by_bill.get(b, set()) for b in asked)):
                raise SourceError(
                    f"{slice_id}: the list and the search by bill disagree on"
                    f" {asked[0][0]} {asked[0][1]} or a bill after it, so the list may be cut; the"
                    " stored rows stay"
                )

    def _page(self, fetch: Fetcher, url: str) -> Fetched:
        """A page of the list, asked for again while the server fails. A refusal (401, 403, 429)
        still ends the run at once."""
        for wait in WAITS:
            got = self._asking.get(fetch, url, ok=(200, *SERVER_ERRORS))
            if got.status == 200:
                return got
            if self._again >= AGAIN_MAX:
                raise SourceError(f"{url}: HTTP {got.status}, after {AGAIN_MAX} pages asked again")
            self._again += 1
            fetch.run.counts["pages_asked_again"] += 1
            self._sleep(wait)
        return self._asking.get(fetch, url)

    def _pages(
        self, ga: Assembly, fetch: Fetcher, since: datetime | None
    ) -> Iterator[tuple[bytes, Page, int]]:
        """The General Assembly's pages as of now, newest first: all of them, or down to the first
        that reaches past `since`."""
        short, last = False, datetime.max
        for index in range(1, MAX_PAGES + 1):
            got = self._page(fetch, page_url(ga.number, index, self._as_of()))
            page = look(got.body, ga.number)
            if page.rows == 0:
                return
            assert page.newest and page.oldest
            if short or page.newest > last:
                raise SourceError(f"page {index} does not continue the list")
            short, last = page.rows < PAGE_ROWS, page.oldest
            yield got.body, page, got.raw_id
            if since is not None and page.oldest < since:
                return
        raise SourceError(f"more than {MAX_PAGES} pages")

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        owed = self._owed(last)
        if last.get("closed") and "digest" in last and not owed:
            return None
        listed = self._asking.shared(fetch, PAGE, assemblies)
        ga = next((a for a in listed if a.start.year == int(slice_id)), None)
        if ga is None:
            return None
        # Only one never loaded waits for its bills.
        if not last and not self._held(ga.session, fetch):
            fetch.run.counts["years_without_bills"] += 1
            return None
        closed = ga.end < self._today
        quarter = _quarter(self._today)
        # No digest: never read whole, or a run stopped while it was writing.
        whole = "digest" not in last or closed or last.get("full") != quarter or owed is not None
        since = None if whole else datetime.fromisoformat(last["seen"]) - OVERLAP
        pages: list[bytes] = []
        raw_id, first, newest, rows = 0, "", None, 0
        for body, page, raw in self._pages(ga, fetch, since):
            if not pages:
                raw_id, first, newest = raw, digest_of(VERSION, body), page.newest
                if not whole and first == last.get("first"):
                    return None
            pages.append(body)
            rows += page.rows
        if not pages or newest is None:
            if "digest" in last:
                raise SourceError(f"General Assembly {ga.number}: no declarations listed now")
            return None
        before: dict[str, int] = last.get("rows", {})
        counted = before
        if whole:
            counted = {"declarations": rows}
            inventory.check_rows(slice_id, before, counted, self.allow_loss)
        asked = owed or last.get("asked")
        state = {
            "seen": newest.isoformat(),
            "first": first,
            "full": quarter if whole else last["full"],
            "rows": counted,
            **({"closed": True} if closed else {}),
            **({"asked": asked} if asked else {}),  # the newest note a whole read was made for
        }
        unread_keep: list[bool] = []

        def made() -> list[Report]:
            found: list[Declaration] = []
            unread: list[Unread] = []
            for body in pages:
                some, missed = declarations(body)
                found += some
                unread += missed
            fetch.run.counts["lines_unread"] += len(unread)
            if len(unread) > UNREAD_MAX:
                raise SourceError(
                    f"General Assembly {ga.number}: {len(unread)} rows cannot be read"
                )
            reports = build(found, ga, raw_id, floor)
            # A part of the list, or one with rows that cannot be read, only adds to the stored.
            if not whole or unread:
                unread_keep.append(True)
                latest: dict[tuple[str, str, int], Declaration] = {}
                for item in found:  # newest first
                    latest.setdefault((_key(ga, item), item.kind, item.number), item)
                unsure = {
                    bill for bill, item in latest.items() if any(u.may_follow(item) for u in unread)
                }
                fetch.run.counts["positions_unsure"] += len(unsure)
                reports = merged(fetch.conn.cursor(), reports, unsure)
                fetch.conn.commit()
            else:
                self._confirm(fetch, slice_id, floor, ga, found)
            return reports

        mine = f"ia:{ga.number}:"
        return Slice(
            # A part of the list never stands for the whole, though its bytes may be the same.
            digest_of(VERSION, "whole" if whole else "newest", *pages),
            state,
            made,
            # Asked after `made`: whether a stored row that was not built stays.
            lambda key: bool(unread_keep) or not key.startswith(mine),
        )
