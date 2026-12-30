"""Connecticut's communicator lobbyists on data.ct.gov (K-1060, decision 0925).

The dataset is the Office of State Ethics' list of registered lobbyists for one two-year period, in
the public domain. It names two kinds of member. An "In-House" lobbyist is employed by the
organization the row names, so the row says who lobbies for whom. A "Bus Org Member" works for a
lobbying firm, the row names the firm, and no row names the firm's clients: it is counted and left
out. No amount and no bill.

A report row is one lobbyist, organization and calendar year, for each year of the dataset's period
that its own update has reached. The years come from the dataset's name, so none is written here.
A lobbyist is one name at one organization, whoever else the dataset lists. Its addresses, ZIP
codes, phones and emails are never asked for.

The portal leaves an empty field out of a row, so a missing `status` means a registration that has
not ended only while the dataset's description still has that column. A row that cannot be read
keeps the stored rows it may be about (decision 0885)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.lobbying.states import inventory, socrata
from kestrel_ingest.lobbying.states.base import (
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

HOST = "data.ct.gov"
DATASET = "4ixq-tnwe"
ABOUT = f"https://{HOST}/api/views/{DATASET}.json"
PAGE_URL = f"https://{HOST}/d/{DATASET}"
# Every field that decides a row, a period or a person.
GROUP = [
    "last_name", "first_name", "organization_name", "member_type_type", "register_date", "status",
]  # fmt: skip
WHERE = "1=1"  # the whole dataset; socrata.read counts it under the same filter
VERSION = "ct-2"
HERE = ZoneInfo("America/New_York")  # whose calendar says which year an update is of
IN_HOUSE, FIRM = "In-House", "Bus Org Member"
UNREAD_MAX = 10


@dataclass(frozen=True)
class About:
    years: tuple[int, ...]  # the years of the dataset's period its last update has reached
    stamp: str  # changes with the data


def about(body: bytes) -> About:
    """The dataset's own description: its two-year period, its licence and when it was written."""
    try:
        meta = json.loads(body)
        name, updated = str(meta["name"]), int(meta["rowsUpdatedAt"])
        licence = meta.get("licenseId")
        columns = {str(c["fieldName"]) for c in meta["columns"]}
    except (ValueError, KeyError, TypeError) as err:
        raise SourceError(f"{ABOUT}: not the dataset's description") from err
    if licence != "PUBLIC_DOMAIN":
        raise SourceError(f"{ABOUT}: the licence is now {licence!r}; check the terms")
    if missing := [c for c in GROUP if c not in columns]:
        raise SourceError(f"{ABOUT}: the dataset has no column {', '.join(missing)}")
    period = re.search(r"\b(20\d\d)\s*-\s*(20\d\d)\b", name)
    if not period or int(period[2]) != int(period[1]) + 1:
        raise SourceError(f"{ABOUT}: no two-year period in the name {name!r}")
    reached = datetime.fromtimestamp(updated, HERE).year
    years = tuple(y for y in (int(period[1]), int(period[2])) if y <= reached)
    return About(years, f"{VERSION}:{updated}:{period[0]}")


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _date(value: str) -> date | None:
    for form in ("%Y-%m-%dT%H:%M:%S.%f", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, form).date()
        except ValueError:
            continue
    return None


@dataclass(frozen=True)
class Member:
    name: str
    organization: str
    registered: date
    ended: date | None
    raw_id: int


# The lobbyist and organization of an unread row, hashed as in a key; "" for one that was not read.
Unsure = tuple[str, str]


def _hash(*parts: str) -> str:
    return hashlib.sha256("\x00".join(p.casefold() for p in parts).encode()).hexdigest()[:16]


def members(
    pages: list[tuple[list[dict[str, Any]], int]],
) -> tuple[list[Member], int, list[Unsure]]:
    """The in-house registrations, how many rows are firms' members, and whom each unread row is
    of. A registration is current only with no status, and ended only with a termination date."""
    out: list[Member] = []
    firm = 0
    unsure: list[Unsure] = []
    for rows, raw_id in pages:
        for row in rows:
            if extra := sorted(row.keys() - {*GROUP, socrata.ROWS}):
                raise SourceError(f"{DATASET}: columns not asked for: {', '.join(extra)}")
            kind = row.get("member_type_type")
            if kind == FIRM:
                firm += 1
                continue
            first, last = _text(row.get("first_name")), _text(row.get("last_name"))
            name = f"{first} {last}" if first and last else ""
            organization = _text(row.get("organization_name"))
            registered = _date(str(row.get("register_date") or ""))
            status = _text(row.get("status"))
            said = re.fullmatch(r"Terminated: (\S+)", status)
            ended = _date(said[1]) if said else None
            if (
                kind != IN_HOUSE or not name or not organization or registered is None
                or (status and ended is None)
            ):  # fmt: skip
                unsure.append(
                    (_hash(name) if name else "", _hash(organization) if organization else "")
                )
                continue
            out.append(Member(name, organization, registered, ended, raw_id))
    return out, firm, unsure


