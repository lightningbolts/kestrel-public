"""What a scheduled state load tells followers and bill alerts (K-1098, decision 0956).

Alerts are opt-in for a run: only the crontab passes `--scheduled`. A run by hand, a first load and
a reload record nothing. A slice's cursor entry holds `alerts`, the loader VERSION of the last
scheduled read of it, and `size`, its row count. A state with no `alerts` anywhere has had no
scheduled run and is silent once, and so is a slice stamped with another VERSION or none.

Only a row not stored before, of a filing that replaces nothing, for a current period, is news.
Where each bill entry is a filing of its own (`entry_filings`, Iowa), so is an entry new in a
stored row, or a changed position on a bill: those entries alone, not the rest of the row.
Those rows are written in one transaction with their bill links and events, so a stopped run either
repeats all of them or none.

A new state's loader needs nothing here. It gives what every loader gives: `Report` rows with the
period's first and last day, `bills` and amounts where the source states them, `positions` with a
`position` only where the source states one, a module VERSION, and `filing` where several rows are
one filing.
"""

from __future__ import annotations

import calendar
import json
import logging
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from kestrel_ingest import follow_events
from kestrel_ingest.lobbying import events

ALERTS, SIZE = "alerts", "size"  # keys of a slice's cursor entry
# A run records no alerts once it finds more rows with news than the larger of FLOOD_FLOOR and a
# share of the state's largest stored slice: that is a reload, a new list or a parser's doing, not
# a week's filings. A slice published once, whole (`whole_slices`), may bring a slice and a
# quarter. The production sizes behind these are in decision 0956.
FLOOD_FLOOR = 1000
FLOOD_SHARE = 2 / 3
WHOLE_SHARE = 1.25
# Days after a period's end until its reports are due: a month's, and a longer period's.
DUE_AFTER_MONTH, DUE_AFTER_LONGER = 15, 45

log = logging.getLogger(__name__)

# (the report, its row as written to core.lobby_reports)
New = tuple[Any, dict[str, Any]]


