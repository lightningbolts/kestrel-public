"""Idaho Secretary of State lobbyist registrations and reports (K-1061, decision 0926).

The Sunshine portal's public search pages are read with the requests they make themselves:

- the lobbyist search, one request: every yearly registration with its employers;
- the expenditure search, one request: every expenditure line of every report;
- the data download of the bills each report names, one request a year.

A row is one of two things.

- A registration: one lobbyist, employer and year. No amount.
- A report: one lobbyist, employer and report month. `expenses` is what its expenditure lines add
  up to, 0 where it names bills and lists none, and its bills are those the report names. A yearly
  or half-yearly report covers that time.

The expenditure search gives one line once for each of the lobbyist's yearly registrations and once
for each person it benefited, so a line counts once per `expenditureID` and report. A 48-hour notice
that no report holds is counted in the month of its date, unless a report has a line of the same
employer, amount and date: the agency's employer totals add both, this does not.

The data download of expenditures is not used: on 2026-12-24 it lacked whole employers that the
search held.

Bills are numbered through the two years of a legislature, so a second year's report also names the
first year's bills, by numbers its own session never gave: H0231 in a report of 2026 is the bill of
2025, as its title says. Such a number is taken as a bill of the session before.

A lobbyist's id changes between years, so a lobbyist is a name, and two people of one name are one
lobbyist: nothing that lasts tells them apart, and a name's address on the site then never moves
with who else is listed. One lobbyist's report, or registration, fills a row for each employer
(`filing`), so a corrected employer name replaces the old row in the same read.

A line that cannot be read keeps its report's stored row as it is, and stores no new one, so that no
total leaves a line out. One that does not say whose it is keeps the whole year. An answer whose
rows are not as many as it states is refused. Addresses and phones in the answers are never read."""

from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, NamedTuple

