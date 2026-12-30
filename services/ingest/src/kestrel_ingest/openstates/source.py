"""Read the Open States tables in `os` with SQL and build BillSnapshots (spec section 5, step 2).

The snapshots are the shared `kestrel_ingest.snapshot` model, and the shared normalizer
(`kestrel_ingest.pipeline.commit`) writes them, as it does for every source (decision 0008).
The stage, executive action, and enactment date come from the shared stage machine at commit.

The reader works one numbering session at a time: every Open States session that maps to it
(kestrel_ingest.openstates.numbering) is read together, so a bill that Open States lists in
two sessions becomes one snapshot. Rows that cannot be read (an unknown identifier, a partial
date) are returned as errors and counted in the run, never guessed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Literal, cast, get_args
from zoneinfo import ZoneInfo

from kestrel_ingest.dates import legislative_date, year_from_description
from kestrel_ingest.identity import BillKey
from kestrel_ingest.openstates.identifiers import (
    NotABill,
    openstates_bill_key,
    parse_openstates_identifier,
)
from kestrel_ingest.openstates.jurisdictions import Jurisdiction
from kestrel_ingest.openstates.numbering import (
    TERMS,
    NumberingSession,
    OsSession,
    key_session,
    last_year,
    numbering_session,
)
from kestrel_ingest.pipeline.committee_refs import is_referral, is_report
from kestrel_ingest.pipeline.legislators import not_a_name, sponsor_name
from kestrel_ingest.pipeline.normalize import action_hash
from kestrel_ingest.pipeline.normalize import clean as normalize_text
from kestrel_ingest.pipeline.vote_committees import FLOOR_MOTION
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastPosition,
    CastSnap,
    CommitteeSnap,
    RelatedBillSnap,
    RelationKind,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)
from kestrel_ingest.version_labels import other_session_url, readable_label

SOURCE = "openstates"


def scrape_url(abbr: str) -> str:
    """The ingest.raw_objects URL of a live scrape's payload (openstates.live). A bill whose
    raw object has this URL came from the live runner, not from the dump."""
    return f"openstates-scrape://{abbr}/bills"


# Open Civic Data action classifications the snapshot model knows. Anything else Open States
# writes is left off the action (it is display only); the action itself is kept.
KNOWN_CLASSES: frozenset[str] = frozenset(get_args(ActionClass))

# The D.C. Council passes a bill at its final reading (K-346, decision 0417). The Open States
# D.C. scraper tags "Final Reading" actions only `reading-3` and its "Final Reading" votes carry
# no `passage` class, so the stage machine and the vote's motion kind add it here. Other
# jurisdictions' third readings are left as the source gives them.
_FINAL_READING = re.compile(r"\s*final reading\b", re.IGNORECASE)


def final_reading(abbr: str, text: str | None) -> bool:
    """A D.C. Council action or motion that is the bill's final reading, its passage."""
    return abbr == "dc" and bool(_FINAL_READING.match(text or ""))


def action_classes(
    abbr: str, description: str | None, cls: Sequence[str]
) -> tuple[ActionClass, ...]:
    """The action's known classifications, with `passage` on a D.C. final reading."""
    kept = tuple(cast(ActionClass, c) for c in cls if c in KNOWN_CLASSES)
    if final_reading(abbr, description) and "passage" not in kept:
        kept += ("passage",)
    return kept


# AGENTS.md rule 9: yea, yes, and Y are aye. Open States options: docs/decisions/0004.
POSITIONS: dict[str, CastPosition] = {
    "yes": "aye",
    "no": "nay",
    "absent": "absent",
    "excused": "excused",
    "not voting": "not_voting",
    "abstain": "present",
    "other": "not_voting",
}

# The chamber a legislature's own roll-call file names, by the file's URL (decision 0335). The
# Illinois scraper keeps that URL as the vote's dedupe_key. Its versions from December 2024 to
# June 2025 compared the Votes page's "Senate" with "SENATE" and filed every Senate roll call
# under the House, so the dump's 6,063 Senate roll calls of the 103rd General Assembly carry the
# House organization. The file's place on ilga.gov (".../votehistory/103/senate/...") is the
# chamber's own record, so it wins over the organization.
_VOTE_FILE_CHAMBERS: dict[str, tuple[re.Pattern[str], dict[str, str]]] = {
    "il": (
        re.compile(r"/votehistory/\d+/(house|senate)/", re.I),
        {"house": "il-lower", "senate": "il-upper"},
    ),
}


def vote_file_chamber(abbr: str, url: str | None) -> str | None:
    """The chamber the roll-call file at `url` belongs to, for a jurisdiction whose file URLs
    name it; None when they do not, or the URL names no chamber."""
    rule = _VOTE_FILE_CHAMBERS.get(abbr)
    if rule is None or not url:
        return None
    m = rule[0].search(url)
    return rule[1][m[1].lower()] if m else None


def vote_file_chamber_states() -> frozenset[str]:
    """The jurisdictions (two-letter codes) whose roll-call file URLs name the chamber."""
    return frozenset(_VOTE_FILE_CHAMBERS)


