"""Which session numbers a state's bills (AGENTS.md rule 6), one rule per state.

The bill key uses the numbering session: the session within which a bill number names one
bill. Open States splits some legislatures into yearly and special sessions that share one
numbering, and then one bill appears once per Open States session. A state's rule maps each
Open States session to its numbering session, so those copies become one core bill.

Only rules checked against the state's own numbering are listed. A state with no entry uses
each Open States session as its own numbering session, and `python -m
kestrel_ingest.openstates.report` lists the identifiers that repeat across a state's sessions
so the next rule can be checked and added. See docs/decisions/0004-k03-openstates-backfill.md.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kestrel_ingest.identity import wa_biennium


@dataclass(frozen=True)
class OsSession:
    identifier: str
    name: str
    classification: str  # 'primary' or 'special'
    start_date: str  # 'YYYY-MM-DD' or ''
    end_date: str


@dataclass(frozen=True)
class NumberingSession:
    identifier: str
    name: str
    kind: str  # core.sessions.kind


def _year(session: OsSession) -> int:
    for text in (session.start_date, session.identifier):
        match = re.match(r"(\d{4})", text)
        if match:
            return int(match[1])
    raise ValueError(f"no year in Open States session {session.identifier!r}")


def last_year(session: OsSession) -> int | None:
    """The last calendar year an Open States session covers: its end date's year, else its
    start year. None when the session gives no year at all (Alaska's '27' in the 2026-11 dump)."""
    match = re.match(r"(\d{4})", session.end_date or "")
    if match:
        return int(match[1])
    try:
        return _year(session)
    except ValueError:
        return None


# A special session's name (decision 0116). The dashboards' SQL uses the same test, `~*
# '\mspecial session\M'` (kestrel_ml.dashboards.figures.SESSION_KIND).
SPECIAL_NAME = re.compile(r"\bspecial session\b", re.I)
# A special session's identifier in the Open States dump: '_ss' (Georgia), 'ss1' (Indiana,
# Oklahoma), or 's' and a number ('2025s1', '2024S3'). All 148 identifiers in the 2026-11 staging
# dump that match name a special or extraordinary session, and no regular one matches: Alabama's
# '2025rs' and Kentucky's '2026RS' end in s, but not in s and a number.
SPECIAL_IDENTIFIER = re.compile(r"(?:_ss\d*|ss\d+|s\d+)$", re.I)


def is_special(classification: str, identifier: str, name: str) -> bool:
    """A special session, even when Open States leaves it unclassified (Georgia's 2026_ss) or
    files it as primary (Minnesota's 2025s1)."""
    return (
        classification == "special"
        or bool(SPECIAL_NAME.search(name))
        or bool(SPECIAL_IDENTIFIER.search(identifier))
    )


def own_session(session: OsSession) -> NumberingSession:
    """Default: the Open States session numbers its own bills."""
    if is_special(session.classification, session.identifier, session.name):
        kind = "special"
    else:
        start, end = session.start_date[:4], session.end_date[:4]
        kind = "biennium" if start and end and end > start else "regular"
    return NumberingSession(session.identifier, session.name, kind)


def washington(session: OsSession) -> NumberingSession:
    """Washington numbers every measure, special sessions included, per biennium."""
    biennium = wa_biennium(_year(session))
    return NumberingSession(biennium, f"{biennium} Biennium", "biennium")


@dataclass(frozen=True)
class Term:
    """A legislature that numbers its bills across a two-year term, so a bill not finished in
    the first year carries over with its number (decision 0389). Open States files these
    states one session per year, and stored each carried-over bill twice."""

    first_year_odd: bool  # the term starts in an odd year (2025-2026), else an even one
    body: str  # the legislature's name, for the term session's name
    # The bill types whose numbers run across the term, checked against the state's own
    # numbering. Any other type keeps the numbering of its year: Hawaii numbers resolutions
    # per year (HCR 4 of 2026 was introduced on 2026-01-23), and a type not checked is not
    # guessed.
    types: frozenset[str]


TERMS: dict[str, Term] = {
    # The 60th Legislature (2025-2026): new bills of 2026 start at HB 3021 and SB 1427, and the
    # 2026 roll calls on SB 122, SB 382 and HB 1370 are on bills of 2025.
    "ok": Term(True, "Legislature", frozenset({"HB", "SB"})),
    # The 2026 status reports list bills introduced in 2025 (HB 328, SB 99) under their numbers,
    # and the Senate's 2026 bills start at SB 2001 (2025's end at SB 1669).
    "hi": Term(True, "Legislature", frozenset({"HB", "SB"})),
    # The General Court (2025-2026): the 2026 LSR table holds the retained 2025 requests under
    # their 2025 numbers, and the new 2026 ones start at HB 1000, SB 400, CACR 9, HCR 12, HR 19.
    "nh": Term(True, "General Court", frozenset({"HB", "SB", "CACR", "HCR", "HR"})),
    # The General Assembly continues bills from the even year to the odd year: every 2027 bill
    # that shares a 2026 number (443) is a continued bill with the same title, and the new ones
    # start above 2026's last (HB 1532, SB 837, SR 173).
    "va": Term(False, "General Assembly", frozenset({"HB", "SB", "HJ", "SJ", "SR"})),
}


def term_years(term: Term, year: int) -> tuple[int, int]:
    start = year if (year % 2 == 1) == term.first_year_odd else year - 1
    return start, start + 1


def term_session(abbr: str, year: int) -> NumberingSession:
    """The numbering session of the term a regular session year belongs to."""
    term = TERMS[abbr]
    start, end = term_years(term, year)
    return NumberingSession(f"{start}-{end}", f"{start}-{end} {term.body}", "biennium")


def carryover(abbr: str) -> Callable[[OsSession], NumberingSession]:
    """A state in TERMS: each regular annual session to its term; a special session keeps
    its own numbering."""

    def rule(session: OsSession) -> NumberingSession:
        if is_special(session.classification, session.identifier, session.name):
            return own_session(session)
        try:
            year = _year(session)
        except ValueError:
            return own_session(session)
        return term_session(abbr, year)

    return rule


RULES: dict[str, Callable[[OsSession], NumberingSession]] = {
    "wa": washington,
    **{abbr: carryover(abbr) for abbr in TERMS},
}


def numbering_session(abbr: str, session: OsSession) -> NumberingSession:
    return RULES.get(abbr, own_session)(session)


def key_session(abbr: str, numbering: str, os_session: str, bill_type: str) -> str:
    """The session a bill's key names: its numbering session, except for a bill type a term
    state numbers per year (a Hawaii resolution), which keeps its Open States session."""
    term = TERMS.get(abbr)
    if term is None or bill_type in term.types:
        return numbering
    return os_session


def year_key_session(abbr: str, year: int, bill_type: str) -> str:
    """For a fast adapter that reads a term state's regular session `year`: the session its
    bill of `bill_type` is keyed by, the same one the Open States rule gives (AGENTS.md rule 6)."""
    term = TERMS[abbr]
    return term_session(abbr, year).identifier if bill_type in term.types else str(year)


def year_numbers_own_bills(abbr: str) -> bool:
    """A term state's annual session still numbers the types outside the term's (decision
    0389), so it stays `bill_numbering` as a child of the term."""
    return abbr in TERMS


def ensure_term(cur: Any, jurisdiction_id: str, abbr: str, year: int) -> str:
    """The term session of a regular session year, and the year's own row as its child (made
    when missing, moved under the term when it stood alone). Returns the term's identifier.
    Dates are left to the Open States runner (decision 0107)."""
    term = term_session(abbr, year)
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict (jurisdiction_id, identifier)"
        " do nothing",
        (jurisdiction_id, term.identifier, term.name),
    )
    cur.execute(
        "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
        " bill_numbering) select %s, t.id, %s, %s, 'regular', true from core.sessions t"
        " where t.jurisdiction_id = %s and t.identifier = %s"
        " on conflict (jurisdiction_id, identifier) do update set parent_id = excluded.parent_id"
        " where sessions.parent_id is null and sessions.kind = 'regular'",
        (jurisdiction_id, str(year), f"{year} Regular Session", jurisdiction_id, term.identifier),
    )
    return term.identifier
