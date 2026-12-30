"""Ohio Joint Legislative Ethics Committee (JLEC) lobbying reports (K-1005, decision 0887).

Employers and their legislative agents report three times a year and name the bills they lobbied.
The legislative bill search, asked for one reporting period with no other filter, answers all of
it as one CSV: a row per employer, agent and bill, with the agent left empty on the employer's own
report. A report row here is one employer, agent and period. The source gives no pay, and its
itemized gifts and meals are not loaded, so no row has an amount. No bill has a stated position.

A report's content is its bills, so a year is first loaded when core holds a bill of the General
Assembly that sat in it. The periods are the ones the search form lists, so no period or year is
written here."""

from __future__ import annotations

import csv
import hashlib
import html
import io
import re
from dataclasses import dataclass, field
from datetime import date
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

HOST = "https://www2.jlec-olig.state.oh.us"
SEARCH = f"{HOST}/olac/Reports/DecisionSearches/Legislative"
EXPORT = f"{HOST}/olac/Reports/DecisionSearches/LegislativeCsvExport"
VERSION = "oh-2"
COLUMNS = ("Rep. Period", "Employer", "Agent F Name", "Agent L Name", "Bill")
UNREAD_MAX = 25  # lines that may be unreadable before the whole file is refused
MONTHS = {m: n for n, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1
)}  # fmt: skip
# Bills and resolutions. A joint committee's rule review (JC), a Controlling Board item (CB) and a
# nomination (NM) are listed in the same column and are not legislation.
_KINDS = "HB|SB|HR|SR|HJR|SJR|HCR|SCR"
_BILL = re.compile(rf"^\s*({_KINDS})\s+0*(\d+)\b")
_NOT_A_BILL = re.compile(rf"^\s*(?!(?:{_KINDS})\b)[A-Z]{{2,4}}\s+\S")
_LABEL = re.compile(r"^(\w{3})-(\w{3})(\d\d)$")


@dataclass(frozen=True)
class Period:
    value: str  # the form's own id
    label: str  # 'May-Aug26', as every row of the export says it
    start: date
    end: date


