"""Washington session dates from the Legislature's own table (decision 0107).

The session pace panel counts days from a biennium's start, against the same day of the three
bienniums before, so every Washington biennium row needs its dates. WSLWS has no call that
gives them. The Legislative Information Center publishes "History of session dates", a PDF
table of every session since 1889 with the day it convened and the day it adjourned, on
leg.wa.gov (no key, robots.txt allows it). Rows marked with a star are planned dates "not yet
official"; they are stored too, so the next biennium has a start date before it starts, and the
next edition of the table corrects them.

For each biennium already in core.sessions (and the current one, which `ensure_wa` makes):

* the biennium row gets the first regular session's convening day and the last session's
  adjournment day;
* each regular and extra session becomes a dated child row ('2025', '2025 Regular Session';
  '2025-1st-special', '2025 1st Special Session'), like the Open States child sessions.

A biennium with dated children is in session only while one of its children is (decision
0107), so the biennium's dates never make the interim count as in session.

    python -m kestrel_ingest.adapters.wa_wslws.sessions

Writes no events. A second run with the same table changes nothing but the run log.
"""

from __future__ import annotations

import io
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from pypdf import PdfReader

from kestrel_ingest.adapters.wa_wslws.adapter import Fetcher, FetchFailed
from kestrel_ingest.adapters.wa_wslws.parse import SOURCE, biennium_identifier
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import ensure_child_session, set_session_dates
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run, store_raw

# The edition of June 2026. A new edition gets a new address; change it here when it does.
SESSION_DATES_URL = "https://leg.wa.gov/media/zabdgzzy/history-of-session-dates_2026.pdf"

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    )
}
_DAY = r"(★\s*)?([A-Z][a-z]+)\.?\s+(\d{1,2}),\s+(\d{4})\*?"
# '2025 Regular Jan. 13, 2025 April 27, 2025 105', '2017 2nd Extra session May 23, 2017 ...'.
# The 1970s 'Reconvened' rows are not sessions of their own and are left out.
_ROW = re.compile(
    rf"^(\d{{4}})\s+(Regular|(?:(\d)(?:st|nd|rd|th)\s+)?Extra session)\s+{_DAY}\s+{_DAY}\s+\d+\s*$",
    re.M,
)


@dataclass(frozen=True)
class SessionDates:
    year: int
    kind: str  # 'regular' or 'special'
    number: int  # 1 for the regular session and the first extra session, 2 for the second, ...
    convened: date
    adjourned: date
    official: bool  # False for a row the table marks with a star

    @property
    def identifier(self) -> str:
        if self.kind == "regular":
            return str(self.year)
        return f"{self.year}-{_ordinal(self.number)}-special"

    @property
    def name(self) -> str:
        if self.kind == "regular":
            return f"{self.year} Regular Session"
        return f"{self.year} {_ordinal(self.number)} Special Session"

    @property
    def biennium(self) -> str:
        """'2025-26' for 2025 and 2026."""
        start = self.year if self.year % 2 else self.year - 1
        return f"{start}-{(start + 1) % 100:02d}"


@dataclass(frozen=True)
class Biennium:
    identifier: str  # '2025-2026'
    start: date
    end: date
    sessions: tuple[SessionDates, ...]


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _day(month: str, day: str, year: str) -> date:
    return date(int(year), _MONTHS[month[:3].lower()], int(day))


def parse_session_dates(pdf: bytes) -> list[SessionDates]:
    """Every regular and extra session row in the table, in the table's order."""
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf)).pages)
    out = []
    for m in _ROW.finditer(text):
        year, label, nth, star1, m1, d1, y1, star2, m2, d2, y2 = m.groups()
        regular = label == "Regular"
        out.append(
            SessionDates(
                year=int(year),
                kind="regular" if regular else "special",
                number=1 if regular else int(nth or 1),
                convened=_day(m1, d1, y1),
                adjourned=_day(m2, d2, y2),
                official=not (star1 or star2),
            )
        )
    return out


def bienniums(rows: Iterable[SessionDates]) -> dict[str, Biennium]:
    """The sessions grouped by biennium, keyed by the core.sessions identifier. A biennium
    starts on the day its odd year's regular session convened and ends on the day its last
    session adjourned."""
    groups: dict[str, list[SessionDates]] = {}
    for r in rows:
        groups.setdefault(biennium_identifier(r.biennium), []).append(r)
    out = {}
    for ident, sessions in groups.items():
        first_year = int(ident[:4])
        opening = [s for s in sessions if s.kind == "regular" and s.year == first_year]
        start = min(s.convened for s in opening or sessions)
        out[ident] = Biennium(
            ident,
            start,
            max(s.adjourned for s in sessions),
            tuple(sorted(sessions, key=lambda s: s.convened)),
        )
    return out


def fetch_session_dates(client: Fetcher) -> RawObject:
    resp = client.get(SESSION_DATES_URL)
    if resp.status != 200:
        raise FetchFailed(f"{SESSION_DATES_URL}: HTTP {resp.status}")
    part = RawPart(
        "session-dates",
        SESSION_DATES_URL,
        datetime.now(UTC),
        resp.status,
        resp.media_type,
        resp.body,
    )
    return RawObject(RawRef(SOURCE, "session-dates", {}), (part,))


def load_session_dates(conn: Any, pdf: bytes, current: str) -> dict[str, int]:
    """Date every stored Washington biennium in the table, and the `current` one ('2025-26'),
    with its child sessions. Commits."""
    ensure_wa(conn, biennium_identifier(current))
    table = bienniums(parse_session_dates(pdf))
    cur = conn.cursor()
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and kind = 'biennium'"
        " and parent_id is null",
        (WA,),
    )
    stored = {str(r[0]) for r in cur.fetchall()}
    counts = {"bienniums": 0, "bienniums_dated": 0, "sessions_dated": 0}
    for ident in sorted(stored & table.keys()):
        b = table[ident]
        counts["bienniums"] += 1
        counts["bienniums_dated"] += set_session_dates(cur, WA, ident, b.start, b.end)
        for s in b.sessions:
            counts["sessions_dated"] += ensure_child_session(
                cur, WA, ident, s.identifier, s.name, s.kind, s.convened, s.adjourned
            )
    conn.commit()
    return counts


def run_session_dates(
    conn: Any, client: Fetcher, store: RawStore, current: str, kind: RunKind = "backfill"
) -> dict[str, int]:
    """One logged run: fetch, store the PDF raw first (rule 3), then load. The run is a
    backfill run, so it never counts as a live success for the adapter's health."""
    run_id = start_run(conn, SOURCE, WA, kind)
    try:
        raw = fetch_session_dates(client)
        store_raw(conn, store, run_id, raw)
        counts = load_session_dates(conn, raw.parts[0].body, current)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "session-dates", "error": str(e)}])
        raise
    finish_run(conn, run_id, "succeeded", counts, [])
    return counts


def main(argv: list[str]) -> int:
    from kestrel_ingest.adapters.wa_wslws.live import (
        _normalizer_url,
        _store,
        current_biennium,
        local_today,
    )
    from kestrel_ingest.db import connect
    from kestrel_ingest.http import PoliteClient, live_user_agent

    if argv:
        print("usage: python -m kestrel_ingest.adapters.wa_wslws.sessions", file=sys.stderr)
        return 2
    client = PoliteClient(live_user_agent())  # refuses to start without the rule 13 settings
    conn = connect(_normalizer_url())
    try:
        counts = run_session_dates(
            conn, client, _store(), current_biennium(local_today(datetime.now(UTC)))
        )
    finally:
        conn.close()
    print(f"wa-wslws session dates: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
