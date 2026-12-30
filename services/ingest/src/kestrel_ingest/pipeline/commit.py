"""Step 4: diff a snapshot against the stored bill and commit it (spec section 5).

This module is the normalizer's only writer of bills and their children (AGENTS.md rule 2,
decision 0008). The Washington fast adapter, the Open States backfill, and the govinfo
BILLSTATUS import all hand it `BillSnapshot`s; nothing else inserts into core.bills,
core.bill_actions, core.bill_sponsors, core.bill_versions, core.votes, or core.vote_casts.

`write_snapshot` writes one bill inside the caller's transaction (a caller that batches bills
under savepoints uses it). `commit_snapshot` does the same in a transaction of its own: it
commits a changed bill and rolls back an unchanged one. `commit_bill_votes` writes roll calls
that a vote source publishes apart from the bill record (the Congress vote runner). Rules:

* `changed_at` moves only when `content_hash` changes. An unchanged snapshot writes nothing.
* A backfill run writes rows and no events (AGENTS.md rule 5). Events go only through
  core.record_event(), which skips a repeated key (rule 26).
* Actions are identified by `action_hash` plus an occurrence number for the second identical
  action on one day. The source's order is stored as `ordinal` and is not part of identity.
* Child rows a source stops publishing get `removed_at` (or `removed_on` for sponsors), never a
  hard delete. Only rows that came from the same source are compared (the source of the
  snapshot's raw object), so a second source for the same bill does not remove the first
  source's rows.
* An action two sources share (Washington's fast adapter and Open States publish the same
  dated action) is one row, owned by the source that wrote it first. The second source reuses
  it and offers no event for it. If the owner later drops the action, it gets `removed_at`; a
  source that still publishes it takes it over on its next changed commit and clears
  `removed_at`. A source never removes a row it does not own.
* Vote casts whose legislator was not in core.people at write time are linked again on every
  commit, changed or not, so people loaded after their votes are matched without a changed
  source payload (`relinked` in the result). Relinking never moves `changed_at`.
* stage.changed is written for each stage transition that a new action caused, so a day-by-day
  replay and a single load of the final history write the same events.
* One source can re-key a roll call: each Open States import gives a new object a random id,
  so the dump and the live os database name the same vote differently. A vote whose key is new
  takes over this source's stored vote that says the same thing (chamber, date, motion, ayes,
  nays) and is no longer published under its old key, and records no vote.recorded (decision
  0043).
* Two sources for one bill (spec section 5, decision 0014): each source compares the snapshot
  with its own last hash (core.bill_source_ids.content_hash). Where `precedence` names a
  primary source, a secondary source only fills empty bill fields, adds actions and roll calls
  the primary lacks (an action by its hash, a roll call by chamber, date, ayes, and nays), and
  writes no stage events, sponsors, or hearings. The primary takes over rows a secondary wrote
  first without announcing them again.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol, get_args
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import US as US_JURISDICTION
from kestrel_ingest.committee_kinds import OWN_TABLE, classify, kind_for
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.db import defer, prefetch
from kestrel_ingest.fiscal import store as fiscal_store
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.cast_names import link_cast_names
from kestrel_ingest.pipeline.committee_identity import canonical_parent, resolve_keys
from kestrel_ingest.pipeline.committee_refs import (
    LOAD_COMMITTEES,
    CommitteeRow,
    action_committees,
    committee_scope,
    committees,
    committees_cached,
    committees_changed,
    load_committees_checked,
    resolve,
)
from kestrel_ingest.pipeline.host_moves import canonical_url, old_urls, same_document
from kestrel_ingest.pipeline.legislators import (
    JURISDICTION_COMMITTEES,
    OPEN_SPONSORS,
    SESSION_SEATS,
    SponsorName,
    committee_key,
    fold,
    link_bill_sponsors,
    match_sponsors,
    repair_mojibake,
    session_seats,
)
from kestrel_ingest.pipeline.normalize import action_hash, canonical_json, content_hash, normalize
from kestrel_ingest.pipeline.precedence import (
    FILLABLE_FIELDS,
    doc_name,
    owns_actions,
    primary_source,
    roll_call_source,
    version_source,
)
from kestrel_ingest.pipeline.runs import RunKind
from kestrel_ingest.pipeline.stage import TERMINAL, bill_state, final_stage, state_from_actions
from kestrel_ingest.pipeline.vote_committees import COMMITTEE_VOTE, link_vote_committees
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    CommitteeSnap,
    FiscalLinkSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)
from kestrel_ingest.text.hosts import no_text_job
from kestrel_ingest.text.tiers import queue_fetches

_SEP = "\x1f"  # joins an action's classifications for the batched insert

# Reported-count labels -> cast positions, for counts_match (AGENTS.md rule 9). Sources print
# counts in their own words ('yes', 'not voting'); reported_counts keeps them as printed.
_COUNT_POSITIONS = {
    "aye": "aye",
    "yea": "aye",
    "yes": "aye",
    "y": "aye",
    "nay": "nay",
    "no": "nay",
    "n": "nay",
    "present": "present",
    "abstain": "present",
    "not_voting": "not_voting",
    "not voting": "not_voting",
    "other": "not_voting",
    "excused": "excused",
    "absent": "absent",
}


@dataclass(frozen=True)
class Event:
    type: str
    dedupe_key: str
    occurred_on: date | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class CommitResult:
    bill_id: str
    changed: bool  # False when the content hash matched and nothing was written
    events: list[Event]  # events offered to core.record_event (none for a backfill)
    recorded: int  # events record_event actually wrote (repeats are skipped)
    is_new: bool = False  # the bill was inserted, not updated
    relinked: int = 0  # unchanged bill: casts, sponsors, and action committees newly linked


def _one(cur: Any) -> Any:
    row = cur.fetchone()
    return None if row is None else row


# Every event of one bill through core.record_event() (rule 26), in order, and a match_event
# and a purge_cache job for each new one, in one statement (decision 0364). The function is
# volatile, so each call sees the keys the calls before it wrote, as separate statements would.
_RECORD_EVENTS = """
with x as (
  select x.i, core.record_event(%s::uuid, x.t, x.k, x.d, x.p::jsonb, %s) as id
    from unnest(%s::text[], %s::text[], %s::date[], %s::text[]) with ordinality as x(t, k, d, p, i)
), j as (
  insert into ingest.jobs (kind, payload, dedupe_key, priority)
  select k.kind, jsonb_build_object('event_id', x.id), k.kind || ':' || x.id, 2
    from x cross join (values (1, 'match_event'), (2, 'purge_cache')) as k(n, kind)
   where x.id is not null
   order by x.i, k.n
  on conflict do nothing
)
select count(x.id) from x
"""


def record_events(cur: Any, bill_id: Any, events: Iterable[Event], run_id: int) -> int:
    """Record each event (rule 26) and return how many were new. Never for a backfill run.
    One statement for all of them (decision 0364): the same rows as `_record_event` for each."""
    events = list(events)
    if not events:
        return 0
    cur.execute(
        _RECORD_EVENTS,
        (
            str(bill_id),
            run_id,
            [e.type for e in events],
            [e.dedupe_key for e in events],
            [e.occurred_on for e in events],
            [json.dumps(e.payload, sort_keys=True, default=str) for e in events],
        ),
    )
    return int(_one(cur)[0])


def _record_event(cur: Any, bill_id: Any, event: Event, run_id: int) -> int | None:
    """Write one event through core.record_event() (rule 26) and, when it is new, queue its
    match_event job (spec section 10, step 1) and its purge_cache job (section 17, Caching;
    decision 0036) in the same transaction. Returns the event id, or
    None for a repeated key. Callers never call this for a backfill run (rule 5)."""
    cur.execute(
        "select core.record_event(%s, %s, %s, %s, %s::jsonb, %s)",
        (
            bill_id,
            event.type,
            event.dedupe_key,
            event.occurred_on,
            json.dumps(event.payload, sort_keys=True, default=str),
            run_id,
        ),
    )
    event_id = _one(cur)[0]
    if event_id is None:
        return None
    payload = json.dumps({"event_id": int(event_id)})
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " values ('match_event', %s::jsonb, %s, 2), ('purge_cache', %s::jsonb, %s, 2)"
        " on conflict do nothing",
        (payload, f"match_event:{event_id}", payload, f"purge_cache:{event_id}"),
    )
    return int(event_id)


def _key(h: bytes, occurrence: int) -> str:
    return h.hex() if occurrence == 1 else f"{h.hex()}:{occurrence}"


def _hearing_hash(h: HearingSnap) -> bytes:
    return hashlib.sha256(canonical_json(h.model_copy(update={"items": ()}))).digest()


def _cast_key(c: CastSnap) -> tuple[Any, ...]:
    return (c.name_raw, c.position, c.person_id, c.ocd_person_id, c.source_member_id)


def unrepeated(
    casts: Sequence[CastSnap], reported_counts: dict[str, int] | None
) -> tuple[CastSnap, ...]:
    """The casts with a source's repeated copies dropped (K-256, decision 0333).

    Some sources list one member's cast twice: the Open States dump for an Alabama Senate roll
    of 35 lists 70 casts, every one twice. Two identical casts (same printed name, position and
    ids) are one cast printed twice only when that position has more casts than the source
    reported and still has at least the reported number once the copies are gone; otherwise
    both stay (Georgia prints two members named Campbell the same way). Positions with no
    reported count, and votes with a count label we do not know, are left as printed."""
    if not reported_counts or len({_cast_key(c) for c in casts}) == len(casts):
        return tuple(casts)
    reported: Counter[str] = Counter()
    for label, n in reported_counts.items():
        position = _COUNT_POSITIONS.get(" ".join(label.split()).lower())
        if position is None:
            return tuple(casts)
        reported[position] += n
    printed: Counter[str] = Counter(c.position for c in casts)
    once: Counter[str] = Counter(c.position for c in {_cast_key(c): c for c in casts}.values())
    collapse = {
        pos
        for pos in printed
        if pos in reported and printed[pos] > reported[pos] and once[pos] >= reported[pos]
    }
    if not collapse:
        return tuple(casts)
    seen: set[tuple[Any, ...]] = set()
    out: list[CastSnap] = []
    for c in casts:
        key = _cast_key(c)
        if c.position in collapse and key in seen:
            continue
        seen.add(key)
        out.append(c)
    return tuple(out)


def drop_repeat_casts(vote: VoteSnap) -> VoteSnap:
    """The vote with its repeated casts dropped (`unrepeated`); the same object when none."""
    casts = unrepeated(vote.casts, vote.reported_counts)
    return vote if len(casts) == len(vote.casts) else vote.model_copy(update={"casts": casts})


# Only the votes that can lose a copy: one with two casts of no person and the same printed
# name, position, and member id. `unrepeated` drops nothing on any other vote (two linked casts
# never share a person on one vote), and only casts with no person are deleted. The index of
# unlinked casts finds them, so a vote with no copy sends no rows (K-707, decision 0688).
_STORED_CASTS = """
with copied as (
  select distinct c.vote_id from core.vote_casts c
   where c.vote_id = any(%s::uuid[]) and c.person_id is null
   group by c.vote_id, c.name_raw, c.position, c.source_member_id
  having count(*) > 1
)
select v.id::text, v.reported_counts, v.counts_match,
       exists (select 1 from core.event_keys k
                where k.type = 'vote.recorded' and k.dedupe_key = v.source_key),
       c.id::text, c.name_raw, c.position, c.source_member_id, c.person_id::text
  from copied x join core.votes v on v.id = x.vote_id
  join core.vote_casts c on c.vote_id = v.id
 where v.reported_counts is not null
 order by v.id, c.id
"""


def drop_stored_repeats(cur: Any, vote_ids: Sequence[Any], *, dry_run: bool = False) -> int:
    """Delete the stored copies of casts a source printed twice (`commit.unrepeated`, K-256,
    decision 0333), on votes written before the vote writer dropped them. Only unlinked copies
    go: a linked cast is never a copy, since one person is on a vote once. A vote whose casts
    now add up takes `counts_match = true`, unless it announced a vote.recorded event: that
    vote's held alert is left for a person or a later fetch to release, so a catch-up never
    sends an old alert (rule 5). Writes no events. Returns the casts deleted (or, dry, that
    would be)."""
    ids = sorted({str(v) for v in vote_ids})
    if not ids:
        return 0
    cur.execute(_STORED_CASTS, (ids,))
    votes: dict[str, tuple[Any, Any, bool, list[tuple[str, CastSnap]]]] = {}
    for vote_id, counts, matched, announced, cast_id, name, position, mid, pid in cur.fetchall():
        counts = json.loads(counts) if isinstance(counts, str) else counts
        entry = votes.setdefault(vote_id, (counts, matched, bool(announced), []))
        cast = CastSnap.model_construct(
            name_raw=name, position=position, source_member_id=mid, person_id=pid
        )
        entry[3].append((cast_id, cast))
    gone: list[str] = []
    now_match: list[str] = []
    for vote_id, (counts, matched, announced, rows) in votes.items():
        kept = {id(c) for c in unrepeated([c for _, c in rows], counts)}
        drop = [cid for cid, c in rows if id(c) not in kept and c.person_id is None]
        if not drop:
            continue
        gone.extend(drop)
        left = tuple(c for cid, c in rows if cid not in set(drop))
        snap = VoteSnap.model_construct(reported_counts=counts, casts=left, count_failed=False)
        if matched is not True and not announced and counts_match(snap) is True:
            now_match.append(vote_id)
    if dry_run or not gone:
        return len(gone)
    cur.execute("delete from core.vote_casts where id = any(%s::uuid[])", (gone,))
    if now_match:
        cur.execute(
            "update core.votes set counts_match = true where id = any(%s::uuid[])", (now_match,)
        )
    return len(gone)


def counts_match(vote: VoteSnap) -> bool | None:
    """Do the casts by position equal the reported counts? None when there is nothing to
    compare: no counts, or no casts (AGENTS.md section 6, vote sums). False when the source
    marked its casts as failing the check and left them out.

    Aye and nay, and every label printed on its own, must match exactly. A combined bucket
    (`other`, and `not voting` when the source prints no present, excused or absent label) is
    the sum of the casts in every position other than aye and nay that no label of its own
    covers: SC prints `other 14` over 10 excused and 4 not voting (K-352, decision 0423). A lone
    `not voting` label that equals the not-voting casts exactly also matches, as its own label
    (Texas House journals, K-367, decision 0437). A label we do not know returns False."""
    if vote.count_failed:
        return False
    if not vote.reported_counts or not vote.casts:
        return None
    labels: list[tuple[str, str, int]] = []
    paired: int | None = None
    for label, n in vote.reported_counts.items():
        key = " ".join(label.split()).lower()
        if key == "paired":
            # Paired members, aye and nay together (Wisconsin's Assembly, K-371, decision 0441).
            paired = n
            continue
        position = _COUNT_POSITIONS.get(key)
        if position is None:
            return False
        labels.append((key, position, n))
    own_reasons = any(pos in ("present", "excused", "absent") for _, pos, _ in labels)
    reported: Counter[str] = Counter()
    bucket: int | None = None
    for key, position, n in labels:
        if key == "other" or (position == "not_voting" and not own_reasons):
            bucket = (bucket or 0) + n
        else:
            reported[position] += n
    by_position: Counter[str] = Counter(
        c.position for c in unrepeated(vote.casts, vote.reported_counts)
    )
    if not all(by_position.get(pos, 0) == n for pos, n in reported.items()):
        return False
    own = set(reported)
    if paired is not None:
        if by_position.get("paired_aye", 0) + by_position.get("paired_nay", 0) != paired:
            return False
        own |= {"paired_aye", "paired_nay"}
    if bucket is None:
        return True
    covered = sum(
        n for pos, n in by_position.items() if pos not in ("aye", "nay") and pos not in own
    )
    if covered == bucket:
        return True
    # A lone `not voting` label that equals the not-voting casts exactly is its own label, not a
    # combined bucket: the Texas House journal prints "Present, not voting 1" and lists its
    # absent and excused members with no count of their own (K-354, decision 0425). `other` is
    # always combined.
    keys = [key for key, _, _ in labels if key not in ("aye", "yea", "yes", "y", "nay", "no", "n")]
    return keys in (["not voting"], ["not_voting"]) and by_position.get("not_voting", 0) == bucket


def commit_snapshot(
    conn: Any,
    snap: BillSnapshot,
    *,
    run_id: int,
    run_kind: RunKind,
    raw_object_id: int | None,
    timezone: str,
    quiet_versions: bool = False,
) -> CommitResult:
    """Write one bill in a transaction of its own: commit if it changed, else roll back.

    `quiet_versions` records no `version.added` event for a version the bill gains. It is for
    the one run that first gives a source's stored bills their versions (decision 0057): those
    versions are history, not news. Every other change still records its events."""
    try:
        result = write_snapshot(
            conn,
            snap,
            run_id=run_id,
            run_kind=run_kind,
            raw_object_id=raw_object_id,
            timezone=timezone,
            quiet_versions=quiet_versions,
        )
    except Exception:
        conn.rollback()
        raise
    if result.changed or result.relinked:
        conn.commit()
    else:
        conn.rollback()
    return result


def write_snapshot(
    conn: Any,
    snap: BillSnapshot,
    *,
    run_id: int,
    run_kind: RunKind,
    raw_object_id: int | None,
    timezone: str,
    quiet_versions: bool = False,
) -> CommitResult:
    """Write one bill inside the caller's transaction. The caller commits or rolls back. The
    jurisdiction's committee list is read once per run, not once per bill
    (`committee_refs.committee_scope`, K-707, decision 0688)."""
    with committee_scope(conn, run_id):
        return _write(conn, snap, run_id, run_kind, raw_object_id, timezone, quiet_versions)


def _match_versions(
    stored: list[tuple[Any, str, str, bool]], incoming: list[Any]
) -> dict[Any, Any]:
    """Each incoming VersionSnap's stored row id, or None for a new version (decision 0057).

    Matches the same key and URL first, then the same URL under another key (a twin appeared
    or left, so the key changed but the document did not), then the same key with a new URL (a
    new document for the version). Each stored row matches at most one version. A URL whose
    host alone moved (`host_moves`, decision 0460) is the same URL."""
    out: dict[Any, Any] = dict.fromkeys(incoming)
    free = {r[0]: r for r in stored}

    def fits(rule: int, v: Any, r: tuple[Any, str, str, bool]) -> bool:
        same_key = r[1] == str(v.source_version_key)
        same_url = same_document(r[2], str(v.url))
        return (same_key and same_url, same_url, same_key)[rule]

    for rule in range(3):
        for v in incoming:
            if out[v] is not None:
                continue
            for row_id, r in free.items():
                if fits(rule, v, r):
                    out[v] = row_id
                    del free[row_id]
                    break
    return out


# The bill's session, the stored bill locked for update (by this source's key, else by
# identity), and the ingest.raw_objects.source that marks child rows as this source's own:
# (session id, bill id, this source's hash or null, stage, owner source or null, the other
# sources' keys as 'source<US>hash hex', the hash empty when null). No row when the session is
# missing. When this source's hash is the snapshot's (an unchanged bill), also what the relinks
# of an unchanged bill could still link (decision 0364): the ids of the snapshot's stored votes
# with a linked cast that has no party, and with a cast that has no person; the bill's
# sponsors with no person, committee, or class, as 'name<US>kind'; its actions with no
# committee, as 'hash hex:occurrence'; and how many of the snapshot's related bills are stored
# but not yet linked to it (decision 0381). Null for a changed bill, which reads none of them.
_FIND_BILL = """
with s as (
  select id from core.sessions where jurisdiction_id = %s and identifier = %s
), by_key as (
  select b.id, k.content_hash, b.stage from core.bill_source_ids k
    join core.bills b on b.id = k.bill_id
   where k.source = %s and k.source_key = %s
     for update of b
), by_identity as (
  select b.id, null::bytea as content_hash, b.stage from core.bills b join s on b.session_id = s.id
   where not exists (select 1 from by_key) and b.bill_type = %s and b.base_number = %s
     for update of b
)
select s.id, f.id, f.content_hash, f.stage,
       (select source from ingest.raw_objects where id = %s),
       array(select o.source || chr(31) || coalesce(encode(o.content_hash, 'hex'), '')
               from core.bill_source_ids o where o.bill_id = f.id and o.source <> %s),
       case when q.same then array(
         select distinct c.vote_id::text
           from core.vote_casts c join core.votes v on v.id = c.vote_id
          where v.source_key = any(%s) and c.person_id is not null and c.party_at_vote is null)
       end,
       case when q.same then array(
         select distinct c.vote_id::text
           from core.vote_casts c join core.votes v on v.id = c.vote_id
          where v.source_key = any(%s) and c.person_id is null)
       end,
       case when q.same then array(
         select s.name_raw || chr(31) || s.kind from core.bill_sponsors s
          where s.bill_id = f.id and s.person_id is null and s.committee_id is null
            and s.entity = 'person')
       end,
       case when q.same then array(
         select encode(a.action_hash, 'hex') || ':' || a.occurrence from core.bill_actions a
          where a.bill_id = f.id and a.committee_id is null)
       end,
       case when q.same then (
         select count(*) from unnest(%s::text[], %s::text[], %s::int[], %s::text[])
                as x(sess, typ, num, kind)
           join core.sessions s2 on s2.jurisdiction_id = %s and s2.identifier = x.sess
           join core.bills b2 on b2.session_id = s2.id and b2.bill_type = x.typ
                and b2.base_number = x.num
          where b2.id <> f.id and not exists (
                select 1 from core.bill_relations r
                 where r.bill_id = f.id and r.related_bill_id = b2.id and r.kind = x.kind))
       end,
       exists (select 1 from core.early_actions ea where ea.bill_id = f.id)
  from s left join (select * from by_key union all select * from by_identity) f on true
  cross join lateral (select coalesce(f.content_hash = %s, false) as same) q
"""


# A bill's stored child rows, each read once by `_write` (and prefetched, decision 0364).
_STORED_ACTIONS = (
    "select a.id, a.action_hash, a.occurrence, a.ordinal, a.removed_at is not null,"
    " a.classification, a.actor, a.committee_id::text, a.description,"
    " coalesce(r.source = %s, true), a.acted_on"
    " from core.bill_actions a left join ingest.raw_objects r on r.id = a.raw_object_id"
    " where a.bill_id = %s"
)
_STORED_VERSIONS = (
    "select v.id, v.source_version_key, v.url, v.removed_at is not null"
    " from core.bill_versions v"
    " left join ingest.raw_objects r on r.id = v.raw_object_id"
    " where v.bill_id = %s and (r.source = %s or v.raw_object_id is null"
    "  or (%s and v.url = any(%s)))"
)


def _version_urls(snap: BillSnapshot) -> list[str]:
    """The snapshot's version URLs, each with the URLs it had before its host moved (decision
    0460), for the take-over in `_STORED_VERSIONS`."""
    return [u for v in snap.versions for u in old_urls(str(v.url))]


_LIVE_VERSION_URLS = "select url from core.bill_versions where bill_id = %s and removed_at is null"
_FEED_VERSION_URLS = (
    "select v.url from core.bill_versions v"
    " join ingest.raw_objects r on r.id = v.raw_object_id"
    " where v.bill_id = %s and v.removed_at is null and r.source = %s"
)
_STORED_SPONSORS = (
    "select id, person_id, name_raw, kind, ordinal, removed_on, added_on"
    " from core.bill_sponsors where bill_id = %s order by id"
)
_MEMBER_PEOPLE = (
    "select source_id, person_id::text from core.person_source_ids"
    " where source = %s and source_id = any(%s)"
)
_OCD_PEOPLE = "select ocd_person_id, id::text from core.people where ocd_person_id = any(%s)"


def _prefetch_reads(
    cur: Any,
    snap: BillSnapshot,
    bill_id: Any,
    session_id: Any,
    owner: str,
    *,
    takes_over: bool,
    secondary: bool,
    adopting: bool,
) -> None:
    """Queue the reads `_write` makes of a bill it is about to rewrite, so they travel in one
    round trip with the first of them (decision 0364). Each is a read nothing `_write` writes
    before it can change: the bill's actions, versions, sponsors, and votes; the people its
    sponsors name; and, when the snapshot brings no committees of its own, the jurisdiction's
    committees. Not the sponsors when an adopting primary deletes them first."""
    prefetch(cur, _STORED_ACTIONS, (owner, bill_id))
    prefetch(cur, _STORED_VERSIONS, (bill_id, owner, takes_over, _version_urls(snap)))
    if secondary:
        prefetch(cur, _LIVE_VERSION_URLS, (bill_id,))
    else:
        feed = version_source(snap.jurisdiction_id)
        if feed is not None and feed != snap.source:
            prefetch(cur, _FEED_VERSION_URLS, (bill_id, feed))
        if not (adopting and snap.sponsors):
            prefetch(cur, _STORED_SPONSORS, (bill_id,))
        _prefetch_sponsor_people(cur, snap, session_id)
    prefetch(cur, _STORED_VOTES, (owner, bill_id))
    _prefetch_relations(cur, snap, bill_id)
    if not snap.committees:
        if snap.actions and not committees_cached(snap.jurisdiction_id, session_id):
            prefetch(cur, LOAD_COMMITTEES, (str(session_id), str(session_id), snap.jurisdiction_id))
        if snap.sponsors and not secondary:
            prefetch(cur, JURISDICTION_COMMITTEES, (snap.jurisdiction_id,))


def _prefetch_sponsor_people(cur: Any, snap: BillSnapshot, session_id: Any) -> None:
    """Queue the reads `sponsor_people` makes for this snapshot."""
    members = sorted({s.source_member_id for s in snap.sponsors if s.source_member_id})
    if members:
        prefetch(cur, _MEMBER_PEOPLE, (snap.source, members))
    ocd_ids = sorted({s.ocd_person_id for s in snap.sponsors if s.ocd_person_id})
    if ocd_ids:
        prefetch(cur, _OCD_PEOPLE, (ocd_ids,))
    if any(s.person_id is None for s in snap.sponsors):
        prefetch(cur, SESSION_SEATS, (str(session_id),))


def _prefetch_relinks(
    cur: Any,
    snap: BillSnapshot,
    bill_id: Any,
    session_id: Any,
    sponsors_open: bool,
    actions_open: bool,
) -> None:
    """Queue the reads the relinks of an unchanged bill make, past its votes' casts, which
    they do not change (decision 0364)."""
    if actions_open and snap.actions and not committees_cached(snap.jurisdiction_id, session_id):
        prefetch(cur, LOAD_COMMITTEES, (str(session_id), str(session_id), snap.jurisdiction_id))
    if sponsors_open and snap.sponsors:
        prefetch(cur, OPEN_SPONSORS, ([str(bill_id)],))
        prefetch(cur, JURISDICTION_COMMITTEES, (snap.jurisdiction_id,))
        _prefetch_sponsor_people(cur, snap, session_id)


def _related_keys(snap: BillSnapshot) -> tuple[list[str], list[str], list[int], list[str]]:
    """The snapshot's related bills that name a stored bill's identity (rule 6), as the
    parallel arrays `_FIND_BILL` and `_RELATED_BILLS` read: sessions, types, numbers, kinds."""
    keyed = [
        r
        for r in snap.related_bills
        if r.session_identifier and r.bill_type and r.base_number is not None
    ]
    return (
        [str(r.session_identifier) for r in keyed],
        [str(r.bill_type) for r in keyed],
        [int(r.base_number or 0) for r in keyed],
        [r.kind for r in keyed],
    )


# The stored bills the related bills name, by identity: (index into the arrays, bill id).
_RELATED_BILLS = """
select x.i::int, b.id::text
  from unnest(%s::text[], %s::text[], %s::int[]) with ordinality as x(sess, typ, num, i)
  join core.sessions s on s.jurisdiction_id = %s and s.identifier = x.sess
  join core.bills b on b.session_id = s.id and b.bill_type = x.typ and b.base_number = x.num
