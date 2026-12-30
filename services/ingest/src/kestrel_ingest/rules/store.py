"""The normalizer for agency rules: the only writer of core.rule_codes, core.rule_nodes,
core.rule_texts, core.rule_statute_refs, core.agencies, core.rule_filings and their child tables,
core.rulemakings, and (through core.record_rule_event) core.rule_events (rule 2; K-938, decision
0839).

Every write compares first: a node, a text, an agency, a filing, or a rulemaking whose content is
unchanged writes nothing (rule 4), and a child set (a filing's sections, statutes, bills, and
hearings; a section's statute references) is rebuilt as a set, adding what is new and deleting
what is gone.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from datetime import date
from typing import Any, Literal

from kestrel_ingest.identity import WA, parse_wa_bill_id, wa_biennium
from kestrel_ingest.rules.text import wsr_sort_key

US = "ocd-jurisdiction/country:us/government"

Outcome = Literal["added", "changed", "stamped", "unchanged"]

STAGE = {
    "preproposal": "preproposal",
    "proposed": "proposed",
    "supplemental": "supplemental",
    "expedited": "expedited",
    "emergency": "emergency",
    "final": "final",
    "withdrawal": "withdrawn",
}


def digest(value: Any) -> bytes:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).digest()


def _rows(cur: Any, sql: str, args: Iterable[Any] = ()) -> list[tuple[Any, ...]]:
    cur.execute(sql, tuple(args))
    return [tuple(r) for r in cur.fetchall()]


# --- codes and nodes -------------------------------------------------------------------------


def ensure_code(
    conn: Any,
    code: str,
    jurisdiction_id: str,
    name: str,
    short: str,
    source: str,
    time_zone: str,
    home_url: str,
) -> None:
    conn.cursor().execute(
        "insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone,"
        " home_url) values (%s, %s, %s, %s, %s, %s, %s)"
        " on conflict (code) do update set jurisdiction_id = excluded.jurisdiction_id,"
        "  name = excluded.name, short = excluded.short, source = excluded.source,"
        "  time_zone = excluded.time_zone, home_url = excluded.home_url"
        " where (rule_codes.jurisdiction_id, rule_codes.name, rule_codes.short, rule_codes.source,"
        "        rule_codes.time_zone, rule_codes.home_url) is distinct from"
        "       (excluded.jurisdiction_id, excluded.name, excluded.short, excluded.source,"
        "        excluded.time_zone, excluded.home_url)",
        (code, jurisdiction_id, name, short, source, time_zone, home_url),
    )


def nodes(conn: Any, code: str) -> dict[str, tuple[str | None, str, bool]]:
    """Every stored node: cite -> (source stamp, status, removed)."""
    return {
        r[0]: (r[1], r[2], r[3])
        for r in _rows(
            conn.cursor(),
            "select cite, source_stamp, status, removed_at is not null from core.rule_nodes"
            " where code = %s",
            (code,),
        )
    }


def title_stamps(conn: Any, code: str) -> dict[str, str | None]:
    """Every stored title node's source stamp, by cite."""
    return {
        r[0]: r[1]
        for r in _rows(
            conn.cursor(),
            "select cite, source_stamp from core.rule_nodes where code = %s and level = 'title'",
            (code,),
        )
    }


# What a write compares, in the order `compare_node` reads it: eight content fields, then the
# file URL and the listing stamp.
_NODE_COLUMNS = (
    "level, parent_cite, sort_key, heading, status, disposition, depth,"
    " removed_at is not null, source_url, source_stamp"
)
NodeRow = tuple[Any, ...]


def compare_node(
    row: NodeRow,
    node: Any,
    *,
    heading: str | None,
    source_url: str,
    stamp: str | None,
    status: str = "current",
    disposition: str | None = None,
) -> tuple[Outcome, NodeRow]:
    """What writing `node` over its stored `row` (_NODE_COLUMNS) would do, and the row it would
    leave. The one comparison: `upsert_node` writes by it, and a loader that already holds a
    title's rows skips a node it calls unchanged (K-1120)."""
    heading = row[3] if heading is None else heading
    stamp = row[9] if stamp is None else stamp
    new = (
        node.level,
        node.parent_cite,
        node.sort_key,
        heading,
        status,
        disposition,
        node.depth,
        False,
        source_url,
        stamp,
    )
    if tuple(row[:8]) != new[:8]:
        return "changed", new
    return ("unchanged" if tuple(row[8:]) == new[8:] else "stamped"), new


def upsert_node(
    conn: Any,
    code: str,
    node: Any,
    *,
    heading: str | None,
    source_url: str,
    stamp: str | None,
    run_id: int,
    status: str = "current",
    disposition: str | None = None,
) -> Outcome:
    """Write a node if it is new or its content changed: level, parent, place, heading, status,
    disposition, depth, or being listed again after removal. Only that moves changed_at (rule 4).
    A new listing stamp or file URL alone is written without moving it ('stamped'). A heading or
    stamp of None keeps the stored one (a file not read again, or one whose children were not
    all written, so it is read again next run)."""
    cur = conn.cursor()
    cur.execute(
        f"select {_NODE_COLUMNS} from core.rule_nodes where code = %s and cite = %s for update",
        (code, node.cite),
    )
    row = cur.fetchone()
    if row is None:
        cur.execute(
            "insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading,"
            " status, disposition, source_url, official_url, source_stamp, depth, last_run_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                code,
                node.cite,
                node.level,
                node.parent_cite,
                node.sort_key,
                heading,
                status,
                disposition,
                source_url,
                node.official_url,
                stamp,
                node.depth,
                run_id,
            ),
        )
        return "added"
    outcome, new = compare_node(
        row,
        node,
        heading=heading,
        source_url=source_url,
        stamp=stamp,
        status=status,
        disposition=disposition,
    )
    if outcome == "changed":
        cur.execute(
            "update core.rule_nodes set level = %s, parent_cite = %s, sort_key = %s,"
            " heading = %s, status = %s, disposition = %s, depth = %s, removed_at = null,"
            " source_url = %s, official_url = %s, source_stamp = %s, last_run_id = %s,"
            " changed_at = now() where code = %s and cite = %s",
            (*new[:7], source_url, node.official_url, new[9], run_id, code, node.cite),
        )
    elif outcome == "stamped":
        cur.execute(
            "update core.rule_nodes set source_url = %s, source_stamp = %s, last_run_id = %s"
            " where code = %s and cite = %s",
            (source_url, new[9], run_id, code, node.cite),
        )
    return outcome


# Cites asked for in one statement. A page is a few thousand index lookups, far inside the
# normalizer's 2-minute statement timeout; 40 CFR, the largest title, takes about 20 pages.
STATE_PAGE = 2000