# Open States relation types (opencivicdata_relatedbill.relation_type) to core.bill_relations
# kinds (decision 0381). Any other type is 'other'.
RELATION_KINDS: dict[str, RelationKind] = {
    "companion": "companion",
    "replaces": "replaces",
    "replaced-by": "replaced_by",
    "prior-session": "prior_session",
}

_YEAR = re.compile(r"(\d{4})")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# The committee an action names among its related entities (decision 0118): the one committee
# organization the scraper resolved, for an action `a`. Scrapers set the action's own
# organization to the chamber and name the committee (a referral, a report) as a related
# entity. Two committees on one action (a referral to two) name none; a name the scraper did
# not resolve to an organization is not guessed.
ACTION_COMMITTEE = (
    "select min(e.organization_id) from os.opencivicdata_billactionrelatedentity e"
    " join os.opencivicdata_organization o on o.id = e.organization_id"
    " where e.action_id = a.id and e.entity_type = 'organization'"
    " and o.classification = 'committee' having count(distinct e.organization_id) = 1"
)


@dataclass(frozen=True)
class Org:
    id: str
    name: str
    classification: str
    parent_id: str | None


@dataclass
class Group:
    """Every Open States session that shares one numbering session."""

    numbering: NumberingSession
    os_sessions: list[tuple[str, OsSession]] = field(default_factory=list)  # (os uuid, session)


@dataclass
class ReadError:
    os_id: str
    reason: str


@dataclass
class SessionRead:
    group: Group
    bills: list[BillSnapshot]
    loose_votes: list[VoteSnap]  # votes on no bill (nominations, rules)
    loose_committees: list[CommitteeSnap]  # committees the loose votes point at
    errors: list[ReadError]
    os_counts: dict[str, int]  # rows read from os: bills, actions, votes


@dataclass(frozen=True)
class OsVersion:
    """One Open States bill version with its links (opencivicdata_billversion and
    opencivicdata_billversionlink). `links` is (url, media_type) pairs, sorted by URL."""

    note: str
    date: str  # YYYY[-MM[-DD]], or ''
    classification: str
    links: tuple[tuple[str, str], ...]


def _is_pdf(url: str, media: str) -> bool:
    return media.lower() == "application/pdf" or url.lower().split("?")[0].endswith(".pdf")


def pick_link(links: Sequence[tuple[str, str]]) -> tuple[str, str | None] | None:
    """The link the text job should fetch: a PDF first (kestrel_ingest.text.fetch reads PDFs),
    then an HTML page, then whatever else the source gives, by URL within each (decision 0057)."""

    def rank(link: tuple[str, str]) -> tuple[int, str]:
        url, media = link
        if _is_pdf(url, media or ""):
            return 0, url
        if (media or "").lower().startswith("text/html"):
            return 1, url
        return 2, url

    usable = [(u, m or "") for u, m in links if u]
    if not usable:
        return None
    url, media = min(usable, key=rank)
    if not media and _is_pdf(url, media):
        media = "application/pdf"
    return url, media or None


def version_snaps(
    versions: Sequence[OsVersion],
    own_years: AbstractSet[int] = frozenset(),
    other_years: AbstractSet[int] = frozenset(),
) -> tuple[VersionSnap, ...]:
    """The bill's versions in date order (decision 0057).

    Open States gives each version a new random id at every import, so the id is not a stable
    key. The key is the version's note and date ("Introduced|2025-01-13"). When two versions
    share both, the one with the earliest chosen URL keeps that key and each later twin adds its
    URL ("Introduced|2025-01-13|https://..."), so a twin that appears later does not rename the
    first. (A twin with an earlier URL would; the committer then keeps the row by its URL, so
    its id and text survive.) A version that two Open States copies of one bill both list
    (carried over) is kept once. A version with no link is left out: the text job would have
    nothing to fetch.

    A link whose folders name a later session of the same legislature (`own_years` are the
    bill's session's years, `other_years` every other session's) is not this bill's, and a
    version with no other link is left out. A label that is a file name becomes words; the key
    keeps the note (decision 0293).
    """
    picked: dict[tuple[str, str, str], tuple[str, date | None, str | None]] = {}
    for v in versions:
        links = [(u, m) for u, m in v.links if not other_session_url(u, own_years, other_years)]
        link = pick_link(links)
        if link is None:
            continue
        url, media = link
        note = normalize_text(v.note)
        when = v.date or ""
        label = readable_label(
            note or normalize_text(v.classification).capitalize() or "Version", url
        )
        version_date = date.fromisoformat(when) if _DATE.match(when) else None
        picked.setdefault((note, when, url), (label, version_date, media))
    first: dict[tuple[str, str], str] = {}
    for note, when, url in sorted(picked):
        first.setdefault((note, when), url)
    out = [
        VersionSnap(
            source_version_key=f"{note}|{when}" + ("" if first[(note, when)] == url else f"|{url}"),
            version_label=label,
            version_date=version_date,
            url=url,
            media_type=media,
        )
        for (note, when, url), (label, version_date, media) in picked.items()
    ]
    out.sort(key=lambda v: (v.version_date or date.max, v.source_version_key))
    return tuple(out)


