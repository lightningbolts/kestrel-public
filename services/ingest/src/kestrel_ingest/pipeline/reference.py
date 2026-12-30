"""Reference rows a bill needs before it can be stored: jurisdiction, chambers, session.

Written by the normalizer (the only writer of core) with `on conflict do nothing`, so whichever
source loads a jurisdiction first creates the rows, and a second source changes nothing.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest.identity import WA

WA_JURISDICTION = {
    "id": WA,
    "kind": "state",
    "name": "Washington",
    "abbr": "wa",
    "fips": "53",
    "timezone": "America/Los_Angeles",
    "legislature_name": "Washington State Legislature",
}

WA_CHAMBERS = [
    # id, kind, name, member_title, seats, term_years
    ("wa-lower", "lower", "House of Representatives", "Representative", 98, 2),
    ("wa-upper", "upper", "Senate", "Senator", 49, 4),
]

# Regular sessions with their official dates, by biennium. A dated child row is what tells the
# live runners and the health check that Washington is in session (decision 0020); a biennium
# with a dated regular child counts only through its children (decision 0107). The session
# dates loader (adapters/wa_wslws/sessions.py) dates every biennium and its sessions from the
# Legislature's table; this entry keeps the 2027 session dated even before that loader runs.
# 2027: convenes January 11, sine die April 25 (day 105), from
# https://leg.wa.gov/bills-meetings-and-session/session/, checked 2026-11-20. docs/decisions/0023.
WA_REGULAR_SESSIONS: dict[str, tuple[str, date, date]] = {
    "2027-2028": ("2027", date(2027, 1, 11), date(2027, 4, 25)),
}

# Official civic links (spec section 8, decision 0009), each opened by hand on the checked date.
# The code is the record: change a link here, and the next run updates core.civic_links.
# {bill} is the base number. The comment form serves only the current biennium (decision 0023).
WA_CIVIC_LINKS_CHECKED = date(2026, 11, 20)
WA_CIVIC_LINKS: list[tuple[str, str, str]] = [
    ("comment_form", "https://app.leg.wa.gov/pbc/bill/{bill}", "Comment on this bill"),
    ("testimony_signup", "https://app.leg.wa.gov/csi", "Committee Sign-In (CSI)"),
    (
        "voter_registration",
        "https://olvr.votewa.gov/OLVR2024/Landing.aspx",
        "Register to vote (VoteWA)",
    ),
    (
        "ballot_lookup",
        "https://voter.votewa.gov/portal2023/login.aspx",
        "VoteWA voter portal",
    ),
    (
        "election_office",
        "https://www.sos.wa.gov/elections/voters/voter-registration/county-elections-offices",
        "County elections offices",
    ),
]


def ensure_wa(conn: Any, biennium_identifier: str) -> None:
    """Washington, its two chambers, one biennium such as '2025-2026', and the biennium's dated
    regular sessions from WA_REGULAR_SESSIONS."""
    cur = conn.cursor()
    j = WA_JURISDICTION
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name)"
        " values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
        (j["id"], j["kind"], j["name"], j["abbr"], j["fips"], j["timezone"], j["legislature_name"]),
    )
    for cid, kind, name, title, seats, years in WA_CHAMBERS:
        cur.execute(
            "insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats,"
            " term_years) values (%s, %s, %s, %s, %s, %s, %s) on conflict do nothing",
            (cid, WA, kind, name, title, seats, years),
        )
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict do nothing",
        (WA, biennium_identifier, f"{biennium_identifier} Regular Session"),
    )
    regular = WA_REGULAR_SESSIONS.get(biennium_identifier)
    if regular is not None:
        identifier, start, end = regular
        # Same shape as the Open States child sessions: kind 'regular', bill numbers belong to
        # the biennium, hidden from session lists (parent_id is set).
        cur.execute(
            "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
            " bill_numbering, start_date, end_date)"
            " select %s, id, %s, %s, 'regular', false, %s, %s from core.sessions"
            " where jurisdiction_id = %s and identifier = %s"
            " on conflict (jurisdiction_id, identifier) do nothing",
            (WA, identifier, f"{identifier} Regular Session", start, end, WA, biennium_identifier),
        )
    for kind, pattern, label in WA_CIVIC_LINKS:
        cur.execute(
            "insert into core.civic_links (jurisdiction_id, kind, url_pattern, label, checked_on)"
            " values (%s, %s, %s, %s, %s) on conflict (jurisdiction_id, kind) do update set"
            " url_pattern = excluded.url_pattern, label = excluded.label,"
            " checked_on = excluded.checked_on"
            " where (civic_links.url_pattern, civic_links.label, civic_links.checked_on)"
            " is distinct from (excluded.url_pattern, excluded.label, excluded.checked_on)",
            (WA, kind, pattern, label, WA_CIVIC_LINKS_CHECKED),
        )
    conn.commit()
