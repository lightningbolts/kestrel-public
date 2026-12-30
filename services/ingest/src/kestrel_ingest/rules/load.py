"""Loading the WAC and the State Register (K-938, decision 0839).

Both loaders take a `get(url, head_bytes=None)` that stores each payload and its
ingest.raw_objects row, and commits, before returning it (rule 3), or returns None when the fetch
failed (the getter logs why). A live run passes `LiveGetter`, which reads through `PoliteClient`
at 1 request per second per host (rule 12) with the Kestrel User-Agent (rule 13).

Because the getter commits, it is never called inside a `Run.item`: a commit there would end the
item's savepoint. Each unit (a WAC chapter, a register issue) is fetched first, every payload
stored, then written in items and committed.

A backfill run writes no rule events (rule 5). A live run writes events only through
core.record_rule_event (rule 26).
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from kestrel_ingest.backfill.rawstore import RawObject, RawStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.dates import legislative_date
from kestrel_ingest.identity import WA
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from kestrel_ingest.rules import store, us_cfr, us_fr, wa_wac, wa_wsr
from kestrel_ingest.statutes.wa_rcw import parse_publish_date

US = store.US
ZONE = "America/Los_Angeles"


class Getter(Protocol):
    def __call__(
        self,
        url: str,
        head_bytes: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> RawObject | None: ...


def today_in_wa() -> date:
    return legislative_date(datetime.now(UTC), ZONE)


@dataclass
class LiveGetter:
    """Fetch, store the payload, write its raw_objects row, and commit, before anything is
    parsed (rule 3). Any answer but 200 (206 for a ranged read) is a failed fetch."""

    conn: Any
    raw_store: RawStore
    run: Run
    source: str
    client: Any

    def __call__(
        self,
        url: str,
        head_bytes: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> RawObject | None:
        request_headers = dict(headers or {})
        if head_bytes:
            # Identity encoding so the range is of the file itself.
            request_headers.update(
                {"Range": f"bytes=0-{head_bytes - 1}", "Accept-Encoding": "identity"}
            )
        try:
            resp = (
                self.client.get(url, headers=request_headers)
                if request_headers
                else self.client.get(url)
            )
        except Exception as err:  # the run goes on; this file is read again next run
            self.run.error(url, f"{type(err).__name__}: {err}")
            return None
        raw = record_raw(
            self.conn,
            self.raw_store,
            self.run.id,
            self.source,
            url,
            resp.body,
            resp.status,
            resp.media_type,
        )
        self.conn.commit()
        self.run.counts["fetched"] += 1
        if resp.status not in (200, 206):
            self.run.error(url, f"HTTP {resp.status}")
            return None
        return raw


# --- shared ----------------------------------------------------------------------------------


class Refused(Exception):
    """A unit that would change too much at once is left as it was."""


_HEADING = re.compile(r"<h1>(.*?)</h1>", re.I | re.S)


def _path(text: str) -> str:
    return " ".join(unquote(html.unescape(text)).split()).rstrip("/").lower()


def _names_folder(payload: bytes, url: str) -> bool:
    """Whether a listing's own heading ('lawfilesext.leg.wa.gov - /law/WAC/WAC  16  TITLE/') is
    the folder asked for."""
    m = _HEADING.search(payload.decode("utf-8", "replace"))
    return m is not None and _path(m.group(1).partition(" - ")[2]) == _path(urlsplit(url).path)


def _listing(get: Getter, run: Run, url: str) -> list[wa_wac.Entry] | None:
    """A directory listing, or None when it failed, was cut off, or is another page. IIS ends
    every listing with '</pre>': a listing without it is not trusted, because a missing line would
    read as a file the source dropped. Its heading must name the folder asked for, so an error page
    never reads as an empty folder (K-985)."""
    raw = get(url)
    if raw is None:
        return None
    if b"</pre>" not in raw.payload.lower():
        run.error(url, "listing cut off: no end of listing")
        return None
    if not _names_folder(raw.payload, url):
        run.error(url, "not the listing of this folder")
        return None
    try:
        return wa_wac.parse_listing(raw.payload, url)
    except ValueError as err:
        run.error(url, str(err))
        return None


def _event(
    conn: Any,
    run: Run,
    type_: str,
    subject: str,
    key: str,
    occurred_on: date | None,
    payload: dict[str, Any],
    filing_id: Any = None,
    rulemaking_id: Any = None,
    *,
    jurisdiction_id: str = WA,
) -> None:
    if store.record_event(
        conn,
        jurisdiction_id,
        type_,
        subject,
        key,
        occurred_on,
        payload,
        run.id,
        filing_id,
        rulemaking_id,
    ):
        run.counts[f"events_{type_}"] += 1


def _change_key(old: bytes | None, new: bytes, day: date) -> str:
    """One key per change: the hash it replaced, the new hash, and the day it was read. A
    replay of the same payload gives the same key; A, B, C, B is three changes (finding 7)."""
    return f"{old.hex() if old else ''}>{new.hex()}@{day.isoformat()}"


# --- the WAC ---------------------------------------------------------------------------------


def ensure_wac(conn: Any) -> None:
    store.ensure_code(conn, wa_wac.CODE, WA, wa_wac.NAME, "WAC", wa_wac.ADAPTER, ZONE, wa_wac.HOME)


def wac_kind(conn: Any, backfill: bool) -> str:
    """'backfill' until a whole walk of the WAC has finished without an error, so a first load
    that was stopped stays silent when it is run again (rule 5)."""
    loaded, _ = store.last_complete_walk(conn, wa_wac.ADAPTER)
    conn.commit()
    return "backfill" if backfill or not loaded else "live"


Known = dict[str, tuple[str | None, str, bool]]


def load_wac(
    conn: Any,
    run: Run,
    get: Getter,
    *,
    titles: set[str] | None = None,
    chapters: set[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    today: date | None = None,
) -> None:
    """Walk the WAC: every title and chapter listing, then only the files whose stamp changed
    (all of them with `force`). Each chapter's files are fetched and stored first, then the
    chapter is written in one item and committed, so no fetch or commit falls inside an item
    and a stopped run loses one chapter at most. `titles` ('16') and `chapters` ('16-104')
    limit the walk. A dry run reads the listings only and counts the files a run would fetch.

    A full walk first reads WacPublishInfo.xml; when its currency date equals the one the last
    complete walk saw, the run stops there (as the RCW walk does, decision 0613)."""
    as_of = today or today_in_wa()
    full = titles is None and chapters is None
    if not dry_run:
        ensure_wac(conn)
        conn.commit()
    loaded, last_published = store.last_complete_walk(conn, wa_wac.ADAPTER)
    conn.commit()
    events = not run.is_backfill and not dry_run and loaded
    raw = get(wa_wac.PUBLISH_INFO)
    published = parse_publish_date(raw.payload) if raw is not None else None
    if published is not None:
        run.counts["published"] = published
    if full and not force and not dry_run and published is not None and published == last_published:
        run.counts["walk_skipped"] = 1
        return
    known = store.nodes(conn, wa_wac.CODE)
    conn.commit()
    root = _listing(get, run, wa_wac.ROOT)
    if root is None:
        return
    complete = True
    listed_titles: set[str] = set()
    for entry in root:
        title = wa_wac.node_for(entry.name)
        if title is None or title.level != "title" or not entry.is_dir:
            continue
        listed_titles.add(title.cite)
        if titles is not None and title.number not in titles:
            continue
        complete &= _load_title(
            conn, run, get, title, entry, known, chapters, force, dry_run, events, as_of
        )
    if not listed_titles:
        run.error(wa_wac.ROOT, "no title in the WAC folder")
        return
    if not dry_run:
        if full and complete:
            with run.item("titles"):
                _reconcile_titles(conn, run, listed_titles)
        with run.item("counts"):
            store.refresh_counts(conn, wa_wac.CODE)
        conn.commit()
    if full and complete and not dry_run and not run.errors:
        run.counts["walk_complete"] = 1


def _due(stamp: str, known: Known, cite: str, force: bool) -> bool:
    have = known.get(cite)
    return force or have is None or have[0] != stamp or have[2] or have[1] != "current"


def _load_title(
    conn: Any,
    run: Run,
    get: Getter,
    title: wa_wac.Node,
    entry: wa_wac.Entry,
    known: Known,
    chapters: set[str] | None,
    force: bool,
    dry_run: bool,
    events: bool,
    as_of: date,
) -> bool:
    """A title's heading and chapters. The title's stamp is stored last, and only when every
    chapter under it was written, so a stopped run reads it again (finding 3)."""
    listing = _listing(get, run, entry.url)
    if listing is None:
        return False
    if not listing:
        # Every title folder holds at least the folder of its whole-title file.
        run.error(entry.url, "the title folder is empty")
        return False
    ok = True
    heading, stamp = None, None
    for sub in listing:
        node = wa_wac.node_for(sub.name)
        if node is None or not sub.is_dir or node.level != "title":
            continue
        # The folder that holds the whole-title file.
        files = _listing(get, run, sub.url)
        if files is None:
            ok = False
            continue
        head = next((f for f in files if not f.is_dir and f.url.lower().endswith(".htm")), None)
        if head is None or not _due(head.stamp, known, title.cite, force):
            continue
        if dry_run:
            run.counts["would_fetch"] += 1
        elif (raw := get(head.url, head_bytes=wa_wac.TITLE_HEAD_BYTES)) is None:
            ok = False
        else:
            try:
                heading = wa_wac.parse_title_heading(raw.payload, title.cite)
            except ValueError as err:
                run.error(head.url, str(err))
                ok = False
            else:
                stamp = head.stamp
    listed_chapters: set[str] = set()
    for sub in listing:
        node = wa_wac.node_for(sub.name)
        if node is None or node.level != "chapter" or not sub.is_dir:
            continue
        listed_chapters.add(node.cite)
        if chapters is not None and node.number not in chapters:
            continue
        ok &= _load_chapter(conn, run, get, node, sub, known, force, dry_run, events, as_of)
    if dry_run:
        return ok
    errors = len(run.errors)
    with run.item(title.cite):
        if ok and chapters is None:
            _reconcile_chapters(conn, run, title, listed_chapters)
        outcome = store.upsert_node(
            conn,
            wa_wac.CODE,
            title,
            heading=heading,
            source_url=entry.url,
            stamp=stamp if ok else None,
            run_id=run.id,
        )
        run.counts[f"nodes_{outcome}"] += 1
    conn.commit()
    return ok and len(run.errors) == errors


# The most of a chapter's sections one read may remove: more than this at once is refused and
# logged, and nothing in the chapter changes (finding 2).
MAX_REMOVED = 3
MAX_REMOVED_SHARE = 0.25


def _reconcile_chapters(conn: Any, run: Run, title: wa_wac.Node, listed: set[str]) -> None:
    stored = store.live_children(conn, wa_wac.CODE, title.cite, level="chapter")
    gone = stored - listed
    if not gone:
        return
    if len(gone) > max(MAX_REMOVED, int(len(stored) * MAX_REMOVED_SHARE)):
        raise Refused(
            f"refused to remove {len(gone)} of {len(stored)} chapters of {title.cite} at once"
        )
    nodes = store.descendant_cites(conn, wa_wac.CODE, gone)
    run.counts["nodes_removed"] += store.remove_nodes(conn, wa_wac.CODE, nodes, run.id)


def _reconcile_titles(conn: Any, run: Run, listed: set[str]) -> None:
    stored = store.live_titles(conn, wa_wac.CODE)
    gone = stored - listed
    if not gone:
        return
    if len(gone) > max(MAX_REMOVED, int(len(stored) * MAX_REMOVED_SHARE)):
        raise Refused(f"refused to remove {len(gone)} of {len(stored)} WAC titles at once")
    nodes = store.descendant_cites(conn, wa_wac.CODE, gone)
    run.counts["nodes_removed"] += store.remove_nodes(conn, wa_wac.CODE, nodes, run.id)


def _load_chapter(
    conn: Any,
    run: Run,
    get: Getter,
    chapter: wa_wac.Node,
    entry: wa_wac.Entry,
    known: Known,
    force: bool,
    dry_run: bool,
    events: bool,
    as_of: date,
) -> bool:
    """Fetch and store a chapter's changed files, then write the chapter in one item and
    commit. Returns True when every file arrived and was written."""
    listing = _listing(get, run, entry.url)
    if listing is None:
        return False
    if not listing and chapter.cite not in known:
        # The source keeps the empty folder of a chapter it no longer has (K-985).
        run.counts["chapters_empty"] += 1
        return True
    chapter_file: wa_wac.Entry | None = None
    sections: list[tuple[wa_wac.Node, wa_wac.Entry]] = []
    for f in listing:
        node = None if f.is_dir else wa_wac.node_for(f.name)
        if node is None:
            continue
        if node.level == "chapter" and node.cite == chapter.cite:
            chapter_file = f
        elif node.level == "section" and node.parent_cite == chapter.cite:
            sections.append((node, f))
    if chapter_file is None:
        named = {f.url for _, f in sections}
        rest = [f for f in listing if f.url not in named]
        if chapter.cite not in known and all(wa_wac.is_heading_name(f.name) for f in rest):
            if dry_run:
                run.counts["would_fetch"] += len(sections)
                return True
            # Some folders of dropped chapters still hold the centered headings that stood
            # between sections (WAC 110-305), and nothing else (K-1039).
            pages = [get(f.url) for _, f in sections]
            if None in pages:
                return False  # the failed fetch is already on the run
            if all(p is not None and wa_wac.is_group_heading(p.payload) for p in pages):
                run.counts["chapters_empty"] += 1
                return True
        run.error(entry.url, "no chapter file in the listing")
        return False
    chapter_due = _due(chapter_file.stamp, known, chapter.cite, force)
    due_sections = [(n, f) for n, f in sections if _due(f.stamp, known, n.cite, force)]
    if dry_run:
        run.counts["would_fetch"] += len(due_sections) + int(chapter_due)
        return True

    # Fetch: every payload is stored and committed before anything is written (rule 3).
    ok = True
    parse_failed = False
    parsed: wa_wac.Chapter | None = None
    if chapter_due:
        raw = get(chapter_file.url)
        if raw is None:
            ok = False
        else:
            try:
                parsed = wa_wac.parse_chapter(raw.payload, chapter.cite)
            except ValueError as err:
                run.error(chapter_file.url, str(err))
                ok = False
                parse_failed = True
    fetched: list[tuple[wa_wac.Node, wa_wac.Entry, RawObject]] = []
    for node, f in due_sections:
        raw = get(f.url)
        if raw is None:
            ok = False
        else:
            fetched.append((node, f, raw))
    parsed_sections: list[tuple[wa_wac.Node, wa_wac.Entry, RawObject, wa_wac.Section]] = []
    for node, f, raw in fetched:
        if (
            (parsed is None or node.cite not in parsed.sections)
            and node.cite not in known
            and wa_wac.is_group_heading(raw.payload)
        ):
            run.counts["group_headings_skipped"] += 1
            sections = [(n, e) for n, e in sections if n.cite != node.cite]
            continue
        try:
            section = wa_wac.parse_section(raw.payload, node.cite)
        except ValueError as err:
            run.error(f.url, str(err))
            ok = False
            parse_failed = True
        else:
            parsed_sections.append((node, f, raw, section))
    if parse_failed:
        return False

    # Write: the whole chapter in one item, its own stamp last.
    errors = len(run.errors)
    with run.item(chapter.cite):
        ok &= _write_chapter(
            conn,
            run,
            chapter,
            chapter_file,
            entry,
            sections,
            parsed,
            parsed_sections,
            known,
            ok,
            events,
            as_of,
        )
    conn.commit()
    return ok and len(run.errors) == errors


def _write_chapter(
    conn: Any,
    run: Run,
    chapter: wa_wac.Node,
    chapter_file: wa_wac.Entry,
    entry: wa_wac.Entry,
    sections: list[tuple[wa_wac.Node, wa_wac.Entry]],
    parsed: wa_wac.Chapter | None,
    fetched: list[tuple[wa_wac.Node, wa_wac.Entry, RawObject, wa_wac.Section]],
    known: Known,
    all_fetched: bool,
    events: bool,
    as_of: date,
) -> bool:
    ok = all_fetched
    chapter_known = chapter.cite in known
    for node, f, raw, section in fetched:
        was = known.get(node.cite)
        outcome = store.upsert_node(
            conn,
            wa_wac.CODE,
            node,
            heading=section.title,
            source_url=f.url,
            stamp=f.stamp,
            run_id=run.id,
        )
        run.counts[f"nodes_{outcome}"] += 1
        text, sha, old = store.record_text(conn, wa_wac.CODE, section, f.url, as_of, raw.id, run.id)
        run.counts[f"texts_{text}"] += 1
        if text != "unchanged" or (was is not None and was[2]):
            added, gone = store.replace_statute_refs(
                conn, wa_wac.CODE, node.cite, WA, wa_wac.statute_refs(section)
            )
            run.counts["statute_refs_added"] += added
            run.counts["statute_refs_deleted"] += gone
        payload = {"cite": node.cite, "title": section.title, "url": node.official_url}
        if events and text == "added" and chapter_known and was is None:
            _event(conn, run, "section.added", node.cite, "added", as_of, payload)
        elif events and text == "changed":
            _event(
                conn,
                run,
                "section.changed",
                node.cite,
                _change_key(old, sha, as_of),
                as_of,
                payload,
            )
    if parsed is not None:
        listed = {n.cite for n, _ in sections}
        disposed: set[str] = set()
        for d in parsed.dispositions:
            if d.cite in listed:
                continue  # a file still listed wins over a stale disposition line
            disposed.add(d.cite)
            node = wa_wac.section_node(d.cite.removeprefix("WAC "))
            was = known.get(d.cite)
            outcome = store.upsert_node(
                conn,
                wa_wac.CODE,
                node,
                heading=d.caption or None,
                source_url=entry.url,
                stamp=None,
                run_id=run.id,
                status="repealed",
                disposition=d.words,
            )
            run.counts[f"repealed_{outcome}"] += 1
            if events and was is not None and was[1] == "current" and not was[2]:
                key = _change_key(None, hashlib.sha256(d.words.encode()).digest(), as_of)
                _event(
                    conn,
                    run,
                    "section.repealed",
                    d.cite,
                    key,
                    as_of,
                    {"cite": d.cite, "title": d.caption, "disposition": d.words},
                )
        if ok:
            _remove_missing(conn, run, chapter, listed, disposed, set(parsed.sections))
    outcome = store.upsert_node(
        conn,
        wa_wac.CODE,
        chapter,
        heading=parsed.heading if parsed else None,
        source_url=chapter_file.url,
        stamp=chapter_file.stamp if ok and parsed is not None else None,
        run_id=run.id,
    )
    run.counts[f"nodes_{outcome}"] += 1
    return ok


def _remove_missing(
    conn: Any, run: Run, chapter: wa_wac.Node, listed: set[str], disposed: set[str], toc: set[str]
) -> None:
    """Remove the stored sections the chapter no longer has. Called only after the chapter
    file and every listed file were read. A section the chapter file still names is kept, and
    a read that would remove more than a few sections at once is refused (finding 2)."""
    live = store.live_sections(conn, wa_wac.CODE, chapter.cite)
    gone = live - listed - disposed
    named = gone & toc
    if named:
        run.counts["removals_kept_named"] += len(named)
        gone -= named
    if not gone:
        return
    if len(gone) > max(MAX_REMOVED, int(len(live) * MAX_REMOVED_SHARE)):
        raise Refused(
            f"refused to remove {len(gone)} of {len(live)} sections of {chapter.cite} at once"
        )
    run.counts["nodes_removed"] += store.remove_nodes(conn, wa_wac.CODE, gone, run.id)


# --- the State Register ----------------------------------------------------------------------


def load_agencies(conn: Any, run: Run, get: Getter, agencies: store.Agencies) -> None:
    raw = get(wa_wsr.AGENCIES)
    if raw is None:
        return
    rows = wa_wsr.parse_agencies(raw.payload)
    by_name = {wa_wsr.normalize_agency(r.name): r for r in rows}
    done: set[str] = set()

    def write(norm: str, depth: int = 0) -> Any:
        row = by_name[norm]
        parent_id = None
        if row.parent and depth < 5:
            parent = wa_wsr.normalize_agency(row.parent)
            if parent in by_name and parent != norm:
                parent_id = write(parent, depth + 1) if parent not in done else agencies.ids[parent]
            elif parent != norm:
                parent_id = agencies.upsert(row.parent, parent)
        done.add(norm)
        return agencies.upsert(
            row.name, norm, parent_id=parent_id, titles=row.titles, source_url=row.url
        )

    with run.item("agencies"):
        for norm in by_name:
            if norm not in done:
                write(norm)
    conn.commit()


def complete_years(conn: Any) -> set[int]:
    """The register years whose first full read finished: only those write events (rule 5)."""
    return set(load_cursor(conn, wa_wsr.ADAPTER, WA).value.get("complete_years", []))


def _mark_complete(conn: Any, year: int) -> None:
    cursor = load_cursor(conn, wa_wsr.ADAPTER, WA)
    years = sorted(set(cursor.value.get("complete_years", [])) | {year})
    save_cursor(conn, wa_wsr.ADAPTER, WA, Cursor({**cursor.value, "complete_years": years}))


def load_wsr(
    conn: Any,
    run: Run,
    get: Getter,
    *,
    years: Iterable[int] | None = None,
    since: int | None = None,
    issues: set[str] | None = None,
    only: set[str] | None = None,
    all_years: bool = False,
    force: bool = False,
    dry_run: bool = False,
    today: date | None = None,
) -> None:
    """Read the register: the agency table, then each year's issues, then the filings whose
    listing stamp changed. Without `years` a run reads this year (and last year in January);
    with `all_years` or `since` it reads every year folder the listing has, from `since` on.
    `issues` ('26-24') and `only` (filing numbers) limit the read.

    A year writes events only once a run has read all of it without an error; until then its
    filings are written silently, whatever the run's kind (rule 5)."""
    now = today or today_in_wa()
    if not dry_run:
        ensure_wac(conn)
        conn.commit()
    agencies = store.Agencies(conn, WA, run.id)
    conn.commit()
    if not dry_run:
        load_agencies(conn, run, get, agencies)
    root = _listing(get, run, wa_wsr.ROOT)
    if root is None:
        return
    folders = wa_wsr.years(root)
    if years is not None:
        wanted = set(years)
    elif since is not None or all_years:
        wanted = {y for y, _ in folders if since is None or y >= since}
    else:
        wanted = {now.year, now.year - 1} if now.month == 1 else {now.year}
    done = complete_years(conn)
    for year, entry in folders:
        if year not in wanted:
            continue
        listing = _listing(get, run, entry.url)
        if listing is None:
            continue
        events = not run.is_backfill and not dry_run and year in done
        year_ok = True
        found = wa_wsr.issues(listing, year)
        if not found and year <= now.year and year not in done:
            run.error(entry.url, "no issue in the year's folder")
            year_ok = False
        for issue, issue_entry in found:
            if issues is not None and issue not in issues:
                continue
            year_ok &= _load_issue(
                conn,
                run,
                get,
                issue,
                issue_entry,
                agencies,
                only,
                force,
                dry_run,
                events,
                now,
                first_read=year not in done,
            )
        if year_ok and issues is None and only is None and not dry_run and year not in done:
            _mark_complete(conn, year)
            run.counts["years_completed"] += 1
    for k, v in agencies.counts.items():
        run.counts[k] += v