"""
_STORED_RELATIONS = (
    "select id::text, related_bill_id::text, related_identifier, kind, source"
    " from core.bill_relations where bill_id = %s"
)


def _relation_ident(text: str | None) -> str:
    return "".join((text or "").split()).upper()


def _prefetch_relations(cur: Any, snap: BillSnapshot, bill_id: Any) -> None:
    """Queue the reads `write_relations` makes (decision 0364)."""
    prefetch(cur, _STORED_RELATIONS, (bill_id,))
    sessions, types, numbers, _ = _related_keys(snap)
    if sessions:
        prefetch(cur, _RELATED_BILLS, (sessions, types, numbers, snap.jurisdiction_id))


# The fiscal offices whose notes each bill source names (decision 0517). A note a source stops
# naming is marked removed, but only among the offices that source names, so a bill read by two
# sources never loses the other source's notes.
FISCAL_LINK_SOURCES: dict[str, tuple[str, ...]] = {
    "md-mgaleg": ("md-dls",),
    "nj-njleg-bills": ("nj-ols",),
    "pa-palegis": ("pa-approp",),  # decision 0521 from here on
    "ia-legis": ("ia-lsa",),
    "la-legis": ("la-lfo",),
    "ne-legislature": ("ne-lfo",),
    "ky-lrc": ("ky-lrc",),
    "ks-kslegislature": ("ks-dob",),
    "de-legis": ("de-cg",),
    "id-legislature": ("id-sop",),
    "nm-nmlegis": ("nm-lfc",),
    "mo-legislature": ("mo-oversight",),
    "ct-cga": ("ct-ofa",),  # decision 0530 (K-478) from here on
    "il-ilga": ("il-agency",),
    "mi-legislature": ("mi-hfa", "mi-sfa"),
    "oh-solar": ("oh-lsc",),
    "nc-ncleg": ("nc-frd",),  # decision 0529 (K-477) from here on
    "sc-rfa-fiscal-notes": ("sc-rfa",),  # the per-bill listing runner, not the bill adapter
    "va-lis": ("va-dpb",),
    "wi-legis": ("wi-lrb",),
    "az-legservice": ("az-jlbc",),  # decision 0546 (K-496)
}


def write_fiscal_links(
    cur: Any,
    source: str,
    links: Sequence[FiscalLinkSnap],
    bill_id: Any,
    raw_object_id: int | None,
    run_id: int,
) -> int:
    """Make the bill's link-only fiscal note packages from the offices bill source `source`
    names the given `links` (a snapshot's `fiscal_links`, decision 0517), and return the rows
    added, changed, or removed. A note is keyed by (source, source_key); one that hashes the
    same writes nothing (rule 4). Writes no event and no core.fiscal_notes row, as for the CBO
    links: the roll-up never counts them."""
    offices = FISCAL_LINK_SOURCES.get(source, ())
    if not offices and not links:
        return 0
    changed = 0
    for f in links:
        package_id, outcome = fiscal_store.upsert_source_package(
            cur,
            source=f.source,
            source_key=f.source_key,
            bill_id=str(bill_id),
            version_key=f.version_key or "",  # empty: the panel says only "Fiscal note"
            title=f.title,
            published_on=f.published_on,
            url=f.url,
            raw_object_id=raw_object_id,
            run_id=run_id,
        )
        if outcome != "unchanged":
            fiscal_store.set_link_only(cur, package_id, run_id)
            changed += 1
    if offices:
        changed += fiscal_store.mark_links_removed(
            cur, bill_id, offices, [f.source_key for f in links], run_id
        )
    return changed


def write_relations(cur: Any, snap: BillSnapshot, bill_id: Any) -> int:
    """Make this source's core.bill_relations rows of the bill the snapshot's related bills
    (decision 0381) and return the rows inserted, deleted, or newly linked. A related bill is
    linked by identity (rule 6) when it is stored, and the source's identifier is always kept.
    A row is this source's when its `source` is the snapshot's source; a relation the source
    stops listing is deleted (the table keeps no history). A link another source's row already
    holds (one row per bill, related bill, and kind) is not written twice. Writes no event: the
    spec lists none for a relation."""
    sessions, types, numbers, _ = _related_keys(snap)
    resolved: dict[int, str] = {}
    if sessions:
        cur.execute(_RELATED_BILLS, (sessions, types, numbers, snap.jurisdiction_id))
        resolved = {int(i): b for i, b in cur.fetchall()}
    keyed = [
        r
        for r in snap.related_bills
        if r.session_identifier and r.bill_type and r.base_number is not None
    ]
    target = {id(r): resolved.get(n + 1) for n, r in enumerate(keyed)}
    cur.execute(_STORED_RELATIONS, (bill_id,))
    stored: dict[tuple[str, str], tuple[str, str | None]] = {}
    held: set[tuple[str, str]] = set()  # (kind, related bill id) other sources' rows link
    for rid, rel, ident, kind, source in cur.fetchall():
        if source == snap.source:
            stored[(kind, _relation_ident(ident))] = (rid, rel)
        elif rel is not None:
            held.add((kind, rel))
    own = str(bill_id)
    wanted: dict[tuple[str, str], tuple[str, str | None]] = {}  # -> (identifier, bill id)
    linked: set[tuple[str, str]] = set(held)
    for r in snap.related_bills:
        other = target.get(id(r))
        key = (r.kind, _relation_ident(r.identifier))
        if other == own or key in wanted:
            continue  # the source relates one copy of this bill to another (rule 6)
        if other is not None:
            if (r.kind, other) in linked:
                continue
            linked.add((r.kind, other))
        wanted[key] = (r.identifier, other)
    changed = 0
    gone = [rid for key, (rid, _) in stored.items() if key not in wanted]
    if gone:
        defer(cur, "delete from core.bill_relations where id = any(%s::uuid[])", (gone,))
        changed += len(gone)
    for want, (ident, other) in wanted.items():
        if want in stored:
            rid, rel = stored[want]
            if rel != other:
                defer(
                    cur,
                    "update core.bill_relations set related_bill_id = %s::uuid,"
                    " related_identifier = %s where id = %s",
                    (other, ident, rid),
                )
                changed += 1
            continue
        defer(
            cur,
            "insert into core.bill_relations (bill_id, related_bill_id, related_identifier, kind,"
            " source) values (%s, %s::uuid, %s, %s, %s)",
            (bill_id, other, ident, want[0], snap.source),
        )
        changed += 1
    return changed


def link_waiting_relations(cur: Any, bill_id: Any, session_id: Any, identifier: str) -> None:
    """Link a new bill to the relations other bills of its session wrote before it was stored
    (decision 0381): the related identifier, without spaces and in upper case, is the new
    bill's. A bill of another session links when the bill that names it is next written."""
    defer(
        cur,
        "update core.bill_relations r set related_bill_id = %s"
        " from core.bills h where h.id = r.bill_id and h.session_id = %s and r.bill_id <> %s"
        " and r.related_bill_id is null"
        " and upper(regexp_replace(r.related_identifier, '\\s', '', 'g')) = %s"
        " and not exists (select 1 from core.bill_relations o where o.bill_id = r.bill_id"
        "  and o.related_bill_id = %s and o.kind = r.kind)",
        (bill_id, session_id, bill_id, _relation_ident(identifier), bill_id),
    )


def _session_id(cur: Any, jurisdiction_id: str, identifier: str) -> Any:
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (jurisdiction_id, identifier),
    )
    row = _one(cur)
    if row is None:
        raise LookupError(f"no core.sessions row {jurisdiction_id} {identifier}")
    return row[0]


def _write(
    conn: Any,
    snap: BillSnapshot,
    run_id: int,
    run_kind: RunKind,
    raw_object_id: int | None,
    timezone: str,
    quiet_versions: bool = False,
) -> CommitResult:
    snap = normalize(snap)
    new_hash = content_hash(snap)
    cur = conn.cursor()
    today = datetime.now(UTC).astimezone(ZoneInfo(timezone)).date()
    # Each source compares the snapshot with its own last hash (bill_source_ids.content_hash),
    # so a run of a second source never makes the first rewrite the bill (decision 0014). A
    # second source may already hold the bill under its own key: then it is found by identity.
    # One statement finds the session, the bill, and the owner source (decision 0106).
    cur.execute(
        _FIND_BILL,
        (
            snap.jurisdiction_id,
            snap.session_identifier,
            snap.source,
            snap.source_key,
            snap.bill_type,
            snap.base_number,
            raw_object_id,
            snap.source,
            [v.source_key for v in snap.votes],
            [v.source_key for v in snap.votes],
            *_related_keys(snap),
            snap.jurisdiction_id,
            new_hash,
        ),
    )
    found = _one(cur)
    if found is None:
        raise LookupError(f"no core.sessions row {snap.jurisdiction_id} {snap.session_identifier}")
    session_id = found[0]
    row: Any = None if found[1] is None else (found[1], found[2], found[3])
    owner = snap.source if found[4] is None else str(found[4])
    has_early_hints = bool(found[11])
    is_new = row is None
    if row is not None and row[1] is not None and bytes(row[1]) == new_hash:
        # Unchanged: only what the bill's lookup found still open is relinked (decision 0364).
        unlinked = {(n, k) for n, k in (str(r).split("\x1f", 1) for r in found[8] or ())}
        open_actions = {(h, int(n)) for h, n in (str(r).split(":") for r in found[9] or ())}
        _prefetch_relinks(cur, snap, row[0], session_id, bool(unlinked), bool(open_actions))
        return CommitResult(
            str(row[0]),
            False,
            [],
            0,
            relinked=relink_casts(
                cur,
                [(v.source_key, list(v.casts)) for v in snap.votes],
                stored=(found[6] or [], found[7] or []),
            )
            + relink_bill_sponsors(cur, snap, row[0], session_id, unlinked=unlinked)
            + relink_action_committees(cur, snap, row[0], session_id, open_actions=open_actions)
            + relink_hearing_committees(cur, snap, session_id)
            + (write_relations(cur, snap, row[0]) if found[10] else 0),
        )

    events: list[Event] = []
    base_payload = {"identifier": snap.identifier, "source": snap.source}
    state = bill_state(snap, today)

    # Source precedence (spec section 5, decision 0014). A secondary source writing a bill the
    # primary already holds only fills empty bill fields, adds actions the primary lacks, and
    # writes no stage events. The primary takes over rows a secondary wrote first.
    primary = primary_source(snap.jurisdiction_id)
    takes_over = primary == snap.source
    secondary = False
    source_hashes: dict[str, bytes] = {}
    if not is_new:
        # The other sources' rows of the bill, read with the bill (decision 0364).
        held = [str(r).split("\x1f", 1) for r in found[5] or ()]
        secondary = primary is not None and not takes_over and any(r[0] == primary for r in held)
        source_hashes = {r[0]: bytes.fromhex(r[1]) for r in held if r[1]}
    source_hashes[snap.source] = new_hash
    bill_hash = combined_hash(source_hashes)

    bill_values = (
        snap.jurisdiction_id,
        session_id,
        snap.origin_chamber_id,
        snap.bill_type,
        snap.base_number,
        snap.identifier,
        snap.title,
        snap.short_title,
        snap.description,
        list(snap.classification),
        list(snap.subjects),
        state.stage,
        snap.introduced_on,
        state.last_action_on,
        state.executive_action,
        state.enacted_on,
        snap.effective_on,
        snap.session_law_cite,
        bill_hash,
        raw_object_id,
        run_id,
    )
    if secondary or (takes_over and len(source_hashes) > 1):
        bill_id = row[0]
        _merge_bill(cur, bill_id, snap, state, bill_values, stored_wins=secondary)
    elif is_new:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, short_title, description, classification, subjects,"
            " stage, introduced_on, last_action_on, executive_action, enacted_on, effective_on,"
            " session_law_cite, content_hash, raw_object_id, last_run_id, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
            " %s, %s, %s, now()) returning id",
            bill_values,
        )
        bill_id = _one(cur)[0]
    else:
        bill_id = row[0]
        defer(
            cur,
            "update core.bills set jurisdiction_id = %s, session_id = %s, origin_chamber_id = %s,"
            " bill_type = %s, base_number = %s, identifier = %s, title = %s, short_title = %s,"
            " description = %s, classification = %s, subjects = %s, stage = %s,"
            " introduced_on = %s, last_action_on = %s, executive_action = %s, enacted_on = %s,"
            " effective_on = %s, session_law_cite = %s, content_hash = %s, raw_object_id = %s,"
            " last_run_id = %s, changed_at = now(), removed_at = null where id = %s",
            (*bill_values, bill_id),
        )
    for source_key in (snap.source_key, *snap.other_source_keys):
        defer(
            cur,
            "insert into core.bill_source_ids (source, source_key, bill_id, content_hash)"
            " values (%s, %s, %s, %s) on conflict (source, source_key) do update"
            " set content_hash = excluded.content_hash"
            " where bill_source_ids.bill_id = excluded.bill_id",
            (snap.source, source_key, bill_id, new_hash),
        )
    if is_new:
        events.append(
            Event("bill.introduced", snap.source_key, snap.introduced_on, {**base_payload})
        )
        link_waiting_relations(cur, bill_id, session_id, snap.identifier)
    adopting = takes_over and not is_new and row[1] is None
    _prefetch_reads(
        cur,
        snap,
        bill_id,
        session_id,
        owner,
        takes_over=takes_over,
        secondary=secondary,
        adopting=adopting,
    )

    committee_ids = write_committees(
        cur, snap.jurisdiction_id, snap.committees, raw_object_id, run_id
    )
    linked = snapshot_action_committees(cur, snap, session_id, committee_ids)

    # --- actions and stage -----------------------------------------------------------------
    seen: Counter[bytes] = Counter()
    keyed_actions = []
    for ordinal, action in enumerate(snap.actions, start=1):
        h = action_hash(action.acted_on, action.chamber_id, action.description)
        seen[h] += 1
        keyed_actions.append((h, seen[h], ordinal, action))

    # Every source's actions: (bill_id, action_hash, occurrence) is unique across sources, so
    # an action another source already wrote is reused, never inserted again.
    cur.execute(_STORED_ACTIONS, (owner, bill_id))
    stored: dict[tuple[bytes, int], Any] = {}
    foreign: dict[tuple[bytes, int], Any] = {}  # another source's rows: the hash dedupes them
    for r in cur.fetchall():
        (stored if r[9] else foreign)[(bytes(r[1]), r[2])] = r
    # Where the primary owns the actions outright (decision 0234), a secondary writes none, and
    # the primary retires the others' rows. An action of the primary's dated no later than the
    # last of those rows was announced already in the other source's words: no second event.
    owned = owns_actions(snap.jurisdiction_id)
    replaces = takes_over and owned
    announced_through = (
        max((r[10] for r in foreign.values() if not r[4]), default=None) if replaces else None
    )
    if secondary and owned:
        keyed_actions = []
        stored = {}
    new_action_indexes: set[int] = set()
    current_keys = set()
    inserts: list[tuple[Any, ...]] = []
    for index, (h, occ, ordinal, action) in enumerate(keyed_actions):
        current_keys.add((h, occ))
        committee_id = linked[ordinal - 1]
        existing = stored.get((h, occ))
        if existing is None and (h, occ) in foreign:
            shared = foreign[(h, occ)]
            if shared[4] or takes_over:
                # Its owner dropped it and this source still publishes it, or the primary takes
                # over a secondary's row (decision 0014). Either way it was announced already;
                # marked as removed so the update below rewrites it with this raw object.
                existing = (*shared[:4], True, *shared[5:])
                stored[(h, occ)] = existing
            else:  # the other source's live row: reuse it, offer no event
                continue
        if existing is None:
            inserts.append((h, occ, ordinal, action, committee_id))
            if announced_through is not None and action.acted_on <= announced_through:
                continue
            new_action_indexes.add(index)
            events.append(
                Event(
                    "action.added",
                    _key(h, occ),
                    action.acted_on,
                    {
                        **base_payload,
                        "description": action.description,
                        "chamber_id": action.chamber_id,
                        "classification": list(action.classification),
                    },
                )
            )
        else:
            action_id, _, _, old_ordinal, was_removed, old_cls, old_actor = existing[:7]
            old_committee, old_desc = existing[7:9]
            if committee_id is None:
                # The source names no committee now, or one that no longer matches one to one
                # (a second committee took the name): keep the stored link, as a sponsor keeps
                # its person (decision 0118). Another committee that resolves replaces it.
                committee_id = old_committee
            if (
                old_ordinal != ordinal
                or was_removed
                or list(old_cls or []) != list(action.classification)
                or old_actor != action.actor
                or old_committee != committee_id
                or old_desc != action.description
            ):
                defer(
                    cur,
                    "update core.bill_actions set ordinal = %s, classification = %s, actor = %s,"
                    " committee_id = %s::uuid, description = %s, removed_at = null,"
                    " raw_object_id = %s, last_run_id = %s where id = %s",
                    (
                        ordinal,
                        list(action.classification),
                        action.actor,
                        committee_id,
                        action.description,
                        raw_object_id,
                        run_id,
                        action_id,
                    ),
                )
    _insert_actions(cur, bill_id, inserts, raw_object_id, run_id)
    for (h, occ), r in stored.items():
        if (h, occ) not in current_keys and not r[4]:
            defer(
                cur,
                "update core.bill_actions set removed_at = now(), last_run_id = %s where id = %s",
                (run_id, r[0]),
            )
            events.append(Event("action.removed", _key(h, occ), None, {**base_payload}))
    if replaces:
        retire = [r[0] for k, r in foreign.items() if k not in current_keys and not r[4]]
        if retire:
            defer(
                cur,
                "update core.bill_actions set removed_at = now(), last_run_id = %s"
                " where id = any(%s::uuid[])",
                (run_id, [str(i) for i in retire]),
            )

    # The stage belongs to the primary source: a secondary's actions move nothing.
    for t in () if secondary else state.transitions:
        if t.action_index not in new_action_indexes:
            continue
        acted_on = snap.actions[t.action_index].acted_on
        events.append(
            Event(
                "stage.changed",
                f"{t.from_stage}>{t.to_stage}",
                acted_on,
                {**base_payload, "from": t.from_stage, "to": t.to_stage},
            )
        )
        if t.to_stage in {"enacted", "vetoed"}:
            events.append(Event(f"bill.{t.to_stage}", snap.source_key, acted_on, {**base_payload}))

    # --- versions ---------------------------------------------------------------------------
    # A secondary source adds no versions: the primary (a fast adapter) lists the bill's
    # versions, and the two sources' URLs for one version need not match (decision 0057). The
    # primary takes over a secondary's version at the same URL, as it takes over its actions
    # (decision 0014): one row, its text kept, and no second version.added (decision 0230).
    # A URL whose host alone moved names the same document (decision 0460): the take-over, the
    # match, and the new-document test below all compare URLs through `host_moves`.
    cur.execute(_STORED_VERSIONS, (bill_id, owner, takes_over, _version_urls(snap)))
    stored_rows = [(r[0], r[1], r[2], r[3]) for r in cur.fetchall()]  # id, key, url, removed
    other_urls: set[str] = set()
    if secondary:  # a version the primary already lists (same URL) is not added twice
        cur.execute(_LIVE_VERSION_URLS, (bill_id,))
        other_urls = {canonical_url(r[0]) for r in cur.fetchall()} - {
            canonical_url(r[2]) for r in stored_rows
        }
    # A legislature's own text index lists versions of this bill (decision 0187): a version
    # whose document the feed holds already is not added twice.
    feed_docs: set[str] = set()
    feed = version_source(snap.jurisdiction_id)
    if feed is not None and feed != snap.source and not secondary:
        cur.execute(_FEED_VERSION_URLS, (bill_id, feed))
        feed_docs = {doc_name(r[0]) for r in cur.fetchall()}
    incoming = list(enumerate(() if secondary else snap.versions, start=1))
    matched = _match_versions(stored_rows, [v for _, v in incoming])
    by_id = {r[0]: r for r in stored_rows}
    # A matched row whose key changes (a twin appeared or left, decision 0057) keeps its id.
    # Its new key may be held by another row this write renames or retires, so every such row
    # first takes a placeholder key, then its final one.
    renamed = {
        row_id: v.source_version_key
        for v, row_id in matched.items()
        if row_id is not None and by_id[row_id][1] != v.source_version_key
    }
    targets = set(renamed.values())
    retired = [r for r in stored_rows if r[0] not in set(matched.values())]
    clashing = {r[0]: f"{r[1]}|retired|{r[0]}" for r in retired if r[1] in targets}
    for row_id in [*renamed, *clashing]:
        defer(
            cur,
            "update core.bill_versions set source_version_key = %s where id = %s",
            (f"\x01{row_id}", row_id),
        )
    for row_id, key in {**renamed, **clashing}.items():
        defer(
            cur,
            "update core.bill_versions set source_version_key = %s where id = %s",
            (key, row_id),
        )
    added: list[tuple[int, Any]] = []  # (ordinal, version) of each new row
    # (ordinal, stored id or None for a new row) of each version whose new document the text
    # job reads, in any run: a backfill's jobs wait behind live work (decision 0312).
    fetch: list[tuple[int, Any]] = []
    for ordinal, version in incoming:
        row_id = matched[version]
        if row_id is None and (
            canonical_url(version.url) in other_urls or doc_name(version.url) in feed_docs
        ):
            continue
        values = (
            version.version_label,
            version.note,
            version.version_date,
            ordinal,
            version.url,
            version.media_type,
            raw_object_id,
            run_id,
        )
        # Only the host moved (decision 0460): the row takes the new URL below, but the document
        # is the one already held, so its text stays, no job is queued, and no event is written.
        new_url = row_id is None or not same_document(by_id[row_id][2], version.url)
        if row_id is None:
            added.append((ordinal, version))  # inserted together below (decision 0106)
            version_id = None
        else:
            version_id = row_id
            defer(
                cur,
                "update core.bill_versions set version_label = %s, note = %s, version_date = %s,"
                " ordinal = %s, url = %s, media_type = %s, raw_object_id = %s, last_run_id = %s,"
                " removed_at = null where id = %s",
                (*values, row_id),
            )
            if new_url:
                # A new document under the same version (a PDF that replaces an HTML page, a
                # corrected print): the stored text, its diffs, its summary, and its summary
                # lengths describe the old one. Clear them so the text job reads the new URL. Line
                # maps and sections stay until that job replaces them, because amendment drafts
                # point at sections.
                clear_version_text(cur, row_id)
        if not new_url:
            continue
        # A new version URL is the `version.added` event (spec section 5), whether it is a new
        # version or a new document for a stored one.
        if not quiet_versions:
            events.append(
                Event(
                    "version.added",
                    version.url,
                    version.version_date,
                    {
                        **base_payload,
                        "version_label": version.version_label,
                        "url": version.url,
                    },
                )
            )
        # A URL the text job never reads (a bill page, a host behind a bot challenge) gets no
        # job: it would only die. California's text comes from its pubinfo zips (K-184). A
        # backfill queues text too (decision 0312): a text job writes no event (rule 5).
        if not no_text_job(version.url):
            fetch.append((ordinal, version_id))
    if added:
        cur.execute(
            "insert into core.bill_versions (bill_id, source_version_key, version_label, note,"
            " version_date, ordinal, url, media_type, raw_object_id, last_run_id)"
            " select %s, x.k, x.l, x.n, nullif(x.d, '')::date, x.o::int, x.u, x.m, %s, %s"
            " from unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::text[], %s::text[],"
            " %s::text[]) with ordinality as x(k, l, n, d, o, u, m, i) order by x.i"
            " returning id, ordinal",
            (
                bill_id,
                raw_object_id,
                run_id,
                [v.source_version_key for _, v in added],
                [v.version_label for _, v in added],
                [v.note for _, v in added],
                [v.version_date.isoformat() if v.version_date else "" for _, v in added],
                [str(o) for o, _ in added],
                [str(v.url) for _, v in added],
                [v.media_type for _, v in added],
            ),
        )
        ids = {int(r[1]): r[0] for r in cur.fetchall()}
        fetch = [(o, ids[o] if v is None else v) for o, v in fetch]
    queue_fetches(cur, bill_id, [v for _, v in fetch], live=run_kind != "backfill")
    for row_id, _, _, was_removed in retired:
        if not was_removed:
            defer(
                cur,
                "update core.bill_versions set removed_at = now(), last_run_id = %s where id = %s",
                (run_id, row_id),
            )

    # --- sponsors ---------------------------------------------------------------------------
    # bill_sponsors records no source, so only the primary (or a lone source) writes them.
    # The primary's first write of a bill another source wrote first (found by identity, so
    # it has no hash of its own yet) replaces that source's sponsor list without events: the
    # names differ in form, not in fact, and the other source announced the sponsors already.
    if adopting and snap.sponsors:  # nothing references bill_sponsors rows
        defer(cur, "delete from core.bill_sponsors where bill_id = %s", (bill_id,))
    if not secondary:
        _write_sponsors(
            cur,
            snap,
            bill_id,
            session_id,
            is_new or adopting,
            today,
            [] if adopting else events,
            base_payload,
        )

    # --- related bills (decision 0381): rows only, no event --------------------------------
    write_relations(cur, snap, bill_id)

    # --- fiscal note links (decision 0517): link-only packages, no event ------------------
    write_fiscal_links(cur, snap.source, snap.fiscal_links, bill_id, raw_object_id, run_id)

    # --- votes ------------------------------------------------------------------------------
    _write_votes(
        cur,
        snap,
        bill_id,
        session_id,
        committee_ids,
        raw_object_id,
        run_id,
        owner,
        # A state whose own roll call feed outranks this source for votes (decision 0095).
        secondary or roll_call_source(snap.jurisdiction_id) not in (None, snap.source),
        takes_over,
        events,
        base_payload,
    )

    # --- hearings ---------------------------------------------------------------------------
    for hearing in () if secondary else snap.hearings:
        events.extend(
            _commit_hearing(
                cur,
                snap,
                hearing,
                bill_id,
                session_id,
                raw_object_id,
                run_id,
                run_kind,
                timezone,
                base_payload,
            )
        )

    # An official floor action that a hint already announced writes no second alert, and one
    # that differs from the hint writes one correction (decision 0152). Settled on a backfill
    # too, so a hint never waits on an action the record already holds. Skipped with zero extra
    # round trips when the bill has no early_actions rows (K-286, K-876).
    if has_early_hints and snap.jurisdiction_id in early.SETTLED_JURISDICTIONS:
        events = early.settle(cur, bill_id, events)

    recorded = 0
    if run_kind != "backfill":
        recorded = record_events(cur, bill_id, events, run_id)
    else:
        events = []
    return CommitResult(str(bill_id), True, events, recorded, is_new)


