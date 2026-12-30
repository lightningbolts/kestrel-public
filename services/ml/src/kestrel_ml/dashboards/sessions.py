"""The day a session counts as starting, one rule for every ml query that picks a current session
(K-416, docs/decisions/0474-undated-sessions.md).

Open States leaves some sessions with bills undated (Virginia's 2026-2027, Oklahoma's, Hawaii's
and New Hampshire's 2025-2026, Maine's 133). A session's start is:

1. its `start_date`, when it has one;
2. else 1 January of the year its identifier begins with: '2025-2026' and '2025' start
   2025-01-01, and '20262E' (a special session of 2026) 2026-01-01;
3. else the day its bills first acted, so of two undated sessions named otherwise the one whose
   bills began acting last is the newer (Maine's '133' after '132').

A session with none of these (no date, no year, no bill actions) has no start and is never
current for a figure. `figure_session`, the audit's dry run, and the bill menus'
`CURRENT_SESSION` all order sessions by this start.
"""

from __future__ import annotations


def session_start(s: str) -> str:
    """The SQL date a session counts as starting. `s` is the core.sessions alias."""
    return (
        f"coalesce({s}.start_date,"
        f" case when {s}.identifier ~ '^(19|20)[0-9]{{2}}'"
        f" then make_date(left({s}.identifier, 4)::int, 1, 1) end,"
        " (select min(fa.acted_on) from core.bills b"
        "   cross join lateral (select acted_on from core.bill_actions a"
        "     where a.bill_id = b.id and a.removed_at is null order by acted_on limit 1) fa"
        f"  where b.session_id = {s}.id and b.removed_at is null))"
    )
