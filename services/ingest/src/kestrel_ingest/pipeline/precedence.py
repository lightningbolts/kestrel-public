"""Source precedence when two sources publish one bill (spec section 5, decision 0014).

"The fast adapter is primary for its state. The Open States run for that state only fills
fields that the fast adapter lacks, and the action hash removes duplicates."

`pipeline/commit.py` applies these rules; this module only names the primary source per
jurisdiction and the bill fields a secondary source may fill.
"""

from __future__ import annotations

from kestrel_ingest.fast.registry import action_owners, primary_sources

# Jurisdiction -> the source that owns its bills: each fast adapter in `fast.registry`
# (decision 0149). A state with no entry has one source in practice (Open States); when two
# sources still meet there, neither overrides the other's child rows and the last one to change
# the bill sets its fields.
PRIMARY_SOURCE: dict[str, str] = primary_sources()

# Jurisdictions whose primary source words every action its own way and lists the whole
# history, so the action hash cannot remove another source's duplicates (decision 0234). There a
# secondary source adds no actions, and the primary's first write of a bill retires the
# actions another source wrote, without events.
ACTION_OWNERS: frozenset[str] = frozenset(action_owners())

# core.bills columns a secondary source may set, only while the stored value is null or empty.
# The stage and the identifier are never filled: the primary always has them.
FILLABLE_FIELDS: tuple[str, ...] = (
    "origin_chamber_id",
    "title",
    "short_title",
    "description",
    "classification",
    "subjects",
    "introduced_on",
    "last_action_on",
    "executive_action",
    "enacted_on",
    "effective_on",
    "session_law_cite",
)


# Jurisdiction -> a legislature's own roll call feed (decision 0092) that outranks the bill
# source for roll calls. The feed takes over a roll call the bill source wrote first (same
# chamber, date, ayes, and nays) without announcing it again, and the bill source then adds
# only the roll calls the feed lacks (decision 0095).
ROLL_CALL_SOURCE: dict[str, str] = {
    "ocd-jurisdiction/country:us/state:ar/government": "ar-arkleg",
    "ocd-jurisdiction/country:us/state:ma/government": "ma-malegislature",
    "ocd-jurisdiction/country:us/state:nj/government": "nj-njleg",
    "ocd-jurisdiction/country:us/state:mn/government": "mn-legislature",
    "ocd-jurisdiction/country:us/state:vt/government": "vt-legislature",
    # The Pennsylvania votes feeds (K-108, decision 0225), beside the Bill History XML.
    "ocd-jurisdiction/country:us/state:pa/government": "pa-palegis-votes",
    # The Alabama fast adapter's roll calls, stored under their own raw source so a bill
    # snapshot (which carries no votes) never removes them (K-120, decision 0236).
    "ocd-jurisdiction/country:us/state:al/government": "al-alison-votes",
    # The Kansas fast adapter writes roll calls apart from the bill (K-123, decision 0166).
    "ocd-jurisdiction/country:us/state:ks/government": "ks-kslegislature",
    # The Iowa House and Senate journals, read by the Iowa fast adapter (K-131, decision 0162).
    "ocd-jurisdiction/country:us/state:ia/government": "ia-legis-journal",
    "ocd-jurisdiction/country:us/state:ok/government": "ok-okhouse",  # House floor (K-152)
    "ocd-jurisdiction/country:us/state:ri/government": "ri-rilegislature",
    # The Georgia fast adapter's roll calls, under their own raw source (K-115, decision 0309).
    "ocd-jurisdiction/country:us/state:ga/government": "ga-legis-votes",
    # The Missouri House and Senate journals: member names for the roll calls Open States
    # stored with counts only (K-350, decision 0421).
    "ocd-jurisdiction/country:us/state:mo/government": "mo-legislature-journal",
    # The Texas House and Senate journals: the casts of the roll calls Open States stored with
    # its list labels as names or with no names (K-354, decision 0425).
    "ocd-jurisdiction/country:us/state:tx/government": "tx-tlo-journal",
}


# Jurisdiction -> a legislature's own text index (decision 0187) that adds versions to bills
# another source owns. The bill source then adds no version whose document (its file name, any
# host) the feed already lists for the bill, so one document is announced once.
VERSION_SOURCE: dict[str, str] = {
    "ocd-jurisdiction/country:us/state:ri/government": "ri-rilegislature",
}


def version_source(jurisdiction_id: str) -> str | None:
    return VERSION_SOURCE.get(jurisdiction_id)


def doc_name(url: str) -> str:
    """A version document's file name, lower case, so one PDF under two hosts or schemes is one
    document ('http://webserver.rilin.state.ri.us/BillText26/HouseText26/H7008A.pdf' ->
    'h7008a.pdf')."""
    return url.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0].split("#", 1)[0].lower()


def roll_call_source(jurisdiction_id: str) -> str | None:
    return ROLL_CALL_SOURCE.get(jurisdiction_id)


def primary_source(jurisdiction_id: str) -> str | None:
    return PRIMARY_SOURCE.get(jurisdiction_id)


def owns_actions(jurisdiction_id: str) -> bool:
    return jurisdiction_id in ACTION_OWNERS


def is_primary(source: str, jurisdiction_id: str) -> bool:
    return PRIMARY_SOURCE.get(jurisdiction_id) == source
