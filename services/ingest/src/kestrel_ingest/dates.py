"""Legislative dates (AGENTS.md rule 7).

A legislative date is stored as `date` in the jurisdiction's own time zone
(core.jurisdictions.timezone). Only fetch and detection times are `timestamptz`.
"""

from __future__ import annotations

import re
from collections.abc import Set as AbstractSet
from datetime import date, datetime
from zoneinfo import ZoneInfo

# A date written in an action's own words: '3/27/24', '03/27/2024'. Not part of a longer run of
# digits and slashes (a docket number, a fraction).
_WRITTEN = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")


def legislative_date(moment: datetime, timezone: str) -> date:
    """The calendar date of `moment` in the jurisdiction's time zone.

    `moment` must carry its offset or zone. A naive time is rejected, because the date it falls
    on depends on a zone the caller has not named. An adapter whose source publishes local
    times without an offset attaches the jurisdiction's zone first:
    `naive.replace(tzinfo=ZoneInfo(timezone))`.
    """
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("legislative_date needs a time with a time zone, not a naive time")
    return moment.astimezone(ZoneInfo(timezone)).date()


def _written_dates(text: str) -> list[date]:
    out = []
    for m in _WRITTEN.finditer(text):
        year = int(m[3])
        if len(m[3]) == 2:  # the pivot strptime's %y uses: 00-68 is 20xx, 69-99 is 19xx
            year += 2000 if year < 69 else 1900
        try:
            out.append(date(year, int(m[1]), int(m[2])))
        except ValueError:
            continue
    return out


def year_from_description(acted_on: date, description: str, years: AbstractSet[int]) -> date:
    """`acted_on`, or the date the action's own description writes when the two differ only in
    the year and only the description's year is one of the session's `years` (K-250).

    A source that reads a two-digit year from a separate date column can land a year off: West
    Virginia's HB 5348 of 2024 had 'Approved by Governor 3/27/24' dated 2028-03-27. The month
    and day agree, so the description dates the action, and 2028 is outside the 2024 session.
    Anything less certain keeps the source's date: future dates are often real (an effective
    date), and a description can be the one in error ('Approved by Governor 2/8/2028', dated
    2024-02-08, is kept), so a date is changed only when the stored year is outside the
    session and exactly one written date inside it has the same month and day.
    """
    if not years or acted_on.year in years:
        return acted_on
    found = {
        d
        for d in _written_dates(description)
        if (d.month, d.day) == (acted_on.month, acted_on.day) and d.year in years
    }
    return found.pop() if len(found) == 1 else acted_on
