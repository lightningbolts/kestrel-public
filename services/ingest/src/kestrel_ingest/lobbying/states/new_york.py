"""New York lobbying from the Commission on Ethics and Lobbying in Government, on data.ny.gov
(decision 0886). Two datasets make the Commission's own annual total, and both are read: the client
semi-annual reports, and the public corporations' bi-monthly reports.

Each dataset repeats a report once for every lobbyist, subject, bill and official it names, so one
report can fill millions of rows. No such row is ever fetched. The rows lie in the order of the
report's id, so a first query counts the rows of every report, and grouped queries then read ranges
of reports small enough to answer. The counts must add up to the totals the portal states for the
dataset, and the groups of every query to the counted rows of each report. If not, no year changes.

A run asks each dataset when its rows last changed, and stops there if they did not. They change
about twice a year; then both datasets are read once, whole, and shared by the years.

What a report says once is stored once. Pay is stated for each lobbyist, so each has a row.
Expenses, and the bills of a report that names several lobbyists, are stated for the whole report,
so they go on a row whose filer is the client itself. A later report for the same client and period
replaces the earlier one, also when the client writes its name another way."""

from __future__ import annotations

import calendar
import gzip
import hashlib
import html
import http.client
import json
import re
import zlib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any, NamedTuple
from urllib.parse import urlencode

from kestrel_ingest.backfill.rawstore import RawObject, raw_from_row
from kestrel_ingest.lobbying.states.base import Fetcher, Report, Slice, SourceError, digest_of

HOST = "data.ny.gov"
VERSION = "ny-1"  # change when the rows built from the same data change
ID = "form_submission_id"
ROWS = "source_rows"
PAGE = 50000  # groups in one answer; an answer that is full is asked again in halves
SPAN = 20000  # report ids in one count
CHUNK_ROWS = 2_000_000  # source rows behind one grouped query, unless one report has more
CHUNK_REPORTS = 2500
# The portal now and then leaves a query unanswered, and answers the same one in seconds when asked
# again. So a query is given up early, asked once more, and then asked in halves.
TIMEOUT = 60.0
LONE_TIMES = 6  # one report cannot be halved
SETTLED = timedelta(hours=1)  # after a change, before an answer is surely the new data's
MAX_FAILURES = 12  # one after another: the portal is down, not slow

FAILURES = (OSError, ValueError, SourceError, http.client.HTTPException)


class Torn(SourceError):
    """Pages that do not belong to one state of a dataset."""


class Refused(SourceError):
    """The portal said no: nothing more is asked in this run."""


_REFUSED = re.compile(r": HTTP (?:401|403|429)$")


Row = dict[str, Any]


@dataclass(frozen=True)
class Dataset:
    """The columns of one dataset, by what they mean."""

    id: str
    client: str
    beneficial: str | None
    lobbyist: str  # who was paid
    pay: str
    staff: str | None  # an employee's name, and what that employee was paid
    staff_pay: str | None
    sums: tuple[str, ...]  # expenses stated once for the report
    item: tuple[str, ...]  # one itemized expense; the first is its amount
    repaid: str | None  # "Yes" on an expense that a lobbyist paid and the client paid back
    entry_at: int  # the part of a row's id that is the expense's own id
    # The length of what stands before that part, after the report's id, when it is always the same.
    entry_after: int | None
    focus: str
    number: str

    @property
    def head(self) -> list[str]:
        named = [self.client, self.beneficial, self.lobbyist, self.pay, self.staff, self.staff_pay]
        return [ID, "reporting_year", "reporting_period", *(c for c in named if c), *self.sums]