def _pages(cites: Iterable[str]) -> Iterator[list[str]]:
    wanted = sorted(cites)
    for i in range(0, len(wanted), STATE_PAGE):
        yield wanted[i : i + STATE_PAGE]


def stored_state(
    conn: Any, code: str, cites: Iterable[str]
) -> dict[str, tuple[NodeRow, bytes | None]]:
    """The stored nodes among `cites`, removed ones too: cite -> (the row `compare_node` reads,
    the newest text's hash). Exact cites, so "1 CFR" never reads "10 CFR", each found through
    the unique indexes; no title, body, or history is read (K-1120)."""
    cur = conn.cursor()
    return {
        r[0]: (r[1:-1], None if r[-1] is None else bytes(r[-1]))
        for page in _pages(cites)
        for r in _rows(
            cur,
            f"select n.cite, {_NODE_COLUMNS}, t.sha256 from core.rule_nodes n"
            " left join lateral (select x.sha256 from core.rule_texts x"
            "  where x.code = n.code and x.cite = n.cite order by x.as_of desc limit 1) t on true"
            " where n.code = %s and n.cite = any(%s)",
            (code, page),
        )
    }


def stored_statute_refs(
    conn: Any, code: str, cites: Iterable[str]
) -> dict[str, set[tuple[str, str]]]:
    """The stored statute references of `cites`: cite -> {(statute cite, kind)}. A cite with
    none is left out."""
    cur = conn.cursor()
    out: dict[str, set[tuple[str, str]]] = {}
    for page in _pages(cites):
        for cite, statute, kind in _rows(
            cur,
            "select cite, statute_cite, kind from core.rule_statute_refs"
            " where code = %s and cite = any(%s)",
            (code, page),
        ):
            out.setdefault(cite, set()).add((statute, kind))
    return out


def live_sections(conn: Any, code: str, chapter: str) -> set[str]:
    """The current sections stored under a chapter, not removed and not repealed."""
    return {
        r[0]
        for r in _rows(
            conn.cursor(),
            "select cite from core.rule_nodes where code = %s and parent_cite = %s"
            " and level = 'section' and status = 'current' and removed_at is null",
            (code, chapter),
        )
    }


def live_title_sections(conn: Any, code: str, title_cite: str) -> set[str]:
    """The live section cites under one title."""
    return {
        r[0]
        for r in _rows(
            conn.cursor(),
            "select cite from core.rule_nodes where code = %s and level = 'section'"
            " and status = 'current' and removed_at is null and left(cite, %s) = %s",
            (code, len(title_cite) + 1, title_cite + " "),
        )
    }


def live_title_nodes(conn: Any, code: str, title_cite: str) -> set[str]:
    """Every live structural and section cite below one title."""
    return {
        r[0]
        for r in _rows(
            conn.cursor(),
            "select cite from core.rule_nodes where code = %s and level <> 'title'"
            " and removed_at is null and left(cite, %s) = %s",
            (code, len(title_cite) + 1, title_cite + " "),
        )
    }


def live_children(conn: Any, code: str, parent_cite: str, level: str | None = None) -> set[str]:
    """The live child cites of one node, optionally of one level."""
    if level is None:
        return {
            r[0]
            for r in _rows(
                conn.cursor(),
                "select cite from core.rule_nodes where code = %s and parent_cite = %s"
                " and removed_at is null",
                (code, parent_cite),
            )
        }
    return {
        r[0]
        for r in _rows(
            conn.cursor(),
            "select cite from core.rule_nodes where code = %s and parent_cite = %s"
            " and level = %s and removed_at is null",
            (code, parent_cite, level),
        )
    }


def live_titles(conn: Any, code: str) -> set[str]:
    return {
        r[0]
        for r in _rows(
            conn.cursor(),
            "select cite from core.rule_nodes where code = %s and level = 'title'"
            " and removed_at is null",
            (code,),
        )
    }


def descendant_cites(conn: Any, code: str, roots: Iterable[str]) -> set[str]:
    """The live nodes at `roots` and all their live descendants."""
    wanted = sorted(roots)
    if not wanted:
        return set()
    return {
        r[0]
        for r in _rows(
            conn.cursor(),
            "with recursive d as ("
            "  select cite from core.rule_nodes where code = %s and cite = any(%s)"
            "   and removed_at is null"
            "  union"
            "  select c.cite from core.rule_nodes c join d on c.parent_cite = d.cite"
            "   where c.code = %s and c.removed_at is null"
            ") select cite from d",
            (code, wanted, code),
        )
    }


def remove_nodes(conn: Any, code: str, cites: Iterable[str], run_id: int) -> int:
    """Mark nodes the source no longer lists removed and drop their current references. Their
    texts stay as history."""
    wanted = sorted(cites)
    if not wanted:
        return 0
    cur = conn.cursor()
    cur.execute(
        "update core.rule_nodes set removed_at = now(), changed_at = now(), last_run_id = %s"
        " where code = %s and cite = any(%s) and removed_at is null returning cite",
        (run_id, code, wanted),
    )
    removed = [r[0] for r in cur.fetchall()]
    if removed:
        cur.execute(
            "delete from core.rule_statute_refs where code = %s and cite = any(%s)",
            (code, removed),
        )
    return len(removed)


def text_hash(section: Any) -> bytes:
    return digest({"title": section.title, "body": section.body, "history": section.history})


def record_text(
    conn: Any,
    code: str,
    section: Any,
    url: str,
    as_of: date,
    raw_object_id: int | None,
    run_id: int,
) -> tuple[Outcome, bytes, bytes | None]:
    """A section's text as of today, with its new hash and the hash it replaced. The same hash
    as the newest row writes nothing; a second change on one day replaces that day's row."""
    sha = text_hash(section)
    cur = conn.cursor()
    cur.execute(
        "select sha256, as_of from core.rule_texts where code = %s and cite = %s"
        " order by as_of desc limit 1",
        (code, section.cite),
    )
    row = cur.fetchone()
    old = bytes(row[0]) if row is not None else None
    if old == sha:
        return "unchanged", sha, old
    cur.execute(
        "insert into core.rule_texts (code, cite, title, body, history, as_of, url, sha256,"
        " raw_object_id, last_run_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (code, cite, as_of) do update set title = excluded.title,"
        "  body = excluded.body, history = excluded.history, url = excluded.url,"
        "  sha256 = excluded.sha256, raw_object_id = excluded.raw_object_id,"
        "  last_run_id = excluded.last_run_id",
        (
            code,
            section.cite,
            section.title,
            section.body,
            section.history,
            as_of,
            url,
            sha,
            raw_object_id,
            run_id,
        ),
    )
    return ("added" if row is None else "changed"), sha, old