def combined_hash(hashes: dict[str, bytes]) -> bytes:
    """core.bills.content_hash: the one source's hash, or a hash of every source's hash, so it
    changes (and changed_at moves) exactly when one source's snapshot changes (rule 4)."""
    if len(hashes) == 1:
        return next(iter(hashes.values()))
    text = "\n".join(f"{source}:{h.hex()}" for source, h in sorted(hashes.items()))
    return hashlib.sha256(text.encode()).digest()


def _merge_bill(
    cur: Any,
    bill_id: Any,
    snap: BillSnapshot,
    state: Any,
    bill_values: tuple[Any, ...],
    *,
    stored_wins: bool,
) -> None:
    """Write the bill row when two sources hold it (precedence.FILLABLE_FIELDS).

    A secondary source (`stored_wins`) sets a field only where the stored one is empty; the
    stage, identifier, and raw object stay the primary's. The primary sets every field, except
    that a field its own snapshot leaves empty keeps what the secondary filled in.
    """
    values = {
        "origin_chamber_id": snap.origin_chamber_id,
        "title": snap.title or None,
        "short_title": snap.short_title,
        "description": snap.description,
        "classification": list(snap.classification) or None,
        "subjects": list(snap.subjects) or None,
        "introduced_on": snap.introduced_on,
        "last_action_on": state.last_action_on,
        "executive_action": state.executive_action,
        "enacted_on": state.enacted_on,
        "effective_on": snap.effective_on,
        "session_law_cite": snap.session_law_cite,
    }
    assert tuple(values) == FILLABLE_FIELDS
    sets = []
    for name in values:
        if not stored_wins:
            sets.append(f"{name} = coalesce(%s, {name})")
        elif name in ("classification", "subjects"):
            sets.append(f"{name} = case when cardinality({name}) = 0 then coalesce(%s, {name})")
            sets[-1] += f" else {name} end"
        elif name == "title":
            sets.append(f"{name} = case when {name} = '' then coalesce(%s, {name}) else {name} end")
        else:
            sets.append(f"{name} = coalesce({name}, %s)")
    params: list[Any] = list(values.values())
    (jurisdiction_id, session_id, _, bill_type, base_number, identifier) = bill_values[:6]
    stage, bill_hash, raw_object_id, run_id = bill_values[11], *bill_values[18:21]
    if not stored_wins:
        sets += [
            "jurisdiction_id = %s",
            "session_id = %s",
            "bill_type = %s",
            "base_number = %s",
            "identifier = %s",
            "stage = %s",
            "raw_object_id = %s",
        ]
        params += [
            jurisdiction_id,
            session_id,
            bill_type,
            base_number,
            identifier,
            stage,
            raw_object_id,
        ]
    defer(
        cur,
        "update core.bills set " + ", ".join(sets) + ", content_hash = %s, last_run_id = %s,"
        " changed_at = now(), removed_at = null where id = %s",
        (*params, bill_hash, run_id, bill_id),
    )


def _write_sponsors(
    cur: Any,
    snap: BillSnapshot,
    bill_id: Any,
    session_id: Any,
    is_new: bool,
    today: date,
    events: list[Event],
    base_payload: dict[str, Any],
) -> None:
    cur.execute(_STORED_SPONSORS, (bill_id,))
    rows = cur.fetchall()
    # A bill that already existed with no sponsors stored gets its first list quietly: the
    # source has just begun to publish sponsors (the Open States reader, decision 0102), and
    # a sponsor named at introduction is not news. A new bill still announces its sponsors.
    announce = is_new or bool(rows)

    def sponsor_key(person_id: Any, name_raw: str) -> str:
        return str(person_id) if person_id else f"name:{name_raw}"

    # One row per sponsor and kind. Earlier writes stored a sponsor the source lists twice
    # (WSLWS does) as two rows; the copies go, quietly (decision 0102).
    stored: dict[tuple[str, str], tuple[Any, ...]] = {}
    copies = []
    for r in rows:
        key = (sponsor_key(r[1], r[2]), r[3])
        if key in stored:
            copies.append(r[0])
        else:
            stored[key] = r
    if copies:
        defer(cur, "delete from core.bill_sponsors where id = any(%s)", (copies,))

    incoming: list[tuple[SponsorSnap, str | None, tuple[str, str]]] = []
    seen: set[tuple[str, str]] = set()
    for sponsor, person in zip(snap.sponsors, sponsor_people(cur, snap, session_id), strict=True):
        key = (sponsor_key(person, sponsor.name_raw), sponsor.kind)
        if key not in seen:
            seen.add(key)
            incoming.append((sponsor, person, key))
    # A stored row is the same sponsor when its person (or, unmatched, its name) and kind
    # agree. Failing that, the same name and kind where one side has no person: the row was
    # stored before its person could be matched, so it is linked in place, without an event.
    found: dict[tuple[str, str], tuple[Any, ...]] = {}
    for _, _, key in incoming:
        if key in stored:
            found[key] = stored.pop(key)
    for sponsor, person, key in incoming:
        if key in found:
            continue
        for stored_key, r in stored.items():
            # A name stored before the reader repaired its mis-decoded bytes is the same name
            # (decision 0379), so the repair writes no event.
            if (
                (r[2] == sponsor.name_raw or repair_mojibake(r[2]) == sponsor.name_raw)
                and r[3] == sponsor.kind
                and (r[1] is None or person is None)
            ):
                found[key] = stored.pop(stored_key)
                break

    # An unmatched row with no person that repeats a current sponsor's name and kind is a copy
    # of that sponsor, stored before its person was known: it goes too, quietly.
    names = {(s.name_raw, s.kind) for s, _, _ in incoming}
    copies = [k for k, r in stored.items() if r[1] is None and (r[2], r[3]) in names]
    if copies:
        defer(
            cur,
            "delete from core.bill_sponsors where id = any(%s)",
            ([stored[k][0] for k in copies],),
        )
        for k in copies:
            del stored[k]

    added: list[tuple[str | None, str, str, int, date | None, date | None]] = []
    for sponsor, person, key in incoming:
        existing = found.get(key)
        if existing is None:
            added.append(
                (
                    person,
                    sponsor.name_raw,
                    sponsor.kind,
                    sponsor.ordinal,
                    sponsor.added_on or (today if announce and not is_new else None),
                    sponsor.removed_on,
                )
            )
            if announce:
                events.append(
                    Event(
                        "sponsor.changed",
                        f"{key[0]}+add",
                        None,
                        {
                            **base_payload,
                            "name": sponsor.name_raw,
                            "kind": sponsor.kind,
                            "change": "add",
                        },
                    )
                )
            continue
        sponsor_id, old_person, _, _, old_ordinal, old_removed, old_added = existing
        person_id = person or old_person
        added_on = sponsor.added_on or old_added
        if (str(old_person) if old_person else None, old_ordinal, old_removed, old_added) != (
            str(person_id) if person_id else None,
            sponsor.ordinal,
            sponsor.removed_on,
            added_on,
        ):
            defer(
                cur,
                "update core.bill_sponsors set person_id = %s, ordinal = %s, removed_on = %s,"
                " added_on = %s where id = %s",
                (person_id, sponsor.ordinal, sponsor.removed_on, added_on, sponsor_id),
            )
            if sponsor.removed_on is not None and old_removed is None:
                events.append(
                    Event(
                        "sponsor.changed",
                        f"{sponsor_key(person_id, sponsor.name_raw)}+remove",
                        sponsor.removed_on,
                        {
                            **base_payload,
                            "name": sponsor.name_raw,
                            "kind": sponsor.kind,
                            "change": "remove",
                        },
                    )
                )
    if added:
        # The new sponsors in one statement, in the source's order (decision 0106).
        defer(
            cur,
            "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal,"
            " added_on, removed_on)"
            " select %s, nullif(x.pid, '')::uuid, x.n, x.k, x.o::int, nullif(x.a, '')::date,"
            " nullif(x.r, '')::date"
            " from unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::text[], %s::text[])"
            " with ordinality as x(pid, n, k, o, a, r, i) order by x.i",
            (
                bill_id,
                [a[0] or "" for a in added],
                [a[1] for a in added],
                [a[2] for a in added],
                [str(a[3]) for a in added],
                [a[4].isoformat() if a[4] else "" for a in added],
                [a[5].isoformat() if a[5] else "" for a in added],
            ),
        )
    # bill_sponsors records no source, so a source that publishes no sponsors (the Open States
    # backfill, decision 0004) leaves the stored ones alone (decision 0008).
    for (skey, kind), r in stored.items() if snap.sponsors else ():
        if r[5] is None:
            defer(cur, "update core.bill_sponsors set removed_on = %s where id = %s", (today, r[0]))
            events.append(
                Event(
                    "sponsor.changed",
                    f"{skey}+remove",
                    None,
                    {**base_payload, "name": r[2], "kind": kind, "change": "remove"},
                )
            )
    if snap.sponsors:
        # A committee or an office among the sponsors is linked to its committee or classed,
        # in place and quietly, in this transaction (K-225, decision 0306).
        link_bill_sponsors(cur, [bill_id], people=False)


def sponsor_people(cur: Any, snap: BillSnapshot, session_id: Any) -> list[str | None]:
    """Each sponsor's core.people id, in order (decision 0102): the snapshot's own person_id,
    else the source's member id through core.person_source_ids, else the Open States person
    id through core.people.ocd_person_id, else a unique name in the chamber and session."""
    people: list[str | None] = [s.person_id for s in snap.sponsors]
    members = sorted({s.source_member_id for s in snap.sponsors if s.source_member_id})
    by_member: dict[str, str] = {}
    if members:
        cur.execute(_MEMBER_PEOPLE, (snap.source, members))
        by_member = dict(cur.fetchall())
    ocd_ids = sorted({s.ocd_person_id for s in snap.sponsors if s.ocd_person_id})
    by_ocd: dict[str, str] = {}
    if ocd_ids:
        cur.execute(_OCD_PEOPLE, (ocd_ids,))
        by_ocd = dict(cur.fetchall())
    for i, s in enumerate(snap.sponsors):
        if people[i] is None and s.source_member_id:
            people[i] = by_member.get(s.source_member_id)
        if people[i] is None and s.ocd_person_id:
            people[i] = by_ocd.get(s.ocd_person_id)
    left = [i for i, p in enumerate(people) if p is None]
    if left:
        # By name, with the one legislator matcher (K-225, decision 0306): the sponsor's
        # chamber (given, else named by the printed title, else any; a primary sponsor two
        # chambers fit is tried in the origin chamber, decision 0374), seated on the sponsor's
        # date or in the session.
        taken = {(p, s.kind) for s, p in zip(snap.sponsors, people, strict=True) if p}
        names = [
            SponsorName(i, s.name_raw, s.kind, s.chamber_id, s.added_on, snap.origin_chamber_id)
            for i in left
            for s in (snap.sponsors[i],)
        ]
        seats = session_seats(cur, session_id)
        for i, person in match_sponsors(names, seats, taken).items():
            people[i] = person
    return people


def set_sponsor_people(cur: Any, links: Sequence[tuple[str, str]]) -> int:
    """Set these (sponsor row id, person id) links on rows with no person, skipping a person
    already a sponsor of that kind on the bill (K-225: `legislators.link_bill_sponsors` finds
    them; this module stays the one writer of bill tables). Quiet: no event. Returns the rows."""
    if not links:
        return 0
    cur.execute(
        "update core.bill_sponsors s set person_id = x.p::uuid, entity = 'person'"
        " from unnest(%s::text[], %s::text[]) as x(id, p)"
        " where s.id = x.id::uuid and s.person_id is null and not exists (select 1"
        " from core.bill_sponsors o where o.bill_id = s.bill_id and o.kind = s.kind"
        " and o.person_id = x.p::uuid)",
        ([i for i, _ in links], [p for _, p in links]),
    )
    return max(int(cur.rowcount or 0), 0)


def set_sponsor_bodies(cur: Any, rows: Sequence[tuple[str, str | None, str]]) -> int:
    """Set (sponsor row id, committee id or None, entity) on rows with no person: a committee
    that sponsors a bill, or an office ('GOVERNOR'), so it is not counted as a missing person
    (K-225). Quiet: no event. Returns the rows changed."""
    if not rows:
        return 0
    cur.execute(
        "update core.bill_sponsors s set committee_id = nullif(x.c, '')::uuid, entity = x.e"
        " from unnest(%s::text[], %s::text[], %s::text[]) as x(id, c, e)"
        " where s.id = x.id::uuid and s.person_id is null"
        " and (s.committee_id, s.entity) is distinct from (nullif(x.c, '')::uuid, x.e)",
        ([r[0] for r in rows], [r[1] or "" for r in rows], [r[2] for r in rows]),
    )
    return max(int(cur.rowcount or 0), 0)


Tally = tuple[str, date, int, int]


def _tally(
    chamber_id: str, voted_on: date, counts: dict[str, int], positions: Iterable[str] = ()
) -> Tally | None:
    """What identifies one roll call across two sources: chamber, date, ayes, and nays. None
    when the vote has no counts and no casts (it cannot be matched)."""
    by_position: Counter[str] = Counter()
    for label, n in counts.items():
        by_position[_COUNT_POSITIONS.get(" ".join(label.split()).lower(), "")] += n
    if not counts:
        by_position = Counter(positions)
        if not by_position:
            return None
    return (chamber_id, voted_on, by_position["aye"], by_position["nay"])


# A stored vote's casts by position, for matching a roll call that printed no counts (a feed
# whose archive gives only the casts, decision 0096).
_CAST_POSITIONS = (
    "(select coalesce(jsonb_object_agg(p.position, p.n), '{}'::jsonb) from"
    " (select c.position, count(*) as n from core.vote_casts c where c.vote_id = v.id"
    " group by c.position) p)"
)

# The bill's stored roll calls, with this source's marked (read once by `_write_votes`).
_STORED_VOTES = (
    "select v.id, v.source_key, v.removed_at is not null, v.chamber_id, v.voted_on,"
    " v.reported_counts, coalesce(r.source = %s, v.raw_object_id is null), v.motion,"
    f" {_CAST_POSITIONS}"
    " from core.votes v left join ingest.raw_objects r on r.id = v.raw_object_id"
    " where v.bill_id = %s"
    # Committee reports come from their own loader (wa_wslws.reports), not the snapshot.
    " and v.record_kind <> 'committee_report'"
)


def _stored_tally(chamber_id: str, voted_on: date, counts: Any, positions: Any) -> Tally | None:
    """A stored vote's tally: its printed counts, or else its casts."""
    counts = json.loads(counts) if isinstance(counts, str) else counts
    if counts:
        return _tally(chamber_id, voted_on, counts)
    positions = json.loads(positions) if isinstance(positions, str) else positions or {}
    return _tally(chamber_id, voted_on, {k: int(n) for k, n in positions.items()})


VoteIdentity = tuple[str, date, str, int, int]


def vote_identity(
    chamber_id: str, voted_on: date, motion: str | None, counts: dict[str, int]
) -> VoteIdentity:
    """What one source's roll call says, apart from its source key: chamber, date, motion (in
    lower case, spaces collapsed), ayes, and nays (decision 0043)."""
    by_position: Counter[str] = Counter()
    for label, n in counts.items():
        by_position[_COUNT_POSITIONS.get(" ".join(label.split()).lower(), "")] += n
    text = " ".join((motion or "").split()).lower()
    return (chamber_id, voted_on, text, by_position["aye"], by_position["nay"])


def _write_votes(
    cur: Any,
    snap: BillSnapshot,
    bill_id: Any,
    session_id: Any,
    committee_ids: dict[str, str],
    raw_object_id: int | None,
    run_id: int,
    owner: str,
    secondary: bool,
    takes_over: bool,
    events: list[Event],
    base_payload: dict[str, Any],
) -> None:
    # Only this source's votes: a vote another source published is not ours to remove.
    cur.execute(_STORED_VOTES, (owner, bill_id))
    stored_votes: dict[str, tuple[Any, bool]] = {}
    # Another source's live roll calls by tally (decision 0014): one roll call, one row.
    others: dict[Tally, list[Any]] = {}
    # This source's roll calls by what they say, for a source that re-keys one (decision 0043).
    own_by_identity: dict[VoteIdentity, list[str]] = {}
    snap_keys = {v.source_key for v in snap.votes}
    unread = set(snap.votes_unread)  # still listed, not read this time: left as stored
    for (
        vote_id,
        key,
        removed,
        chamber_id,
        voted_on,
        counts,
        own,
        motion,
        cast_positions,
    ) in cur.fetchall():
        counts = json.loads(counts) if isinstance(counts, str) else counts
        if own:
            stored_votes[key] = (vote_id, removed)
            if key not in snap_keys and key not in unread:
                identity = vote_identity(chamber_id, voted_on, motion, counts or {})
                own_by_identity.setdefault(identity, []).append(key)
            continue
        if removed:
            continue
        tally = _stored_tally(chamber_id, voted_on, counts, cast_positions)
        if tally is not None:
            others.setdefault(tally, []).append(vote_id)
    # Decide each roll call first, then write them all together (decision 0364), then announce
    # the new ones in the snapshot's order.
    writes: list[tuple[VoteSnap, bool, list[Any] | None]] = []
    for vote in snap.votes:
        tally = _tally(
            vote.chamber_id, vote.voted_on, vote.reported_counts, (c.position for c in vote.casts)
        )
        match = others.get(tally) if tally is not None else None
        if secondary and match:
            match.pop(0)  # the primary has this roll call
            stored_votes.pop(vote.source_key, None)
            continue
        if vote.source_key not in stored_votes:
            # The same roll call under a new source key: an Open States import gives each new
            # object a random id, so another os database (the dump, then the live one) names
            # it differently. The stored row takes the new key, and nothing is announced again.
            same = own_by_identity.get(
                vote_identity(vote.chamber_id, vote.voted_on, vote.motion, vote.reported_counts)
            )
            if same:
                old_key = same.pop(0)
                cur.execute(
                    "update core.votes set source_key = %s where id = %s"
                    " and not exists (select 1 from core.votes where source_key = %s)",
                    (vote.source_key, stored_votes[old_key][0], vote.source_key),
                )
                if cur.rowcount:
                    stored_votes[vote.source_key] = stored_votes.pop(old_key)
        is_new_vote = stored_votes.pop(vote.source_key, None) is None
        writes.append((vote, is_new_vote, match))
    vote_ids = write_votes(
        cur,
        [w[0] for w in writes],
        bill_id,
        session_id,
        committee_ids,
        raw_object_id,
        run_id,
        snap.source,
    )
    for (vote, is_new_vote, match), vote_id in zip(writes, vote_ids, strict=True):
        if not is_new_vote:
            continue
        if takes_over and match:
            # A secondary wrote this roll call first and announced it: the primary's row
            # replaces it, with no second vote.recorded event.
            _take_over_vote(cur, vote, vote_id, match.pop(0), run_id, snap.source)
            continue
        events.append(
            Event(
                "vote.recorded",
                vote.source_key,
                vote.voted_on,
                {
                    **base_payload,
                    "motion": vote.motion,
                    "chamber_id": vote.chamber_id,
                    "counts": vote.reported_counts,
                    "counts_match": counts_match(vote),
                },
            )
        )
    for key, (vote_id, was_removed) in stored_votes.items():
        if not was_removed and key not in unread:
            defer(
                cur,
                "update core.votes set removed_at = now(), last_run_id = %s where id = %s",
                (run_id, vote_id),
            )


def _take_over_vote(
    cur: Any, vote: VoteSnap, vote_id: Any, other_id: Any, run_id: int, source: str
) -> None:
    """Remove another source's copy of a roll call this source now holds (row `vote_id`), and
    point the copy, and any copy it had replaced, at that row so links to them still work.
    When the copy was held for a count check (spec section 15) and this source's casts add
    up, this complete roll call is the check: the announced event's alerts are released
    (decision 0025)."""
    released = counts_match(vote) is True
    defer(cur, "update core.votes set replaced_by = %s where replaced_by = %s", (vote_id, other_id))
    defer(
        cur,
        "update core.votes set removed_at = now(), last_run_id = %s, replaced_by = %s,"
        " checked_by = case when %s and counts_match is false and checked_at is null"
        " then %s else checked_by end,"
        " checked_at = case when %s and counts_match is false and checked_at is null"
        " then now() else checked_at end"
        " where id = %s",
        (run_id, vote_id, released, f"{source} roll call", released, other_id),
    )


