"""The source capability registry (K-175, decision 0265).

For each ingestion source, the data types it provides, and for each jurisdiction in the seed
(backfill/seed.py: 50 states, D.C., Puerto Rico, and Congress), which sources serve it. A data
type no source of a jurisdiction provides is an accepted gap only when ACCEPTED_GAPS gives the
reason; tests/test_k175_coverage.py fails on a jurisdiction with a capability neither provided
nor explained, and on a fast adapter (fast/registry.py) missing from SOURCES.

The nightly coverage job (coverage/job.py) reads this registry: a coverage cell short of its
expected value is a 'gap' (no alert) when the capability behind it is an accepted gap here, and
'missing' (an alert) when a source is supposed to provide it. So a source that claims a data type
and stops delivering it shows up the next night.
"""

from __future__ import annotations

from dataclasses import dataclass

from kestrel_ingest.backfill.seed import SEATS, STATES
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS as OPENSTATES

CAPABILITIES = (
    "bills",
    "versions",
    "text",
    "actions",
    "sponsors",
    "roll_calls",
    "member_casts",
    "committees",
    "committee_members",
    "members",
    "seat_totals",
    "district_shapes",
)

ALL_STATES = "*states"  # every state, D.C., and Puerto Rico in the seed
OPENSTATES_JURISDICTIONS = "*openstates"  # every jurisdiction the Open States dump covers

BILL_SOURCE = frozenset({"bills", "versions", "text", "actions", "sponsors"})
WITH_VOTES = BILL_SOURCE | {"roll_calls", "member_casts"}
VOTES_ONLY = frozenset({"roll_calls", "member_casts"})


@dataclass(frozen=True)
class Source:
    id: str  # ingest.runs.adapter, or the fast adapter's source id
    jurisdictions: tuple[str, ...]  # abbreviations, or ALL_STATES / OPENSTATES_JURISDICTIONS
    provides: frozenset[str]
    note: str = ""  # what it leaves out, and why


def _s(id: str, abbr: str, provides: frozenset[str] | set[str], note: str = "") -> Source:
    return Source(id, (abbr,), frozenset(provides), note)


