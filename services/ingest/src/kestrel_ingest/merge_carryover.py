"""Merge the two stored copies of each carried-over bill (K-316, decision 0389).

    python -m kestrel_ingest.merge_carryover --state ok [--state hi ...] [--dry-run]

Oklahoma, Hawaii, New Hampshire, and Virginia number their bills across a two-year term, and
before decision 0389 Open States and the fast adapters stored each carried-over bill once per
year ('2025' and '2026'). `openstates.numbering.TERMS` now keys those bills by the term
('2025-2026'), so new writes land on one bill; this command fixes the rows already stored.

For each term of a state, the bills of the term's types that sit in the term or in one of its
years are grouped by type and number. One bill of each group is kept: the one already in the
term (a fast adapter's poll after the deploy may have moved one there), else the one of the
earliest year; when app or ml rows point at another copy, that copy is kept instead.
Every other copy's child rows move onto it where the kept bill does not already hold them
(actions by hash and occurrence, versions by source version key, sponsors, votes, source ids,
topics, relations, event keys, and every other core table that names a bill), and the copy is
deleted. The kept bill moves to the term, with its votes. A bill of the term's types alone in a
year moves to the term too.

* No events and no deliveries (AGENTS.md rule 5): nothing goes through `core.record_event()`.
  A copy's event key the kept bill already holds is deleted with its events, unless a delivery
  names it; then it is renamed and moved, so the delivery keeps its event.
* `changed_at` moves only with `content_hash` (rule 4): when a copy changed after the kept bill
  and its hash differs, the kept bill takes the copy's bill columns, hash, and `changed_at`.
* One writer per schema (rule 2): this connects as the normalizer and writes only core. A merge
  that would touch an app or ml row (a watchlist item, a note, a position, a draft, a view, a
  text note, an ML score; a foreign key error, or a cascade seen in `pg_stat_xact_user_tables`)
  is rolled back and tried with the next copy kept. A group where every order would touch one
  (app rows on both copies) is listed and left as it is. See decision 0389 for how the web app
  moves those rows first.

One transaction per group of two or more copies, and one for all the single bills of a term
(K-373, decision 0443): those only move to the term with their votes, in two set-based
statements, checked for app and ml writes as a group is. When that move is stopped, each half is
tried on its own, down to the one bill, which the per-group path tries and reports. So a
stopped run resumes where it stopped, and a second run finds nothing to do. A finished run saves
the `merge_carryover` cursor for the state: until then the Open States live runner does not read
the state (`openstates.live.waits_for_merge`), so a live run never writes the merged history of
two unmerged copies onto one and announces again what only the other held. `--dry-run` does the
same work in one transaction that holds the terms, rolls each piece back to a savepoint, and
rolls the rest back at the end, so its counts and its list of left groups are what a real run
would do. Progress goes to stderr, per term.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.fiscal.rollup import replace_bill
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.numbering import TERMS, ensure_term
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

# The cursor a finished merge leaves for a state. The Open States live runner reads a term
# state only once it exists (`openstates.live.waits_for_merge`).
MERGED = "merge_carryover"
# A dry run makes the terms again after this many seconds, so its transaction never holds the
# year rows long (decision 0443).
DRY_RUN_HOLD = 60.0

# A long run prints its progress after this many groups of two or more copies.
PROGRESS_EVERY = 100

# The bill columns a newer copy brings to the kept bill.
BILL_COLUMNS = (
    "origin_chamber_id",
    "identifier",
    "title",
    "short_title",
    "description",
    "classification",
    "subjects",
    "stage",
    "last_action_on",
    "executive_action",
    "enacted_on",
    "effective_on",
    "session_law_cite",
    "content_hash",
    "changed_at",
    "removed_at",
    "raw_object_id",
    "last_run_id",
)

# Rows in the schemas this command may not write, as counted so far. A cascade into them shows
# as a change between the start and the end of a group. The counts are the backend's pending
# ones, which can outlive a transaction until they are flushed, so only the change counts.
FOREIGN_WRITES = """
select relname, n_tup_ins + n_tup_upd + n_tup_del from pg_stat_xact_user_tables
 where schemaname in ('app', 'ml')