def _load_issue(
    conn: Any,
    run: Run,
    get: Getter,
    issue: str,
    entry: wa_wsr.Entry,
    agencies: store.Agencies,
    only: set[str] | None,
    force: bool,
    dry_run: bool,
    events: bool,
    today: date,
    *,
    first_read: bool,
) -> bool:
    """Fetch and store the issue's changed filings and its contents, then write each filing in
    its own item. Returns True when every file arrived and was written."""
    listing = _listing(get, run, entry.url)
    if listing is None:
        return False
    files = wa_wsr.issue_files(listing, issue)
    published_on = wa_wsr.issue_published_on(issue)
    own = any(n.startswith(issue + "-") for n in files.filings)
    if first_read and not own and (published_on is None or published_on <= today):
        # The source makes a year's empty folders ahead of time. An issue already published has
        # filings of its own: without them the year is not read in full, or they would alert later
        # (K-985).
        run.error(entry.url, f"no filings in {issue}, which is already published")
        return False
    numbers = {n: e for n, e in files.filings.items() if only is None or n in only}
    stamps = store.filing_stamps(conn, WA, numbers)
    conn.commit()
    due = {
        n: e
        for n, e in numbers.items()
        if n.startswith(issue + "-") and (force or stamps.get(n, "") != e.stamp)
    }
    run.counts["reprints_skipped"] += sum(1 for n in numbers if not n.startswith(issue + "-"))
    if dry_run:
        run.counts["would_fetch"] += len(due)
        return True
    if not due:
        return True
    ok = True
    toc: dict[str, wa_wsr.TocRow] = {}
    toc_ok = False
    if files.toc is not None:
        raw = get(files.toc.url)
        if raw is None:
            ok = False
        else:
            try:
                toc = wa_wsr.parse_toc(raw.payload)
                toc_ok = True
            except ValueError as err:
                run.error(files.toc.url, str(err))
                ok = False
    # A filing with no contents row is retried for 60 days after its issue date, then its
    # listing stamp is kept so a filing that will never have a contents row is not fetched
    # every run for ever.
    stale = published_on is not None and (today - published_on).days > 60
    fetched = []
    for number in sorted(due):
        raw = get(due[number].url)
        if raw is None:
            ok = False
        else:
            fetched.append((number, raw))
    errors = len(run.errors)
    for number, raw in fetched:
        e = due[number]
        row = toc.get(number) if toc_ok else None
        has_contents = toc_ok and row is not None
        stamp = e.stamp if has_contents or stale else None
        if not has_contents:
            run.counts["filings_without_contents"] += 1
        errors_before = len(run.errors)
        agency_state = agencies.snapshot()
        try:
            with run.item(number):
                process_filing(
                    conn,
                    run,
                    raw,
                    number,
                    issue=issue,
                    toc=row if has_contents else None,
                    published_on=published_on if has_contents else None,
                    stamp=stamp,
                    url=e.url,
                    agencies=agencies,
                    today=today,
                    relink=force,
                    events=events,
                )
        finally:
            if len(run.errors) != errors_before:
                agencies.restore(agency_state)
    conn.commit()
    return ok and len(run.errors) == errors


