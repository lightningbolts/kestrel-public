"""Oregon Government Ethics Commission lobbyist registrations and expenditures (K-1022, decision
0890).

The public records search answers as JSON. Five lists make a year:

- Registrations, by two-year period: a row here is one lobbyist, client and calendar year in which
  the registration stood. It carries no amount.
- Clients' expenditures and their filed reports: a row is one client's report for one quarter, with
  what the client spent on lobbying (its lobbyists' pay included) in `expenses`. The expenditure
  list says $0.00 for a report not filed, so the filed list decides: no report, no row.
- Lobbyists' expenditures and their filed reports: one row for the year, the lobbyist's own funds
  (`own_funds`), counted for the state and the lobbyist and for no client. The list's quarters are
  headed "Net" but hold all that was spent; only the year's total is without what a client paid
  back, which the client reports too. So the year's total is read and the quarters never are. A
  total below zero (more paid back than spent) is no spending and has no row.

The server cannot answer more than about 2 MB of JSON at once, so a list is read in pages. Each page
states the list's length, and the expenditure lists their sums, which must agree with the rows.

The list is ordered by last name only, and rows of one name come in another order from one request
to the next, so nothing here depends on the order: a row can be on two pages and another on none.

An amount that cannot be read, or that no filed report stands behind, leaves the stored row as it
is. A refusal (401, 403, or a 429 the shared client gave up on) ends the run's requests.

The years and periods offered are read from the search page, so none is written here. The lists hold
no address, phone or email. No bill is named."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.base import (
    Fetched,
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

SEARCH = "https://apps.oregon.gov/OGEC/EFS/Records"
VERSION = "or-1"
ZONE = ZoneInfo("America/Los_Angeles")
PAGE = 2000  # rows asked for at once: 2,500 registrations are 1.2 MB
PAGES_MAX = 20
TRIES = 3  # to read a list of several pages that holds still
UNREAD_MAX = 25
STANDING = {"Active", "Expired"}  # Expired: its two years are over
ENDED = "Terminated"
NEVER = {"Unconfirmed", "Cancelled", "Declined", "Pending"}  # the client never confirmed it
FILED = {"Filed", "Amended"}
QUARTERS = (1, 2, 3, 4)
REFUSED = (401, 403, 429)
REGISTERED, SPENT, FILERS = "Registrations", "Expenditures", "Filers"
LOBBYIST, CLIENT = "Lobbyist", "LobbyistClient"
SORT = {LOBBYIST: "LastName", CLIENT: "BusinessName"}  # the page's own order; one is required
COLUMNS = {
    (REGISTERED, LOBBYIST): (
        "FilerID", "LastName", "FirstName", "BusinessName", "RegistrationStatus",
        "RegistrationDate", "RegistrationPeriod", "DateTerminated",
    ),
    (SPENT, CLIENT): ("FilerID", "Year", "BusinessName", *(f"Q{q}Exp" for q in QUARTERS)),
    (SPENT, LOBBYIST): ("FilerID", "Year", "LastName", "FirstName", "TotalExpenditures"),
    (FILERS, CLIENT): ("FilerID", "Year", *(f"Q{q}Filed" for q in QUARTERS)),
    (FILERS, LOBBYIST): ("FilerID", "Year", *(f"Q{q}Filed" for q in QUARTERS)),
}  # fmt: skip
LISTS = ((SPENT, CLIENT), (FILERS, CLIENT), (SPENT, LOBBYIST), (FILERS, LOBBYIST))
_MS = re.compile(r"/Date\((-?\d+)\)/")


def list_url(result: str, filer: str, period: str, year: int | str, page: int) -> str:
    asked = {
        "ResultType": result, "FilerType": filer, "RegistrationPeriod": period,
        "FromYear": str(year), "Quarter": "0", "FirstName": "", "LastName": "", "BusinessName": "",
    }  # fmt: skip
    query = {
        "current": page, "rowCount": PAGE, f"sort[{SORT[filer]}]": "asc",
        "searchPhrase": json.dumps(asked, separators=(",", ":")),
    }  # fmt: skip
    return f"{SEARCH}/GetGridData?{urlencode(query)}"


def offered(page: str) -> tuple[set[int], dict[int, str]]:
    """The years the search offers, and each year's registration period ('2026-2027')."""

    def options(name: str) -> list[str]:
        found = re.search(rf'<select[^>]*name="{name}"[^>]*>(.*?)</select>', page, re.S)
        return re.findall(r"<option[^>]*>\s*([^<]*?)\s*</option>", found[1]) if found else []

    years = {int(y) for y in options("FromYear") if re.fullmatch(r"\d{4}", y)}
    periods: dict[int, str] = {}
    for words in options("RegistrationPeriod"):
        found = re.fullmatch(r"(\d{4})-(\d{4})", words)
        if not found or int(found[2]) != int(found[1]) + 1:
            raise SourceError(f"a registration period that cannot be read: {words!r}")
        periods[int(found[1])] = periods[int(found[2])] = words
    if not years or not periods:
        raise SourceError("no years on the search page")
    return years, periods