CLIENTS = Dataset(
    id="qym9-xzj6",
    client="contractual_client_name",
    beneficial="beneficial_client",
    lobbyist="principal_lobbyist",
    pay="current_period_compensation",
    staff=None,
    staff_pay=None,
    sums=("lobbying_expenses_less_than_75", "lobbying_expenses_for_non_lobbying_employees"),
    item=("itemized_expense_amount", "itemized_expense_date"),
    repaid="itemized_expense_reimbursed_to_lobbyist",
    entry_at=2,  # <report>-<lobbyist, 7 digits>-<expense, 13 digits>-...
    entry_after=len("-1002166-"),
    focus="type_of_lobbying_focus",
    number="focus_identifying_number",
)
CORPORATIONS = Dataset(
    id="ffd8-nyat",
    client="public_corporation_name",
    beneficial=None,
    lobbyist="retained_lobbyist_s",
    pay="retained_lobbyist_current",
    staff="in_house_lobbyist_s",
    staff_pay="in_house_lobbyist_current_compensation",
    sums=("expenses_less_than_75", "lobbying_expenses_for_non"),
    item=("itemized_expense", "expense_type", "expense_paid_to", "expense_purpose", "expense_date"),
    repaid=None,
    entry_at=4,  # <report>-<agreement>-<lobbyist>-<number>-<expense>-..., of any length
    entry_after=None,
    focus="type_of_lobbying_focus",
    number="lobbying_focus_identifying_number",
)
DATASETS = (CLIENTS, CORPORATIONS)

# --- what a value says ------------------------------------------------------------------------

# A letter after the number is the print ('S123-A'), unless it begins the next bill ('S123 A.456').
_BILL = re.compile(
    r"(?<![A-Z0-9])(SENATE|ASSEMBLY|[SA])(?:\s+BILL|\.?B)?(?:\s*(?:NO\b|[.#:-]))*\s*0*([1-9]\d{0,4})"
    r"(?:-?[A-Z](?!\.?\d)|\s-?[A-Z](?!(?:\s*(?:BILL\b|\.?B\b|NO\b|[.#:-]))*\s*\d))?(?![A-Z0-9])"
)
_JOINED = re.compile(r"(?<=\d)(?=[SA]\.\d)")  # 'S123A.456' is two bills
_MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_abbr) if n}


def text(value: Any) -> str:
    """The portal escapes some names as HTML and not others."""
    return " ".join(html.unescape(str(value or "")).split())


def money(value: Any) -> Decimal | None:
    """An amount, or None when the source gives none. A stated 0 is 0."""
    if value is None or not str(value).strip():
        return None
    try:
        amount = Decimal(str(value).replace("$", "").replace(",", ""))
    except InvalidOperation:
        raise SourceError(f"not an amount: {str(value)[:40]!r}") from None
    return amount.quantize(Decimal("0.01"))


def added(amounts: Iterable[Decimal | None]) -> Decimal | None:
    """The sum of the stated amounts, or None when none is stated."""
    stated = [a for a in amounts if a is not None]
    return sum(stated, Decimal(0)) if stated else None


def period(year: Any, words: Any) -> tuple[date, date] | None:
    """'Jan/June' and 'July/Dec' are half years, 'Mar/Apr' two months."""
    months = [_MONTHS.get(part.strip()[:3].lower()) for part in str(words or "").split("/")]
    if len(months) != 2 or not months[0] or not months[1] or not str(year or "").isdigit():
        return None
    last = calendar.monthrange(int(year), months[1])[1]
    return date(int(year), months[0], 1), date(int(year), months[1], last)


def session(day: date) -> str:
    """A New York legislature sits for an odd year and the next, and numbers its bills once."""
    first = day.year if day.year % 2 else day.year - 1
    return f"{first}-{first + 1}"


def bills(written: str) -> set[tuple[str, int]]:
    """The bills a filer's own words name, without the print's letter: 'S1234-A, A.5678' is Senate
    1234 and Assembly 5678."""
    return {(m[1][0], int(m[2])) for m in _BILL.finditer(_JOINED.sub(" ", written.upper()))}


class _Bill(dict[str, Any]):
    """A bill with no position. The key is left out of the stored row, and reads as empty where the
    shared layer sorts by it."""

    def __missing__(self, key: str) -> str:
        return ""


def _who(name: str) -> str:
    """The source has no id for anyone, so a name in one case is the id."""
    return hashlib.sha256(name.upper().encode()).hexdigest()[:16]


Key = tuple[str, str, date, date]  # dataset, client as `spelled`, first and last day


# --- one report -------------------------------------------------------------------------------