def keeper(unsure: list[Unsure]) -> Callable[[str], bool] | None:
    """Keeps every stored row that an unread row may be about, by its key."""

    def keep(key: str) -> bool:
        _, _, name, organization = key.split(":")
        return any(n in ("", name) and o in ("", organization) for n, o in unsure)

    return keep if unsure else None


def reports(found: list[Member], year: int) -> list[Report]:
    """One row per lobbyist and organization that was registered in the year. Registered more than
    once, the row lasts to the latest end, and to 31 December while one has not ended."""
    start, last = date(year, 1, 1), date(year, 12, 31)
    out: dict[str, Report] = {}
    for m in found:
        if m.registered > last or (m.ended and m.ended < start):
            continue
        key = f"ct:{year}:{_hash(m.name)}:{_hash(m.organization)}"
        end = min(m.ended or last, last)
        old = out.get(key)
        if old is None:
            filer = f"l-{_hash(m.name, m.organization)}"
            out[key] = Report(
                key, filer, m.name, m.organization, start, end, PAGE_URL, raw_id=m.raw_id
            )
        else:
            old.period_end = max(old.period_end, end)
    return list(out.values())


@dataclass
class Connecticut:
    abbr: str = "ct"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:ct/government"
    source: str = "ct-ose-lobby"
    ends_when_refused: bool = True  # see live.py
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    page: int = socrata.PAGE
    # One run's answers: the description, and the dataset, which every year shares.
    _run: Any = None
    _about: About | Exception | None = None
    _rows: tuple[list[Member], list[Unsure], int, str] | Exception | None = None

    def slices(self, floor: int, today: date) -> list[str]:
        return [str(y) for y in range(floor, today.year + 1)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _described(self, fetch: Fetcher) -> About:
        if self._run != fetch.run.id:
            self._run, self._about, self._rows = fetch.run.id, None, None
        if self._about is None:
            try:
                self._about = about(fetch.get(ABOUT).body)
            except Exception as err:  # noqa: BLE001 - raised below, to this year and the others
                self._about = err
        if isinstance(self._about, Exception):
            raise SourceError(str(self._about)) from self._about
        return self._about

    def _dataset(self, fetch: Fetcher) -> tuple[list[Member], list[Unsure], int, str]:
        """The in-house registrations, the unread rows, the dataset's row count and the pages'
        digest, read once."""
        if self._rows is None:
            try:
                pages, bodies = socrata.read(fetch, HOST, DATASET, GROUP, [], WHERE, self.page)
                found, firm, unsure = members(pages)
                unread = len(unsure)
                total = sum(int(r[socrata.ROWS]) for rows, _ in pages for r in rows)
                fetch.run.counts["firm_members_unnamed"] += firm
                fetch.run.counts["lines_unread"] += unread
                if unread > UNREAD_MAX or not found:
                    raise SourceError(f"{DATASET}: {unread} rows cannot be read, {len(found)} can")
                self._rows = found, unsure, total, digest_of(*bodies)
            except Exception as err:  # noqa: BLE001
                self._rows = err
        if isinstance(self._rows, Exception):
            raise SourceError(str(self._rows)) from self._rows
        return self._rows

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year = int(slice_id)
        said = self._described(fetch)
        if year not in said.years:  # another period than the dataset's: stored rows stay
            return None
        if last.get("stamp") == said.stamp and "digest" in last:
            fetch.unchanged = True
            return None
        found, unsure, total, pages = self._dataset(fetch)
        if outside := [m for m in found if m.registered.year > max(said.years)]:
            raise SourceError(f"{DATASET}: {len(outside)} rows registered after its own period")
        digest = digest_of(VERSION, str(year), pages)
        counted = {"registrations": total}
        state = {"stamp": said.stamp, "rows": counted}
        if digest == last.get("digest"):
            return Slice(digest, state, lambda: [])
        inventory.check_rows(slice_id, last.get("rows", {}), counted, self.allow_loss)
        keep = keeper(unsure)
        # What an unread row may be about stays whole as stored: its readable rows alone would
        # replace it with less.
        return Slice(
            digest,
            state,
            lambda: [r for r in reports(found, year) if not (keep and keep(r.source_key))],
            keep,
        )