def process_filing(
    conn: Any,
    run: Run,
    raw: RawObject,
    number: str,
    *,
    issue: str | None,
    toc: wa_wsr.TocRow | None,
    published_on: date | None,
    stamp: str | None,
    url: str,
    agencies: store.Agencies,
    today: date | None = None,
    relink: bool = False,
    events: bool | None = None,
) -> Any:
    """Parse one stored filing and write it with its links, its rulemaking, and its events.
    An unchanged filing writes nothing, unless `relink` (a forced read) asks for its links to be
    resolved again: a bill or statute stored since may now match. Returns the filing id."""
    filing = wa_wsr.parse_filing(raw.payload, number)
    old = store.filing_row(conn, WA, number)
    # A filing whose contents row is not available keeps the contents-derived metadata it
    # already has (finding 2), and its old stamp so it is read again (finding 1).
    if toc is None and old is not None:
        agency_id = old["agency_id"]
        published_on = old["published_on"]
        if stamp is None:
            stamp = old["stamp"]
    else:
        agency_id = _agency(filing, toc, agencies)
    facts = filing.canonical()
    canonical = dict(facts)
    canonical.update({"issue": issue, "published_on": published_on, "agency_id": str(agency_id)})
    content_hash = store.digest(canonical)
    substantive_same = False
    if old is not None:
        old_canonical = dict(facts)
        old_canonical.update(
            {
                "issue": old["issue"],
                "published_on": old["published_on"],
                "agency_id": str(old["agency_id"]),
            }
        )
        substantive_same = store.digest(old_canonical) == old["hash"]
    old_hearings = store.hearing_keys(conn, old["id"]) if old else set()
    values = {
        "issue": issue,
        "kind": filing.kind,
        "source_kind": filing.source_kind,
        "agency_id": agency_id,
        "title": filing.title,
        "summary": filing.summary,
        "filed_on": filing.filed_on,
        "published_on": published_on,
        "comments_close_on": filing.comments_close_on,
        "intended_adoption_on": filing.intended_adoption_on,
        "effective_on": filing.effective_on,
        "expires_on": filing.expires_on,
        "prior_numbers": filing.prior_numbers,
        "source_url": url,
        "source_stamp": stamp,
        "source_key": f"{wa_wsr.ADAPTER}:{number}",
        "content_hash": content_hash,
        "raw_object_id": raw.id,
        "last_run_id": run.id,
    }
    filing_id, outcome = store.upsert_filing(conn, WA, number, values)
    run.counts[f"filings_{outcome}"] += 1
    if outcome == "unchanged":
        if relink:
            _write_children(conn, run, filing_id, filing)
        return filing_id
    _write_children(conn, run, filing_id, filing)
    rulemaking_id = None
    if filing.kind in wa_wsr.RULEMAKING_KINDS:
        rulemaking_id = store.group(conn, WA, filing_id, number, filing.prior_numbers, run.id)
    else:
        conn.cursor().execute(
            "update core.rule_filings set rulemaking_id = null"
            " where id = %s and rulemaking_id is not null",
            (filing_id,),
        )
    if old and old["rulemaking_id"] and old["rulemaking_id"] != rulemaking_id:
        store.refresh_rulemaking(conn, old["rulemaking_id"], run.id)
    if not (not run.is_backfill if events is None else events):
        return filing_id
    if outcome == "changed" and old is not None and substantive_same:
        # The stored row was written without its contents row: this read repairs its contents
        # metadata, and the filing itself did not change (finding 3).
        if old["stamp"] is None:
            run.counts["filings_repaired"] += 1
        return filing_id
    occurred = filing.filed_on or today
    payload = {"number": number, "kind": filing.kind, "title": filing.title, "url": url}
    if outcome == "added":
        _event(
            conn,
            run,
            "filing.published",
            number,
            "published",
            occurred,
            payload,
            filing_id,
            rulemaking_id,
        )
    else:
        _event(
            conn,
            run,
            "filing.changed",
            number,
            _change_key(old["hash"] if old else None, content_hash, today or today_in_wa()),
            occurred,
            payload,
            filing_id,
            rulemaking_id,
        )
    for h in filing.hearings:
        key = f"{h.held_on.isoformat()}T{h.starts_at.isoformat() if h.starts_at else ''}"
        if key in old_hearings:
            continue
        key = f"{key}@{content_hash.hex()[:16]}"
        _event(
            conn,
            run,
            "hearing.scheduled",
            number,
            key,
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
        )
    return filing_id