def parse_os_date(text: str, timezone: str) -> tuple[date, datetime | None]:
    """An Open States date ('2025-01-13' or an ISO time) as a legislative date (rule 7).

    A time with no offset is a local time at the legislature, so the jurisdiction's zone is
    attached (decision 0002, point 8). Partial dates ('2025-01') raise ValueError.
    """
    text = text.strip()
    if _DATE.match(text):
        return date.fromisoformat(text), None
    if len(text) < 16:
        raise ValueError(f"not a full date: {text!r}")
    moment = datetime.fromisoformat(text.replace(" ", "T", 1))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(timezone))
    return legislative_date(moment, timezone), moment


def _rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()]


def read_orgs(conn: Any, jurisdiction_id: str) -> dict[str, Org]:
    rows = _rows(
        conn,
        "select id, name, classification, parent_id from os.opencivicdata_organization"
        " where jurisdiction_id = %s",
        jurisdiction_id,
    )
    return {r[0]: Org(*r) for r in rows}


def read_groups(conn: Any, j: Jurisdiction) -> list[Group]:
    rows = _rows(
        conn,
        "select id::text, identifier, name, classification, start_date, end_date"
        " from os.opencivicdata_legislativesession where jurisdiction_id = %s"
        " order by start_date, identifier",
        j.id,
    )
    groups: dict[str, Group] = {}
    for os_id, *fields in rows:
        session = OsSession(*fields)
        numbering = numbering_session(j.abbr, session)
        groups.setdefault(numbering.identifier, Group(numbering)).os_sessions.append(
            (os_id, session)
        )
    return list(groups.values())


def group_years(group: Group) -> set[int]:
    """Every calendar year the group's sessions cover, from the first start to the last end."""
    years: set[int] = set()
    for _, s in group.os_sessions:
        last = last_year(s)
        first = next(
            (int(m[1]) for t in (s.start_date, s.identifier) if (m := _YEAR.match(t))), last
        )
        if first is not None and last is not None:
            years.update(range(min(first, last), max(first, last) + 1))
    return years


def _iso(text: str) -> date | None:
    return date.fromisoformat(text) if _DATE.match(text or "") else None


def session_dates(group: Group) -> list[tuple[str, date | None, date | None]]:
    """(core.sessions identifier, start, end) for the group's numbering session and for each
    Open States session folded into it, from the dump's dates (decision 0107). The numbering
    session runs from its first session's start to its last session's end."""
    starts = [d for _, s in group.os_sessions if (d := _iso(s.start_date))]
    ends = [d for _, s in group.os_sessions if (d := _iso(s.end_date))]
    out = [(group.numbering.identifier, min(starts, default=None), max(ends, default=None))]
    for _, s in group.os_sessions:
        if s.identifier != group.numbering.identifier:
            out.append((s.identifier, _iso(s.start_date), _iso(s.end_date)))
    return out


Actor = Literal["chamber", "committee", "executive", "other"]
MotionKind = Literal["passage", "amendment", "committee", "override", "other"]


class _Chambers:
    def __init__(self, j: Jurisdiction, orgs: dict[str, Org]) -> None:
        self.j = j
        self.orgs = orgs

    def of(self, org_id: str | None) -> tuple[str | None, Actor, Org | None]:
        """(chamber_id, actor, committee org) for an Open States organization."""
        org = self.orgs.get(org_id or "")
        if org is None:
            return None, "other", None
        if org.classification == "executive":
            return None, "executive", None
        if org.classification == "committee":
            parent = self.orgs.get(org.parent_id or "")
            chamber = self.j.chamber_id(parent.classification) if parent else None
            return chamber, "committee", org
        chamber = self.j.chamber_id(org.classification)
        if chamber is None or chamber.endswith("-joint"):
            return chamber, "other", None
        return chamber, "chamber", None


def _motion_kind(classification: Sequence[str], committee: bool) -> MotionKind:
    kinds = set(classification)
    if committee or any(k.startswith("committee-") for k in kinds):
        return "committee"
    if any(k.startswith("amendment-") for k in kinds):
        return "amendment"
    if "veto-override" in kinds:
        return "override"
    if "passage" in kinds:
        return "passage"
    return "other"