def answer(body: bytes, what: str, columns: tuple[str, ...]) -> dict[str, Any]:
    """One page of a list. An error page, a cut answer or a moved column is refused."""
    try:
        got = json.loads(body, parse_float=Decimal)
    except ValueError as err:
        raise SourceError(f"{what}: not a whole answer: {err}") from err
    if not isinstance(got, dict) or not isinstance(got.get("rows"), list):
        raise SourceError(f"{what}: no list in the answer")
    if not isinstance(got.get("total"), int):
        raise SourceError(f"{what}: the answer does not say how long the list is")
    for row in got["rows"]:
        if not isinstance(row, dict):
            raise SourceError(f"{what}: not a list of rows")
        if missing := [c for c in columns if c not in row]:
            raise SourceError(f"{what}: no column {', '.join(missing)}")
    return got


def day(value: Any) -> date | None:
    """'/Date(1768545284837)/' as Oregon's calendar day; the year 1 stands for no date."""
    found = _MS.fullmatch(str(value or ""))
    if not found or int(found[1]) < 0:
        return None
    at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=int(found[1]))
    return at.astimezone(ZONE).date()


def quarter(year: int, q: int) -> tuple[date, date]:
    following = date(year + q // 4, q % 4 * 3 + 1, 1)
    return date(year, q * 3 - 2, 1), following - timedelta(days=1)


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def _money(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def _stated(extra: Any, label: str) -> Decimal | None:
    """A sum from the answer's own summary: [{"Key": "Exp Q1", "Value": "$15,640,856.32"}]."""
    try:
        pairs = {str(x["Key"]): str(x["Value"]) for x in json.loads(extra or "[]")}
    except (ValueError, TypeError, KeyError):
        return None
    words = pairs.get(label, "")
    amount = _money(re.sub(r"[$,()]", "", words)) if words else None
    return -amount if amount is not None and words.startswith("(") else amount


@dataclass
class _List:
    rows: list[dict[str, Any]]
    extra: Any
    raw_ids: list[int]  # of each row's page
    digest: str  # of what it says, whatever the order


@dataclass
class _Year:
    """What one year's lists say, read and checked."""

    registered: _List
    spent: dict[str, _List]
    filed: dict[str, dict[str, dict[str, Any]]]


@dataclass
class Oregon:
    abbr: str = "or"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:or/government"
    source: str = "or-ogec-lobby"
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _today: date = field(default_factory=date.today)
    # One run's reading of the search page, and the last registration period, which two years share.
    _index: tuple[int, set[int], dict[int, str]] | None = field(default=None)
    _period: tuple[int, str, _List] | None = field(default=None)
    _refused: tuple[int, str] | None = field(default=None)  # the run the source refused, and how

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _get(self, fetch: Fetcher, url: str) -> Fetched:
        """Once the source refuses, nothing more is asked of it in this run."""
        if self._refused is None or self._refused[0] != fetch.run.id:
            got = fetch.get(url, ok=(200, *REFUSED))
            if got.status not in REFUSED:
                return got
            self._refused = (fetch.run.id, f"{url}: HTTP {got.status}; nothing more was asked")
        raise SourceError(self._refused[1])

    def _offered(self, fetch: Fetcher) -> tuple[set[int], dict[int, str]]:
        if self._index is None or self._index[0] != fetch.run.id:
            page = self._get(fetch, SEARCH).body.decode("utf-8", "replace")
            self._index = (fetch.run.id, *offered(page))
        return self._index[1], self._index[2]

    def _list(self, fetch: Fetcher, key: tuple[str, str], period: str, year: int) -> _List:
        """A whole list: as many different rows as it says, and none more when asked again."""
        what, trouble = f"{year} {key[1]} {key[0]}", ""
        for _ in range(TRIES):
            pages: list[tuple[dict[str, Any], int]] = []
            total = None
            while total is None or len(pages) * PAGE < total:
                if len(pages) == PAGES_MAX:
                    raise SourceError(f"{what}: {total} rows, more than expected")
                got, raw_id = self._page(fetch, key, period, year, len(pages) + 1)
                if total is not None and got["total"] != total:
                    raise SourceError(f"{what}: the list changed while it was read")
                total = got["total"]
                pages.append((got, raw_id))
            rows = [(_said(r), r, raw_id) for got, raw_id in pages for r in got["rows"]]
            if len(rows) != total:
                raise SourceError(f"{what}: {len(rows)} rows, and the list says {total}")
            known = {said for said, _, _ in rows}
            if len(known) != len(rows) or len(pages) > 1 and _moved(key, rows):
                trouble = "a row is listed twice, so another may be missing"
                continue
            # One row gone and another come between two pages can hide a third, with no trace in the
            # length or the rows. It is then on a page read before, and shows when that is asked
            # again.
            if all(
                _said(r) in known
                for number in range(1, len(pages))
                for r in self._page(fetch, key, period, year, number)[0]["rows"]
            ):
                rows.sort(key=lambda x: x[0])
                extra = pages[-1][0].get("jsonExtra")
                digest = digest_of(*key, str(extra), *(said for said, _, _ in rows))
                return _List([r for _, r, _ in rows], extra, [x for _, _, x in rows], digest)
            trouble = "the list changed while it was read"
        raise SourceError(f"{what}: {trouble}")

    def _page(
        self, fetch: Fetcher, key: tuple[str, str], period: str, year: int, number: int
    ) -> tuple[dict[str, Any], int]:
        got = self._get(fetch, list_url(*key, period, year, number))
        return answer(got.body, f"{year} {key[1]} {key[0]}", COLUMNS[key]), got.raw_id

    def _registered(self, fetch: Fetcher, period: str) -> _List:
        if self._period is None or self._period[:2] != (fetch.run.id, period):
            # Asked with the period's first year, so both its years ask the same.
            found = self._list(fetch, (REGISTERED, LOBBYIST), period, int(period[:4]))
            self._period = (fetch.run.id, period, found)
        return self._period[2]

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        # A year that rests is still read when rows it lacks are to be removed.
        if not self.allow_loss and inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        years, periods = self._offered(fetch)
        if year not in years or year not in periods:
            if last.get("rows"):
                raise SourceError(f"{year}: not offered any more; the stored rows stay")
            return None
        period = periods[year]
        read = {(REGISTERED, LOBBYIST): self._registered(fetch, period)}
        for key in LISTS:
            read[key] = self._list(fetch, key, period, year)
        digest = digest_of(VERSION, *(x.digest for x in read.values()))
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        return self._changed(slice_id, digest, period, read, last.get("rows", {}), fetch)

    def _changed(
        self, slice_id: str, digest: str, period: str, read: dict[tuple[str, str], _List],
        before: dict[str, int], fetch: Fetcher,
    ) -> Slice:  # fmt: skip
        year = int(slice_id)
        registered = read[REGISTERED, LOBBYIST]
        if other := {str(r["RegistrationPeriod"]) for r in registered.rows} - {period}:
            raise SourceError(f"{year}: registrations of {', '.join(sorted(other))}, not {period}")
        for key in LISTS:
            if other := {str(r["Year"]) for r in read[key].rows} - {slice_id}:
                raise SourceError(f"{year}: {key[1]} {key[0]} of {', '.join(sorted(other))}")
        filed: dict[str, dict[str, dict[str, Any]]] = {}
        for filer in (CLIENT, LOBBYIST):
            filed[filer] = {str(r["FilerID"]): r for r in read[FILERS, filer].rows}
            if len(filed[filer]) != len(read[FILERS, filer].rows):
                raise SourceError(f"{year}: a filer is named twice in the {filer} filed reports")
            ids = [str(r["FilerID"]) for r in read[SPENT, filer].rows]
            if len(set(ids)) != len(ids) or set(ids) != set(filed[filer]):
                raise SourceError(f"{year}: the {filer} lists do not name the same filers")
        # A new year's expenditure lists may be empty until its first quarter ends; no other is.
        for (result, filer), found in read.items():
            due = result == REGISTERED or self._today > quarter(year, 1)[1]
            if due and not found.rows:
                raise SourceError(f"{year}: {filer} {result} is an empty list")
        self._check_sums(year, read)
        self._check_filed(year, read)
        counted = {f"{filer} {result}": len(x.rows) for (result, filer), x in read.items()}
        # And each quarter's reports, so that a column gone blank is not reports withdrawn.
        for filer in (CLIENT, LOBBYIST):
            for q in QUARTERS:
                counted[f"{filer} Q{q} reports"] = sum(
                    q in _filed(r) for r in read[FILERS, filer].rows
                )
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        lists = _Year(registered, {f: read[SPENT, f] for f in (CLIENT, LOBBYIST)}, filed)
        marks, lines = self._unread(year, lists)
        if lines > UNREAD_MAX:
            raise SourceError(f"{year}: {lines} lines cannot be read")
        fetch.run.counts["lines_unread"] += lines
        return Slice(
            digest,
            inventory.entry(counted, self.period(slice_id)[1], self._today),
            # What a line that cannot be read may be about stays whole as stored: the lines that can
            # be read would replace it with less.
            lambda: [
                r
                for r in self._build(year, lists, fetch)
                if not r.source_key.startswith(tuple(marks))
            ],
            inventory.keeping(marks),
        )

    @staticmethod
    def _check_sums(year: int, read: dict[tuple[str, str], _List]) -> None:
        """The agency states each list's sums beside it. An amount that cannot be read is left out
        of ours; when the agency leaves it out too, `_unread` keeps its stored row."""
        wanted = [(CLIENT, f"Q{q}Exp", f"Exp Q{q}") for q in QUARTERS]
        wanted.append((LOBBYIST, "TotalExpenditures", "Total Net Expenditures"))
        for filer, column, label in wanted:
            found = read[SPENT, filer]
            if not found.rows:
                continue
            ours = sum((_money(r[column]) or Decimal(0) for r in found.rows), Decimal(0))
            stated = _stated(found.extra, label)
            if stated is None or stated != ours:
                raise SourceError(f"{year}: {label} is {ours} in the rows and {stated} beside them")

    @staticmethod
    def _check_filed(year: int, read: dict[tuple[str, str], _List]) -> None:
        """Amounts where nobody filed a report mean that the filed list changed, not the reports."""
        for filer, quarters in ((CLIENT, [(f"Q{q}Exp", (q,)) for q in QUARTERS]),
                                (LOBBYIST, [("TotalExpenditures", QUARTERS)])):  # fmt: skip
            spent = read[SPENT, filer].rows
            for column, of in quarters:
                if any(_money(r[column]) for r in spent) and not any(
                    set(of) & set(_filed(r)) for r in read[FILERS, filer].rows
                ):
                    raise SourceError(f"{year}: {filer} {column} has amounts and no report filed")

    @staticmethod
    def _span(row: dict[str, Any]) -> tuple[date, date] | None:
        """The days a registration stood, within its period, or None when they cannot be read."""
        first, final = (int(y) for y in str(row["RegistrationPeriod"]).split("-"))
        start, end = day(row["RegistrationDate"]), date(final, 12, 31)
        if row["RegistrationStatus"] == ENDED:
            stopped = day(row["DateTerminated"])
            if stopped is None:
                return None
            end = min(end, stopped)
        # A registration can be made before its period begins, and none after it ends.
        start = max(start, date(first, 1, 1)) if start else None
        return (start, end) if start and start <= end else None

    def _unread(self, year: int, lists: _Year) -> tuple[set[str], int]:
        """The starts of the stored rows a line that cannot be read may be about, which stay, and
        how many such lines there are."""
        marks: set[str] = set()
        lines = 0
        for row in lists.registered.rows:
            status = row["RegistrationStatus"]
            if status in NEVER:
                continue
            who, client = row["FilerID"], _text(row["BusinessName"])
            known = status in STANDING or status == ENDED
            if not known or not who or not client or not _person(row) or self._span(row) is None:
                lines += 1
                part = f"or:{year}:r:{who}:" if who else f"or:{year}:r:"
                marks.add(part + _id(client) if who and client else part)
        for filer, kind in ((CLIENT, "c"), (LOBBYIST, "l")):
            for row in lists.spent[filer].rows:
                who = str(row["FilerID"])
                name = _text(row["BusinessName"]) if filer == CLIENT else _person(row)
                states = {str(lists.filed[filer][who][f"Q{q}Filed"] or "") for q in QUARTERS}
                if not name or states - FILED - {""}:
                    lines += 1
                    marks.add(f"or:{year}:{kind}:{who}:")
                    continue
                # A filed report whose amount cannot be read, or an amount with no report filed.
                quarters = _filed(lists.filed[filer][who])
                if filer == CLIENT:
                    odd = [f"{q}" for q in QUARTERS if _odd(row[f"Q{q}Exp"], q in quarters)]
                else:
                    odd = [""] if _odd(row["TotalExpenditures"], bool(quarters)) else []
                lines += bool(odd)
                marks.update(f"or:{year}:{kind}:{who}:{part}" for part in odd)
        return marks, lines

    def _build(self, year: int, lists: _Year, fetch: Fetcher) -> list[Report]:
        out: dict[str, Report] = {}
        self._registrations(year, lists.registered, out, fetch)
        for row, raw_id in _each(lists.spent[CLIENT]):
            who, name = str(row["FilerID"]), _text(row["BusinessName"])
            if not name:
                continue
            for q in _filed(lists.filed[CLIENT][who]):
                key = f"or:{year}:c:{who}:{q}"
                out[key] = Report(
                    key, f"c{who}", name, name, *quarter(year, q), SEARCH, client_state_id=who,
                    expenses=_money(row[f"Q{q}Exp"]), raw_id=raw_id,
                )  # fmt: skip
        for row, raw_id in _each(lists.spent[LOBBYIST]):
            who, name = str(row["FilerID"]), _person(row)
            quarters = _filed(lists.filed[LOBBYIST][who])
            amount = _money(row["TotalExpenditures"])
            if not name or not quarters or amount is None:
                continue
            if amount < 0:
                fetch.run.counts["net_below_zero"] += 1
                continue
            key = f"or:{year}:l:{who}:"
            start, end = quarter(year, quarters[0])[0], quarter(year, quarters[-1])[1]
            out[key] = Report(
                key, f"l{who}", name, name, start, end, SEARCH, expenses=amount, own_funds=True,
                raw_id=raw_id,
            )  # fmt: skip
        return list(out.values())

    def _registrations(
        self, year: int, registered: _List, out: dict[str, Report], fetch: Fetcher
    ) -> None:
        """One row for a lobbyist and client in a year, to the last day it stood. It starts on 1
        January whenever it was made: the rollup compares a year so far with the year before up to
        its newest row, which must be a quarter's report and never a registration."""
        first, final = self.period(str(year))
        skipped: Counter[str] = Counter()
        for row, raw_id in _each(registered):
            status, who = row["RegistrationStatus"], row["FilerID"]
            name, client = _person(row), _text(row["BusinessName"])
            if status in NEVER:
                skipped["registrations_not_confirmed"] += 1
                continue
            if (status not in STANDING and status != ENDED) or not (who and name and client):
                continue
            span = self._span(row)
            if span is None or span[0] > final or span[1] < first:
                continue
            end = min(span[1], final)
            key = f"or:{year}:r:{who}:{_id(client)}"
            if (rep := out.get(key)) is not None:
                rep.period_end = max(rep.period_end, end)
                continue
            out[key] = Report(key, f"l{who}", name, client, first, end, SEARCH, raw_id=raw_id)
        fetch.run.counts.update(skipped)


def _said(row: dict[str, Any]) -> str:
    return json.dumps(row, sort_keys=True, default=str)


def _moved(key: tuple[str, str], rows: list[tuple[str, dict[str, Any], int]]) -> bool:
    """Whether a registration, known by its filer, client and time to the millisecond, is on two
    pages with two statuses."""
    if key[0] != REGISTERED:
        return False
    made = [
        (r["FilerID"], r["BusinessName"], r["RegistrationDate"])
        for _, r, _ in rows
        if day(r["RegistrationDate"])
    ]
    return len(set(made)) != len(made)


def _person(row: dict[str, Any]) -> str:
    last, first = _text(row["LastName"]), _text(row["FirstName"])
    return f"{last}, {first}" if last and first else last or first


def _each(found: _List) -> Iterable[tuple[dict[str, Any], int]]:
    return zip(found.rows, found.raw_ids, strict=True)


def _odd(amount: Any, filed: bool) -> bool:
    """Whether an amount and its filed report disagree."""
    read = _money(amount)
    return read is None if filed else bool(read)


def _filed(row: dict[str, Any]) -> list[int]:
    """The quarters a filer's reports are in for."""
    return [q for q in QUARTERS if row[f"Q{q}Filed"] in FILED]
