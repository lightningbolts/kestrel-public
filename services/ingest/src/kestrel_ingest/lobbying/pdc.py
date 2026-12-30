"""Washington PDC lobbying open data on data.wa.gov (K-245, decision 0329).

Three keyless Socrata datasets, read as JSON pages:

- Lobbyist Reporting History (nuwx-ay5h), kept to the L-2 monthly reports. Each row carries the
  whole filed report in `report_data`: compensation and expenses by funding source, and the
  lobbying lines (subject, issue, bill numbers, who was lobbied).
- Lobbyist Employment Registrations (xhn7-64im): the L-1, lobbyist or firm by employer and year.
- Lobbyist Employers Summary (biux-xiwe): each employer's annual L-3 totals.

This module only builds URLs and parses pages. It stores nothing.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

SOURCE = "wa-pdc"
HOST = "https://data.wa.gov"
TZ = "America/Los_Angeles"

REPORTS = "nuwx-ay5h"
EMPLOYMENTS = "xhn7-64im"
EMPLOYERS = "biux-xiwe"
DATASETS = (EMPLOYMENTS, EMPLOYERS, REPORTS)  # employers first, so reports find their orgs
PAGE_SIZE = {REPORTS: 1000, EMPLOYMENTS: 5000, EMPLOYERS: 5000}
L2_ORIGINS = ("L2", "L2 AMENDED")


def page_url(dataset: str, since: str | None, offset: int, limit: int | None = None) -> str:
    """One page of a dataset, oldest change first. `since` is a Socrata :updated_at value; a
    page with no `since` reads the whole dataset (the first, backfill read)."""
    where: list[str] = []
    if dataset == REPORTS:
        where.append("origin in(" + ",".join(f"'{o}'" for o in L2_ORIGINS) + ")")
    if since:
        where.append(f":updated_at >= '{since}'")
    params = {
        "$select": "*,:id,:updated_at",
        "$order": ":id",
        "$limit": str(limit or PAGE_SIZE[dataset]),
    }
    if where:
        params["$where"] = " and ".join(where)
    params["$offset"] = str(offset)
    return f"{HOST}/resource/{dataset}.json?{urlencode(params)}"


def decode(body: bytes) -> list[dict[str, Any]]:
    """A page's rows. The body may be gzipped as received (it is stored raw, rule 3)."""
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    rows = json.loads(body)
    if not isinstance(rows, list):
        raise ValueError(f"not a row list: {str(rows)[:200]}")
    return rows


def content_hash(value: dict[str, Any]) -> bytes:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).digest()


