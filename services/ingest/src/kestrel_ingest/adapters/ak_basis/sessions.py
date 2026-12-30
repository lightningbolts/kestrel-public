"""Alaska's reference rows and session dates (K-136, decision 0240).

Bills number per Legislature, so the numbering session is the Legislature: '34' for the 34th
(2025 to 2026), as Open States names it. BASIS lists each Legislature's regular and special
sessions with their dates (the sessions resource). They become dated child sessions of the
Legislature ('34-2nd-regular', '34-1st-special'), which is what tells the live runner and the
health check that Alaska is in session (decision 0107): between sessions, the runner reads its
change list once a day.

Written by the normalizer (the only writer of core) with `on conflict`, so whichever source
loads Alaska first creates the rows; a corrected date in BASIS moves a child session's dates.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from kestrel_ingest.adapters.ak_basis.parse import AK
from kestrel_ingest.backfill.seed import ensure_state, ordinal

_TITLE = re.compile(r"^(\d+)(?:st|nd|rd|th) (Regular|Special) Session$")


def child_identifier(legislature: int, title: str) -> tuple[str, str]:
    """('34-2nd-regular', 'regular') for '2nd Regular Session'."""
    m = _TITLE.match(title)
    if not m:
        raise ValueError(f"not an Alaska session title: {title!r}")
    kind = m[2].lower()
    return f"{legislature}-{ordinal(int(m[1]))}-{kind}", kind


def legislature_name(legislature: int, first_year: int) -> str:
    return f"{ordinal(legislature)} Legislature ({first_year}-{first_year + 1})"


def ensure_ak(
    conn: Any, legislature: int, dates: list[tuple[str, date, date]] | None = None
) -> dict[str, int]:
    """Alaska, its two chambers, the Legislature's numbering session, and (with `dates`, from
    `parse.session_dates`) its dated sessions. Returns how many child rows changed."""
    ensure_state(conn, "ak")
    cur = conn.cursor()
    first_year = 1957 + 2 * legislature
    starts = [d[1] for d in dates or []]
    ends = [d[2] for d in dates or []]
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'biennium', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (
            AK,
            str(legislature),
            legislature_name(legislature, first_year),
            min(starts, default=None),
            max(ends, default=None),
        ),
    )
    changed = 0
    for title, start, end in dates or []:
        identifier, kind = child_identifier(legislature, title)
        cur.execute(
            "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
            " bill_numbering, start_date, end_date)"
            " select %s, id, %s, %s, %s, false, %s, %s from core.sessions"
            " where jurisdiction_id = %s and identifier = %s"
            " on conflict (jurisdiction_id, identifier) do update"
            " set start_date = excluded.start_date, end_date = excluded.end_date"
            " where (sessions.start_date, sessions.end_date)"
            " is distinct from (excluded.start_date, excluded.end_date)",
            (
                AK,
                identifier,
                f"{ordinal(legislature)} Legislature, {title}",
                kind,
                start,
                end,
                AK,
                str(legislature),
            ),
        )
        changed += cur.rowcount or 0
    conn.commit()
    return {"session_dates_changed": changed}