@dataclass
class Filing:
    """One submitted report, put together from its groups."""

    number: int
    start: date
    end: date
    client: str
    raw_id: int
    dataset: Dataset
    beneficial: set[str] = field(default_factory=set)
    # By lobbyist, as `spelled`: each amount once. The same amount under two spellings, or in two
    # agreements, cannot be told from one amount said twice, so it is one.
    pay: dict[str, set[Decimal | None]] = field(default_factory=dict)
    names: dict[str, set[str]] = field(default_factory=dict)  # a lobbyist's spellings
    staff: set[tuple[str, Decimal | None]] = field(default_factory=set)
    sums: dict[str, Decimal | None] = field(default_factory=dict)
    items: set[tuple[str, Decimal]] = field(default_factory=set)  # the source's id, the amount
    written: set[str] = field(default_factory=set)

    @property
    def key(self) -> Key:
        return (self.dataset.id, spelled(self.client), self.start, self.end)

    def pays(self, lobbyist: str, amount: int | str | None) -> None:
        self.names.setdefault(spelled(lobbyist), set()).add(lobbyist)
        self.pay.setdefault(spelled(lobbyist), set()).add(money(amount))

    def expenses(self) -> Decimal | None:
        """None when the report states none. An expense a lobbyist paid and was paid back for is in,
        as in the Commission's totals: the pay does not hold it. The column that adds those up a
        second time is never read."""
        return added([*self.sums.values(), *(amount for _, amount in self.items)])

    def canonical(self) -> str:
        """The same for the same report, whatever order its groups came in."""
        parts = [
            self.key, self.number, sorted(self.beneficial),
            sorted((min(self.names[k]), sorted(map(str, paid))) for k, paid in self.pay.items()),
            sorted((who, str(paid)) for who, paid in self.staff), sorted(self.sums.items()),
            self.expenses(), sorted(self.written),
        ]  # fmt: skip
        return json.dumps(parts, default=str)


def filings(
    dataset: Dataset, heads: Sequence[tuple[Row, int]], count: Callable[[str], None]
) -> dict[int, Filing]:
    """Reports by id from their heading groups. Every group of a report repeats its pay and
    expenses, so each figure is held once by whom it was paid to, and never added per group."""
    out: dict[int, Filing] = {}
    skipped = set()
    for row, raw_id in heads:
        number = int(row[ID])
        when = period(row.get("reporting_year"), row.get("reporting_period"))
        client = text(row.get(dataset.client))
        if when is None or not client:
            skipped.add(number)
            continue
        one = out.setdefault(number, Filing(number, *when, client, raw_id, dataset))
        if (one.start, one.end, one.client) != (*when, client):
            raise SourceError(f"{dataset.id}: report {number} has two clients or periods")
        if dataset.beneficial:
            names = text(row.get(dataset.beneficial)).split(";")
            one.beneficial |= {n.strip() for n in names if n.strip()}
        lobbyist = text(row.get(dataset.lobbyist))
        if lobbyist:
            one.pays(lobbyist, row.get(dataset.pay))
        if dataset.staff and dataset.staff_pay and text(row.get(dataset.staff)):
            one.staff.add((_who(text(row[dataset.staff])), money(row.get(dataset.staff_pay))))
        for column in dataset.sums:
            amount = money(row.get(column))
            if one.sums.setdefault(column, amount) != amount:
                raise SourceError(f"{dataset.id}: report {number} has two amounts of {column}")
    for _ in skipped:
        count("reports_without_client_or_period")
    return out


FORMS = frozenset(
    "THE INC INCORPORATED LLC LP LLP PLLC PC LTD LIMITED CO COMPANY CORP CORPORATION".split()
)


def spelled(name: str) -> str:
    """A name's letters and digits: "Acme, L.L.C." and "ACME LLC" are one name."""
    return re.sub(r"[^A-Z0-9]", "", name.upper().replace("&", " AND ")) or name.upper()


def bare(name: str) -> str:
    """A name without its legal form and "the"."""
    words = re.sub(r"[^A-Z0-9 ]", "", name.upper().replace("&", " AND ")).split()
    return "".join(w for w in words if w not in FORMS) or spelled(name)


