"""Seed rows for core.jurisdictions, core.chambers, and Congress sessions.

The importers upsert the rows they need from these tables (decision 0005). An existing row is
never overwritten, so a row that another importer wrote first stays as it is, except that a
chamber with no stored seat count takes the count from SEATS (decision 0110). A count a state
adapter read from the legislature's own site stays.

Only fields this table is sure of are filled: seats are set for Congress and every state
chamber, from each state's constitution and statutes; term lengths for Congress, Washington, and
Arkansas, and left null elsewhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

US = "ocd-jurisdiction/country:us/government"


@dataclass(frozen=True)
class State:
    abbr: str
    name: str
    fips: str
    timezone: str  # the capital's zone; legislative dates use it (rule 7)
    legislature: str
    kind: str = "state"


STATES: tuple[State, ...] = (
    State("al", "Alabama", "01", "America/Chicago", "Alabama Legislature"),
    State("ak", "Alaska", "02", "America/Juneau", "Alaska Legislature"),
    State("az", "Arizona", "04", "America/Phoenix", "Arizona State Legislature"),
    State("ar", "Arkansas", "05", "America/Chicago", "Arkansas General Assembly"),
    State("ca", "California", "06", "America/Los_Angeles", "California State Legislature"),
    State("co", "Colorado", "08", "America/Denver", "Colorado General Assembly"),
    State("ct", "Connecticut", "09", "America/New_York", "Connecticut General Assembly"),
    State("de", "Delaware", "10", "America/New_York", "Delaware General Assembly"),
    State(
        "dc",
        "District of Columbia",
        "11",
        "America/New_York",
        "Council of the District of Columbia",
        "district",
    ),
    State("fl", "Florida", "12", "America/New_York", "Florida Legislature"),
    State("ga", "Georgia", "13", "America/New_York", "Georgia General Assembly"),
    State("hi", "Hawaii", "15", "Pacific/Honolulu", "Hawaii State Legislature"),
    State("id", "Idaho", "16", "America/Boise", "Idaho Legislature"),
    State("il", "Illinois", "17", "America/Chicago", "Illinois General Assembly"),
    State("in", "Indiana", "18", "America/Indiana/Indianapolis", "Indiana General Assembly"),
    State("ia", "Iowa", "19", "America/Chicago", "Iowa General Assembly"),
    State("ks", "Kansas", "20", "America/Chicago", "Kansas Legislature"),
    State("ky", "Kentucky", "21", "America/New_York", "Kentucky General Assembly"),
    State("la", "Louisiana", "22", "America/Chicago", "Louisiana Legislature"),
    State("me", "Maine", "23", "America/New_York", "Maine Legislature"),
    State("md", "Maryland", "24", "America/New_York", "Maryland General Assembly"),
    State("ma", "Massachusetts", "25", "America/New_York", "Massachusetts General Court"),
    State("mi", "Michigan", "26", "America/Detroit", "Michigan Legislature"),
    State("mn", "Minnesota", "27", "America/Chicago", "Minnesota Legislature"),
    State("ms", "Mississippi", "28", "America/Chicago", "Mississippi Legislature"),
    State("mo", "Missouri", "29", "America/Chicago", "Missouri General Assembly"),
    State("mt", "Montana", "30", "America/Denver", "Montana Legislature"),
    State("ne", "Nebraska", "31", "America/Chicago", "Nebraska Legislature"),
    State("nv", "Nevada", "32", "America/Los_Angeles", "Nevada Legislature"),
    State("nh", "New Hampshire", "33", "America/New_York", "New Hampshire General Court"),
    State("nj", "New Jersey", "34", "America/New_York", "New Jersey Legislature"),
    State("nm", "New Mexico", "35", "America/Denver", "New Mexico Legislature"),
    State("ny", "New York", "36", "America/New_York", "New York State Legislature"),
    State("nc", "North Carolina", "37", "America/New_York", "North Carolina General Assembly"),
    State("nd", "North Dakota", "38", "America/Chicago", "North Dakota Legislative Assembly"),
    State("oh", "Ohio", "39", "America/New_York", "Ohio General Assembly"),
    State("ok", "Oklahoma", "40", "America/Chicago", "Oklahoma Legislature"),
    State("or", "Oregon", "41", "America/Los_Angeles", "Oregon Legislative Assembly"),
    State("pa", "Pennsylvania", "42", "America/New_York", "Pennsylvania General Assembly"),
    State("ri", "Rhode Island", "44", "America/New_York", "Rhode Island General Assembly"),
    State("sc", "South Carolina", "45", "America/New_York", "South Carolina General Assembly"),
    State("sd", "South Dakota", "46", "America/Chicago", "South Dakota Legislature"),
    State("tn", "Tennessee", "47", "America/Chicago", "Tennessee General Assembly"),
    State("tx", "Texas", "48", "America/Chicago", "Texas Legislature"),
    State("ut", "Utah", "49", "America/Denver", "Utah State Legislature"),
    State("vt", "Vermont", "50", "America/New_York", "Vermont General Assembly"),
    State("va", "Virginia", "51", "America/New_York", "Virginia General Assembly"),
    State("wa", "Washington", "53", "America/Los_Angeles", "Washington State Legislature"),
    State("wv", "West Virginia", "54", "America/New_York", "West Virginia Legislature"),
    State("wi", "Wisconsin", "55", "America/Chicago", "Wisconsin Legislature"),
    State("wy", "Wyoming", "56", "America/Denver", "Wyoming Legislature"),
    State(
        "pr",
        "Puerto Rico",
        "72",
        "America/Puerto_Rico",
        "Legislative Assembly of Puerto Rico",
        "territory",
    ),
)
BY_ABBR = {s.abbr: s for s in STATES}
BY_FIPS = {s.fips: s for s in STATES}

# Congressional seats also exist for these island areas (TIGER CD files include them).
ISLAND_AREAS = {"60": "as", "66": "gu", "69": "mp", "78": "vi"}
FIPS_TO_POSTAL = {s.fips: s.abbr for s in STATES} | ISLAND_AREAS

ASSEMBLY = {"ca", "nv", "ny"}

# Voting seats per chamber, (upper, lower), as each state's constitution and statutes set them
# for the 2025-2026 term (decision 0110). Nebraska and D.C. have one chamber. Puerto Rico is
# left out: its constitution adds seats for the minority after each election. Maine's House
# also seats non-voting representatives of tribes, who hold no seat here.
SEATS: dict[str, tuple[int, int] | int] = {
    "al": (35, 105), "ak": (20, 40), "az": (30, 60), "ar": (35, 100), "ca": (40, 80),
    "co": (35, 65), "ct": (36, 151), "de": (21, 41), "fl": (40, 120), "ga": (56, 180),
    "hi": (25, 51), "id": (35, 70), "il": (59, 118), "in": (50, 100), "ia": (50, 100),
    "ks": (40, 125), "ky": (38, 100), "la": (39, 105), "me": (35, 151), "md": (47, 141),
    "ma": (40, 160), "mi": (38, 110), "mn": (67, 134), "ms": (52, 122), "mo": (34, 163),
    "mt": (50, 100), "ne": 49, "nv": (21, 42), "nh": (24, 400), "nj": (40, 80),
    "nm": (42, 70), "ny": (63, 150), "nc": (50, 120), "nd": (47, 94), "oh": (33, 99),
    "ok": (48, 101), "or": (30, 60), "pa": (50, 203), "ri": (38, 75), "sc": (46, 124),
    "sd": (35, 70), "tn": (33, 99), "tx": (31, 150), "ut": (29, 75), "vt": (30, 150),
    "va": (40, 100), "wa": (49, 98), "wv": (34, 100), "wi": (33, 99), "wy": (31, 62),
    "dc": 13,
}  # fmt: skip
DELEGATES = {"md", "va", "wv"}


@dataclass(frozen=True)
class Chamber:
    id: str
    jurisdiction_id: str
    kind: str
    name: str
    member_title: str
    seats: int | None = None
    term_years: int | None = None


def jurisdiction_id(state: State) -> str:
    return f"ocd-jurisdiction/country:us/{state.kind}:{state.abbr}/government"


def state_chambers(state: State) -> list[Chamber]:
    jur = jurisdiction_id(state)
    a = state.abbr
    count = SEATS.get(a)
    single = count if isinstance(count, int) else None
    seats = count if isinstance(count, tuple) else (None, None)
    if a == "ne":
        return [Chamber("ne-legislature", jur, "unicameral", "Legislature", "Senator", single)]
    if a == "dc":
        return [Chamber("dc-council", jur, "unicameral", "Council", "Councilmember", single)]
    if a in ASSEMBLY:
        lower = ("Assembly", "Assemblymember")
    elif a == "nj":
        lower = ("General Assembly", "Assemblymember")
    elif a == "wi":
        lower = ("Assembly", "Representative")
    elif a in DELEGATES:
        lower = ("House of Delegates", "Delegate")
    else:
        lower = ("House of Representatives", "Representative")
    terms = {"wa": (4, 2), "ar": (4, 2), "nj": (None, 2)}.get(a, (None, None))
    return [
        Chamber(f"{a}-upper", jur, "upper", "Senate", "Senator", seats[0], terms[0]),
        Chamber(f"{a}-lower", jur, "lower", lower[0], lower[1], seats[1], terms[1]),
    ]


US_CHAMBERS = [
    Chamber("us-lower", US, "lower", "House of Representatives", "Representative", 435, 2),
    Chamber("us-upper", US, "upper", "Senate", "Senator", 100, 6),
]


def ensure_us(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name)"
        " values (%s, 'federal', 'United States', 'us', null, 'America/New_York',"
        " 'United States Congress') on conflict (id) do nothing",
        (US,),
    )
    _chambers(conn, US_CHAMBERS)


def ensure_state(conn: Any, abbr: str) -> list[Chamber]:
    state = BY_ABBR[abbr]
    conn.cursor().execute(
        "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name)"
        " values (%s, %s, %s, %s, %s, %s, %s) on conflict (id) do nothing",
        (
            jurisdiction_id(state),
            state.kind,
            state.name,
            state.abbr,
            state.fips,
            state.timezone,
            state.legislature,
        ),
    )
    chambers = state_chambers(state)
    _chambers(conn, chambers)
    return chambers


def _chambers(conn: Any, chambers: list[Chamber]) -> None:
    """Insert each chamber that is missing, then give a stored chamber with no seat count the
    count from SEATS (decision 0110). `on conflict do update ... where` would lock the stored
    row even when its `where` is false, until the caller's transaction ends, so about 40
    adapters waited behind a people run that held it (K-311, decision 0384). `do nothing` and
    an update that matches no row take no row lock."""
    cur = conn.cursor()
    for c in chambers:
        cur.execute(
            "insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats,"
            " term_years) values (%s, %s, %s, %s, %s, %s, %s) on conflict (id) do nothing",
            (c.id, c.jurisdiction_id, c.kind, c.name, c.member_title, c.seats, c.term_years),
        )
        if c.seats is not None and not cur.rowcount:
            cur.execute(
                "update core.chambers set seats = %s where id = %s and seats is null",
                (c.seats, c.id),
            )


def congress_dates(congress: int) -> tuple[date, date]:
    """A Congress runs from noon January 3 of an odd year to noon January 3 two years later
    (Twentieth Amendment, from the 74th Congress on)."""
    if congress < 74:
        raise ValueError("Congress numbers before the 74th have other start dates")
    start = 1789 + 2 * (congress - 1)
    return date(start, 1, 3), date(start + 2, 1, 3)


def ordinal(n: int) -> str:
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def ensure_congress(conn: Any, congress: int) -> str:
    """Upserts the Congress's session row and returns its id."""
    ensure_us(conn)
    start, end = congress_dates(congress)
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'congress', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (US, str(congress), f"{ordinal(congress)} Congress", start, end),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (US, str(congress)),
    )
    return str(cur.fetchone()[0])