def periods(page: str) -> list[Period]:
    """The reporting periods the search form offers."""
    select = re.search(r'<select[^>]*name="StartingPeriodId"[^>]*>(.*?)</select>', page, re.S)
    out = []
    for value, words in re.findall(
        r'<option value="(\d+)"[^>]*>([^<]*)', select[1] if select else ""
    ):
        label = html.unescape(words).strip()
        found = _LABEL.match(label)
        if not found or found[1] not in MONTHS or found[2] not in MONTHS:
            raise SourceError(f"a reporting period that cannot be read: {label!r}")
        year = 2000 + int(found[3])
        last = MONTHS[found[2]]
        end = date.fromordinal(date(year + last // 12, last % 12 + 1, 1).toordinal() - 1)
        out.append(Period(value, label, date(year, MONTHS[found[1]], 1), end))
    if not out:
        raise SourceError("no reporting periods on the bill search page")
    return out


def export_url(period: Period) -> str:
    return f"{EXPORT}?StartingPeriodId={period.value}&EndingPeriodId={period.value}"


def rows(body: bytes, period: Period) -> tuple[list[dict[str, str]], int]:
    """One period's rows by header name, and how many lines could not be read: of another width,
    with no employer, or with neither a bill nor another item this column is known to hold."""
    text = body.decode("utf-8-sig", "replace")
    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        header = next(reader, [])
        if missing := [c for c in COLUMNS if c not in header]:
            raise SourceError(f"{period.label}: no column {', '.join(missing)}")
        if not text.endswith("\n"):
            raise SourceError(f"{period.label}: the file is cut")
        out, unread = [], 0
        for cells in reader:
            if len(cells) != len(header):
                unread += 1
                continue
            row = dict(zip(header, cells, strict=True))
            if row["Rep. Period"] != period.label:
                raise SourceError(f"{period.label}: a row of {row['Rep. Period']!r}")
            if not row["Employer"].strip() or not (
                _BILL.match(row["Bill"]) or _NOT_A_BILL.match(row["Bill"])
            ):
                unread += 1
                continue
            out.append(row)
    except csv.Error as err:
        raise SourceError(f"{period.label}: {err}") from err
    if unread > UNREAD_MAX:
        raise SourceError(f"{period.label}: {unread} lines cannot be read")
    return out, unread


def _text(value: str) -> str:
    return " ".join(value.split())


def _id(name: str) -> str:
    return hashlib.sha256(name.casefold().encode()).hexdigest()[:16]


@dataclass
class Ohio:
    abbr: str = "oh"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:oh/government"
    source: str = "oh-jlec-lobby"
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _periods: tuple[int, list[Period]] | None = field(default=None)
    _today: date = field(default_factory=date.today)

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _offered(self, fetch: Fetcher) -> list[Period]:
        if self._periods is None or self._periods[0] != fetch.run.id:
            page = fetch.get(SEARCH).body.decode("utf-8", "replace")
            self._periods = (fetch.run.id, periods(page))
        return self._periods[1]

    def _session(self, year: int, fetch: Fetcher) -> tuple[str, bool]:
        """The General Assembly that sat in a year, as core.sessions names it, and whether core
        holds a bill of it."""
        cur = fetch.conn.cursor()
        cur.execute(
            "select s.identifier, exists (select 1 from core.bills b where b.session_id = s.id)"
            " from core.sessions s where s.jurisdiction_id = %s and s.parent_id is null"
            " and s.kind <> 'special' and extract(year from s.start_date) <= %s"
            " and extract(year from coalesce(s.end_date, s.start_date + interval '1 year')) >= %s"
            " order by s.start_date desc limit 1",
            (self.jurisdiction, year, year),
        )
        found = cur.fetchone()
        fetch.conn.commit()
        return (str(found[0]), bool(found[1])) if found else ("", False)

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        session, has_bills = self._session(year, fetch)
        # Only a year never loaded waits for its bills: a stored one is read and kept as any other.
        if not last and not has_bills:
            fetch.run.counts["years_without_bills"] += 1
            return None
        before: dict[str, int] = last.get("rows", {})
        offered = sorted(
            (p for p in self._offered(fetch) if p.start.year == year), key=lambda p: p.start
        )
        inventory.check_offered(slice_id, before, [p.label for p in offered], self.allow_loss)
        if not offered:
            return None
        pages = [(p, fetch.get(export_url(p))) for p in offered]
        digest = digest_of(VERSION, session, *(page.body for _, page in pages))
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        return self._changed(slice_id, session, digest, pages, before, fetch)

    def _changed(
        self, slice_id: str, session: str, digest: str, pages: list[tuple[Period, Fetched]],
        before: dict[str, int], fetch: Fetcher,
    ) -> Slice:  # fmt: skip
        read = [(p, *rows(page.body, p), page.raw_id) for p, page in pages]
        counted = {p.label: len(found) for p, found, _, _ in read}
        inventory.check_rows(
            slice_id, before, {p.label: len(f) + n for p, f, n, _ in read}, self.allow_loss
        )
        # An unreadable line does not say whose report it is of, so a period that has one gives no
        # report: its stored ones stay whole, bills too. A first load takes what can be read.
        damaged = [p for p, _, unread, _ in read if unread and before.get(p.label)]
        for period in damaged:
            counted[period.label] = before[period.label]
            fetch.run.counts["periods_kept"] += 1
        fetch.run.counts["lines_unread"] += sum(unread for _, _, unread, _ in read)
        used = [(p, found, raw_id) for p, found, _, raw_id in read if p not in damaged]
        if damaged and not any(found for _, found, _ in used):
            raise SourceError(f"{slice_id}: lines that cannot be read; the stored rows stay")
        return Slice(
            digest,
            inventory.entry(counted, self.period(slice_id)[1], self._today),
            lambda: self._build(int(slice_id), session, used),
            inventory.keeping(f"oh:{p.start.year}:{p.start.month:02d}:" for p in damaged),
        )

    def _build(
        self, year: int, session: str, got: list[tuple[Period, list[dict[str, str]], int]]
    ) -> list[Report]:
        out: dict[str, Report] = {}
        named: dict[str, dict[tuple[str, int], str]] = {}
        for period, found, raw_id in got:
            for row in found:
                employer = _text(row["Employer"])
                agent = _text(f"{row['Agent F Name']} {row['Agent L Name']}")
                who = _id(agent) if agent else "own"
                key = f"oh:{year}:{period.start.month:02d}:{_id(employer)}:{who}"
                if key not in out:
                    out[key] = Report(
                        key, f"a-{who}" if agent else f"e-{_id(employer)}", agent or employer,
                        employer, period.start, period.end, SEARCH, raw_id=raw_id,
                    )  # fmt: skip
                bill = _BILL.match(row["Bill"])
                if bill:
                    named.setdefault(key, {})[bill[1], int(bill[2])] = f"{bill[1]} {int(bill[2])}"
        for key, bills in named.items():
            out[key].bills = set(bills.values())
            if session:
                out[key].positions = [
                    {"session": session, "type": kind, "number": number} for kind, number in bills
                ]
        return list(out.values())
