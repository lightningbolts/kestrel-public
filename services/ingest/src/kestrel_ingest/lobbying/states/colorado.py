"""Colorado Secretary of State lobbying data on data.colorado.gov (public domain, daily).

Three datasets, one slice per state fiscal year (July to June): income per client and month, the
bills each lobbyist reports with a position, and the lobbyist's own expenditures (which name no
client). A report is one lobbyist, client and month.

Pay a lobbyist reports from a lobbying firm (the firm's employee or subcontractor) is money the
firm already reports from its own clients, so it is marked `passed_through` and not counted."""

from __future__ import annotations

import calendar
import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from kestrel_ingest.lobbying.orgs import normalize_org_name
from kestrel_ingest.lobbying.states import socrata
from kestrel_ingest.lobbying.states.base import Fetcher, Report, Slice, SourceError, digest_of

HOST = "data.colorado.gov"
BILLS = "sche-yqzf"
INCOME = "dxfk-9ifj"
EXPENSES = "synw-se9p"
MONTHS = {name: number for number, name in enumerate(calendar.month_name) if number}
VERSION = "co-1"  # change when the rows built from the same pages change

WHO = ["primarylobbyistid", "lobbyistname"]
INCOME_GROUP = [*WHO, "lobbyistfirmname", "clientname", "reportmonth"]
BILL_GROUP = [*WHO, "clientname", "reportmonth", "billnumber", "position"]
EXPENSE_GROUP = [*WHO, "reportmonth"]

_BILL = re.compile(
    r"^\s*(HJR|HCR|HJM|HB|HR|HM|SJR|SCR|SJM|SB|SR|SM)\s*(\d\d)-([A-Z]?)0*(\d{1,4})\s*$"
)
_NOT_A_BILL = re.compile(r"^\s*(OTHER|RULES)", re.I)
POSITIONS = {"supporting": "support", "opposing": "oppose", "amending": "amend",
             "monitoring": "monitor"}  # fmt: skip


def position(words: str) -> str:
    """'Supporting 01/24/2025 to 06/30/2025' is support; an unknown first word is other."""
    first = words.split(maxsplit=1)
    return POSITIONS.get(first[0].lower(), "other") if first else "other"


def bill(written: str, period: date) -> dict[str, Any] | None:
    """'HB26-1158' or 'SB25-B004': the type, number and session the number states. Two digits
    are the latest year no more than one past the report's."""
    m = _BILL.match(written.upper())
    if not m:
        return None
    year = period.year - period.year % 100 + int(m[2])
    if year > period.year + 1:
        year -= 100
    return {"bill": " ".join(written.split()), "session": f"{year}{m[3] or 'A'}", "type": m[1],
            "number": int(m[4])}  # fmt: skip


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _money(value: Any) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value)).quantize(Decimal("0.01"))


def _firm_name(name: str) -> str:
    return normalize_org_name(name.split("(", 1)[0])