"""


# Every row that points at a bill version, moved to the version that stays.
VERSION_REFS = (
    ("bill_documents", "version_id"),
    ("amendments", "version_id"),
    ("summaries", "compare_to_version_id"),
    ("fiscal_note_packages", "version_id"),
    ("fiscal_notes", "version_id"),
    ("related_bills", "version_id"),
    ("related_bills", "related_version_id"),
    ("bill_minhash", "version_id"),
)

# Core tables whose bill_id moves as it is: no key includes the bill.
PLAIN_MOVES = (
    "bill_source_ids",
    "amendments",
    "hearing_items",
    "testimony",
    "fiscal_note_packages",
    "fiscal_notes",
    "enactments",
    "enactment_dates",
    "vetoed_sections",
    "lda_bill_mentions",
)


@dataclass
class Left:
    """A group left as it is, and why."""

    state: str
    bill: str  # 'HB 1816'
    ids: list[str]
    reason: str


class Blocked(Exception):
    pass


def _year_sessions(cur: Any, jurisdiction_id: str) -> list[int]:
    cur.execute(
        "select identifier from core.sessions where jurisdiction_id = %s and kind = 'regular'"
        " and identifier ~ '^[0-9]{4}$' order by identifier",
        (jurisdiction_id,),
    )
    return [int(r[0]) for r in cur.fetchall()]


def _terms(cur: Any, jurisdiction_id: str, abbr: str) -> dict[str, str]:
    """Each stored regular year of the state under its term: term identifier -> id."""
    terms: dict[str, str] = {}
    for year in _year_sessions(cur, jurisdiction_id):
        ident = ensure_term(cur, jurisdiction_id, abbr, year)
        cur.execute(
            "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
            (jurisdiction_id, ident),
        )
        terms[ident] = str(cur.fetchone()[0])
    return dict(sorted(terms.items()))


def _groups(cur: Any, jurisdiction_id: str, term_id: str, types: list[str]) -> list[list[Any]]:
    """The bills of a term's types in the term or one of its years, by type and number: each
    group's first row is the bill to keep."""
    cur.execute(
        "select b.id::text, b.bill_type, b.base_number, s.id = %s::uuid, b.identifier"
        " from core.bills b join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and b.bill_type = any(%s)"
        "   and (s.id = %s::uuid or (s.parent_id = %s::uuid and s.kind = 'regular'))"
        " order by b.bill_type, b.base_number, s.id = %s::uuid desc, s.identifier, b.id",
        (term_id, jurisdiction_id, types, term_id, term_id, term_id),
    )
    groups: dict[tuple[str, int], list[Any]] = defaultdict(list)
    for row in cur.fetchall():
        groups[(row[1], row[2])].append(row)
    return [g for g in groups.values() if len(g) > 1 or not g[0][3]]


def _run(cur: Any, out: Counter[str], name: str, sql: str, params: tuple[Any, ...]) -> None:
    cur.execute(sql, params)
    if cur.rowcount and cur.rowcount > 0:
        out[name] += cur.rowcount