def replace_statute_refs(
    conn: Any, code: str, cite: str, jurisdiction_id: str, refs: set[tuple[str, str]]
) -> tuple[int, int]:
    """A section's statute references as a set: (added, deleted)."""
    cur = conn.cursor()
    have = {
        (r[0], r[1])
        for r in _rows(
            cur,
            "select statute_cite, kind from core.rule_statute_refs where code = %s and cite = %s",
            (code, cite),
        )
    }
    added = refs - have
    gone = have - refs
    for statute, kind in sorted(added):
        cur.execute(
            "insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id,"
            " statute_cite, kind) values (%s, %s, %s, %s, %s)",
            (code, cite, jurisdiction_id, statute, kind),
        )
    for statute, kind in sorted(gone):
        cur.execute(
            "delete from core.rule_statute_refs where code = %s and cite = %s"
            " and statute_cite = %s and kind = %s",
            (code, cite, statute, kind),
        )
    return len(added), len(gone)


def refresh_counts(conn: Any, code: str) -> None:
    """Each WAC node's live sections beneath and live direct children, then the code's section
    count. Only rows whose count changed are written. The sections are counted once per chapter
    and added up per title: counting them again for every node outran the statement timeout on
    the whole code (K-1039)."""
    cur = conn.cursor()
    cur.execute(
        "with per as materialized ("
        "  select parent_cite, count(*)::int as children,"
        "   (count(*) filter (where level = 'section' and status = 'current'))::int as sections"
        "  from core.rule_nodes where code = %s and removed_at is null"
        "   and parent_cite is not null group by parent_cite"
        " ), below as ("
        "  select split_part(parent_cite, '-', 1) as title, sum(sections)::int as sections"
        "  from per where strpos(parent_cite, '-') > 0 group by 1"
        " ), counts as ("
        "  select p.cite, coalesce(k.children, 0) as children,"
        "   coalesce(k.sections, 0) + coalesce(b.sections, 0) as sections"
        "  from core.rule_nodes p left join per k on k.parent_cite = p.cite"
        "   left join below b on b.title = p.cite"
        "  where p.code = %s and p.level <> 'section')"
        " update core.rule_nodes n set child_count = c.children, section_count = c.sections"
        " from counts c where n.code = %s and n.cite = c.cite"
        "  and (n.child_count, n.section_count) is distinct from (c.children, c.sections)",
        (code, code, code),
    )
    cur.execute(
        "update core.rule_codes set section_count = s.n, loaded_at = now() from ("
        " select count(*)::int as n from core.rule_nodes where code = %s and level = 'section'"
        " and status = 'current' and removed_at is null) s"
        " where code = %s and section_count is distinct from s.n",
        (code, code),
    )


# --- runs ----------------------------------------------------------------------------------------


def last_complete_walk(conn: Any, adapter: str) -> tuple[bool, int | None]:
    """Whether a run of `adapter` ever finished a whole walk without an error, and the
    currency date (yyyymmdd) the newest such walk saw."""
    cur = conn.cursor()
    cur.execute(
        "select (counts->>'published')::int from ingest.runs"
        " where adapter = %s and status = 'succeeded' and counts->>'walk_complete' = '1'"
        " order by started_at desc, id desc limit 1",
        (adapter,),
    )
    row = cur.fetchone()
    return (row is not None, int(row[0]) if row and row[0] is not None else None)


# --- events ----------------------------------------------------------------------------------


def record_event(
    conn: Any,
    jurisdiction_id: str,
    type_: str,
    subject: str,
    dedupe_key: str,
    occurred_on: date | None,
    payload: dict[str, Any],
    run_id: int,
    filing_id: Any = None,
    rulemaking_id: Any = None,
) -> bool:
    """Through core.record_rule_event (rule 26). True when the event was new."""
    cur = conn.cursor()
    cur.execute(
        "select core.record_rule_event(%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
        (
            jurisdiction_id,
            type_,
            subject,
            dedupe_key,
            occurred_on,
            json.dumps(payload, sort_keys=True, default=str),
            run_id,
            filing_id,
            rulemaking_id,
        ),
    )
    row = cur.fetchone()
    return row is not None and row[0] is not None


# --- agencies --------------------------------------------------------------------------------


class Agencies:
    """Agency ids by normalized name, written only when new or changed."""

    def __init__(self, conn: Any, jurisdiction_id: str, run_id: int) -> None:
        self.conn = conn
        self.jurisdiction_id = jurisdiction_id
        self.run_id = run_id
        self.ids: dict[str, Any] = {
            r[0]: r[1]
            for r in _rows(
                conn.cursor(),
                "select normalized_name, id from core.agencies where jurisdiction_id = %s",
                (jurisdiction_id,),
            )
        }
        self.counts: dict[str, int] = {}

    def snapshot(self) -> tuple[dict[str, Any], dict[str, int]]:
        return dict(self.ids), dict(self.counts)

    def restore(self, state: tuple[dict[str, Any], dict[str, int]]) -> None:
        ids, counts = state
        self.ids.clear()
        self.ids.update(ids)
        self.counts.clear()
        self.counts.update(counts)

    def _count(self, key: str) -> None:
        self.counts[key] = self.counts.get(key, 0) + 1

    def upsert(
        self,
        name: str,
        normalized: str,
        *,
        parent_id: Any = None,
        titles: Iterable[str] | None = None,
        source_url: str | None = None,
    ) -> Any:
        """The agency's id. A name from the agency table (`titles` given) sets the name, parent,
        titles, and link; a name met only on a filing is added once and otherwise left alone."""
        cur = self.conn.cursor()
        if titles is None:
            if normalized in self.ids:
                return self.ids[normalized]
            cur.execute(
                "insert into core.agencies (jurisdiction_id, name, normalized_name, parent_id,"
                " last_run_id) values (%s, %s, %s, %s, %s)"
                " on conflict (jurisdiction_id, normalized_name) do update"
                "  set normalized_name = excluded.normalized_name returning id, (xmax = 0)",
                (self.jurisdiction_id, name, normalized, parent_id, self.run_id),
            )
        else:
            cur.execute(
                "insert into core.agencies (jurisdiction_id, name, normalized_name, parent_id,"
                " code_titles, source_url, last_run_id) values (%s, %s, %s, %s, %s, %s, %s)"
                " on conflict (jurisdiction_id, normalized_name) do update set"
                "  name = excluded.name, parent_id = excluded.parent_id,"
                "  code_titles = excluded.code_titles, source_url = excluded.source_url,"
                "  last_run_id = excluded.last_run_id, changed_at = now()"
                " where (agencies.name, agencies.parent_id, agencies.code_titles,"
                "        agencies.source_url) is distinct from"
                "       (excluded.name, excluded.parent_id, excluded.code_titles,"
                "        excluded.source_url)"
                " returning id, (xmax = 0)",
                (
                    self.jurisdiction_id,
                    name,
                    normalized,
                    parent_id,
                    list(titles),
                    source_url,
                    self.run_id,
                ),
            )
        row = cur.fetchone()
        if row is None:  # unchanged
            return self.ids[normalized]
        self._count("agencies_added" if row[1] else "agencies_changed")
        self.ids[normalized] = row[0]
        return row[0]


