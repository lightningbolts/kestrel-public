"""URLs of the Oregon Legislature's OData API (K-119, decision 0149).

    https://api.oregonlegislature.gov/odata/odataservice.svc/

The API is keyless and has no robots.txt (both hosts answer 404 for it). Every table carries
`CreatedDate` and `ModifiedDate` in Pacific time with no offset. A new row has no
`ModifiedDate`, so each change list filters on both. The server allows at most four expanded
tables in one query, so one batch of bills takes two requests: the measures with their
sponsors, documents, history and floor votes, then the committee agenda items with their
committee votes and meetings. Every URL is built here, so the tests' recorded URLs and the
runner's are the same strings.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote

BASE = "https://api.oregonlegislature.gov/odata/odataservice.svc/"

# Characters left as they are in a query: OData's own syntax.
_SAFE = "$=&,()'/:"


def _url(path: str, **query: str) -> str:
    parts = [f"${k}={v}" for k, v in query.items()]
    return BASE + path + "?" + quote("&".join(["$format=json", *parts]), safe=_SAFE)


def stamp(value: datetime) -> str:
    """An OData datetime literal, to the second, as the source writes it (Pacific, no offset)."""
    return f"datetime'{value.replace(microsecond=0, tzinfo=None).isoformat()}'"


@dataclass(frozen=True)
class ChangeTable:
    """One table the runner polls for changes: its URL path, the key fields it selects, and a
    filter prefix for a table that is read through a related row (agenda items by meeting)."""

    name: str
    path: str
    select: tuple[str, ...]
    dates: str = ""  # '' for the row's own dates, else the navigation path: 'CommitteeMeeting/'

    def stamps(self, row: dict[str, Any]) -> list[str]:
        """The row's CreatedDate and ModifiedDate (the related row's, for a navigation)."""
        holder = (row.get(self.dates.rstrip("/")) or {}) if self.dates else row
        return [v for v in (holder.get("CreatedDate"), holder.get("ModifiedDate")) if v]


_MEASURE = ("SessionKey", "MeasurePrefix", "MeasureNumber", "CreatedDate", "ModifiedDate")

# The change lists, in the order the runner reads them. CommitteeMeetings has no bill on it, so
# a meeting's changes (a new room, a time, a cancellation) are read as the agenda items whose
# meeting changed: the same filter through the CommitteeMeeting navigation property.
CHANGE_TABLES: tuple[ChangeTable, ...] = (
    ChangeTable("actions", "MeasureHistoryActions", ("MeasureHistoryId", *_MEASURE)),
    ChangeTable("votes", "MeasureVotes", ("MeasureVoteId", *_MEASURE)),
    ChangeTable("committee_votes", "CommitteeVotes", ("CommitteeVoteId", *_MEASURE)),
    ChangeTable("measures", "Measures", _MEASURE),
    ChangeTable("documents", "MeasureDocuments", ("VersionDescription", *_MEASURE)),
    ChangeTable("sponsors", "MeasureSponsors", ("MeasureSponsorId", *_MEASURE)),
    ChangeTable("agenda_items", "CommitteeAgendaItems", ("CommitteeAgendaItemId", *_MEASURE)),
    ChangeTable(
        "meetings",
        "CommitteeAgendaItems",
        (
            "CommitteeAgendaItemId",
            "SessionKey",
            "MeasurePrefix",
            "MeasureNumber",
            "CommitteeMeeting/CreatedDate",
            "CommitteeMeeting/ModifiedDate",
        ),
        dates="CommitteeMeeting/",
    ),
)


def _sessions(sessions: Sequence[str]) -> str:
    return "(" + " or ".join(f"SessionKey eq '{s}'" for s in sessions) + ")"


def changes(table: ChangeTable, sessions: Sequence[str], since: datetime, extra: str = "") -> str:
    """Rows of `table` in these sessions created or modified after `since`. `extra` is one more
    filter clause, for the fixture recorder only; the runner never sends one."""
    d = table.dates
    when = stamp(since)
    flt = f"{_sessions(sessions)} and ({d}CreatedDate gt {when} or {d}ModifiedDate gt {when})"
    if extra:
        flt += f" and {extra}"
    query = {"select": ",".join(table.select), "filter": flt}
    if table.dates:
        query["expand"] = table.dates.rstrip("/")
    return _url(table.path, **query)


def session_measures(session: str) -> str:
    """Every measure key of one session: the backfill's list."""
    return _url(
        "Measures",
        select="SessionKey,MeasurePrefix,MeasureNumber",
        filter=f"SessionKey eq '{session}'",
        orderby="MeasurePrefix,MeasureNumber",
    )


def _runs(numbers: Sequence[int]) -> list[tuple[int, int]]:
    """Consecutive numbers as (first, last) runs: 1, 2, 3, 7 -> (1, 3), (7, 7)."""
    out: list[tuple[int, int]] = []
    for n in sorted(set(numbers)):
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def bill_filter(session: str, bills: Iterable[tuple[str, int]]) -> str:
    by_prefix: dict[str, list[int]] = {}
    for prefix, number in sorted(set(bills)):
        by_prefix.setdefault(prefix, []).append(number)
    groups = []
    for prefix, numbers in by_prefix.items():
        runs = [
            f"MeasureNumber eq {a}"
            if a == b
            else f"(MeasureNumber ge {a} and MeasureNumber le {b})"
            for a, b in _runs(numbers)
        ]
        groups.append(f"(MeasurePrefix eq '{prefix}' and (" + " or ".join(runs) + "))")
    return f"SessionKey eq '{session}' and (" + " or ".join(groups) + ")"


# The server answers 404 to a query string over about 2,000 characters (IIS), so a batch stops
# below this, and at BATCH_BILLS bills so one response stays a few megabytes.
MAX_URL = 1800
BATCH_BILLS = 50


def batches(session: str, bills: Iterable[tuple[str, int]]) -> list[list[tuple[str, int]]]:
    """Bills in batches whose measure and agenda URLs both fit MAX_URL, in key order."""
    out: list[list[tuple[str, int]]] = []
    current: list[tuple[str, int]] = []
    for bill in sorted(set(bills)):
        trial = [*current, bill]
        too_long = max(len(measures(session, trial)), len(agenda_items(session, trial))) > MAX_URL
        if current and (too_long or len(trial) > BATCH_BILLS):
            out.append(current)
            current = [bill]
        else:
            current = trial
    if current:
        out.append(current)
    return out


# A sponsor row's committee is expanded so a committee sponsor carries its own name (K-359,
# decision 0430); the sponsor rows come with it.
MEASURE_EXPAND = "MeasureSponsors/Committee,MeasureDocuments,MeasureHistoryActions/MeasureVotes"
AGENDA_EXPAND = "CommitteeVotes,CommitteeMeeting/Committee"


def measures(session: str, bills: Iterable[tuple[str, int]]) -> str:
    """These bills of one session, with sponsors, documents, history and floor votes."""
    return _url("Measures", filter=bill_filter(session, bills), expand=MEASURE_EXPAND)


def agenda_items(session: str, bills: Iterable[tuple[str, int]]) -> str:
    """The committee agenda items of these bills, with their votes, meeting and committee."""
    return _url("CommitteeAgendaItems", filter=bill_filter(session, bills), expand=AGENDA_EXPAND)


def overview(session: str, prefix: str, number: int) -> str:
    """The bill's page on OLIS, for people (never fetched)."""
    return f"https://olis.oregonlegislature.gov/liz/{session}/Measures/Overview/{prefix}{number}"