def _agency(filing: wa_wsr.Filing, toc: wa_wsr.TocRow | None, agencies: store.Agencies) -> Any:
    """The agency a filing is shown under. The table of contents names agencies the way the
    agency table does, and lists a board's filing under the board and under its department, so
    the name that is not the filing's own agency line wins ('Board of Nursing' over 'Health,
    Department of'); else the filing's sub-agency line; else its agency line. A board met first
    on a filing gets the filing's agency as its parent."""
    parent_id = None
    main = wa_wsr.normalize_agency(filing.agency) if filing.agency else None
    if main:
        parent_id = agencies.upsert(filing.agency.title(), main)
    names = list(toc.agencies) if toc is not None else []
    if not names and filing.sub_agency:
        names = [filing.sub_agency]
    for name in names:
        norm = wa_wsr.normalize_agency(name)
        if norm != main:
            return agencies.upsert(name, norm, parent_id=parent_id)
    return parent_id


def _write_children(conn: Any, run: Run, filing_id: Any, filing: wa_wsr.Filing) -> None:
    sections = [
        {"code": wa_wac.CODE, "cite": s.cite, "action": s.action, "caption": s.caption}
        for s in filing.sections
    ]
    a, d = store.replace_set(
        conn, "rule_filing_sections", filing_id, ("code", "cite", "action"), sections
    )
    run.counts["sections_added"] += a
    cites = [(c, "authority") for c in filing.authority] + [
        (c, "implements") for c in filing.implements
    ]
    known = store.statute_nodes(conn, WA, (c for c, _ in cites))
    statutes = [
        {"jurisdiction_id": WA, "cite": c, "kind": k, "statute_node_id": known.get(c)}
        for c, k in dict.fromkeys(cites)
    ]
    a, d = store.replace_set(conn, "rule_filing_statutes", filing_id, ("cite", "kind"), statutes)
    run.counts["statutes_added"] += a
    run.counts["statutes_linked"] += sum(1 for s in statutes if s["statute_node_id"] is not None)
    bills: dict[Any, dict[str, Any]] = {}
    for mention in filing.bills:
        bill_id, how = store.resolve_bill(conn, mention)
        if bill_id is None:
            run.counts[f"bills_{how}"] += 1
            continue
        bills.setdefault(bill_id, {"bill_id": bill_id, "cited": mention.cited, "how": how})
    a, d = store.replace_set(
        conn, "rule_filing_bills", filing_id, ("bill_id",), list(bills.values())
    )
    run.counts["bills_linked"] += a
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


