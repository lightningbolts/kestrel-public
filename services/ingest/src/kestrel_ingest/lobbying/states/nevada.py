"""Nevada Legislative Counsel Bureau lobbyist registrations and expenditures (K-1005,
decision 0887).

The report page lists each session's lists; each list is a page with its rows as JSON inside.

- Who lobbies for whom: a row here is one lobbyist, client and calendar year.
- What a lobbyist reports spending, item by item and by month, is one row for the lobbyist and
  session. It is by lobbyist, never by client, so it is the lobbyist's own funds (`own_funds`),
  counted for the state and the lobbyist and for no organization. "No Expenditures Reported" is a
  stated 0; "Report Not Submitted" is no report, and a session with none submitted has no row.

A lobbyist's id is the source's within one session and no more: it changes with every session. So a
lobbyist is one filer across sessions by name, which no regular or special session has twice, and
where two ids of a session share a name each is a filer of its own (decision 0887).

A session's year is the one in its name; an interim's is the year after. The sessions come from the
page, so none is written here. Addresses, phones and emails in the pages are never read into a row,
and no bill is named."""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.base import (
    Fetched,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

HOST = "https://www.leg.state.nv.us"
INDEX = f"{HOST}/Lobbyist/Report"
VERSION = "nv-2"
MARK = "ejs.data.DataUtil.parse.isJson("
REGISTERED, SPENT = "LobbyistAndClients", "LobbyistExpenditures"
UNREAD_MAX = 25
MONTHS = {m: n for n, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1
)}  # fmt: skip
CEASED = "Ceased Lobbying on"  # said in place of the clients of one who stopped
COLUMNS = {REGISTERED: "Employers", SPENT: "Expenditures"}
NOTHING, NOT_FILED = "No Expenditures Reported", "Report Not Submitted"


def year_of(session: str) -> int | None:
    """'83rd2025' and '36th2025Special' are 2025; 'Interim2025' follows the 2025 session: 2026."""
    found = re.fullmatch(r"\d+(?:st|nd|rd|th)(\d{4})(?:Special)?", session)
    if found:
        return int(found[1])
    interim = re.fullmatch(r"Interim(\d{4})", session)
    return int(interim[1]) + 1 if interim else None


def is_of(row_session: Any, session: str) -> bool:
    """Whether a row's own session is the list's. An interim's rows name the regular session it
    follows: those of 'Interim2025' say '83rd2025'."""
    interim = re.fullmatch(r"Interim(\d{4})", session)
    if interim:
        return bool(re.fullmatch(rf"\d+(?:st|nd|rd|th){interim[1]}", str(row_session)))
    return bool(row_session == session)


def lists(page: str) -> dict[str, list[str]]:
    """Session name to the lists the report page offers for it."""
    out: dict[str, list[str]] = {}
    for kind, session in re.findall(r'href="/Lobbyist/Report/(\w+)/(\w+)"', page):
        if kind in (REGISTERED, SPENT) and kind not in out.setdefault(session, []):
            out[session].append(kind)
    out = {s: kinds for s, kinds in out.items() if kinds}
    if not out:
        raise SourceError("no session lists on the report page")
    return out


def list_url(kind: str, session: str) -> str:
    return f"{INDEX}/{kind}/{session}"


def grid(page: str, url: str, columns: tuple[str, ...]) -> list[dict[str, Any]]:
    """The rows inside a list's page. A login or error page has none and is refused."""
    at = page.find(MARK)
    if at < 0:
        raise SourceError(f"{url}: no list in the page")
    try:
        found, _ = json.JSONDecoder().raw_decode(page, at + len(MARK))
    except ValueError as err:
        raise SourceError(f"{url}: the list is cut: {err}") from err
    if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
        raise SourceError(f"{url}: not a list of rows")
    for row in found:
        if missing := [c for c in columns if c not in row]:
            raise SourceError(f"{url}: no column {', '.join(missing)}")
    return found


def _text(value: Any) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).split())