def _relink_casts(cur: Any, votes: Iterable[VoteSnap]) -> int:
    return relink_casts(cur, [(v.source_key, list(v.casts)) for v in votes])


def relink_casts(
    cur: Any,
    votes: list[tuple[str, list[CastSnap]]],
    *,
    stored: tuple[Sequence[Any], Sequence[Any]] | None = None,
) -> int:
    """Link stored casts that have no person to the core.people row their OCD id now names.

    A cast is found by its vote's source_key, name, and position, so only casts whose name and
    position are unique within the vote, and whose OCD id appears once in it, are relinked.
    Linked casts with no party take party and district from the person's role
    (`fill_cast_roles`, decision 0053). Returns the casts linked plus the casts filled, so a
    caller commits whenever either changed.

    `stored`, when the caller read them already: (ids of these votes with a linked cast that
    has no party, ids of these votes with a cast that has no person). With no cast lacking a
    person, nothing is linked and only the parties are filled (decision 0364)."""
    if not votes:
        return 0
    keys: list[str] = []
    names: list[str] = []
    positions: list[str] = []
    ocds: list[str] = []
    for source_key, printed in votes:
        # A cast printed twice counts once here; the update below still requires one stored
        # row of that name and position (a vote stored before K-256 may hold both copies).
        casts = list({_cast_key(c): c for c in printed}.values())
        pairs = Counter((c.name_raw, c.position) for c in casts)
        ocd_counts = Counter(c.ocd_person_id for c in casts if c.ocd_person_id)
        for c in casts:
            if (
                c.person_id is None
                and c.ocd_person_id
                and pairs[(c.name_raw, c.position)] == 1
                and ocd_counts[c.ocd_person_id] == 1
            ):
                keys.append(source_key)
                names.append(c.name_raw)
                positions.append(c.position)
                ocds.append(c.ocd_person_id)
    # Casts linked before their party was filled (decision 0053) get it now too.
    if stored is None:
        cur.execute(
            "select distinct c.vote_id from core.vote_casts c join core.votes v"
            " on v.id = c.vote_id where v.source_key = any(%s) and c.person_id is not null"
            " and c.party_at_vote is null",
            ([key for key, _ in votes],),
        )
        missing = [r[0] for r in cur.fetchall()]
    else:
        missing = list(stored[0])
    filled = fill_cast_roles(cur, missing)
    if stored is not None and not stored[1]:
        return filled  # every cast has a person: none to link by id or name

    def by_name() -> int:
        if stored is not None:
            return link_cast_names(cur, list(stored[1]))
        return _link_names_by_key(cur, [key for key, _ in votes])

    if not keys:
        return filled + by_name()
    cur.execute(
        "update core.vote_casts c set person_id = p.id"
        " from unnest(%s::text[], %s::text[], %s::text[], %s::text[]) as x(vk, n, pos, ocd)"
        " join core.votes v on v.source_key = x.vk"
        " join core.people p on p.ocd_person_id = x.ocd"
        " where c.vote_id = v.id and c.person_id is null and c.name_raw = x.n"
        " and c.position = x.pos and not exists (select 1 from core.vote_casts o"
        " where o.vote_id = v.id and o.person_id = p.id)"
        " and not exists (select 1 from core.vote_casts d where d.vote_id = v.id"
        " and d.name_raw = x.n and d.position = x.pos and d.id <> c.id) returning c.vote_id",
        (keys, names, positions, ocds),
    )
    linked = cur.fetchall()
    filled += fill_cast_roles(cur, sorted({r[0] for r in linked}, key=str))
    return len(linked) + filled + by_name()


def _link_names_by_key(cur: Any, source_keys: list[str]) -> int:
    """Link, by name, the casts no id linked on these stored votes (K-172, decision 0267): a
    member the people import added after the vote was stored is found on the next pass."""
    cur.execute(
        "select distinct c.vote_id from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key = any(%s) and c.person_id is null",
        (source_keys,),
    )
    return link_cast_names(cur, [r[0] for r in cur.fetchall()])


def _insert_actions(
    cur: Any,
    bill_id: Any,
    inserts: list[tuple[bytes, int, int, Any, str | None]],
    raw_object_id: int | None,
    run_id: int,
) -> None:
    """New actions in one statement: a backfill writes millions of them."""
    if not inserts:
        return
    cols: list[list[Any]] = [[] for _ in range(9)]
    for h, occ, ordinal, action, committee_id in inserts:
        for col, value in zip(
            cols,
            (
                ordinal,
                action.acted_on,
                action.chamber_id or "",
                action.actor,
                action.description,
                _SEP.join(action.classification),
                h.hex(),
                occ,
                committee_id or "",
            ),
            strict=True,
        ):
            col.append(value)
    defer(
        cur,
        "insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor,"
        " committee_id, description, classification, action_hash, occurrence, raw_object_id,"
        " last_run_id)"
        " select %s, o, d, nullif(c, ''), a, nullif(m, '')::uuid, t,"
        " case when cl = '' then '{}'::text[] else string_to_array(cl, chr(31)) end,"
        " decode(h, 'hex'), n, %s, %s"
        " from unnest(%s::int[], %s::date[], %s::text[], %s::text[], %s::text[], %s::text[],"
        " %s::text[], %s::int[], %s::text[]) as x(o, d, c, a, t, cl, h, n, m)",
        (bill_id, raw_object_id, run_id, *cols),
    )


def snapshot_action_committees(
    cur: Any, snap: BillSnapshot, session_id: Any, committee_ids: dict[str, str] | None = None
) -> list[str | None]:
    """The committee of each of the snapshot's actions, in order, or None (K-227, decision
    0308): the committee the source keys (`committee_source_key`), else the one its ref names
    (`committee_ref`), else the one the action's text names or, for a report, the committee the
    bill was last referred to in that chamber (`pipeline.committee_refs`)."""
    if not snap.actions:
        return []
    listed = committees(cur, snap.jurisdiction_id, session_id)
    ids = committee_ids or {}
    rows = []
    for a in snap.actions:
        given = ids.get(a.committee_source_key or "") or (
            resolve(a.committee_ref, listed, a.chamber_id) if a.committee_ref else None
        )
        rows.append((a.chamber_id, a.description, a.classification, given))
    return action_committees(rows, listed)


def match_committee_refs(
    cur: Any, refs: Sequence[tuple[str | None, str | None, Any]]
) -> list[str | None]:
    """For each (chamber, ref, session id), the one committee the ref names, or None. A ref two
    committees fit matches nobody, and so does a ref with no chamber (decisions 0118, 0308)."""
    out: list[str | None] = [None] * len(refs)
    wanted = [(i, c, r, s) for i, (c, r, s) in enumerate(refs) if c and r and s]
    if not wanted:
        return out
    cur.execute(
        "select id, jurisdiction_id from core.chambers where id = any(%s)",
        (sorted({w[1] for w in wanted}),),
    )
    jurisdiction = dict(cur.fetchall())
    loaded: dict[tuple[str, str], list[CommitteeRow]] = {}
    for i, chamber, ref, session in wanted:
        j = jurisdiction.get(chamber)
        if j is None:
            continue
        key = (j, str(session))
        if key not in loaded:
            loaded[key] = committees(cur, j, session)
        out[i] = resolve(ref, loaded[key], chamber)
    return out


def relink_action_committees(
    cur: Any,
    snap: BillSnapshot,
    bill_id: Any,
    session_id: Any,
    *,
    open_actions: set[tuple[str, int]] | None = None,
) -> int:
    """Set the committee of one bill's stored actions that have none, when the snapshot
    (unchanged, so not rewritten) now names a committee on file: a roster or hearing loaded
    after the bill. Matched by action hash and occurrence, set in place, with no event and no
    change to `changed_at` (decisions 0118, 0308). Returns the rows set. `open_actions`: the
    (hash hex, occurrence) of the bill's actions with no committee, when the caller read them
    already; only those can be set (decision 0364)."""
    if open_actions is not None and not open_actions:
        return 0
    linked = snapshot_action_committees(cur, snap, session_id)
    seen: Counter[bytes] = Counter()
    pairs: list[tuple[str, int, str]] = []
    for action, committee_id in zip(snap.actions, linked, strict=True):
        h = action_hash(action.acted_on, action.chamber_id, action.description)
        seen[h] += 1
        if committee_id is not None and (
            open_actions is None or (h.hex(), seen[h]) in open_actions
        ):
            pairs.append((h.hex(), seen[h], committee_id))
    return _set_action_committees(cur, bill_id, pairs)


def relink_hearing_committees(cur: Any, snap: BillSnapshot, session_id: Any) -> int:
    """Set the committee of the snapshot's stored hearings that have none, when the source names
    the committee but keys none and the name now fits one committee on file (decision 0308).
    In place, with no event. Returns the hearings set."""
    named = [h for h in snap.hearings if h.committee_name and not h.committee_source_key]
    if not named:
        return 0
    listed = committees(cur, snap.jurisdiction_id, session_id)
    pairs = [
        (h.source_key, c)
        for h in named
        if (c := resolve(h.committee_name, listed, h.chamber_id)) is not None
    ]
    if not pairs:
        return 0
    cur.execute(
        "update core.hearings x set committee_id = u.c::uuid"
        " from unnest(%s::text[], %s::text[]) as u(k, c)"
        " where x.source_key = u.k and x.committee_id is null",
        ([p[0] for p in pairs], [p[1] for p in pairs]),
    )
    done = max(int(cur.rowcount or 0), 0)
    if done:
        committees_changed(snap.jurisdiction_id)  # a hearing can make its committee one that sat
    return done


def _set_action_committees(cur: Any, bill_id: Any, pairs: list[tuple[str, int, str]]) -> int:
    """(action hash hex, occurrence, committee id) for one bill's actions with no committee."""
    if not pairs:
        return 0
    cur.execute(
        "update core.bill_actions a set committee_id = u.c::uuid"
        " from unnest(%s::text[], %s::int[], %s::text[]) as u(h, occ, c)"
        " where a.bill_id = %s and a.action_hash = decode(u.h, 'hex')"
        " and a.occurrence = u.occ and a.committee_id is null",
        ([p[0] for p in pairs], [p[1] for p in pairs], [p[2] for p in pairs], bill_id),
    )
    return max(int(cur.rowcount or 0), 0)


def link_action_committees(
    cur: Any, refs: Sequence[tuple[Any, str | None, str | None, Any]]
) -> int:
    """Link stored actions to the committee their text names, in place, with no events and no
    move of `changed_at` (decision 0118). `refs` are (action id, chamber, ref, session id),
    for actions stored before the committer matched refs. Only an action with no committee is
    set, and only when the ref matches one committee. Returns the rows set."""
    found = match_committee_refs(cur, [(c, r, s) for _, c, r, s in refs])
    pairs = [(str(a), m) for (a, _, _, _), m in zip(refs, found, strict=True) if m is not None]
    if not pairs:
        return 0
    cur.execute(
        "update core.bill_actions a set committee_id = u.c::uuid"
        " from unnest(%s::uuid[], %s::text[]) as u(id, c)"
        " where a.id = u.id and a.committee_id is null",
        ([p[0] for p in pairs], [p[1] for p in pairs]),
    )
    return max(int(cur.rowcount or 0), 0)


def link_action_committee_keys(
    cur: Any,
    jurisdiction_id: str,
    committees: Iterable[CommitteeSnap],
    links: Sequence[tuple[Any, str]],
    run_id: int,
) -> int:
    """Link stored actions to committees a source names by id: `links` are (action id,
    CommitteeSnap.source_key), and `committees` the snaps they name, which are upserted first.
    Only an action with no committee is set; no events, no move of `changed_at` (decision
    0118). Returns the rows set."""
    ids = write_committees(cur, jurisdiction_id, committees, None, run_id)
    pairs = [(str(a), ids[k]) for a, k in links if k in ids]
    if not pairs:
        return 0
    cur.execute(
        "update core.bill_actions a set committee_id = u.c::uuid"
        " from unnest(%s::uuid[], %s::text[]) as u(id, c)"
        " where a.id = u.id and a.committee_id is null",
        ([p[0] for p in pairs], [p[1] for p in pairs]),
    )
    return max(int(cur.rowcount or 0), 0)


def write_committees(
    cur: Any,
    jurisdiction_id: str,
    committees: Iterable[CommitteeSnap],
    raw_object_id: int | None,
    run_id: int,
) -> dict[str, str]:
    """Upsert committees (parents first) and return their ids by source_key. A committee whose
    stored fields already match is not rewritten. The kind comes from the shared classifier
    (committee_kinds, decision 0264), and a subcommittee takes its parent's. A top-level
    committee whose key has no active row takes the one stored committee of its chamber and
    name instead of a new row (K-422, decision 0480)."""
    committees = list(committees)
    ids: dict[str, str] = {}
    kinds: dict[str, str] = {}
    for key, found in resolve_keys(cur, jurisdiction_id, committees).items():
        ids[key], kinds[key] = found.committee_id, found.kind
    for c in sorted(committees, key=lambda c: (c.parent_source_key is not None, c.source_key)):
        if c.source_key in ids:
            continue
        parent = ids.get(c.parent_source_key or "")
        parent_kind = kinds.get(c.parent_source_key or "")
        if c.parent_source_key and parent is None:
            cur.execute(
                "select id, kind, active, chamber_id, name, parent_id from core.committees"
                " where source_key = %s",
                (c.parent_source_key,),
            )
            found = _one(cur)
            if found is not None:
                parent, parent_kind = canonical_parent(cur, jurisdiction_id, tuple(found))
        kind = kind_for(jurisdiction_id, c.name, c.kind, parent_kind)
        kinds[c.source_key] = kind
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, parent_id, name, kind,"
            " classification, source_key, raw_object_id, last_run_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (source_key) do update set chamber_id = excluded.chamber_id,"
            " parent_id = coalesce(excluded.parent_id, committees.parent_id),"
            " name = excluded.name, kind = excluded.kind,"
            " classification = excluded.classification, raw_object_id = excluded.raw_object_id,"
            " last_run_id = excluded.last_run_id"
            " where (committees.chamber_id, committees.name, committees.kind,"
            " committees.classification) is distinct from (excluded.chamber_id, excluded.name,"
            " excluded.kind, excluded.classification)"
            " or (excluded.parent_id is not null"
            " and committees.parent_id is distinct from excluded.parent_id)"
            " returning id",
            (
                jurisdiction_id,
                c.chamber_id,
                parent,
                c.name,
                kind,
                c.classification,
                c.source_key,
                raw_object_id,
                run_id,
            ),
        )
        row = _one(cur)
        if row is None:
            cur.execute("select id from core.committees where source_key = %s", (c.source_key,))
            row = _one(cur)
        else:
            committees_changed(jurisdiction_id)  # inserted or rewritten
        ids[c.source_key] = str(row[0])
    return ids


# Every column that references core.committees besides committee_members (schema.sql).
_COMMITTEE_REFERENCES = (
    ("bill_sponsors", "core.bill_sponsors", "committee_id"),
    ("bill_actions", "core.bill_actions", "committee_id"),
    ("amendments", "core.amendments", "committee_id"),
    ("votes", "core.votes", "committee_id"),
    ("hearings", "core.hearings", "committee_id"),
    ("subcommittees", "core.committees", "parent_id"),
)


def fold_committee_copies(cur: Any, pairs: Sequence[tuple[str, str]]) -> Counter[str]:
    """For each (copy, canonical) committee id pair, move the copy's seats and every reference
    to the canonical row and retire the copy (K-422, decision 0480). A seat the canonical row
    already holds stays on the copy rather than collide with the unique key. Deletes nothing,
    records no event. Returns rows moved by table, and committees retired."""
    counts: Counter[str] = Counter()
    if not pairs:
        return counts
    copies = [p[0] for p in pairs]
    canonical = [p[1] for p in pairs]
    committees_changed()  # seats move and copies retire; the jurisdiction is not at hand
    pairing = " from unnest(%s::uuid[], %s::uuid[]) as u(copy, canon)"
    cur.execute(
        "update core.committee_members m set committee_id = u.canon"
        + pairing
        + " where m.committee_id = u.copy and not exists (select 1 from core.committee_members x"
        " where x.committee_id = u.canon and x.person_id = m.person_id"
        " and x.session_id = m.session_id and x.role = m.role)",
        (copies, canonical),
    )
    counts["committee_members"] += max(int(cur.rowcount or 0), 0)
    for label, table, column in _COMMITTEE_REFERENCES:
        cur.execute(
            f"update {table} t set {column} = u.canon" + pairing + f" where t.{column} = u.copy",
            (copies, canonical),
        )
        counts[label] += max(int(cur.rowcount or 0), 0)
    cur.execute(
        "update core.committees set active = false where id = any(%s::uuid[]) and active",
        (copies,),
    )
    counts["committees_retired"] += max(int(cur.rowcount or 0), 0)
    return counts


def add_committee(
    cur: Any,
    jurisdiction_id: str,
    c: CommitteeSnap,
    raw_object_id: int | None,
    run_id: int,
) -> str:
    """The id of the committee with this source_key, inserting it (with the classifier's kind)
    when it is missing. An existing row is left as it is: the congress-legislators committee
    import uses this for keys BILLSTATUS also writes, so the two never rename one committee
    back and forth (decision 0264)."""
    parent_id, parent_kind = None, None
    if c.parent_source_key:
        cur.execute(
            "select id, kind from core.committees where source_key = %s", (c.parent_source_key,)
        )
        found = _one(cur)
        if found is not None:
            parent_id, parent_kind = str(found[0]), str(found[1])
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, parent_id, name, kind,"
        " classification, source_key, raw_object_id, last_run_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (source_key) do nothing returning id",
        (
            jurisdiction_id,
            c.chamber_id,
            parent_id,
            c.name,
            kind_for(jurisdiction_id, c.name, c.kind, parent_kind),
            c.classification,
            c.source_key,
            raw_object_id,
            run_id,
        ),
    )
    row = _one(cur)
    if row is not None:
        committees_changed(jurisdiction_id)
    if row is None:
        cur.execute("select id from core.committees where source_key = %s", (c.source_key,))
        row = _one(cur)
    return str(row[0])


def reclassify_committees(cur: Any, run_id: int) -> int:
    """Set every stored committee's kind to the shared classifier's (decision 0264), parents
    before their subcommittees, outside the jurisdictions that keep their own table
    (Washington). Writes only the rows whose kind changes. Returns how many changed."""
    cur.execute(
        "with recursive tree as ("
        " select id, parent_id, name, kind, jurisdiction_id, 0 as depth from core.committees"
        "  where parent_id is null"
        " union all select c.id, c.parent_id, c.name, c.kind, c.jurisdiction_id, t.depth + 1"
        "  from core.committees c join tree t on c.parent_id = t.id where t.depth < 5)"
        " select id, parent_id, name, kind, jurisdiction_id from tree"
        " where not (jurisdiction_id = any(%s)) order by depth, id",
        (sorted(OWN_TABLE),),
    )
    kinds: dict[str, str] = {}
    changed: list[tuple[str, str]] = []
    for cid, parent, name, kind, _jur in cur.fetchall():
        new = classify(name, kinds.get(str(parent)) if parent else None)
        kinds[str(cid)] = new
        if new != kind:
            changed.append((str(cid), new))
    if changed:
        cur.execute(
            "update core.committees c set kind = u.k, last_run_id = %s"
            " from unnest(%s::uuid[], %s::text[]) as u(id, k)"
            " where c.id = u.id and c.kind is distinct from u.k",
            (run_id, [c[0] for c in changed], [c[1] for c in changed]),
        )
    return len(changed)


def check_vote(conn: Any, vote_id: str, by: str) -> bool:
    """Records that a person checked a vote flagged for counts that do not add up, which
    releases its alerts (spec section 15, decision 0025). Returns False when no unchecked
    flagged vote has that id. Commits."""
    if not by.strip():
        raise ValueError("name the person who checked the vote")
    cur = conn.cursor()
    cur.execute(
        "update core.votes set checked_by = %s, checked_at = now()"
        " where id = %s and counts_match is false and checked_at is null",
        (by.strip(), vote_id),
    )
    done = (cur.rowcount or 0) > 0
    conn.commit()
    return done


def set_stored_action_committees(cur: Any, pairs: Sequence[tuple[str, str]]) -> int:
    """Set the committee of stored actions, by (action id, committee id), where the action has
    none (the K-227 catch-up, decision 0308). In place, no events. Returns the rows set."""
    if not pairs:
        return 0
    cur.execute(
        "update core.bill_actions a set committee_id = u.c::uuid"
        " from unnest(%s::uuid[], %s::text[]) as u(id, c)"
        " where a.id = u.id and a.committee_id is null",
        ([p[0] for p in pairs], [p[1] for p in pairs]),
    )
    return max(int(cur.rowcount or 0), 0)


def set_vote_committees(cur: Any, changes: Mapping[str, str]) -> int:
    """Set stored votes' committees, by vote id (decision 0771). In place: no events, casts or
    hashes change. Returns the votes set."""
    if not changes:
        return 0
    cur.execute(
        "update core.votes v set committee_id = u.cid"
        " from unnest(%s::uuid[], %s::uuid[]) u(id, cid) where v.id = u.id",
        (list(changes), list(changes.values())),
    )
    return max(int(cur.rowcount or 0), 0)


def fill_vote_order(cur: Any, orders: Mapping[str, tuple[int | None, datetime | None]]) -> int:
    """Fill stored votes' missing day_seq and voted_at by source key (K-860, decision 0770).
    Fill holes only. A concurrent live read wins, even when it supplies only a time."""
    if not orders:
        return 0
    cur.execute(
        """update core.votes v
              set day_seq = coalesce(v.day_seq, x.seq),
                  voted_at = coalesce(v.voted_at, x.stamp::timestamptz)
             from unnest(%s::text[], %s::int[], %s::text[]) x(key, seq, stamp)
            where v.source_key = x.key and v.record_kind = 'roll_call'
              and ((v.day_seq is null and x.seq is not null)
                or (v.voted_at is null and x.stamp is not null))""",
        (
            list(orders),
            [seq for seq, _ in orders.values()],
            [at.isoformat() if at else None for _, at in orders.values()],
        ),
    )
    return int(cur.rowcount)


def clear_vote_committees(
    cur: Any, jurisdiction_id: str, where: str, params: Sequence[Any] = ()
) -> int:
    """Clear the committee of this jurisdiction's votes matching `where`, a fixed predicate on
    `v` (decision 0771). In place, no events. Returns the votes cleared."""
    cur.execute(
        "update core.votes v set committee_id = null from core.chambers c"
        f" where c.id = v.chamber_id and c.jurisdiction_id = %s and {where}",
        (jurisdiction_id, *params),
    )
    return max(int(cur.rowcount or 0), 0)


def add_unresolved_committee(cur: Any, jurisdiction_id: str, chamber_id: str, key: str) -> str:
    """The chamber's inactive "Unresolved committee" (decision 0771), made on first use."""
    cur.execute("select id::text from core.committees where source_key = %s", (key,))
    row = cur.fetchone()
    if row:
        return str(row[0])
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, active, source_key)"
        " values (%s, %s, 'Unresolved committee', false, %s)"
        " on conflict (source_key) do nothing",
        (jurisdiction_id, chamber_id, key),
    )
    cur.execute("select id::text from core.committees where source_key = %s", (key,))
    return str(cur.fetchone()[0])


def write_vote(
    cur: Any,
    vote: VoteSnap,
    bill_id: Any,
    session_id: Any,
    committee_ids: dict[str, str],
    raw_object_id: int | None,
    run_id: int,
    source: str | None = None,
) -> Any:
    """Upsert one vote by source_key and replace its casts. Returns the vote id (`write_votes`
    for one vote)."""
    return write_votes(
        cur, [vote], bill_id, session_id, committee_ids, raw_object_id, run_id, source
    )[0]