def newest(found: Sequence[Filing]) -> list[Filing]:
    """An amendment is a whole new report with a higher id: the last one for a client and period
    stands for it. A client may write its name another way the second time. When only the legal form
    differs it may be another company, so the two are one client only when some version of each pays
    the same lobbyist the same. Every version counts for that, also one replaced since."""
    last: dict[Key, Filing] = {}
    same: dict[Key, Key] = {}  # to another name of the same client, and at the end to itself
    pays: dict[tuple[str, date, date, str, str, Decimal], Key] = {}

    def client(key: Key) -> Key:
        while same[key] != key:
            key = same[key]
        return key

    for one in found:
        same.setdefault(one.key, one.key)
        if one.key not in last or one.number > last[one.key].number:
            last[one.key] = one
        for lobbyist, amounts in one.pay.items():
            if amount := added(amounts):
                who = bare(min(one.names[lobbyist]))
                paid = (one.dataset.id, one.start, one.end, bare(one.client), who, amount)
                same[client(one.key)] = client(pays.setdefault(paid, one.key))
    stands: dict[Key, Filing] = {}
    for key, one in last.items():
        if (of := client(key)) not in stands or one.number > stands[of].number:
            stands[of] = one
    return sorted(stands.values(), key=lambda f: f.key)


def paid_through(found: Sequence[Filing]) -> set[int]:
    """The reports of lobbying firms that hire another firm for a client of theirs, when that client
    reports paying the first firm in the same months. That client's money is in its own report."""
    paid: dict[tuple[str, date], set[str]] = {}  # a lobbyist and period to the clients who pay it
    for one in found:
        for lobbyist, amounts in one.pay.items():
            if any(amounts):
                paid.setdefault((lobbyist, one.start), set()).add(spelled(one.client))
    return {
        one.number for one in found
        if ({spelled(b) for b in one.beneficial} - {spelled(one.client)})
        & paid.get((spelled(one.client), one.start), set())
    }  # fmt: skip


def reports(found: Sequence[Filing], count: Callable[[str, int], None]) -> list[Report]:
    """The stored rows of the reports that stand."""
    through = paid_through(found)
    out: list[Report] = []
    for one in found:
        named = {bill: n for n in sorted(one.written) for bill in bills(n)}
        count("bill_entries", len(one.written))
        count("bill_entries_unread", sum(1 for n in one.written if not bills(n)))
        kind = "c" if one.dataset is CLIENTS else "p"
        months = f"{one.start:%Y-%m}"

        def row(name: str, one: Filing = one, kind: str = kind, months: str = months) -> Report:
            return Report(
                f"ny:{kind}:{months}:{_who(one.client)}:{_who(name)}", _who(name), name, one.client,
                one.start, one.end, f"https://{HOST}/d/{one.dataset.id}", raw_id=one.raw_id,
            )  # fmt: skip

        rows: dict[str, Report] = {}
        own = spelled(one.client)
        for lobbyist, amounts in sorted(one.pay.items()):
            rep = rows[lobbyist] = row(min(one.names[lobbyist]))
            rep.compensation = added(amounts)
            rep.passed_through = one.number in through and lobbyist != own
        expenses = one.expenses()
        # Said of the whole report: the client's own row, unless one lobbyist is all it names.
        if expenses or one.staff or not rows or (one.written and len(rows) > 1):
            mine = rows.setdefault(own, row(one.client))
            mine.expenses = expenses
            mine.compensation = added([mine.compensation, *(paid for _, paid in one.staff)])
        said = rows[own] if own in rows else next(iter(rows.values()))
        said.bills = set(one.written)
        said.positions = [
            _Bill(session=session(one.start), type=kind_, number=n) for kind_, n in sorted(named)
        ]
        out += rows.values()
    return out


# --- the portal -------------------------------------------------------------------------------


def stamp_url(dataset: str) -> str:
    return f"https://{HOST}/api/views/metadata/v1/{dataset}.json"


def totals_url(dataset: str) -> str:
    return f"https://{HOST}/api/views/{dataset}.json"


def url(dataset: str, group: Sequence[str], where: str, also: Sequence[str] = ()) -> str:
    """`also` are named expressions: each stands under its name, and may be grouped by it."""
    named = {part.rpartition(" as ")[2] for part in also}
    params = {
        "$select": ",".join([*(g for g in group if g not in named), *also, f"count(*) as {ROWS}"]),
        "$where": where,
        "$group": ",".join(group),
        "$order": ",".join(group),
        "$limit": str(PAGE),
    }
    return f"https://{HOST}/resource/{dataset}.json?{urlencode(params)}"


def within(low: int, high: int, more: str = "") -> str:
    return f"{ID} between {low} and {high}" + (f" and {more}" if more else "")