# --- filings ---------------------------------------------------------------------------------


def filing_row(conn: Any, jurisdiction_id: str, number: str) -> dict[str, Any] | None:
    cur = conn.cursor()
    cur.execute(
        "select id, content_hash, source_stamp, rulemaking_id, issue, published_on, agency_id,"
        " regulation_id_numbers, docket_ids, raw_object_id"
        " from core.rule_filings where jurisdiction_id = %s and document_number = %s",
        (jurisdiction_id, number),
    )
    row = cur.fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "hash": bytes(row[1]),
        "stamp": row[2],
        "rulemaking_id": row[3],
        "issue": row[4],
        "published_on": row[5],
        "agency_id": row[6],
        "rins": list(row[7] or []),
        "dockets": list(row[8] or []),
        "raw_object_id": row[9],
    }


def filing_stamps(conn: Any, jurisdiction_id: str, numbers: Iterable[str]) -> dict[str, str | None]:
    return {
        r[0]: r[1]
        for r in _rows(
            conn.cursor(),
            "select document_number, source_stamp from core.rule_filings"
            " where jurisdiction_id = %s and document_number = any(%s)",
            (jurisdiction_id, sorted(numbers)),
        )
    }


FILING_COLUMNS = (
    "issue",
    "kind",
    "source_kind",
    "action",
    "agency_id",
    "title",
    "summary",
    "filed_on",
    "published_on",
    "comments_close_on",
    "intended_adoption_on",
    "effective_on",
    "expires_on",
    "comment_url",
    "regulation_id_numbers",
    "docket_ids",
    "prior_numbers",
    "source_url",
    "source_stamp",
    "source_key",
    "content_hash",
    "raw_object_id",
    "last_run_id",
)

# The columns whose PostgreSQL type is text[]: a caller that fills a new row generically with
# None values still gets empty arrays (K-942).
_FILING_ARRAYS = frozenset({"regulation_id_numbers", "docket_ids", "prior_numbers"})


def filing_values(values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for column in FILING_COLUMNS:
        value = values.get(column)
        if value is None and column in _FILING_ARRAYS:
            value = []
        out[column] = value
    return out


def filing_hashes(conn: Any, jurisdiction_id: str, numbers: Iterable[str]) -> dict[str, bytes]:
    wanted = sorted(set(numbers))
    if not wanted:
        return {}
    return {
        r[0]: bytes(r[1])
        for r in _rows(
            conn.cursor(),
            "select document_number, content_hash from core.rule_filings"
            " where jurisdiction_id = %s and document_number = any(%s)",
            (jurisdiction_id, wanted),
        )
    }


def upsert_filing(
    conn: Any, jurisdiction_id: str, number: str, values: dict[str, Any]
) -> tuple[Any, Outcome]:
    """Insert a new filing, or update a stored one. changed_at moves only when content_hash
    changed (rule 4); a new stamp with the same hash updates only the stamp."""
    cur = conn.cursor()
    old = filing_row(conn, jurisdiction_id, number)
    cols = list(FILING_COLUMNS)
    values = filing_values(values)
    if old is None:
        cur.execute(
            f"insert into core.rule_filings (jurisdiction_id, document_number, {', '.join(cols)})"
            f" values (%s, %s, {', '.join(['%s'] * len(cols))}) returning id",
            (jurisdiction_id, number, *[values[c] for c in cols]),
        )
        return cur.fetchone()[0], "added"
    if old["hash"] == values["content_hash"]:
        if old["stamp"] != values["source_stamp"]:
            cur.execute(
                "update core.rule_filings set source_stamp = %s where id = %s",
                (values["source_stamp"], old["id"]),
            )
        return old["id"], "unchanged"
    sets = ", ".join(f"{c} = %s" for c in cols)
    cur.execute(
        f"update core.rule_filings set {sets}, changed_at = now() where id = %s",
        (*[values[c] for c in cols], old["id"]),
    )
    return old["id"], "changed"


def replace_filing_agencies(
    conn: Any, filing_id: Any, agency_ids: Iterable[Any]
) -> tuple[int, int]:
    """A filing's agencies in the source's order as a set: (added, deleted)."""
    rows = [
        {"agency_id": agency_id, "ordinal": ordinal}
        for ordinal, agency_id in enumerate(dict.fromkeys(agency_ids), 1)
    ]
    return replace_set(conn, "rule_filing_agencies", filing_id, ("agency_id", "ordinal"), rows)


def resolve_public_law(conn: Any, congress: int, number: int) -> tuple[Any, str]:
    """The federal bill whose own law is Public Law <congress>-<number>, matched on a certain
    count; else (None, why)."""
    cur = conn.cursor()
    target = f"public law {congress} {number}"
    rows = _rows(
        cur,
        "select b.id from core.bills b join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.jurisdiction_id = %s and s.identifier = %s"
        "   and b.removed_at is null"
        "   and (btrim(regexp_replace(lower(coalesce(b.session_law_cite, '')),"
        "              '[^a-z0-9]+', ' ', 'g'), ' ') = %s"
        "     or exists (select 1 from core.bill_actions a where a.bill_id = b.id"
        "       and a.removed_at is null"
        "       and btrim(regexp_replace(lower(a.description), '[^a-z0-9]+', ' ', 'g'), ' ')"
        "           in (%s, %s)))",
        (
            US,
            US,
            str(congress),
            target,
            f"became {target}",
            f"became public law no {congress} {number}",
        ),
    )
    if len(rows) > 1:
        return None, "ambiguous"
    if len(rows) == 1:
        return rows[0][0], "session_law"
    return None, "not_found"


def replace_set(
    conn: Any, table: str, filing_id: Any, key_cols: tuple[str, ...], rows: list[dict[str, Any]]
) -> tuple[int, int]:
    """A filing's child rows as a set keyed by `key_cols`: rows whose every column matches stay;
    others are deleted and the new ones inserted. Returns (added, deleted)."""
    cur = conn.cursor()
    cols = list(rows[0]) if rows else list(key_cols)
    have_rows = _rows(
        cur, f"select id, {', '.join(cols)} from core.{table} where filing_id = %s", (filing_id,)
    )
    have = {tuple(r[1:]): r[0] for r in have_rows}
    want = {tuple(r[c] for c in cols) for r in rows}
    gone = [i for k, i in have.items() if k not in want]
    added = [k for k in want if k not in have]
    if gone:
        cur.execute(f"delete from core.{table} where id = any(%s)", (gone,))
    for k in sorted(added, key=lambda t: tuple("" if v is None else str(v) for v in t)):
        cur.execute(
            f"insert into core.{table} (filing_id, {', '.join(cols)})"
            f" values (%s, {', '.join(['%s'] * len(cols))})",
            (filing_id, *k),
        )
    return len(added), len(gone)


def hearing_keys(conn: Any, filing_id: Any) -> set[str]:
    return {
        f"{r[0].isoformat()}T{r[1].isoformat() if r[1] else ''}"
        for r in _rows(
            conn.cursor(),
            "select held_on, starts_at from core.rule_hearings where filing_id = %s",
            (filing_id,),
        )
    }


def statute_nodes(conn: Any, jurisdiction_id: str, cites: Iterable[str]) -> dict[str, Any]:
    """The live statute node id for each cite Kestrel stores."""
    wanted = sorted(set(cites))
    if not wanted:
        return {}
    return {
        r[0]: r[1]
        for r in _rows(
            conn.cursor(),
            "select cite, id from core.statute_nodes where jurisdiction_id = %s"
            " and cite = any(%s) and removed_at is null",
            (jurisdiction_id, wanted),
        )
    }


# --- bills -----------------------------------------------------------------------------------


def _session_id(conn: Any, year: int) -> Any:
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (WA, wa_biennium(year)),
    )
    row = cur.fetchone()
    return row[0] if row else None