def money(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        out = Decimal(str(value).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        return None
    return out if out.is_finite() else None


def _day(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _url(value: Any) -> str | None:
    if isinstance(value, dict):
        return value.get("url")
    return str(value) if value else None


def _id(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(int(value)) if isinstance(value, int | float) else str(value).strip()


# --- bill numbers ------------------------------------------------------------------------------

# Washington numbers every measure with four digits: House 1000 to 4999, Senate 5000 to 8999.
_TYPE = r"(?:[2-9]?E)?(?:[2-9]?S)?(?:HJM|HJR|HCR|SJM|SJR|SCR|SGA|HB|SB|HR|SR)"
_PREFIXED = re.compile(rf"\b{_TYPE}\s*[-#]?\s*(\d{{4}})\b", re.I)
_WORDS = re.compile(
    r"\b(?:house|senate)\s+(?:joint\s+|concurrent\s+)?(?:bill|memorial|resolution)s?"
    r"\s*(?:no\s*)?#?\s*(\d{4})\b",
    re.I,
)
_BARE = re.compile(r"(?<![\d$])(?<!\d[.,])(\d{4})(?!\d|[.,]\d)")  # not 1,500 or 15.00
# Free text that is nothing but two or more four-digit numbers: '5083, 1686 and 1881'.
_LIST = re.compile(r"^\s*\d{4}(?:\s*(?:,|;|/|&|\band\b|\s)\s*\d{4})+\s*$", re.I)


def _valid(n: int) -> bool:
    return 1000 <= n <= 8999


def bill_numbers(text: str, *, bare: bool) -> list[int]:
    """The base numbers a lobbying line names. A bill number field (`bare`) may hold bare
    numbers ('5083, 1686'); free text needs a bill type ('HB 1110', 'ESSB 5001', 'House Bill
    1110') unless it is nothing but two or more four-digit numbers, so a year such as 2025 in an
    issue ('2025 budget') is never read as a bill."""
    clean = text.replace(".", "")
    found = [int(m) for m in _PREFIXED.findall(clean)] + [int(m) for m in _WORDS.findall(clean)]
    if bare or _LIST.match(clean):
        found += [int(m) for m in _BARE.findall(clean)]
    out: list[int] = []
    for n in found:
        if _valid(n) and n not in out:
            out.append(n)
    return out


# --- L-2 reports -------------------------------------------------------------------------------

# Report sections whose items are expenses charged to a funding source (`source`), and the
# field holding each item's amount. Compensation and sub-lobbyist payments are kept apart.
EXPENSE_SECTIONS = {
    "personal_expenses": "amount",
    "entertainment": "cost",
    "entertainment_small": "amount",
    "contributions_small": "amount",
    "contributions": "amount",
    "contributions_in_kind": "amount",
    "independent_expenditures_candidate": "amount",
    "independent_expenditures_ballot": "amount",
    "printing": "amount",
    "public_relations": "amount",
    "consulting": "amount",
    "expenses_other": "amount",
    "expenses_indirect": "amount",
    "political_ads": "amount",
}

# The same expense sections in the 1.0 format, and the amount field of each item.
DRUPAL_EXPENSES = {
    "field_personal_expenses": "field_amount",
    "field_entertainment": "field_cost",
    "field_non_item_ent": "field_amount",
    "field_contributions": "field_amount",
    "field_cont_emp_pac": "field_amount",
    "field_cont_no_pac": "field_amount",
    "field_advertising": "field_amount",
    "field_political_ads": "field_amount",
    "field_other": "field_amount",
}
# The expense totals of a 0.9 legacy report, entered per employer.
LEGACY_EXPENSES = ("field_persexp", "field_entertain", "field_contrib", "field_adv", "field_polads",
                   "field_othexp")  # fmt: skip


@dataclass
class LobbyReport:
    """One L-2 report's figures for one funding source."""

    source_key: str
    report_id: int
    filer_pdc_id: str
    lobbyist_name: str
    registration_id: int | None  # the L-1 registration a source id names; None for own funds
    client_name_raw: str
    own_funds: bool
    period_start: date
    period_end: date
    source_url: str
    compensation: Decimal | None = None
    sub_lobbyist_payments: Decimal | None = None
    expenses: Decimal | None = None
    subjects: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    bill_numbers: list[int] = field(default_factory=list)
    bills_as_written: list[str] = field(default_factory=list)
    lobbied: list[str] = field(default_factory=list)
    employer_pdc_id: str | None = (
        None  # the registration's employer; set from core.lobby_employments
    )

    def hashed(self) -> dict[str, Any]:
        out = asdict(self)
        out.pop("source_key")
        out.pop("employer_pdc_id")  # read from the registration, not the report
        return out


@dataclass
class ParsedReport:
    report_id: int
    filer_pdc_id: str
    period_start: date
    sources: list[LobbyReport]
    amends: bool = False  # an L2 AMENDED row: it replaces a report already filed (K-1041)


def report_key(filer: str, period_start: date, source: str) -> str:
    return f"pdc-l2:{filer}:{period_start.isoformat()}:{source}"


def _add(total: Decimal | None, value: Any) -> Decimal | None:
    amount = money(value)
    if amount is None:
        return total
    return amount if total is None else total + amount


def _texts(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    out: list[str] = []
    for v in values:
        text = " ".join(str(v).split())
        if text and text not in out:
            out.append(text)
    return out


def _extend(into: list[Any], values: Iterable[Any]) -> None:
    for v in values:
        if v not in into:
            into.append(v)


def _und(value: Any) -> list[dict[str, Any]]:
    """The items of a Drupal field ({"und": [...]}) in the 0.9 and 1.0 report formats."""
    if isinstance(value, dict):
        items = value.get("und")
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    return []


def _und_value(item: dict[str, Any], name: str, key: str = "value") -> Any:
    items = _und(item.get(name))
    return items[0].get(key) if items else None


def _und_values(item: dict[str, Any], name: str, key: str = "value") -> list[Any]:
    return [i.get(key) for i in _und(item.get(name)) if i.get(key) is not None]


def _month_end(start: date) -> date:
    nxt = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def _amends(row: dict[str, Any]) -> bool:
    return bool(row.get("amends_report")) or str(row.get("origin") or "").upper() == "L2 AMENDED"


def parse_report(row: dict[str, Any]) -> ParsedReport | None:
    """An L-2 row's figures per funding source, or None for a report an amendment replaced.
    Reads the three formats the PDC publishes: 2.0 (filed since late 2024), 1.0 (2016 to
    2024), and 0.9 (legacy reports, entered as totals per employer, with no activity lines).
    Raises ValueError on a row with no report data or no period."""
    if row.get("amended_by_report"):
        return None
    raw = row.get("report_data")
    if not raw:
        raise ValueError("no report_data")
    data = json.loads(raw) if isinstance(raw, str) else raw
    report_id = int(row["id"])
    firm = data.get("firm") or {}
    filer = (
        _id(firm.get("lobbyist_firm_id"))
        or _id(row.get("firm_id"))
        or _id((_und(data.get("og_group_ref")) or [{}])[0].get("target_id"))
        or _id(row.get("entity_id"))
    )
    drupal_start = _und_value(data, "field_filing_period_date")
    start = _day(data.get("period_start")) or _day(drupal_start) or _day(row.get("report_from"))
    end = _day(data.get("period_end")) or _day(row.get("report_through"))
    if start and (end is None or end < start):
        end = _month_end(start)
    if not filer or not start or not end:
        raise ValueError("no filer or period")
    filer_name = " ".join(
        str(
            row.get("filer_name") or firm.get("name") or _und_value(data, "field_firm_name") or ""
        ).split()
    )
    url = (
        _url(row.get("url"))
        or f"https://my.pdc.wa.gov/lobbyist/public/-/#/public/l2-report/{report_id}"
    )
    # A source id is the lobbyist's own id (own funds) or the number of the L-1 registration
    # that names the employer: core.lobby_employments.registration_id. (A 1.0 report's
    # original_id is an older registration number, which the L-1 dataset does not carry.)
    names: dict[str, str] = {}
    for s in data.get("sources") or []:
        sid = _id(s.get("id"))
        if sid:
            names[sid] = " ".join(str(s.get("name") or "").split())
    by_source: dict[str, LobbyReport] = {}

    def entry(source: Any) -> LobbyReport:
        sid = _id(source) or filer
        if sid not in by_source:
            own = sid == filer
            by_source[sid] = LobbyReport(
                source_key=report_key(filer, start, sid),
                report_id=report_id,
                filer_pdc_id=filer,
                lobbyist_name=filer_name or names.get(filer) or filer,
                registration_id=None if own or not sid.isdigit() else int(sid),
                client_name_raw=names.get(sid) or (filer_name if own else sid),
                own_funds=own,
                period_start=start,
                period_end=end,
                source_url=url,
                employer_pdc_id=filer if own else None,
            )
        return by_source[sid]

    def employer(item: dict[str, Any]) -> Any:
        return (_und(item.get("field_employer")) or [{}])[0].get("target_id")

    def activity(e: LobbyReport, subjects: list[str], issues: list[str], who: list[str],
                 bill_fields: list[str]) -> None:  # fmt: skip
        _extend(e.subjects, subjects)
        _extend(e.issues, issues)
        _extend(e.lobbied, who)
        numbers: list[int] = []
        written: list[str] = []
        for text in bill_fields + issues + subjects:
            found = bill_numbers(text, bare=text in bill_fields)
            if found:
                numbers += found
                written.append(text)
        _extend(e.bills_as_written, written)
        _extend(e.bill_numbers, numbers)

    if "field_filing_period_date" in data:
        # A 0.9 legacy report holds its figures as totals per employer; its itemized lines
        # (when there are any) only detail those totals, so they are not added again.
        legacy = data.get("type") == "l2_filing_legacy"
        for item in [] if legacy else _und(data.get("field_compensation")):
            e = entry(employer(item))
            e.compensation = _add(e.compensation, _und_value(item, "field_amount"))
        for item in [] if legacy else _und(data.get("field_sub_lobbyist_comp")):
            e = entry(employer(item))
            e.sub_lobbyist_payments = _add(
                e.sub_lobbyist_payments, _und_value(item, "field_amount")
            )
        for section, amount_field in () if legacy else DRUPAL_EXPENSES.items():
            for item in _und(data.get(section)):
                e = entry(employer(item))
                e.expenses = _add(e.expenses, _und_value(item, amount_field))
        for item in _und(data.get("field_sub_mat")):
            activity(
                entry(employer(item)),
                _texts(_und_values(item, "field_mat_of_prop", "name")),
                [],
                _texts(_und_values(item, "field_legislative_agency")),
                _texts(_und_values(item, "field_issue_or_bill_number")),
            )
        if legacy:
            for item in _und(data.get("field_legacy_totals")):
                e = entry(employer(item))
                e.compensation = _add(e.compensation, _und_value(item, "field_comp"))
                for name in LEGACY_EXPENSES:
                    e.expenses = _add(e.expenses, _und_value(item, name))
        return ParsedReport(report_id, filer, start, list(by_source.values()), _amends(row))

    for item in data.get("compensation") or []:
        e = entry(item.get("source"))
        e.compensation = _add(e.compensation, item.get("amount"))
    for item in data.get("sub_lobbyist_payments") or []:
        e = entry(item.get("source"))
        e.sub_lobbyist_payments = _add(e.sub_lobbyist_payments, item.get("amount"))
    for section, amount_field in EXPENSE_SECTIONS.items():
        for item in data.get(section) or []:
            if not isinstance(item, dict):
                continue
            e = entry(item.get("source"))
            e.expenses = _add(e.expenses, item.get(amount_field))
    for line in data.get("lobbying") or []:
        activity(
            entry(line.get("source")),
            _texts(line.get("subject")),
            _texts(line.get("issue")),
            _texts(line.get("who_lobbied")),
            _texts(line.get("bill_number")),
        )
    return ParsedReport(report_id, filer, start, list(by_source.values()), _amends(row))


# --- L-1 employment registrations and L-3 employer totals ---------------------------------------


@dataclass
class Employment:
    source_key: str
    registration_id: int
    lobbyist_pdc_id: str
    lobbyist_name: str
    employer_pdc_id: str
    employer_name_raw: str
    contractor_pdc_id: str | None
    contractor_name: str | None
    year: int
    months: list[int]
    source_url: str | None


def parse_employment(row: dict[str, Any]) -> Employment:
    months: list[int] = []
    period = row.get("employment_period")
    if period:
        for m in json.loads(period) if isinstance(period, str) else period:
            if not m.get("exempt") and m.get("month"):
                months.append(int(m["month"]))
    lobbyist, employer = _id(row.get("lobbyist_id")), _id(row.get("employer_id"))
    if not lobbyist or not employer or not row.get("employment_year"):
        raise ValueError("no lobbyist, employer, or year")
    return Employment(
        source_key=str(row["id"]),
        registration_id=int(row.get("report_number") or str(row["id"]).split("-")[0]),
        lobbyist_pdc_id=lobbyist,
        lobbyist_name=" ".join(str(row.get("lobbyist_name") or "").split()),
        employer_pdc_id=employer,
        employer_name_raw=" ".join(str(row.get("employer_name") or "").split()),
        contractor_pdc_id=_id(row.get("contractor_id")),
        contractor_name=(" ".join(str(row["contractor_name"]).split()) or None)
        if row.get("contractor_name")
        else None,
        year=int(row["employment_year"]),
        months=sorted(set(months)),
        source_url=_url(row.get("employment_url")),
    )


# The L-3 money columns of the employers summary; contact details are not stored.
EMPLOYER_AMOUNTS = (
    "compensation", "expenditures", "agg_contrib", "ballot_prop", "entertain", "vendor",
    "expert_retain", "inform_material", "lobbying_comm", "ie_in_support", "itemized_exp",
    "other_l3_exp", "political", "corr_compensation", "corr_expend", "total_exp",
)  # fmt: skip


@dataclass
class EmployerYear:
    source_key: str
    employer_pdc_id: str
    employer_name_raw: str
    year: int
    compensation: Decimal | None
    total_expenses: Decimal | None
    amounts: dict[str, str]
    source_url: str | None


def parse_employer(row: dict[str, Any]) -> EmployerYear:
    employer = _id(row.get("employer_nid")) or str(row["id"]).split("-")[0]
    amounts = {k: str(money(row[k])) for k in EMPLOYER_AMOUNTS if money(row.get(k)) is not None}
    return EmployerYear(
        source_key=str(row["id"]),
        employer_pdc_id=employer,
        employer_name_raw=" ".join(str(row.get("employer_name") or "").split()),
        year=int(row["year"]),
        compensation=money(row.get("compensation")),
        total_expenses=money(row.get("total_exp")),
        amounts=amounts,
        source_url=_url(row.get("url")),
    )