Fetch = Callable[[str], RawObject | None]


# --- the Federal Register ---------------------------------------------------------------------


def ensure_cfr(conn: Any) -> None:
    store.ensure_code(
        conn, us_cfr.CODE, US, us_cfr.NAME, us_cfr.SHORT, us_cfr.ADAPTER, us_cfr.ZONE, us_cfr.HOME
    )


def fr_kind(conn: Any, backfill: bool, since: date | None = None) -> str:
    """A live Federal Register run writes events only after one complete run; --backfill and
    --since are history (rule 5)."""
    loaded, _ = store.last_complete_walk(conn, us_fr.ADAPTER)
    conn.commit()
    return "backfill" if backfill or since is not None or not loaded else "live"


def cfr_kind(conn: Any, backfill: bool, since: date | None = None) -> str:
    loaded, _ = store.last_complete_walk(conn, us_cfr.ADAPTER)
    conn.commit()
    return "backfill" if backfill or since is not None or not loaded else "live"


def _normalize_fr_agency(name: str) -> str:
    text = " ".join(name.lower().split())
    text = re.sub(r"[^\w\s]", " ", text)
    words = text.split()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def _fr_agencies(
    filing: us_fr.Filing, agencies: store.Agencies, fr_ids: dict[int, Any]
) -> tuple[Any, list[Any]]:
    """Every agency the document names, in source order, with its parent; returns (lead agency
    id, all agency ids). A sub-agency named with its parent is the lead agency."""
    by_fr = {a.id: a for a in filing.agencies if a.id is not None}
    resolved: list[Any] = []

    def write(agency: us_fr.Agency, depth: int = 0) -> Any:
        if agency.id is not None and agency.id in fr_ids:
            return fr_ids[agency.id]
        parent_id = None
        if agency.parent_id is not None and depth < 8:
            if agency.parent_id in fr_ids:
                parent_id = fr_ids[agency.parent_id]
            elif agency.parent_id in by_fr and agency.parent_id != agency.id:
                parent_id = write(by_fr[agency.parent_id], depth + 1)
        norm = _normalize_fr_agency(agency.name)
        core_id = agencies.upsert(
            agency.name, norm, parent_id=parent_id, titles=(), source_url=agency.url
        )
        if agency.id is not None:
            fr_ids[agency.id] = core_id
        return core_id

    for agency in filing.agencies:
        core_id = write(agency)
        if core_id not in resolved:
            resolved.append(core_id)
    present = {a.id for a in filing.agencies if a.id is not None}
    lead = next(
        (
            fr_ids[a.id]
            for a in filing.agencies
            if a.id is not None and a.parent_id is not None and a.parent_id in present
        ),
        None,
    )
    if lead is None:
        lead = resolved[0] if resolved else None
    return lead, resolved


