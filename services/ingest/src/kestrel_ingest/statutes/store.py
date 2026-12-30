"""The normalizer for statutes: the only writer of core.statutes, core.statute_nodes,
core.statute_bill_links, core.statute_references, and core.statute_activity (rule 2; K-168 and
K-561, decisions 0599 and 0602).

* A node (title, subtitle, part, chapter, section, ...) is keyed by jurisdiction and cite. Its
  heading, parent, place, depth, and source stamp are updated only when one of them changed.
  section_count is filled after a walk by refresh_section_counts, and child_count (the live
  direct children) by refresh_child_counts at every load's finish (K-709).
* A statute row is one section's text on one as-of date. `sha256` covers the title, body,
  history, and notes as canonical JSON, never the file's bytes, so a reformatted file with the
  same law writes nothing (rule 4). A new hash adds a row dated today in the jurisdiction's zone;
  a second change on the same day replaces that day's row.
* Links are rebuilt from core.bill_version_sections as a set: missing rows are added and stale
  ones deleted, so a run with no change writes nothing.
* Cross-references are parsed from each section's newest text and rebuilt as a set.
* Activity rolls each link up to every ancestor, counting one bill once per node and session.

Statutes write no core.bill_events: events belong to bills (decision 0071).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from typing import Any, Literal, Protocol

from kestrel_ingest.backfill.runs import sqlstate
from kestrel_ingest.follow_events import record_law_changes
from kestrel_ingest.statutes.us_links import links_in
from kestrel_ingest.statutes.wa_rcw import Section

Outcome = Literal["added", "changed", "unchanged"]


class StatuteNode(Protocol):
    """A node the store can write: both the RCW and U.S. Code parsers make one."""

    @property
    def level(self) -> str: ...

    @property
    def cite(self) -> str: ...

    @property
    def parent_cite(self) -> str | None: ...

    @property
    def sort_key(self) -> str: ...

    @property
    def official_url(self) -> str: ...


RCW_CITE = r"\d+[A-Z]?\.\d+[A-Z]?\.\d+[0-9A-Za-z]*"
RCW_CHAPTER = r"\d+[A-Z]?\.\d+[A-Z]?"
US_SECTION = r"\d+[0-9A-Za-z-]*"
US_TITLE = r"\d+[0-9A-Za-z]*"

US = "ocd-jurisdiction/country:us/government"
WA = "ocd-jurisdiction/country:us/state:wa/government"

# The cites each jurisdiction's own law uses, and the canonical cite Kestrel stores for them.
# A later state adds its pattern here when its code loader lands; the references, like the
# sections, are written only by this module (rule 2).
_REFERENCES: dict[str, tuple[tuple[re.Pattern[str], str], ...]] = {
    WA: (
        (re.compile(rf"\bRCW\s+({RCW_CITE})\b"), "RCW {0}"),
        (re.compile(rf"\bchapter\s+({RCW_CHAPTER})\s+RCW\b", re.I), "RCW {0}"),
    ),
    US: (
        (
            re.compile(rf"\b({US_TITLE})\s+U\.?\s*S\.?\s*C\.?\s*(?:§{{1,2}}\s*)?({US_SECTION})\b"),
            "{0} U.S.C. {1}",
        ),
        (
            re.compile(rf"\bsections?\s+({US_SECTION})\s+of\s+title\s+({US_TITLE})\b", re.I),
            "{1} U.S.C. {0}",
        ),
    ),
}


def references_for(jurisdiction_id: str, text: str) -> set[str]:
    """The canonical cites a section's text names, for a jurisdiction whose pattern is known."""
    from kestrel_ingest.statutes.states import registry

    for code in registry().values():
        if code.jurisdiction_id == jurisdiction_id:
            return code.reference_cites(text)
    found: set[str] = set()
    for pattern, form in _REFERENCES.get(jurisdiction_id, ()):
        for match in pattern.finditer(text):
            found.add(form.format(*match.groups()))
    return found


def content_hash(s: Section) -> bytes:
    canon = {"title": s.title, "body": s.body, "history": s.history, "notes": s.notes}
    return hashlib.sha256(
        json.dumps(canon, sort_keys=True, separators=(",", ":")).encode()
    ).digest()


def node_stamp(conn: Any, jurisdiction_id: str, cite: str) -> str | None:
    cur = conn.cursor()
    cur.execute(
        "select source_stamp from core.statute_nodes where jurisdiction_id = %s and cite = %s",
        (jurisdiction_id, cite),
    )
    row = cur.fetchone()
    return row[0] if row else None