def clients(cell: str) -> list[str]:
    """The names, in bold, among the cell's addresses."""
    return [n for n in (_text(b) for b in re.findall(r"<b>(.*?)</b>", cell, re.S)) if n]


def spent(cell: str) -> tuple[dict[int, Decimal], int]:
    """Month to total from a lobbyist's cell (0 for a report of nothing, no entry for one not
    submitted), and how many of its lines could not be read."""
    out: dict[int, Decimal] = {}
    unread = 0
    for line in cell.split("<div class='row'>")[1:]:
        cells = [_text(c) for c in re.findall(r"<div class='col-sm-[^']*'>(.*?)</div>", line, re.S)]
        month = MONTHS.get(cells[0][:3]) if cells else None
        if month and cells[1:] == [NOT_FILED]:
            continue
        amount = Decimal(0) if month and cells[1:] == [NOTHING] else None
        if month and len(cells) == 3:
            try:
                amount = Decimal(cells[2].replace("$", "").replace(",", ""))
            except InvalidOperation:
                pass
        if month and amount is not None and amount.is_finite():
            out[month] = out.get(month, Decimal(0)) + amount
        else:
            unread += 1
    if cell and "<div class='row'>" not in cell:
        unread += 1
    return out, unread


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


@dataclass
class _List:
    session: str
    kind: str
    rows: list[dict[str, Any]]
    raw_id: int


def _shared_names(read: list[_List]) -> set[tuple[str, str]]:
    """(session, name) of the names that two ids of one session have."""
    ids: dict[tuple[str, str], set[str]] = {}
    for x in read:
        for row in x.rows:
            name = _text(row["FullNameLastFirst"]).casefold()
            ids.setdefault((x.session, name), set()).add(str(row["LobbyistId"]))
    return {who for who, found in ids.items() if len(found) > 1}