def chunks(sizes: dict[int, int]) -> Iterator[list[int]]:
    """Report ids in order, cut so that no query stands on too many source rows, and that the ids in
    one are of one length: an expense's id is found by its place after the report's."""
    part: list[int] = []
    rows = 0
    for number, size in sorted(sizes.items()):
        full = rows + size > CHUNK_ROWS or len(part) >= CHUNK_REPORTS
        if part and (full or len(str(number)) != len(str(part[0]))):
            yield part
            part, rows = [], 0
        part.append(number)
        rows += size
    if part:
        yield part


class Size(NamedTuple):
    """Source rows: all, those with an itemized expense, and those that name a state bill."""

    rows: int
    items: int
    bills: int


def tally(rows: Sequence[tuple[Row, int]]) -> dict[int, int]:
    """The source rows behind each report's groups."""
    out: dict[int, int] = {}
    for row, _ in rows:
        out[int(row[ID])] = out.get(int(row[ID]), 0) + int(row[ROWS])
    return out


def entries(dataset: Dataset, row: Row) -> set[str]:
    """The source's own ids of the expenses in one group: the only one, or the first and the last of
    several alike. More than two alike count as two, never more than there are."""
    if dataset.entry_after is not None:
        got = {str(row.get("entry") or "").strip("-")}
    else:
        parts = [str(row.get(k) or "").split("-") for k in ("first_id", "last_id")]
        got = {p[dataset.entry_at] if len(p) > dataset.entry_at else "" for p in parts}
    if not all(re.fullmatch(r"\d{13}", entry) for entry in got):
        raise SourceError(f"{dataset.id}: report {row[ID]} has an expense id of another form")
    return got


@dataclass(frozen=True)
class Range:
    """Report ids from `low` to `high`; `ids` are the ones that exist, when they are known."""

    low: int
    high: int
    ids: Sequence[int] | None = None

    def halves(self) -> list[Range]:
        """Two ranges with half the reports each, or none for one report."""
        if self.low == self.high or (self.ids is not None and len(self.ids) < 2):
            return []
        if self.ids is None:
            middle = (self.low + self.high) // 2
            return [Range(self.low, middle), Range(middle + 1, self.high)]
        half = len(self.ids) // 2
        middle = self.ids[half - 1]
        return [
            Range(self.low, middle, self.ids[:half]),
            Range(middle + 1, self.high, self.ids[half:]),
        ]


