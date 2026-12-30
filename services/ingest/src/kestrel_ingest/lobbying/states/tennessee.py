"""Tennessee Bureau of Ethics and Campaign Finance lobbyist registrations (K-1021, decision 0889).

The lobbyist search answers one year's lobbyists, a line per registration, and each lobbyist has
an archive page with every registration of every year: employer, date, withdrawal and year. A
report row here is one registration. No amount is loaded and no bill is named. Employers' spending
reports give ranges and need two more pages for each employer, so they are not read. Government
lobbyists have their own search and are not read.

There is one slice, all years, and a run reads again only the archive pages that may have moved:
of a lobbyist who is new, whose number of registrations in a year's search changed, or whose turn
it is (each current lobbyist once a quarter). The other lobbyists' stored rows are left as they
are. Past years are searched on a first load and once a quarter. A page is used only if it has, in
every year, the registrations that the year's search counts. A first load that stopped takes the
pages it had already stored.

So a run tells three kinds of page apart: read, failed (asked for and not usable) and skipped. Only
a page that was read notes a missing row or confirms one (decision 0908), whatever the digest of all
pages together says. A lobbyist with a noted row is read again by the next run, and never from a
stored page.

An archive page answers only inside a session, so a run first opens the search page and sends
back the cookies it sets. There is no sign-in.

The pages hold addresses, phones and emails: only names are read."""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlencode

from kestrel_ingest.backfill.rawstore import raw_from_row, record_raw
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.asking import REFUSED
from kestrel_ingest.lobbying.states.base import (
    HELD,
    MISSED,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
    notes_of,
)

HOST = "https://ilobbysearch.app.tn.gov/ilobbysearch"
SEARCH = f"{HOST}/search.htm"
FORM = "application/x-www-form-urlencoded"
VERSION = "tn-2"
ALL = "all"
TURNS = 13  # weeks in which every current lobbyist's page is read again once
KEPT_DAYS = 14  # how long a stopped first load's stored pages are used
AGAIN = "?"  # before a lobbyist's counts: the page could not be used, so read it next run
UNREAD_MAX = 25  # pages that may be unreadable before the run is refused
NO_ROWS = "none"  # the signature of a lobbyist with no registration to store
NONE_FOUND = "<p>No registrations found.</p>"
COLUMNS = ("Employer Selected", "Registration Date", "Withdrawn Date", "Registration Year")
_FOUND = re.compile(r'href="viewLobbyistDashboard\.htm\?lobbyistId=(\d+)"')


def archive_url(lobbyist: str) -> str:
    return f"{HOST}/archive.htm?lobbyistId={lobbyist}"


def search_url(year: int) -> str:
    """How a search is named in raw_objects and the fixtures: the post goes to `SEARCH`."""
    return f"{SEARCH}?lobbyistYear={year}"


def search_body(year: int) -> bytes:
    fields = {"lobbyistFirstName": "", "lobbyistLastName": "", "lobbyistSubjectMatter": "0",
              "lobbyistYear": str(year), "request": "lobbyistSearch"}  # fmt: skip
    return urlencode(fields).encode()