def _q(conn: Any, sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return list(cur.fetchall())


def read_session(
    conn: Any,
    j: Jurisdiction,
    orgs: dict[str, Org],
    group: Group,
    *,
    bill_ids: set[str] | frozenset[str] | None = None,
    all_groups: list[Group] | None = None,
) -> SessionRead:
    ids = [os_id for os_id, _ in group.os_sessions]
    chambers = _Chambers(j, orgs)
    # The years of this session and of the legislature's others, so a link filed under a
    # later session is not taken as this bill's version (decision 0293).
    own_years = group_years(group)
    groups = all_groups if all_groups is not None else read_groups(conn, j)
    other_years = {
        y
        for g in groups
        if g.numbering.identifier != group.numbering.identifier
        for y in group_years(g)
    }
    # Each Open States session's numbering session, for the related bills (decision 0381).
    numbering_of = {s.identifier: g.numbering.identifier for g in groups for _, s in g.os_sessions}
    errors: list[ReadError] = []
    in_sessions = "legislative_session_id = any(%s::uuid[])"

    if bill_ids is not None:
        wanted = sorted(bill_ids)
        if len(ids) > 1:
            bills = _q(
                conn,
                "select id, identifier, title, classification, subject, from_organization_id,"
                " legislative_session_id::text"
                f" from os.opencivicdata_bill where {in_sessions}"
                " and (id = any(%s) or identifier in ("
                "   select identifier from os.opencivicdata_bill"
                f"  where {in_sessions} and id = any(%s)"
                " )) order by id",
                (ids, wanted, ids, wanted),
            )
        else:
            bills = _q(
                conn,
                "select id, identifier, title, classification, subject, from_organization_id,"
                " legislative_session_id::text"
                f" from os.opencivicdata_bill where {in_sessions} and id = any(%s) order by id",
                (ids, wanted),
            )
        target_ids = [row[0] for row in bills]
        bill_where = "b.id = any(%s)"
        bill_params: tuple[Any, ...] = (target_ids,)
        vote_where = "(bill_id = any(%s) or (bill_id is null and " + in_sessions + "))"
        vote_params: tuple[Any, ...] = (target_ids, ids)
        vote_join_where = "(v.bill_id = any(%s) or (v.bill_id is null and v." + in_sessions + "))"
    else:
        bills = _q(
            conn,
            "select id, identifier, title, classification, subject, from_organization_id,"
            " legislative_session_id::text"
            f" from os.opencivicdata_bill where {in_sessions} order by id",
            (ids,),
        )
        bill_where = f"b.{in_sessions}"
        bill_params = (ids,)
        vote_where = in_sessions
        vote_params = (ids,)
        vote_join_where = f"v.{in_sessions}"

    actions: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    report_orgs: dict[str, str] = {}
    for row in _q(
        conn,
        'select a.bill_id, a."order", a.date, a.description, a.classification, a.organization_id,'
        " ac.committee_id, a.id::text"
        " from os.opencivicdata_billaction a join os.opencivicdata_bill b on b.id = a.bill_id"
        " left join ("
        "   select e.action_id, min(e.organization_id) as committee_id"
        "   from os.opencivicdata_billactionrelatedentity e"
        "   join os.opencivicdata_organization o on o.id = e.organization_id"
        "   join os.opencivicdata_billaction a2 on a2.id = e.action_id"
        "   join os.opencivicdata_bill b2 on b2.id = a2.bill_id"
        f"  where e.entity_type = 'organization' and o.classification = 'committee'"
        f"    and {bill_where.replace('b.', 'b2.')}"
        "   group by e.action_id having count(distinct e.organization_id) = 1"
        " ) ac on ac.action_id = a.id"
        f' where {bill_where} order by a.bill_id, a."order", a.id',
        bill_params + bill_params,
    ):
        actions[row[0]].append(row[:-1])
        # A vote may point straight at its reporting action. A related organization
        # on a referral can be the next committee, even on a combined report.
        _, _, _, _, classes, actor_id, related_org, action_id = row
        if is_report(classes or ()):
            _, _, reporter = chambers.of(actor_id)
            if reporter:
                report_orgs[action_id] = reporter.id
            elif related_org and not is_referral(classes):
                report_orgs[action_id] = related_org
    votes = _q(
        conn,
        "select id, motion_text, motion_classification, start_date, result, bill_id,"
        ' organization_id, dedupe_key, identifier, extras, (select a."order"'
        ' from os.opencivicdata_billaction a where a.id = v.bill_action_id), v."order",'
        " v.bill_action_id::text from os.opencivicdata_voteevent v"
        f' where {vote_where} order by v."order", v.id',
        vote_params,
    )
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for vote_id, option, value in _q(
        conn,
        "select c.vote_event_id, c.option, c.value from os.opencivicdata_votecount c"
        " join os.opencivicdata_voteevent v on v.id = c.vote_event_id"
        f" where {vote_join_where}",
        vote_params,
    ):
        counts[vote_id][option] = counts[vote_id].get(option, 0) + value
    casts: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for row in _q(
        conn,
        "select p.vote_event_id, p.voter_name, p.option, p.voter_id"
        " from os.opencivicdata_personvote p join os.opencivicdata_voteevent v"
        f" on v.id = p.vote_event_id where {vote_join_where} order by p.voter_name, p.id",
        vote_params,
    ):
        casts[row[0]].append(row)

    # Sponsors (decision 0102). The dump gives no order, so the reader sorts them.
    sponsorships: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for row in _q(
        conn,
        'select s.bill_id, s.name, s."primary", s.person_id, s.organization_id'
        " from os.opencivicdata_billsponsorship s join os.opencivicdata_bill b on b.id = s.bill_id"
        f" where {bill_where}",
        bill_params,
    ):
        sponsorships[row[0]].append(row)

    # Related bills (decision 0381): a companion, a replacement, a prior session's bill.
    related: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for row in _q(
        conn,
        "select r.bill_id, r.identifier, r.legislative_session, r.relation_type"
        " from os.opencivicdata_relatedbill r join os.opencivicdata_bill b on b.id = r.bill_id"
        f" where {bill_where}",
        bill_params,
    ):
        related[row[0]].append(row)

    links: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for version_id, url, media in _q(
        conn,
        "select l.version_id::text, l.url, l.media_type from os.opencivicdata_billversionlink l"
        " join os.opencivicdata_billversion v on v.id = l.version_id"
        f" join os.opencivicdata_bill b on b.id = v.bill_id where {bill_where}",
        bill_params,
    ):
        links[version_id].append((url, media))
    versions: dict[str, list[OsVersion]] = defaultdict(list)
    for bill_id, version_id, note, when, cls in _q(
        conn,
        "select v.bill_id, v.id::text, v.note, v.date, v.classification"
        " from os.opencivicdata_billversion v join os.opencivicdata_bill b on b.id = v.bill_id"
        f" where {bill_where}",
        bill_params,
    ):
        versions[bill_id].append(
            OsVersion(note, when, cls or "", tuple(sorted(links.get(version_id, []))))
        )

    os_counts = {
        "bills": len(bills),
        "actions": sum(len(v) for v in actions.values()),
        "votes": len(votes),
        "versions": sum(len(v) for v in versions.values()),
    }

    # Votes first, so each bill snapshot can carry its own.
    vote_by_bill: dict[str | None, list[VoteSnap]] = defaultdict(list)
    committees: dict[str, CommitteeSnap] = {}
    for row in votes:
        vote_id, motion, motion_cls, start, result, bill_id, org_id, file_url = row[:8]
        action_id = row[12]
        # A cast that names no one ("7:56 a.m.", Michigan's Senate journal) and carries no voter
        # id is not a member: left out and counted (K-338, decision 0410). The committer's count
        # check then compares the members' casts alone with the reported counts.
        printed = casts.get(vote_id, [])
        named = [c for c in printed if c[3] or not not_a_name(c[1] or "")]
        if len(named) < len(printed):
            os_counts["casts_not_names"] = os_counts.get("casts_not_names", 0) + (
                len(printed) - len(named)
            )
        try:
            snap = _vote(
                j,
                chambers,
                vote_id,
                motion,
                motion_cls,
                start,
                result,
                org_id,
                counts.get(vote_id, {}),
                named,
                committees,
                file_url,
                row[8],
                row[9],
                row[10],
                row[11],
                report_orgs.get(action_id),
            )
        except ValueError as exc:
            errors.append(ReadError(vote_id, str(exc)))
            continue
        vote_by_bill[bill_id].append(snap)

    # A term state's bill types numbered per year keep their Open States session (decision
    # 0389), so each bill's own session is needed there.
    os_session_of: dict[str, str] = {}
    if j.abbr in TERMS:
        by_uuid = {os_id: s.identifier for os_id, s in group.os_sessions}
        os_session_of = {row[0]: by_uuid[str(row[6])] for row in bills}
    # Bills that share a key (one bill listed in two Open States sessions) are merged.
    keyed: dict[BillKey, list[tuple[Any, ...]]] = defaultdict(list)
    display: dict[BillKey, str] = {}
    substitutes: set[str] = set()
    for row in bills:
        bill_id, identifier, _title, _cls, _subj, from_org, _sess_uuid = row
        origin, _, _ = chambers.of(from_org)
        try:
            key, parsed = openstates_bill_key(
                j.id, j.abbr, group.numbering.identifier, origin, identifier
            )
            if bill_id in os_session_of:
                own = key_session(
                    j.abbr, key.session_identifier, os_session_of[bill_id], key.bill_type
                )
                if own != key.session_identifier:
                    key = replace(key, session_identifier=own)
        except NotABill:
            os_counts["not_bills"] = os_counts.get("not_bills", 0) + 1
            for v in vote_by_bill.pop(bill_id, []):
                errors.append(ReadError(v.source_key, f"vote on unread bill {bill_id}"))
            continue
        except ValueError as exc:
            errors.append(ReadError(bill_id, str(exc)))
            errors.extend(
                ReadError(v.source_key, f"vote on unread bill {bill_id}")
                for v in vote_by_bill.pop(bill_id, [])
            )
            continue
        keyed[key].append(row[:6])
        if parsed.substitute:
            substitutes.add(bill_id)
            display.setdefault(key, parsed.identifier)
        else:
            display[key] = parsed.identifier

    snapshots: list[BillSnapshot] = []
    for key, rows in keyed.items():
        try:
            snapshots.append(
                _bill(
                    j,
                    chambers,
                    key,
                    display[key],
                    rows,
                    actions,
                    vote_by_bill,
                    committees,
                    versions,
                    sponsorships,
                    substitutes,
                    (own_years, other_years),
                    related_snaps(
                        j.abbr,
                        numbering_of,
                        group.numbering.identifier,
                        [x for r in rows for x in related.get(r[0], [])],
                    ),
                )
            )
        except ValueError as exc:
            errors.extend(ReadError(r[0], str(exc)) for r in rows)
    loose = vote_by_bill.pop(None, [])
    loose_committees = sorted(
        {committees[v.committee_source_key] for v in loose if v.committee_source_key},
        key=lambda c: c.source_key,
    )
    placed = {r[0] for rows in keyed.values() for r in rows}
    for bill_id, stray in vote_by_bill.items():
        if bill_id not in placed:
            errors.extend(
                ReadError(v.source_key, f"vote on bill {bill_id} outside this session")
                for v in stray
            )
    return SessionRead(group, snapshots, loose, loose_committees, errors, os_counts)


_ROLL = re.compile(
    r"\b(?:roll[ -]?call|record(?:ed)? vote|rc)\s*"
    r"(?:no\.?|number|#|:)?\s*(\d{1,9})\b(?!\s*[-–]\s*\d)",
    re.I,
)


def vote_sequence(
    identifier: str, extras: dict[str, Any], motion: str, action: int | None, order: int
) -> int | None:
    """Prefer a named roll number. A zero event order is the scraper default."""
    fields = {
        "rollcall",
        "rollcallno",
        "rollcallnumber",
        "rollnumber",
        "votenumber",
        "voteno",
        "votesequence",
        "voteseq",
        "sequence",
        "sequencenumber",
    }
    numbers = [v for k, v in extras.items() if re.sub("[^a-z]", "", k.lower()) in fields]
    for value in [*numbers, identifier]:
        text = str(value).strip()
        if re.fullmatch(r"#?\d{1,9}", text):
            return int(text.lstrip("#"))
        if match := _ROLL.fullmatch(text):
            return int(match[1])
    if match := _ROLL.search(motion):
        return int(match[1])
    return action if action is not None else order or None


def _vote(
    j: Jurisdiction,
    chambers: _Chambers,
    vote_id: str,
    motion: str,
    motion_cls: Sequence[str],
    start: str,
    result: str,
    org_id: str,
    counts: dict[str, int],
    casts: list[tuple[Any, ...]],
    committees: dict[str, CommitteeSnap],
    file_url: str | None = None,
    identifier: str = "",
    extras: dict[str, Any] | None = None,
    action_order: int | None = None,
    order: int = 0,
    report_org: str | None = None,
) -> VoteSnap:
    chamber_id, actor, committee = chambers.of(org_id)
    if chamber_id is None and actor == "executive" and j.unicameral:
        # DC files the Council's veto override votes under the Mayor's office (decision 0144).
        chamber_id = j.chamber_id("legislature")
    # The roll-call file's own chamber wins over the organization (decision 0335). Open States
    # matched the casts' names among the organization's members, so on a moved vote each OCD
    # id names a member of the other chamber (a Senate "Johnson" became Rep. Gregg Johnson).
    # Those ids are dropped, and the committer matches the names in the file's chamber.
    file_chamber = vote_file_chamber(j.abbr, file_url)
    moved = file_chamber is not None and file_chamber != chamber_id
    chamber_id = file_chamber or chamber_id
    if chamber_id is None:
        raise ValueError(f"vote has no chamber (organization {org_id})")
    if moved:
        committee = None  # never move an organization into the other chamber
    if committee is None and report_org and not re.search(FLOOR_MOTION, motion, re.I):
        report_chamber, _, body = chambers.of(report_org)
        if report_chamber == chamber_id:
            committee = body
    voted_on, voted_at = parse_os_date(start, j.timezone)
    cast_snaps = []
    tally: dict[str, int] = defaultdict(int)
    for _vid, name, option, voter_id in casts:
        position = POSITIONS.get(option)
        if position is None:
            raise ValueError(f"unknown vote option {option!r}")
        tally[option] += 1
        cast_snaps.append(
            CastSnap(
                name_raw=normalize_text(name),
                position=position,
                ocd_person_id=None if moved else voter_id,
            )
        )
    if committee is not None:
        committees[committee.id] = CommitteeSnap(
            source_key=committee.id, name=normalize_text(committee.name), chamber_id=chamber_id
        )
    # counts_match (vote sums, AGENTS.md section 6) is computed by the committer.
    recorded = bool(cast_snaps) or any(counts.values())
    return VoteSnap(
        source_key=vote_id,
        chamber_id=chamber_id,
        committee_source_key=committee.id if committee else None,
        voted_on=voted_on,
        voted_at=voted_at,
        day_seq=vote_sequence(identifier, extras or {}, motion, action_order, order),
        motion=normalize_text(motion),
        motion_kind=_motion_kind(
            (*motion_cls, "passage") if final_reading(j.abbr, motion) else motion_cls,
            committee is not None
            or (j.abbr == "il" and "/committeevotes/" in (file_url or "").lower()),
        ),
        threshold="other",
        record_kind="roll_call" if recorded else "unrecorded",
        result="pass" if result == "pass" else "fail" if result == "fail" else None,
        reported_counts=dict(sorted(counts.items())),
        casts=tuple(sorted(cast_snaps, key=lambda c: (c.name_raw, c.position))),
    )


def _bill(
    j: Jurisdiction,
    chambers: _Chambers,
    key: BillKey,
    identifier: str,
    rows: list[tuple[Any, ...]],
    actions: dict[str, list[tuple[Any, ...]]],
    vote_by_bill: dict[str | None, list[VoteSnap]],
    committees: dict[str, CommitteeSnap],
    versions: dict[str, list[OsVersion]],
    sponsorships: dict[str, list[tuple[Any, ...]]] | None = None,
    substitutes: AbstractSet[str] = frozenset(),
    years: tuple[AbstractSet[int], AbstractSet[int]] = (frozenset(), frozenset()),
    related_bills: tuple[RelatedBillSnap, ...] = (),
) -> BillSnapshot:
    # The latest Open States session's copy names the bill; actions from every copy are kept,
    # and an action that appears in two copies (carried history) is kept once. A substitute
    # (Missouri's 'SS SB 914') never names the bill or gives its source key when the bill's own
    # row is there (decision 0144).
    rows = sorted(rows, key=lambda r: r[0])
    own = [r for r in rows if r[0] not in substitutes] or rows
    _, _, title, classification, subjects, _ = own[-1]
    action_snaps: list[ActionSnap] = []
    seen: dict[bytes, int] = {}
    for row in rows:
        copy_count: dict[bytes, int] = defaultdict(int)
        for _bid, _order, raw_date, description, cls, org_id, *related in actions.get(row[0], []):
            acted_on, _ = parse_os_date(raw_date, j.timezone)
            # A year the source misread from a two-digit date, when the action's own words
            # date it inside the session (K-250).
            acted_on = year_from_description(acted_on, description or "", years[0])
            chamber_id, actor, committee = chambers.of(org_id)
            committee_key = action_committee(
                chambers, committee, related[0] if related else None, committees
            )
            snap = ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber_id,
                actor=actor,
                description=normalize_text(description),
                classification=action_classes(j.abbr, normalize_text(description), cls),
                committee_source_key=committee_key,
            )
            h = action_hash(snap.acted_on, snap.chamber_id, snap.description)
            copy_count[h] += 1
            if copy_count[h] > seen.get(h, 0):
                seen[h] = copy_count[h]
                action_snaps.append(snap)
    # Display order: by date, then the order the source gave.
    action_snaps.sort(key=lambda a: a.acted_on)
    votes = sorted(
        carried_votes([vote_by_bill.get(r[0], []) for r in rows]),
        key=lambda v: (v.voted_on, v.source_key),
    )
    dates = [a.acted_on for a in action_snaps]
    source_keys = [r[0] for r in own] + [r[0] for r in rows if r not in own]
    wanted = {v.committee_source_key for v in votes if v.committee_source_key} | {
        a.committee_source_key for a in action_snaps if a.committee_source_key
    }
    return BillSnapshot(
        source=SOURCE,
        source_key=source_keys[0],
        other_source_keys=tuple(source_keys[1:]),
        jurisdiction_id=key.jurisdiction_id,
        session_identifier=key.session_identifier,
        bill_type=key.bill_type,
        base_number=key.base_number,
        identifier=identifier,
        origin_chamber_id=key.chamber_id,
        title=normalize_text(title),
        classification=tuple(classification),
        subjects=tuple(sorted(set(subjects))),
        introduced_on=min(dates) if dates else None,
        actions=tuple(action_snaps),
        votes=tuple(votes),
        committees=tuple(committees[k] for k in sorted(wanted)),
        versions=version_snaps([v for r in rows for v in versions.get(r[0], [])], *years),
        sponsors=sponsor_snaps(
            chambers, [s for r in rows for s in (sponsorships or {}).get(r[0], [])]
        ),
        unicameral=j.unicameral,
        related_bills=tuple(
            r
            for r in related_bills
            if (r.session_identifier, r.bill_type, r.base_number)
            != (key.session_identifier, key.bill_type, key.base_number)
        ),
    )