def bills_by_session_law(conn: Any, chapter: int, year: int) -> list[tuple[Any, str, int]]:
    """Washington bills whose own session law is 'Chapter <chapter>, Laws of <year>': the bill's
    session_law_cite, or a final action 'Chapter <chapter>, <year> Laws.' in that year."""
    session = _session_id(conn, year)
    if session is None:
        return []
    return _rows(
        conn.cursor(),
        "select b.id, b.bill_type, b.base_number from core.bills b"
        " where b.session_id = %s and b.removed_at is null"
        "   and (lower(b.session_law_cite) = lower(%s)"
        "     or exists (select 1 from core.bill_actions a where a.bill_id = b.id"
        "       and a.removed_at is null and a.acted_on >= %s and a.acted_on < %s"
        "       and a.description ilike %s))"
        " order by b.id",
        (
            session,
            f"Chapter {chapter}, Laws of {year}",
            date(year, 1, 1),
            date(year + 1, 1, 1),
            f"Chapter {chapter}, {year} Laws%",
        ),
    )


def bill_by_number(conn: Any, bill: str, year: int) -> list[tuple[Any, str, int]]:
    """The Washington bill with this number in the biennium of `year` (rule 6: the version
    label is not part of the key)."""
    try:
        parsed = parse_wa_bill_id(bill)
    except ValueError:
        return []
    session = _session_id(conn, year)
    if session is None:
        return []
    return _rows(
        conn.cursor(),
        "select id, bill_type, base_number from core.bills where session_id = %s"
        " and bill_type = %s and base_number = %s and removed_at is null",
        (session, parsed.bill_type, parsed.base_number),
    )


def resolve_bill(conn: Any, mention: Any) -> tuple[Any, str] | tuple[None, str]:
    """(bill id, how) on a certain match, else (None, why). A session law that names one bill
    wins; a bill number named with it must be that bill. A bill named without a session law
    links only when its sentence gives the session year."""
    named = None
    if mention.bill:
        try:
            p = parse_wa_bill_id(mention.bill)
            named = (p.bill_type, p.base_number)
        except ValueError:
            named = None
    if mention.law_chapter is not None and mention.law_year is not None:
        found = bills_by_session_law(conn, mention.law_chapter, mention.law_year)
        if len(found) > 1:
            return None, "ambiguous"
        if len(found) == 1:
            bill_id, bill_type, number = found[0]
            if named is not None and named != (bill_type, number):
                return None, "conflict"
            return bill_id, "session_law"
    if mention.bill and mention.year is not None:
        found = bill_by_number(conn, mention.bill, mention.year)
        if len(found) == 1:
            return found[0][0], "number_and_session"
        return None, "ambiguous" if found else "not_found"
    return None, "no_session" if mention.bill else "not_found"


# --- rulemakings -----------------------------------------------------------------------------


def group(
    conn: Any, jurisdiction_id: str, filing_id: Any, number: str, priors: list[str], run_id: int
) -> Any:
    """Put a filing in its rulemaking: the one any filing it cites (or that cites it) belongs
    to, merging two that it joins. The key is the earliest number in the chain. Returns the
    rulemaking id."""
    cur = conn.cursor()
    chain = sorted({number, *priors}, key=wsr_sort_key)
    found = _rows(
        cur,
        "select distinct r.id, r.key from core.rulemakings r"
        " where r.jurisdiction_id = %s and (r.key = any(%s) or r.id in ("
        "   select f.rulemaking_id from core.rule_filings f where f.jurisdiction_id = %s"
        "     and f.rulemaking_id is not null and f.id <> %s"
        "     and (f.document_number = any(%s) or f.prior_numbers && %s::text[])))",
        (jurisdiction_id, chain, jurisdiction_id, filing_id, chain, [number]),
    )
    keys = sorted({chain[0], *(k for _, k in found)}, key=wsr_sort_key)
    key = keys[0]
    if not found:
        cur.execute(
            "insert into core.rulemakings (jurisdiction_id, key, stage, last_run_id)"
            " values (%s, %s, 'preproposal', %s) returning id",
            (jurisdiction_id, key, run_id),
        )
        keep = cur.fetchone()[0]
    else:
        found.sort(key=lambda r: wsr_sort_key(r[1]))
        keep = found[0][0]
        others = [r[0] for r in found[1:]]
        if others:
            cur.execute(
                "update core.rule_filings set rulemaking_id = %s where rulemaking_id = any(%s)",
                (keep, others),
            )
            cur.execute(
                "update core.rule_events set rulemaking_id = %s where rulemaking_id = any(%s)",
                (keep, others),
            )
            cur.execute("delete from core.rulemakings where id = any(%s)", (others,))
        if found[0][1] != key:
            cur.execute(
                "update core.rulemakings set key = %s, changed_at = now(), last_run_id = %s"
                " where id = %s",
                (key, run_id, keep),
            )
    cur.execute(
        "update core.rule_filings set rulemaking_id = %s where id = %s"
        " and rulemaking_id is distinct from %s",
        (keep, filing_id, keep),
    )
    refresh_rulemaking(conn, keep, run_id)
    return keep