# Upsert votes by source_key, in order. Casts are the vote's own rows; a corrected roll call
# replaces them. The upsert clears the stored casts in the same statement (decision 0106), and
# the insert after it sees them gone.
_UPSERT_VOTES = f"""
with x as (
  select * from unnest(%s::text[], %s::text[], %s::date[], %s::text[], %s::text[], %s::text[],
                       %s::int[], %s::text[], %s::text[], %s::text[], %s::text[], %s::bool[],
                       %s::text[], %s::int[])
         with ordinality as x(ch, cm, d, t, mo, mk, dir, th, rk, res, rc, cmatch, k, seq, i)
), v as (
  insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on, voted_at,
                          motion, motion_kind, direction, threshold, record_kind, result,
                          reported_counts, counts_match, raw_object_id, last_run_id,
                          source_key, day_seq)
  select %s::uuid, x.ch, %s::uuid, x.cm::uuid, x.d, x.t::timestamptz, x.mo, x.mk,
         x.dir::smallint, x.th, x.rk, x.res, x.rc::jsonb, x.cmatch,
         %s::bigint, %s::bigint, x.k, x.seq
    from x order by x.i
  on conflict (source_key) do update set session_id = excluded.session_id,
    chamber_id = excluded.chamber_id, bill_id = excluded.bill_id,
    committee_id = excluded.committee_id, voted_on = excluded.voted_on,
    voted_at = excluded.voted_at, day_seq = excluded.day_seq, motion = excluded.motion,
    motion_kind = excluded.motion_kind, direction = excluded.direction,
    threshold = excluded.threshold, record_kind = excluded.record_kind,
    result = excluded.result, reported_counts = excluded.reported_counts,
    -- A later copy without casts (counts_match null) keeps the last known check, so a held
    -- vote is not released by a fetch that had nothing to compare (decision 0025).
    counts_match = coalesce(excluded.counts_match, core.votes.counts_match),
    raw_object_id = excluded.raw_object_id,
    last_run_id = excluded.last_run_id, removed_at = null, replaced_by = null
  returning id, source_key, committee_id, chamber_id, motion, motion_kind, threshold, record_kind
), gone as (
  delete from core.vote_casts c using v where c.vote_id = v.id
)
select id, source_key, committee_id is null and ({COMMITTEE_VOTE}) from v
"""


def _voted_at(vote: VoteSnap) -> str | None:
    """The vote's time as text for a timestamptz array. A time with no zone is read in the
    session's zone, as a timestamp parameter was."""
    return None if vote.voted_at is None else vote.voted_at.isoformat()


def write_votes(
    cur: Any,
    votes: Sequence[VoteSnap],
    bill_id: Any,
    session_id: Any,
    committee_ids: dict[str, str],
    raw_object_id: int | None,
    run_id: int,
    source: str | None = None,
) -> list[Any]:
    """Upsert votes by source_key and replace their casts, in a few statements for all of them
    (decision 0364). Returns the vote ids, in order. With `source`, casts carrying the source's
    member id are linked to people (pipeline.casts, K-15). A cast the source printed twice is
    stored once (`unrepeated`); the snapshot and its content hash keep the source's list. Two
    votes with one source_key are written one after the other, the later one last."""
    votes = [drop_repeat_casts(v) for v in votes]
    if not votes:
        return []
    keys = [v.source_key for v in votes]
    if len(set(keys)) < len(keys):  # one upsert cannot touch a row twice
        return [
            write_votes(
                cur, [v], bill_id, session_id, committee_ids, raw_object_id, run_id, source
            )[0]
            for v in votes
        ]
    # Standalone vote feeds carry no bill snapshot to populate committee_ids.
    missing = {
        v.committee_source_key
        for v in votes
        if v.committee_source_key and v.committee_source_key not in committee_ids
    }
    stored: dict[tuple[str, str], str] = {}
    if missing:
        cur.execute(
            "select source_key, chamber_id, id::text from core.committees"
            " where source_key = any(%s)",
            (sorted(missing),),
        )
        stored = {(key, chamber): cid for key, chamber, cid in cur.fetchall()}
    bodies = [
        committee_ids.get(v.committee_source_key or "")
        or stored.get((v.committee_source_key or "", v.chamber_id))
        for v in votes
    ]
    cur.execute(
        _UPSERT_VOTES,
        (
            [v.chamber_id for v in votes],
            bodies,
            [v.voted_on for v in votes],
            [_voted_at(v) for v in votes],
            [v.motion for v in votes],
            [
                "committee"
                if not body and v.committee_source_key and v.threshold != "majority_committee"
                else v.motion_kind
                for v, body in zip(votes, bodies, strict=True)
            ],
            [v.direction for v in votes],
            [v.threshold for v in votes],
            [v.record_kind for v in votes],
            [v.result for v in votes],
            [json.dumps(v.reported_counts, sort_keys=True) for v in votes],
            [counts_match(v) for v in votes],
            keys,
            [v.day_seq for v in votes],
            None if session_id is None else str(session_id),
            None if bill_id is None else str(bill_id),
            raw_object_id,
            run_id,
        ),
    )
    written = cur.fetchall()
    by_key = {str(k): i for i, k, _ in written}
    ids = [by_key[k] for k in keys]
    link_vote_committees(
        cur,
        [i for i, _, needs_link in written if needs_link],
        {v.source_key: v.committee_ref for v in votes if v.committee_ref},
    )
    with_casts = [(i, v) for i, v in zip(ids, votes, strict=True) if v.casts]
    if not with_casts:
        return ids
    casts = [(str(i), c) for i, v in with_casts for c in v.casts]
    defer(
        cur,
        "insert into core.vote_casts (vote_id, person_id, name_raw, position, source_member_id)"
        " select x.vid::uuid, coalesce(nullif(x.pid, '')::uuid, p.id), x.n, x.pos,"
        " nullif(x.mid, '')"
        " from unnest(%s::text[], %s::text[], %s::text[], %s::text[], %s::text[], %s::text[])"
        " with ordinality as x(vid, pid, n, pos, ocd, mid, i)"
        " left join core.people p on p.ocd_person_id = nullif(x.ocd, '') order by x.i"
        " on conflict (vote_id, person_id) where person_id is not null do nothing",
        (
            [i for i, _ in casts],
            [c.person_id or "" for _, c in casts],
            [c.name_raw for _, c in casts],
            [c.position for _, c in casts],
            [c.ocd_person_id or "" for _, c in casts],
            [c.source_member_id or "" for _, c in casts],
        ),
    )
    cast_votes = [str(i) for i, _ in with_casts]
    if source is not None:
        defer(cur, _LINK + " and c.vote_id = any(%s::uuid[])", (source, cast_votes))
    # Party and district from the role (decision 0053), for the casts linked so far.
    defer(
        cur,
        _PARTY_ROLE.replace("v.source_key like %s{scope}", "c.vote_id = any(%s::uuid[])"),
        (cast_votes,),
    )
    # Casts no id linked: by a name one seated member has (K-172, decision 0267). A cast that
    # names no one goes, and one printed for several members is split; these votes' counts are
    # checked again unless the source marked the check failed (K-338, decision 0410).
    fresh = {str(i) for i, v in with_casts if not v.count_failed}
    link_cast_names(cur, cast_votes, fresh=fresh)
    return ids


def write_loose_votes(
    conn: Any,
    votes: Iterable[VoteSnap],
    *,
    jurisdiction_id: str,
    session_identifier: str,
    committees: Iterable[CommitteeSnap] = (),
    run_id: int,
    raw_object_id: int | None,
) -> int:
    """Votes on no bill (nominations, rules), inside the caller's transaction. Each is written
    once; a vote already stored is left alone. A vote on no bill has no bill to carry an event,
    so this writes no events in any run kind. Casts of stored votes whose legislator has since
    loaded are linked (`_relink_casts`). Returns the number of votes written."""
    cur = conn.cursor()
    pending: list[VoteSnap] = []
    stored: list[VoteSnap] = []
    votes_list = list(votes)
    for vote in votes_list:
        cur.execute("select 1 from core.votes where source_key = %s", (vote.source_key,))
        (pending if _one(cur) is None else stored).append(vote)
    if pending:
        session_id = _session_id(cur, jurisdiction_id, session_identifier)
        # A loose vote stored under another key of the same source (decision 0043) takes the
        # new key and is left alone.
        cur.execute(
            "select v.id, v.chamber_id, v.voted_on, v.motion, v.reported_counts"
            " from core.votes v join ingest.raw_objects r on r.id = v.raw_object_id"
            " where v.session_id = %s and v.bill_id is null and r.source = ("
            " select source from ingest.raw_objects where id = %s)"
            " and not (v.source_key = any(%s))",
            (session_id, raw_object_id, [v.source_key for v in votes_list]),
        )
        by_identity: dict[VoteIdentity, list[Any]] = {}
        for vote_id, chamber_id, voted_on, motion, counts in cur.fetchall():
            counts = json.loads(counts) if isinstance(counts, str) else counts
            identity = vote_identity(chamber_id, voted_on, motion, counts or {})
            by_identity.setdefault(identity, []).append(vote_id)
        still: list[VoteSnap] = []
        for vote in pending:
            same = by_identity.get(
                vote_identity(vote.chamber_id, vote.voted_on, vote.motion, vote.reported_counts)
            )
            if same:
                cur.execute(
                    "update core.votes set source_key = %s where id = %s",
                    (vote.source_key, same.pop(0)),
                )
                stored.append(vote)
            else:
                still.append(vote)
        pending = still
    _relink_casts(cur, stored)
    if not pending:
        return 0
    wanted = {v.committee_source_key for v in pending}
    committee_ids = write_committees(
        cur,
        jurisdiction_id,
        [c for c in committees if c.source_key in wanted],
        raw_object_id,
        run_id,
    )
    for vote in pending:
        write_vote(cur, vote, None, session_id, committee_ids, raw_object_id, run_id)
    return len(pending)


@dataclass(frozen=True)
class VotesResult:
    bill_id: str
    written: int  # votes inserted or rewritten
    recorded: int  # events record_event wrote


# Stored votes by source key: (key, bill id, the SHA-256 of the payload they came from).
_STORED_BY_KEY = (
    "select v.source_key, v.bill_id, r.sha256 from core.votes v"
    " left join ingest.raw_objects r on r.id = v.raw_object_id where v.source_key = any(%s)"
)


def commit_bill_votes(
    conn: Any,
    votes: Iterable[VoteSnap],
    *,
    source: str,
    jurisdiction_id: str,
    session_identifier: str,
    bill_type: str,
    base_number: int,
    run_id: int,
    run_kind: RunKind,
    raw_object_id: int | None,
) -> VotesResult | None:
    """Roll calls that a vote source publishes apart from the bill record (the House Clerk and
    the Senate, K-07, decision 0015), in a transaction of their own.

    The bill must already be stored (the BILLSTATUS runner writes it); returns None, writing
    nothing, when it is not. The bill row and its content_hash are not touched. A vote whose
    stored payload has the same SHA-256 is skipped, so the same payload twice writes nothing.
    A vote that is new to core.votes records vote.recorded (not on a backfill run)."""
    cur = conn.cursor()
    votes = list(votes)
    try:
        # The session, the bill, and the payload's SHA-256 in one statement (decision 0364).
        cur.execute(
            "select s.id, b.id, b.identifier, (select sha256 from ingest.raw_objects where id = %s)"
            " from core.sessions s left join core.bills b on b.session_id = s.id"
            " and b.bill_type = %s and b.base_number = %s"
            " where s.jurisdiction_id = %s and s.identifier = %s",
            (raw_object_id, bill_type, base_number, jurisdiction_id, session_identifier),
        )
        found = _one(cur)
        if found is None:
            raise LookupError(f"no core.sessions row {jurisdiction_id} {session_identifier}")
        session_id = found[0]
        if found[1] is None:
            conn.rollback()
            return None
        bill_id, identifier = found[1], found[2]
        new_sha = None if raw_object_id is None or found[3] is None else bytes(found[3])
        events: list[Event] = []
        # A state's own roll call feed takes over the bill source's copy of a roll call
        # (decision 0095): another source's live vote with the same tally is removed, and
        # nothing is announced again.
        others: dict[Tally, list[Any]] = {}
        if roll_call_source(jurisdiction_id) == source:
            prefetch(cur, _STORED_BY_KEY, ([v.source_key for v in votes],))
            cur.execute(
                "select v.id, v.chamber_id, v.voted_on, v.reported_counts,"
                f" {_CAST_POSITIONS} from core.votes v"
                " left join ingest.raw_objects r on r.id = v.raw_object_id"
                " where v.bill_id = %s and v.removed_at is null"
                " and v.record_kind <> 'committee_report'"
                " and r.source is distinct from %s order by v.id",
                (bill_id, source),
            )
            for vote_id, chamber_id, voted_on, counts, cast_positions in cur.fetchall():
                tally = _stored_tally(chamber_id, voted_on, counts, cast_positions)
                if tally is not None:
                    others.setdefault(tally, []).append(vote_id)
        # Every vote's stored row in one read, then the votes to write in one batch.
        cur.execute(_STORED_BY_KEY, ([v.source_key for v in votes],))
        held = {str(r[0]): (r[1], r[2]) for r in cur.fetchall()}
        writes: list[tuple[VoteSnap, bool]] = []
        for vote in votes:
            stored = held.get(vote.source_key)
            if (
                stored is not None
                and new_sha is not None
                and stored[1] is not None
                and bytes(stored[1]) == new_sha
                and str(stored[0]) == str(bill_id)
            ):
                continue
            writes.append((vote, stored is None))
            # A later vote of the same key finds this one stored, as it did one at a time.
            held[vote.source_key] = (bill_id, new_sha)
        vote_ids = write_votes(
            cur, [v for v, _ in writes], bill_id, session_id, {}, raw_object_id, run_id
        )
        for (vote, is_new), vote_id in zip(writes, vote_ids, strict=True):
            tally = _tally(
                vote.chamber_id,
                vote.voted_on,
                vote.reported_counts,
                (c.position for c in vote.casts),
            )
            match = others.get(tally) if tally is not None and is_new else None
            if match:
                _take_over_vote(cur, vote, vote_id, match.pop(0), run_id, source)
                continue
            if is_new:
                events.append(
                    Event(
                        "vote.recorded",
                        vote.source_key,
                        vote.voted_on,
                        {
                            "identifier": identifier,
                            "source": source,
                            "motion": vote.motion,
                            "chamber_id": vote.chamber_id,
                            "counts": vote.reported_counts,
                            "counts_match": counts_match(vote),
                        },
                    )
                )
        written = len(writes)
        recorded = 0
        if run_kind != "backfill":
            recorded = record_events(cur, bill_id, events, run_id)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return VotesResult(str(bill_id), written, recorded)


# --- versions from a text index feed -------------------------------------------------------
# Versions from a legislature's own text index (decision 0187).
# Rhode Island's bills come from Open States, which reads them from a host Kestrel may not fetch
# (`status.rilegislature.gov`, disallowed). The legislature's text index on an allowed host lists
# each new document within minutes, so `pipeline.precedence.VERSION_SOURCE` names it the
# jurisdiction's version feed. The feed adds versions only: it never touches the bill row, its
# content hash, its actions, or a version another source wrote.
#
# * A document the bill already has under any source (the same file name, any host or scheme,
#   `precedence.doc_name`, so a moved host too, decision 0460) is not added again, and the bill
#   source skips a document the feed holds (`commit._write`), so one document is announced once.
# * The bill row is locked for update first, as a bill source's commit locks it, so the two never
#   both add one document.
# * A new version records `version.added` (rule 26) and queues its `fetch_text` job (rule 24), as
#   a bill source's new version does. A backfill run does neither (rule 5): its versions are
#   history, and the text backfill reads them.


@dataclass(frozen=True)
class FeedBill:
    """A bill as a feed names it: the session, the chamber letter every bill type of that chamber
    starts with ('H' for HB, HR, HCR), and the number. Rhode Island numbers bills and resolutions
    in one series per chamber, so the letter and the number name one bill."""

    session_identifier: str
    chamber_letter: str
    number: int
    # The exact bill type, for a legislature that numbers each type apart (Arizona's HB 2001,
    # HCR 2001 and HR 2001 are three bills, decision 0549). None: the chamber letter alone.
    bill_type: str | None = None


@dataclass(frozen=True)
class FeedResult:
    added: int  # versions inserted
    known: int  # documents the bill already had
    events: int  # events recorded
    missing: tuple[FeedBill, ...]  # bills core does not hold (or holds twice): retry later


def find_bill(
    cur: Any, jurisdiction_id: str, bill: FeedBill, *, lock: bool
) -> tuple[Any, str] | None:
    """The one stored bill, or None when core holds none (or, wrongly, two)."""
    if bill.bill_type is not None:
        kind, value = "b.bill_type = %s", bill.bill_type
    else:
        kind, value = "left(b.bill_type, 1) = %s", bill.chamber_letter
    cur.execute(
        "select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.base_number = %s"
        f" and {kind}" + (" for update of b" if lock else ""),
        (jurisdiction_id, bill.session_identifier, bill.number, value),
    )
    rows = cur.fetchall()
    return (rows[0][0], str(rows[0][1])) if len(rows) == 1 else None


def commit_feed_versions(
    conn: Any,
    docs: Iterable[tuple[FeedBill, VersionSnap]],
    *,
    source: str,
    jurisdiction_id: str,
    run_id: int,
    run_kind: RunKind,
    raw_object_id: int | None,
) -> FeedResult:
    """Add each document a bill lacks, in one transaction."""
    by_bill: dict[FeedBill, list[VersionSnap]] = {}
    for bill, version in docs:
        by_bill.setdefault(bill, []).append(version)
    added = known = events = 0
    missing: list[FeedBill] = []
    cur = conn.cursor()
    try:
        for bill, versions in by_bill.items():
            found = find_bill(cur, jurisdiction_id, bill, lock=True)
            if found is None:
                missing.append(bill)
                continue
            bill_id, identifier = found
            cur.execute(
                "select url, source_version_key, ordinal from core.bill_versions"
                " where bill_id = %s and removed_at is null",
                (bill_id,),
            )
            rows = cur.fetchall()
            have = {doc_name(r[0]) for r in rows}
            keys = {str(r[1]) for r in rows}
            ordinal = max((int(r[2]) for r in rows), default=0)
            new: list[Event] = []
            for v in versions:
                if doc_name(v.url) in have or v.source_version_key in keys:
                    known += 1
                    continue
                ordinal += 1
                cur.execute(
                    "insert into core.bill_versions (bill_id, source_version_key, version_label,"
                    " note, version_date, ordinal, url, media_type, raw_object_id, last_run_id)"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    " on conflict (bill_id, source_version_key) do nothing returning id",
                    (
                        bill_id,
                        v.source_version_key,
                        v.version_label,
                        v.note,
                        v.version_date,
                        ordinal,
                        v.url,
                        v.media_type,
                        raw_object_id,
                        run_id,
                    ),
                )
                row = cur.fetchone()
                if row is None:
                    known += 1
                    continue
                have.add(doc_name(v.url))
                added += 1
                # Text in any run, behind live work in a backfill (decision 0312); events only
                # in a live run (rule 5).
                if not no_text_job(v.url):
                    queue_fetches(cur, bill_id, [row[0]], live=run_kind != "backfill")
                if run_kind == "backfill":
                    continue
                payload = {
                    "identifier": identifier,
                    "source": source,
                    "version_label": v.version_label,
                    "url": v.url,
                }
                new.append(Event("version.added", v.url, v.version_date, payload))
            if new:
                events += record_events(cur, bill_id, new, run_id)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return FeedResult(added, known, events, tuple(missing))


def _commit_hearing(
    cur: Any,
    snap: BillSnapshot,
    hearing: HearingSnap,
    bill_id: Any,
    session_id: Any,
    raw_object_id: int | None,
    run_id: int,
    run_kind: RunKind,
    timezone: str,
    base_payload: dict[str, Any],
) -> list[Event]:
    held_on = legislative_date(hearing.starts_at, timezone)
    events: list[Event] = []
    committee_id = None
    stored = (
        resolve_keys(
            cur,
            snap.jurisdiction_id,
            [
                CommitteeSnap(
                    source_key=hearing.committee_source_key,
                    name=hearing.committee_name,
                    chamber_id=hearing.chamber_id,
                )
            ],
        )
        if hearing.committee_source_key and hearing.committee_name
        else {}
    )
    if stored:
        # A key with no active row of its own, naming a stored committee (decision 0480).
        committee_id = next(iter(stored.values())).committee_id
    elif hearing.committee_source_key:
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key,"
            " raw_object_id, last_run_id) values (%s, %s, %s, %s, %s, %s)"
            " on conflict (source_key) do update set name = excluded.name returning id",
            (
                snap.jurisdiction_id,
                hearing.chamber_id,
                hearing.committee_name or hearing.committee_source_key,
                hearing.committee_source_key,
                raw_object_id,
                run_id,
            ),
        )
        committee_id = _one(cur)[0]
        committees_changed(snap.jurisdiction_id)
    elif hearing.committee_name:
        # A source that names the committee but keys none: the one stored committee the name
        # fits (K-227, decision 0308).
        committee_id = resolve(
            hearing.committee_name,
            committees(cur, snap.jurisdiction_id, session_id),
            hearing.chamber_id,
        )
    h = _hearing_hash(hearing)
    cur.execute(
        "select id, content_hash from core.hearings where source_key = %s for update",
        (hearing.source_key,),
    )
    row = _one(cur)
    values = (
        snap.jurisdiction_id,
        session_id,
        hearing.chamber_id,
        committee_id,
        hearing.kind,
        hearing.starts_at,
        hearing.location,
        hearing.status,
        hearing.agenda_url,
        h,
        raw_object_id,
        run_id,
    )
    payload = {
        **base_payload,
        "hearing": hearing.source_key,
        "starts_at": hearing.starts_at.isoformat(),
        "location": hearing.location,
        "status": hearing.status,
        "committee": hearing.committee_name,
    }
    if row is None:
        cur.execute(
            "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id,"
            " kind, starts_at, location, status, agenda_url, content_hash, raw_object_id,"
            " last_run_id, source_key) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " returning id",
            (*values, hearing.source_key),
        )
        hearing_id = _one(cur)[0]
        if committee_id is not None:
            committees_changed(snap.jurisdiction_id)  # its committee sat in the session
    else:
        hearing_id = row[0]
        if bytes(row[1]) == h and committee_id is not None:
            # Unchanged, but its committee is now on file: set it quietly (decision 0308).
            cur.execute(
                "update core.hearings set committee_id = %s where id = %s and committee_id is null",
                (committee_id, hearing_id),
            )
            if int(cur.rowcount or 0) > 0:
                committees_changed(snap.jurisdiction_id)
        if bytes(row[1]) != h:
            committees_changed(snap.jurisdiction_id)
            cur.execute(
                "update core.hearings set jurisdiction_id = %s, session_id = %s, chamber_id = %s,"
                " committee_id = %s, kind = %s, starts_at = %s, location = %s, status = %s,"
                " agenda_url = %s, content_hash = %s, raw_object_id = %s, last_run_id = %s,"
                " removed_at = null where id = %s",
                (*values, hearing_id),
            )
            # Tell every other bill already on the agenda, in this same transaction: their own
            # commits will find the hearing unchanged.
            cur.execute(
                "select distinct b.id, b.identifier from core.hearing_items i"
                " join core.bills b on b.id = i.bill_id where i.hearing_id = %s and b.id <> %s",
                (hearing_id, bill_id),
            )
            others = cur.fetchall()
            for other_bill, other_identifier in others if run_kind != "backfill" else []:
                _record_event(
                    cur,
                    other_bill,
                    Event(
                        "hearing.changed",
                        f"{hearing.source_key}:{h.hex()}",
                        held_on,
                        {**payload, "identifier": other_identifier},
                    ),
                    run_id,
                )
            events.append(
                Event("hearing.changed", f"{hearing.source_key}:{h.hex()}", held_on, payload)
            )
    cur.execute(
        "select 1 from core.hearing_items where hearing_id = %s and bill_id = %s",
        (hearing_id, bill_id),
    )
    if _one(cur) is None:
        cur.execute(
            "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind, description)"
            " select %s, coalesce(max(ordinal), 0) + 1, %s, %s, %s from core.hearing_items"
            " where hearing_id = %s",
            (
                hearing_id,
                bill_id,
                hearing.items[0].item_kind if hearing.items else "other",
                hearing.items[0].description if hearing.items else None,
                hearing_id,
            ),
        )
        events.append(Event("hearing.scheduled", hearing.source_key, held_on, payload))
    return events


_DELETE_MINHASH = (
    "delete from core.bill_minhash"
    " where bill_id = (select v.bill_id from core.bill_versions v where v.id = %s)"
    " and version_id = %s"
)


def clear_version_text(cur: Any, version_id: Any) -> None:
    """Forget a version's text and what was made from it: a new document under the version (a
    PDF that replaces an HTML page, a corrected print, a new California XML) makes the stored
    text, its diffs, its summary, and its summary lengths (K-61, decision 0072) describe the old
    one, and so do its detailed summary and its related-bills signature, which their jobs reuse
    while the version id is the same. Line maps and sections stay until the new text replaces
    them, because amendment drafts point at sections."""
    defer(
        cur,
        "update core.bill_versions set text_sha256 = null, text_object_key = null,"
        " html_object_key = null, pdf_object_key = null, page_count = null,"
        " text_from_ocr = false"
        " where id = %s",
        (version_id,),
    )
    defer(
        cur,
        "delete from core.bill_version_diffs where from_version_id = %s or to_version_id = %s",
        (version_id, version_id),
    )
    defer(
        cur,
        "delete from core.summaries where version_id = %s or compare_to_version_id = %s",
        (version_id, version_id),
    )
    defer(cur, "delete from core.summary_lengths where version_id = %s", (version_id,))
    defer(cur, "delete from core.detailed_summaries where version_id = %s", (version_id,))
    # By the primary key (bill_id): bill_minhash has no index on version_id, so the delete by
    # version alone read the whole 973 MB table on every call (K-707, decision 0688). A
    # signature's version is always one of its own bill's versions (text.related writes them
    # together, and merge_carryover moves both), so this deletes the same rows.
    defer(cur, _DELETE_MINHASH, (version_id, version_id))