def vote_identity(v: VoteSnap) -> tuple[Any, ...]:
    return (
        v.chamber_id,
        v.voted_on,
        " ".join((v.motion or "").split()).lower(),
        tuple(sorted(v.reported_counts.items())),
    )


def carried_votes(copies: Sequence[Sequence[VoteSnap]]) -> list[VoteSnap]:
    """The votes of every Open States copy of one bill. A roll call that two copies both list
    (a carried-over bill, decision 0389) is kept once, the copy with the lowest source key;
    one repeated within a copy is kept as many times as that copy repeats it, as for actions."""
    if len(copies) < 2:
        return [v for c in copies for v in c]
    most: dict[tuple[Any, ...], int] = defaultdict(int)
    for copy in copies:
        per: dict[tuple[Any, ...], int] = defaultdict(int)
        for v in copy:
            per[vote_identity(v)] += 1
        for k, n in per.items():
            most[k] = max(most[k], n)
    out: list[VoteSnap] = []
    taken: dict[tuple[Any, ...], int] = defaultdict(int)
    for v in sorted((v for c in copies for v in c), key=lambda v: v.source_key):
        k = vote_identity(v)
        if taken[k] < most[k]:
            taken[k] += 1
            out.append(v)
    return out


def related_snaps(
    abbr: str,
    numbering_of: dict[str, str],
    own_session: str,
    rows: Sequence[tuple[Any, ...]],
) -> tuple[RelatedBillSnap, ...]:
    """Related bills from opencivicdata_relatedbill rows (bill_id, identifier,
    legislative_session, relation_type), decision 0381. The related bill's Open States session
    gives its numbering session (none given: the bill's own); an identifier the reader cannot
    parse keeps only the identifier, never a guessed key. One relation listed by two Open States
    copies of a bill is kept once."""
    out: dict[tuple[str, str, str | None], RelatedBillSnap] = {}
    for _bill_id, identifier, session, relation_type in rows:
        ident = normalize_text(identifier or "")
        if not ident:
            continue
        kind = RELATION_KINDS.get((relation_type or "").strip().lower(), "other")
        numbering = numbering_of.get(session or "") if session else own_session
        bill_type: str | None = None
        number: int | None = None
        if numbering is not None:
            try:
                parsed = parse_openstates_identifier(abbr, ident, numbering)
            except ValueError:
                pass
            else:
                bill_type, number = parsed.bill_type, parsed.base_number
        out.setdefault(
            (kind, ident, numbering),
            RelatedBillSnap(
                identifier=ident,
                kind=kind,
                session_identifier=numbering,
                bill_type=bill_type,
                base_number=number,
            ),
        )
    return tuple(out[k] for k in sorted(out, key=lambda k: (k[0], k[1], k[2] or "")))