SOURCES: tuple[Source, ...] = (
    # Every state: Open States for bills and votes, its people repository for members, the
    # constitutions and statutes for seat counts (backfill/seed.py SEATS), Census TIGER shapes.
    Source(
        "openstates",
        (OPENSTATES_JURISDICTIONS,),
        WITH_VOTES | {"committees"},
        "No committee rosters; votes only where its scrapers read them.",
    ),
    Source("openstates-people", (OPENSTATES_JURISDICTIONS,), frozenset({"members"})),
    # Committee rosters (K-171, decision 0264): openstates/people for every state, D.C., and
    # Puerto Rico but Washington, whose WSLWS roster writes its own; congress-legislators for
    # Congress. A chamber the volunteer listing leaves out still shows short, and alerts.
    Source(
        "openstates-people-committees",
        tuple(s.abbr for s in STATES if s.abbr != "wa"),
        frozenset({"committees", "committee_members"}),
    ),
    Source(
        "congress-legislators-committees",
        ("us",),
        frozenset({"committees", "committee_members"}),
    ),
    Source(
        "seed", (ALL_STATES, "us"), frozenset({"seat_totals"}), "Puerto Rico has no fixed count."
    ),
    Source("census-tiger", (ALL_STATES, "us"), frozenset({"district_shapes"})),
    # Congress.
    _s("govinfo-billstatus", "us", BILL_SOURCE | {"committees"}),
    _s("us-votes", "us", VOTES_ONLY),
    _s("congress-legislators", "us", {"members"}),
    _s("us-schedules", "us", {"committees"}, "Hearings; committees named on the schedules."),
    _s("us-house-floor", "us", set(), "Early action hints only."),
    _s("us-senate-floor", "us", set(), "Early action hints only."),
    _s("us-senate-press", "us", set(), "Early action hints only."),
    # Fast adapters (fast/registry.py) and the roll call feeds beside them.
    _s("ak-basis", "ak", WITH_VOTES),
    _s("al-alison", "al", WITH_VOTES),
    _s("ar-arkleg-bills", "ar", BILL_SOURCE),
    _s("ar-arkleg-votes", "ar", VOTES_ONLY | {"seat_totals"}),
    _s("az-legservice", "az", BILL_SOURCE, "Roll calls stay with Open States (decision 0540)."),
    _s("ca-leginfo", "ca", WITH_VOTES, "Text from the pubinfo bulk files."),
    _s("co-leg", "co", WITH_VOTES - {"text"}, "robots.txt disallows the version downloads."),
    _s("ct-cga", "ct", WITH_VOTES | {"committees"}),
    _s("dc-council", "dc", set(), "committee hearings only (K-516)"),
    _s("de-legis", "de", WITH_VOTES),
    _s("fl-flhouse", "fl", WITH_VOTES),
    _s("ga-legis", "ga", WITH_VOTES),
    _s("hi-capitol", "hi", WITH_VOTES),
    _s("ia-legis", "ia", WITH_VOTES),
    _s("id-legislature", "id", WITH_VOTES),
    _s("il-ilga", "il", BILL_SOURCE, "No roll calls; Open States reads them."),
    _s("in-iga", "in", BILL_SOURCE, "Member votes are only in PDFs, which Open States reads."),
    _s("ks-kslegislature", "ks", WITH_VOTES),
    _s("ky-lrc", "ky", WITH_VOTES),
    _s("la-legis", "la", WITH_VOTES),
    _s("ma-malegislature-bills", "ma", BILL_SOURCE),
    _s("ma-malegislature-votes", "ma", VOTES_ONLY),
    _s("md-mgaleg", "md", WITH_VOTES),
    _s("me-legislature", "me", {"bills", "actions", "sponsors", "roll_calls", "member_casts"}),
    _s("mi-legislature", "mi", BILL_SOURCE),
    _s("mn-revisor", "mn", BILL_SOURCE),
    _s("mn-legislature-votes", "mn", VOTES_ONLY | {"seat_totals"}),
    _s(
        "mo-legislature",
        "mo",
        BILL_SOURCE,
        "House XML gives totals only; the journals name the members (mo-legislature-journal).",
    ),
    _s(
        "mo-legislature-journal",
        "mo",
        {"member_casts"},
        "Casts from the House and Senate journals, on roll calls Open States stored (K-350).",
    ),
    _s("ms-billstatus", "ms", WITH_VOTES),
    _s("mt-legmt", "mt", WITH_VOTES),
    _s("nc-ncleg", "nc", WITH_VOTES),
    _s("nd-legis", "nd", WITH_VOTES | {"committees"}),
    _s("ne-legislature", "ne", WITH_VOTES),
    _s("nh-gencourt", "nh", {"bills", "actions", "sponsors", "roll_calls", "member_casts"}),
    _s("nj-njleg-bills", "nj", BILL_SOURCE),
    _s("nj-njleg-votes", "nj", VOTES_ONLY | {"seat_totals"}),
    _s("nm-nmlegis", "nm", WITH_VOTES | {"committees"}),
    _s("nv-nelis", "nv", WITH_VOTES),
    _s("ny-nysenate", "ny", WITH_VOTES | {"committees"}),
    _s("oh-solar", "oh", WITH_VOTES | {"committees"}),
    _s("ok-okhouse", "ok", VOTES_ONLY | {"seat_totals"}, "House floor roll calls only."),
    _s("or-olis", "or", WITH_VOTES | {"committees"}),
    _s("pa-palegis", "pa", BILL_SOURCE),
    _s("pa-palegis-votes", "pa", VOTES_ONLY),
    _s(
        "pr-sutra",
        "pr",
        {"bills", "versions", "actions", "sponsors", "roll_calls"},
        "Vote counts only; robots.txt disallows the SutraFiles text.",
    ),
    _s("ri-rilegislature", "ri", {"versions", "text", "roll_calls", "member_casts"}),
    _s("sc-statehouse", "sc", BILL_SOURCE, "robots.txt disallows votehistory.php."),
    _s("sd-legislature", "sd", WITH_VOTES),
    _s("tx-tlo", "tx", BILL_SOURCE),
    _s(
        "ut-legislature",
        "ut",
        BILL_SOURCE | {"roll_calls", "committees"},
        "Counts only; robots.txt disallows svotes.jsp.",
    ),
    _s("va-lis", "va", BILL_SOURCE),
    _s("vt-legislature-milestones", "vt", set(), "Early action hints only."),
    _s("vt-legislature-votes", "vt", VOTES_ONLY),
    _s(
        "wa-wslws",
        "wa",
        WITH_VOTES | {"committees", "committee_members", "members", "seat_totals"},
    ),
    _s("wi-legis", "wi", WITH_VOTES),
    _s("wv-wvlegis", "wv", set(), "committee hearings only (K-516)"),
    _s("wy-wyoleg", "wy", WITH_VOTES | {"committees"}),
)