def set_version_text(
    cur: Any,
    version_id: str,
    text_sha256: bytes,
    text_object_key: str,
    pdf_object_key: str | None,
    page_count: int | None,
    *,
    ocr: bool = False,
) -> None:
    """Record a version's extracted text (K-12 text job), and whether it was read by OCR
    (decision 0103). Lives here because this module is the only writer of core bill tables
    (decision 0008). The text is not part of a bill snapshot, so this never changes
    `content_hash` or `changed_at` and records no event."""
    set_version_texts(
        cur, [(version_id, text_sha256, text_object_key, pdf_object_key, page_count, ocr)]
    )


VersionText = tuple[str, bytes, str, str | None, int | None, bool]


def set_version_texts(cur: Any, rows: Sequence[VersionText]) -> None:
    """`set_version_text` for many versions in one statement: each row is (version id, text
    hash, text key, payload key, page count, read by OCR). The text publisher of the fleet's
    writers sends a batch at a time (decision 0313)."""
    if not rows:
        return
    cur.execute(
        "update core.bill_versions v set text_sha256 = x.sha, text_object_key = x.text_key,"
        " pdf_object_key = x.pdf_key, page_count = x.pages, text_from_ocr = x.ocr"
        " from unnest(%s::uuid[], %s::bytea[], %s::text[], %s::text[], %s::smallint[],"
        " %s::bool[]) x(id, sha, text_key, pdf_key, pages, ocr) where v.id = x.id",
        tuple([r[k] for r in rows] for k in range(6)),
    )


def version_has_drafts(cur: Any, version_id: Any) -> bool:
    """Whether an amendment draft uses this version as its base: a draft based on it, or a saved
    draft revision of one of its sections (decision 0280). Delegates through `kestrel_ingest.hooks`
    so open-core runs without the workspace `app` schema (decision 1007)."""
    from kestrel_ingest import hooks

    return hooks.version_has_drafts(cur, version_id)


def set_version_sections(
    cur: Any, version_id: str, sections: Iterable[Any], drafted: bool | None = None
) -> int:
    """Replace a version's section rows, the base text of amendment drafts (K-17, spec section
    16). Each item has the fields of `kestrel_ingest.text.sections.Section`. Lives here because
    this module is the only writer of core bill tables (decision 0008); like the text itself,
    sections never change `content_hash` and record no event. Section ids stay stable when the
    split is unchanged, because app.amendment_drafts keys edited text by section id.

    A version an amendment draft uses (`version_has_drafts`, or `drafted` when the caller has
    asked already) keeps its sections when its text is corrected, so a saved edit stays on the
    provision it was written against and is never matched to another one by position (decision
    0280). Returns the sections written, 0 when none changed or the version keeps them."""
    return set_versions_sections(cur, [(version_id, sections, drafted)])[0]


def set_versions_sections(
    cur: Any, versions: Sequence[tuple[Any, Iterable[Any], bool | None]]
) -> list[int]:
    """`set_version_sections` for many versions, each (version id, sections, drafted), in three
    statements however many there are: one read of the stored sections, one delete and one
    insert for the versions whose split changed (decision 0313). Returns the sections written
    for each version, in order."""
    if not versions:
        return []
    ids = [str(v) for v, _, _ in versions]
    cur.execute(
        "select version_id, ordinal, heading, body, char_start, char_end"
        " from core.bill_version_sections where version_id = any(%s::uuid[])"
        " order by version_id, ordinal",
        (ids,),
    )
    stored: dict[str, list[tuple[Any, ...]]] = {}
    for r in cur.fetchall():
        stored.setdefault(str(r[0]), []).append(tuple(r[1:]))
    out: list[int] = []
    changed: list[tuple[str, list[Any]]] = []
    for vid, (_, sections, drafted) in zip(ids, versions, strict=True):
        rows = list(sections)
        have = stored.get(vid, [])
        wanted = [(s.ordinal, s.heading, s.body, s.char_start, s.char_end) for s in rows]
        if have == wanted or (
            have and (version_has_drafts(cur, vid) if drafted is None else drafted)
        ):
            out.append(0)
            continue
        changed.append((vid, rows))
        out.append(len(rows))
    if not changed:
        return out
    cur.execute(
        "delete from core.bill_version_sections where version_id = any(%s::uuid[])",
        ([vid for vid, _ in changed],),
    )
    # One statement for every split: from the worker server a round trip is about 56 ms.
    flat = [(vid, x) for vid, rows in changed for x in rows]
    if flat:
        cur.execute(
            "insert into core.bill_version_sections (version_id, ordinal, heading, amends_cite,"
            " change_kind, body, char_start, char_end)"
            " select v, o, h, a, k, b, cs, ce from unnest(%s::uuid[], %s::smallint[], %s::text[],"
            " %s::text[], %s::text[], %s::text[], %s::int[], %s::int[])"
            " with ordinality as s(v, o, h, a, k, b, cs, ce, i) order by s.i",
            (
                [vid for vid, _ in flat],
                [x.ordinal for _, x in flat],
                [x.heading for _, x in flat],
                [x.amends_cite for _, x in flat],
                [x.change_kind for _, x in flat],
                [x.body for _, x in flat],
                [x.char_start for _, x in flat],
                [x.char_end for _, x in flat],
            ),
        )
    return out


# --- cast linking (K-15, spec section 15) ----------------------------------------------------
# A cast carries the source's own member id (core.vote_casts.source_member_id). The person comes
# from core.person_source_ids; the party and district come from the person's role in the vote's
# chamber on the vote date, or the nearest role in that chamber when none covers the date.

_LINK = (
    "update core.vote_casts c set person_id = s.person_id"
    " from core.person_source_ids s"
    " where s.source = %s and s.source_id = c.source_member_id and c.person_id is null"
)

_PARTY_ROLE = (
    "with r as ("
    " select c.id, x.party, x.code from core.vote_casts c"
    " join core.votes v on v.id = c.vote_id"
    " cross join lateral ("
    "   select pr.party, d.code from core.person_roles pr"
    "     left join core.districts d on d.id = pr.district_id"
    "    where pr.person_id = c.person_id and pr.chamber_id = v.chamber_id"
    "    order by (v.voted_on >= pr.start_date"
    "              and (pr.end_date is null or v.voted_on < pr.end_date)) desc,"
    "             abs(v.voted_on - pr.start_date)"
    "    limit 1) x"
    " where c.person_id is not null and v.source_key like %s{scope})"
    " update core.vote_casts c set party_at_vote = r.party, district_at_vote = r.code"
    " from r where c.id = r.id"
    " and (c.party_at_vote, c.district_at_vote) is distinct from (r.party, r.code)"
)


def set_cast_people(cur: Any, links: list[tuple[str, str]]) -> int:
    """Set these (cast id, person id) links on casts that have no person, skipping a person
    already on the vote, and fill party and district (K-172, decision 0267: the name matcher in
    `cast_names` finds them; this module stays the one writer of bill tables). Returns the casts
    linked."""
    if not links:
        return 0
    cur.execute(
        "update core.vote_casts c set person_id = x.p::uuid"
        " from unnest(%s::text[], %s::text[]) as x(id, p)"
        " where c.id = x.id::uuid and c.person_id is null and not exists (select 1"
        " from core.vote_casts o where o.vote_id = c.vote_id and o.person_id = x.p::uuid)"
        " returning c.vote_id",
        ([c for c, _ in links], [p for _, p in links]),
    )
    linked = cur.fetchall()
    fill_cast_roles(cur, sorted({r[0] for r in linked}, key=str))
    return len(linked)


def split_cast_rows(cur: Any, splits: Sequence[tuple[str, Sequence[tuple[str, str]]]]) -> int:
    """Store each cast a source printed for several members as one cast per member (K-338,
    decision 0410). `splits` is (cast id, [(printed family name, person id), ...]): the cast
    row takes the first member and that family name as its printed name, and a row with the
    same position is added for each other member. The trigger fills party and district. A
    member already on the vote is skipped. Returns the casts added."""
    if not splits:
        return 0
    cur.execute(
        "update core.vote_casts c set person_id = x.p::uuid, name_raw = x.n"
        " from unnest(%s::text[], %s::text[], %s::text[]) as x(id, p, n)"
        " where c.id = x.id::uuid and (c.person_id is null or c.person_id = x.p::uuid)"
        " and not exists (select 1 from core.vote_casts o where o.vote_id = c.vote_id"
        " and o.person_id = x.p::uuid and o.id <> c.id)",
        (
            [cast_id for cast_id, _ in splits],
            [parts[0][1] for _, parts in splits],
            [parts[0][0] for _, parts in splits],
        ),
    )
    rest = [(cast_id, name, pid) for cast_id, parts in splits for name, pid in parts[1:]]
    if not rest:
        return 0
    cur.execute(
        "insert into core.vote_casts (vote_id, person_id, name_raw, position)"
        " select c.vote_id, x.p::uuid, x.n, c.position"
        " from unnest(%s::text[], %s::text[], %s::text[]) with ordinality as x(id, n, p, i)"
        " join core.vote_casts c on c.id = x.id::uuid order by x.i"
        " on conflict (vote_id, person_id) where person_id is not null do nothing"
        " returning id",
        ([r[0] for r in rest], [r[1] for r in rest], [r[2] for r in rest]),
    )
    return len(cur.fetchall())


def add_cast_rows(cur: Any, casts: Sequence[tuple[str, str, str]]) -> int:
    """Add (vote id, printed name, position) casts a source counted and did not list, as a
    reparse of the stored payload proves them (Alabama, K-361, decision 0432). A vote that
    already has a cast of that printed name is skipped. The caller links and counts the votes
    again (`cast_names.link_cast_names`, `recount_votes`). Returns the casts added."""
    if not casts:
        return 0
    cur.execute(
        "insert into core.vote_casts (vote_id, name_raw, position)"
        " select x.v::uuid, x.n, x.p"
        " from unnest(%s::text[], %s::text[], %s::text[]) with ordinality as x(v, n, p, i)"
        " where not exists (select 1 from core.vote_casts o"
        " where o.vote_id = x.v::uuid and o.name_raw = x.n) order by x.i returning id",
        ([c[0] for c in casts], [c[1] for c in casts], [c[2] for c in casts]),
    )
    return len(cur.fetchall())


def drop_cast_rows(cur: Any, cast_ids: Sequence[str]) -> int:
    """Delete stored casts that name no one (a clock time, no letter: K-338, decision 0410).
    Only casts with no person. Returns the casts deleted."""
    if not cast_ids:
        return 0
    cur.execute(
        "delete from core.vote_casts where id = any(%s::uuid[]) and person_id is null returning id",
        (list(cast_ids),),
    )
    return len(cur.fetchall())


# A vote with no reported counts ('{}', the column's default) has nothing to recount
# (`counts_match` is None for it), so neither it nor its casts are read (K-707, decision 0688).
_RECOUNT_VOTES = """
select v.id::text, v.reported_counts, v.counts_match,
       exists (select 1 from core.event_keys k
                where k.type = 'vote.recorded' and k.dedupe_key = v.source_key)
  from core.votes v where v.id = any(%s::uuid[]) and v.reported_counts <> '{}'::jsonb
"""


def recount_votes(
    cur: Any, vote_ids: Sequence[Any], *, fresh: AbstractSet[str] = frozenset()
) -> int:
    """Set `counts_match` again on votes whose stored casts a split or a drop changed (K-338,
    decision 0410), by `counts_match` over the stored casts. A vote in `fresh` was written in
    this transaction from the source's current copy, so the recount is that copy's check, as
    the vote writer's own would be. Any other vote (a relink of stored votes) that now adds up
    is released only when it announced no vote.recorded event: that vote's held alert is left
    for a person, so a catch-up never sends an old alert (rule 5, as `drop_stored_repeats`). A
    vote that no longer adds up is always set false. Returns the votes changed."""
    ids = sorted({str(v) for v in vote_ids})
    if not ids:
        return 0
    cur.execute(_RECOUNT_VOTES, (ids,))
    votes = {r[0]: (r[1], r[2], bool(r[3])) for r in cur.fetchall()}
    ids = sorted(votes)
    if not ids:
        return 0
    cur.execute(
        "select c.vote_id::text, c.name_raw, c.position, c.source_member_id, c.person_id::text"
        " from core.vote_casts c where c.vote_id = any(%s::uuid[]) order by c.vote_id, c.id",
        (ids,),
    )
    casts: dict[str, list[CastSnap]] = defaultdict(list)
    for vote_id, name, position, mid, pid in cur.fetchall():
        casts[vote_id].append(
            CastSnap.model_construct(
                name_raw=name, position=position, source_member_id=mid, person_id=pid
            )
        )
    to_true: list[str] = []
    to_false: list[str] = []
    for vote_id, (counts, matched, announced) in votes.items():
        counts = json.loads(counts) if isinstance(counts, str) else counts
        snap = VoteSnap.model_construct(
            reported_counts=counts, casts=tuple(casts.get(vote_id, ())), count_failed=False
        )
        now = counts_match(snap)
        if now is None or now == matched:
            continue
        if now is False:
            to_false.append(vote_id)
        elif vote_id in fresh or not announced:
            to_true.append(vote_id)
    for value, which in ((True, to_true), (False, to_false)):
        if which:
            cur.execute(
                "update core.votes set counts_match = %s where id = any(%s::uuid[])",
                (value, which),
            )
    return len(to_true) + len(to_false)


def fill_cast_roles(cur: Any, vote_ids: list[Any]) -> int:
    """Fill party_at_vote and district_at_vote on these votes' linked casts from each person's
    role, whatever the source (decision 0053). Returns the casts changed."""
    if not vote_ids:
        return 0
    cur.execute(
        _PARTY_ROLE.replace("v.source_key like %s{scope}", "c.vote_id = any(%s::uuid[])"),
        ([str(v) for v in vote_ids],),
    )
    return max(int(cur.rowcount or 0), 0)


_MISSING_ROLE = (
    "with r as ("
    " select c.id, coalesce(x.party, c.party_at_vote) as party,"
    "  coalesce(x.code, c.district_at_vote) as code from core.vote_casts c"
    " join core.votes v on v.id = c.vote_id"
    " cross join lateral ("
    "   select pr.party, d.code from core.person_roles pr"
    "     left join core.districts d on d.id = pr.district_id"
    "    where pr.person_id = c.person_id and pr.chamber_id = v.chamber_id"
    "    order by (v.voted_on >= pr.start_date"
    "              and (pr.end_date is null or v.voted_on < pr.end_date)) desc,"
    "             abs(v.voted_on - pr.start_date)"
    "    limit 1) x"
    " where c.vote_id = any(%s::uuid[]) and c.person_id is not null"
    " and (c.party_at_vote is null or c.person_id = any(%s::uuid[])))"
    " update core.vote_casts c set party_at_vote = r.party, district_at_vote = r.code"
    " from r where c.id = r.id"
    " and (c.party_at_vote, c.district_at_vote) is distinct from (r.party, r.code)"
)


def fill_missing_cast_roles(cur: Any, vote_ids: list[Any], changed: Sequence[str] = ()) -> int:
    """On these votes, fill party and district on linked casts with no party, and refresh the
    casts of the `changed` people (whose roles were rewritten), from each person's role as
    `fill_cast_roles` picks it. Unlike that one it leaves every other cast alone, and never
    writes a null over a stored party or district: an ended role often has no district, and the
    district a vote recorded stays (decision 0110). Returns the casts changed."""
    if not vote_ids:
        return 0
    cur.execute(_MISSING_ROLE, ([str(v) for v in vote_ids], [str(p) for p in changed]))
    return max(int(cur.rowcount or 0), 0)


def link_casts_to(cur: Any, links: list[tuple[str, str]]) -> int:
    """Set person_id on stored casts that have none, from (cast id, core.people id) pairs a
    source's own member ids matched, skipping a person already on that vote. Then fill party
    and district from the role (decision 0053). Returns the casts changed."""
    if not links:
        return 0
    cur.execute(
        "update core.vote_casts c set person_id = x.p::uuid"
        " from unnest(%s::text[], %s::text[]) as x(id, p)"
        " where c.id = x.id::uuid and c.person_id is null and not exists (select 1"
        " from core.vote_casts o where o.vote_id = c.vote_id and o.person_id = x.p::uuid)"
        " returning c.vote_id",
        ([cast for cast, _ in links], [person for _, person in links]),
    )
    linked = cur.fetchall()
    return len(linked) + fill_cast_roles(cur, sorted({r[0] for r in linked}, key=str))


def link_casts(cur: Any, source: str, vote_ids: list[Any] | None = None) -> int:
    """Fill person_id, party_at_vote, and district_at_vote on casts. With vote_ids, only those
    votes' casts; otherwise every cast from the source. Returns the casts changed."""
    scope = " and c.vote_id = any(%s)" if vote_ids is not None else ""
    linked_args: tuple[Any, ...] = (source, vote_ids) if vote_ids is not None else (source,)
    cur.execute(_LINK + scope, linked_args)
    changed = int(cur.rowcount or 0)
    if vote_ids is not None:
        # By vote id, not by key prefix: Open States vote keys are 'ocd-vote/...', not
        # 'openstates:...', so the prefix missed every cast the backfill wrote (decision 0136).
        return changed + fill_cast_roles(cur, vote_ids)
    # Vote source keys start with the source name ('wa-wslws:2025-26:House:31:2026-02-12').
    cur.execute(_PARTY_ROLE.format(scope=""), (f"{source}:%",))
    return changed + int(cur.rowcount or 0)


def relink_bill_sponsors(
    cur: Any,
    snap: BillSnapshot,
    bill_id: Any,
    session_id: Any,
    *,
    unlinked: set[tuple[str, str]] | None = None,
) -> int:
    """Link one bill's stored sponsors that have no person, when the snapshot (unchanged, so
    not rewritten) now matches one: a member the people import added later. Matched by name
    and kind, set in place, with no event and no change to `changed_at` (decision 0102).
    Returns the rows linked. `unlinked`: the (name, kind) of the bill's sponsors with no person,
    committee, or class, when the caller read them already (decision 0364)."""
    if not snap.sponsors:
        return 0
    if unlinked is None:
        cur.execute(
            "select name_raw, kind from core.bill_sponsors where bill_id = %s"
            " and person_id is null and committee_id is null and entity = 'person'",
            (bill_id,),
        )
        unlinked = {(r[0], r[1]) for r in cur.fetchall()}
    if not unlinked:
        return 0
    bodies = link_bill_sponsors(cur, [bill_id], people=False)
    pairs = [
        (s.name_raw, s.kind, p)
        for s, p in zip(snap.sponsors, sponsor_people(cur, snap, session_id), strict=True)
        if p is not None and (s.name_raw, s.kind) in unlinked
    ]
    if not pairs:
        return bodies["sponsors_to_committees"] + bodies["sponsors_classed"]
    cur.execute(
        "update core.bill_sponsors s set person_id = u.p::uuid"
        " from unnest(%s::text[], %s::text[], %s::text[]) as u(name, kind, p)"
        " where s.bill_id = %s and s.person_id is null and s.name_raw = u.name"
        " and s.kind = u.kind and not exists (select 1 from core.bill_sponsors o"
        " where o.bill_id = s.bill_id and o.kind = s.kind and o.person_id = u.p::uuid)",
        ([a for a, _, _ in pairs], [b for _, b, _ in pairs], [c for _, _, c in pairs], bill_id),
    )
    return (
        max(int(cur.rowcount or 0), 0)
        + bodies["sponsors_to_committees"]
        + bodies["sponsors_classed"]
    )


def link_sponsors(
    cur: Any, jurisdiction_id: str, by_ocd: Sequence[tuple[Any, str]] = ()
) -> dict[str, int]:
    """Clean up one jurisdiction's stored sponsors in place, with no events (decision 0102):
    delete the copies of a sponsor stored twice on one bill (the source listed it twice), link
    the rows `by_ocd` names, (sponsor row id, Open States person id), through
    core.people.ocd_person_id, then link the rest with no person by the legislator matcher
    (`legislators.link_bill_sponsors`). A person two rows of one bill would both take is left
    for the next fetch to settle."""
    cur.execute(
        "delete from core.bill_sponsors s using core.bill_sponsors o, core.bills b"
        " where b.id = s.bill_id and b.jurisdiction_id = %s and o.bill_id = s.bill_id"
        " and o.kind = s.kind and o.name_raw = s.name_raw"
        " and o.person_id is not distinct from s.person_id and o.id < s.id",
        (jurisdiction_id,),
    )
    copies = max(int(cur.rowcount or 0), 0)
    linked = 0
    for row_id, ocd_person_id in by_ocd:
        cur.execute(
            "update core.bill_sponsors s set person_id = p.id from core.people p"
            " where s.id = %s and s.person_id is null and p.ocd_person_id = %s"
            " and not exists (select 1 from core.bill_sponsors o where"
            " o.bill_id = s.bill_id and o.kind = s.kind and o.person_id = p.id)",
            (row_id, ocd_person_id),
        )
        linked += max(int(cur.rowcount or 0), 0)
    # The rest by name, with the one legislator matcher (K-225, decision 0306), 500 bills a
    # statement; committees and offices are linked or classed on the way.
    cur.execute(
        "select distinct s.bill_id::text from core.bill_sponsors s"
        " join core.bills b on b.id = s.bill_id where b.jurisdiction_id = %s"
        " and s.person_id is null and s.committee_id is null and s.entity = 'person'",
        (jurisdiction_id,),
    )
    bills = sorted(r[0] for r in cur.fetchall())
    for i in range(0, len(bills), 500):
        linked += link_bill_sponsors(cur, bills[i : i + 500])["sponsors_linked"]
    return {"copies_deleted": copies, "linked": linked}


# --- quiet recompute of stored bills (decision 0108) -----------------------------------------
_ACTION_CLASSES = frozenset(get_args(ActionClass))
# Bills per last-action update. California's 11,500 bills in one statement took 108 seconds of
# the 2-minute statement timeout on 2026-11-27, and Hawaii has 18,600 (decision 0273).
RESTAGE_CHUNK = 2000