def action_committee(
    chambers: _Chambers,
    actor_committee: Org | None,
    related_id: str | None,
    committees: dict[str, CommitteeSnap],
) -> str | None:
    """The committee source key (its Open States organization id) of one action, decision
    0118: the action's own organization when it is a committee, else the one committee among
    its related entities (`ACTION_COMMITTEE`). Adds the CommitteeSnap to `committees`, so the
    snapshot carries it and the committer writes it, as for a committee's roll call."""
    org = actor_committee or chambers.orgs.get(related_id or "")
    if org is None or org.classification != "committee":
        return None
    if org.id not in committees:
        own, _, _ = chambers.of(org.id)  # the parent chamber, as for a committee's roll call
        committees[org.id] = CommitteeSnap(
            source_key=org.id, name=normalize_text(org.name), chamber_id=own
        )
    return org.id


def sponsor_snaps(chambers: _Chambers, rows: Sequence[tuple[Any, ...]]) -> tuple[SponsorSnap, ...]:
    """Sponsors from opencivicdata_billsponsorship rows (bill_id, name, primary, person_id,
    organization_id), decision 0102. The `primary` flag makes a primary sponsor; every other
    classification (coauthor, principal coauthor, an Illinois chief sponsor in the second
    chamber) is a cosponsor. The dump has no order: primaries come first, then by name. One
    person listed twice (a bill in two Open States sessions) is kept once. A name that is a
    status or an event ("Retirada por su Autor") is dropped, and SUTRA's page title after a
    name is cut (`legislators.sponsor_name`, decision 0377)."""
    out: list[SponsorSnap] = []
    seen: set[tuple[str, str]] = set()
    for _bill_id, name, primary, person_id, org_id in sorted(
        rows, key=lambda r: (not r[2], normalize_text(r[1] or ""), r[3] or "")
    ):
        name_raw = sponsor_name(normalize_text(name or "")) or ""
        kind: Literal["primary", "cosponsor"] = "primary" if primary else "cosponsor"
        key = (person_id or f"name:{name_raw}", kind)
        if not name_raw or key in seen:
            continue
        seen.add(key)
        chamber_id, _, _ = chambers.of(org_id)
        out.append(
            SponsorSnap(
                name_raw=name_raw,
                kind=kind,
                ordinal=len(out),
                ocd_person_id=person_id or None,
                chamber_id=chamber_id,
            )
        )
    return tuple(out)


def iter_sessions(conn: Any, j: Jurisdiction, since: int | None = None) -> Iterator[SessionRead]:
    """Each numbering session in order. With `since`, only the sessions that run into that
    year or later (a 2023-2024 biennium is kept for since=2024). A session with no year at all
    is kept: nothing shows it is old."""
    orgs = read_orgs(conn, j.id)
    groups = read_groups(conn, j)
    for group in groups:
        years = [y for _, s in group.os_sessions if (y := last_year(s)) is not None]
        if since is not None and years and max(years) < since:
            continue
        yield read_session(conn, j, orgs, group, all_groups=groups)