def _newer_columns(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    """The copy changed after the kept bill and says something else: its columns win."""
    sets = ", ".join(f"{c} = d.{c}" for c in BILL_COLUMNS)
    _run(
        cur,
        out,
        "bill_columns_taken",
        f"update core.bills k set {sets} from core.bills d where k.id = %s and d.id = %s"
        " and d.changed_at > k.changed_at and d.content_hash <> k.content_hash",
        (keep, dup),
    )
    cur.execute(
        "update core.bills k set introduced_on = least(k.introduced_on, d.introduced_on),"
        " first_seen_at = least(k.first_seen_at, d.first_seen_at)"
        " from core.bills d where k.id = %s and d.id = %s"
        " and (d.introduced_on < k.introduced_on or k.introduced_on is null"
        "      or d.first_seen_at < k.first_seen_at)",
        (keep, dup),
    )


def _versions(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    """One version per source version key: the kept bill's, unless only the copy's has text."""
    cur.execute(
        "select kv.id::text, dv.id::text,"
        " exists (select 1 from core.bill_version_sections x where x.version_id = kv.id),"
        " exists (select 1 from core.bill_version_sections x where x.version_id = dv.id)"
        " from core.bill_versions kv join core.bill_versions dv"
        "   on dv.source_version_key = kv.source_version_key"
        " where kv.bill_id = %s and dv.bill_id = %s",
        (keep, dup),
    )
    for kv, dv, k_text, d_text in cur.fetchall():
        stays, goes = (dv, kv) if d_text and not k_text else (kv, dv)
        for table, column in VERSION_REFS:
            cur.execute(f"update core.{table} set {column} = %s where {column} = %s", (stays, goes))
        cur.execute("delete from core.bill_versions where id = %s", (goes,))
        out["versions_dropped"] += 1
        if stays == dv:
            cur.execute("update core.bill_versions set bill_id = %s where id = %s", (keep, dv))
            out["versions_moved"] += 1
    _run(
        cur,
        out,
        "versions_moved",
        "update core.bill_versions set bill_id = %s where bill_id = %s",
        (keep, dup),
    )


def _actions(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    cur.execute(
        "update core.early_actions e set official_action_id = ka.id"
        " from core.bill_actions da join core.bill_actions ka on ka.bill_id = %s"
        "  and ka.action_hash = da.action_hash and ka.occurrence = da.occurrence"
        " where da.bill_id = %s and e.official_action_id = da.id",
        (keep, dup),
    )
    _run(
        cur,
        out,
        "actions_dropped",
        "delete from core.bill_actions da using core.bill_actions ka"
        " where da.bill_id = %s and ka.bill_id = %s and ka.action_hash = da.action_hash"
        " and ka.occurrence = da.occurrence",
        (dup, keep),
    )
    _run(
        cur,
        out,
        "actions_moved",
        "update core.bill_actions set bill_id = %s where bill_id = %s",
        (keep, dup),
    )
    cur.execute(
        "delete from core.early_actions d using core.early_actions k"
        " where d.bill_id = %s and k.bill_id = %s and k.chamber_id = d.chamber_id"
        " and k.acted_on = d.acted_on and k.family = d.family and k.source = d.source",
        (dup, keep),
    )
    _run(
        cur,
        out,
        "early_actions_moved",
        "update core.early_actions set bill_id = %s where bill_id = %s",
        (keep, dup),
    )


def _sponsors(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    cur.execute(
        "delete from core.bill_sponsors d using core.bill_sponsors k"
        " where d.bill_id = %s and k.bill_id = %s and k.kind = d.kind"
        " and (k.person_id = d.person_id"
        "      or (d.person_id is null and k.person_id is null and k.name_raw = d.name_raw))",
        (dup, keep),
    )
    _run(
        cur,
        out,
        "sponsors_moved",
        "update core.bill_sponsors set bill_id = %s where bill_id = %s",
        (keep, dup),
    )


def _links(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    """Topics, relations, related bills, lobbying links, and cached comparisons."""
    cur.execute(
        "delete from core.bill_topics d using core.bill_topics k"
        " where d.bill_id = %s and k.bill_id = %s and k.topic_id = d.topic_id",
        (dup, keep),
    )
    _run(
        cur,
        out,
        "topics_moved",
        "update core.bill_topics set bill_id = %s where bill_id = %s",
        (keep, dup),
    )
    cur.execute(
        "delete from core.lobby_bill_links d using core.lobby_bill_links k"
        " where d.bill_id = %s and k.bill_id = %s and k.org_id = d.org_id"
        " and k.period_start = d.period_start and k.via = d.via",
        (dup, keep),
    )
    cur.execute("update core.lobby_bill_links set bill_id = %s where bill_id = %s", (keep, dup))
    # A relation between the two copies goes; one the kept bill already has is not doubled.
    for table, kind in (("bill_relations", " and x.kind = r.kind"), ("related_bills", "")):
        cur.execute(
            f"delete from core.{table} where (bill_id = %s and related_bill_id = %s)"
            " or (bill_id = %s and related_bill_id = %s)",
            (dup, keep, keep, dup),
        )
        cur.execute(
            f"delete from core.{table} r where r.bill_id = %s and exists (select 1 from"
            f" core.{table} x where x.bill_id = %s and x.related_bill_id = r.related_bill_id"
            f"{kind})",
            (dup, keep),
        )
        _run(
            cur,
            out,
            f"{table}_moved",
            f"update core.{table} set bill_id = %s where bill_id = %s",
            (keep, dup),
        )
        cur.execute(
            f"delete from core.{table} r where r.related_bill_id = %s and exists (select 1 from"
            f" core.{table} x where x.related_bill_id = %s and x.bill_id = r.bill_id{kind})",
            (dup, keep),
        )
        cur.execute(
            f"update core.{table} set related_bill_id = %s where related_bill_id = %s",
            (keep, dup),
        )
    cur.execute(
        "update core.bill_minhash set bill_id = %s where bill_id = %s"
        " and not exists (select 1 from core.bill_minhash where bill_id = %s)",
        (keep, dup, keep),
    )
    cur.execute("delete from core.bill_minhash where bill_id = %s", (dup,))
    # A cached comparison is keyed by its bills' ids: one that names the copy is made again on
    # request. A precomputed fiscal rollup names the kept bill instead.
    cur.execute("delete from core.bill_comparisons where %s::uuid = any(bill_ids)", (dup,))
    replace_bill(cur, dup, keep)


def _vote_identity(chamber: str, voted_on: Any, motion: str, counts: Any) -> tuple[Any, ...]:
    return (
        chamber,
        voted_on,
        " ".join((motion or "").split()).lower(),
        tuple(sorted((counts or {}).items())),
    )


def _votes(cur: Any, keep: str, copies: list[str], term_id: str, out: Counter[str]) -> None:
    """Every copy's votes move to the kept bill and the term. A roll call that two copies of
    one source both hold is kept once, with the lowest source key, as the Open States reader
    keeps it (`openstates.source.carried_votes`); the others are retired and point at it."""
    cur.execute(
        "select v.id::text, v.bill_id::text, v.source_key, coalesce(r.source, ''),"
        " v.chamber_id, v.voted_on, v.motion, v.reported_counts"
        " from core.votes v left join ingest.raw_objects r on r.id = v.raw_object_id"
        " where v.bill_id = any(%s::uuid[]) and v.removed_at is null",
        ([keep, *copies],),
    )
    by: dict[tuple[Any, ...], list[tuple[str, str, str]]] = defaultdict(list)
    for vote_id, bill_id, key, source, chamber, voted_on, motion, counts in cur.fetchall():
        if isinstance(counts, str):
            counts = json.loads(counts)
        by[(source, *_vote_identity(chamber, voted_on, motion, counts))].append(
            (key, vote_id, bill_id)
        )
    for rows in by.values():
        per_bill = Counter(b for _, _, b in rows)
        most = max(per_bill.values())
        rows.sort()
        kept = rows[0][1]
        for _, vote_id, _ in rows[most:]:
            cur.execute(
                "update core.votes set replaced_by = %s where replaced_by = %s", (kept, vote_id)
            )
            cur.execute(
                "update core.votes set removed_at = now(), replaced_by = %s where id = %s",
                (kept, vote_id),
            )
            out["votes_retired"] += 1
    _run(
        cur,
        out,
        "votes_moved",
        "update core.votes set bill_id = %s, session_id = %s where bill_id = any(%s::uuid[])"
        " and (bill_id <> %s or session_id <> %s)",
        (keep, term_id, [keep, *copies], keep, term_id),
    )


def _event_keys(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    """A copy's event key the kept bill already holds is the same event twice: it goes, with
    its events. One a delivery names stays, renamed, so the delivery keeps its event."""
    cur.execute(
        "select d.id from core.event_keys d join core.event_keys k on k.bill_id = %s"
        " and k.type = d.type and k.dedupe_key = d.dedupe_key where d.bill_id = %s",
        (keep, dup),
    )
    twins = [int(r[0]) for r in cur.fetchall()]
    if twins:
        cur.execute("savepoint k316_events")
        try:
            cur.execute("delete from core.bill_events where event_id = any(%s)", (twins,))
            cur.execute("delete from core.event_keys where id = any(%s)", (twins,))
            cur.execute("release savepoint k316_events")
            out["event_keys_dropped"] += len(twins)
        except Exception as e:
            if not _is_foreign_key(e):
                raise
            cur.execute("rollback to savepoint k316_events")
            for event_id in twins:
                cur.execute("savepoint k316_event")
                try:
                    cur.execute("delete from core.bill_events where event_id = %s", (event_id,))
                    cur.execute("delete from core.event_keys where id = %s", (event_id,))
                    cur.execute("release savepoint k316_event")
                    out["event_keys_dropped"] += 1
                except Exception as e2:
                    if not _is_foreign_key(e2):
                        raise
                    cur.execute("rollback to savepoint k316_event")
                    cur.execute(
                        "update core.event_keys set dedupe_key = dedupe_key || ' (merged from '"
                        " || bill_id || ')' where id = %s",
                        (event_id,),
                    )
                    out["event_keys_renamed"] += 1
    _run(
        cur,
        out,
        "event_keys_moved",
        "update core.event_keys set bill_id = %s where bill_id = %s",
        (keep, dup),
    )
    cur.execute("update core.bill_events set bill_id = %s where bill_id = %s", (keep, dup))


def _is_foreign_key(e: Exception) -> bool:
    text = str(e)
    return "23503" in text or "foreign key" in text.lower()


def merge_copy(cur: Any, keep: str, dup: str, out: Counter[str]) -> None:
    """Move one copy's rows onto the kept bill and delete the copy (votes move separately)."""
    _newer_columns(cur, keep, dup, out)
    _actions(cur, keep, dup, out)
    _versions(cur, keep, dup, out)
    cur.execute(
        "delete from core.bill_documents d using core.bill_documents k"
        " where d.bill_id = %s and k.bill_id = %s and k.url = d.url",
        (dup, keep),
    )
    cur.execute("update core.bill_documents set bill_id = %s where bill_id = %s", (keep, dup))
    _sponsors(cur, keep, dup, out)
    _links(cur, keep, dup, out)
    for table in PLAIN_MOVES:
        _run(
            cur,
            out,
            f"{table}_moved",
            f"update core.{table} set bill_id = %s where bill_id = %s",
            (keep, dup),
        )
    _event_keys(cur, keep, dup, out)
    cur.execute("delete from core.bills where id = %s", (dup,))
    out["copies_merged"] += 1


def _foreign_writes(cur: Any) -> dict[str, int]:
    cur.execute(FOREIGN_WRITES)
    return {str(name): int(n) for name, n in cur.fetchall()}


def merge_group(cur: Any, group: list[Any], term_id: str, out: Counter[str]) -> None:
    keep, copies = group[0][0], [r[0] for r in group[1:]]
    before = _foreign_writes(cur)
    _votes(cur, keep, copies, term_id, out)
    for dup in copies:
        merge_copy(cur, keep, dup, out)
    if not group[0][3]:
        cur.execute("update core.bills set session_id = %s where id = %s", (term_id, keep))
        cur.execute(
            "update core.votes set session_id = %s where bill_id = %s and session_id <> %s",
            (term_id, keep, term_id),
        )
        out["bills_moved_to_term"] += 1
    touched = sorted(t for t, n in _foreign_writes(cur).items() if n > before.get(t, 0))
    if touched:
        raise Blocked("would change " + ", ".join(touched))


def _keepers(group: list[Any]) -> list[list[Any]]:
    """The group with each of its bills first in turn, the usual keeper first."""
    return [[group[i], *group[:i], *group[i + 1 :]] for i in range(len(group))]


def move_singles(cur: Any, ids: list[str], term_id: str, out: Counter[str]) -> None:
    """Bills alone in their group, each in a year of the term: each moves to the term with its
    votes, as `merge_group` moves a group of one, in two statements for all of them (K-373)."""
    before = _foreign_writes(cur)
    cur.execute(
        "update core.bills set session_id = %s where id = any(%s::uuid[]) and session_id <> %s",
        (term_id, ids, term_id),
    )
    moved = max(cur.rowcount or 0, 0)
    _run(
        cur,
        out,
        "votes_moved",
        "update core.votes set session_id = %s where bill_id = any(%s::uuid[])"
        " and session_id <> %s",
        (term_id, ids, term_id),
    )
    touched = sorted(t for t, n in _foreign_writes(cur).items() if n > before.get(t, 0))
    if touched:
        raise Blocked("would change " + ", ".join(touched))
    out["bills_moved_to_term"] += moved
    out["groups"] += moved


class _Work:
    """Where each piece of work runs. A real run commits each piece in its own transaction. A
    dry run keeps one transaction that holds the terms and rolls each piece back to a savepoint,
    so the terms are made once, not once per group (K-373). `ensure_term` locks the year rows
    until that transaction ends (decision 0384), so a dry run makes them again after
    `DRY_RUN_HOLD` seconds, and a fast adapter's poll waits at most that long."""

    def __init__(self, conn: Any, cur: Any, jurisdiction_id: str, abbr: str, dry_run: bool):
        self.conn, self.cur, self.dry_run = conn, cur, dry_run
        self.jurisdiction_id, self.abbr = jurisdiction_id, abbr
        self._make_terms()
        if not dry_run:
            conn.commit()  # each stored year under its term, as the Open States runner does

    def _make_terms(self) -> None:
        self.terms = _terms(self.cur, self.jurisdiction_id, self.abbr)
        self.made = time.monotonic()

    def begin(self) -> None:
        if not self.dry_run:
            return
        if time.monotonic() - self.made > DRY_RUN_HOLD:
            self.conn.rollback()
            self._make_terms()
        self.cur.execute("savepoint k373_work")

    def _undo(self) -> None:
        self.cur.execute("rollback to savepoint k373_work")
        self.cur.execute("release savepoint k373_work")

    def done(self) -> None:
        if self.dry_run:
            self._undo()
        else:
            self.conn.commit()

    def failed(self) -> None:
        if self.dry_run:
            self._undo()
        else:
            self.conn.rollback()

    def finish(self) -> None:
        if self.dry_run:
            self.conn.rollback()


def _stopped(e: Exception) -> bool:
    """A merge the app or ml rows stop: the group is tried again or left. Anything else is a
    bug and stops the run."""
    return isinstance(e, Blocked) or _is_foreign_key(e)


def _merge_one(work: _Work, ident: str, group: list[Any]) -> tuple[Counter[str] | None, str]:
    """One group on its own path: its counts, or None and the first reason it was stopped."""
    # The first-year copy is kept, unless app or ml rows point at another copy: then that one
    # is kept, so those rows keep their bill (rule 2).
    reasons: list[str] = []
    for order in _keepers(group):
        work.begin()
        counts: Counter[str] = Counter()
        try:
            merge_group(work.cur, order, work.terms[ident], counts)
        except Exception as e:
            work.failed()
            if not _stopped(e):
                raise
            reasons.append(_reason(e))
            continue
        work.done()
        return counts, ""
    return None, reasons[0]


def _move_in_bulk(
    work: _Work, ident: str, singles: list[tuple[int, list[Any]]], out: Counter[str]
) -> list[tuple[int, list[Any]]]:
    """Move single bills in bulk. When the move is stopped, each half is tried on its own, so
    one blocked bill costs a few statements more, not one group each for the rest. Returns the
    bills stopped alone, for the per-group path to try and report."""
    work.begin()
    counts: Counter[str] = Counter()
    try:
        move_singles(work.cur, [g[0][0] for _, g in singles], work.terms[ident], counts)
    except Exception as e:
        work.failed()
        if not _stopped(e):
            raise
        if len(singles) == 1:
            return singles
        mid = len(singles) // 2
        return _move_in_bulk(work, ident, singles[:mid], out) + _move_in_bulk(
            work, ident, singles[mid:], out
        )
    work.done()
    out.update(counts)
    return []


def _progress(abbr: str, ident: str, done: int, left: int, total: int) -> None:
    rest = total - done - left
    print(
        f"{abbr} {ident}: {done} of {total} groups merged, {left} left, {rest} to go",
        file=sys.stderr,
        flush=True,
    )


def merge_state(
    conn: Any, abbr: str, *, dry_run: bool = False, bulk: bool = True
) -> tuple[Counter[str], list[Left]]:
    """Merge every carried-over bill of one state. Commits the single bills of each term in
    bulk and each other group on its own (rolls them back on a dry run). Returns the counts and
    the groups left in place. `bulk=False` runs every group on its own path, as K-316 did."""
    j = JURISDICTIONS[abbr]
    term = TERMS[abbr]
    types = sorted(term.types)
    out: Counter[str] = Counter()
    left: list[Left] = []
    cur = conn.cursor()
    work = _Work(conn, cur, j.id, abbr, dry_run)
    plan = [(ident, _groups(cur, j.id, term_id, types)) for ident, term_id in work.terms.items()]
    for ident, groups in plan:
        total, done, term_left = len(groups), 0, []
        singles = [(i, g) for i, g in enumerate(groups) if bulk and len(g) == 1]
        rest = [(i, g) for i, g in enumerate(groups) if not (bulk and len(g) == 1)]
        if singles:
            stopped = _move_in_bulk(work, ident, singles, out)
            done += len(singles) - len(stopped)
            rest = sorted(rest + stopped, key=lambda x: x[0])
            _progress(abbr, ident, done, 0, total)
        for n, (i, group) in enumerate(rest, 1):
            counts, reason = _merge_one(work, ident, group)
            if counts is None:
                term_left.append((i, Left(abbr, group[0][4], [r[0] for r in group], reason)))
                out["groups_left"] += 1
            else:
                out.update(counts)
                out["groups"] += 1
                done += 1
            if n % PROGRESS_EVERY == 0:
                _progress(abbr, ident, done, len(term_left), total)
        left.extend(g for _, g in sorted(term_left, key=lambda x: x[0]))
        _progress(abbr, ident, done, len(term_left), total)
    work.finish()
    if not dry_run:
        save_cursor(
            conn,
            MERGED,
            j.id,
            Cursor({"merged_at": datetime.now(UTC).isoformat(), "groups_left": len(left)}),
        )
        conn.commit()
    return out, left


def carryover_merged(conn: Any, jurisdiction_id: str) -> bool:
    """The merge has run for the state (decision 0389)."""
    return bool(load_cursor(conn, MERGED, jurisdiction_id).value.get("merged_at"))


def _reason(e: Exception) -> str:
    text = " ".join(str(e).split())
    for marker in ('on table "',):
        at = text.rfind(marker)
        if at >= 0 and "foreign key" in text.lower():
            name = text[at + len(marker) :].split('"')[0].strip("\\")
            return f"a row in {name} points at it"
    return text[:200]


def main(argv: list[str]) -> int:
    from kestrel_ingest.db import connect

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.merge_carryover")
    parser.add_argument("--state", action="append", choices=sorted(TERMS), required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        for abbr in args.state:
            counts, left = merge_state(conn, abbr, dry_run=args.dry_run)
            head = "dry run, rolled back: " if args.dry_run else ""
            print(f"{head}{abbr}: {dict(sorted(counts.items()))}")
            for g in left:
                print(f"  left {g.state} {g.bill} {' '.join(g.ids)}: {g.reason}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