@dataclass
class Nevada:
    abbr: str = "nv"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:nv/government"
    source: str = "nv-lcb-lobby"
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _offered: tuple[int, dict[str, list[str]]] | None = field(default=None)
    _today: date = field(default_factory=date.today)

    def filing(self, source_key: str) -> str:
        """One lobbyist's registrations for the year, without the client. What a lobbyist spent in a
        session is one row, and a filing of its own."""
        registered = source_key.split(":")[2] == "r"
        return source_key.rpartition(":")[0] if registered else source_key

    def slices(self, floor: int, today: date) -> list[str]:
        # The next session's registrations open before it starts.
        self._today = today
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _sessions(self, fetch: Fetcher) -> dict[str, list[str]]:
        if self._offered is None or self._offered[0] != fetch.run.id:
            offered = lists(fetch.get(INDEX).body.decode("utf-8", "replace"))
            fetch.run.counts["sessions_unknown"] += sum(1 for s in offered if year_of(s) is None)
            self._offered = (fetch.run.id, offered)
        return self._offered[1]

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        mine = sorted((s, k) for s, k in self._sessions(fetch).items() if year_of(s) == year)
        if not mine:
            return None
        before: dict[str, int] = last.get("rows", {})
        wanted = [(kind, session) for session, kinds in mine for kind in sorted(kinds)]
        inventory.check_offered(slice_id, before, map(":".join, wanted), self.allow_loss)
        pages = [(kind, session, fetch.get(list_url(kind, session))) for kind, session in wanted]
        digest = digest_of(VERSION, *(p for k, s, got in pages for p in (k, s, got.body)))
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        return self._changed(slice_id, digest, pages, before, fetch)

    def _changed(
        self, slice_id: str, digest: str, pages: list[tuple[str, str, Fetched]],
        before: dict[str, int], fetch: Fetcher,
    ) -> Slice:  # fmt: skip
        read = []
        for kind, session, got in pages:
            url = list_url(kind, session)
            columns = ("LobbyistId", "FullNameLastFirst", "SessionString", COLUMNS[kind])
            found = grid(got.body.decode("utf-8", "replace"), url, columns)
            if other := {str(r["SessionString"]) for r in found} - {
                str(r["SessionString"]) for r in found if is_of(r["SessionString"], session)
            }:
                raise SourceError(f"{url}: rows of {', '.join(sorted(other))}, not {session}")
            read.append(_List(session, kind, found, got.raw_id))
        counted = {f"{x.kind}:{x.session}": len(x.rows) for x in read}
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        year, shared = int(slice_id), _shared_names(read)
        marks, lines = self._unread(year, read, shared)
        if lines > UNREAD_MAX:
            raise SourceError(f"{year}: {lines} lines cannot be read")
        fetch.run.counts["lines_unread"] += lines
        return Slice(
            digest,
            inventory.entry(counted, self.period(slice_id)[1], self._today),
            lambda: self._build(year, read, shared, fetch),
            inventory.keeping(marks),
        )

    @staticmethod
    def _who(x: _List, row: dict[str, Any], shared: set[tuple[str, str]]) -> str:
        """The filer: the lobbyist's name, or the session's id where two lobbyists share it."""
        name = _text(row["FullNameLastFirst"])
        if (x.session, name.casefold()) in shared:
            return f"{x.session}-{row['LobbyistId']}"
        return _id(name)

    def _unread(
        self, year: int, read: list[_List], shared: set[tuple[str, str]]
    ) -> tuple[set[str], int]:
        """The starts of the stored rows a line that cannot be read may be about, which stay, and
        how many such lines there are."""
        marks, lines = set(), 0
        for x in read:
            part = f"nv:{year}:r:" if x.kind == REGISTERED else f"nv:{year}:x:{x.session}:"
            for row in x.rows:
                if not _text(row["FullNameLastFirst"]) or not row["LobbyistId"]:
                    unread, start = 1, part
                elif x.kind == REGISTERED:
                    cell = row[COLUMNS[REGISTERED]] or ""
                    unread = int(bool(_text(cell)) and not clients(cell) and CEASED not in cell)
                    start = f"{part}{self._who(x, row, shared)}:"
                else:
                    unread = spent(row[COLUMNS[SPENT]] or "")[1]
                    start = f"{part}{self._who(x, row, shared)}"
                if unread:
                    marks.add(start)
                    lines += unread
        return marks, lines

    def _build(
        self, year: int, read: list[_List], shared: set[tuple[str, str]], fetch: Fetcher
    ) -> list[Report]:
        out: dict[str, Report] = {}
        for x in read:
            url = list_url(x.kind, x.session)
            for row in x.rows:
                name = _text(row["FullNameLastFirst"])
                if not name or not row["LobbyistId"]:
                    continue
                who = self._who(x, row, shared)
                if x.kind == REGISTERED:
                    named = clients(row[COLUMNS[REGISTERED]] or "")
                    fetch.run.counts["lobbyists_without_clients"] += not named
                    for client in named:
                        key = f"nv:{year}:r:{who}:{_id(client)}"
                        out.setdefault(
                            key,
                            Report(
                                key, who, name, client, date(year, 1, 1), date(year, 12, 31), url,
                                raw_id=x.raw_id,
                            ),
                        )  # fmt: skip
                    continue
                months, unread = spent(row[COLUMNS[SPENT]] or "")
                if unread or not months:  # a line not read would make a lower total
                    continue
                first, last = min(months), max(months)
                start = date(year, first, 1)
                end = date.fromordinal(date(year + last // 12, last % 12 + 1, 1).toordinal() - 1)
                key = f"nv:{year}:x:{x.session}:{who}"
                if key in out:  # one id twice in a list: which of them counts is not known
                    raise SourceError(f"{url}: {row['LobbyistId']} is listed twice")
                out[key] = Report(
                    key, who, name, name, start, end, url,
                    expenses=sum(months.values(), Decimal(0)), own_funds=True, raw_id=x.raw_id,
                )  # fmt: skip
        return list(out.values())