def refresh_rulemaking(conn: Any, rulemaking_id: Any, run_id: int) -> bool:
    """Stage, dates, title, agency, and count from the rulemaking's filings; written only when
    one changed."""
    cur = conn.cursor()
    filings = _rows(
        cur,
        "select f.id, f.document_number, f.kind, f.filed_on, f.title, f.agency_id,"
        " f.comments_close_on, f.intended_adoption_on, f.effective_on, f.expires_on,"
        " (select min(h.held_on) from core.rule_hearings h where h.filing_id = f.id)"
        " from core.rule_filings f where f.rulemaking_id = %s",
        (rulemaking_id,),
    )
    if not filings:
        cur.execute("delete from core.rulemakings where id = %s", (rulemaking_id,))
        return True
    # Order by date when every filing has one; when a date is missing, the register number
    # orders them and the undated newest leaves a null stage date (finding 8).
    if any(f[3] is None for f in filings):
        filings.sort(key=lambda f: wsr_sort_key(f[1]))
    else:
        filings.sort(key=lambda f: (f[3], wsr_sort_key(f[1])))
    newest = filings[-1]
    kind = newest[2]
    next_kind, next_on = _next(kind, newest)
    titled = [
        f
        for f in filings
        if f[4] and f[2] in ("preproposal", "proposed", "supplemental", "expedited")
    ]
    title = (titled[-1] if titled else next((f for f in reversed(filings) if f[4]), newest))[4]
    agency = next((f[5] for f in reversed(filings) if f[5] is not None), None)
    # A filing whose filed line did not read has no date: none is made up, so a later day never
    # changes the row (rule 4).
    first = min((f[3] for f in filings if f[3]), default=None)
    stage_on = newest[3]
    cur.execute(
        "update core.rulemakings set stage = %s, stage_on = %s, next_kind = %s, next_on = %s,"
        " title = %s, agency_id = %s, first_filed_on = %s, filing_count = %s,"
        " changed_at = now(), last_run_id = %s"
        " where id = %s and (stage, stage_on, next_kind, next_on, title, agency_id,"
        "   first_filed_on, filing_count) is distinct from"
        "  (%s, %s, %s, %s::date, %s, %s::uuid, %s::date, %s)",
        (
            STAGE[kind],
            stage_on,
            next_kind,
            next_on,
            title,
            agency,
            first,
            len(filings),
            run_id,
            rulemaking_id,
            STAGE[kind],
            stage_on,
            next_kind,
            next_on,
            title,
            agency,
            first,
            len(filings),
        ),
    )
    return bool(cur.rowcount)


def _next(kind: str, f: tuple[Any, ...]) -> tuple[str | None, date | None]:
    """The newest filing's next date: a proposal's first hearing, comment deadline, or intended
    adoption (the earliest of them); an expedited rule's objection deadline; an adopted rule's
    effective date, or an emergency rule's expiry when the filing states one."""
    comments, adoption, effective, expires, hearing = f[6], f[7], f[8], f[9], f[10]
    if kind in ("proposed", "supplemental"):
        dates = [
            ("hearing", hearing),
            ("comments_close", comments),
            ("intended_adoption", adoption),
        ]
        known = [(k, d) for k, d in dates if d is not None]
        if known:
            return min(known, key=lambda x: x[1])
    elif kind == "expedited" and comments is not None:
        return "comments_close", comments
    elif kind == "emergency" and expires is not None:
        return "expires", expires
    elif kind in ("final", "emergency") and effective is not None:
        return "effective", effective
    return None, None


# --- federal Register rulemakings --------------------------------------------------------------


def group_fr(
    conn: Any,
    jurisdiction_id: str,
    filing_id: Any,
    document_number: str,
    published_on: date | None,
    rins: list[str],
    dockets: list[str],
    run_id: int,
) -> Any:
    """Put a Federal Register document in its rulemaking: an existing one sharing a RIN, or,
    when no RIN matches, a docket; a document that joins two merges them. The key is the first
    RIN in the chain, else its first docket, else its earliest document number (decision 0843)."""
    cur = conn.cursor()
    rins = list(dict.fromkeys(rins))
    dockets = list(dict.fromkeys(dockets))
    keys = [*rins, *dockets, document_number]
    found = _rows(
        cur,
        "select distinct r.id, r.key from core.rulemakings r"
        " where r.jurisdiction_id = %s and (r.id in ("
        "   select f.rulemaking_id from core.rule_filings f"
        "   where f.jurisdiction_id = %s and f.rulemaking_id is not null and f.id <> %s"
        "     and (f.regulation_id_numbers && %s::text[] or f.docket_ids && %s::text[]))"
        "   or r.key = any(%s))",
        (jurisdiction_id, jurisdiction_id, filing_id, rins, dockets, keys),
    )
    if not found:
        key = rins[0] if rins else dockets[0] if dockets else document_number
        cur.execute(
            "insert into core.rulemakings (jurisdiction_id, key, stage, last_run_id)"
            " values (%s, %s, 'proposed', %s) returning id",
            (jurisdiction_id, key, run_id),
        )
        keep = cur.fetchone()[0]
    else:
        preferred = rins[0] if rins else dockets[0] if dockets else document_number
        found.sort(key=lambda r: (r[1] != preferred, str(r[1])))
        keep = found[0][0]
        others = [r[0] for r in found[1:]]
        if others:
            cur.execute(
                "update core.rule_filings set rulemaking_id = %s where rulemaking_id = any(%s)",
                (keep, others),
            )
            cur.execute(
                "update core.rule_events set rulemaking_id = %s where rulemaking_id = any(%s)",
                (keep, others),
            )
            cur.execute("delete from core.rulemakings where id = any(%s)", (others,))
        members = _rows(
            cur,
            "select f.document_number, f.published_on, f.filed_on, f.regulation_id_numbers,"
            " f.docket_ids from core.rule_filings f"
            " where f.rulemaking_id = %s and f.id <> %s",
            (keep, filing_id),
        )
        members.append((document_number, published_on, published_on, rins, dockets))
        members.sort(key=lambda m: (m[1] or m[2] or date.min, m[0]))
        new_key = next((m[3][0] for m in members if m[3]), None)
        if new_key is None:
            new_key = next((m[4][0] for m in members if m[4]), None)
        if new_key is None:
            new_key = members[0][0]
        old_key = next(r[1] for r in found if r[0] == keep)
        if old_key != new_key:
            cur.execute(
                "update core.rulemakings set key = %s, changed_at = now(), last_run_id = %s"
                " where id = %s",
                (new_key, run_id, keep),
            )
    cur.execute(
        "update core.rule_filings set rulemaking_id = %s where id = %s"
        " and rulemaking_id is distinct from %s",
        (keep, filing_id, keep),
    )
    refresh_fr_rulemaking(conn, keep, run_id)
    return keep