from kestrel_ingest.backfill.rawstore import record_raw
from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.asking import Asking
from kestrel_ingest.lobbying.states.base import (
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

API = "https://api-sunshine.voteidaho.gov/api"
LOBBYISTS = f"{API}/PublicLobGridsElastic/GetPublicLobbyistElasticData"
EXPENDITURES = f"{API}/PublicLobGrids/GetPublicExpenditureData"
EXPORT = f"{API}/ExportData/GetExportData"
PAGE = "https://sunshine.voteidaho.gov/public/lobbyistmodule/report"
VERSION = "id-2"
# Each list comes whole, in one answer. The lobbyist search is an index that gives no rows for a
# page over 10,000 (seen 2026-12-24). The expenditure search takes the site's download size.
MOST_LOBBYISTS = 10_000
ALL = 1_000_000
# No answer over this is read: the expenditure search gave 38 MB on 2026-12-24 (decision 0926).
MOST_BYTES = 100 * 1024 * 1024
UNREAD_MAX = 25
BILL_TITLE = "BillsSupportedorOpposedDownload"
BILL_COLUMNS = {
    "FilerEntityId": "Filer Entity Id",
    "FilingEntityName": "Filing Entity Name",
    "EmployerName": "Employer/Client Name",
    "RegistrationType": "Registration Type",
    "BillInformation": "Bill Information",
    "IsAppropriation": "Is Appropriation",
    "Description": "Appropriation Bill Description",
    "BillStatus": "Bill Status",
    "ReportName": "Report Name",
    "FiledDate": "Report Filed Date",
}
MONTHS = {calendar.month_name[n]: n for n in range(1, 13)}
_MONTHLY = re.compile(rf"(\d{{4}}) ({'|'.join(MONTHS)}) Lobbyist Report(?: \(Executive\))?")
_ANNUAL = re.compile(r"(\d{4}) Annual Report")
_HALF = re.compile(r"(\d{4}) Semi-Annual Lobbyist Report(?: \(Executive\))?")
_BILL = re.compile(r"(H|S|HCR|SCR|HJM|SJM|HJR|SJR|HR|SR|HP|SP)(\d{3,4})[A-Za-z]?\b")


class Registration(NamedTuple):
    year: int
    who: str  # the source's lobbyist id
    name: str
    employer: str


class Line(NamedTuple):
    who: str
    name: str
    employer: str
    start: date
    end: date
    amount: Decimal


class Named(NamedTuple):
    who: str
    name: str
    employer: str
    start: date
    end: date
    bill: str  # 'H0592 - Patient immigration status data'


class Mark(NamedTuple):
    """Stored rows a line that cannot be read belongs to; None stands for any."""

    year: int | None
    kind: str  # 'r' a registration, 'm' a report
    who: str
    employer: str | None  # its id
    span: str | None


def _span(start: date, end: date) -> str:
    return f"{start:%m%d}-{end:%m%d}"


def _marked(key: str, marks: Iterable[Mark]) -> bool:
    parts = key.split(":")  # id, year, kind, who, employer, and a report's span
    return any(
        parts[2] == m.kind
        and parts[3] == m.who
        and m.year in (None, int(parts[1]))
        and m.employer in (None, parts[4])
        and (m.span is None or parts[5:] == [m.span])
        for m in marks
    )


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def period_of(report: str, filed: date | None) -> tuple[date, date] | None:
    """The time a report's name says it covers. A half-yearly one does not say which half: the one
    filed by August is of January to June."""
    if found := _MONTHLY.fullmatch(report):
        year, month = int(found[1]), MONTHS[found[2]]
        return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    if found := _ANNUAL.fullmatch(report):
        return date(int(found[1]), 1, 1), date(int(found[1]), 12, 31)
    if (found := _HALF.fullmatch(report)) and filed:
        year = int(found[1])
        if filed.year == year and filed.month <= 8:
            return date(year, 1, 1), date(year, 6, 30)
        return date(year, 7, 1), date(year, 12, 31)
    return None


def items(body: bytes, url: str) -> list[dict[str, Any]]:
    """A search answer's rows, all of them: an answer that states more is refused."""
    try:
        got = json.loads(body, parse_float=Decimal)
        data = got["data"]
        found: list[dict[str, Any]] = data["items"]
        total = int(data["totalItems"])
        if got["succeeded"] is not True or not all(isinstance(r, dict) for r in found):
            raise SourceError(f"{url}: the search failed")
    except (ValueError, TypeError, KeyError) as err:
        raise SourceError(f"{url}: not the search's answer: {err!r}") from err
    if len(found) != total:
        raise SourceError(f"{url}: {len(found)} of the {total} rows it states")
    if not found:
        raise SourceError(f"{url}: an empty list")
    # The expenditure search states the count on each row too.
    if url == EXPENDITURES:
        stated = {r.get("totalRows") for r in found}
        if stated != {total}:
            raise SourceError(
                f"{url}: its rows state {sorted(map(str, stated))[:3]} of the {total}"
            )
    return found


class Registrations(NamedTuple):
    rows: list[Registration]
    marks: set[Mark]
    people: dict[str, tuple[str, str]]  # a registration's id to its lobbyist's id and name


def registrations(body: bytes) -> Registrations:
    """Each lobbyist's employers in each year."""
    out: set[Registration] = set()
    marks: set[Mark] = set()
    people: dict[str, tuple[str, str]] = {}
    try:
        for row in items(body, LOBBYISTS):
            year, who = int(row["lobbyingYear"]), str(int(row["entityId"]))
            name = _text(row["lobbyistName"])
            people[str(row["filerRegistrationGuid"])] = (who, name)
            children, stated = row["childRecords"], int(row["numberOfEmployers"])
            # It gives some employers twice, and ended ones beside the count: never fewer.
            if len(children) < stated:
                raise SourceError(
                    f"{LOBBYISTS}: {stated} employers stated and {len(children)} given"
                )
            for child in children:
                employer = _text(child["employerName"])
                if name and employer:
                    out.add(Registration(year, who, name, employer))
                else:
                    marks.add(Mark(year, "r", who, None, None))
    except (KeyError, TypeError, ValueError) as err:
        raise SourceError(f"{LOBBYISTS}: a column is gone: {err!r}") from err
    return Registrations(sorted(out), marks, people)


class Spent(NamedTuple):
    lines: list[Line]
    marks: set[Mark]
    nobody: set[int | None]  # years with a line that does not say whose; None when not which year
    unread: int


def lines(body: bytes, people: dict[str, tuple[str, str]]) -> Spent:
    """The expenditure lines, each once."""
    seen: dict[tuple[str, str], tuple[Line, date | None, bool]] = {}
    bad: dict[tuple[str, str], tuple[Any, ...]] = {}  # who, employer, span, day, in a report
    try:
        for row in items(body, EXPENDITURES):
            key = (str(row["expenditureID"]), str(row["filerReportGuid"]))
            if key in seen:
                continue
            report, employer = _text(row["reportName"]), _text(row["employerName"])
            made, filed = _day(row["transactionDate"]), _day(row["filedDate"])
            amount = row["transactionAmount"]
            if report:
                span = period_of(report, filed)
            elif day := made or filed:  # a 48-hour notice in no report
                month = f"{day.year} {calendar.month_name[day.month]} Lobbyist Report"
                span = period_of(month, day)
            else:
                span = None
            who = people.get(str(row["filerRegistrationGuid"]))
            if not span or not employer or not who or not isinstance(amount, Decimal | int):
                bad[key] = (who, employer, span, made, bool(report))
                continue
            line = Line(who[0], who[1], employer, *span, Decimal(amount))
            seen[key] = (line, made, not report)
    except (KeyError, TypeError) as err:
        raise SourceError(f"{EXPENDITURES}: a column is gone: {err!r}") from err
    marks: set[Mark] = set()
    nobody: set[int | None] = set()
    unsure: set[tuple[str, date]] = set()  # a report's line of this employer and day is unread
    unread = 0
    for key, (who, employer, span, made, reported_line) in bad.items():
        if key in seen:  # another copy of the line can be read
            continue
        unread += 1
        year = span[0].year if span else None
        if not who or not employer:
            nobody.add(year)
            continue
        marks.add(Mark(year, "m", who[0], _id(employer), _span(*span) if span else None))
        if reported_line and made:
            unsure.add((employer.casefold(), made))
    reported = {
        (x.employer.casefold(), x.amount, made) for x, made, bare in seen.values() if not bare
    }
    out = []
    for line, made, bare in seen.values():
        if bare and made and (line.employer.casefold(), line.amount, made) in reported:
            continue
        if bare and made and (line.employer.casefold(), made) in unsure:  # it may be that line
            span_of = _span(line.start, line.end)
            marks.add(Mark(line.start.year, "m", line.who, _id(line.employer), span_of))
        out.append(line)
    return Spent(sorted(out), marks, nobody, unread)


def bill_rows(body: bytes, year: int) -> tuple[list[Named], int]:
    """The bills the year's reports name, from the download."""
    text = body.decode("utf-8-sig", "replace")
    title, _, rest = text.partition("\n")
    reader = csv.reader(io.StringIO(rest), strict=True)
    out: set[Named] = set()
    unread = 0
    try:
        header = next(reader, [])
        if not title.startswith(BILL_TITLE) or header != list(BILL_COLUMNS.values()):
            raise SourceError(f"{year}: not the bills download")
        if not text.endswith("\n"):
            raise SourceError(f"{year}: the download is cut")
        for cells in reader:
            if len(cells) != len(header):
                unread += 1
                continue
            row = dict(zip(header, cells, strict=True))
            span = period_of(_text(row["Report Name"]), _us_day(row["Report Filed Date"]))
            name, employer = _text(row["Filing Entity Name"]), _text(row["Employer/Client Name"])
            bill = _text(row["Bill Information"])
            if span and span[0].year != year:
                raise SourceError(f"{year}: a report of {span[0].year}")
            if not (span and name and employer and _BILL.match(bill) and row["Filer Entity Id"]):
                unread += 1
                continue
            out.add(Named(row["Filer Entity Id"].strip(), name, employer, *span, bill))
    except csv.Error as err:
        raise SourceError(f"{year}: {err}") from err
    return sorted(out), unread


def _us_day(value: str) -> date | None:
    try:
        month, day, year = value.strip().split("/")
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def export_body(year: int) -> bytes:
    """What the download button of the bills file sends."""
    return json.dumps(
        {
            "referenceProcedure": "public-lob-billsmonitored-DataDownload",
            "parameters": [
                {"key": "@TypeCode", "value": None},
                {"key": "@LobbyingYear", "value": str(year)},
            ],
            "dataColumnName": list(BILL_COLUMNS),
            "displayColumnName": list(BILL_COLUMNS.values()),
            "type": "CSV",
            "fileName": BILL_TITLE,
            "isHeaderRequired": True,
            "headerTitle": BILL_TITLE,
        }
    ).encode()


def search_body(sort: str, size: int) -> bytes:
    return json.dumps(
        {"pageNumber": 1, "pageSize": size, "sortBy": sort, "sortType": "asc"}
    ).encode()


@dataclass
class _Lists:
    """The two searches one run reads, whole, for all its years."""

    registrations: list[Registration]
    lines: list[Line]
    marks: set[Mark]
    nobody: set[int | None]
    raw_ids: tuple[int, int]


@dataclass
class Idaho:
    abbr: str = "id"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:id/government"
    source: str = "id-sos-lobby"
    ends_when_refused: bool = True  # see live.py
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _asking: Asking = field(default_factory=Asking)
    _held: tuple[int, _Lists | Exception] | None = field(default=None)
    _today: date = field(default_factory=date.today)

    def filing(self, source_key: str) -> str:
        """One lobbyist's registration for the year, or report for a time, without the employer."""
        parts = source_key.split(":")
        return ":".join(parts[:4] + parts[5:])

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        # The next year's registrations open before it starts.
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _post(self, fetch: Fetcher, url: str, body: bytes, name: str) -> tuple[bytes, int]:
        """Post and store the answer raw before it is read (rule 3). `name` tells the raw rows of
        one address apart."""
        self._asking.begin(fetch)
        resp = fetch.client.post(  # type: ignore[attr-defined]
            url, body, "application/json", max_bytes=MOST_BYTES
        )
        fetch.run.counts["requests"] += 1
        if len(resp.body) > MOST_BYTES:  # as sent gzipped, it can grow past the cap
            raise SourceError(f"{url}: over {MOST_BYTES} bytes")
        raw = record_raw(
            fetch.conn, fetch.store, fetch.run.id, fetch.source, f"{url}#{name}", resp.body,
            resp.status, resp.media_type,
        )  # fmt: skip
        fetch.conn.commit()
        self._asking.answered(url, resp.status)
        if resp.status != 200:
            raise SourceError(f"{url}: HTTP {resp.status}")
        return resp.body, raw.id

    def _lists(self, fetch: Fetcher) -> _Lists:
        if self._held is None or self._held[0] != fetch.run.id:
            try:
                self._held = (fetch.run.id, self._read_lists(fetch))
            except Exception as err:  # noqa: BLE001 - raised below, to this year and the others
                self._held = (fetch.run.id, err)
        held = self._held[1]
        if isinstance(held, Exception):
            raise SourceError(str(held)) from held
        return held

    def _read_lists(self, fetch: Fetcher) -> _Lists:
        body, first = self._post(
            fetch, LOBBYISTS, search_body("lobbyistName", MOST_LOBBYISTS), "lobbyists"
        )
        found = registrations(body)
        body, second = self._post(
            fetch, EXPENDITURES, search_body("LobbyistName", ALL), "expenditures"
        )
        spent = lines(body, found.people)
        fetch.run.counts["lines_unread"] += len(found.marks) + spent.unread
        if len(found.marks) + spent.unread > UNREAD_MAX:
            raise SourceError(f"{len(found.marks) + spent.unread} lines cannot be read")
        marks = found.marks | spent.marks
        return _Lists(found.rows, spent.lines, marks, spent.nobody, (first, second))

    def _first_year(self, fetch: Fetcher, year: int) -> dict[str, int]:
        """In a legislature's second year, the last number the first year's session gave each type
        of bill. Legislatures begin in odd years."""
        if year % 2:
            return {}
        cur = fetch.conn.cursor()
        cur.execute(
            "select b.bill_type, max(b.base_number) from core.bills b"
            " join core.sessions s on s.id = b.session_id"
            " where s.jurisdiction_id = %s and s.identifier = %s group by 1",
            (self.jurisdiction, str(year - 1)),
        )
        found = {str(r[0]): int(r[1]) for r in cur.fetchall()}
        fetch.conn.commit()
        return found

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        # The search holds no year before the portal opened, which its own lists say.
        lists = self._lists(fetch)
        regs = [r for r in lists.registrations if r.year == year]
        spent = [x for x in lists.lines if x.start.year == year]
        before: dict[str, int] = last.get("rows", {})
        if year in lists.nobody or None in lists.nobody:
            raise SourceError(f"{year}: a line cannot be read, nor whose it is; nothing is changed")
        marks = sorted((m for m in lists.marks if m.year in (None, year)), key=repr)
        if not regs and not spent:
            inventory.check_offered(slice_id, before, (), self.allow_loss)
            return None
        body, raw_id = self._post(fetch, EXPORT, export_body(year), f"bills-{year}")
        bills, unread = bill_rows(body, year)
        fetch.run.counts["lines_unread"] += unread
        if unread > UNREAD_MAX or unread and before:  # whose bills they were is not known
            raise SourceError(f"{year}: {unread} bill lines cannot be read; the stored rows stay")
        counted = {"registrations": len(regs), "expenditures": len(spent), "bills": len(bills)}
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        earlier = self._first_year(fetch, year)
        digest = digest_of(VERSION, repr((regs, spent, bills, marks, sorted(earlier.items()))))
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        return Slice(
            digest,
            inventory.entry(counted, end, self._today),
            lambda: [
                r
                for r in build(year, regs, spent, bills, (*lists.raw_ids, raw_id), earlier)
                if not _marked(r.source_key, marks)
            ],
            (lambda key: _marked(key, marks)) if marks else None,
        )


def build(
    year: int, regs: list[Registration], spent: list[Line], bills: list[Named],
    raw_ids: Iterable[int], earlier: Mapping[str, int] | None = None,
) -> list[Report]:  # fmt: skip
    """`earlier`: the last number of each type of bill the legislature's first year gave."""
    registered_raw, spent_raw, bills_raw = raw_ids
    names: dict[str, str] = {}
    for r in regs:
        names.setdefault(r.who, r.name)
    for x in spent:
        names.setdefault(x.who, x.name)
    for b in bills:
        names.setdefault(b.who, b.name)

    def row(key: str, who: str, employer: str, start: date, end: date, raw_id: int) -> Report:
        return Report(key, _id(names[who]), names[who], employer, start, end, PAGE, raw_id=raw_id)

    out: dict[str, Report] = {}
    for r in regs:
        key = f"id:{year}:r:{r.who}:{_id(r.employer)}"
        out.setdefault(
            key, row(key, r.who, r.employer, date(year, 1, 1), date(year, 12, 31), registered_raw)
        )

    def report(who: str, employer: str, start: date, end: date, raw_id: int) -> Report:
        key = f"id:{year}:m:{who}:{_id(employer)}:{_span(start, end)}"
        found = out.get(key)
        if found is None:
            found = out[key] = row(key, who, employer, start, end, raw_id)
            found.expenses = Decimal(0)
        return found

    for x in spent:
        rep = report(x.who, x.employer, x.start, x.end, spent_raw)
        try:
            rep.expenses = (rep.expenses or Decimal(0)) + x.amount
        except InvalidOperation as err:
            raise SourceError(f"{year}: an amount that cannot be added") from err
    named: dict[str, set[tuple[int, str, int]]] = {}
    for b in bills:
        rep = report(b.who, b.employer, b.start, b.end, bills_raw)
        found = _BILL.match(b.bill)
        assert found  # `bill_rows`
        kind, number = found[1], int(found[2])
        of = year - 1 if number <= (earlier or {}).get(kind, 0) else year
        named.setdefault(rep.source_key, set()).add((of, kind, number))
    for key, of_one in named.items():
        out[key].bills = {
            f"{kind} {number}" + (f" ({of})" if of != year else "") for of, kind, number in of_one
        }
        out[key].positions = [
            {"session": str(of), "type": kind, "number": number}
            for of, kind, number in sorted(of_one)
        ]
    return list(out.values())
