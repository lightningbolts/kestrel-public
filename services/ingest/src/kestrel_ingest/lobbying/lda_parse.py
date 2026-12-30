"""Parse LDA.gov filing pages (K-246, decision 0324).

One page of `GET /api/v1/filings/` is JSON: {count, next, previous, results: [filing, ...]}.
Each filing is an LD-1 registration (RR, RA) or an LD-2 report (Q1..Q4, with A for an
amendment, T for a termination, @ for a termination amendment, and a trailing Y for no
activity). Its lobbying activities each carry a general issue code, a free-text description of
the specific issues, the lobbyists, and the houses and agencies contacted.

Bills are named only in the descriptions ('H.R. 1234, the ... Act'). `bill_mentions` finds
them; the Congress is the filing year's (a 2025 report names bills of the 119th Congress).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from kestrel_ingest.congress.identity import parse_congress_bill_id

PERIODS: dict[str, tuple[tuple[int, int], tuple[int, int]]] = {
    "first_quarter": ((1, 1), (3, 31)),
    "second_quarter": ((4, 1), (6, 30)),
    "third_quarter": ((7, 1), (9, 30)),
    "fourth_quarter": ((10, 1), (12, 31)),
    "mid_year": ((1, 1), (6, 30)),
    "year_end": ((7, 1), (12, 31)),
}

# A bill number as filers write it. The type is matched by its letters with optional periods
# and spaces ('H.R.', 'HR', 'H. R.', 'S.J.Res.', 'H Con Res'). 'S' alone needs a period or a
# space before the number and no letter or period before it, so 'U.S. 1' and 'FY 2026' are not
# bills. A number runs 1 to 5 digits with no comma.
_D = r"\.?\s?"  # an optional period, then an optional space
_TYPE = "|".join(
    [
        rf"H{_D}J{_D}Res\.?",
        rf"H{_D}Con{_D}Res\.?",
        rf"H{_D}Res\.?",
        rf"H{_D}R\.?",
        rf"S{_D}J{_D}Res\.?",
        rf"S{_D}Con{_D}Res\.?",
        rf"S{_D}Res\.?",
        r"S\.",
        r"S(?=\s)",
    ]
)
_MENTION = re.compile(
    rf"(?<![A-Za-z.])(?P<type>{_TYPE})\s?(?:No\.?\s?)?(?P<num>[1-9]\d{{0,4}})(?!\d|,\d{{3}})",
    re.IGNORECASE,
)


def congress_of_year(year: int) -> int:
    """The Congress sitting in a calendar year: 2025 and 2026 are the 119th."""
    return (year - 1789) // 2 + 1


@dataclass(frozen=True)
class Mention:
    bill_type: str  # 'HR', 'S', 'HJRES', ...
    base_number: int
    text: str  # as written


def bill_mentions(text: str) -> list[Mention]:
    """Each distinct bill a description names, in order."""
    seen: dict[tuple[str, int], Mention] = {}
    for m in _MENTION.finditer(text or ""):
        try:
            bill = parse_congress_bill_id(m["type"] + m["num"])
        except ValueError:
            continue
        key = (bill.bill_type, bill.base_number)
        if key not in seen:
            seen[key] = Mention(bill.bill_type, bill.base_number, " ".join(m[0].split()))
    return list(seen.values())


@dataclass(frozen=True)
class Lobbyist:
    id: int
    name: str
    first_name: str | None
    middle_name: str | None
    last_name: str
    suffix: str | None
    covered_position: str | None
    is_new: bool


@dataclass(frozen=True)
class Activity:
    ordinal: int
    issue_code: str
    description: str
    foreign_entity_issues: str | None
    government_entities: tuple[str, ...]
    lobbyists: tuple[Lobbyist, ...]
    mentions: tuple[Mention, ...]


@dataclass(frozen=True)
class Registrant:
    id: int
    house_registrant_id: int | None
    name: str
    state: str | None
    country: str | None


@dataclass(frozen=True)
class Client:
    id: int
    name: str
    description: str | None
    state: str | None
    country: str | None
    government_entity: bool | None
    self_select: bool | None
    effective_on: date | None


@dataclass(frozen=True)
class Filing:
    uuid: str
    filing_type: str
    kind: str  # 'registration', 'report', 'termination'
    amendment: bool
    no_activity: bool
    year: int
    period: str
    period_start: date
    period_end: date
    registrant: Registrant
    client: Client
    income: Decimal | None
    expenses: Decimal | None
    expenses_method: str | None
    posted_at: datetime
    termination_on: date | None
    document_url: str
    activities: tuple[Activity, ...]

    @property
    def congress(self) -> int:
        return congress_of_year(self.year)

    @property
    def report_key(self) -> str:
        """The LD-2 a later amendment replaces: one registrant's report for one client and
        period. core.lobby_reports.source_key."""
        return f"lda:{self.registrant.id}:{self.client.id}:{self.year}:{self.period}"

    def hash_fields(self) -> dict[str, Any]:
        return {
            "type": self.filing_type,
            "year": self.year,
            "period": self.period,
            "registrant": self.registrant.id,
            "client": self.client.id,
            "income": str(self.income) if self.income is not None else None,
            "expenses": str(self.expenses) if self.expenses is not None else None,
            "method": self.expenses_method,
            "posted": self.posted_at.isoformat(),
            "terminated": self.termination_on.isoformat() if self.termination_on else None,
            "url": self.document_url,
            "activities": [
                [
                    a.issue_code,
                    a.description,
                    a.foreign_entity_issues,
                    list(a.government_entities),
                    [[lb.id, lb.covered_position, lb.is_new] for lb in a.lobbyists],
                ]
                for a in self.activities
            ],
        }


class PageError(ValueError):
    pass


@dataclass(frozen=True)
class Page:
    count: int
    next_url: str | None
    filings: tuple[Filing, ...]
    errors: tuple[tuple[str, str], ...]  # (filing uuid, why) for filings that did not parse


def kind_of(filing_type: str) -> tuple[str, bool, bool]:
    """(kind, amendment, no activity) for an LDA filing type code."""
    code = filing_type.upper()
    no_activity = code.endswith("Y") and len(code) > 2
    core = code[:-1] if no_activity else code
    if core in ("RR", "RA"):
        return "registration", core == "RA", no_activity
    tail = core[-1]
    if tail == "T":
        return "termination", False, no_activity
    if tail == "@":
        return "termination", True, no_activity
    return "report", tail == "A", no_activity


def _str(v: Any) -> str | None:
    if v is None:
        return None
    s = " ".join(str(v).split())
    return s or None


def _money(v: Any) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def _date(v: Any) -> date | None:
    return date.fromisoformat(str(v)[:10]) if v else None


def _lobbyist_name(lb: dict[str, Any]) -> str:
    first = _str(lb.get("nickname")) or _str(lb.get("first_name")) or ""
    parts = [first, _str(lb.get("last_name")) or "", _str(lb.get("suffix_display")) or ""]
    return " ".join(p.title() if p.isupper() else p for p in parts if p)


def _activity(n: int, a: dict[str, Any]) -> Activity:
    lobbyists = []
    for row in a.get("lobbyists") or []:
        lb = row.get("lobbyist") or {}
        if lb.get("id") is None or not _str(lb.get("last_name")):
            continue
        lobbyists.append(
            Lobbyist(
                int(lb["id"]),
                _lobbyist_name(lb),
                _str(lb.get("first_name")),
                _str(lb.get("middle_name")),
                str(_str(lb.get("last_name"))),
                _str(lb.get("suffix_display")) or _str(lb.get("suffix")),
                _str(row.get("covered_position")),
                bool(row.get("new")),
            )
        )
    description = (a.get("description") or "").strip()
    return Activity(
        n,
        str(a.get("general_issue_code") or "").upper(),
        description,
        _str(a.get("foreign_entity_issues")),
        tuple(str(g["name"]) for g in a.get("government_entities") or [] if g.get("name")),
        tuple({lb.id: lb for lb in lobbyists}.values()),
        tuple(bill_mentions(description)),
    )


def parse_filing(r: dict[str, Any]) -> Filing:
    kind, amendment, no_activity = kind_of(str(r["filing_type"]))
    year = int(r["filing_year"])
    period = str(r["filing_period"])
    (sm, sd), (em, ed) = PERIODS[period]
    reg, cl = r["registrant"], r["client"]
    return Filing(
        uuid=str(r["filing_uuid"]),
        filing_type=str(r["filing_type"]),
        kind=kind,
        amendment=amendment,
        no_activity=no_activity,
        year=year,
        period=period,
        period_start=date(year, sm, sd),
        period_end=date(year, em, ed),
        registrant=Registrant(
            int(reg["id"]),
            int(reg["house_registrant_id"]) if reg.get("house_registrant_id") else None,
            str(_str(reg.get("name")) or ""),
            _str(reg.get("state")),
            _str(reg.get("country")),
        ),
        client=Client(
            int(cl["id"]),
            str(_str(cl.get("name")) or ""),
            _str(cl.get("general_description")),
            _str(cl.get("state")),
            _str(cl.get("country")),
            cl.get("client_government_entity"),
            cl.get("client_self_select"),
            _date(cl.get("effective_date")),
        ),
        income=_money(r.get("income")),
        expenses=_money(r.get("expenses")),
        expenses_method=_str(r.get("expenses_method")),
        posted_at=datetime.fromisoformat(str(r["dt_posted"])),
        termination_on=_date(r.get("termination_date")),
        document_url=str(r.get("filing_document_url") or r.get("url") or ""),
        activities=tuple(
            _activity(i, a) for i, a in enumerate(r.get("lobbying_activities") or [], 1)
        ),
    )


def parse_page(body: bytes) -> Page:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise PageError(f"not JSON: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise PageError("no results list")
    filings: dict[str, Filing] = {}
    errors = []
    for r in data["results"]:
        where = str(r.get("filing_uuid", "?")) if isinstance(r, dict) else "?"
        try:
            f = parse_filing(r)
        except (KeyError, TypeError, ValueError) as e:
            errors.append((where, f"{type(e).__name__}: {e}"))
            continue
        filings[f.uuid] = f  # the API repeats a filing on some filtered pages
    return Page(
        int(data.get("count") or 0), data.get("next"), tuple(filings.values()), tuple(errors)
    )


def parse_issue_codes(body: bytes) -> list[tuple[str, str]]:
    """`/api/v1/constants/filing/lobbyingactivityissues/`: [{value, name}, ...]."""
    return [(str(x["value"]), str(x["name"])) for x in json.loads(body) if x.get("value")]