def _write_fr_children(
    conn: Any,
    run: Run,
    filing: us_fr.Filing,
    filing_id: Any,
    agencies: store.Agencies,
    fr_ids: dict[int, Any],
    *,
    authority_verified: bool = True,
) -> None:
    lead, agency_ids = _fr_agencies(filing, agencies, fr_ids)
    rows = us_fr.cfr_sections(filing)
    added, deleted = store.replace_set(
        conn, "rule_filing_sections", filing_id, ("code", "cite", "action"), rows
    )
    run.counts["sections_added"] += added
    run.counts["sections_deleted"] += deleted
    if authority_verified:
        cites = list(filing.authority.us_codes)
        known = store.statute_nodes(conn, US, cites)
        statutes = [
            {
                "jurisdiction_id": US,
                "cite": cite,
                "kind": "authority",
                "statute_node_id": known.get(cite),
            }
            for cite in cites
        ]
        added, deleted = store.replace_set(
            conn, "rule_filing_statutes", filing_id, ("cite", "kind"), statutes
        )
        run.counts["statutes_added"] += added
        run.counts["statutes_deleted"] += deleted
        run.counts["statutes_linked"] += sum(
            1 for row in statutes if row["statute_node_id"] is not None
        )
        bills: dict[Any, dict[str, Any]] = {}
        for law in filing.authority.public_laws:
            bill_id, how = store.resolve_public_law(conn, law.congress, law.number)
            if bill_id is None:
                run.counts[f"bills_{how}"] += 1
                continue
            bills.setdefault(bill_id, {"bill_id": bill_id, "cited": law.cite, "how": how})
        added, deleted = store.replace_set(
            conn, "rule_filing_bills", filing_id, ("bill_id",), list(bills.values())
        )
        run.counts["bills_linked"] += added
        run.counts["bills_deleted"] += deleted
    added, deleted = store.replace_filing_agencies(conn, filing_id, agency_ids)
    run.counts["filing_agencies_added"] += added
    run.counts["filing_agencies_deleted"] += deleted


def _fr_filing_values(
    filing: us_fr.Filing,
    content_hash: bytes,
    raw_object_id: int | None,
    lead_agency_id: Any,
    run: Run,
) -> dict[str, Any]:
    return {
        "issue": None,
        "kind": filing.kind,
        "source_kind": filing.type,
        "action": filing.action,
        "agency_id": lead_agency_id,
        "title": filing.title,
        "summary": filing.abstract,
        "filed_on": filing.publication_date,
        "published_on": filing.publication_date,
        "comments_close_on": filing.comments_close_on,
        "intended_adoption_on": None,
        "effective_on": filing.effective_on,
        "expires_on": None,
        "comment_url": filing.comment_url,
        "regulation_id_numbers": list(filing.regulation_id_numbers),
        "docket_ids": list(filing.docket_ids),
        "prior_numbers": [],
        "source_url": filing.html_url,
        "source_stamp": None,
        "source_key": f"{us_fr.ADAPTER}:{filing.document_number}",
        "content_hash": content_hash,
        "raw_object_id": raw_object_id,
        "last_run_id": run.id,
    }


# A span of publication dates to read, and whether it is history: what a backfill could not read is
# read again by the scheduled run, and must stay silent there too (rule 5, K-985).
Window = tuple[date, date, bool]
_PENDING = (("pending_windows", False), ("pending_history", True))


def _read_pending_fr(conn: Any) -> tuple[Cursor, set[Window]]:
    cursor = load_cursor(conn, us_fr.ADAPTER, US)
    pending: set[Window] = set()
    for key, quiet in _PENDING:
        raw = cursor.value.get(key, [])
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            try:
                lo, hi = date.fromisoformat(str(item[0])), date.fromisoformat(str(item[1]))
            except ValueError:
                continue
            if lo <= hi:
                pending.add((lo, hi, quiet))
    return cursor, pending


def _write_pending_fr(conn: Any, resolved: set[Window], failures: set[Window]) -> None:
    """Take the spans this run read out of the cursor and put those it could not read in. The
    cursor is read again under a lock: a backfill takes hours, and a live run may save its own
    spans meanwhile."""
    conn.cursor().execute("select pg_advisory_xact_lock(hashtext('us-fr cursor'))")
    cursor, saved = _read_pending_fr(conn)
    pending = (saved - resolved) | failures
    value = dict(cursor.value)
    for key, history in _PENDING:
        spans = [[lo.isoformat(), hi.isoformat()] for lo, hi, q in sorted(pending) if q is history]
        if spans:
            value[key] = spans
        else:
            value.pop(key, None)
    if value != cursor.value or pending != saved:
        save_cursor(conn, us_fr.ADAPTER, US, Cursor(value))
    conn.commit()


def _owed_to_live(conn: Any) -> list[tuple[date, date]]:
    _, saved = _read_pending_fr(conn)
    conn.commit()
    return [(lo, hi) for lo, hi, quiet in saved if not quiet]


def _fr_gap(
    documents: list[us_fr.Document], count: int, lo: date, hi: date, retry: bool = False
) -> str | None:
    """Why the documents received are not the whole answer for [lo, hi], or None (K-985). No
    document at all is believed for a week or less that the next days' runs read again, but not
    for a span saved because it could not be read, unless it is a weekend."""
    if any(not lo <= d.publication_date <= hi for d in documents):
        return f"documents published outside {lo} to {hi}"
    got = len({d.document_number for d in documents})
    if got < count:
        return f"{got} of {count} documents received"
    days = (hi - lo).days
    weekend = all((lo + timedelta(days=n)).weekday() >= 5 for n in range(min(days, 7) + 1))
    if not got and retry and not weekend:
        return f"no document in dates saved to be read again, {lo} to {hi}"
    if not got and days >= us_fr.LIVE_DAYS:
        return f"no document in more than a week, {lo} to {hi}"
    return None