@dataclass
class Colorado:
    abbr: str = "co"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:co/government"
    source: str = "co-sos-lobby"
    page: int = socrata.PAGE
    only: str = ""  # an extra $where, for recording fixtures
    only_expenses: str = ""  # expenditures name no client
    today: date = date.max  # set by slices(): a month not yet begun is a filing error

    def filing(self, source_key: str) -> str:
        """One lobbyist's month: only the client is left out of the key."""
        return source_key.rpartition(":")[0]

    def slices(self, floor: int, today: date) -> list[str]:
        self.today = today
        last = today.year if today.month >= 7 else today.year - 1
        return [f"{y}-{y + 1}" for y in range(floor - 1, last + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        first = int(slice_id[:4])
        return date(first, 7, 1), date(first + 1, 6, 30)

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice:
        year = f"fiscalyear = '{slice_id}'"
        pages = {}
        bodies: list[bytes] = []
        for name, dataset, group, sums in (
            ("income", INCOME, INCOME_GROUP, ["incomeamount"]),
            ("bills", BILLS, BILL_GROUP, []),
            ("expenses", EXPENSES, EXPENSE_GROUP, ["expenditureamount"]),
        ):
            only = self.only_expenses if name == "expenses" else self.only
            where = f"{year} and ({only})" if only else year
            pages[name], got = socrata.read(fetch, HOST, dataset, group, sums, where, self.page)
            bodies += got
        empty = [name for name, got in pages.items() if not got[0][0]]
        if empty and len(empty) < len(pages):
            raise SourceError(f"{slice_id}: no rows of {' or '.join(empty)}, but rows of the rest")
        # The months begun by today are part of what the pages give: a new month reads them again.
        months = min(self.today, self.period(slice_id)[1]).strftime("%Y-%m")
        return Slice(
            digest_of(VERSION, str(floor), months, *bodies),
            {},
            lambda: self._build(slice_id, floor, pages),
        )

    def _build(
        self, slice_id: str, floor: int, pages: dict[str, list[tuple[list[dict[str, Any]], int]]]
    ) -> list[Report]:
        first = int(slice_id[:4])
        out: dict[str, Report] = {}

        def entry(
            row: dict[str, Any], client: str, raw_id: int, own: bool = False
        ) -> Report | None:
            month = MONTHS.get(_text(row.get("reportmonth")))
            filer = _text(row.get("primarylobbyistid"))
            name = _text(row.get("lobbyistname"))
            if not month or not filer or not (client or own):
                return None
            start = date(first if month >= 7 else first + 1, month, 1)
            if start.year < floor or start > self.today:
                return None
            who = "self" if own else hashlib.sha256(client.lower().encode()).hexdigest()[:16]
            key = f"co:{slice_id}:{filer}:{month:02d}:{who}"
            if key not in out:
                out[key] = Report(
                    key, filer, name, name if own else client, start,
                    date(start.year, month, calendar.monthrange(start.year, month)[1]),
                    f"https://{HOST}/d/{EXPENSES if own else INCOME}",
                    own_funds=own, raw_id=raw_id,
                )  # fmt: skip
            return out[key]

        firms: dict[str, set[str]] = {}  # a firm name to the clients it (or its people) report
        for rows, raw_id in pages["income"]:
            for row in rows:
                client = _text(row.get("clientname"))
                rep = entry(row, client, raw_id)
                if rep is None:
                    continue
                amount = _money(row.get("incomeamount"))
                if amount is not None:
                    rep.compensation = (rep.compensation or Decimal(0)) + amount
                for firm in (_text(row.get("lobbyistfirmname")), rep.lobbyist_name):
                    if _firm_name(firm):
                        firms.setdefault(_firm_name(firm), set()).add(normalize_org_name(client))
        outside = {firm for firm, clients in firms.items() if clients - {firm}}
        for rows, raw_id in pages["bills"]:
            for row in rows:
                rep = entry(row, _text(row.get("clientname")), raw_id)
                written = _text(row.get("billnumber"))
                if rep is None or not written or _NOT_A_BILL.match(written):
                    continue
                rep.bills.add(written)
                found = bill(written, rep.period_start)
                if found is None:
                    continue
                words = _text(row.get("position"))
                # The number as written is in the row's bills_as_written, and not repeated here.
                del found["bill"]
                entry_ = {**found, "position": position(words), "as_written": words}
                if entry_ not in rep.positions:
                    rep.positions.append(entry_)
        for rows, raw_id in pages["expenses"]:
            for row in rows:
                rep = entry(row, "", raw_id, own=True)
                amount = _money(row.get("expenditureamount"))
                if rep is not None and amount is not None:
                    rep.expenses = (rep.expenses or Decimal(0)) + amount
        for rep in out.values():
            rep.passed_through = (
                not rep.own_funds and normalize_org_name(rep.client_name_raw) in outside
            )
        return list(out.values())