def restage_bills(
    cur: Any,
    jurisdiction_id: str,
    today: date,
    *,
    unicameral: bool = False,
    examples: dict[str, list[str]] | None = None,
) -> dict[str, int]:
    """Bring one jurisdiction's stored bills up to date with no fetch, quietly (decisions 0108,
    0273, 0848).

    * `last_action_on` becomes the latest live action on or before `today`, the jurisdiction's
      own date, so a scheduled action becomes the last action once its day comes, and a stored
      future date is pulled back.
    * A bill short of a final stage whose stored actions now walk to dead (an action that says
      it died, `stage.died`) is set to dead.
    * A bill stored dead whose stored actions now walk elsewhere is set to the committer's
      stage, `enacted_on`, and `executive_action`, with the session-ended rule applied from the
      bill's stored session `end_date`.

    It records no event and writes no delivery (AGENTS.md rule 5): these are facts already
    stored, not news. It leaves `changed_at`, `content_hash`, and every other field alone.

    Each statement stays well under the statement timeout (K-185, decision 0273): the last
    action pass reads RESTAGE_CHUNK bills at a time, the died walk finds its bills through the
    partial index bill_actions_died, and the revival walk names at most RESTAGE_CHUNK dead
    bills per statement and loads full actions only for a dead bill with a reviving action
    after its last died action (`_DEAD_REVIVABLE`). A repeat pass with nothing to revive reads
    no action rows for a dead bill whose last action is its death."""
    cur.execute(
        "select id from core.bills where jurisdiction_id = %s and removed_at is null order by id",
        (jurisdiction_id,),
    )
    bill_ids = [str(r[0]) for r in cur.fetchall()]
    moved = 0
    for i in range(0, len(bill_ids), RESTAGE_CHUNK):
        # Materialized, so each bill's latest action is read once, not once per condition.
        cur.execute(
            """
            with x as materialized (
              select b.id, b.last_action_on as old,
                     (select max(a.acted_on) from core.bill_actions a
                       where a.bill_id = b.id and a.removed_at is null and a.acted_on <= %s)
                       as new
                from core.bills b
               where b.id = any(%s::uuid[]) and b.removed_at is null
            )
            update core.bills b set last_action_on = x.new from x
             where b.id = x.id and x.old is distinct from x.new
               and (x.new is not null or x.old > %s)
            """,
            (today, bill_ids[i : i + RESTAGE_CHUNK], today),
        )
        moved += max(int(cur.rowcount or 0), 0)
    # Only bills with an action that could say it died are walked again. The condition on `d`
    # is the predicate of bill_actions_died, word for word, so the planner can use the index.
    cur.execute(
        "select b.id, b.stage, b.origin_chamber_id, a.acted_on, a.chamber_id, a.actor,"
        " a.description, a.classification from core.bills b"
        " join core.bill_actions a on a.bill_id = b.id and a.removed_at is null"
        " where b.jurisdiction_id = %s and b.removed_at is null and not (b.stage = any(%s))"
        " and b.id in (select d.bill_id from core.bill_actions d"
        "   where d.removed_at is null"
        "   and (d.description ilike '%%died%%' or 'failure' = any(d.classification)))"
        " order by b.id, a.acted_on, a.ordinal",
        (jurisdiction_id, sorted(TERMINAL)),
    )
    bills: dict[Any, tuple[str, str | None, list[ActionSnap]]] = {}
    for bill_id, stage, origin, acted_on, chamber_id, actor, description, cls in cur.fetchall():
        entry = bills.setdefault(bill_id, (stage, origin, []))
        entry[2].append(
            ActionSnap(
                acted_on=acted_on,
                chamber_id=chamber_id,
                actor=actor,
                description=description,
                classification=tuple(c for c in cls or () if c in _ACTION_CLASSES),
            )
        )
    died: Counter[str] = Counter()
    for bill_id, (stage, origin, actions) in bills.items():
        if final_stage(origin, actions, unicameral=unicameral) != "dead":
            continue
        cur.execute(
            "update core.bills set stage = 'dead' where id = %s and stage = %s", (bill_id, stage)
        )
        if cur.rowcount:
            died[f"{stage}>dead"] += 1
    # Stored dead bills whose stored actions now walk to another stage (decision 0848). Find
    # only dead bills with a reviving action after their last died action, then walk those.
    cur.execute(
        "select id from core.bills where jurisdiction_id = %s and removed_at is null"
        " and stage = 'dead' order by id",
        (jurisdiction_id,),
    )
    dead_ids = [str(r[0]) for r in cur.fetchall()]
    candidates: list[Any] = []
    for i in range(0, len(dead_ids), RESTAGE_CHUNK):
        cur.execute(
            *_bind_named(
                _DEAD_REVIVABLE,
                {
                    **_DEAD_REVIVABLE_PARAMS,
                    "dead_ids": dead_ids[i : i + RESTAGE_CHUNK],
                },
            )
        )
        candidates.extend(r[0] for r in cur.fetchall())
    revived: Counter[str] = Counter()
    for i in range(0, len(candidates), RESTAGE_CHUNK):
        chunk = candidates[i : i + RESTAGE_CHUNK]
        cur.execute(
            "select b.id, b.stage, b.origin_chamber_id, b.identifier, s.end_date,"
            " a.acted_on, a.chamber_id, a.actor, a.description, a.classification"
            " from core.bills b join core.sessions s on s.id = b.session_id"
            " left join core.bill_actions a on a.bill_id = b.id and a.removed_at is null"
            " where b.id = any(%s::uuid[]) and b.removed_at is null and b.stage = 'dead'"
            " order by b.id, a.acted_on, a.ordinal",
            (chunk,),
        )
        dead_rows: dict[Any, tuple[str, str | None, str, date | None, list[ActionSnap]]] = {}
        for (
            bill_id,
            stage,
            origin,
            identifier,
            end_date,
            acted_on,
            chamber_id,
            actor,
            description,
            cls,
        ) in cur.fetchall():
            dead_entry = dead_rows.setdefault(
                bill_id, (stage, origin, str(identifier), end_date, [])
            )
            if acted_on is not None:
                dead_entry[4].append(
                    ActionSnap(
                        acted_on=acted_on,
                        chamber_id=chamber_id,
                        actor=actor,
                        description=description,
                        classification=tuple(c for c in cls or () if c in _ACTION_CLASSES),
                    )
                )
        for bill_id, (stage, origin, identifier, end_date, actions) in dead_rows.items():
            state = state_from_actions(
                origin,
                actions,
                unicameral=unicameral,
                session_ended=end_date is not None and today > end_date,
                today=today,
            )
            if state.stage == "dead":
                continue
            cur.execute(
                "update core.bills set stage = %s, enacted_on = %s, executive_action = %s"
                " where id = %s and stage = %s",
                (state.stage, state.enacted_on, state.executive_action, bill_id, stage),
            )
            if cur.rowcount:
                key = f"{stage}>{state.stage}"
                revived[key] += 1
                if examples is not None and len(examples.setdefault(key, [])) < 5:
                    examples[key].append(identifier)
    out = {
        "last_action_moved": moved,
        "died": sum(died.values()),
        **dict(sorted(died.items())),
    }
    if revived:
        out["revived"] = sum(revived.values())
        out.update(dict(sorted(revived.items())))
    return out


_REVIVE_NOW_CLASSES = (
    "passage",
    "executive-signature",
    "became-law",
    "executive-veto",
    "executive-receipt",
    "reconsideration",
)
_REVIVE_LATER_CLASSES = (
    "introduction",
    "referral-committee",
    "committee-passage",
    "committee-passage-favorable",
    "committee-passage-unfavorable",
)
# The stage machine's died action (stage.died), in SQL: failure, or a description that starts
# with "Died" on an action with only death-compatible classes (decision 0108). K-952 (decision
# 0852) excludes the recorded failed motions too: NH "Ought to Pass: MF", "Inexpedient to
# Legislate: MF" without MA, and a VA "VOTE: ... Passage ... (n-Y m-N)" with ayes <= nays.
_DIED_SQL = r"^\W*(?:\([HS]\)\s*)?died\M"
_NH_FAILED_OUGHT_SQL = r"^Ought to Pass\M.*\mMF\M"
_NH_INEXPEDIENT_MF_SQL = r"^Inexpedient to Legislate\M.*\mMF\M"
_NH_INEXPEDIENT_MA_SQL = r"^Inexpedient to Legislate\M.*\mMA\M"
_VA_PASSAGE_VOTE_SQL = (
    r"^VOTE:[[:space:]]+(?:[A-Za-z]+[[:space:]]+)*Passage(?:[[:space:]]+#[0-9]+)?[[:space:]]*"
    r"\(([0-9]+)-Y[[:space:]]+([0-9]+)-N\M"
)
_DEATH_CLASSES = ("failure", "committee-failure", "withdrawal", "deferral")
_NAMED_PARAM = re.compile(r"%\((\w+)\)s")


def _bind_named(sql: str, params: Mapping[str, Any]) -> tuple[str, tuple[Any, ...]]:
    """Turn `%(name)s` placeholders into pg8000's `%s` placeholders, in order."""
    names = _NAMED_PARAM.findall(sql)
    return _NAMED_PARAM.sub("%s", sql), tuple(params[name] for name in names)


def _failed_motion_sql(alias: str) -> str:
    """The failed-passage and failed-kill predicate (decision 0852) for one table alias."""
    return (
        f"(({alias}.description ~ %(ought_failed)s)"
        f" or (({alias}.description ~ %(inexpedient_mf)s)"
        f" and not ({alias}.description ~ %(inexpedient_ma)s))"
        f" or coalesce((regexp_match({alias}.description, %(passage_vote)s))[1]::int"
        f" <= (regexp_match({alias}.description, %(passage_vote)s))[2]::int, false))"
    )


# A dead bill with an action after its last death that can revive it (decisions 0848, 0852), or
# whose only "death" was one of the failed motions the walk no longer reads as a death. The
# broad predicate on d is bill_actions_died, word for word, so the lookup uses the partial
# index; the exact predicate keeps an "Amendment No. 1 died" from hiding the real death.
_DEAD_REVIVABLE = f"""
select b.id from core.bills b
left join lateral (
  select d.acted_on, d.ordinal from core.bill_actions d
   where d.bill_id = b.id and d.removed_at is null
     and (d.description ilike '%%died%%' or 'failure' = any(d.classification))
     and (
       ('failure' = any(d.classification) and not {_failed_motion_sql("d")})
       or (d.description ~* %(died)s and d.classification <@ %(death_classes)s::text[])
     )
   order by d.acted_on desc, d.ordinal desc limit 1
) d on true
where b.id = any(%(dead_ids)s::uuid[]) and b.removed_at is null and b.stage = 'dead'
  and (
    (d.acted_on is not null and exists (
      select 1 from core.bill_actions a
       where a.bill_id = b.id and a.removed_at is null
         and (a.acted_on, a.ordinal) > (d.acted_on, d.ordinal)
         and (
           (a.classification && %(revive_now)s::text[]
            and not {_failed_motion_sql("a")})
           or (a.acted_on > d.acted_on and a.classification && %(revive_later)s::text[]
               and not {_failed_motion_sql("a")})
         )
    ))
    or exists (
      select 1 from core.bill_actions p
       where p.bill_id = b.id and p.removed_at is null
         and 'failure' = any(p.classification)
         and {_failed_motion_sql("p")}
    )
  )
order by b.id
"""
_DEAD_REVIVABLE_PARAMS = {
    "ought_failed": _NH_FAILED_OUGHT_SQL,
    "inexpedient_mf": _NH_INEXPEDIENT_MF_SQL,
    "inexpedient_ma": _NH_INEXPEDIENT_MA_SQL,
    "passage_vote": _VA_PASSAGE_VOTE_SQL,
    "died": _DIED_SQL,
    "death_classes": list(_DEATH_CLASSES),
    "revive_now": list(_REVIVE_NOW_CLASSES),
    "revive_later": list(_REVIVE_LATER_CLASSES),
}


def add_stored_passage(
    cur: Any, jurisdiction_id: str, pattern: str, *, unicameral: bool = False
) -> dict[str, int]:
    """Count one jurisdiction's stored actions and votes whose text matches `pattern` (a
    case-insensitive Postgres regex) as passage, in place, quietly (K-346, decision 0417).

    * A matching action gets `passage` added to its classifications.
    * A matching vote of kind `other` becomes `passage` (a committee, amendment, or override
      vote keeps its kind, as the reader's motion kind gives it).
    * Each bill with a touched action gets the stage its stored live actions walk to
      (`stage.final_stage`), as the committer computes it from a snapshot.

    It records no event and writes no delivery (AGENTS.md rule 5), leaves `action_hash` (rule
    8), `content_hash`, and `changed_at` (rule 4) alone. A second call changes nothing."""
    cur.execute(
        "update core.bill_actions a set classification = a.classification || '{passage}'"
        " from core.bills b where b.id = a.bill_id and b.jurisdiction_id = %s"
        " and a.description ~* %s and not ('passage' = any(a.classification))"
        " returning a.bill_id",
        (jurisdiction_id, pattern),
    )
    action_rows = cur.fetchall()
    touched = sorted({str(r[0]) for r in action_rows})
    cur.execute(
        "update core.votes v set motion_kind = 'passage' from core.sessions s"
        " where s.id = v.session_id and s.jurisdiction_id = %s"
        " and v.motion ~* %s and v.motion_kind = 'other'",
        (jurisdiction_id, pattern),
    )
    counts = {
        "actions": len(action_rows),
        "bills": len(touched),
        "votes": max(int(cur.rowcount or 0), 0),
    }
    moved: Counter[str] = Counter()
    if touched:
        cur.execute(
            "select b.id, b.stage, b.origin_chamber_id, a.acted_on, a.chamber_id, a.actor,"
            " a.description, a.classification from core.bills b"
            " join core.bill_actions a on a.bill_id = b.id and a.removed_at is null"
            " where b.id = any(%s::uuid[]) and b.removed_at is null"
            " order by b.id, a.acted_on, a.ordinal",
            (touched,),
        )
        bills: dict[Any, tuple[str, str | None, list[ActionSnap]]] = {}
        for bill_id, stage, origin, acted_on, chamber_id, actor, desc, cls in cur.fetchall():
            entry = bills.setdefault(bill_id, (stage, origin, []))
            entry[2].append(
                ActionSnap(
                    acted_on=acted_on,
                    chamber_id=chamber_id,
                    actor=actor,
                    description=desc,
                    classification=tuple(c for c in cls or () if c in _ACTION_CLASSES),
                )
            )
        for bill_id, (stage, origin, actions) in bills.items():
            new = final_stage(origin, actions, unicameral=unicameral)
            if new == stage:
                continue
            cur.execute(
                "update core.bills set stage = %s where id = %s and stage = %s",
                (new, bill_id, stage),
            )
            if cur.rowcount:
                moved[f"{stage}>{new}"] += 1
    return {**counts, "stage_moved": sum(moved.values()), **dict(sorted(moved.items()))}


# --- committee reports and rosters (K-15) ----------------------------------------------------
def write_report_vote(
    cur: Any,
    vote: VoteSnap,
    session_id: Any,
    bill_id: Any,
    committee_id: Any,
    counts_match: bool | None,
    raw_object_id: int | None,
    run_id: int,
) -> Any:
    """Upsert one committee report (record_kind 'committee_report') and replace its
    signatures. Writes no events. Returns the vote id."""
    cur.execute(
        "insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on,"
        " motion, motion_kind, direction, threshold, record_kind, result, reported_counts,"
        " counts_match, source_key, raw_object_id, last_run_id) values"
        " (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)"
        " on conflict (source_key) do update set committee_id = excluded.committee_id,"
        " voted_on = excluded.voted_on, motion = excluded.motion,"
        " reported_counts = excluded.reported_counts, counts_match = excluded.counts_match,"
        " raw_object_id = excluded.raw_object_id, last_run_id = excluded.last_run_id,"
        " removed_at = null returning id",
        (
            session_id,
            vote.chamber_id,
            bill_id,
            committee_id,
            vote.voted_on,
            vote.motion,
            vote.motion_kind,
            vote.direction,
            vote.threshold,
            vote.record_kind,
            vote.result,
            json.dumps(vote.reported_counts, sort_keys=True),
            counts_match,
            vote.source_key,
            raw_object_id,
            run_id,
        ),
    )
    vote_id = cur.fetchone()[0]
    cur.execute("delete from core.vote_casts where vote_id = %s", (vote_id,))
    for c in vote.casts:
        cur.execute(
            "insert into core.vote_casts (vote_id, name_raw, position) values (%s, %s, %s)",
            (vote_id, c.name_raw, c.position),
        )
    return vote_id


# Roll calls within this many days of a signature are searched for the signer's short name.
SIGNER_WINDOW_DAYS = 400


def link_signer_names(cur: Any, vote_id: Any, chamber_id: str, voted_on: date) -> None:
    """A signer is printed with the same short name roll calls use. Take the person from the
    chamber's nearest roll call cast with that name (within SIGNER_WINDOW_DAYS: vote_casts has
    no name index, and the chamber's whole history timed out in production, K-750), else the
    one member of the chamber then serving with that family name."""
    cur.execute(
        "with near as (select distinct on (x.name_raw) x.name_raw, x.person_id"
        "   from core.votes v join core.vote_casts x on x.vote_id = v.id"
        "  where v.chamber_id = %s and v.record_kind = 'roll_call' and v.removed_at is null"
        "    and v.voted_on between %s::date - %s::int and %s::date + %s::int"
        "    and x.person_id is not null and x.name_raw in"
        "      (select name_raw from core.vote_casts where vote_id = %s and person_id is null)"
        "  order by x.name_raw, abs(v.voted_on - %s::date))"
        " update core.vote_casts c set person_id = coalesce("
        "  (select n.person_id from near n where n.name_raw = c.name_raw),"
        "  (select min(r.person_id::text)::uuid from core.person_roles r"
        "    join core.people p on p.id = r.person_id"
        "    where r.chamber_id = %s and lower(p.family_name) = lower(c.name_raw)"
        "    and r.start_date <= %s and (r.end_date is null or r.end_date > %s)"
        "    having count(*) = 1))"
        " where c.vote_id = %s and c.person_id is null",
        (
            chamber_id,
            voted_on,
            SIGNER_WINDOW_DAYS,
            voted_on,
            SIGNER_WINDOW_DAYS,
            vote_id,
            voted_on,
            chamber_id,
            voted_on,
            voted_on,
            vote_id,
        ),
    )


def upsert_committee(
    cur: Any,
    jurisdiction_id: str,
    chamber_id: str,
    name: str,
    short_name: str | None,
    kind: str,
    source_key: str,
    raw_object_id: int | None,
    run_id: int,
) -> str:
    """Upsert a committee from a roster by source_key. Returns its id."""
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, short_name, kind,"
        " source_key, raw_object_id, last_run_id) values (%s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (source_key) do update set name = excluded.name,"
        " short_name = excluded.short_name, kind = excluded.kind, active = true,"
        " raw_object_id = excluded.raw_object_id, last_run_id = excluded.last_run_id"
        " where (committees.name, committees.short_name, committees.kind, committees.active)"
        " is distinct from (excluded.name, excluded.short_name, excluded.kind, true)"
        " returning id",
        (jurisdiction_id, chamber_id, name, short_name, kind, source_key, raw_object_id, run_id),
    )
    row = cur.fetchone()
    if row is not None:
        committees_changed(jurisdiction_id)
    if row is None:
        cur.execute("select id from core.committees where source_key = %s", (source_key,))
        row = cur.fetchone()
    return str(row[0])


def record_lobbying_reported(
    cur: Any, bill_id: str, dedupe_key: str, on: date | None, payload: dict[str, Any], run_id: int
) -> int | None:
    """The lobbying.reported event of one bill for one day (K-1041, decision 0911), with its
    match_event and purge_cache jobs. lobbying.events calls this only on a live run, for a new
    report that names the bill first (rule 5). Returns the event id, or None for a repeat."""
    return _record_event(cur, bill_id, Event("lobbying.reported", dedupe_key, on, payload), run_id)


def record_lobbying_reported_set(
    cur: Any, rows: Sequence[tuple[str, str, dict[str, Any]]], run_id: int
) -> set[str]:
    """`record_lobbying_reported` for many bills in one statement: (bill id, dedupe key, payload),
    each through core.record_event() in the order given, with the new events' jobs. Returns the
    bills whose event is new."""
    cur.execute(
        "with made as ("
        " select x.bill_id, core.record_event(x.bill_id, 'lobbying.reported', x.key, null,"
        " x.payload, %s) as id"
        " from jsonb_to_recordset(%s::jsonb) as x(bill_id uuid, key text, payload jsonb)),"
        " jobs as (insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " select j.kind, jsonb_build_object('event_id', m.id), j.kind || ':' || m.id, 2"
        " from made m cross join (values ('match_event'), ('purge_cache')) as j(kind)"
        " where m.id is not null on conflict do nothing)"
        " select bill_id::text from made where id is not null",
        (
            run_id,
            json.dumps(
                [{"bill_id": b, "key": k, "payload": p} for b, k, p in rows],
                sort_keys=True,
                default=str,
            ),
        ),
    )
    return {str(r[0]) for r in cur.fetchall()}


def extend_day_events(cur: Any, rows: Sequence[tuple[int, datetime, dict[str, Any]]]) -> None:
    """`extend_day_event` for many events in one statement."""
    cur.execute(
        "update core.bill_events e set payload = x.payload"
        " from jsonb_to_recordset(%s::jsonb)"
        " as x(event_id bigint, detected_at timestamptz, payload jsonb)"
        " where e.event_id = x.event_id and e.detected_at = x.detected_at"
        " and e.type in ('lobbying.reported', 'testimony.added')",
        (
            json.dumps(
                [{"event_id": i, "detected_at": at.isoformat(), "payload": p} for i, at, p in rows],
                sort_keys=True,
            ),
        ),
    )


def record_testimony_added(
    cur: Any, bill_id: str, dedupe_key: str, on: date | None, payload: dict[str, Any], run_id: int
) -> int | None:
    """The testimony.added event of one hearing item for one day (K-1041, decision 0911)."""
    return _record_event(cur, bill_id, Event("testimony.added", dedupe_key, on, payload), run_id)


def extend_day_event(
    cur: Any, event_id: int, detected_at: datetime, payload: dict[str, Any]
) -> None:
    """Rewrite the payload of a day's lobbying.reported or testimony.added event (K-1041), when a
    later run that day adds organizations to it. No second event, and no second alert."""
    cur.execute(
        "update core.bill_events set payload = %s::jsonb where event_id = %s and detected_at = %s"
        " and type in ('lobbying.reported', 'testimony.added')",
        (json.dumps(payload, sort_keys=True), event_id, detected_at),
    )


def record_fiscal_note_added(
    cur: Any,
    bill_id: str,
    package_id: int,
    published_on: date,
    payload: dict[str, Any],
    run_id: int,
    source: str = "ofm",
) -> int | None:
    """The fiscal_note.added event for one new fiscal note package (K-94, decision 0112; other
    legislatures' notes, K-221, decision 0301). The fiscal note runners call this only on a live
    run, for a package published after the first read (rule 5). Returns the event id, or None
    for a repeated package."""
    key = f"{source}-fiscal-note:{package_id}"
    event = Event("fiscal_note.added", key, published_on, payload)
    return _record_event(cur, bill_id, event, run_id)


def record_law_date(
    cur: Any,
    bill_id: str,
    kind: str,
    on_date: date,
    payload: dict[str, Any],
    run_id: int,
) -> int | None:
    """The law.effective or law.expires event for one date a session law states (K-68,
    decision 0256). One per bill, kind, and date. text/after_enactment.py calls this only on
    the day, and never for a date before the law was first parsed (rule 5). Returns the event
    id, or None for a repeated date."""
    key = f"enactment:{on_date.isoformat()}"
    if kind == "effective":
        event = Event("law.effective", key, on_date, payload)
    elif kind == "expires":
        event = Event("law.expires", key, on_date, payload)
    else:
        raise ValueError(f"no event for an enactment date of kind {kind!r}")
    return _record_event(cur, bill_id, event, run_id)


# --- Session dates (decision 0107) ----------------------------------------------------------


def set_session_dates(
    cur: Any,
    jurisdiction_id: str,
    identifier: str,
    start: date | None,
    end: date | None,
    *,
    fill_only: bool = False,
) -> bool:
    """Give a stored session its start and end dates. With `fill_only`, only an empty date is
    filled, so a second source never overwrites the first. A date given as None is left alone.
    Writes nothing when the row already has these dates. Returns True on a change."""
    if fill_only:
        new_start = "coalesce(start_date, %s::date)"
        new_end = "coalesce(end_date, %s::date)"
    else:
        new_start = "coalesce(%s::date, start_date)"
        new_end = "coalesce(%s::date, end_date)"
    cur.execute(
        f"update core.sessions set start_date = {new_start}, end_date = {new_end}"
        " where jurisdiction_id = %s and identifier = %s"
        f" and (start_date, end_date) is distinct from ({new_start}, {new_end})",
        (start, end, jurisdiction_id, identifier, start, end),
    )
    return bool(cur.rowcount)


def ensure_child_session(
    cur: Any,
    jurisdiction_id: str,
    parent_identifier: str,
    identifier: str,
    name: str,
    kind: str,
    start: date,
    end: date,
) -> bool:
    """A dated session inside a numbering session (a regular or special session of a
    biennium), shaped like an Open States child session: bill numbers belong to the parent.
    A child of the same parent and kind that already starts on `start` (another source's row
    for the same session) gets the dates instead of a second row. Returns True on a change."""
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (jurisdiction_id, parent_identifier),
    )
    parent = cur.fetchone()
    if parent is None:
        raise LookupError(f"no core.sessions row {jurisdiction_id} {parent_identifier}")
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and parent_id = %s"
        " and kind = %s and (identifier = %s or start_date = %s)"
        " order by identifier = %s desc limit 1",
        (jurisdiction_id, parent[0], kind, identifier, start, identifier),
    )
    found = cur.fetchone()
    if found is not None:
        return set_session_dates(cur, jurisdiction_id, str(found[0]), start, end)
    cur.execute(
        "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
        " bill_numbering, start_date, end_date) values (%s, %s, %s, %s, %s, false, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (jurisdiction_id, parent[0], identifier, name, kind, start, end),
    )
    return bool(cur.rowcount)


# --- Merging two profiles of one person (decision 0107) -------------------------------------