def _fr_key(members: list[tuple[Any, ...]]) -> str:
    """The first RIN of the earliest filing in a component, else its first docket, else its
    document number. A member is (id, document_number, rulemaking_id, published_on, filed_on,
    rins, dockets)."""
    ordered = sorted(members, key=lambda f: (f[4] or f[3] or date.min, f[1]))
    for f in ordered:
        if f[5]:
            return str(f[5][0])
    for f in ordered:
        if f[6]:
            return str(f[6][0])
    return str(ordered[0][1])


def reconcile_fr_rulemakings(
    conn: Any,
    jurisdiction_id: str,
    rulemaking_ids: Iterable[Any],
    filing_id: Any,
    run_id: int,
) -> Any:
    """Recalculate the rulemaking membership of filings touched by a corrected identifier:
    complete groups become one rulemaking, merges keep one id, and groups whose joining filing
    changed split into their connected components. Returns the rulemaking id of `filing_id`."""
    touched = sorted({r for r in rulemaking_ids if r is not None}, key=str)
    cur = conn.cursor()
    if not touched:
        return None
    filings = _rows(
        cur,
        "select id, document_number, rulemaking_id, published_on, filed_on,"
        " regulation_id_numbers, docket_ids from core.rule_filings"
        " where jurisdiction_id = %s and rulemaking_id = any(%s)",
        (jurisdiction_id, touched),
    )
    existing_keys = {
        r[0]: r[1]
        for r in _rows(
            cur,
            "select id, key from core.rulemakings where id = any(%s)",
            (touched,),
        )
    }
    if not filings:
        for rid in touched:
            cur.execute("delete from core.rulemakings where id = %s", (rid,))
        return None

    parent = list(range(len(filings)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    by_rin: dict[str, int] = {}
    by_docket: dict[str, int] = {}
    for i, f in enumerate(filings):
        for rin in f[5] or []:
            if rin in by_rin:
                union(i, by_rin[rin])
            else:
                by_rin[rin] = i
        for docket in f[6] or []:
            if docket in by_docket:
                union(i, by_docket[docket])
            else:
                by_docket[docket] = i
    components: dict[int, list[tuple[Any, ...]]] = {}
    for i, f in enumerate(filings):
        components.setdefault(find(i), []).append(f)
    parts: list[dict[str, Any]] = []
    for members in components.values():
        ordered = sorted(members, key=lambda f: (f[4] or f[3] or date.min, f[1]))
        parts.append(
            {
                "members": members,
                "ids": {f[2] for f in members if f[2] is not None},
                "key": _fr_key(members),
                "sort": (ordered[0][4] or ordered[0][3] or date.min, ordered[0][1]),
            }
        )
    parts.sort(key=lambda p: p["sort"])

    assigned: dict[Any, int] = {}
    for rid in touched:
        candidates = [i for i, p in enumerate(parts) if rid in p["ids"]]
        if not candidates:
            continue
        chosen = min(
            candidates,
            key=lambda i: (parts[i]["key"] != existing_keys.get(rid), parts[i]["sort"]),
        )
        assigned[rid] = chosen

    final: list[Any] = [None] * len(parts)
    kept_ids: set[Any] = set()
    for i, part in enumerate(parts):
        reps = [rid for rid, ci in assigned.items() if ci == i]
        if reps:
            rep = next(
                (rid for rid in reps if existing_keys.get(rid) == part["key"]),
                sorted(reps, key=str)[0],
            )
            others = [rid for rid in reps if rid != rep]
            if others:
                cur.execute(
                    "update core.rule_filings set rulemaking_id = %s where rulemaking_id = any(%s)",
                    (rep, others),
                )
                cur.execute(
                    "update core.rule_events set rulemaking_id = %s where rulemaking_id = any(%s)",
                    (rep, others),
                )
                cur.execute("delete from core.rulemakings where id = any(%s)", (others,))
            if existing_keys.get(rep) != part["key"]:
                cur.execute(
                    "update core.rulemakings set key = %s, changed_at = now(), last_run_id = %s"
                    " where id = %s",
                    (part["key"], run_id, rep),
                )
        else:
            cur.execute(
                "insert into core.rulemakings (jurisdiction_id, key, stage, last_run_id)"
                " values (%s, %s, 'proposed', %s) returning id",
                (jurisdiction_id, part["key"], run_id),
            )
            rep = cur.fetchone()[0]
        member_ids = [f[0] for f in part["members"]]
        cur.execute(
            "update core.rule_filings set rulemaking_id = %s where id = any(%s)"
            " and rulemaking_id is distinct from %s",
            (rep, member_ids, rep),
        )
        # A filing's past events move with it, or a split leaves them on the other half.
        cur.execute(
            "update core.rule_events set rulemaking_id = %s where filing_id = any(%s)"
            " and rulemaking_id is distinct from %s",
            (rep, member_ids, rep),
        )
        refresh_fr_rulemaking(conn, rep, run_id)
        kept_ids.add(rep)
        final[i] = rep

    for rid in touched:
        if rid not in kept_ids:
            cur.execute("delete from core.rulemakings where id = %s", (rid,))

    target = next((f for f in filings if f[0] == filing_id), None)
    if target is None:
        return final[0] if final else None
    for i, part in enumerate(parts):
        if any(f[0] == filing_id for f in part["members"]):
            return final[i]
    return final[0] if final else None


def _fr_candidate(f: tuple[Any, ...]) -> tuple[str, date] | None:
    """A Federal Register filing's own next date for its rulemaking."""
    _, _, kind, action, _, _, title, _, comments, adoption, effective, expires = f
    text = f"{action or ''} {title or ''}".lower()
    if kind in ("final", "emergency"):
        if effective is not None:
            return "effective", effective
        if expires is not None:
            return "expires", expires
    elif kind in ("proposed", "supplemental", "expedited", "preproposal"):
        if comments is not None:
            return "comments_close", comments
        if adoption is not None:
            return "intended_adoption", adoption
    elif kind == "withdrawal":
        return None
    else:  # a rule-related notice: a correction, a withdrawal, or a comment period
        if "correction" in text and effective is not None:
            return "effective", effective
        if comments is not None and any(
            word in text for word in ("comment", "extension", "reopen", "reopening")
        ):
            return "comments_close", comments
        if comments is not None:
            return "comments_close", comments
        if effective is not None:
            return "effective", effective
    return None


def refresh_fr_rulemaking(conn: Any, rulemaking_id: Any, run_id: int) -> bool:
    """A federal rulemaking's stage, next date, title, agency, and count from its filings.
    A later correction, withdrawal, or reopened comment period updates its next date; a notice
    keeps a proposal's stage (decision 0843)."""
    cur = conn.cursor()
    filings = _rows(
        cur,
        "select f.id, f.document_number, f.kind, f.action, f.filed_on, f.published_on,"
        " f.title, f.agency_id, f.comments_close_on, f.intended_adoption_on, f.effective_on,"
        " f.expires_on from core.rule_filings f where f.rulemaking_id = %s",
        (rulemaking_id,),
    )
    if not filings:
        cur.execute("delete from core.rulemakings where id = %s", (rulemaking_id,))
        return True
    filings.sort(key=lambda f: (f[5] or f[4] or date.min, f[1]))
    newest = filings[-1]
    staged = [f for f in filings if f[2] in STAGE]
    if staged:
        stage_filing = staged[-1]
        stage = STAGE[stage_filing[2]]
        stage_on = stage_filing[4] or stage_filing[5]
    else:
        stage = "proposed"
        stage_on = newest[4] or newest[5]
    next_kind: str | None = None
    next_on: date | None = None
    if stage != "withdrawn":
        for f in reversed(filings):
            candidate = _fr_candidate(f)
            if candidate is not None:
                next_kind, next_on = candidate
                break
    titled = [
        f
        for f in filings
        if f[6]
        and f[2] in ("preproposal", "proposed", "supplemental", "expedited", "emergency", "final")
    ]
    title = titled[-1][6] if titled else next((f[6] for f in reversed(filings) if f[6]), None)
    agency = next((f[7] for f in reversed(filings) if f[7] is not None), None)
    first = min((f[4] for f in filings if f[4]), default=None)
    cur.execute(
        "update core.rulemakings set stage = %s, stage_on = %s, next_kind = %s, next_on = %s,"
        " title = %s, agency_id = %s, first_filed_on = %s, filing_count = %s,"
        " changed_at = now(), last_run_id = %s"
        " where id = %s and (stage, stage_on, next_kind, next_on, title, agency_id,"
        "   first_filed_on, filing_count) is distinct from"
        "  (%s, %s, %s, %s::date, %s, %s::uuid, %s::date, %s)",
        (
            stage,
            stage_on,
            next_kind,
            next_on,
            title,
            agency,
            first,
            len(filings),
            run_id,
            rulemaking_id,
            stage,
            stage_on,
            next_kind,
            next_on,
            title,
            agency,
            first,
            len(filings),
        ),
    )
    return bool(cur.rowcount)


# --- federal CFR counts -----------------------------------------------------------------------


def refresh_cfr_counts(conn: Any, code: str, title_cite: str) -> None:
    """Each CFR node under one title's live direct children and live sections beneath, and the
    code's section count. Only rows whose counts changed are written (rule 4)."""
    cur = conn.cursor()
    rows = _rows(
        cur,
        "select cite, parent_cite, level, status, removed_at is not null, child_count,"
        " section_count from core.rule_nodes where code = %s and left(cite, %s) = %s",
        (code, len(title_cite), title_cite),
    )
    nodes = {r[0]: (r[1], r[2], r[3], r[4]) for r in rows}
    children: dict[str, int] = {}
    sections: dict[str, int] = {}
    for _, (parent, _, _, removed) in nodes.items():
        if not removed and parent in nodes:
            children[parent] = children.get(parent, 0) + 1
    for _, (parent, level, status, removed) in nodes.items():
        if level != "section" or status != "current" or removed:
            continue
        seen: set[str] = set()
        while parent in nodes and parent not in seen:
            seen.add(parent)
            sections[parent] = sections.get(parent, 0) + 1
            parent = nodes[parent][0]
    for cite, _, _, _, _, old_children, old_sections in rows:
        num_children = children.get(cite, 0)
        num_sections = sections.get(cite, 0) if nodes[cite][1] != "section" else 0
        if (old_children, old_sections) != (num_children, num_sections):
            cur.execute(
                "update core.rule_nodes set child_count = %s, section_count = %s"
                " where code = %s and cite = %s",
                (num_children, num_sections, code, cite),
            )
    cur.execute(
        "update core.rule_codes set section_count = s.n from ("
        " select count(*)::int as n from core.rule_nodes where code = %s and level = 'section'"
        " and status = 'current' and removed_at is null) s"
        " where code = %s and section_count is distinct from s.n",
        (code, code),
    )


# --- filing counts -----------------------------------------------------------------------------


def rule_codes(conn: Any) -> list[str]:
    """Every rule code on file, for a recount of all of them."""
    cur = conn.cursor()
    cur.execute("select code from core.rule_codes order by code")
    return [r[0] for r in cur.fetchall()]


# The filings that add, amend, or repeal each part, rolled up to every part above it. A filing
# that changes two sections of one chapter is one filing for the chapter: `union` keeps one row
# per part and filing. A filing that only mentions a section changes nothing, so it is left out.
_ACTIVITY = """
with recursive nodes as materialized (
  select cite, parent_cite from core.rule_nodes where code = %s and removed_at is null
), expanded as (
  select n.cite, n.parent_cite, s.filing_id
    from core.rule_filing_sections s
    join nodes n on n.cite = s.cite
   where s.code = %s and s.action <> 'mentions'
  union
  select n.cite, n.parent_cite, e.filing_id
    from expanded e
    join nodes n on n.cite = e.parent_cite
), wanted as materialized (
  select e.cite, count(*)::int as filings, max(f.filed_on) as last_filed_on
    from expanded e
    join core.rule_filings f on f.id = e.filing_id
   group by e.cite
  union all
  -- The whole code, under an empty cite: every filing behind its counts, each once.
  select '', count(distinct e.filing_id)::int, max(f.filed_on)
    from expanded e
    join core.rule_filings f on f.id = e.filing_id
  having count(*) > 0
), gone as (
  delete from core.rule_activity a
   where a.code = %s and not exists (select from wanted w where w.cite = a.cite)
  returning 1
), written as (
  insert into core.rule_activity as a (code, cite, filings, last_filed_on)
  select %s, w.cite, w.filings, w.last_filed_on from wanted w
  on conflict (code, cite) do update
     set filings = excluded.filings, last_filed_on = excluded.last_filed_on, computed_at = now()
   where (a.filings, a.last_filed_on) is distinct from (excluded.filings, excluded.last_filed_on)
  returning 1
)
select (select count(*) from written)::int, (select count(*) from gone)::int
"""


def refresh_activity(conn: Any, code: str) -> dict[str, int]:
    """Bring core.rule_activity in line with one code's filings (K-1233, rule 25). A part whose
    count did not change writes nothing."""
    cur = conn.cursor()
    cur.execute(_ACTIVITY, (code,) * 4)
    written, deleted = cur.fetchone()
    return {"activity_written": int(written), "activity_deleted": int(deleted)}