def stamps(conn: Any, jurisdiction_id: str) -> dict[str, str | None]:
    """Every stored node's source stamp, by cite: one read per run."""
    cur = conn.cursor()
    cur.execute(
        "select cite, source_stamp from core.statute_nodes where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    return {r[0]: r[1] for r in cur.fetchall()}


def parents(conn: Any, jurisdiction_id: str) -> dict[str, str | None]:
    """Every stored node's parent, by cite: one read per run, for a walk's removal pass."""
    cur = conn.cursor()
    cur.execute(
        "select cite, parent_cite from core.statute_nodes where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    return {r[0]: r[1] for r in cur.fetchall()}


def last_clean_rcw_publish_date(conn: Any) -> int | None:
    """The RCW currency date (yyyymmdd) the newest complete, error-free RCW walk saw, from the
    run log: the weekly run skips its walk when Washington has published nothing since."""
    cur = conn.cursor()
    cur.execute(
        "select (counts->>'rcw_published')::int from ingest.runs"
        " where adapter = 'wa-rcw' and status = 'succeeded'"
        "   and counts->>'walk_complete' = '1' and counts ? 'rcw_published'"
        " order by started_at desc limit 1"
    )
    row = cur.fetchone()
    return int(row[0]) if row and row[0] else None


def upsert_node(
    conn: Any,
    jurisdiction_id: str,
    node: StatuteNode,
    heading: str | None,
    source_url: str,
    stamp: str | None,
    run_id: int,
    depth: int = 0,
) -> Outcome:
    """Write a node if it is new or its heading, parent, place, depth, or stamp changed. A node
    the source lists again is no longer removed. section_count is filled after the walk by
    refresh_section_counts, so an unchanged node keeps it."""
    cur = conn.cursor()
    cur.execute(
        "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
        " heading, source_url, official_url, source_stamp, last_run_id, depth)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (jurisdiction_id, cite) do update set"
        "  level = excluded.level, parent_cite = excluded.parent_cite,"
        "  sort_key = excluded.sort_key, heading = excluded.heading,"
        "  source_url = excluded.source_url, official_url = excluded.official_url,"
        "  source_stamp = excluded.source_stamp, last_run_id = excluded.last_run_id,"
        "  depth = excluded.depth, removed_at = null, changed_at = now()"
        " where (statute_nodes.level, statute_nodes.parent_cite, statute_nodes.sort_key,"
        "        statute_nodes.heading, statute_nodes.source_url, statute_nodes.source_stamp,"
        "        statute_nodes.depth, statute_nodes.removed_at)"
        "   is distinct from (excluded.level, excluded.parent_cite, excluded.sort_key,"
        "        excluded.heading, excluded.source_url, excluded.source_stamp,"
        "        excluded.depth, null::timestamptz)"
        " returning (xmax = 0)",
        (
            jurisdiction_id,
            node.cite,
            node.level,
            node.parent_cite,
            node.sort_key,
            heading,
            source_url,
            node.official_url,
            stamp,
            run_id,
            depth,
        ),
    )
    row = cur.fetchone()
    if row is None:
        return "unchanged"
    return "added" if row[0] else "changed"


def upsert_nodes_batch(
    conn: Any,
    jurisdiction_id: str,
    items: Sequence[tuple[StatuteNode, str | None, str, str | None, int]],
    run_id: int,
    chunk_size: int = 500,
) -> dict[Outcome, int]:
    """Write a batch of nodes in chunked multi-row statements, preserving exact added/changed/
    unchanged counts and `is distinct from` semantics."""
    counts: dict[Outcome, int] = {"added": 0, "changed": 0, "unchanged": 0}
    if not items:
        return counts
    # Keep the last entry per cite so one statement never updates the same row twice.
    deduped = list(
        {
            node.cite: (node, heading, url, stamp, depth)
            for node, heading, url, stamp, depth in items
        }.values()
    )
    cur = conn.cursor()
    for start in range(0, len(deduped), chunk_size):
        chunk = deduped[start : start + chunk_size]
        values = ",".join(["(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"] * len(chunk))
        params: list[Any] = []
        for node, heading, source_url, stamp, depth in chunk:
            params.extend(
                [
                    jurisdiction_id,
                    node.cite,
                    node.level,
                    node.parent_cite,
                    node.sort_key,
                    heading,
                    source_url,
                    node.official_url,
                    stamp,
                    run_id,
                    depth,
                ]
            )
        cur.execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
            " heading, source_url, official_url, source_stamp, last_run_id, depth)"
            f" values {values}"
            " on conflict (jurisdiction_id, cite) do update set"
            "  level = excluded.level, parent_cite = excluded.parent_cite,"
            "  sort_key = excluded.sort_key, heading = excluded.heading,"
            "  source_url = excluded.source_url, official_url = excluded.official_url,"
            "  source_stamp = excluded.source_stamp, last_run_id = excluded.last_run_id,"
            "  depth = excluded.depth, removed_at = null, changed_at = now()"
            " where (statute_nodes.level, statute_nodes.parent_cite, statute_nodes.sort_key,"
            "        statute_nodes.heading, statute_nodes.source_url, statute_nodes.source_stamp,"
            "        statute_nodes.depth, statute_nodes.removed_at)"
            "   is distinct from (excluded.level, excluded.parent_cite, excluded.sort_key,"
            "        excluded.heading, excluded.source_url, excluded.source_stamp,"
            "        excluded.depth, null::timestamptz)"
            " returning (xmax = 0)",
            params,
        )
        rows = cur.fetchall()
        added = sum(1 for r in rows if r[0])
        changed = len(rows) - added
        counts["added"] += added
        counts["changed"] += changed
        counts["unchanged"] += len(chunk) - len(rows)
    return counts


def record_statute(
    conn: Any,
    jurisdiction_id: str,
    section: Section,
    url: str,
    raw_object_id: int | None,
    run_id: int,
) -> Outcome:
    """Store one section's text if its hash differs from the newest stored row."""
    digest = content_hash(section)
    cur = conn.cursor()
    cur.execute(
        "select sha256 from core.statutes where jurisdiction_id = %s and cite = %s"
        " order by as_of desc limit 1",
        (jurisdiction_id, section.cite),
    )
    row = cur.fetchone()
    if row is not None and bytes(row[0]) == digest:
        return "unchanged"
    cur.execute(
        "insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256,"
        " history, notes, raw_object_id, last_run_id)"
        " select %s, %s, %s, %s, (now() at time zone j.timezone)::date, %s, %s, %s, %s, %s, %s"
        "   from core.jurisdictions j where j.id = %s"
        " on conflict (jurisdiction_id, cite, as_of) do update set"
        "  title = excluded.title, body = excluded.body, url = excluded.url,"
        "  sha256 = excluded.sha256, history = excluded.history, notes = excluded.notes,"
        "  raw_object_id = excluded.raw_object_id, last_run_id = excluded.last_run_id",
        (
            jurisdiction_id,
            section.cite,
            section.title,
            section.body,
            url,
            digest,
            section.history,
            section.notes,
            raw_object_id,
            run_id,
            jurisdiction_id,
        ),
    )
    if row is None:
        return "added"
    record_law_changes(cur, jurisdiction_id, [section.cite], run_id)
    return "changed"


def record_statutes_batch(
    conn: Any,
    jurisdiction_id: str,
    items: Sequence[tuple[Section, str, int | None]],
    run_id: int,
    chunk_size: int = 250,
) -> tuple[dict[Outcome, int], set[str]]:
    """Store a batch of sections whose content hash differs from their newest stored row.
    Preloads existing hashes in one query per chunk and skips unchanged sections in memory
    (rule 4). Returns `(counts, touched_cites)`."""
    counts: dict[Outcome, int] = {"added": 0, "changed": 0, "unchanged": 0}
    touched: set[str] = set()
    if not items:
        return counts, touched
    deduped = list(
        {section.cite: (section, url, raw_id) for section, url, raw_id in items}.values()
    )
    digests = [(section, url, raw_id, content_hash(section)) for section, url, raw_id in deduped]
    cur = conn.cursor()
    existing: dict[str, bytes] = {}
    all_cites = [section.cite for section, _, _, _ in digests]
    for start in range(0, len(all_cites), 2000):
        cur.execute(
            "select distinct on (cite) cite, sha256 from core.statutes"
            " where jurisdiction_id = %s and cite = any(%s)"
            " order by cite, as_of desc",
            (jurisdiction_id, all_cites[start : start + 2000]),
        )
        for cite, sha in cur.fetchall():
            existing[cite] = bytes(sha)

    to_write: list[tuple[Section, str, int | None, bytes]] = []
    for section, url, raw_id, digest in digests:
        prev = existing.get(section.cite)
        if prev is not None and prev == digest:
            counts["unchanged"] += 1
            continue
        if prev is None:
            counts["added"] += 1
        else:
            counts["changed"] += 1
        touched.add(section.cite)
        to_write.append((section, url, raw_id, digest))

    if not to_write:
        return counts, touched

    cur.execute(
        "select (now() at time zone timezone)::date from core.jurisdictions where id = %s",
        (jurisdiction_id,),
    )
    row = cur.fetchone()
    if row is None:
        return counts, touched
    as_of = row[0]

    for start in range(0, len(to_write), chunk_size):
        chunk = to_write[start : start + chunk_size]
        values = ",".join(["(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"] * len(chunk))
        params: list[Any] = []
        for section, url, raw_id, digest in chunk:
            params.extend(
                [
                    jurisdiction_id,
                    section.cite,
                    section.title,
                    section.body,
                    as_of,
                    url,
                    digest,
                    section.history,
                    section.notes,
                    raw_id,
                    run_id,
                ]
            )
        cur.execute(
            "insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256,"
            " history, notes, raw_object_id, last_run_id)"
            f" values {values}"
            " on conflict (jurisdiction_id, cite, as_of) do update set"
            "  title = excluded.title, body = excluded.body, url = excluded.url,"
            "  sha256 = excluded.sha256, history = excluded.history, notes = excluded.notes,"
            "  raw_object_id = excluded.raw_object_id, last_run_id = excluded.last_run_id",
            params,
        )
    record_law_changes(cur, jurisdiction_id, sorted(touched & existing.keys()), run_id)
    return counts, touched


def mark_removed(conn: Any, jurisdiction_id: str, seen: set[str]) -> int:
    """Nodes the source no longer lists, after a complete read: removed_at is set once."""
    cur = conn.cursor()
    cur.execute(
        "update core.statute_nodes set removed_at = now(), changed_at = now()"
        " where jurisdiction_id = %s and removed_at is null and not (cite = any(%s))",
        (jurisdiction_id, sorted(seen)),
    )
    return int(cur.rowcount or 0)


def refresh_section_counts(conn: Any, jurisdiction_id: str) -> int:
    """Give every non-section node the number of sections beneath it, after a walk. The tree
    map sizes its blocks from this without a heavy query (rule 25); unchanged counts write
    nothing."""
    cur = conn.cursor()
    cur.execute(
        "with recursive up as ("
        "  select n.parent_cite as node_cite, n.cite as section_cite"
        "    from core.statute_nodes n"
        "   where n.jurisdiction_id = %s and n.level = 'section' and n.parent_cite is not null"
        "  union"
        "  select p.parent_cite, u.section_cite"
        "    from up u"
        "    join core.statute_nodes p"
        "      on p.jurisdiction_id = %s and p.cite = u.node_cite"
        "   where p.parent_cite is not null"
        "), counts as ("
        "  select node_cite, count(distinct section_cite)::int as n"
        "    from up group by node_cite"
        "), wanted as ("
        "  select n.cite, coalesce(c.n, 0)::int as n"
        "    from core.statute_nodes n"
        "    left join counts c on c.node_cite = n.cite"
        "   where n.jurisdiction_id = %s and n.level <> 'section'"
        ") update core.statute_nodes n"
        "     set section_count = w.n, changed_at = now()"
        "    from wanted w"
        "   where n.jurisdiction_id = %s and n.cite = w.cite"
        "     and n.section_count is distinct from w.n",
        (jurisdiction_id, jurisdiction_id, jurisdiction_id, jurisdiction_id),
    )
    return int(cur.rowcount or 0)


def refresh_child_counts(conn: Any, jurisdiction_id: str) -> int:
    """Give every node of one code the number of its direct children that are not removed, in
    one set-based statement, after a load (K-709, decision 0690). The law pages read it instead
    of counting each listed node's children on open (rule 25). Only counts that differ are
    written, so a load with no change writes nothing. changed_at stays put: a count is derived
    from the tree, not content the source changed (rule 4)."""
    # Each node counts its own children through statute_nodes_children (K-721), so the work is
    # linear in the code's size whatever the statistics say. A per-parent aggregate joined back
    # to the nodes ran again for every node when the statistics predated a code's first load
    # (Illinois, 36,718 nodes: past the 15-minute finish timeout twice).
    cur = conn.cursor()
    cur.execute(
        "with counted as ("
        "  select m.id, ("
        "    select count(*) from core.statute_nodes c"
        "     where c.jurisdiction_id = m.jurisdiction_id and c.parent_cite = m.cite"
        "       and c.removed_at is null"
        "  )::int as n"
        "    from core.statute_nodes m"
        "   where m.jurisdiction_id = %s"
        ") update core.statute_nodes n"
        "     set child_count = k.n"
        "    from counted k"
        "   where n.id = k.id and n.child_count <> k.n",
        (jurisdiction_id,),
    )
    return int(cur.rowcount or 0)


def refresh_link_ancestors(conn: Any, jurisdiction_id: str) -> dict[str, int]:
    """Store each link's ancestor cites, from its parent up to its root, in one set-based
    statement per jurisdiction (K-756, decision 0720). A structural page then reads the links
    under it with `ancestors @> array[cite]` instead of walking its subtree (rule 25).

    Only live nodes count and the chain stops at the first removed one, so the array holds
    exactly the nodes a walk from a live ancestor would reach. A link whose cite is not a stored
    node, or whose path to the root is broken, gets `'{}'`; its part still finds it through the
    cite's text prefix. A load with no change writes nothing: only arrays that differ are set,
    and ancestors are derived from the tree, not source content, so `changed_at` does not move
    (rule 4)."""
    cur = conn.cursor()
    cur.execute(
        "with recursive linked as ("
        "  select distinct cite from core.statute_bill_links"
        "   where jurisdiction_id = %s"
        "), chain as ("
        "  select n.cite, p.parent_cite as next, array[p.cite] as ancestors"
        "    from linked l"
        "    join core.statute_nodes n on n.jurisdiction_id = %s and n.cite = l.cite"
        "    join core.statute_nodes p"
        "      on p.jurisdiction_id = %s and p.cite = n.parent_cite"
        "   where n.removed_at is null and p.removed_at is null"
        "  union all"
        "  select c.cite, p.parent_cite, c.ancestors || p.cite"
        "    from chain c"
        "    join core.statute_nodes p"
        "      on p.jurisdiction_id = %s and p.cite = c.next"
        "   where c.next is not null and p.removed_at is null"
        "     and not (p.cite = any(c.ancestors))"
        "), chains as ("
        "  select distinct on (cite) cite, ancestors"
        "    from chain order by cite, cardinality(ancestors) desc"
        "), wanted as ("
        "  select l.id, coalesce(c.ancestors, '{}'::text[]) as ancestors"
        "    from core.statute_bill_links l"
        "    left join chains c on c.cite = l.cite"
        "   where l.jurisdiction_id = %s"
        ") update core.statute_bill_links l"
        "     set ancestors = w.ancestors"
        "    from wanted w"
        "   where l.id = w.id and l.ancestors is distinct from w.ancestors",
        (jurisdiction_id, jurisdiction_id, jurisdiction_id, jurisdiction_id, jurisdiction_id),
    )
    return {"link_ancestors_changed": int(cur.rowcount or 0)}


# A structural part whose stored ancestors name at least this many links has its bills stored
# in core.statute_part_bills (K-780, decision 0736). Below it the page's live count reads at most
# this many ancestor links plus the cite's prefix range: about 60 ms at the 1.24 s that 108,696
# links took for Cal. Gov. Code. Only parts over it are stored, which bounds the table: a
# jurisdiction has at most (links x tree depth) / threshold such parts.
PART_BILLS_MIN_LINKS = 5000


def refresh_part_bills(
    conn: Any, jurisdiction_id: str, *, min_links: int = PART_BILLS_MIN_LINKS
) -> dict[str, int]:
    """Store each large structural part's bills, one row per (part, bill), in one statement per
    jurisdiction (K-780, decision 0736). The law page counts and lists a stored part's bills from
    these rows instead of counting every link under it on each request (rule 25).

    A part is a cite that at least `min_links` links name among their stored ancestors, except a
    code's only live root, which the page reads as the whole code (decision 0721). Its bills are
    exactly the links the page's live form reads for a filled code: those that name the part
    among their ancestors, plus those whose cite is the part's or extends it after a full stop or a
    space (the text prefix that finds an unstored cite). The prefix is read as the same byte
    ranges as the page's `leafLinks` on `statute_bill_links_cite_prefix`; a cite with a LIKE
    metacharacter keeps the LIKE form, as the page does. Removed bills stay in; the page joins
    core.bills and leaves them out.

    It reads the ancestors `refresh_link_ancestors` just wrote, so call it after that, in the same
    transaction. Only rows that differ are written: a rebuild with no change inserts and deletes
    nothing (rule 4). A part that drops under the threshold loses its rows and the page reads its
    links live, which is right for any part."""
    j = jurisdiction_id
    cur = conn.cursor()
    cur.execute(
        "with roots as ("
        "  select cite from core.statute_nodes"
        "   where jurisdiction_id = %s and parent_cite is null and removed_at is null"
        "), parts as ("
        "  select a.cite"
        "    from core.statute_bill_links l"
        "    cross join lateral unnest(l.ancestors) as a(cite)"
        "   where l.jurisdiction_id = %s and l.ancestors <> '{}'"
        "   group by a.cite"
        "  having count(*) >= %s"
        "), kept as ("
        "  select p.cite from parts p"
        "   where not (p.cite in (select cite from roots)"
        "              and (select count(*) from roots) = 1)"
        "), wanted as ("
        "  select a.cite, l.bill_id"
        "    from core.statute_bill_links l"
        "    cross join lateral unnest(l.ancestors) as a(cite)"
        "   where l.jurisdiction_id = %s and a.cite in (select cite from kept)"
        "  union"
        "  select k.cite, l.bill_id"
        "    from kept k"
        "    join core.statute_bill_links l"
        "      on l.jurisdiction_id = %s and l.cite = k.cite"
        "  union"
        "  select k.cite, l.bill_id"
        "    from kept k"
        "    join core.statute_bill_links l"
        "      on l.jurisdiction_id = %s"
        "     and ((l.cite ~>=~ (k.cite || '.') and l.cite ~<~ (k.cite || '/'))"
        "          or (l.cite ~>=~ (k.cite || ' ') and l.cite ~<~ (k.cite || '!')))"
        "   where k.cite !~ '[%%_\\\\]'"
        "  union"
        "  select k.cite, l.bill_id"
        "    from kept k"
        "    join core.statute_bill_links l"
        "      on l.jurisdiction_id = %s"
        "     and (l.cite like k.cite || '.%%' or l.cite like k.cite || ' %%')"
        "   where k.cite ~ '[%%_\\\\]'"
        "), gone as ("
        "  delete from core.statute_part_bills s"
        "   where s.jurisdiction_id = %s and not exists ("
        "     select from wanted w where w.cite = s.cite and w.bill_id = s.bill_id)"
        "  returning 1"
        "), added as ("
        "  insert into core.statute_part_bills (jurisdiction_id, cite, bill_id)"
        "  select %s, w.cite, w.bill_id from wanted w"
        "  on conflict (jurisdiction_id, cite, bill_id) do nothing"
        "  returning 1"
        ") select (select count(*) from added)::int, (select count(*) from gone)::int",
        (j, j, min_links, j, j, j, j, j, j),
    )
    got = cur.fetchall()
    added, deleted = got[0] if got else (0, 0)
    return {"part_bills_added": int(added), "part_bills_deleted": int(deleted)}


def write_statute_code(
    conn: Any,
    *,
    abbr: str,
    jurisdiction_id: str,
    name: str,
    short: str,
    prefix: str,
    slug_prefix: str,
    source: str,
    time_zone: str,
    home_url: str,
) -> int:
    """Upsert one core.statute_codes row after a load finishes (K-652, decision 0662).

    The section count is read from the stored nodes, so the web hub never counts them on open
    (rule 25). loaded_at is the load's finish time; the row is a listing, not a content record,
    so it moves on every clean finish. Returns the stored count.
    """
    cur = conn.cursor()
    cur.execute(
        "select count(*) from core.statute_nodes"
        " where jurisdiction_id = %s and level = 'section' and removed_at is null",
        (jurisdiction_id,),
    )
    section_count = int(cur.fetchone()[0])
    if section_count == 0:
        # A code with no stored sections is not listed: its page would be empty (K-680).
        return 0
    cur.execute(
        "insert into core.statute_codes (abbr, jurisdiction_id, name, short, prefix, source,"
        " time_zone, home_url, slug_prefix, section_count, loaded_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())"
        " on conflict (abbr) do update set"
        "  jurisdiction_id = excluded.jurisdiction_id, name = excluded.name,"
        "  short = excluded.short, prefix = excluded.prefix, source = excluded.source,"
        "  time_zone = excluded.time_zone, home_url = excluded.home_url,"
        "  slug_prefix = excluded.slug_prefix, section_count = excluded.section_count,"
        "  loaded_at = now()",
        (
            abbr,
            jurisdiction_id,
            name,
            short,
            prefix,
            source,
            time_zone,
            home_url,
            slug_prefix,
            section_count,
        ),
    )
    return section_count


def write_state_code(conn: Any, code: Any) -> int:
    """Write a registered state adapter's code row: its abbreviation is its page prefix."""
    return write_statute_code(
        conn,
        abbr=code.abbr,
        jurisdiction_id=code.jurisdiction_id,
        name=code.name,
        short=code.short,
        prefix=code.prefixes[0],
        slug_prefix=code.abbr.upper(),
        source=code.source,
        time_zone=code.time_zone,
        home_url=code.home_url,
    )


def cites_absent(conn: Any, jurisdiction_id: str) -> int:
    """How many sections the code's own text cites that Kestrel does not hold. Repealed law leaves
    some in every state; a reader that skips live sections leaves many, and says nothing else
    (K-1215)."""
    cur = conn.cursor()
    cur.execute(
        "select count(*) from (select distinct to_cite from core.statute_references"
        " where jurisdiction_id = %s and to_jurisdiction_id = %s) r"
        " where not exists (select 1 from core.statute_nodes n"
        " where n.jurisdiction_id = %s and n.cite = r.to_cite and n.removed_at is null)",
        (jurisdiction_id, jurisdiction_id, jurisdiction_id),
    )
    return int(cur.fetchone()[0])


def refresh_references(
    conn: Any,
    jurisdiction_id: str,
    cites: Iterable[str] | None = None,
    *,
    finder: Any = None,
) -> dict[str, int]:
    """Rebuild the cross-references from each section's newest stored text. When `cites` is given,
    only those sections are scanned and diffed; when None, every section in the jurisdiction is
    checked. A run with no change writes nothing: the table is a set difference, not a truncate
    and reload. `finder` is a state adapter's reference parser; the two built-in codes use the
    patterns in `_REFERENCES`."""
    cur = conn.cursor()
    if cites is not None:
        cite_list = sorted(set(cites))
        if not cite_list:
            return {"references_added": 0, "references_deleted": 0}
        rows: list[tuple[str, str | None]] = []
        existing: set[tuple[str, str]] = set()
        for start in range(0, len(cite_list), 2000):
            batch = cite_list[start : start + 2000]
            cur.execute(
                "select distinct on (cite) cite, body from core.statutes"
                " where jurisdiction_id = %s and cite = any(%s) order by cite, as_of desc",
                (jurisdiction_id, batch),
            )
            rows.extend(cur.fetchall())
            cur.execute(
                "select from_cite, to_cite from core.statute_references"
                " where jurisdiction_id = %s and from_cite = any(%s)",
                (jurisdiction_id, batch),
            )
            existing.update((r[0], r[1]) for r in cur.fetchall())
    else:
        cur.execute(
            "select distinct on (cite) cite, body from core.statutes"
            " where jurisdiction_id = %s order by cite, as_of desc",
            (jurisdiction_id,),
        )
        rows = cur.fetchall()
        cur.execute(
            "select from_cite, to_cite from core.statute_references where jurisdiction_id = %s",
            (jurisdiction_id,),
        )
        existing = {(r[0], r[1]) for r in cur.fetchall()}

    wanted: set[tuple[str, str]] = set()
    parse = finder or (lambda text: references_for(jurisdiction_id, text))
    for cite, body in rows:
        for to_cite in parse(body or ""):
            if to_cite != cite:
                wanted.add((cite, to_cite))
    stale = sorted(existing - wanted)
    new = sorted(wanted - existing)
    if stale:
        cur.execute(
            "delete from core.statute_references"
            " where jurisdiction_id = %s and (from_cite, to_cite) in"
            "   (select * from unnest(%s::text[], %s::text[]))",
            (jurisdiction_id, [s[0] for s in stale], [s[1] for s in stale]),
        )
    for start in range(0, len(new), 500):
        chunk = new[start : start + 500]
        values = ",".join(["(%s, %s, %s, %s, 'cites')"] * len(chunk))
        params: list[Any] = []
        for from_cite, to_cite in chunk:
            params.extend([jurisdiction_id, from_cite, to_cite, jurisdiction_id])
        cur.execute(
            "insert into core.statute_references"
            " (jurisdiction_id, from_cite, to_cite, to_jurisdiction_id, kind)"
            f" values {values}"
            " on conflict (jurisdiction_id, from_cite, to_cite) do nothing",
            params,
        )
    return {"references_added": len(new), "references_deleted": len(stale)}


def refresh_code_bills(conn: Any, jurisdiction_id: str) -> dict[str, int]:
    """Bring core.statute_code_bills in line with the links: one row per bill that changes the
    jurisdiction's code, for the code page's list and count (K-694, rule 25)."""
    cur = conn.cursor()
    cur.execute(
        "delete from core.statute_code_bills c"
        " where c.jurisdiction_id = %s and not exists ("
        "   select from core.statute_bill_links l"
        "    where l.bill_id = c.bill_id and l.jurisdiction_id = c.jurisdiction_id)",
        (jurisdiction_id,),
    )
    deleted = int(cur.rowcount or 0)
    cur.execute(
        "insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id)"
        " select distinct l.jurisdiction_id, l.bill_id, b.session_id"
        "   from core.statute_bill_links l"
        "   join core.bills b on b.id = l.bill_id"
        "  where l.jurisdiction_id = %s"
        " on conflict (jurisdiction_id, bill_id) do nothing",
        (jurisdiction_id,),
    )
    return {"code_bills_added": int(cur.rowcount or 0), "code_bills_deleted": deleted}


def refresh_activity(conn: Any, jurisdiction_id: str) -> dict[str, int]:
    """Roll the links for one jurisdiction up to every stored node and session. A link to a
    chapter counts for the chapter and all its ancestors; one bill stays one bill at each node
    however many sections of it change that node. Unchanged rows write nothing."""
    cur = conn.cursor()
    cur.execute(
        "with recursive nodes as ("
        "  select cite, parent_cite from core.statute_nodes where jurisdiction_id = %s"
        "), actors as ("
        "  select n.cite, b.session_id, l.bill_id, l.section_id, b.last_action_on"
        "    from core.statute_bill_links l"
        "    join core.bills b on b.id = l.bill_id"
        "    join nodes n on n.cite = l.cite"
        "   where l.jurisdiction_id = %s"
        "), expanded as ("
        "  select cite as node_cite, session_id, bill_id, section_id, last_action_on from actors"
        "  union"
        "  select n.parent_cite, e.session_id, e.bill_id, e.section_id, e.last_action_on"
        "    from expanded e"
        "    join nodes n on n.cite = e.node_cite"
        "   where n.parent_cite is not null"
        ") select node_cite, session_id, count(distinct bill_id)::int,"
        "         count(distinct section_id)::int, max(last_action_on)"
        "    from expanded group by node_cite, session_id",
        (jurisdiction_id, jurisdiction_id),
    )
    wanted = {(r[0], str(r[1])): (int(r[2]), int(r[3]), r[4]) for r in cur.fetchall()}
    cur.execute(
        "select cite, session_id, bills, sections, last_action_on"
        " from core.statute_activity where jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    existing = {(r[0], str(r[1])): (int(r[2]), int(r[3]), r[4]) for r in cur.fetchall()}
    stale = sorted(set(existing) - set(wanted))
    if stale:
        cur.execute(
            "delete from core.statute_activity"
            " where jurisdiction_id = %s and (cite, session_id) in"
            "   (select * from unnest(%s::text[], %s::uuid[]))",
            (jurisdiction_id, [s[0] for s in stale], [s[1] for s in stale]),
        )
    to_upsert: list[tuple[str, str, int, int, Any]] = []
    added = changed = 0
    for key, value in wanted.items():
        if existing.get(key) == value:
            continue
        cite, session_id = key
        bills, sections, last_action_on = value
        to_upsert.append((cite, session_id, bills, sections, last_action_on))
        if key in existing:
            changed += 1
        else:
            added += 1
    for start in range(0, len(to_upsert), 500):
        chunk = to_upsert[start : start + 500]
        values = ",".join(["(%s, %s, %s, %s, %s, %s)"] * len(chunk))
        params: list[Any] = []
        for cite, session_id, bills, sections, last_action_on in chunk:
            params.extend([jurisdiction_id, cite, session_id, bills, sections, last_action_on])
        cur.execute(
            "insert into core.statute_activity"
            " (jurisdiction_id, cite, session_id, bills, sections, last_action_on)"
            f" values {values}"
            " on conflict (jurisdiction_id, cite, session_id) do update set"
            "  bills = excluded.bills, sections = excluded.sections,"
            "  last_action_on = excluded.last_action_on, computed_at = now()",
            params,
        )
    return {
        "activity_added": added,
        "activity_changed": changed,
        "activity_deleted": len(stale),
        # The code page's bill list is rebuilt with the rollup, from the same links (K-694).
        **refresh_code_bills(conn, jurisdiction_id),
    }


def statute_jurisdictions(conn: Any) -> list[str]:
    """The jurisdictions with stored code or links, for the daily rebuild."""
    cur = conn.cursor()
    cur.execute(
        "select jurisdiction_id from core.statute_nodes"
        " union select jurisdiction_id from core.statute_bill_links"
        " union select jurisdiction_id from core.statutes order by 1"
    )
    return [r[0] for r in cur.fetchall()]


# The links each Washington bill section implies. Amendatory sections carry amends_cite (K-17);
# a repealing section names its statutes on its first line ("The following acts or parts of acts
# are each repealed: (1) RCW 49.46.005 (...) and 2010 c 1 s 2; (2) ..."), and may run on to
# later lines; a recodifying section names them on its first line; a new section names the
# chapter it is added to ("A new section is added to chapter 49.46 RCW to read as follows:").
_WANTED = rf"""
with s as (
  select s.id as section_id, s.version_id, v.bill_id, b.jurisdiction_id, s.change_kind,
         s.amends_cite, s.body, split_part(s.body, E'\n', 1) as first_line
    from core.bill_version_sections s
    join core.bill_versions v on v.id = s.version_id and v.removed_at is null
    join core.bills b on b.id = v.bill_id
   where b.jurisdiction_id = %s
     and s.change_kind in ('amend', 'repeal', 'recodify', 'new')
)
select jurisdiction_id, cite, kind, bill_id, version_id, section_id from (
  select jurisdiction_id, amends_cite as cite, 'amends' as kind, bill_id, version_id, section_id
    from s where change_kind = 'amend' and amends_cite ~ '^RCW {RCW_CITE}$'
  union
  select jurisdiction_id, 'RCW ' || m[1], 'repeals', bill_id, version_id, section_id
    from s cross join lateral regexp_matches(s.body, 'RCW\s+({RCW_CITE})', 'g') m
   where change_kind = 'repeal'
  union
  select jurisdiction_id, 'RCW ' || m[1], 'recodifies', bill_id, version_id, section_id
    from s cross join lateral regexp_matches(s.first_line, 'RCW\s+({RCW_CITE})', 'g') m
   where change_kind = 'recodify'
  union
  select jurisdiction_id, 'RCW ' || m[1], 'adds', bill_id, version_id, section_id
    from s cross join lateral regexp_matches(
           s.first_line, 'added to chapter\s+({RCW_CHAPTER})\s+RCW', 'g') m
   where change_kind = 'new'
) w
"""


# How many bill sections are read at once: their bodies come from the database, and 224k bodies
# do not fit in memory on the worker.
_US_BATCH = 500
# How many bill versions one keyset walk covers. The sections are read through the
# (version_id, ordinal) index, version by version, never by walking the whole sections table.
_US_VERSIONS = 50
_ZERO_UUID = "00000000-0000-0000-0000-000000000000"
# A row of `ingest.statute_link_versions` holds a code's finder tag ('us:1') once its version was
# read, or one of these marks while it still must be (a tag has a colon, so none can match one):
_UNSEEN = "fill"  # the first pass has not yet looked for evidence that its links are stored
_UNREAD = "read"  # no such evidence: read it
_FULL = "full"  # a `--full` pass has not read it yet
# The first pass after K-1050 trusts only what was written this long before the end of the code's
# last complete pass: a pass takes under a day, and no write stays open a day (decision 0917).
FILL_MARGIN = "48 hours"
# The first pass looks at this many versions in one statement and commits, under a timeout of its
# own; a chunk that still times out is read instead, so no code can stop there every day.
_FILL_VERSIONS = 1000
FILL_TIMEOUT = "5min"
MARK_TIMEOUT = "10min"


def _us_wanted(rows: list[Any]) -> tuple[list[str], list[tuple[str, str, str, str, str]]]:
    """The U.S. Code links of a batch of sections: (section ids, wanted rows)."""
    section_ids: list[str] = []
    wanted: list[tuple[str, str, str, str, str]] = []
    for section_id, version_id, bill_id, body, *_ in rows:
        sid = str(section_id)
        section_ids.append(sid)
        for cite, kind in links_in(body or ""):
            wanted.append((sid, cite, kind, str(bill_id), str(version_id)))
    return section_ids, wanted


def _state_wanted(
    rows: list[Any], finder: Any
) -> tuple[list[str], list[tuple[str, str, str, str, str]]]:
    """A state code's links of a batch of sections: a parsed `amends_cite` with the section's
    change kind, and every cite the adapter's finder reads in the body, as the same kind."""
    section_ids: list[str] = []
    wanted: list[tuple[str, str, str, str, str]] = []
    for section_id, version_id, bill_id, body, _, change_kind, amends_cite in rows:
        sid = str(section_id)
        section_ids.append(sid)
        kind = {
            "repeal": "repeals",
            "new": "adds",
            "recodify": "recodifies",
        }.get(change_kind or "", "amends")
        pairs: set[tuple[str, str]] = set()
        if amends_cite:
            pairs.add((amends_cite, kind))
        for cite in finder(body or ""):
            pairs.add((cite, kind))
        for cite, pair_kind in pairs:
            wanted.append((sid, cite, pair_kind, str(bill_id), str(version_id)))
    return section_ids, wanted


def _apply_batch(
    cur: Any,
    jurisdiction_id: str,
    section_ids: list[str],
    wanted: list[tuple[str, str, str, str, str]],
) -> tuple[int, int]:
    """Bring one batch of sections' links in line with their bodies: (added, deleted). A section
    the batch visited but that no longer names a cite loses its stale rows. A wanted row that is
    already stored is left alone, so a run with no change writes nothing."""
    cur.execute(
        "delete from core.statute_bill_links l"
        " where l.jurisdiction_id = %s and l.section_id = any(%s::uuid[])"
        "   and not exists ("
        "     select from unnest(%s::uuid[], %s::text[], %s::text[])"
        "       as w(section_id, cite, kind)"
        "      where w.section_id = l.section_id and w.cite = l.cite and w.kind = l.kind)",
        (
            jurisdiction_id,
            section_ids,
            [w[0] for w in wanted],
            [w[1] for w in wanted],
            [w[2] for w in wanted],
        ),
    )
    deleted = int(cur.rowcount or 0)
    added = 0
    if wanted:
        cur.execute(
            "insert into core.statute_bill_links"
            " (jurisdiction_id, cite, kind, bill_id, version_id, section_id)"
            " select %s, w.cite, w.kind, w.bill_id, w.version_id, w.section_id"
            "   from unnest(%s::uuid[], %s::text[], %s::text[], %s::uuid[], %s::uuid[])"
            "     as w(section_id, cite, kind, bill_id, version_id)"
            " on conflict (section_id, cite, kind) do nothing",
            (
                jurisdiction_id,
                [w[0] for w in wanted],
                [w[1] for w in wanted],
                [w[2] for w in wanted],
                [w[3] for w in wanted],
                [w[4] for w in wanted],
            ),
        )
        added = int(cur.rowcount or 0)
    return added, deleted


def _set_timeout(cur: Any, value: str) -> str:
    """Set the transaction's statement timeout; returns the one it replaces."""
    cur.execute("select current_setting('statement_timeout')")
    before = str(cur.fetchone()[0])
    cur.execute("select set_config('statement_timeout', %s, true)", (value,))
    cur.fetchall()
    return before


def _seed_link_versions(cur: Any, jurisdiction_id: str) -> None:
    """On a code with no recorded version, add a row for every live one, still to be looked at.
    From then on the record is never empty, so a run that stops or is capped before it read a
    version leaves that version marked, and no later run can take it for read."""
    cur.execute(
        "insert into ingest.statute_link_versions"
        "   (jurisdiction_id, version_id, bill_id, sections_rev, finder)"
        " select %s, v.id, v.bill_id, v.sections_rev, %s"
        "   from core.bills b"
        "   join core.bill_versions v on v.bill_id = b.id and v.removed_at is null"
        "  where b.jurisdiction_id = %s"
        "    and not exists (select from ingest.statute_link_versions r"
        "                     where r.jurisdiction_id = %s)"
        " on conflict (jurisdiction_id, version_id) do nothing",
        (jurisdiction_id, _UNSEEN, jurisdiction_id, jurisdiction_id),
    )


# The end of the code's last complete links pass before K-1050, and the id of a transaction that
# wrote FILL_MARGIN or more before it (the newest activity row of any code that old).
_FILL_EVIDENCE = """
with anchor as (
  select greatest(
    (select max(computed_at) from core.statute_activity where jurisdiction_id = %s),
    (select loaded_at from core.statute_codes where jurisdiction_id = %s and jurisdiction_id <> %s)
  ) as at)
select a.at::text,
       (select x.xmin::text from core.statute_activity x
         where x.computed_at <= a.at - %s::interval order by x.computed_at desc limit 1)
  from anchor a
"""

# One chunk of versions not looked at yet: marked read (the finder tag) when the evidence shows
# their links are stored, else _UNREAD. `age(xmin)` is how many transactions ago a row was written.
_FILL_CHUNK = """
with old as (select age(%s::text::xid) as age, %s::timestamptz as at),
chunk as materialized (
  select r.version_id from ingest.statute_link_versions r
   where r.jurisdiction_id = %s and r.finder = %s and r.version_id > %s::uuid
   order by r.version_id limit %s),
seen as materialized (
  select v.id, v.bill_id, v.text_sha256, v.sections_rev,
         case when not exists (select from core.bill_version_sections s where s.version_id = v.id)
              then true
              when age(v.xmin) > old.age or exists (
                     select from core.statute_bill_links l
                      where l.bill_id = v.bill_id and l.version_id = v.id
                        and l.jurisdiction_id = %s
                        and substr(l.id::text, 15, 1) = '7'
                        and to_timestamp(('x' || lpad(substr(replace(l.id::text, '-', ''), 1, 12),
                              16, '0'))::bit(64)::bigint / 1000.0) < old.at)
              then not exists (select from core.bill_version_sections s
                                where s.version_id = v.id and age(s.xmin) <= old.age)
              else false end as covered
    from old, chunk c join core.bill_versions v on v.id = c.version_id),
marked as (
  update ingest.statute_link_versions r
     set finder = case when s.covered then %s else %s end, bill_id = s.bill_id,
         text_sha256 = s.text_sha256, sections_rev = s.sections_rev, read_at = now()
    from seen s where r.jurisdiction_id = %s and r.version_id = s.id
  returning s.covered)
select (select max(version_id::text) from chunk), (select count(*) from marked where covered)
"""


def fill_link_versions(
    conn: Any, jurisdiction_id: str, finder: str, *, commit_batches: bool = False
) -> int:
    """Record, without reading a body, the live versions whose links the code's last complete pass
    before K-1050 built and nothing changed since. Only the first pass has rows to look at
    (`_seed_link_versions`). Returns the versions recorded.

    The end of that pass is the newest time its last steps stamped: `core.statute_activity`'s
    `computed_at`, and for a state its `core.statute_codes` `loaded_at` (the U.S. Code's row is
    written by its loader, which builds no links). A version is covered when all its sections were
    written well before that pass (by their rows' transaction ids), and either its own row was not
    written since then, so it was not restored, moved or merged, or it still has a link the pass
    or an earlier one stored: a removal, a move or a merge deletes a version's links all together.
    A version with no sections has no links to lose. Any other version is left to be read.
    Decision 0917 has the argument.

    `_FILL_VERSIONS` at a time, each chunk committed with `commit_batches`, so a stopped run goes
    on where it was."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select from ingest.statute_link_versions"
        "                where jurisdiction_id = %s and finder = %s)",
        (jurisdiction_id, _UNSEEN),
    )
    unseen = cur.fetchone()
    if not (unseen and unseen[0]):
        return 0
    before = _set_timeout(cur, FILL_TIMEOUT)
    cur.execute(_FILL_EVIDENCE, (jurisdiction_id, jurisdiction_id, US, FILL_MARGIN))
    at, xid = cur.fetchone()
    filled = 0
    after = _ZERO_UUID
    while at is not None and xid is not None:
        _set_timeout(cur, FILL_TIMEOUT)
        cur.execute("savepoint fill_chunk")
        try:
            cur.execute(
                _FILL_CHUNK,
                (
                    xid,
                    at,
                    jurisdiction_id,
                    _UNSEEN,
                    after,
                    _FILL_VERSIONS,
                    jurisdiction_id,
                    finder,
                    _UNREAD,
                    jurisdiction_id,
                ),
            )
            last, covered = cur.fetchone()
        except Exception as err:
            if sqlstate(err) != "57014":  # query_canceled: the timeout
                raise
            cur.execute("rollback to savepoint fill_chunk")
            cur.execute(
                "with chunk as materialized ("
                "  select version_id from ingest.statute_link_versions"
                "   where jurisdiction_id = %s and finder = %s and version_id > %s::uuid"
                "   order by version_id limit %s),"
                " marked as (update ingest.statute_link_versions r set finder = %s from chunk c"
                "   where r.jurisdiction_id = %s and r.version_id = c.version_id)"
                " select max(version_id::text), 0 from chunk",
                (jurisdiction_id, _UNSEEN, after, _FILL_VERSIONS, _UNREAD, jurisdiction_id),
            )
            last, covered = cur.fetchone()
        cur.execute("release savepoint fill_chunk")
        if commit_batches:
            conn.commit()
        if last is None:
            break
        after = str(last)
        filled += int(covered)
    # No complete pass to trust, or no transaction old enough to compare with: read them all.
    cur.execute(
        "update ingest.statute_link_versions set finder = %s"
        " where jurisdiction_id = %s and finder = %s",
        (_UNREAD, jurisdiction_id, _UNSEEN),
    )
    if commit_batches:
        conn.commit()
    else:
        _set_timeout(cur, before)
    return filled


def mark_full(conn: Any, jurisdictions: Sequence[str]) -> bool:
    """Start a full pass of these codes: mark every live version to be read, all in the caller's
    transaction. A version loses its mark when it is read, so capped or stopped runs go on where
    the last one was. While any of these codes has a marked version, the last full pass is not
    finished: nothing is marked again, and this returns False."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select from ingest.statute_link_versions"
        "                where jurisdiction_id = any(%s) and finder = %s)",
        (list(jurisdictions), _FULL),
    )
    if cur.fetchone()[0]:
        return False
    before = _set_timeout(cur, MARK_TIMEOUT)
    for jurisdiction_id in jurisdictions:
        cur.execute(
            "insert into ingest.statute_link_versions"
            "   (jurisdiction_id, version_id, bill_id, sections_rev, finder)"
            " select %s, v.id, v.bill_id, v.sections_rev, %s"
            "   from core.bills b"
            "   join core.bill_versions v on v.bill_id = b.id and v.removed_at is null"
            "  where b.jurisdiction_id = %s"
            " on conflict (jurisdiction_id, version_id) do update set finder = excluded.finder",
            (jurisdiction_id, _FULL, jurisdiction_id),
        )
    _set_timeout(cur, before)
    return True


def _record_versions(
    cur: Any, jurisdiction_id: str, finder: str, versions: Sequence[tuple[Any, ...]]
) -> None:
    """Record versions as read, with the bill, text hash and sections revision the version list
    saw before their sections were read: a version rewritten since then differs, and is read
    again by the next pass."""
    if not versions:
        return
    cur.execute(
        "insert into ingest.statute_link_versions"
        " (jurisdiction_id, version_id, bill_id, text_sha256, sections_rev, finder)"
        " select %s, x.v, x.b, decode(nullif(x.h, ''), 'hex'), x.r, %s"
        "   from unnest(%s::uuid[], %s::uuid[], %s::text[], %s::int[]) as x(v, b, h, r)"
        " on conflict (jurisdiction_id, version_id) do update set"
        "  bill_id = excluded.bill_id, text_sha256 = excluded.text_sha256,"
        "  sections_rev = excluded.sections_rev, finder = excluded.finder, read_at = now()",
        (
            jurisdiction_id,
            finder,
            [v[0] for v in versions],
            [v[1] for v in versions],
            [bytes(v[2]).hex() if v[2] is not None else "" for v in versions],
            [int(v[3]) for v in versions],
        ),
    )


def _refresh_read_links(
    conn: Any,
    jurisdiction_id: str,
    finder: str,
    wanted_of: Any,
    *,
    commit_batches: bool = False,
    full: bool = False,
    max_bytes: int | None = None,
    stats: dict[str, int] | None = None,
) -> dict[str, int]:
    """Bring a code's links in line with its bill sections, reading only the bodies of versions
    that changed since its links were built from them (K-1050, decision 0917).

    `ingest.statute_link_versions` holds, per code and live version, the bill, text hash and
    sections revision (`core.bill_versions.sections_rev`, moved by a trigger on every write of the
    version's sections) its links were built from, and the code's finder version
    (`finders.finder_tag`) or a mark that it is still to be read. The version list asks the
    database for the live versions whose row is missing or differs, so no unchanged body is sent.
    `full` marks every live version first (`mark_full`).

    Links of a version that is no longer live are deleted, with its row, in one statement; a
    rewritten section's links go with it (the links' foreign key cascades). The changed versions
    are read `_US_VERSIONS` at a time in keyset batches on (version_id, ordinal); a version is
    recorded in the transaction of the batch that read its last section, so never before its links
    are committed. With ``commit_batches``, which the `links` command sets, each batch commits on
    its own (decision 0615); a run cut short leaves finished versions recorded and reads the rest
    next time. `max_bytes` stops after the walk in which the bodies read passed it; the versions
    left are read by the next run. The wanted set is an `unnest` array, not a temporary table, so
    the job runs on the transaction pooler (decision 0340)."""
    cur = conn.cursor()
    if full:
        mark_full(conn, [jurisdiction_id])
    _seed_link_versions(cur, jurisdiction_id)
    filled = fill_link_versions(conn, jurisdiction_id, finder, commit_batches=commit_batches)
    cur.execute(
        "with gone as ("
        "  delete from ingest.statute_link_versions r"
        "   where r.jurisdiction_id = %s and not exists ("
        "     select from core.bill_versions v"
        "       join core.bills b on b.id = v.bill_id and b.jurisdiction_id = %s"
        "      where v.id = r.version_id and v.removed_at is null)"
        ") delete from core.statute_bill_links l"
        " where l.jurisdiction_id = %s and not exists ("
        "   select from core.bill_version_sections s"
        "     join core.bill_versions v on v.id = s.version_id and v.removed_at is null"
        "     join core.bills b on b.id = v.bill_id and b.jurisdiction_id = %s"
        "    where s.id = l.section_id)",
        (jurisdiction_id, jurisdiction_id, jurisdiction_id, jurisdiction_id),
    )
    deleted = int(cur.rowcount or 0)
    if commit_batches:
        conn.commit()
    cur.execute(
        "select v.id, v.bill_id, v.text_sha256, v.sections_rev from core.bills b"
        "  join core.bill_versions v on v.bill_id = b.id and v.removed_at is null"
        "  left join ingest.statute_link_versions r"
        "    on r.jurisdiction_id = %s and r.version_id = v.id"
        " where b.jurisdiction_id = %s"
        "   and (r.version_id is null or r.finder <> %s or r.bill_id <> v.bill_id"
        "        or r.text_sha256 is distinct from v.text_sha256"
        "        or r.sections_rev <> v.sections_rev)"
        " order by v.id",
        (jurisdiction_id, jurisdiction_id, finder),
    )
    versions = [(str(r[0]), str(r[1]), r[2], r[3]) for r in cur.fetchall()]
    added = read = body_bytes = 0
    at = 0
    while at < len(versions) and (max_bytes is None or body_bytes < max_bytes):
        chunk = versions[at : at + _US_VERSIONS]
        at += len(chunk)
        done = 0
        after_version, after_ordinal = _ZERO_UUID, -1
        while True:
            cur.execute(
                "select s.id, s.version_id, v.bill_id, s.body, s.ordinal,"
                "       s.change_kind, s.amends_cite"
                "  from core.bill_version_sections s"
                "  join core.bill_versions v on v.id = s.version_id"
                " where s.version_id = any(%s::uuid[])"
                "   and (s.version_id, s.ordinal) > (%s::uuid, %s)"
                " order by s.version_id, s.ordinal limit %s",
                ([c[0] for c in chunk], after_version, after_ordinal, _US_BATCH),
            )
            rows = cur.fetchall()
            if not rows:
                # Nothing left to read: the rest of the walk is recorded with the next commit.
                _record_versions(cur, jurisdiction_id, finder, chunk[done:])
                break
            after_version, after_ordinal = str(rows[-1][1]), int(rows[-1][4])
            body_bytes += sum(len((r[3] or "").encode()) for r in rows)
            batch_added, batch_deleted = _apply_batch(cur, jurisdiction_id, *wanted_of(rows))
            added += batch_added
            deleted += batch_deleted
            last = len(rows) < _US_BATCH
            # The batch read every section of the versions before its last row's; with a short
            # batch, every version of the walk is finished.
            upto = len(chunk) if last else sum(1 for c in chunk if c[0] < after_version)
            _record_versions(cur, jurisdiction_id, finder, chunk[done:upto])
            done = max(done, upto)
            if commit_batches:
                conn.commit()
            if last:
                break
        read += len(chunk)
    if stats is not None:
        for key, value in (
            ("versions_filled", filled),
            ("versions_read", read),
            ("versions_left", len(versions) - read),
            ("body_bytes", body_bytes),
        ):
            stats[key] = stats.get(key, 0) + value
    return {"links_added": added, "links_deleted": deleted}


def refresh_links(
    conn: Any,
    jurisdiction_id: str,
    *,
    commit_batches: bool = False,
    full: bool = False,
    max_bytes: int | None = None,
    stats: dict[str, int] | None = None,
) -> dict[str, int]:
    """Bring core.statute_bill_links for one jurisdiction in line with its bill sections. The
    U.S. Code reads each section's body to find the cites it changes; Washington's cites come
    from the parser's change kind and amends_cite; a state adapter's `cites_in_text` reads its
    bill sections. The U.S. Code and the states read only the versions that changed since their
    links were built (`_refresh_read_links`; `full` reads them all, `max_bytes` caps one run's
    bodies, and `stats` receives what was read). The wanted set is a CTE in each statement
    (Washington) or an `unnest` array (the other codes), not a temporary table, so the job runs on
    the transaction pooler (decision 0340)."""
    from kestrel_ingest.statutes.finders import finder_tag

    if jurisdiction_id == US:
        counts = _refresh_read_links(
            conn,
            jurisdiction_id,
            finder_tag("us"),
            _us_wanted,
            commit_batches=commit_batches,
            full=full,
            max_bytes=max_bytes,
            stats=stats,
        )
    else:
        from kestrel_ingest.statutes.states import registry

        state = next(
            (code for code in registry().values() if code.jurisdiction_id == jurisdiction_id),
            None,
        )
        if state is not None:
            finder = state.cites_in_text
            counts = _refresh_read_links(
                conn,
                jurisdiction_id,
                finder_tag(state.abbr),
                lambda rows: _state_wanted(rows, finder),
                commit_batches=commit_batches,
                full=full,
                max_bytes=max_bytes,
                stats=stats,
            )
        elif jurisdiction_id != WA:
            return {"links_added": 0, "links_deleted": 0}
        else:
            wanted = "with wanted as (" + _WANTED + ") "
            cur = conn.cursor()
            cur.execute(
                wanted + "delete from core.statute_bill_links l"
                " where l.jurisdiction_id = %s and not exists ("
                "   select from wanted w"
                "    where w.section_id = l.section_id and w.cite = l.cite and w.kind = l.kind)",
                (jurisdiction_id, jurisdiction_id),
            )
            deleted = int(cur.rowcount or 0)
            cur.execute(
                wanted + "insert into core.statute_bill_links"
                " (jurisdiction_id, cite, kind, bill_id, version_id, section_id)"
                " select jurisdiction_id, cite, kind, bill_id, version_id, section_id from wanted"
                " on conflict (section_id, cite, kind) do nothing",
                (jurisdiction_id,),
            )
            added = int(cur.rowcount or 0)
            counts = {"links_added": added, "links_deleted": deleted}
    # Every rebuild leaves each link's ancestors right, so a page can use containment instead of
    # a subtree walk as soon as one link has them (K-756, decision 0720). Not reported in the run
    # counts, whose keys the loaders and the run log already carry.
    refresh_link_ancestors(conn, jurisdiction_id)
    # A large part's bills are stored from those ancestors in the same transaction, so a page
    # counts its stored rows instead of every link under it (K-780, decision 0736). Not reported in
    # the run counts either.
    refresh_part_bills(conn, jurisdiction_id)
    return counts


def unresolved(conn: Any, jurisdiction_id: str, session_key: str | None = None) -> list[str]:
    """Cites that bill sections amend with no stored statute, optionally in one session: the
    spec's acceptance check for Current law (section 19) wants none in the current biennium."""
    cur = conn.cursor()
    cur.execute(
        "select distinct s.amends_cite"
        "  from core.bill_version_sections s"
        "  join core.bill_versions v on v.id = s.version_id and v.removed_at is null"
        "  join core.bills b on b.id = v.bill_id"
        "  left join core.sessions ss on ss.id = b.session_id"
        " where b.jurisdiction_id = %s and s.change_kind = 'amend' and s.amends_cite is not null"
        "   and (%s::text is null or ss.identifier = %s::text)"
        "   and not exists (select from core.statutes t where"
        "                    t.jurisdiction_id = b.jurisdiction_id and t.cite = s.amends_cite)"
        " order by 1",
        (jurisdiction_id, session_key, session_key),
    )
    return [r[0] for r in cur.fetchall()]