def merge_people(
    cur: Any, keep: str, dup: str, *, role_source: str | None = None
) -> dict[str, int]:
    """Move everything in core that points at person `dup` to person `keep`, inside the
    caller's transaction, and delete `dup` when nothing else points at it. Writes no event.

    A row that would repeat one `keep` already has is dropped (a role in the same chamber over
    the same days, a sponsorship of the same bill and kind, a committee seat) or, for a vote
    cast, unlinked from the person so the roll call's sums still hold. `keep` takes the Open
    States or Bioguide id that only `dup` carries. A row in app or ml that still points at
    `dup` (a workspace follow or note, a legislator score) blocks the delete: `dup` then stays
    with nothing on it and `merged_into` set to `keep`, so a link to it can be sent on, and the
    count `people_kept` says so. A moved role with no source takes `role_source`, so the people
    import that owns `keep`'s roles keeps it (decision 0107)."""
    out: Counter[str] = Counter()

    def run(name: str, sql: str, args: tuple[Any, ...]) -> None:
        cur.execute(sql, args)
        out[name] += int(cur.rowcount or 0)

    run(
        "source_ids_moved",
        "update core.person_source_ids set person_id = %s where person_id = %s",
        (keep, dup),
    )
    run(
        "roles_dropped",
        "delete from core.person_roles d where d.person_id = %s and exists ("
        " select 1 from core.person_roles k where k.person_id = %s and k.chamber_id = d.chamber_id"
        " and daterange(k.start_date, k.end_date, '[)')"
        " && daterange(d.start_date, d.end_date, '[)'))",
        (dup, keep),
    )
    run(
        "roles_moved",
        "update core.person_roles set person_id = %s, source = coalesce(source, %s)"
        " where person_id = %s",
        (keep, role_source, dup),
    )
    run(
        "casts_moved",
        "update core.vote_casts c set person_id = %s where c.person_id = %s and not exists ("
        " select 1 from core.vote_casts k where k.vote_id = c.vote_id and k.person_id = %s)",
        (keep, dup, keep),
    )
    run(
        "casts_unlinked",
        "update core.vote_casts set person_id = null where person_id = %s",
        (dup,),
    )
    run(
        "sponsors_moved",
        "update core.bill_sponsors s set person_id = %s where s.person_id = %s and not exists ("
        " select 1 from core.bill_sponsors k where k.bill_id = s.bill_id and k.kind = s.kind"
        " and k.person_id = %s)",
        (keep, dup, keep),
    )
    run("sponsors_dropped", "delete from core.bill_sponsors where person_id = %s", (dup,))
    run(
        "seats_moved",
        "update core.committee_members m set person_id = %s where m.person_id = %s"
        " and not exists (select 1 from core.committee_members k"
        " where k.committee_id = m.committee_id and k.session_id = m.session_id"
        " and k.role = m.role and k.person_id = %s)",
        (keep, dup, keep),
    )
    run("seats_dropped", "delete from core.committee_members where person_id = %s", (dup,))
    committees_changed()  # a committee whose one seat went may no longer have sat
    run(
        "amendments_moved",
        "update core.amendments set sponsor_person_id = %s where sponsor_person_id = %s",
        (keep, dup),
    )
    run(
        "contributions_moved",
        "update core.pac_contributions set person_id = %s where person_id = %s",
        (keep, dup),
    )
    # The outside ids are unique, so the duplicate gives its id up before the kept row takes it.
    cur.execute(
        "select ocd_person_id, bioguide_id, first_session_id from core.people where id = %s",
        (dup,),
    )
    ocd, bioguide, first_session = cur.fetchone()
    cur.execute(
        "update core.people set ocd_person_id = null, bioguide_id = null where id = %s"
        " and (ocd_person_id is not null or bioguide_id is not null)",
        (dup,),
    )
    run(
        "people_updated",
        "update core.people set ocd_person_id = coalesce(ocd_person_id, %s),"
        " bioguide_id = coalesce(bioguide_id, %s),"
        " first_session_id = coalesce(first_session_id, %s), updated_at = now()"
        " where id = %s and (ocd_person_id is null and %s::text is not null"
        "   or bioguide_id is null and %s::text is not null"
        "   or first_session_id is null and %s::uuid is not null)",
        (ocd, bioguide, first_session, keep, ocd, bioguide, first_session),
    )
    run(
        "redirects_moved",
        "update core.people set merged_into = %s where merged_into = %s",
        (keep, dup),
    )
    cur.execute("savepoint merge_people")
    try:
        cur.execute("delete from core.people where id = %s", (dup,))
    except Exception as e:  # a foreign key from app or ml: the web app and ML jobs own those
        if "23503" not in str(e) and "foreign key" not in str(e).lower():
            raise
        cur.execute("rollback to savepoint merge_people")
        cur.execute(
            "update core.people set merged_into = %s where id = %s"
            " and merged_into is distinct from %s",
            (keep, dup, keep),
        )
        out["people_kept"] += 1
    else:
        cur.execute("release savepoint merge_people")
        out["people_deleted"] += 1
    return dict(out)


def set_cutoff(
    cur: Any,
    session_id: str,
    kind: str,
    chamber_id: str | None,
    cutoff_on: date,
    label: str,
    exempt_note: str | None,
    source_url: str,
) -> bool:
    """Store one session cutoff (decision 0135): one row per session, kind, and chamber, where a
    null chamber means both. The unique key treats two nulls as different, so the row is found
    with `is not distinct from` first. Writes nothing when the stored row already says the same,
    and never writes an event. Returns True on a change."""
    cur.execute(
        "update core.session_cutoffs set cutoff_on = %s, label = %s, exempt_note = %s,"
        " source_url = %s where session_id = %s and kind = %s"
        " and chamber_id is not distinct from %s::text"
        " and (cutoff_on, label, exempt_note, source_url)"
        " is distinct from (%s::date, %s::text, %s::text, %s::text)",
        (
            cutoff_on, label, exempt_note, source_url, session_id, kind, chamber_id,
            cutoff_on, label, exempt_note, source_url,
        ),
    )  # fmt: skip
    if cur.rowcount:
        return True
    cur.execute(
        "insert into core.session_cutoffs"
        " (session_id, kind, chamber_id, cutoff_on, label, exempt_note, source_url)"
        " select %s::uuid, %s, %s::text, %s::date, %s, %s::text, %s"
        " where not exists (select 1 from core.session_cutoffs where session_id = %s"
        " and kind = %s and chamber_id is not distinct from %s::text)",
        (
            session_id, kind, chamber_id, cutoff_on, label, exempt_note, source_url,
            session_id, kind, chamber_id,
        ),
    )  # fmt: skip
    return bool(cur.rowcount)


# --- scheduled meetings (K-113, decision 0253) --------------------------------------------------
#
# A schedule source (the House floor week, a committee meeting) names bills another source owns.
# It never makes a bill: each agenda line links to the bill already stored, and a line about a
# bill not stored yet keeps its text with no bill, linked the next time the meeting changes.
#
# Events, on a live run only (rule 5), for each stored bill:
# * `hearing.scheduled` when the bill first appears on the agenda (key: the meeting's source key,
#   so a bill alerts once a meeting);
# * `hearing.changed` when the meeting's time, room or status changes (key: the source key and
#   the new hash), for every bill already on the agenda;
# * `hearing.changed` with `removed` when the bill leaves the agenda (key: the source key and
#   the raw object that dropped it).
# The hash covers the hearing row, not its agenda, as `_hearing_hash` does: an added or dropped
# bill alerts only that bill.


class ScheduledBill(Protocol):
    @property
    def bill_type(self) -> str: ...

    @property
    def base_number(self) -> int: ...

    @property
    def identifier(self) -> str: ...


class ScheduleItem(Protocol):
    @property
    def bill(self) -> ScheduledBill | None: ...

    @property
    def item_kind(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def removed(self) -> bool: ...


class ScheduledMeeting(Protocol):
    @property
    def source_key(self) -> str: ...

    @property
    def session_identifier(self) -> str: ...

    @property
    def chamber_id(self) -> str | None: ...

    @property
    def committee_code(self) -> str | None: ...

    @property
    def committee_name(self) -> str | None: ...

    @property
    def kind(self) -> str: ...

    @property
    def starts_at(self) -> datetime: ...

    @property
    def location(self) -> str | None: ...

    @property
    def status(self) -> str: ...

    @property
    def agenda_url(self) -> str | None: ...

    @property
    def title(self) -> str: ...

    @property
    def items(self) -> tuple[ScheduleItem, ...]: ...


@dataclass(frozen=True)
class _Line:
    bill: ScheduledBill | None
    item_kind: str
    description: str
    removed: bool = False


def meeting_hash(m: ScheduledMeeting) -> bytes:
    fields = {
        "chamber": m.chamber_id,
        "committee": m.committee_code,
        "kind": m.kind,
        "starts_at": m.starts_at.isoformat(),
        "location": m.location,
        "status": m.status,
        "agenda_url": m.agenda_url,
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).digest()


def _scheduled_bill(
    cur: Any, jurisdiction_id: str, session: str, bill: ScheduledBill
) -> tuple[Any, str] | None:
    cur.execute(
        "select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s",
        (jurisdiction_id, session, bill.bill_type, bill.base_number),
    )
    row = _one(cur)
    return None if row is None else (row[0], row[1])


def _named_committee(
    cur: Any,
    jurisdiction_id: str,
    m: ScheduledMeeting,
    source: str,
    raw_object_id: int | None,
    run_id: int,
) -> Any:
    """A state committee a schedule names but no roster row fits, kept once under
    `<source>/committee/<chamber>/<name key>` (K-422's keyed-row pattern: the committee dedupe
    folds it into a roster row whose name fits later). None for a name with no words left."""
    name = (m.committee_name or "").strip()
    slug = committee_key(name).replace(" ", "-")
    if not slug:
        return None
    folded = fold(name)
    joint = folded.startswith("joint ") or " joint " in f" {folded} "
    key = f"{source}/committee/{'joint' if joint else m.chamber_id}/{slug}"
    cur.execute("select id from core.committees where source_key = %s", (key,))
    row = _one(cur)
    if row is not None:
        return row[0]
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key, raw_object_id, last_run_id) values (%s, %s, %s, %s, %s, %s, %s)"
        " on conflict (source_key) do update set source_key = excluded.source_key returning id",
        (
            jurisdiction_id,
            None if joint else m.chamber_id,
            name,
            "subcommittee" if "subcommittee" in folded else ("joint" if joint else "committee"),
            key,
            raw_object_id,
            run_id,
        ),
    )
    committees_changed(jurisdiction_id)
    return _one(cur)[0]


def _meeting_committee(
    cur: Any, jurisdiction_id: str, m: ScheduledMeeting, raw_object_id: int | None, run_id: int
) -> Any:
    """The committee stored under the source's code (BILLSTATUS's `govinfo/<code>` for
    Congress), else a new row. An existing row keeps its own name."""
    # Only Congress codes its committees (govinfo). A state's meeting is linked by name in
    # commit_meeting, so it never adds a committee row of its own (K-422, decision 0561).
    if not m.committee_code or jurisdiction_id != US_JURISDICTION:
        return None
    key = f"govinfo/{m.committee_code}"
    cur.execute("select id from core.committees where source_key = %s", (key,))
    row = _one(cur)
    if row is not None:
        return row[0]
    joint = m.committee_code.startswith("j")
    sub = not m.committee_code.endswith("00")
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key, raw_object_id, last_run_id) values (%s, %s, %s, %s, %s, %s, %s)"
        " on conflict (source_key) do update set source_key = excluded.source_key returning id",
        (
            jurisdiction_id,
            None if joint else m.chamber_id,
            m.committee_name or m.committee_code,
            "subcommittee" if sub else ("joint" if joint else "committee"),
            key,
            raw_object_id,
            run_id,
        ),
    )
    committees_changed(jurisdiction_id)
    return _one(cur)[0]


def _meeting_payload(
    source: str, m: ScheduledMeeting, identifier: str, **extra: Any
) -> dict[str, Any]:
    return {
        "identifier": identifier,
        "source": source,
        "hearing": m.source_key,
        "kind": m.kind,
        "starts_at": m.starts_at.isoformat(),
        "location": m.location,
        "status": m.status,
        "committee": m.committee_name,
        "title": m.title,
        **extra,
    }


def commit_meeting(
    cur: Any,
    m: ScheduledMeeting,
    *,
    jurisdiction_id: str,
    timezone: str,
    source: str,
    raw_object_id: int | None,
    run_id: int,
    live: bool,
) -> dict[str, int]:
    """Upsert one scheduled meeting and sync its agenda. The caller commits."""
    counts, _ = commit_meeting_resolved(
        cur,
        m,
        jurisdiction_id=jurisdiction_id,
        timezone=timezone,
        source=source,
        raw_object_id=raw_object_id,
        run_id=run_id,
        live=live,
    )
    return counts


def commit_meeting_resolved(
    cur: Any,
    m: ScheduledMeeting,
    *,
    jurisdiction_id: str,
    timezone: str,
    source: str,
    raw_object_id: int | None,
    run_id: int,
    live: bool,
) -> tuple[dict[str, int], bool]:
    """`commit_meeting`, and whether it found everything the meeting names: its session, its
    committee (when it names one) and every agenda bill. Only then would a second commit of the
    same meeting change nothing (decision 0975). The caller commits."""
    counts = {"changed": 0, "events": 0, "unknown_bill": 0}
    h = meeting_hash(m)
    held_on = legislative_date(m.starts_at, timezone)
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (jurisdiction_id, m.session_identifier),
    )
    found_session = _one(cur)
    cur.execute(
        "select id, content_hash from core.hearings where source_key = %s for update",
        (m.source_key,),
    )
    row = _one(cur)
    committee = _meeting_committee(cur, jurisdiction_id, m, raw_object_id, run_id)
    if committee is None and m.committee_name and found_session is not None:
        # A state's schedule names its committee rather than coding it: the resolver the actions
        # use links it to the stored committee (K-510); a name no roster row fits (a
        # subcommittee, a select or interim committee) is stored once under the source's key.
        committees = load_committees_checked(cur, jurisdiction_id, found_session[0])
        committee = resolve(m.committee_name, committees, m.chamber_id) or _named_committee(
            cur, jurisdiction_id, m, source, raw_object_id, run_id
        )
    values = (
        jurisdiction_id,
        None if found_session is None else found_session[0],
        m.chamber_id,
        committee,
        m.kind,
        m.starts_at,
        m.location,
        m.status,
        m.agenda_url,
        h,
        raw_object_id,
        run_id,
    )
    changed = False
    if row is None:
        cur.execute(
            "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id,"
            " kind, starts_at, location, status, agenda_url, content_hash, raw_object_id,"
            " last_run_id, source_key) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " returning id",
            (*values, m.source_key),
        )
        hearing_id = _one(cur)[0]
        counts["changed"] += 1
        committees_changed(jurisdiction_id)
    else:
        hearing_id = row[0]
        if bytes(row[1]) != h:
            committees_changed(jurisdiction_id)
            cur.execute(
                "update core.hearings set jurisdiction_id = %s, session_id = %s, chamber_id = %s,"
                " committee_id = coalesce(%s, committee_id), kind = %s, starts_at = %s,"
                " location = %s, status = %s, agenda_url = %s, content_hash = %s,"
                " raw_object_id = %s, last_run_id = %s, removed_at = null where id = %s",
                (*values, hearing_id),
            )
            changed = True
            counts["changed"] += 1
        elif committee is not None:
            # A committee loaded since the meeting was stored links it now, quietly (no event).
            cur.execute(
                "update core.hearings set committee_id = %s where id = %s and committee_id is null",
                (committee, hearing_id),
            )
            if int(cur.rowcount or 0) > 0:
                committees_changed(jurisdiction_id)

    cur.execute(
        "select i.id, i.bill_id, i.description, b.identifier from core.hearing_items i"
        " left join core.bills b on b.id = i.bill_id where i.hearing_id = %s order by i.ordinal",
        (hearing_id,),
    )
    existing = cur.fetchall()
    by_bill = {r[1]: tuple(r) for r in existing if r[1] is not None}
    loose = {r[2]: tuple(r) for r in existing if r[1] is None}
    events: list[tuple[Any, Event]] = []

    if changed:  # a changed meeting tells every bill already on its agenda
        key = f"{m.source_key}:{h.hex()}"
        for bill_id, r in by_bill.items():
            payload = _meeting_payload(source, m, r[3])
            events.append((bill_id, Event("hearing.changed", key, held_on, payload)))

    items: Sequence[ScheduleItem | _Line] = m.items
    if not any(i.bill for i in items) and m.kind != "floor" and m.title:
        # No measure on the agenda: keep the subject, so the calendar says what the meeting is.
        items = [_Line(None, "other", m.title)]
    wanted_bills: set[Any] = set()
    wanted_loose: set[str] = set()
    for item in items:
        if item.removed:
            continue
        found = (
            _scheduled_bill(cur, jurisdiction_id, m.session_identifier, item.bill)
            if item.bill
            else None
        )
        if found is None:
            if item.bill is not None:
                counts["unknown_bill"] += 1
            wanted_loose.add(item.description)
            if item.description not in loose:
                cur.execute(
                    "insert into core.hearing_items (hearing_id, ordinal, item_kind, description)"
                    " select %s, coalesce(max(ordinal), 0) + 1, %s, %s from core.hearing_items"
                    " where hearing_id = %s returning id",
                    (hearing_id, item.item_kind, item.description, hearing_id),
                )
                loose[item.description] = (_one(cur)[0], None, item.description, None)
                counts["changed"] += 1
            continue
        bill_id, identifier = found
        wanted_bills.add(bill_id)
        if bill_id in by_bill:
            if by_bill[bill_id][2] != item.description:
                cur.execute(
                    "update core.hearing_items set description = %s, item_kind = %s where id = %s",
                    (item.description, item.item_kind, by_bill[bill_id][0]),
                )
            continue
        earlier = loose.pop(item.description, None)
        if earlier is not None:  # a line stored before its bill was: link it now
            cur.execute(
                "update core.hearing_items set bill_id = %s where id = %s", (bill_id, earlier[0])
            )
            item_id = earlier[0]
        else:
            cur.execute(
                "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind,"
                " description) select %s, coalesce(max(ordinal), 0) + 1, %s, %s, %s"
                " from core.hearing_items where hearing_id = %s returning id",
                (hearing_id, bill_id, item.item_kind, item.description, hearing_id),
            )
            item_id = _one(cur)[0]
        by_bill[bill_id] = (item_id, bill_id, item.description, identifier)
        counts["changed"] += 1
        payload = _meeting_payload(source, m, identifier)
        events.append((bill_id, Event("hearing.scheduled", m.source_key, held_on, payload)))

    for bill_id, r in list(by_bill.items()):  # lines taken off the agenda
        if bill_id in wanted_bills:
            continue
        cur.execute("delete from core.hearing_items where id = %s", (r[0],))
        counts["changed"] += 1
        key = f"{m.source_key}:removed:{raw_object_id}"
        payload = _meeting_payload(source, m, r[3], removed=True)
        events.append((bill_id, Event("hearing.changed", key, held_on, payload)))
    for description, r in loose.items():
        if description not in wanted_loose:
            cur.execute("delete from core.hearing_items where id = %s", (r[0],))
            counts["changed"] += 1

    if live:
        for bill_id, event in events:
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    names_committee = bool(m.committee_name or m.committee_code)
    resolved = (
        found_session is not None
        and counts["unknown_bill"] == 0
        and (committee is not None or not names_committee)
    )
    return counts, resolved


def cancel_missing_meetings(
    cur: Any,
    *,
    prefix: str,
    present: set[str],
    now: datetime,
    timezone: str,
    source: str,
    raw_object_id: int | None,
    run_id: int,
    live: bool,
) -> dict[str, int]:
    """A meeting still ahead that left its source's full list was cancelled or postponed: mark it
    cancelled and tell its bills once. Its hash moves too, so its return counts as a change."""
    counts = {"changed": 0, "events": 0}
    cur.execute(
        "select id, source_key from core.hearings"
        " where source_key like %s and starts_at > %s and status <> 'cancelled' for update",
        (f"{prefix}%", now),
    )
    for hearing_id, source_key in cur.fetchall():
        if source_key in present:
            continue
        cur.execute(
            "update core.hearings set status = 'cancelled', raw_object_id = %s, last_run_id = %s,"
            " content_hash = sha256(content_hash || 'cancelled'::bytea)"
            " where id = %s returning starts_at, location",
            (raw_object_id, run_id, hearing_id),
        )
        starts_at, location = _one(cur)
        counts["changed"] += 1
        if not live:
            continue
        cur.execute(
            "select b.id, b.identifier, c.name, h.kind from core.hearing_items i"
            " join core.bills b on b.id = i.bill_id join core.hearings h on h.id = i.hearing_id"
            " left join core.committees c on c.id = h.committee_id where i.hearing_id = %s",
            (hearing_id,),
        )
        for bill_id, identifier, committee, kind in cur.fetchall():
            payload = {
                "identifier": identifier,
                "source": source,
                "hearing": source_key,
                "kind": kind,
                "starts_at": starts_at.isoformat(),
                "location": location,
                "status": "cancelled",
                "committee": committee,
            }
            held_on = legislative_date(starts_at, timezone)
            event = Event("hearing.changed", f"{source_key}:cancelled", held_on, payload)
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    return counts


# --- held hearings from witness lists (decision 0522) ----------------------------------------
# A witness list records a hearing already held. Its hearing and the bill's item on it are bill
# tables, so they are written here (the one writer of bill tables); `testimony.store` writes the
# testimony and counts and calls these. No event: the record is history (decision 0522, point 5).


def _held_hearing_hash(
    chamber_id: str, committee: str, committee_id: str | None, starts_at: datetime
) -> bytes:
    body = {
        "chamber": chamber_id,
        "committee": committee,
        "committee_id": committee_id,
        "starts_at": starts_at.astimezone(UTC).isoformat(),
        "status": "held",
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).digest()


def write_held_hearing(
    cur: Any,
    *,
    source_key: str,
    jurisdiction_id: str,
    session_id: str,
    chamber_id: str,
    committee: str,
    starts_at: datetime,
    committees: list[CommitteeRow],
    raw_object_id: int | None,
    run_id: int,
) -> tuple[str, str]:
    """The held hearing keyed `source_key`, written or found: (id, 'added' | 'changed' |
    'unchanged'). The committee is the stored one the printed name fits, else none."""
    committee_id = resolve(committee, committees, chamber_id)
    cur.execute(
        "select id::text, content_hash, committee_id::text, removed_at is not null"
        " from core.hearings where source_key = %s for update",
        (source_key,),
    )
    row = cur.fetchone()
    if row is not None and committee_id is None:
        committee_id = row[2]  # keep a committee set earlier
    h = _held_hearing_hash(chamber_id, committee, committee_id, starts_at)
    if row is None or bytes(row[1]) != h or row[3]:
        committees_changed(jurisdiction_id)  # written below: its committee sat in the session
    if row is None:
        cur.execute(
            "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id,"
            " kind, starts_at, status, source_key, content_hash, raw_object_id, last_run_id)"
            " values (%s, %s, %s, %s, 'committee', %s, 'held', %s, %s, %s, %s) returning id::text",
            (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, source_key, h,
             raw_object_id, run_id),
        )  # fmt: skip
        return str(cur.fetchone()[0]), "added"
    hearing_id = str(row[0])
    if bytes(row[1]) != h or row[3]:
        cur.execute(
            "update core.hearings set session_id = %s, chamber_id = %s, committee_id = %s,"
            " starts_at = %s, status = 'held', content_hash = %s, removed_at = null,"
            " raw_object_id = %s, last_run_id = %s where id = %s",
            (session_id, chamber_id, committee_id, starts_at, h, raw_object_id, run_id,
             hearing_id),
        )  # fmt: skip
        return hearing_id, "changed"
    return hearing_id, "unchanged"


def write_hearing_item(
    cur: Any, hearing_id: str, testimony_key: str, bill_id: str
) -> tuple[str, bool]:
    """The bill's `public_hearing` item at the hearing, found by `testimony_key` or added after
    the hearing's last item: (id, added). An item's ordinal never moves."""
    cur.execute(
        "select id::text, bill_id::text from core.hearing_items"
        " where hearing_id = %s and testimony_key = %s",
        (hearing_id, testimony_key),
    )
    row = cur.fetchone()
    if row is not None:
        if row[1] != bill_id:
            cur.execute(
                "update core.hearing_items set bill_id = %s where id = %s", (bill_id, row[0])
            )
        return str(row[0]), False
    cur.execute(
        "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind, testimony_key)"
        " select %s, coalesce(max(ordinal), 0) + 1, %s, 'public_hearing', %s"
        " from core.hearing_items where hearing_id = %s returning id::text",
        (hearing_id, bill_id, testimony_key, hearing_id),
    )
    return str(cur.fetchone()[0]), True


def drop_hearing_items(
    cur: Any, *, key_prefix: str, item_key: str, keep: set[str], now: datetime
) -> int:
    """Remove the bill's items at hearings under `key_prefix` that its list no longer names
    (their testimony and counts go with them), and mark a hearing left with no item removed.
    Returns the items removed."""
    cur.execute(
        "delete from core.hearing_items i using core.hearings h"
        " where h.id = i.hearing_id and i.testimony_key = %s and h.source_key like %s"
        " and not (h.source_key = any(%s::text[])) returning h.id::text",
        (item_key, key_prefix.replace("%", r"\%").replace("_", r"\_") + "%", sorted(keep)),
    )
    rows = cur.fetchall()
    hearings = sorted({str(x[0]) for x in rows})
    if hearings:
        cur.execute(
            "update core.hearings h set removed_at = %s where h.id = any(%s::uuid[])"
            " and h.removed_at is null"
            " and not exists (select 1 from core.hearing_items i where i.hearing_id = h.id)",
            (now, hearings),
        )
    return len(rows)