def load_fr(
    conn: Any,
    run: Run,
    get: Getter,
    *,
    since: date | None = None,
    until: date | None = None,
    force: bool = False,
    dry_run: bool = False,
    today: date | None = None,
) -> None:
    """Walk the Federal Register's rule documents by publication date window, read the full text
    of each new or changed document, and write its filing, agencies, links, and rulemaking.
    Returns nothing on a changed or failed fetch without writing that filing, so the next run
    retries it (rules 3 and 4). Failed publication windows and documents are kept in the adapter
    cursor and retried outside the rolling live interval; those a backfill could not read are kept
    apart and write no events (K-985)."""
    as_of = today or us_fr.today_in_zone()
    end = until or as_of
    if since is not None:
        start = since
    elif run.is_backfill:
        start = us_fr.DEFAULT_BACKFILL_START
    else:
        start = end - timedelta(days=us_fr.LIVE_DAYS - 1)
    if start > end:
        return
    if not dry_run:
        ensure_cfr(conn)
        conn.commit()
    loaded, _ = store.last_complete_walk(conn, us_fr.ADAPTER)
    conn.commit()
    events = not run.is_backfill and not dry_run and loaded
    agencies = store.Agencies(conn, US, run.id)
    conn.commit()
    _, saved_pending = _read_pending_fr(conn)
    fr_ids: dict[int, Any] = {}
    # This run's own dates first: a document that is also in a span of history is new to a live run.
    first = (start, end, not events)
    # A silent run leaves what a live run could not read to the next live run, which alerts.
    retry = {w for w in saved_pending if events or w[2]} - {first}
    pending: list[Window] = [first, *sorted(retry, key=lambda w: (w[2], w))]
    failures: set[Window] = set()
    resolved: set[Window] = set()
    had_error = False
    try:
        while pending:
            lo, hi, quiet = pending.pop(0)
            alerting = events and not quiet
            url = us_fr.list_url(lo, hi)
            raw = get(url, headers={"Accept": "application/json"})
            if raw is None:
                failures.add((lo, hi, quiet))
                had_error = True
                continue
            try:
                page = us_fr.parse_page(raw.payload)
            except ValueError as err:
                run.error(url, str(err))
                failures.add((lo, hi, quiet))
                had_error = True
                continue
            if page.count >= 10000 and lo < hi:
                mid = lo + (hi - lo) // 2
                pending[0:0] = [(lo, mid, quiet), (mid + timedelta(days=1), hi, quiet)]
                resolved.add((lo, hi, quiet))
                continue
            documents = list(page.documents)
            count = page.count
            next_url = page.next_page_url
            pages_ok = True
            while next_url is not None:
                raw_next = get(next_url, headers={"Accept": "application/json"})
                if raw_next is None:
                    pages_ok = False
                    break
                try:
                    next_page = us_fr.parse_page(raw_next.payload)
                except ValueError as err:
                    run.error(next_url, str(err))
                    pages_ok = False
                    break
                documents.extend(next_page.documents)
                count = next_page.count
                next_url = next_page.next_page_url
            if pages_ok and (
                gap := _fr_gap(documents, count, lo, hi, (lo, hi, quiet) in saved_pending)
            ):
                run.error(url, gap)
                pages_ok = False
            if not pages_ok:
                failures.add((lo, hi, quiet))
                had_error = True
                continue
            # What a live run could not read must alert when it is read, so a silent run leaves it.
            owed = [] if events or dry_run else _owed_to_live(conn)
            for doc in documents:
                if any(a <= doc.publication_date <= b for a, b in owed):
                    run.counts["left_to_live_run"] += 1
                    continue
                if not us_fr.is_rule_related_notice(doc):
                    run.counts["notices_skipped"] += 1
                    continue
                filing = us_fr.to_filing(doc)
                content_hash = store.digest(filing.canonical())
                old = store.filing_row(conn, US, filing.document_number)
                unchanged = old is not None and old["hash"] == content_hash
                if unchanged and not force:
                    run.counts["filings_unchanged"] += 1
                    continue
                if dry_run:
                    run.counts["documents"] += 1
                    if filing.full_text_xml_url:
                        run.counts["would_fetch"] += 1
                    continue
                full_raw = None
                xml_url = filing.full_text_xml_url
                if xml_url:
                    full_raw = get(xml_url, headers={"Accept": "application/xml"})
                    if full_raw is None:
                        failures.add((doc.publication_date, doc.publication_date, quiet))
                        had_error = True
                        continue
                    try:
                        filing = filing.with_authority(us_fr.parse_authority_xml(full_raw.payload))
                    except ValueError as err:
                        run.error(xml_url, str(err))
                        failures.add((doc.publication_date, doc.publication_date, quiet))
                        had_error = True
                        continue
                errors_before = len(run.errors)
                agency_state = agencies.snapshot()
                fr_state = dict(fr_ids)
                try:
                    with run.item(filing.document_number):
                        lead_agency_id: Any = None
                        if filing.agencies:
                            lead_agency_id, _ = _fr_agencies(filing, agencies, fr_ids)
                        raw_object_id = (
                            full_raw.id
                            if full_raw is not None
                            else (old["raw_object_id"] if old is not None else None)
                        )
                        values = _fr_filing_values(
                            filing,
                            content_hash,
                            raw_object_id,
                            lead_agency_id,
                            run,
                        )
                        filing_id, outcome = store.upsert_filing(
                            conn, US, filing.document_number, values
                        )
                        run.counts[f"filings_{outcome}"] += 1
                        if outcome == "unchanged" and not force:
                            continue
                        _write_fr_children(
                            conn,
                            run,
                            filing,
                            filing_id,
                            agencies,
                            fr_ids,
                            authority_verified=full_raw is not None or old is None,
                        )
                        rulemaking_id = store.group_fr(
                            conn,
                            US,
                            filing_id,
                            filing.document_number,
                            filing.publication_date,
                            list(filing.regulation_id_numbers),
                            list(filing.docket_ids),
                            run.id,
                        )
                        if old is not None and (
                            old["rulemaking_id"] != rulemaking_id
                            or old["rins"] != list(filing.regulation_id_numbers)
                            or old["dockets"] != list(filing.docket_ids)
                        ):
                            affected = {
                                r for r in (old["rulemaking_id"], rulemaking_id) if r is not None
                            }
                            if affected:
                                result = store.reconcile_fr_rulemakings(
                                    conn, US, affected, filing_id, run.id
                                )
                                if result is not None:
                                    rulemaking_id = result
                        if alerting and outcome == "added":
                            _event(
                                conn,
                                run,
                                "filing.published",
                                filing.document_number,
                                "published",
                                filing.publication_date,
                                {
                                    "number": filing.document_number,
                                    "kind": filing.kind,
                                    "title": filing.title,
                                    "url": filing.html_url,
                                },
                                filing_id,
                                rulemaking_id,
                                jurisdiction_id=US,
                            )
                        elif alerting and outcome == "changed" and old is not None:
                            _event(
                                conn,
                                run,
                                "filing.changed",
                                filing.document_number,
                                _change_key(old["hash"], content_hash, as_of),
                                filing.publication_date,
                                {
                                    "number": filing.document_number,
                                    "kind": filing.kind,
                                    "title": filing.title,
                                    "url": filing.html_url,
                                },
                                filing_id,
                                rulemaking_id,
                                jurisdiction_id=US,
                            )
                finally:
                    if len(run.errors) != errors_before:
                        agencies.restore(agency_state)
                        fr_ids.clear()
                        fr_ids.update(fr_state)
                if len(run.errors) != errors_before:
                    failures.add((doc.publication_date, doc.publication_date, quiet))
                    had_error = True
            resolved.add((lo, hi, quiet))
    finally:
        for key, value in agencies.counts.items():
            run.counts[key] += value
    if not dry_run:
        _write_pending_fr(conn, resolved, failures)
    if not dry_run and not had_error and not run.errors:
        run.counts["walk_complete"] = 1


