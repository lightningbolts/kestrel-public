"""What the state rule adapters share (K-973, decision 0870): the shapes each state's source is
turned into, the writer of one unit of a code (a chapter) and of one register filing, listing
stamps, and the run.

A state module (`state_va`, `state_ia`, `state_il`, `state_la`) fetches and parses; it builds a
`Unit` or a `Filing` and hands it here. Everything is parsed before anything is written, so a
file that does not read leaves the stored chapter as it was. Each unit is written in one
savepoint and committed, so a stopped run resumes at the next chapter.

An answer that does not prove it is the page asked for changes nothing: it removes no rule, moves
no cursor, stamp, or publication date, and is reported as an error so it is read again. Each state
checks that its page names what was asked for; the rule for empty lists is here.

A first load is a backfill and writes no events (rule 5): events start after one whole walk has
finished without an error. A register is read only once its state's code is stored, so the
rules pages never list a state that has no code.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from collections.abc import Callable, Iterable, Sized
from dataclasses import dataclass, field
from datetime import date, time
from typing import Any

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from kestrel_ingest.rules import load, store


def jurisdiction(abbr: str) -> str:
    return f"ocd-jurisdiction/country:us/state:{abbr}/government"


@dataclass(frozen=True)
class Code:
    code: str  # core.rule_codes.code: 'vac'
    jurisdiction_id: str
    name: str
    short: str
    adapter: str
    zone: str
    home: str


def natural(text: str) -> str:
    """A sort key that orders '2' before '10'."""
    return re.sub(r"\d+", lambda m: m.group().zfill(8), text)


@dataclass(frozen=True)
class Node:
    level: str  # 'title', 'chapter', or 'section'
    cite: str
    parent_cite: str | None
    official_url: str
    depth: int
    sort_key: str = ""

    def __post_init__(self) -> None:
        if not self.sort_key:
            object.__setattr__(self, "sort_key", natural(self.cite))


@dataclass(frozen=True)
class Text:
    """What core.rule_texts stores, the shape `store.record_text` reads."""

    cite: str
    title: str | None
    body: str
    history: str | None


@dataclass(frozen=True)
class Sec:
    node: Node
    title: str | None
    body: str
    url: str
    raw_id: int
    history: str | None = None
    refs: frozenset[tuple[str, str]] = frozenset()  # (statute cite, 'authority' or 'cites')
    stamp: str | None = None
    repealed: str | None = None  # the source's words when the section is repealed


@dataclass
class Unit:
    """One chapter as the source has it now. `listed` names every section the source lists,
    including those not read again because their stamp did not change."""

    chapter: Node
    heading: str | None
    url: str
    stamp: str | None
    parents: list[tuple[Node, str | None]]  # outermost first
    sections: list[Sec]
    listed: set[str]
    empty_proven: bool = False  # the source itself shows that the chapter has no section


Known = dict[str, tuple[str | None, str, bool]]


@dataclass
class Context:
    conn: Any
    run: Run
    get: load.Getter
    head: Callable[[str], str | None]  # a URL's Last-Modified or ETag, else None
    as_of: date
    events: bool = False
    force: bool = False
    dry_run: bool = False
    since: date | None = None
    titles: set[str] | None = None
    chapters: set[str] | None = None
    issues: set[str] | None = None
    failed: bool = False
    known: Known = field(default_factory=dict)

    @property
    def partial(self) -> bool:
        return self.titles is not None or self.chapters is not None or self.issues is not None

    def fail(self, where: str, message: str) -> None:
        self.run.error(where, message)
        self.failed = True


def fetch(ctx: Context, url: str, headers: dict[str, str] | None = None) -> RawObject | None:
    raw = ctx.get(url, headers=headers) if headers else ctx.get(url)
    if raw is None:
        ctx.failed = True
    return raw


def parsed(ctx: Context, url: str, parse: Callable[[bytes], Any], raw: RawObject | None) -> Any:
    """`parse(payload)`, or None when the fetch or the parse failed (logged)."""
    if raw is None:
        return None
    try:
        return parse(raw.payload)
    except (ValueError, KeyError, IndexError, TypeError) as err:
        ctx.fail(url, f"{type(err).__name__}: {err}")
        return None


class Unproven(ValueError):
    """The answer does not show that it is the whole page asked for."""


def some[T: Sized](items: T, what: str) -> T:
    """`items`, which must not be empty: an error page also lists nothing."""
    if not items:
        raise Unproven(f"no {what}")
    return items


def short_hash(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()[:32]


# --- the code ----------------------------------------------------------------------------------


def ensure_code(ctx: Context, code: Code) -> None:
    store.ensure_code(
        ctx.conn,
        code.code,
        code.jurisdiction_id,
        code.name,
        code.short,
        code.adapter,
        code.zone,
        code.home,
    )


def code_is_stored(conn: Any, code: str) -> bool:
    cur = conn.cursor()
    cur.execute("select 1 from core.rule_codes where code = %s", (code,))
    return cur.fetchone() is not None


def _node(
    ctx: Context,
    code: Code,
    node: Node,
    heading: str | None,
    url: str,
    stamp: str | None,
    **kwargs: Any,
) -> str:
    outcome = store.upsert_node(
        ctx.conn,
        code.code,
        node,
        heading=heading,
        source_url=url,
        stamp=stamp,
        run_id=ctx.run.id,
        **kwargs,
    )
    ctx.run.counts[f"nodes_{outcome}"] += 1
    return outcome


def _event(
    ctx: Context, code: Code, type_: str, cite: str, key: str, payload: dict[str, Any]
) -> None:
    load._event(
        ctx.conn,
        ctx.run,
        type_,
        cite,
        key,
        ctx.as_of,
        payload,
        jurisdiction_id=code.jurisdiction_id,
    )


def write_unit(ctx: Context, code: Code, unit: Unit) -> bool:
    """Write one chapter in one item and commit. False when it was refused or failed."""
    errors = len(ctx.run.errors)
    with ctx.run.item(unit.chapter.cite):
        _write_unit(ctx, code, unit)
    ctx.conn.commit()
    if len(ctx.run.errors) != errors:
        ctx.failed = True
        return False
    return True


def _write_unit(ctx: Context, code: Code, unit: Unit) -> None:
    conn, run = ctx.conn, ctx.run
    if not unit.listed and not unit.empty_proven:
        if store.live_sections(conn, code.code, unit.chapter.cite):
            raise load.Refused("an empty section list for a chapter with stored sections")
        return  # nothing stored and nothing shown: no node and no stamp
    ensure_code(ctx, code)
    for node, heading in unit.parents:
        _node(ctx, code, node, heading, node.official_url, None)
    chapter_known = unit.chapter.cite in ctx.known
    for sec in unit.sections:
        cite = sec.node.cite
        was = ctx.known.get(cite)
        was_current = was is not None and was[1] == "current" and not was[2]
        if sec.repealed is not None:
            _node(
                ctx,
                code,
                sec.node,
                sec.title,
                sec.url,
                sec.stamp,
                status="repealed",
                disposition=sec.repealed,
            )
            if was_current:
                store.replace_statute_refs(conn, code.code, cite, code.jurisdiction_id, set())
                if ctx.events:
                    words = hashlib.sha256(sec.repealed.encode()).digest()
                    _event(
                        ctx,
                        code,
                        "section.repealed",
                        cite,
                        load._change_key(None, words, ctx.as_of),
                        {"cite": cite, "title": sec.title, "disposition": sec.repealed},
                    )
            continue
        _node(ctx, code, sec.node, sec.title, sec.url, sec.stamp)
        text = Text(cite, sec.title, sec.body, sec.history)
        outcome, sha, old = store.record_text(
            conn, code.code, text, sec.url, ctx.as_of, sec.raw_id, run.id
        )
        run.counts[f"texts_{outcome}"] += 1
        if outcome != "unchanged" or (was is not None and not was_current):
            added, gone = store.replace_statute_refs(
                conn, code.code, cite, code.jurisdiction_id, set(sec.refs)
            )
            run.counts["statute_refs_added"] += added
            run.counts["statute_refs_deleted"] += gone
        if not ctx.events:
            continue
        payload = {"cite": cite, "title": sec.title, "url": sec.node.official_url}
        if outcome == "added" and was is None and chapter_known:
            _event(ctx, code, "section.added", cite, "added", payload)
        elif outcome == "changed":
            _event(
                ctx,
                code,
                "section.changed",
                cite,
                load._change_key(old, sha, ctx.as_of),
                payload,
            )
    _remove_sections(ctx, code, unit)
    _node(ctx, code, unit.chapter, unit.heading, unit.url, unit.stamp)


def _refuse_if_large(gone: set[str], stored: set[str], what: str) -> None:
    if len(gone) > max(load.MAX_REMOVED, int(len(stored) * load.MAX_REMOVED_SHARE)):
        raise load.Refused(f"refused to remove {len(gone)} of {len(stored)} {what} at once")


def _remove_sections(ctx: Context, code: Code, unit: Unit) -> None:
    live = store.live_sections(ctx.conn, code.code, unit.chapter.cite)
    gone = live - unit.listed
    if not gone:
        return
    _refuse_if_large(gone, live, f"sections of {unit.chapter.cite}")
    removed = store.remove_nodes(ctx.conn, code.code, gone, ctx.run.id)
    ctx.run.counts["nodes_removed"] += removed


def remove_children(
    ctx: Context, code: Code, parent: str, listed: set[str], *, empty_proven: bool = False
) -> bool:
    """Remove the chapters under `parent` that a complete listing no longer has, with
    everything beneath them. Called only after the listing was read whole. An empty listing
    removes nothing unless the page shows that it has no entries. False when refused or failed."""
    if not listed and not empty_proven:
        if store.live_children(ctx.conn, code.code, parent, level="chapter"):
            ctx.fail(parent, "refused an empty list for a part with stored chapters")
            return False
    if ctx.dry_run or ctx.partial:
        return True
    errors = len(ctx.run.errors)
    with ctx.run.item(parent):
        stored = store.live_children(ctx.conn, code.code, parent, level="chapter")
        gone = stored - listed
        if gone:
            _refuse_if_large(gone, stored, f"parts of {parent}")
            cites = store.descendant_cites(ctx.conn, code.code, gone)
            ctx.run.counts["nodes_removed"] += store.remove_nodes(
                ctx.conn, code.code, cites, ctx.run.id
            )
    ctx.conn.commit()
    if len(ctx.run.errors) != errors:
        ctx.failed = True
        return False
    return True


def remove_titles(ctx: Context, code: Code, listed: set[str]) -> None:
    if not listed:
        ctx.fail(code.home, "refused an empty list of titles")
        return
    if ctx.dry_run or ctx.partial:
        return
    with ctx.run.item("titles"):
        stored = store.live_titles(ctx.conn, code.code)
        gone = stored - listed
        if gone:
            _refuse_if_large(gone, stored, "titles")
            cites = store.descendant_cites(ctx.conn, code.code, gone)
            ctx.run.counts["nodes_removed"] += store.remove_nodes(
                ctx.conn, code.code, cites, ctx.run.id
            )
    ctx.conn.commit()


def finish_code(ctx: Context, code: Code) -> None:
    """Counts, then whether the walk was whole. Every run counts again, because a stopped run
    can leave them behind its chapters; only a changed count is written."""
    if ctx.dry_run:
        return
    if code_is_stored(ctx.conn, code.code):
        with ctx.run.item("counts"):
            # An empty prefix is every node of the code.
            store.refresh_cfr_counts(ctx.conn, code.code, "")
        ctx.conn.commit()
    if not ctx.partial and not ctx.failed and not ctx.run.errors:
        ctx.run.counts["walk_complete"] = 1


# --- cursors -----------------------------------------------------------------------------------


def read_cursor(ctx: Context, code: Code) -> dict[str, Any]:
    return dict(load_cursor(ctx.conn, code.adapter, code.jurisdiction_id).value)


def write_cursor(ctx: Context, code: Code, value: dict[str, Any], old: dict[str, Any]) -> None:
    if value != old and not ctx.dry_run:
        save_cursor(ctx.conn, code.adapter, code.jurisdiction_id, Cursor(value))


# --- the register ------------------------------------------------------------------------------

# How far back a run without --since or --backfill looks for issues it has not read.
LIVE_DAYS = 60

RULEMAKING_KINDS = frozenset(
    {"preproposal", "proposed", "supplemental", "expedited", "emergency", "final", "withdrawal"}
)


@dataclass(frozen=True)
class Hearing:
    held_on: date
    starts_at: time | None = None
    place: str | None = None
    link: str | None = None


@dataclass(frozen=True)
class Filing:
    """One register filing as decision 0839 defines it. A date the source does not give is
    None. `chain` is the identifiers that join a filing to its rulemaking, earliest first."""

    number: str
    issue: str
    kind: str
    source_kind: str
    url: str
    agency: str | None = None
    parent_agency: str | None = None
    title: str | None = None
    summary: str | None = None
    filed_on: date | None = None
    published_on: date | None = None
    comments_close_on: date | None = None
    intended_adoption_on: date | None = None
    effective_on: date | None = None
    expires_on: date | None = None
    sections: tuple[tuple[str, str, str | None], ...] = ()  # (cite, action, caption)
    statutes: tuple[tuple[str, str], ...] = ()  # (statute cite, 'authority' or 'implements')
    hearings: tuple[Hearing, ...] = ()
    chain: tuple[str, ...] = ()


def normalize_agency(name: str) -> str:
    return load._normalize_fr_agency(name)


def _agency_id(filing: Filing, agencies: store.Agencies) -> Any:
    parent_id = None
    if filing.parent_agency:
        parent_id = agencies.upsert(filing.parent_agency, normalize_agency(filing.parent_agency))
    if not filing.agency:
        return parent_id
    norm = normalize_agency(filing.agency)
    if filing.parent_agency and norm == normalize_agency(filing.parent_agency):
        return parent_id
    return agencies.upsert(filing.agency, norm, parent_id=parent_id)


def stored_filings(ctx: Context, code: Code, numbers: Iterable[str]) -> set[str]:
    found = set(store.filing_stamps(ctx.conn, code.jurisdiction_id, numbers))
    ctx.conn.commit()
    return found


def write_filing(
    ctx: Context, code: Code, filing: Filing, raw_id: int, agencies: store.Agencies
) -> bool:
    """Write one filing with its links, its rulemaking, and its events, in one item."""
    errors = len(ctx.run.errors)
    state = agencies.snapshot()
    with ctx.run.item(filing.number):
        _write_filing(ctx, code, filing, raw_id, agencies)
    if len(ctx.run.errors) != errors:
        agencies.restore(state)
        ctx.failed = True
        return False
    return True


def _write_filing(
    ctx: Context, code: Code, filing: Filing, raw_id: int, agencies: store.Agencies
) -> None:
    conn, run = ctx.conn, ctx.run
    jur = code.jurisdiction_id
    agency_id = _agency_id(filing, agencies)
    content_hash = store.digest(dataclasses.asdict(filing))
    old = store.filing_row(conn, jur, filing.number)
    old_hearings = store.hearing_keys(conn, old["id"]) if old else set()
    values = {
        "issue": filing.issue,
        "kind": filing.kind,
        "source_kind": filing.source_kind,
        "agency_id": agency_id,
        "title": filing.title,
        "summary": filing.summary,
        "filed_on": filing.filed_on,
        "published_on": filing.published_on,
        "comments_close_on": filing.comments_close_on,
        "intended_adoption_on": filing.intended_adoption_on,
        "effective_on": filing.effective_on,
        "expires_on": filing.expires_on,
        "docket_ids": list(filing.chain),
        "source_url": filing.url,
        "source_stamp": filing.issue,
        "source_key": f"{code.adapter}:{filing.number}",
        "content_hash": content_hash,
        "raw_object_id": raw_id,
        "last_run_id": run.id,
    }
    filing_id, outcome = store.upsert_filing(conn, jur, filing.number, values)
    run.counts[f"filings_{outcome}"] += 1
    if outcome == "unchanged" and not ctx.force:
        return
    sections = [
        {"code": code.code, "cite": cite, "action": action, "caption": caption}
        for cite, action, caption in filing.sections
    ]
    store.replace_set(conn, "rule_filing_sections", filing_id, ("code", "cite", "action"), sections)
    known = store.statute_nodes(conn, jur, (c for c, _ in filing.statutes))
    statutes = [
        {"jurisdiction_id": jur, "cite": c, "kind": k, "statute_node_id": known.get(c)}
        for c, k in dict.fromkeys(filing.statutes)
    ]
    store.replace_set(conn, "rule_filing_statutes", filing_id, ("cite", "kind"), statutes)
    hearings = [
        {
            "ordinal": i + 1,
            "held_on": h.held_on,
            "starts_at": h.starts_at,
            "place": h.place,
            "link": h.link,
        }
        for i, h in enumerate(filing.hearings)
    ]
    store.replace_set(conn, "rule_hearings", filing_id, ("ordinal",), hearings)
    if outcome == "unchanged":
        return
    rulemaking_id = None
    if filing.kind in RULEMAKING_KINDS:
        rulemaking_id = store.group_fr(
            conn,
            jur,
            filing_id,
            filing.number,
            filing.published_on,
            [],
            list(filing.chain),
            run.id,
        )
    if not ctx.events:
        return
    payload = {
        "number": filing.number,
        "kind": filing.kind,
        "title": filing.title,
        "url": filing.url,
    }
    occurred = filing.filed_on or filing.published_on or ctx.as_of
    if outcome == "added":
        type_, key = "filing.published", "published"
    else:
        type_ = "filing.changed"
        key = load._change_key(old["hash"] if old else None, content_hash, ctx.as_of)
    load._event(
        conn,
        run,
        type_,
        filing.number,
        key,
        occurred,
        payload,
        filing_id,
        rulemaking_id,
        jurisdiction_id=jur,
    )
    for h in filing.hearings:
        hearing = f"{h.held_on.isoformat()}T{h.starts_at.isoformat() if h.starts_at else ''}"
        if hearing in old_hearings:
            continue
        load._event(
            conn,
            run,
            "hearing.scheduled",
            filing.number,
            f"{hearing}@{content_hash.hex()[:16]}",
            h.held_on,
            {
                **payload,
                "held_on": h.held_on,
                "starts_at": h.starts_at,
                "place": h.place,
                "link": h.link,
            },
            filing_id,
            rulemaking_id,
            jurisdiction_id=jur,
        )


@dataclass(frozen=True)
class Issue:
    number: str  # as core.rule_filings.issue stores it
    published_on: date | None
    url: str


def due_issues(ctx: Context, issues: list[Issue], cursor: dict[str, Any]) -> list[Issue]:
    """The issues this run reads, oldest first: those not yet read in full, published in the
    last LIVE_DAYS, or since --since, or all of them with --backfill or --force."""
    done = set(cursor.get("complete_issues", []))
    newest = sorted(issues, key=lambda i: (i.published_on or date.min, natural(i.number)))
    out = []
    for issue in newest:
        if ctx.issues is not None and issue.number not in ctx.issues:
            continue
        if ctx.issues is None:
            if issue.number in done and not ctx.force:
                continue
            if ctx.since is not None:
                if issue.published_on is not None and issue.published_on < ctx.since:
                    continue
            elif not ctx.run.is_backfill and issue.published_on is not None:
                if (ctx.as_of - issue.published_on).days > LIVE_DAYS:
                    continue
        out.append(issue)
    return out


def mark_issue(cursor: dict[str, Any], number: str) -> None:
    cursor["complete_issues"] = sorted(set(cursor.get("complete_issues", [])) | {number})


def finish_register(ctx: Context) -> None:
    """Record a whole walk. A run with --since skips issues that a later run would read, which
    must stay history (rule 5)."""
    whole = not ctx.partial and ctx.since is None
    if whole and not ctx.dry_run and not ctx.failed and not ctx.run.errors:
        ctx.run.counts["walk_complete"] = 1


def slash_day(text: str) -> date | None:
    """'1/13/27' or '12/9/2026'. A two-digit year is read in this century: the sources that
    print one do so for current filings."""
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b", text)
    if not m:
        return None
    year = int(m.group(3))
    try:
        return date(year + 2000 if year < 100 else year, int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None