def months_of(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def _months_later(day: date, months: int) -> date:
    """The last day of the month `months` after the month of `day`."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, calendar.monthrange(year, month + 1)[1])


def yearly(rep: Any) -> bool:
    """A registration or an annual report: more than half a year, or a filing to the year's end
    that states no amount of its own and names no bill."""
    if months_of(rep.period_start, rep.period_end) > 6:
        return True
    bare = rep.compensation is None and rep.expenses is None and not rep.bills
    return bare and (rep.period_end.month, rep.period_end.day) == (12, 31)


def current(rep: Any, today: date) -> bool:
    """Whether the row is for the newest reporting period due, or a later one. A yearly one counts
    in its own year and the next. A shorter period stops counting when the period of the same
    length after it is due."""
    if yearly(rep):
        return bool(today.year <= rep.period_end.year + 1)
    months = months_of(rep.period_start, rep.period_end)
    lag = DUE_AFTER_MONTH if months <= 1 else DUE_AFTER_LONGER
    return bool(today <= _months_later(rep.period_end, months) + timedelta(days=lag))


def version_of(loader: type) -> str:
    """The VERSION of the module that defines the loader, or the one it was made from."""
    for cls in loader.__mro__:
        if found := getattr(sys.modules[cls.__module__], "VERSION", ""):
            return str(found)
    return ""


class Gate:
    """Which of one run's slices may alert, and what their cursor entries keep."""

    def __init__(
        self, state: Any, before: Mapping[str, Any], scheduled: bool, kind: str, today: date
    ) -> None:
        self.version = version_of(type(state))
        self.entry_filings = bool(getattr(state, "entry_filings", False))
        self.share = WHOLE_SHARE if getattr(state, "whole_slices", False) else FLOOD_SHARE
        self.before = before
        self.scheduled = scheduled
        self.today = today
        started = any(ALERTS in e for e in before.values())
        self.open = scheduled and started and kind != "backfill"
        self.largest = max((int(e.get(SIZE, 0)) for e in before.values()), default=0)
        self.found = 0  # new rows that would alert, over the run

    def may(self, slice_id: str) -> bool:
        entry = self.before.get(slice_id)
        return self.open and (entry is None or entry.get(ALERTS) == self.version)

    def entry(
        self, slice_id: str, entry: Mapping[str, Any], *, read: bool, rows: int | None = None
    ) -> dict[str, Any]:
        """`entry` with the slice's stamp. `read` says that this run compared the slice with its
        loader's VERSION; otherwise an older stamp stays, and one is only added where none is."""
        last = self.before.get(slice_id, {})
        out = {**entry, **{k: last[k] for k in (ALERTS, SIZE) if k in last}}
        if not self.scheduled:
            return out
        if read or ALERTS not in out:
            out[ALERTS] = self.version
        if rows is not None:
            out[SIZE] = rows
        return out

    def stopped(self, slice_id: str, entry: Mapping[str, Any]) -> dict[str, Any]:
        """The entry saved before a slice's first write. A slice that may alert keeps saying so,
        so a run stopped before its events commit records them next time. A slice that may not is
        not stamped yet, so a stopped first run stays the silent one."""
        if self.may(slice_id):
            return self.entry(slice_id, entry, read=True)
        last = self.before.get(slice_id, {})
        return {**entry, **{k: last[k] for k in (ALERTS, SIZE) if k in last}}

    def news(
        self, slice_id: str, added: list[New], *, entries: list[New], live: int, counts: Any,
        replaced: Callable[[New], bool],
    ) -> list[New]:  # fmt: skip
        """The added rows and `entries` of stored rows that are news, or none when there are
        implausibly many."""
        if not self.may(slice_id):
            return []
        if self.entry_filings:  # a new row's unsure entries are not news either
            added = [y for x in added if (y := vouched(x))]
        out = [x for x in added if current(x[0], self.today) and not replaced(x)]
        out += [x for x in entries if current(x[0], self.today)]
        self.found += len(out)
        limit = max(FLOOD_FLOOR, int(max(self.largest, live) * self.share))
        if self.found > limit:
            counts["alerts_over_limit"] += len(out)
            log.warning(
                "%s: %d new rows, over the limit of %d; no alerts recorded", slice_id, self.found,
                limit,
            )  # fmt: skip
            return []
        return out


def replaces(
    filing_of: Callable[[str], str], gone: list[str], stored: Mapping[str, Any],
    rewritten: set[str],
) -> Callable[[New], bool]:  # fmt: skip
    """Whether an added row is an old filing in a new form. `stored` maps a source key to
    (hash, org id, removed, period start, filer state id); `rewritten` holds the filings with a
    stored row whose words changed."""
    gone_filings = {filing_of(k) for k in gone}
    stored_filings = {filing_of(k) for k in stored}
    lost_filers = {(stored[k][3], stored[k][4]) for k in gone if stored[k][4]}
    lost_orgs = {(stored[k][3], stored[k][1]) for k in gone if stored[k][1]}

    def check(x: New) -> bool:
        rep, row = x
        of = filing_of(rep.source_key)
        if of in gone_filings or of in rewritten:
            return True
        # A periodic report with a new row is amended; a year's list with one has a registration.
        if of in stored_filings and not yearly(rep):
            return True
        # A corrected name, for a state that names no filing: a row of the same period went.
        return (rep.period_start, rep.filer_state_id) in lost_filers or (
            rep.period_start,
            row["org_id"],
        ) in lost_orgs

    return check


def vouched(x: New) -> New | None:
    """The row without the entries its read cannot vouch for, or None when nothing is left."""
    rep, row = x
    if not rep.unsure:
        return x
    named = set(row["bills_as_written"]) - rep.unsure
    if not named:
        return None
    positions = [p for p in row["positions"] if f"{p['type']} {p['number']}" not in rep.unsure]
    cut = {**row, "positions": positions, "bills_as_written": sorted(named)}
    return replace(rep, positions=positions, bills=named), cut


_STORED = (
    "select source_key, positions, bills_as_written from core.lobby_reports"
    " where source_key = any(%s) and removed_at is null"
)


def _stated(p: Mapping[str, Any]) -> tuple[Any, ...]:
    return p.get("session"), p.get("type"), p.get("number"), p.get("as_written")


def new_entries(cur: Any, edited: list[New]) -> list[New]:
    """For each changed row, the row cut to the entries its stored version lacks: a bill not named
    before, or a bill with a position it did not have. A row without one is left out."""
    if not edited:
        return []
    cur.execute(_STORED, ([rep.source_key for rep, _ in edited],))
    stored = {str(r[0]): (r[1], r[2]) for r in cur.fetchall()}
    out: list[New] = []
    for rep, row in edited:
        if rep.source_key not in stored:
            continue
        positions, bills = stored[rep.source_key]
        had = {_stated(p) for p in positions}
        fresh = [
            p for p in row["positions"]
            if _stated(p) not in had and f"{p['type']} {p['number']}" not in rep.unsure
        ]  # fmt: skip
        # A bill that links to nothing (a study bill) has no position entry.
        listed = {f"{p['type']} {p['number']}" for p in row["positions"]}
        named = set(row["bills_as_written"]) - set(bills) - listed - rep.unsure
        named |= {f"{p['type']} {p['number']}" for p in fresh}
        if named:
            cut = {**row, "positions": fresh, "bills_as_written": sorted(named)}
            out.append((replace(rep, positions=fresh, bills=named), cut))
    return out


_BILLS = """
select x.i, b.id::text, x.position
from jsonb_to_recordset(%s::jsonb)
  as x(i int, session text, type text, number int, position text)
join core.sessions s on s.jurisdiction_id = %s and s.identifier = x.session
join core.bills b on b.session_id = s.id and b.bill_type = x.type and b.base_number = x.number
"""

_NAMED = """
select x.org_id::text, x.bill_id::text
from jsonb_to_recordset(%s::jsonb) as x(org_id uuid, bill_id uuid)
where exists (select 1 from core.lobby_bill_links l
              where l.org_id = x.org_id and l.bill_id = x.bill_id)
"""

# Corrected by the run's relink, which writes each link's whole evidence.
_LINK = """
insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
select x.org_id, x.bill_id, x.period_start, 'report', x.evidence
from jsonb_to_recordset(%s::jsonb)
  as x(org_id uuid, bill_id uuid, period_start date, evidence jsonb)
on conflict do nothing
"""


def _bills_of(cur: Any, jurisdiction: str, added: list[New]) -> list[list[tuple[str, str | None]]]:
    """For each new row, its stored bills and the position the source states on each."""
    refs = [{**p, "i": i} for i, (_, row) in enumerate(added) for p in row["positions"]]
    out: list[dict[str, set[str]]] = [{} for _ in added]
    if refs:
        cur.execute(_BILLS, (json.dumps(refs), jurisdiction))
        for i, bill_id, position in cur.fetchall():
            out[i].setdefault(bill_id, set()).update([position] if position else [])
    return [
        [(b, next(iter(s)) if len(s) == 1 else None) for b, s in sorted(bills.items())]
        for bills in out
    ]


def record(
    cur: Any, run: Any, state: Any, filing_of: Callable[[str], str], added: list[New]
) -> None:
    """The bill links and events of these new rows, in the caller's transaction."""
    bills = _bills_of(cur, state.jurisdiction, added)
    cur.execute(
        "select name, (now() at time zone timezone)::date::text from core.jurisdictions"
        " where id = %s",
        (state.jurisdiction,),
    )
    place, day = cur.fetchone()
    orgs = sorted({row["org_id"] for _, row in added if row["org_id"]})
    names: dict[str, str] = {}
    if orgs:
        cur.execute("select id::text, name from core.orgs where id = any(%s::uuid[])", (orgs,))
        names = dict(cur.fetchall())

    # Which (organization, bill) pairs no stored report named, asked before their links go in.
    pairs = sorted(
        {(row["org_id"], b) for (_, row), of in zip(added, bills, strict=True)
         for b, _ in of if row["org_id"]}
    )  # fmt: skip
    newly: set[tuple[str, str]] = set(pairs)
    if pairs:
        cur.execute(_NAMED, (json.dumps([{"org_id": o, "bill_id": b} for o, b in pairs]),))
        newly -= {(o, b) for o, b in cur.fetchall()}
        links: dict[tuple[str, str, date], list[str]] = {}
        for (rep, row), of in zip(added, bills, strict=True):
            for bill_id, _ in of:
                if row["org_id"]:
                    at = (row["org_id"], bill_id, rep.period_start)
                    links.setdefault(at, []).append(rep.source_key)
        cur.execute(
            _LINK,
            (json.dumps([
                {"org_id": o, "bill_id": b, "period_start": str(start),
                 "evidence": {"reports": [{"source_key": k} for k in sorted(keys)]}}
                for (o, b, start), keys in links.items()
            ]),),
        )  # fmt: skip

    # One organization event per organization (or filer, where no organization is known) a day.
    subjects: dict[str, list[tuple[Any, dict[str, Any], list[tuple[str, str | None]]]]] = {}
    for (rep, row), of in zip(added, bills, strict=True):
        subjects.setdefault(row["org_id"] or row["filer_key"], []).append((rep, row, of))
    days: list[follow_events.OrgDay] = []
    for subject, rows in sorted(subjects.items()):
        rep, row, _ = rows[0]
        org_id = row["org_id"]
        days.append(
            follow_events.OrgDay(
                subject,
                org_id=org_id,
                filers={r["filer_key"]: p.lobbyist_name for p, r, _ in rows},
                filings=sorted({
                    filed
                    for p, r, _ in rows
                    for filed in (
                        [f"{p.source_key}:{bill}" for bill in r["bills_as_written"]]
                        if getattr(state, "entry_filings", False)
                        else [filing_of(p.source_key)]
                    )
                }),
                bill_ids=sorted({b for _, _, of in rows for b, _ in of if (org_id, b) in newly}),
                client=rep.client_name_raw,
                period_start=max(p.period_start for p, _, _ in rows),
                url=rep.source_url,
            )
        )  # fmt: skip
    for made, count in follow_events.record_org_days(
        cur, state.jurisdiction, day, days, run.id
    ).items():
        if count:
            run.counts[f"org_events_{made}" if made != "added" else "org_events"] += count

    found: dict[tuple[str, str], tuple[set[str | None], str]] = {}
    for (rep, row), of in zip(added, bills, strict=True):
        if row["org_id"] in names:
            for bill_id, position in of:
                stated, _ = found.setdefault((bill_id, row["org_id"]), (set(), rep.source_url))
                stated.add(position)
    named_on = [
        events.Named(
            bill_id, org_id, names[org_id], "report", url,
            position=next(iter(stated)) if len(stated) == 1 else None,
        )
        for (bill_id, org_id), (stated, url) in sorted(found.items())
    ]  # fmt: skip
    run.counts.update(
        events.record_lobbying(cur, named_on, state.source, run.id, label=f"{place} lobbying")
    )