def _words(cell: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", cell)).split())


def _page(body: bytes, title: str, where: str) -> str:
    """A whole page of the application with this title, its comments removed."""
    text = body.decode("iso-8859-1")
    if not text.rstrip().endswith("</html>") or title not in text:
        raise SourceError(f"{where}: not a whole {title} page")
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def found(body: bytes, year: int) -> dict[str, int]:
    """One year's search: lobbyist id to its number of lines."""
    page = _page(body, "Search Results", search_url(year))
    out: dict[str, int] = {}
    for lobbyist in _FOUND.findall(page):
        out[lobbyist] = out.get(lobbyist, 0) + 1
    if not out and "<th>Lobbyist</th>" not in page:
        raise SourceError(f"{search_url(year)}: no list of lobbyists")
    return out


@dataclass(frozen=True)
class Registration:
    registration: str
    employer_id: str
    employer: str
    withdrawn: str  # a date, or ''
    year: int


def archive(body: bytes, where: str) -> tuple[str, list[Registration], int]:
    """(lobbyist's name, registrations, lines not read) of an archive page."""
    page = _page(body, "Archive - Lobbyist", where)
    name = re.search(r"Contact Information</h2>.*?<strong>(.*?)</strong>", page, re.S)
    table = re.search(r"<table[^>]*>(.*?)</table>", page, re.S)
    if name and _words(name[1]) and not table and NONE_FOUND in page:
        return _words(name[1]), [], 0
    if not name or not _words(name[1]) or not table:
        raise SourceError(f"{where}: no lobbyist and table")
    heads = [_words(c) for c in re.findall(r"<th[^>]*>(.*?)</th>", table[1], re.S)]
    if missing := [c for c in COLUMNS if c not in heads]:
        raise SourceError(f"{where}: no column {', '.join(missing)}")
    at = {c: heads.index(c) for c in COLUMNS}
    out, unread = [], 0
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table[1], re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if not cells:
            continue
        if len(cells) != len(heads):
            unread += 1
            continue
        employer = re.search(r"employerId=(\d+)\"", cells[at["Employer Selected"]])
        number = re.search(r"lobbyistRegistrationId=(\d+)\"", cells[at["Registration Date"]])
        year = _words(cells[at["Registration Year"]])
        who = _words(cells[at["Employer Selected"]])
        gone = _words(cells[at["Withdrawn Date"]])
        withdrawn = re.search(r"\d{4}-\d\d-\d\d", gone)
        if not (employer and number and who and year.isdigit()) or (gone and not withdrawn):
            unread += 1
            continue
        out.append(
            Registration(number[1], employer[1], who, withdrawn[0] if withdrawn else "", int(year))
        )
    return _words(name[1]), out, unread


def _counts(sign: str) -> dict[int, int]:
    """Year to number of registrations, of '2025:2,2026:1'."""
    parts = (part.split(":") for part in sign.removeprefix(AGAIN).split(",") if part)
    return {int(year): int(n) for year, n in parts}


def _sign(counts: dict[int, int]) -> str:
    return ",".join(f"{year}:{n}" for year, n in sorted(counts.items()) if n)


def _by_year(rows: list[Registration]) -> dict[int, int]:
    out: dict[int, int] = {}
    for r in rows:
        out[r.year] = out.get(r.year, 0) + 1
    return out


def _quarter(day: date) -> str:
    return f"{day.year}-{(day.month + 2) // 3}"


class PageError(SourceError):
    """One lobbyist's page cannot be used: that lobbyist's stored rows stay, and the run goes on."""


@dataclass
class Tennessee:
    abbr: str = "tn"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:tn/government"
    source: str = "tn-bec-lobby"
    ends_when_refused: bool = True  # see live.py
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _today: date = date(1, 1, 1)
    _cookies: str = ""

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        return [ALL]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(1, 1, 1), date(self._today.year + 1, 12, 31)

    def _keep_raw(self, fetch: Fetcher, url: str, body: bytes, status: int, media: Any) -> int:
        raw = record_raw(
            fetch.conn, fetch.store, fetch.run.id, fetch.source, url, body, status, media
        )
        fetch.conn.commit()
        if status in REFUSED:  # outside every page's own handling: the run ends here
            raise SourceError(f"{url}: HTTP {status}, so nothing more is asked")
        return raw.id

    def _stored_pages(self, fetch: Fetcher, urls: list[str]) -> dict[str, tuple[int, bytes, str]]:
        """The newest stored answer of each address, from the last days."""
        cur = fetch.conn.cursor()
        cur.execute(
            "select distinct on (url) url, id, sha256, object_key from ingest.raw_objects"
            " where url = any(%s) and source = %s and http_status = 200"
            " and fetched_at > now() - make_interval(days => %s)"
            " order by url, fetched_at desc, id desc",
            (urls, self.source, KEPT_DAYS),
        )
        out = {str(u): (int(i), bytes(sha), str(key)) for u, i, sha, key in cur.fetchall()}
        fetch.conn.commit()
        return out

    def _open(self, fetch: Fetcher) -> None:
        """The session's cookies, from the search page."""
        resp = fetch.client.get(SEARCH)
        fetch.run.counts["requests"] += 1
        self._keep_raw(fetch, SEARCH, resp.body, resp.status, resp.media_type)
        if resp.status != 200 or not resp.cookies:
            raise SourceError(f"{SEARCH}: HTTP {resp.status} and no session")
        self._cookies = resp.cookies

    def _archive(self, fetch: Fetcher, url: str) -> tuple[Response, int]:
        for again in (False, True):
            if again or not self._cookies:
                self._open(fetch)
            resp = fetch.client.get(url, headers={"Cookie": self._cookies})  # type: ignore[call-arg]
            fetch.run.counts["requests"] += 1
            raw_id = self._keep_raw(fetch, url, resp.body, resp.status, resp.media_type)
            if resp.status != 400:  # 400: the session is gone, so open another, once
                break
        return resp, raw_id

    def _search(self, fetch: Fetcher, year: int) -> dict[str, int]:
        resp = fetch.client.post(SEARCH, search_body(year), FORM)  # type: ignore[attr-defined]
        fetch.run.counts["requests"] += 1
        self._keep_raw(fetch, search_url(year), resp.body, resp.status, resp.media_type)
        if resp.status != 200:
            raise SourceError(f"{search_url(year)}: HTTP {resp.status}")
        return found(resp.body, year)

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        today = self._today
        # The last run's state per lobbyist: [its lines in each year's search, hash of its rows].
        # It is a cursor "validator", so it is dropped before the first write, and a stopped run
        # reads every page again.
        known: dict[str, list[str]] = last.get("modified", {})
        now = [today.year, today.year + 1]
        past = not known or last.get("checked") != _quarter(today)
        years = [*(range(floor, today.year) if past else []), *now]
        self._cookies = ""
        counts = {year: self._search(fetch, year) for year in years}
        before = {who: _counts(sign) for who, (sign, _) in known.items()}
        if known and not self.allow_loss:
            for year in years:
                had = sum(n.get(year, 0) for n in before.values())
                if had and not counts[year]:
                    raise SourceError(f"{search_url(year)}: no lobbyist; the stored rows stay")
                read = {"registrations": sum(counts[year].values())}
                inventory.check_rows(str(year), {"registrations": had}, read, False)
        noted = {key.split(":")[2] for name in (MISSED, HELD) for key in notes_of(last, name)}
        lobbyists = set(known).union(noted, *counts.values())
        # What each year's search counts, or counted when it was last read.
        listed = {
            who: {
                year: counts[year].get(who, 0) if year in counts else before[who].get(year, 0)
                for year in range(floor, now[-1] + 1)
                if year in counts or who in before
            }
            for who in lobbyists
        }
        current = {who for who in lobbyists if any(listed[who][y] for y in now)}
        turn = today.isocalendar().week % TURNS
        wanted = sorted(
            (
                who
                for who in lobbyists
                if who not in known
                or who in noted
                or known[who][0].startswith(AGAIN)
                or any(before[who].get(year, 0) != n for year, n in listed[who].items())
                or (who in current and int(who) % TURNS == turn)
            ),
            key=int,
        )
        state = {who: list(entry) for who, entry in known.items()}
        # The pages read whose rows are compared with the stored ones: new, changed or noted.
        compared: dict[str, tuple[str, list[Registration], int]] = {}
        failed: set[str] = set()
        short: set[str] = set()  # pages without next year's registrations, which its search lists
        resumable = [] if known else [archive_url(w) for w in wanted if w not in noted]
        stored = self._stored_pages(fetch, resumable) if resumable else {}
        for who in wanted:
            url = archive_url(who)
            try:
                page = self._resumed(fetch, url, stored.get(url), listed[who])
                if page is None:
                    page = self._asked(fetch, url, listed[who])
                name, rows, raw_id = page
                # 'No registrations found' is never a reason to remove stored ones.
                if not rows and known.get(who, ["", ""])[1] not in ("", NO_ROWS):
                    raise PageError(f"{url}: no registrations, and some are stored")
            except PageError as err:
                failed.add(who)
                fetch.run.counts["pages_unread"] += 1
                if len(failed) > UNREAD_MAX:
                    many = f"{len(failed)} pages cannot be read"
                    raise SourceError(f"{many}, the last: {err}") from err
                # Read again next run, against the same counts.
                state[who] = [AGAIN + _sign(listed[who]), known.get(who, ["", ""])[1]]
                continue
            if _by_year(rows).get(now[-1], 0) < listed[who].get(now[-1], 0):
                short.add(who)
            rows = [r for r in rows if floor <= r.year <= now[-1]]
            sign = NO_ROWS
            if rows:
                text = json.dumps([name, [vars(r) for r in rows]]).encode()
                sign = hashlib.sha256(text).hexdigest()[:16]
            if who in noted or known.get(who, ["", ""])[1] != sign:
                compared[who] = (name, rows, raw_id)
            state[who] = [_sign(listed[who]), sign]
        digest = digest_of(VERSION, *(f"{who}:{state[who][1]}" for who in sorted(state)))
        fetch.run.counts["pages_read"] += len(wanted) - len(failed)
        fetch.run.counts["pages_skipped"] += len(lobbyists) - len(wanted)

        def says(key: str) -> bool:
            """Whether this run's pages say if a stored registration is still there."""
            _, year, who, _ = key.split(":")
            return who in compared and not (int(year) == now[-1] and who in short)

        entry = {"modified": state, "checked": _quarter(today)}
        return Slice(
            digest, entry, lambda: self._build(compared), lambda key: not says(key), says
        )  # fmt: skip

    def _whole(
        self, body: bytes, url: str, listed: dict[int, int]
    ) -> tuple[str, list[Registration]]:
        """The lobbyist's name and registrations, if the page has all that the searches count."""
        try:
            name, rows, bad = archive(body, url)
        except SourceError as err:
            raise PageError(str(err)) from err
        if bad:  # which registration a line is of is not known
            raise PageError(f"{url}: {bad} lines cannot be read")
        has = _by_year(rows)
        for year, n in listed.items():
            # Next year's are searched before the archive lists them.
            if year <= self._today.year and has.get(year, 0) < n:
                raise PageError(f"{url}: fewer registrations than the {year} search lists")
        return name, rows

    def _resumed(
        self, fetch: Fetcher, url: str, row: tuple[int, bytes, str] | None, listed: dict[int, int]
    ) -> tuple[str, list[Registration], int] | None:
        """A page that a stopped first load stored, if it is still what the searches count."""
        raw = raw_from_row(fetch.store, url, row)
        if raw is None:
            return None
        try:
            name, rows = self._whole(raw.payload, url, listed)
        except PageError:
            return None
        has = _by_year(rows)
        if any(has.get(y, 0) != n for y, n in listed.items() if y <= self._today.year):
            return None
        fetch.run.counts["pages_resumed"] += 1
        return name, rows, raw.id

    def _asked(
        self, fetch: Fetcher, url: str, listed: dict[int, int]
    ) -> tuple[str, list[Registration], int]:
        got, raw_id = self._archive(fetch, url)
        if got.status != 200:
            raise PageError(f"{url}: HTTP {got.status}")
        return *self._whole(got.body, url, listed), raw_id

    def _build(self, compared: dict[str, tuple[str, list[Registration], int]]) -> list[Report]:
        out: dict[str, Report] = {}
        for who, (name, rows, raw_id) in compared.items():
            for r in rows:
                start, end = date(r.year, 1, 1), date(r.year, 12, 31)
                if r.withdrawn:
                    end = min(end, max(start, date.fromisoformat(r.withdrawn)))
                key = f"tn:{r.year}:{who}:{r.registration}"
                out[key] = Report(
                    key, f"l-{who}", name, r.employer, start, end, archive_url(who),
                    client_state_id=r.employer_id, raw_id=raw_id,
                )  # fmt: skip
        return list(out.values())