class Portal:
    """Grouped queries over ranges of report ids."""

    def __init__(self, fetch: Fetcher, only: Mapping[str, str], span: int) -> None:
        self.fetch, self.only, self.span = fetch, only, span
        self.failures = 0
        self.afresh = False  # use no stored page
        self.since: dict[str, datetime] = {}  # when each dataset last changed

    def stamp(self, dataset: Dataset) -> str:
        """When the dataset's rows last changed: 2 kB, the only request of an ordinary day."""
        for left in (2, 1, 0):
            try:
                said = json.loads(self.fetch.get(stamp_url(dataset.id)).body)
                when = str(said["dataUpdatedAt"])
                self.since[dataset.id] = datetime.fromisoformat(when) + SETTLED
                return when
            except (*FAILURES, KeyError, TypeError) as err:
                self.refused(err)
                if not left:
                    raise SourceError(
                        f"{dataset.id}: the portal does not say when its rows changed: {err}"
                    ) from err
        raise AssertionError

    @staticmethod
    def refused(err: Exception) -> None:
        """A 401, 403 or 429 is an answer, not a failure: it is never asked again."""
        if _REFUSED.search(str(err)):
            raise Refused(f"the portal refuses: {err}") from err

    def stated(self, dataset: Dataset) -> Size:
        """What the portal itself says the dataset holds: 100 kB, asked once in a whole reading."""
        for left in (2, 1, 0):
            try:
                said = json.loads(self.fetch.get(totals_url(dataset.id)).body)
                of = {
                    c["fieldName"]: c["cachedContents"]
                    for c in said["columns"]
                    if "cachedContents" in c
                }
                (named,) = [
                    t["count"] for t in of[dataset.focus]["top"] if t["item"] == "State Bill"
                ]
                return Size(int(of[ID]["count"]), int(of[dataset.item[0]]["non_null"]), int(named))
            except (*FAILURES, KeyError, TypeError) as err:
                self.refused(err)
                if not left:
                    raise SourceError(
                        f"{dataset.id}: the portal does not state its totals: {err}"
                    ) from err
        raise AssertionError

    def kept(self, asked: str) -> RawObject | None:
        """The answer an earlier run stored since the dataset last changed. A whole reading takes
        one to three hours, so a run that was stopped is carried on, not begun again."""
        dataset = next((d.id for d in DATASETS if f"/{d.id}.json" in asked), "")
        if self.afresh or dataset not in self.since:
            return None
        cur = self.fetch.conn.cursor()
        cur.execute(
            "select id, sha256, object_key from ingest.raw_objects where url = %s"
            " and http_status = 200 and fetched_at > %s order by fetched_at desc limit 1",
            (asked, self.since[dataset]),
        )
        row = cur.fetchone()
        self.fetch.conn.commit()
        found = (int(row[0]), bytes(row[1]), str(row[2])) if row else None
        return raw_from_row(self.fetch.store, asked, found)

    def rows(self, asked: str, times: int) -> list[tuple[Row, int]] | None:
        """One query's rows, each with the raw object that holds it; None when the portal left it
        unanswered `times` times."""
        kept = self.kept(asked)
        if kept is not None:
            body, rows = kept.payload, None
            try:
                rows = json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)
            except (ValueError, OSError, EOFError, zlib.error):  # an error page: ask again
                self.fetch.run.counts["answers_unreadable"] += 1
            if isinstance(rows, list):
                self.fetch.run.counts["answers_kept"] += 1
                return [(row, kept.id) for row in rows]
        for _ in range(times):
            try:
                got = self.fetch.get(asked)
                rows = json.loads(got.body)
                if not isinstance(rows, list):
                    raise SourceError(f"not a row list: {str(rows)[:200]}")
                self.failures = 0
                return [(row, got.raw_id) for row in rows]
            except FAILURES as err:
                self.refused(err)
                self.failures += 1
                self.fetch.run.counts["queries_repeated"] += 1
                if self.failures > MAX_FAILURES:
                    raise SourceError(
                        f"{self.failures} queries in a row unanswered: {err}"
                    ) from err
        return None

    def ask(
        self, dataset: Dataset, group: Sequence[str], low: int, high: int, more: str = "",
        ids: Sequence[int] | None = None, also: Sequence[str] = (),
    ) -> list[tuple[Row, int]]:  # fmt: skip
        """The groups of a range of reports, each with the raw object that holds it."""
        limits = " and ".join(part for part in (more, self.only.get(dataset.id)) if part)

        def asked(part: Range) -> str:
            return url(dataset.id, group, within(part.low, part.high, limits), also)

        def split(part: Range) -> bool:
            """Whether an earlier run had to halve this range and stored the first part of it."""
            if self.kept(asked(part)) is not None:
                return False
            first = part.halves()[:1]
            return any(self.kept(asked(half)) is not None or split(half) for half in first)

        def answer(part: Range) -> list[tuple[Row, int]]:
            halves = part.halves()
            if not (halves and split(part)):
                rows = self.rows(asked(part), 2 if halves else LONE_TIMES)
                if rows is not None and len(rows) < PAGE:
                    return rows
            # Unanswered, or full, so that there may be more.
            if not halves:
                raise SourceError(f"{dataset.id}: report {part.low} cannot be read")
            return [row for half in halves for row in answer(half)]

        return answer(Range(low, high, ids))

    @contextmanager
    def anew(self) -> Iterator[None]:
        """Asks the portal, whatever is stored."""
        before, self.afresh = self.afresh, True
        try:
            yield
        finally:
            self.afresh = before

    def whole(
        self, dataset: Dataset, ids: Sequence[int], expected: Mapping[int, int],
        ask: Callable[[], list[tuple[Row, int]]],
    ) -> list[tuple[Row, int]]:  # fmt: skip
        """The groups `ask` gives, when they stand for exactly the source rows counted for each
        report. A short answer is asked for once more and then refused."""
        want = {i: expected[i] for i in ids if expected[i]}
        if not want:
            return []
        got = ask()
        if tally(got) != want:
            self.count("answers_short")
            with self.anew():
                got = ask()
        if tally(got) != want:
            raise Torn(
                f"{dataset.id}: reports {ids[0]} to {ids[-1]} do not add up to their rows: the"
                " dataset changed while it was read, or an answer was cut short"
            )
        return got

    def sizes(self, dataset: Dataset) -> dict[int, Size]:
        """Every report id with its numbers of source rows, which add up to what the portal states
        for the dataset. A count of the whole table is a scan the portal does not finish."""
        stated = self.stated(dataset)
        out = self.counted(dataset)
        if self.total(out) != stated:
            self.count("answers_short")
            with self.anew():
                out = self.counted(dataset)
        if self.total(out) != stated:
            raise SourceError(
                f"{dataset.id}: the reports hold {tuple(self.total(out))} rows, expenses and bills,"
                f" and the portal states {tuple(stated)}"
            )
        self.fetch.run.counts["source_reports"] += len(out)
        self.fetch.run.counts["source_rows"] += stated.rows
        return out

    @staticmethod
    def total(sizes: Mapping[int, Size]) -> Size:
        return Size(*(sum(s[n] for s in sizes.values()) for n in range(3)))

    def counted(self, dataset: Dataset) -> dict[int, Size]:
        params = {"$select": f"min({ID}) as low,max({ID}) as high"}
        if dataset.id in self.only:
            params["$where"] = self.only[dataset.id]
        ends = self.rows(f"https://{HOST}/resource/{dataset.id}.json?{urlencode(params)}", 5)
        if not ends or "low" not in ends[0][0]:
            raise SourceError(f"{dataset.id}: the portal gives no reports")
        low, high = int(ends[0][0]["low"]), int(ends[0][0]["high"])
        also = (
            f"count({dataset.item[0]}) as item_rows",
            f"sum(case({dataset.focus}='State Bill',1,true,0)) as bill_rows",
        )
        out: dict[int, Size] = {}
        for at in range(low, high + 1, self.span):
            top = min(at + self.span - 1, high)
            for row, _ in self.ask(dataset, [ID], at, top, also=also):
                out[int(row[ID])] = Size(
                    int(row[ROWS]), int(row["item_rows"]), int(row["bill_rows"])
                )
        return out

    def headings(
        self, dataset: Dataset, ids: Sequence[int], sizes: Mapping[int, int]
    ) -> list[tuple[Row, int]]:
        """The headings of a range. Nine columns of one very large report do not answer in time and
        two do, so such a report is asked for in parts, each standing for all its rows."""

        def part(*columns: str) -> list[tuple[Row, int]]:
            return self.whole(
                dataset, ids, sizes,
                lambda: self.ask(dataset, [ID, *columns], ids[0], ids[-1], "", ids),
            )  # fmt: skip

        if len(ids) > 1 or sizes[ids[0]] <= CHUNK_ROWS:
            return part(*dataset.head[1:])
        once: Row = {}
        facts = [["reporting_year", "reporting_period", dataset.client], [*dataset.sums]]
        if dataset.beneficial:
            facts.append([dataset.beneficial])
        for columns in facts:
            got = part(*columns)
            if len(got) != 1:
                raise SourceError(f"{dataset.id}: report {ids[0]} says {columns} in two ways")
            once |= got[0][0]
        paid = part(dataset.lobbyist, dataset.pay)
        out = [({**once, **row}, raw_id) for row, raw_id in paid]
        if dataset.staff and dataset.staff_pay:
            staff = part(dataset.staff, dataset.staff_pay)
            out += [({**once, **row, ROWS: "0"}, raw_id) for row, raw_id in staff]
        return out

    def items(self, dataset: Dataset, ids: Sequence[int]) -> list[tuple[Row, int]]:
        """The itemized expenses. The client reports' are grouped by the expense's own id."""
        group = [ID, *dataset.item, *([dataset.repaid] if dataset.repaid else [])]
        also: tuple[str, ...] = ("min(unique_id) as first_id", "max(unique_id) as last_id")
        if dataset.entry_after is not None:
            at = len(str(ids[0])) + dataset.entry_after
            also = (f"substring(unique_id,{at},15) as entry",)
            group.append("entry")
        there = f"{dataset.item[0]} is not null"
        return self.ask(dataset, group, ids[0], ids[-1], there, ids, also)

    def read(self, dataset: Dataset) -> list[Filing]:
        out: list[Filing] = []
        sizes = self.sizes(dataset)
        rows, items, named = ({i: s[n] for i, s in sizes.items()} for n in range(3))
        for ids in chunks(rows):
            found = filings(dataset, self.headings(dataset, ids, rows), self.count)
            for row, _ in self.whole(dataset, ids, items, partial(self.items, dataset, ids)):
                if one := found.get(int(row[ID])):
                    alike = entries(dataset, row)
                    if len(alike) > 1:
                        self.count("expenses_alike")
                    if text(row.get(dataset.repaid or "")) == "Yes":
                        self.count("expenses_paid_back")
                    if (amount := money(row[dataset.item[0]])) is not None:
                        one.items |= {(entry, amount) for entry in alike}
            bills_of = partial(
                self.ask, dataset, [ID, dataset.number], ids[0], ids[-1],
                f"{dataset.focus} = 'State Bill'", ids,
            )  # fmt: skip
            for row, _ in self.whole(dataset, ids, named, bills_of):
                words = text(row.get(dataset.number))
                if words and int(row[ID]) in found:
                    found[int(row[ID])].written.add(words)
            out += found.values()
        return out

    def count(self, name: str) -> None:
        self.fetch.run.counts[name] += 1


