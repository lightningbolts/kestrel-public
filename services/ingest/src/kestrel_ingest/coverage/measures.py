"""The coverage measures (K-175, decision 0265): one read-only SQL query that returns every cell
of the grid, jurisdiction x chamber x measure, before reasons are applied.

The same query runs in the nightly job (coverage/job.py) and in the read-only production audit
(`python -m kestrel_ingest.coverage --audit-sql` prints it with the day filled in, for the
Supabase SQL editor; `--audit` runs it in a read-only transaction).

The session measured is the jurisdiction's most recent top-level session that has started and
has bills, so a seeded future session or an empty special session is never the one counted. The
days measures count from the newest action or floor roll call on or before the day.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# The dashboard panels a legislature shows (kestrel_ml.dashboards.panels STATE_PANELS, plus party
# unity and the summary); tests/test_k175_coverage.py checks these against kestrel_ml.
DASHBOARD_PANELS = (
    "makeup",
    "pace",
    "topics",
    "bottlenecks",
    "passage_time",
    "sponsors",
    "sponsor_success",
    "bipartisan",
    "committees",
    "unity",
    "summary",
)

# Each national map mode (apps/web/lib/map/modes.ts MODES) and the figure measure it draws from
# the legislature's dashboard; the test checks the keys against modes.ts. The Senate mode reads
# U.S. senators' seat labels, so it is checked once, on Congress.
MAP_MODES: dict[str, str] = {
    "bills": "introduced",
    "recent": "acted_7d",
    "pace": "actions_per_week",
    "enacted": "enactment_rate",
    "velocity": "median_days",
    "bipartisan": "bipartisan_share",
    "topics": "top_topic",
    "legislators": "seats",
    "senate": "seats",
    "representation": "residents_per_seat",
}

# The map modes that draw K-594's precomputed law counts (ml.law_counts) or the workspace's own
# panels, not a dashboard figure, so the coverage job has no figure cell to check for them
# (decision 0622). The test checks MAP_MODES and these together against modes.ts.
LAW_MAP_MODES: tuple[str, ...] = ("orders", "hearings", "statutes", "workspace")

# Each legislator score on a district map (modes.ts SCORES), with the figure measure behind it.
SCORES: dict[str, str] = {
    "unity": "unity",
    "missed_rate": "missed_rate",
    "cosponsor_bipartisan": "cosponsor_bipartisan",
}


@dataclass(frozen=True)
class Measure:
    name: str
    capability: str | None  # the capability (coverage/capabilities.py) the cell depends on
    expected: float | None  # the value the cell must reach; None: taken from the row
    at_most: bool = False  # True when the value must stay at or under `expected`
    share: bool = False  # a share from 0 to 1; a fall of more than DROP_SHARE is a drop
    words: str = ""


MEASURES: dict[str, Measure] = {
    m.name: m
    for m in (
        Measure("bills", "bills", 1, words="Bills in the session"),
        Measure("versions_text", "text", 0.9, share=True, words="Share of versions with text"),
        Measure("actions", "actions", 0.99, share=True, words="Share of bills with an action"),
        Measure(
            "sponsors_linked",
            "sponsors",
            0.9,
            share=True,
            words="Share of prime sponsors matched to a member or committee",
        ),
        Measure("roll_calls", "roll_calls", 1, words="Floor roll calls in the session"),
        Measure(
            "casts_linked",
            "member_casts",
            0.95,
            share=True,
            words="Share of roll call casts linked to a member",
        ),
        Measure("committees", "committees", 1, words="Active committees"),
        Measure(
            "committees_with_members",
            "committee_members",
            0.9,
            share=True,
            words="Share of active committees with members this session",
        ),
        Measure("seats_sitting", "members", None, words="Members sitting against the seats"),
        Measure(
            "district_seats", "district_shapes", None, words="Seats in the districts in effect"
        ),
        Measure(
            "days_since_action", "actions", 14, at_most=True, words="Days since the last action"
        ),
        Measure(
            "days_since_vote",
            "roll_calls",
            21,
            at_most=True,
            words="Days since the last floor roll call",
        ),
        Measure("panel", None, 1, words="Dashboard panel has figures"),
        Measure("map_mode", None, 1, words="National map mode has its figure"),
        Measure("score", None, 1, words="District map score has figures"),
    )
}

# Members sitting may fall this far under the seats before the cell is short (vacancies).
SEATS_SITTING_FLOOR = 0.9
DROP_SHARE = 0.05  # a share that falls more than 5 points is a drop
DROP_COUNT = 0.10  # a count that falls more than 10% is a drop

# U.S. House districts outside the 50 states: the delegates of D.C., Puerto Rico, and the island
# areas hold no voting seat (TIGER GEOID state FIPS).
NON_STATE_FIPS = ("11", "72", "60", "66", "69", "78")

SQL = (Path(__file__).parent / "measures.sql").read_text()


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def query(today: str = "%s") -> str:
    """The measures query. With the default, `today` is a driver parameter; the audit passes a
    quoted date literal."""
    return SQL.format(
        today=today,
        non_state=", ".join(_lit(f) for f in NON_STATE_FIPS),
        panels=", ".join(_lit(p) for p in DASHBOARD_PANELS),
        modes=", ".join(f"({_lit(k)}, {_lit(v)})" for k, v in MAP_MODES.items()),
        scores=", ".join(f"({_lit(k)}, {_lit(v)})" for k, v in SCORES.items()),
    )
