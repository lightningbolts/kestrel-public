"""BillSnapshot: what an adapter's parse step returns (spec section 5, step 2).

A snapshot is the whole bill as one source sees it at one fetch: bill fields, actions,
versions, sponsors, votes, and hearings. It holds no fetch metadata, so two fetches of an
unchanged bill give equal snapshots and equal content hashes (step 3).

Every source returns this model (the Washington fast adapter, the Open States backfill, and
the govinfo BILLSTATUS import), and the normalizer (kestrel_ingest.pipeline.commit) is the
only code that turns it into core rows and events (AGENTS.md rule 2, decision 0008).
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
)

Stage = Literal[
    "introduced",
    "in_committee",
    "passed_committee",
    "passed_origin",
    "in_second_chamber",
    "passed_both",
    "to_executive",
    "enacted",
    "vetoed",
    "dead",
]

# Every Open Civic Data action classification (the stage machine in section 5 reads some of
# them; the rest are for display), plus 'concurrence' and 'reconsideration', which the
# Washington adapter sets.
ActionClass = Literal[
    "filing",
    "introduction",
    "reading-1",
    "reading-2",
    "reading-3",
    "receipt",
    "referral",
    "referral-committee",
    "committee-passage",
    "committee-passage-favorable",
    "committee-passage-unfavorable",
    "committee-failure",
    "passage",
    "failure",
    "withdrawal",
    "substitution",
    "deferral",
    "concurrence",
    "reconsideration",
    "amendment-introduction",
    "amendment-passage",
    "amendment-withdrawal",
    "amendment-failure",
    "amendment-amendment",
    "amendment-deferral",
    "executive-receipt",
    "executive-signature",
    "executive-veto",
    "executive-veto-line-item",
    "veto-override-passage",
    "veto-override-failure",
    "became-law",
]

# A paired member is recorded on a side but not counted in its tally (Wisconsin's Assembly,
# K-371, decision 0441).
CastPosition = Literal[
    "aye", "nay", "present", "not_voting", "excused", "absent", "paired_aye", "paired_nay"
]
# A committee report is signed, not voted: a signature is never an aye or a nay (rule 9).
SignaturePosition = Literal["do_pass", "do_not_pass", "without_recommendation", "refer"]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ActionSnap(_Model):
    acted_on: date
    chamber_id: str | None  # 'wa-lower', 'wa-upper'; None for the executive or other actors
    actor: Literal["chamber", "committee", "executive", "other"] = "chamber"
    description: str
    classification: tuple[ActionClass, ...] = ()
    committee_source_key: str | None = None  # a CommitteeSnap.source_key in the same snapshot
    # The committee as the action's own text names it, when the source gives no committee id:
    # an acronym ('TR') or a name ('Transportation'). The committer matches it, one to one,
    # against the committees of the action's chamber, preferring those that sat in the bill's
    # session (decisions 0118, 0308).
    committee_ref: str | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_ref(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Left out when empty, so a snapshot with no ref hashes as it did before the field
        # existed: no source without refs rewrites its bills (rule 4).
        data: dict[str, Any] = handler(self)
        if data.get("committee_ref") is None:
            data.pop("committee_ref", None)
        return data


class VersionSnap(_Model):
    source_version_key: str  # stable id from the source, never the URL alone
    version_label: str
    note: str | None = None
    version_date: date | None = None
    url: str
    media_type: str | None = None


class SponsorSnap(_Model):
    name_raw: str
    # 'floor': the member who carries the bill on one chamber's floor (Idaho, Utah; decision 0434)
    kind: Literal["primary", "cosponsor", "requester", "floor"]
    ordinal: int
    person_id: str | None = None  # core.people id, when the normalizer can match one
    # What the committer matches a person by when person_id is None (decision 0102): the
    # source's own member id (WSLWS sponsor Id, through core.person_source_ids), the Open
    # States person id (core.people.ocd_person_id), and the chamber the sponsor sits in.
    source_member_id: str | None = None
    ocd_person_id: str | None = None
    chamber_id: str | None = None
    # Dates the source gives (BILLSTATUS sponsorship and withdrawal dates). When the source
    # gives none, the committer uses the day it saw the change.
    added_on: date | None = None
    removed_on: date | None = None


class CastSnap(_Model):
    name_raw: str
    position: CastPosition | SignaturePosition
    person_id: str | None = None
    ocd_person_id: str | None = None  # matched to core.people.ocd_person_id when person_id is None
    source_member_id: str | None = None  # the source's own member id (WSLWS MemberId)


class VoteSnap(_Model):
    source_key: str
    chamber_id: str
    committee_source_key: str | None = None
    # The body's printed name when the feed supplies no organization id. Link metadata
    # stays outside the bill hash, so a new match never changes the bill.
    committee_ref: str | None = Field(default=None, exclude=True)
    voted_on: date
    voted_at: AwareDatetime | None = None  # only when the source gives a time
    # Derived display order, excluded from snapshot hashes and fixture serialization.
    day_seq: int | None = Field(default=None, exclude=True)
    motion: str
    motion_kind: Literal[
        "passage",
        "amendment",
        "committee",
        "procedural",
        "concurrence",
        "override",
        "cloture",
        "reconsider",
        "other",
    ]
    direction: Literal[-1, 1] | None = None
    threshold: Literal[
        "majority_elected",
        "majority_voting",
        "majority_committee",
        "two_thirds_elected",
        "two_thirds_present",
        "three_fifths_elected",
        "sixty_percent_voting",
        "other",
    ]
    record_kind: Literal["roll_call", "voice", "committee_report", "unrecorded"] = "roll_call"
    result: Literal["pass", "fail"] | None = None
    reported_counts: dict[str, int] = Field(default_factory=dict)  # as the source printed them
    casts: tuple[CastSnap, ...] = ()
    # The source's names did not add up to its counts, so the casts were left out: the vote
    # fails the count check and its alerts wait for review. Kept out of the content hash.
    count_failed: bool = Field(default=False, exclude=True)


class HearingItemSnap(_Model):
    item_kind: Literal["public_hearing", "executive_action", "work_session", "other"]
    description: str | None = None


class HearingSnap(_Model):
    source_key: str
    chamber_id: str | None
    committee_source_key: str | None = None
    committee_name: str | None = None
    kind: Literal["committee", "joint_committee", "work_session", "floor", "other"] = "committee"
    starts_at: AwareDatetime
    location: str | None = None
    status: Literal["scheduled", "changed", "cancelled", "held"] = "scheduled"
    agenda_url: str | None = None
    items: tuple[HearingItemSnap, ...] = ()


class CommitteeSnap(_Model):
    source_key: str  # core.committees.source_key: 'govinfo/hsag00', an Open States org id
    name: str
    chamber_id: str | None = None  # None for a joint committee
    kind: Literal["policy", "fiscal", "rules", "other"] = "other"
    classification: Literal["committee", "subcommittee", "joint", "select", "conference"] = (
        "committee"
    )
    parent_source_key: str | None = None  # for a subcommittee


RelationKind = Literal["companion", "replaces", "replaced_by", "prior_session", "other"]


class RelatedBillSnap(_Model):
    """A bill the source names as related to this one (core.bill_relations, decision 0381).
    The committer resolves the stored bill by identity (rule 6): the related bill's numbering
    session, bill type, and base number, in the snapshot's jurisdiction. `bill_type` and
    `base_number` are None when the source's identifier could not be read; the row then keeps
    only the identifier."""

    identifier: str  # as the source wrote it: 'SB 2'
    kind: RelationKind
    session_identifier: str | None = None  # core.sessions.identifier of the numbering session
    bill_type: str | None = None
    base_number: int | None = None


FiscalLinkSource = Literal[
    "md-dls",
    "nj-ols",
    "pa-approp",
    "ia-lsa",
    "la-lfo",
    "ne-lfo",
    "ky-lrc",
    "ks-dob",
    "de-cg",
    "id-sop",
    "nm-lfc",
    "mo-oversight",
    "ct-ofa",  # decision 0530 (K-478) from here on
    "il-agency",
    "mi-hfa",
    "mi-sfa",
    "oh-lsc",
    # K-477, decision 0529
    "nc-frd",
    "sc-rfa",
    "va-dpb",
    "wi-lrb",
    "az-jlbc",  # K-496, decision 0546
]


class FiscalLinkSnap(_Model):
    """A fiscal note the bill's own source names, which Kestrel links to but does not read
    (decision 0517): one `link_only` row of core.fiscal_note_packages. The committer keys it by
    (source, source_key) and writes no event, as for the CBO links (decision 0301)."""

    source: FiscalLinkSource  # the fiscal office: core.fiscal_note_packages.source
    source_key: str  # the office's own name for the note: '2026RS/hb0001'
    title: str  # as the source labels it: 'Fiscal and Policy Note (Revised)'
    url: str
    version_key: str | None = None  # the version the note costs, when the source says
    published_on: date | None = None


class BillSnapshot(_Model):
    source: str  # 'wa-wslws', 'openstates', 'govinfo'
    source_key: str  # the source's own key: '2025-26/HB 1710'
    # More keys from the same source that name this bill: Open States lists one Washington
    # bill once per yearly session, and those copies are one bill (rule 6).
    other_source_keys: tuple[str, ...] = ()
    jurisdiction_id: str
    session_identifier: str  # core.sessions.identifier of the numbering session: '2025-2026'
    bill_type: str
    base_number: int
    identifier: str  # display form without a version prefix: 'HB 1710'
    origin_chamber_id: str | None
    title: str
    short_title: str | None = None
    description: str | None = None
    classification: tuple[str, ...] = ()
    subjects: tuple[str, ...] = ()
    introduced_on: date | None = None
    effective_on: date | None = None
    session_law_cite: str | None = None
    actions: tuple[ActionSnap, ...] = ()
    versions: tuple[VersionSnap, ...] = ()
    sponsors: tuple[SponsorSnap, ...] = ()
    votes: tuple[VoteSnap, ...] = ()
    # Source keys of votes the source lists but whose pages could not be read this time: the
    # commit leaves their stored rows as they are instead of removing them (K-254, decision
    # 0326). Kept out of the content hash.
    votes_unread: tuple[str, ...] = Field(default=(), exclude=True)
    hearings: tuple[HearingSnap, ...] = ()
    committees: tuple[CommitteeSnap, ...] = ()  # committees the actions and votes point at
    # Bills the source names as related: a companion, a replacement, a prior session's bill
    # (decision 0381). Left out of the dump when empty (below), so a source that gives none
    # hashes its bills as before.
    related_bills: tuple[RelatedBillSnap, ...] = ()
    # Fiscal notes the source names on the bill (decision 0517). Left out of the dump when empty,
    # so a source that names none hashes its bills as before.
    fiscal_links: tuple[FiscalLinkSnap, ...] = ()
    # Inputs to the stage machine (pipeline.stage) beyond the actions:
    unicameral: bool = False  # a one-house legislature: passage there is final passage
    simple_resolution: bool = False  # one chamber's measure: passed_origin is final
    session_ended: bool = False  # the numbering session is over: a bill short of final dies

    @model_serializer(mode="wrap")
    def _omit_empty_related(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        # Left out when empty, so a snapshot with no related bills hashes as it did before the
        # field existed: no source without them rewrites its bills (rule 4, decision 0381).
        data: dict[str, Any] = handler(self)
        if not data.get("related_bills"):
            data.pop("related_bills", None)
        if not data.get("fiscal_links"):
            data.pop("fiscal_links", None)
        return data