@contextmanager
def one_refusal(client: Any) -> Iterator[None]:
    """A 429 that names no wait ends the run. The shared client would ask three times more."""
    before = getattr(client, "asks_after_429", None)
    if before is not None:
        client.asks_after_429 = False
    try:
        yield
    finally:
        if before is not None:
            client.asks_after_429 = before


@dataclass
class NewYork:
    abbr: str = "ny"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:ny/government"
    source: str = "ny-coelig-lobby"
    span: int = SPAN
    only: dict[str, str] = field(default_factory=dict)  # by dataset, for recording fixtures
    # One run's reading, shared by its years: (run id, stamp, reports by year or the failure).
    _read: tuple[int, str, dict[int, list[Filing]] | SourceError | None] | None = None

    def slices(self, floor: int, today: date) -> list[str]:
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def filing(self, source_key: str) -> str:
        """One client's report to one dataset for one period: the key without the lobbyist."""
        return source_key.rpartition(":")[0]

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        portal = Portal(fetch, self.only, self.span)
        if self._read is None or self._read[0] != fetch.run.id:
            try:
                with one_refusal(fetch.client):
                    self._read = (fetch.run.id, self._stamp(portal), None)
            except Exception as err:  # noqa: BLE001 - of any kind: no year asks again
                self._read = (fetch.run.id, "", SourceError(f"{type(err).__name__}: {err}"))
        run, stamp, years = self._read
        # Under "modified", which the shared layer clears before it changes a row of the slice: a
        # stopped load reads again.
        if last.get("modified") == stamp and "digest" in last:
            fetch.unchanged = True  # the same rows, so it lacks the same reports (decision 0908)
            return None
        if years is None:
            try:
                with one_refusal(fetch.client):
                    years = self._all(portal, stamp)
            except Exception as err:  # noqa: BLE001 - of any kind: no year reads it again
                years = SourceError(f"{type(err).__name__}: {err}")
            self._read = (run, stamp, years)
        if isinstance(years, SourceError):
            raise years
        found = years.get(int(slice_id), [])
        return Slice(
            digest_of(VERSION, *(one.canonical() for one in found)),
            {"modified": stamp},
            lambda: reports(found, lambda name, n: fetch.run.counts.update({name: n})),
        )

    def _stamp(self, portal: Portal) -> str:
        return " ".join([VERSION, *(portal.stamp(d) for d in DATASETS)])

    def _all(self, portal: Portal, stamp: str) -> dict[int, list[Filing]]:
        """Every report that stands, by year. A year with none has no entry."""
        client = portal.fetch.client
        before = getattr(client, "timeout", None)
        if before is not None:
            client.timeout = min(before, TIMEOUT)  # type: ignore[attr-defined]
        try:
            try:
                found = [one for dataset in DATASETS for one in portal.read(dataset)]
            except Torn:
                if not portal.fetch.run.counts["answers_kept"]:
                    raise
                # A stored page may be the wrong one, and would be so on every later day.
                portal.afresh = True
                found = [one for dataset in DATASETS for one in portal.read(dataset)]
            if self._stamp(portal) != stamp:
                raise SourceError("the portal rewrote a dataset while it was read")
        finally:
            if before is not None:
                client.timeout = before  # type: ignore[attr-defined]
        out: dict[int, list[Filing]] = {}
        for one in newest(found):
            out.setdefault(one.start.year, []).append(one)
        return out