# Data types no source of a jurisdiction provides, with the reason. The coverage job marks a
# cell short for one of these a 'gap' and sends no alert.
ACCEPTED_GAPS: dict[tuple[str, str], str] = {
    ("pr", "seat_totals"): (
        "Puerto Rico's constitution adds minority seats after each election, so there is no"
        " fixed seat count."
    ),
    ("pr", "text"): "robots.txt disallows SUTRA's text files (sutra.oslpr.org/SutraFiles).",
    ("co", "text"): "robots.txt disallows leg.colorado.gov's version downloads.",
    ("dc", "district_shapes"): "Census TIGER publishes no legislative districts for D.C.",
}


def _abbrs() -> list[str]:
    return [s.abbr for s in STATES] + ["us"]


def serves(source: Source, abbr: str) -> bool:
    for j in source.jurisdictions:
        if j == abbr:
            return True
        if j == ALL_STATES and abbr != "us":
            return True
        if j == OPENSTATES_JURISDICTIONS and abbr in OPENSTATES:
            return True
    return False


@dataclass(frozen=True)
class Capability:
    name: str
    sources: tuple[str, ...]  # the sources that provide it; empty for a gap
    reason: str | None  # why no source provides it, for an accepted gap

    @property
    def provided(self) -> bool:
        return bool(self.sources)


def jurisdiction_capabilities(abbr: str) -> dict[str, Capability]:
    """Each capability for one jurisdiction: the sources that provide it, or the accepted gap."""
    out: dict[str, Capability] = {}
    for cap in CAPABILITIES:
        sources = tuple(s.id for s in SOURCES if serves(s, abbr) and cap in s.provides)
        if abbr == "pr" and cap == "seat_totals":
            sources = ()  # SEATS leaves Puerto Rico out
        reason = ACCEPTED_GAPS.get((abbr, cap))
        if sources and reason is None and (abbr, cap) in ACCEPTED_GAPS:
            reason = ACCEPTED_GAPS[(abbr, cap)]
        out[cap] = Capability(cap, () if reason else sources, reason)
    return out


def unexplained() -> list[tuple[str, str]]:
    """(jurisdiction, capability) pairs that no source provides and no reason explains."""
    return [
        (abbr, c.name)
        for abbr in _abbrs()
        for c in jurisdiction_capabilities(abbr).values()
        if not c.provided and not c.reason
    ]


def registry_rows() -> list[dict[str, object]]:
    """The registry as rows, for the audit's printed grid."""
    return [
        {"jurisdiction": abbr, "capability": c.name, "sources": list(c.sources), "reason": c.reason}
        for abbr in _abbrs()
        for c in jurisdiction_capabilities(abbr).values()
    ]


assert set(SEATS) <= {s.abbr for s in STATES}