# --- the Code of Federal Regulations ----------------------------------------------------------


def _cfr_node_same(
    stored: dict[str, tuple[store.NodeRow, bytes | None]],
    node: us_cfr.Node,
    heading: str | None,
    source_url: str,
) -> bool:
    """Whether `store.upsert_node` would write nothing for this node."""
    if node.cite not in stored:
        return False
    outcome, _ = store.compare_node(
        stored[node.cite][0], node, heading=heading, source_url=source_url, stamp=None
    )
    return outcome == "unchanged"


def load_cfr(
    conn: Any,
    run: Run,
    get: Getter,
    *,
    since: date | None = None,
    titles: set[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    today: date | None = None,
) -> None:
    """Read the ECFR root, then each title whose folder stamp changed (all with force or
    backfill), streaming its XML into rule_nodes, rule_texts, and rule_statute_refs. A title's
    stored rows are read once, a page at a time, and a node or section equal to them makes no
    trip to the database: one trip per section took hours (K-1120)."""
    as_of = today or us_fr.today_in_zone()
    if not dry_run:
        ensure_cfr(conn)
        conn.commit()
    loaded, _ = store.last_complete_walk(conn, us_cfr.ADAPTER)
    conn.commit()
    events = not run.is_backfill and not dry_run and loaded
    stamps = store.title_stamps(conn, us_cfr.CODE)
    conn.commit()
    root_raw = get(us_cfr.ROOT, headers={"Accept": "application/json"})
    if root_raw is None:
        return
    had_error = False
    try:
        folders = us_cfr.parse_root(root_raw.payload)
    except ValueError as err:
        run.error(us_cfr.ROOT, str(err))
        return
    for folder in folders:
        cite = f"{folder.title} CFR"
        if titles is not None and str(folder.title) not in titles:
            continue
        if since is not None:
            modified = us_cfr.stamp_date(folder.last_modified)
            if modified is None or modified < since:
                continue
        if not force and stamps.get(cite) == folder.last_modified:
            continue
        if dry_run:
            run.counts["would_fetch"] += 1
            continue
        folder_raw = get(folder.link, headers={"Accept": "application/json"})
        if folder_raw is None:
            had_error = True
            continue
        try:
            file = us_cfr.parse_folder(folder_raw.payload)
        except ValueError as err:
            run.error(folder.link, str(err))
            had_error = True
            continue
        xml_raw = get(file.link)
        if xml_raw is None:
            had_error = True
            continue
        title_known = cite in stamps
        try:
            summary = us_cfr.validate_title(xml_raw.payload, folder.title)
        except ValueError as err:
            run.error(file.link, str(err))
            had_error = True
            continue
        stored_sections = store.live_title_sections(conn, us_cfr.CODE, cite)
        gone_sections = stored_sections - summary.sections
        if gone_sections and len(gone_sections) > max(
            MAX_REMOVED, int(len(stored_sections) * MAX_REMOVED_SHARE)
        ):
            run.error(
                file.link,
                f"refused to remove {len(gone_sections)} of {len(stored_sections)}"
                f" sections of {cite} at once",
            )
            had_error = True
            continue
        # Everything the walk will compare, for this title only. The commit keeps no transaction
        # open while the XML is parsed.
        stored = store.stored_state(conn, us_cfr.CODE, summary.sections | summary.nodes)
        stored_refs = store.stored_statute_refs(conn, us_cfr.CODE, summary.nodes)
        conn.commit()
        errors_before = len(run.errors)
        seen: set[str] = set()
        title_node: us_cfr.Node | None = None
        try:
            for event in us_cfr.walk_title(xml_raw.payload, folder.title):
                if isinstance(event, us_cfr.Node):
                    if event.level == "title":
                        title_node = event
                        continue
                    first = event.cite not in seen
                    seen.add(event.cite)
                    refs = us_cfr.statute_refs(event)
                    if (
                        first
                        and _cfr_node_same(stored, event, event.heading, file.link)
                        and stored_refs.get(event.cite, set()) == refs
                    ):
                        run.counts["nodes_unchanged"] += 1
                        run.counts["statute_refs_added"] += 0  # the run log still shows both
                        run.counts["statute_refs_deleted"] += 0
                        continue
                    with run.item(event.cite):
                        outcome = store.upsert_node(
                            conn,
                            us_cfr.CODE,
                            event,
                            heading=event.heading,
                            source_url=file.link,
                            stamp=None,
                            run_id=run.id,
                        )
                        run.counts[f"nodes_{outcome}"] += 1
                        if event.level == "chapter":
                            added, deleted = store.replace_statute_refs(
                                conn, us_cfr.CODE, event.cite, US, refs
                            )
                            run.counts["statute_refs_added"] += added
                            run.counts["statute_refs_deleted"] += deleted
                else:
                    first = event.cite not in seen
                    seen.add(event.cite)
                    if (
                        first
                        and _cfr_node_same(stored, event.node, event.title or None, file.link)
                        and stored[event.cite][1] == store.text_hash(event)
                    ):
                        run.counts["nodes_unchanged"] += 1
                        run.counts["texts_unchanged"] += 1
                        continue
                    with run.item(event.cite):
                        outcome = store.upsert_node(
                            conn,
                            us_cfr.CODE,
                            event.node,
                            heading=event.title or None,
                            source_url=file.link,
                            stamp=None,
                            run_id=run.id,
                        )
                        run.counts[f"nodes_{outcome}"] += 1
                        text_outcome, sha, old_sha = store.record_text(
                            conn, us_cfr.CODE, event, file.link, as_of, xml_raw.id, run.id
                        )
                        run.counts[f"texts_{text_outcome}"] += 1
                        payload = {
                            "cite": event.cite,
                            "title": event.title,
                            "url": event.node.official_url,
                        }
                        if events and event.cite not in stored and title_known:
                            _event(
                                conn,
                                run,
                                "section.added",
                                event.cite,
                                "added",
                                as_of,
                                payload,
                                jurisdiction_id=US,
                            )
                        elif events and text_outcome == "changed":
                            _event(
                                conn,
                                run,
                                "section.changed",
                                event.cite,
                                _change_key(old_sha, sha, as_of),
                                as_of,
                                payload,
                                jurisdiction_id=US,
                            )
        except ValueError as err:
            run.error(file.link, str(err))
            had_error = True
            continue
        if title_node is None or len(run.errors) != errors_before:
            had_error = True
            continue
        with run.item(cite):
            outcome = store.upsert_node(
                conn,
                us_cfr.CODE,
                title_node,
                heading=title_node.heading,
                source_url=file.link,
                stamp=folder.last_modified,
                run_id=run.id,
            )
            run.counts[f"nodes_{outcome}"] += 1
            gone = store.live_title_nodes(conn, us_cfr.CODE, cite) - seen
            if gone:
                run.counts["nodes_removed"] += store.remove_nodes(conn, us_cfr.CODE, gone, run.id)
            store.refresh_cfr_counts(conn, us_cfr.CODE, cite)
        conn.commit()
    if not dry_run and not had_error and not run.errors and since is None and titles is None:
        run.counts["walk_complete"] = 1
