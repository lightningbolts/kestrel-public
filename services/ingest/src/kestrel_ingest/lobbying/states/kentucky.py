"""Kentucky Legislative Ethics Commission (KLEC) lobbying reports (K-1099, decision 0948).

Legislative agents and their employers report each month from January to April, then for May to
August and September to December. The Commission publishes, for this year and the one before:

- `LAComp.txt`: what each agent reports being paid by each employer.
- `EmpExp2015.txt`: each employer's own report: advertising, receptions and meals, other expenses,
  what it paid its agents, and the total.
- `lecbills<year>.rtf`: what each employer says it lobbied, bills included.

Pay is one figure reported from both sides, so it is taken from the agents' file only (exact, and
per agent) and the employer's row holds its other three columns. A row is an agent, employer and
period, or an employer and period. The two files check each other: an employer's pay column is its
agents' pay rounded to dollars, so a file that was cut or half written does not add up and the year
is refused. No year or period is written here."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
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

HOST = "https://klec.ky.gov"
FILES = f"{HOST}/Reports/Reports"
PAGE = f"{HOST}/Reports/Pages/Employers-and-Legislative-Agents.aspx"
VERSION = "ky-2"
COSTS_FILE = "EmpExp2015"  # the Commission's own name for the employers' file, every year
SUFFIXES = ("", "Prior")  # this year's files and last year's; the rows say which year each is
COMP_HEADER = "Legislative Agent;Report Period;Employer;Compensation"
MISMATCH = Decimal("0.005")  # how far the two files' pay may differ, as a part of the pay
MISMATCH_MIN = Decimal(100)
ROUNDING = Decimal("0.50")  # what rounding one payment to dollars can move
# Each reporting period's first and last month; it runs from the 1st to a month's end.
PERIODS = {1: 1, 2: 2, 3: 3, 4: 4, 5: 8, 9: 12}
LIST_SHRINK = 0.05  # the part of a list that may go between two reads, however short the list
BILLS_UNMATCHED = 0.02  # the part of the bill records that may name no employer report

_PERIOD = r"(\d\d/\d\d/\d{4})\s+(?:-\s+|to\s+)?(\d\d/\d\d/\d{4})"
_PAY = re.compile(r"^\$(-?[\d,]*\d\.\d\d)$")
_COST = re.compile(r"^-?[\d,]*\d\.\d\d$")
# One positioned piece of text in the bills RTF, as the Commission's report writer puts it.
_FRAME = re.compile(
    r"\\pvpg\\posy(\d+)\\phpg\\posx(\d+)(?:\\absw\d+\\absh\d+|\\wraparound\\dxfrtext0\\tx0"
    r"|\\absw\d+\\dxfrtext0\\tx0)\r?\n\{\\f\d\\fs\d+(?:\\b)?\\cf1\r?\n(.*?)\}\r?\n",
    re.S,
)
_NAME_X, _PERIOD_X, _TEXT_X = 720, 734, 5459
_HEADINGS_END, _FOOTER_START = 2300, 14000
_KINDS = "HB|SB|HR|SR|HJR|SJR|HCR|SCR"
_TYPE = rf"(?i:(?:{_KINDS})s?|H\.\s?B\.|S\.\s?B\.|House Bills?|Senate Bills?)"
_NUMBER = r"\d{1,4}(?![A-Za-z0-9]|\.\d|,\d{3})"
# A type and number, with the year when one is written against it: "2024 HB 1", "HB 1 of 2024", or
# Kentucky's own "RS24HB1". A bare year after a number is the next bill's when a type follows it.
_BILL = re.compile(
    rf"(?<![A-Za-z])(?:(?i:RS)\s?(\d\d)\s?|(20\d\d)\s+)?({_TYPE})\s*[:#-]?\s*({_NUMBER})"
    rf"(?:\s+(?:(?:of\s+|from\s+)\(?(20\d\d)(?![-\d])|\(?(20\d\d)(?![-\d])(?!\s*{_TYPE})))?"
)
# A further number of a list: "HB 2, 304 and 676". Only one followed by punctuation, "and", another
# bill or the end, so that "HB 2, 30 meetings" names one bill.
_NEXT = re.compile(
    rf"\s*(?:,\s*(?:and\s+|&\s*)?|and\s+|&\s*)({_NUMBER})"
    rf"(?=\s*(?:[,;.):]|and\s|&|$|(?:{_TYPE})))"
)


def _text(value: str) -> str:
    return " ".join(value.split())


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


def _day(value: str) -> date:
    return datetime.strptime(value, "%m/%d/%Y").date()


def _period(first: str, last: str, what: str) -> tuple[date, date]:
    """The two days as one of Kentucky's six reporting periods."""
    start, end = _day(first), _day(last)
    month = PERIODS.get(start.month)
    if (
        month is None
        or start.day != 1
        or (end.year, end.month) != (start.year, month)
        or (end + timedelta(days=1)).day != 1
    ):
        raise SourceError(f"{what}: {first} to {last} is not a reporting period")
    return start, end


def _money(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


@dataclass(frozen=True)
class Pay:
    agent: str
    employer: str
    start: date
    end: date
    amount: Decimal


@dataclass(frozen=True)
class Costs:
    employer: str
    start: date
    end: date
    expenses: Decimal  # advertising, receptions and meals, and other expenses
    pay: Decimal  # what the employer says it paid its agents


def _lines(body: bytes, what: str) -> list[str]:
    text = body.decode("cp1252", "replace")
    if not text.endswith("\n"):
        raise SourceError(f"{what}: the file is cut")
    return text.splitlines()


def pay_rows(body: bytes, what: str = "LAComp") -> list[Pay]:
    """The agents' file. Its pages repeat the column line, and the last row of a page whose
    employer's name is too long for its column ends on the line after the next column line. The
    name is broken where the column ends, after a space or not, so the two parts are joined as
    they stand."""
    lines = _lines(body, what)
    if len(lines) < 3 or lines[0] != "Legislative Agent Compensation" or lines[2] != COMP_HEADER:
        raise SourceError(f"{what}: not the list of agents' compensation")
    found: list[list[str]] = []
    after_header = False
    for number, line in enumerate(lines[3:], 4):
        if line == COMP_HEADER:
            after_header = True
            continue
        cells = line.split(";")
        if len(cells) == 4:
            found.append(cells)
        elif len(cells) == 1 and after_header and found and line.strip():
            found[-1][2] += line
        else:
            raise SourceError(f"{what}: line {number} cannot be read")
        after_header = False
    out = []
    for agent, period, employer, amount in found:
        days = re.fullmatch(_PERIOD, period.strip())
        pay = _PAY.match(amount.strip())
        if not (days and pay and _text(agent) and _text(employer)):
            raise SourceError(f"{what}: a row cannot be read: {_text(agent)}; {period}")
        start, end = _period(days[1], days[2], what)
        out.append(Pay(_text(agent), _text(employer), start, end, _money(pay[1])))
    return out


def cost_rows(body: bytes, what: str = "EmpExp") -> list[Costs]:
    """The employers' file: no heading; employer, period, advertising, receptions and meals, other
    expenses, agents' pay, total."""
    out = []
    for number, line in enumerate(_lines(body, what), 1):
        cells = [c.strip() for c in line.split(";")]
        days = re.fullmatch(_PERIOD, cells[1]) if len(cells) == 7 else None
        if not (days and _text(cells[0]) and all(_COST.match(c) for c in cells[2:])):
            raise SourceError(f"{what}: line {number} cannot be read")
        ae, rme, other, pay, total = (_money(c) for c in cells[2:])
        if ae + rme + other + pay != total:  # a moved column does not add up to the total
            raise SourceError(f"{what}: line {number} does not add up to its total")
        out.append(Costs(_text(cells[0]), *_period(days[1], days[2], what), ae + rme + other, pay))
    if not out:
        raise SourceError(f"{what}: no rows")
    return out


def bill_text(body: bytes, what: str = "lecbills") -> dict[tuple[str, date], str]:
    """What each employer says it lobbied in each period, by (employer, first day). A page holds
    positioned text: an employer's name in bold, then each period beside the first line of its
    words. Words above a page's first period carry on from the page before."""
    rtf = body.decode("cp1252", "replace")
    # The report writer closes every file so; a file cut after a page's last frame does not.
    if not rtf.startswith("{\\rtf1") or not rtf.rstrip().endswith("\\par\\pard\\sect\\sectd}"):
        raise SourceError(f"{what}: not a whole RTF file")
    pages = [p for p in rtf.split("\\sect\\sectd") if "\\posy" in p]
    if not pages or "Bills Lobbied" not in pages[0]:
        raise SourceError(f"{what}: not the list of bills lobbied")
    out: dict[tuple[str, date], list[str]] = {}
    employer, key = "", None
    for number, page in enumerate(pages, 1):
        frames = [(int(y), int(x), _text(s)) for y, x, s in _FRAME.findall(page)]
        if len(frames) != len(re.findall(r"\\cf1\r?\n", page)):
            raise SourceError(f"{what}: page {number} holds text that cannot be read")
        footer = [s for y, _, s in frames if y >= _FOOTER_START]
        if str(number) not in footer:
            raise SourceError(f"{what}: page {number} is missing or cut")
        for _, x, words in sorted(f for f in frames if _HEADINGS_END < f[0] < _FOOTER_START):
            if x == _NAME_X:
                employer = words if key or not employer else f"{employer} {words}"
                key = None
            elif x == _PERIOD_X:
                days = re.fullmatch(_PERIOD, words)
                if not days or not employer:
                    raise SourceError(f"{what}: page {number}: {words!r} is not a period")
                key = (employer, _period(days[1], days[2], what)[0])
                out.setdefault(key, [])
            elif x == _TEXT_X and key:
                out[key].append(words)
            else:
                raise SourceError(f"{what}: page {number}: text out of place")
    return {k: " ".join(v) for k, v in out.items()}


def bills_in(text: str, year: int) -> set[tuple[int, str, int]]:
    """(year, type, number) of each bill the words name. A year written against a bill is its
    session's; any other bill is of the report's year. A number with no type names nothing."""
    out: set[tuple[int, str, int]] = set()
    for found in _BILL.finditer(text):
        session, before, word, number, of_year, bare = found.groups()
        word, after = word.upper(), of_year or bare
        long = "." in word or " " in word
        kind = {"H": "HB", "S": "SB"}[word[0]] if long else word.rstrip("S")
        of = 2000 + int(session) if session else int(before or after or year)
        out.add((of, kind, int(number)))
        at = found.end()
        while not after and (more := _NEXT.match(text, at)):
            if 1900 <= int(more[1]) <= 2099:
                break
            out.add((of, kind, int(more[1])))
            at = more.end()
    return {b for b in out if b[2]}


def reconcile(pays: list[Pay], costs: list[Costs], what: str) -> None:
    """Refuse two files that do not describe the same money: one of them is cut or stale. An
    employer's pay for a period is its agents' rounded to dollars."""
    apart: dict[tuple[str, date], Decimal] = {}
    count: dict[tuple[str, date], int] = {}
    for c in costs:
        apart[c.employer, c.start] = apart.get((c.employer, c.start), Decimal(0)) + c.pay
    total = sum(apart.values(), Decimal(0))
    for p in pays:
        apart[p.employer, p.start] = apart.get((p.employer, p.start), Decimal(0)) - p.amount
        count[p.employer, p.start] = count.get((p.employer, p.start), 0) + 1
    off = sum(map(abs, apart.values()), Decimal(0))
    wrong = [k for k, gap in apart.items() if abs(gap) > ROUNDING * max(count.get(k, 0), 1)]
    if wrong or off > max(MISMATCH_MIN, total * MISMATCH):
        which = "".join(f"; {name} from {start}" for name, start in sorted(wrong)[:3])
        raise SourceError(
            f"{what}: the agents' and the employers' files differ by ${off:,.0f} of ${total:,.0f}"
            f"{which}; one may be cut or not yet written again"
        )


@dataclass
class _File:
    got: Fetched
    year: int = 0
    rows: list[Any] = field(default_factory=list)


@dataclass
class Kentucky:
    abbr: str = "ky"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:ky/government"
    source: str = "ky-klec-lobby"
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _run: int = 0
    _got: dict[str, _File] = field(default_factory=dict)  # this run's whole answers, by address
    _holds: dict[str, int] = field(default_factory=dict)  # which year each suffix is of

    def slices(self, floor: int, today: date) -> list[str]:
        # Newest first. Only two years are published; in January they can be the two before.
        return [str(y) for y in range(today.year, max(floor, today.year - 2) - 1, -1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _whole(self, url: str, fetch: Fetcher, ok: tuple[int, ...] = (200,)) -> _File:
        if url not in self._got:
            self._got[url] = _File(fetch.get(url, ok=ok))
        return self._got[url]

    def _file(self, name: str, fetch: Fetcher) -> _File:
        """A money file, parsed once a run, with the one year its rows are of."""
        url = f"{FILES}/{name}.txt"
        file = self._whole(url, fetch)
        if not file.rows:
            parse = cost_rows if name.startswith("EmpExp") else pay_rows
            rows = parse(file.got.body, name)
            years = {r.start.year for r in rows}
            if len(years) != 1:
                raise SourceError(f"{name}: rows of {len(years)} years")
            file.year, file.rows = years.pop(), rows
        return file

    def _sessions(self, fetch: Fetcher) -> dict[str, str]:
        """Each year's regular session, as core.sessions names it."""
        cur = fetch.conn.cursor()
        cur.execute(
            "select extract(year from start_date)::int, identifier from core.sessions"
            " where jurisdiction_id = %s and parent_id is null and kind <> 'special'"
            " and start_date is not null order by start_date",
            (self.jurisdiction,),
        )
        found = {str(r[0]): str(r[1]) for r in cur.fetchall()}
        fetch.conn.commit()
        return found

    def _unchanged(self, last: dict[str, Any], fetch: Fetcher) -> bool:
        """Ask each of the year's files with its validators. A changed one is kept for the read."""
        same = True
        for url, seen in last["files"].items():
            if url in self._got:
                same = False  # another year's read already has it whole
                continue
            got = fetch.get(url, etag=seen.get("etag"), last_modified=seen.get("modified"))
            if not fetch.unchanged:
                self._got[url] = _File(got)
                same = False
        fetch.unchanged = same
        return same

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        if self._run != fetch.run.id:
            self._run, self._got, self._holds = fetch.run.id, {}, {}
        year = int(slice_id)
        sessions = self._sessions(fetch)
        # A validator is believed only beside a digest: a stopped run has none and reads all again.
        if "digest" in last and last.get("files") and last.get("sessions") == sessions:
            if self._unchanged(last, fetch):
                self._holds[last["suffix"]] = year
                return None
            fetch.unchanged = False
        suffix = None
        for candidate in SUFFIXES:
            if candidate not in self._holds:
                self._holds[candidate] = self._file(f"{COSTS_FILE}{candidate}", fetch).year
            if self._holds[candidate] == year:
                suffix = candidate
                break
        if suffix is None:
            fetch.run.counts["years_not_offered"] += 1
            return None
        costs = self._file(f"{COSTS_FILE}{suffix}", fetch)
        pays = self._file(f"LAComp{suffix}", fetch)
        if costs.year != year or pays.year != year:
            raise SourceError(f"{year}: the files are of {costs.year} and {pays.year}")
        bills = self._whole(f"{FILES}/lecbills{year}.rtf", fetch, ok=(200, 404))
        before: dict[str, int] = last.get("rows", {})
        words = bill_text(bills.got.body, f"lecbills{year}") if bills.got.status == 200 else {}
        counted = {"agents": len(pays.rows), "employers": len(costs.rows), "bills": len(words)}
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        for name, now in counted.items():  # without the shared allowance of a few rows
            had = before.get(name, 0)
            if had - now > had * LIST_SHRINK and not self.allow_loss:
                raise SourceError(
                    f"{slice_id}: {name} has {now} rows and had {had}, so it may be cut; the stored"
                    " rows stay (--allow-loss applies it)"
                )
        reconcile(pays.rows, costs.rows, slice_id)
        files = {
            f"{FILES}/{name}": {
                k: v for k, v in (("etag", f.got.etag), ("modified", f.got.last_modified)) if v
            }
            for name, f in (
                (f"{COSTS_FILE}{suffix}.txt", costs),
                (f"LAComp{suffix}.txt", pays),
                (f"lecbills{year}.rtf", bills),
            )
            if bills.got.status == 200  # with no bills file yet, the year is read whole again
        }
        digest = digest_of(
            VERSION, repr(sorted(sessions.items())), costs.got.body, pays.got.body, bills.got.body
        )
        return Slice(
            digest,
            {"rows": counted, "suffix": suffix, "sessions": sessions, "files": files},
            lambda: self._build(year, sessions, costs, pays, words, fetch),
        )

    def _build(
        self, year: int, sessions: dict[str, str], costs: _File, pays: _File,
        words: dict[tuple[str, date], str], fetch: Fetcher,
    ) -> list[Report]:  # fmt: skip
        out: dict[str, Report] = {}
        for p in pays.rows:
            who = _id(p.agent)
            key = f"ky:{year}:{p.start.month:02d}:a:{who}:{_id(p.employer)}"
            if key in out:  # two lines of one agent, employer and period: both were reported
                fetch.run.counts["pay_lines_added"] += 1
                out[key].compensation = (out[key].compensation or 0) + p.amount
                continue
            out[key] = Report(
                key, f"a-{who}", p.agent, p.employer, p.start, p.end, PAGE,
                client_state_id=_id(p.employer), compensation=p.amount, raw_id=pays.got.raw_id,
            )  # fmt: skip
        own: dict[tuple[str, date], Report] = {}
        for c in costs.rows:
            who = _id(c.employer)
            key = f"ky:{year}:{c.start.month:02d}:e:{who}"
            if key in out:
                raise SourceError(f"{year}: {c.employer} has two reports for one period")
            out[key] = own[c.employer, c.start] = Report(
                key, f"e-{who}", c.employer, c.employer, c.start, c.end, PAGE,
                client_state_id=who, expenses=c.expenses, raw_id=costs.got.raw_id,
            )  # fmt: skip
        unmatched = 0
        for (employer, start), text in words.items():
            report = own.get((employer, start))
            if report is None:
                unmatched += 1
                continue
            named = sorted(bills_in(text, year))
            if not named:
                continue
            report.bills = {
                f"{kind} {number}" + (f" ({of})" if of != year else "")
                for of, kind, number in named
            }
            report.positions = [
                {"session": sessions[str(of)], "type": kind, "number": number}
                for of, kind, number in named
                if str(of) in sessions
            ]
        if unmatched > len(words) * BILLS_UNMATCHED:
            raise SourceError(f"{year}: {unmatched} of {len(words)} bill entries have no report")
        fetch.run.counts["bill_entries_without_report"] += unmatched
        return list(out.values())
