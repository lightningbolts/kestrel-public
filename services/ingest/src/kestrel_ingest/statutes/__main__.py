"""Read the Revised Code of Washington and the United States Code, and link the bills that
change them (K-168, K-561, K-577; decisions 0599, 0602, and 0613).

    python -m kestrel_ingest.statutes rcw [--offline] [--titles 49,82A] [--max-files N] [--force]
    python -m kestrel_ingest.statutes us-code [--offline] [--titles 1,42] [--max-titles N] [--force]
    python -m kestrel_ingest.statutes links
    python -m kestrel_ingest.statutes check [--session 2025-2026]
    python -m kestrel_ingest.statutes child-counts [--only ky,ca]

`rcw` is one ingest.runs row (adapter wa-rcw, kind live). It walks the Code Reviser's directory
tree on lawfilesext.leg.wa.gov: the RCW folder, each title's folder, and each chapter's folder.
Every listing and every file goes to R2 with its ingest.raw_objects row before it is parsed
(rule 3). A file is fetched only when its listing stamp (date and size) differs from the stored
node's; changed files and chapter listings are fetched through `PoliteClient` (keep-alive, gzip,
shared host pacing, decision 0613) in bounded batches and committed folder by folder, so a stopped
run picks up where it left off. Only a complete walk (every title, no cap, no failed listing)
marks the nodes the source stopped listing as removed. The run ends by rebuilding the links.
A full run first reads the Code Reviser's RcwPublishInfo.xml and stops there when its currency
date matches the one the newest complete, error-free walk saw (decision 0613); `--force`,
`--titles`, and `--max-files` always walk.

`us-code` reads the Office of the Law Revision Counsel's download page (adapter us-code, kind
live) and then only the title zips whose release point changed (K-561). Every zip goes to R2 and
ingest.raw_objects before it is read. One title is about 40 KB to 7 MB; the next title zip is
prefetched while the current title is parsed and batch-written into the same nodes and statutes
rows the RCW uses.

`links` rebuilds core.statute_bill_links for Washington, the U.S. Code and the states from the bill
sections, then the activity rollup for every jurisdiction; the worker runs it daily, after the day's
text jobs. It reads only the bill versions that changed since each code's links were built
(decision 0917); --full reads them all, --max-mb caps the bodies one run reads. `check`
prints the cites amended in a session's bill versions with no stored statute (the spec's
acceptance check for Current law) and exits 1 if there are any. `child-counts` stores each node's
number of live children for codes loaded before K-709, one jurisdiction and one commit at a time;
every load's finish keeps it current after that (decision 0690).

--offline re-parses the newest stored payloads with no fetch. --force fetches every file even
when its stamp is unchanged (a parser fix).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import threading
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.rawstore import (
    RawObject,
    RawStore,
    latest_raw_row,
    object_key,
    raw_from_row,
    record_raw,
    store_payload,
)
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_state, ensure_us
from kestrel_ingest.statutes import parallel, store, us_code, wa_rcw
from kestrel_ingest.statutes.blank_text import is_blank, too_many_blank
from kestrel_ingest.statutes.cut_text import looks_cut
from kestrel_ingest.statutes.states import FetchUnit, prepare_unit, registry

WA = store.WA
US = store.US


def current_session(today: date | None = None) -> str:
    """Washington's biennium on `today` (Pacific): it starts in odd years, 2025-2026, 2027-2028.
    Computed, not written in, so the default never goes stale (K-684)."""
    today = today or datetime.now(ZoneInfo("America/Los_Angeles")).date()
    start = today.year if today.year % 2 else today.year - 1
    return f"{start}-{start + 1}"


# The two built-in codes' web rows (K-652). A state adapter supplies its own from its registry
# entry; these mirror the Washington and U.S. Code constants in apps/web/lib/data/statutes.ts.
WA_CODE = {
    "abbr": "wa",
    "jurisdiction_id": WA,
    "name": "Revised Code of Washington",
    "short": "RCW",
    "prefix": "RCW",
    "slug_prefix": "RCW",
    "source": wa_rcw.ADAPTER,
    "time_zone": "America/Los_Angeles",
    "home_url": "https://app.leg.wa.gov/rcw/",
}
US_CODE = {
    "abbr": "us",
    "jurisdiction_id": US,
    "name": "United States Code",
    "short": "U.S. Code",
    "prefix": "U.S.C.",
    "slug_prefix": "US",
    "source": us_code.ADAPTER,
    "time_zone": "America/New_York",
    "home_url": "https://uscode.house.gov/",
}
RCW_WORKERS = 4
US_CODE_WORKERS = 2

Get = Callable[[str], RawObject | None]
GetMany = Callable[[Sequence[str]], dict[str, RawObject | None]]
IterPrefetched = Callable[[Sequence[str]], Iterator[tuple[str, RawObject | None]]]


class FetchFailed(Exception):
    """The source answered something other than 200."""


@dataclass(frozen=True)
class _Fetched:
    url: str
    status: int
    media_type: str | None
    payload: bytes
    sha256: bytes
    key: str


class StatuteLoader:
    """Fetches statute payloads through `PoliteClient` (keep-alive, gzip, shared pacing) and
    stores them to R2 + `ingest.raw_objects` before returning them for parsing (rule 3)."""

    def __init__(
        self,
        conn: Any,
        raw_store: RawStore,
        run: Run,
        source: str,
        client: Any | None,
    ) -> None:
        self.conn = conn
        self.store = raw_store
        self.run = run
        self.source = source
        self.client = client
        self._raw_lock = threading.Lock()

    def _get_ok(
        self, url: str, headers: dict[str, str] | None = None, display_url: str | None = None
    ) -> Any:
        """A GET that fails on any answer but 200. `PoliteClient` returns 4xx and 5xx answers
        instead of raising (the old `Fetcher` raised), and an error page parsed as a section would
        replace the stored text and its stamp, so it would never be fetched again. `display_url`
        is the key-free URL to name in an error (a keyed request's URL must not be logged)."""
        assert self.client is not None
        resp = self.client.get(url, headers=headers) if headers else self.client.get(url)
        if resp.status != 200:
            raise FetchFailed(f"{display_url or url}: HTTP {resp.status}")
        return resp

    def _fetch_and_put(self, url: str) -> _Fetched:
        resp = self._get_ok(url)
        digest = hashlib.sha256(resp.body).digest()
        key = object_key(digest.hex())
        self.store.put(key, resp.body)
        return _Fetched(url, resp.status, resp.media_type, resp.body, digest, key)

    def _record_many(self, fetched: Sequence[_Fetched]) -> list[RawObject]:
        if not fetched:
            return []
        cur = self.conn.cursor()
        out: list[RawObject] = []
        for start in range(0, len(fetched), 250):
            chunk = fetched[start : start + 250]
            values = ",".join(["(%s, %s, %s, %s, %s, %s, %s, %s)"] * len(chunk))
            params: list[Any] = []
            for item in chunk:
                params.extend(
                    [
                        self.run.id,
                        self.source,
                        item.url,
                        item.status,
                        item.media_type,
                        len(item.payload),
                        item.sha256,
                        item.key,
                    ]
                )
            cur.execute(
                "insert into ingest.raw_objects"
                " (run_id, source, url, http_status, media_type, bytes, sha256, object_key)"
                f" values {values} returning id",
                params,
            )
            ids = [r[0] for r in cur.fetchall()]
            for raw_id, item in zip(ids, chunk, strict=True):
                out.append(RawObject(raw_id, item.url, item.sha256, item.payload))
                self.run.counts["fetched"] += 1
                self.run.counts["fetched_bytes"] += len(item.payload)
        self.conn.commit()
        return out

    def get(self, url: str) -> RawObject | None:
        if self.client is None:
            raw = self._stored(url)
            if raw is None:
                self.run.error(url, "offline: no stored payload")
            else:
                self.run.counts["reused"] += 1
            return raw
        try:
            resp = self._get_ok(url)
        except Exception as err:
            self.run.error(url, f"{type(err).__name__}: {err}")
            return None
        with self._raw_lock:  # host threads share the connection (K-692)
            raw = record_raw(
                self.conn,
                self.store,
                self.run.id,
                self.source,
                url,
                resp.body,
                resp.status,
                resp.media_type,
            )
            self.conn.commit()
        self.run.counts["fetched"] += 1
        self.run.counts["fetched_bytes"] += len(resp.body)
        return raw

    def _stored(self, url: str) -> RawObject | None:
        """The newest stored payload. Host threads share the one connection (K-678 lanes), so
        the query holds the lock; the object is read outside it (K-687)."""
        with self._raw_lock:
            row = latest_raw_row(self.conn, url)
            # End the read's transaction: a load reads for hours on this connection and wrote
            # nothing else, and an open snapshot that long held back vacuum and the deploy's
            # locks on 2026-12-09 (K-698). Its only writes, raw rows, commit as they are made.
            self.conn.commit()
        return raw_from_row(self.store, url, row)

    def fetch_unit(
        self,
        unit: FetchUnit,
        *,
        prepare: Callable[[FetchUnit], tuple[str, dict[str, str]]] | None = None,
        fallback: Callable[[FetchUnit, StatuteLoader], RawObject | None] | None = None,
    ) -> RawObject | None:
        """Fetch one planned unit; on a 404 (or no stored page offline), try the code's fallback.

        A source can link a file it has not posted yet: Idaho's 2026 chapter 44-28 lists its
        whole-chapter PDF, which answers 404, while each section has its own page. `fallback`
        (a code's `fetch_fallback`) reads the same text another way through this loader, so
        every page it reads is stored first (rule 3); it returns one object for the parser, or
        None. A fallback that works records no error for the missing file (K-692).
        """
        raw, message = self._fetch(unit, prepare)
        if raw is not None:
            return raw
        if fallback is not None and (self.client is None or ": HTTP 404" in (message or "")):
            found = fallback(unit, self)
            if found is not None:
                self.run.counts["units_fallback"] += 1
                return found
        self.run.error(unit.url, message or "no payload")
        return None

    def _fetch(
        self,
        unit: FetchUnit,
        prepare: Callable[[FetchUnit], tuple[str, dict[str, str]]] | None,
    ) -> tuple[RawObject | None, str | None]:
        """Fetch one planned unit, live or from the newest stored payload (offline).

        A POST unit (a page that loads its text by POST) goes through `PoliteClient.post`, with
        the same robots.txt check, User-Agent, and host pacing as a GET. `prepare` may add a
        secret to the request URL or headers; the payload is still recorded under the unit's
        key-free `url` (rule 3). Every payload reaches R2 and `ingest.raw_objects` before the
        parser sees it; the lock keeps the one connection safe while host threads fetch at the
        same time.
        """
        if self.client is None:
            raw = self._stored(unit.url)
            if raw is None:
                return None, "offline: no stored payload"
            self.run.counts["reused"] += 1
            return raw, None
        url, headers = prepare(unit) if prepare is not None else (unit.url, unit.request_headers)
        try:
            if unit.method.upper() == "POST":
                resp = self.client.post(
                    url,
                    unit.body or b"",
                    "application/x-www-form-urlencoded",
                    headers=headers,
                )
                if resp.status != 200:
                    raise FetchFailed(f"{unit.url}: HTTP {resp.status}")
            else:
                resp = self._get_ok(url, headers, unit.url)
        except Exception as err:
            # A keyed request's URL may appear in the error text; log the key-free URL only.
            return None, f"{type(err).__name__}: {err}".replace(url, unit.url)
        # The upload runs outside the lock, so a host's fetch threads upload at once; only the
        # row on the shared connection waits for the lock (K-679).
        store_payload(self.store, resp.body)
        with self._raw_lock:
            raw = record_raw(
                self.conn,
                self.store,
                self.run.id,
                self.source,
                unit.url,
                resp.body,
                resp.status,
                resp.media_type,
                stored=True,
            )
            self.conn.commit()
        self.run.counts["fetched"] += 1
        self.run.counts["fetched_bytes"] += len(resp.body)
        return raw, None

    def get_many(
        self, urls: Sequence[str], *, workers: int = RCW_WORKERS
    ) -> dict[str, RawObject | None]:
        if not urls:
            return {}
        if self.client is None or len(urls) == 1 or workers <= 1:
            return {url: self.get(url) for url in urls}
        out: dict[str, RawObject | None] = {}
        succeeded: list[_Fetched] = []
        with ThreadPoolExecutor(max_workers=min(workers, len(urls))) as pool:
            futures = [(url, pool.submit(self._fetch_and_put, url)) for url in urls]
            for url, fut in futures:
                try:
                    succeeded.append(fut.result())
                except Exception as err:
                    self.run.error(url, f"{type(err).__name__}: {err}")
                    out[url] = None
        for raw in self._record_many(succeeded):
            out[raw.url] = raw
        return out

    def iter_prefetched(
        self, urls: Sequence[str], *, workers: int = US_CODE_WORKERS
    ) -> Iterator[tuple[str, RawObject | None]]:
        """Yield `(url, RawObject | None)` in order while keeping up to `workers` fetches
        in flight ahead of the caller's parsing and DB writes."""
        if not urls:
            return
        if self.client is None or len(urls) == 1 or workers <= 1:
            for url in urls:
                yield url, self.get(url)
            return
        in_flight: deque[tuple[str, Future[_Fetched]]] = deque()
        it = iter(urls)
        with ThreadPoolExecutor(max_workers=min(workers, len(urls))) as pool:
            for _ in range(min(workers, len(urls))):
                nxt = next(it, None)
                if nxt is not None:
                    in_flight.append((nxt, pool.submit(self._fetch_and_put, nxt)))
            while in_flight:
                url, fut = in_flight.popleft()
                nxt = next(it, None)
                if nxt is not None:
                    in_flight.append((nxt, pool.submit(self._fetch_and_put, nxt)))
                try:
                    fetched = fut.result()
                except Exception as err:
                    self.run.error(url, f"{type(err).__name__}: {err}")
                    yield url, None
                    continue
                raw = self._record_many([fetched])[0]
                yield url, raw


@dataclass
class Walk:
    conn: Any
    run: Run
    get: Get
    commit: Callable[[], None]
    get_many: GetMany | None = None
    force: bool = False
    max_files: int | None = None
    stamps: dict[str, str | None] = field(default_factory=dict)
    seen: set[str] = field(default_factory=set)
    touched: set[str] = field(default_factory=set)
    files: int = 0
    complete: bool = True

    def _fetch_many(self, urls: Sequence[str]) -> dict[str, RawObject | None]:
        if not urls:
            return {}
        if self.get_many is not None:
            return self.get_many(urls)
        return {url: self.get(url) for url in urls}

    def _parse_listing(self, url: str, raw: RawObject | None) -> list[wa_rcw.Entry] | None:
        if raw is None:
            self.complete = False
            return None
        try:
            return wa_rcw.parse_listing(raw.payload, url)
        except wa_rcw.RcwParseError as err:
            self.run.error(url, str(err))
            self.complete = False
            return None

    def listing(self, url: str) -> list[wa_rcw.Entry] | None:
        return self._parse_listing(url, self.get(url))

    def _process_files(self, items: Sequence[tuple[wa_rcw.Entry, wa_rcw.Node]]) -> None:
        to_fetch: list[tuple[wa_rcw.Entry, wa_rcw.Node]] = []
        for entry, node in items:
            self.seen.add(node.cite)
            if not self.force and self.stamps.get(node.cite) == entry.stamp:
                self.run.counts["files_unchanged"] += 1
                continue
            if self.max_files is not None and self.files >= self.max_files:
                self.complete = False
                self.run.counts["files_deferred"] += 1
                continue
            self.files += 1
            to_fetch.append((entry, node))

        if not to_fetch:
            return

        fetched = self._fetch_many([entry.url for entry, _ in to_fetch])
        statute_rows: list[tuple[wa_rcw.Section, str, int | None]] = []
        node_rows: list[tuple[store.StatuteNode, str | None, str, str | None, int]] = []
        updated_stamps: list[tuple[str, str]] = []

        for entry, node in to_fetch:
            raw = fetched.get(entry.url)
            if raw is None:
                self.complete = False
                continue
            if node.level == "section" and wa_rcw.is_heading_file(raw.payload):
                self.run.counts["heading_files"] += 1
                continue
            with self.run.item(node.cite):
                if node.level == "section":
                    section = wa_rcw.parse_section(raw.payload, node.cite)
                    heading: str | None = section.title
                    statute_rows.append((section, entry.url, raw.id))
                else:
                    heading = wa_rcw.parse_heading(raw.payload)
                node_rows.append((node, heading, entry.url, entry.stamp, node.depth))
                updated_stamps.append((node.cite, entry.stamp))

        if statute_rows:
            s_counts, touched = store.record_statutes_batch(
                self.conn, WA, statute_rows, self.run.id
            )
            for outcome, n in s_counts.items():
                if n:
                    self.run.counts["statutes_" + outcome] += n
            self.touched.update(touched)
        if node_rows:
            n_counts = store.upsert_nodes_batch(self.conn, WA, node_rows, self.run.id)
            for outcome, n in n_counts.items():
                if n:
                    self.run.counts["nodes_" + outcome] += n
            for cite, stamp in updated_stamps:
                self.stamps[cite] = stamp

    def folder(self, url: str, *, prefetched_raw: RawObject | None = None) -> None:
        """A title's folder: its title folder and its chapter folders, or a chapter's or the
        title's own folder: its files."""
        entries = (
            self._parse_listing(url, prefetched_raw)
            if prefetched_raw is not None
            else self.listing(url)
        )
        if entries is None:
            return
        subdirs: list[wa_rcw.Entry] = []
        files: list[tuple[wa_rcw.Entry, wa_rcw.Node]] = []
        for e in entries:
            node = wa_rcw.node_for(e.name)
            if node is None:
                continue
            if e.is_dir:
                subdirs.append(e)
            else:
                files.append((e, node))

        if files:
            self._process_files(files)
        if subdirs:
            prefetched = self._fetch_many([d.url for d in subdirs])
            for d in subdirs:
                raw = prefetched.get(d.url)
                if raw is None:
                    self.complete = False
                    continue
                self.folder(d.url, prefetched_raw=raw)
        self.commit()


def load_rcw(
    conn: Any,
    run: Run,
    get: Get,
    *,
    get_many: GetMany | None = None,
    titles: set[str] | None = None,
    max_files: int | None = None,
    force: bool = False,
    commit: Callable[[], None] | None = None,
) -> Walk:
    """`titles` ('49', '82A') limits the walk (tests, and a quick re-read of one title)."""
    ensure_state(conn, "wa")
    walk = Walk(
        conn,
        run,
        get,
        commit or (lambda: None),
        get_many=get_many,
        force=force,
        max_files=max_files,
        stamps=store.stamps(conn, WA),
    )
    published: int | None = None
    if not force and titles is None and max_files is None:
        info = get(wa_rcw.PUBLISH_INFO)
        published = wa_rcw.parse_publish_date(info.payload) if info is not None else None
        if published is not None:
            run.counts["rcw_published"] = published
            if published == store.last_clean_rcw_publish_date(conn):
                run.counts["walk_skipped"] = 1
                return walk
    root = walk.listing(wa_rcw.ROOT)
    if root is None:
        raise RuntimeError(f"no listing at {wa_rcw.ROOT}")
    for e in root:
        node = wa_rcw.node_for(e.name)
        if node is None or node.level != "title" or not e.is_dir:
            continue
        if titles is not None and node.number not in titles:
            walk.complete = False
            continue
        walk.folder(e.url)
    run.counts["listed"] = len(walk.seen)
    removed = 0
    if walk.complete and not run.errors:
        removed = store.mark_removed(conn, WA, walk.seen)
        run.counts["nodes_removed"] = removed
        if published is not None:
            run.counts["walk_complete"] = 1
    nodes_mutated = run.counts.get("nodes_added", 0) + run.counts.get("nodes_changed", 0) + removed
    run.counts["section_counts_changed"] = (
        store.refresh_section_counts(conn, WA) if nodes_mutated or force else 0
    )
    run.counts["child_counts_changed"] = store.refresh_child_counts(conn, WA)
    for k, v in store.refresh_references(conn, WA, cites=walk.touched).items():
        run.counts[k] += v
    for k, v in store.refresh_links(conn, WA).items():
        run.counts[k] += v
    # Only a complete walk knows the code's section count; --titles and --max-files leave it out.
    if walk.complete and not run.errors:
        store.write_statute_code(conn, **WA_CODE)
    return walk


def load_us_code(
    conn: Any,
    run: Run,
    get: Get,
    *,
    iter_prefetched: IterPrefetched | None = None,
    titles: set[str] | None = None,
    max_titles: int | None = None,
    force: bool = False,
    commit: Callable[[], None] | None = None,
) -> None:
    """Read the current release point and only the titles whose own release point changed.
    `titles` ('1', '42') limits the walk (tests, and a quick re-read of one title)."""
    ensure_us(conn)
    index = get(us_code.ROOT)
    if index is None:
        raise RuntimeError(f"no download page at {us_code.ROOT}")
    release, listed = us_code.parse_index(index.payload, us_code.ROOT)
    run.counts["release_point"] = 1 if release else 0
    stamps = store.stamps(conn, US)
    selected: list[us_code.Title] = []
    for title in listed:
        if titles is not None and title.number not in titles:
            run.counts["titles_skipped"] += 1
            continue
        if not force and stamps.get(title.cite) == title.currency:
            run.counts["titles_unchanged"] += 1
            continue
        if max_titles is not None and len(selected) >= max_titles:
            run.counts["titles_deferred"] += 1
            continue
        selected.append(title)

    by_url = {t.url: t for t in selected}
    stream: Iterator[tuple[str, RawObject | None]] = (
        iter_prefetched([t.url for t in selected])
        if iter_prefetched is not None
        else ((t.url, get(t.url)) for t in selected)
    )
    touched: set[str] = set()
    for url, raw in stream:
        title = by_url[url]
        run.counts["titles_read"] += 1
        if raw is None:
            run.counts["titles_failed"] += 1
            continue
        try:
            nodes, sections = us_code.parse_zip(raw.payload, title)
        except us_code.UsCodeParseError as err:
            run.error(title.cite, str(err))
            continue
        with run.item(title.cite):
            s_counts, title_touched = store.record_statutes_batch(
                conn,
                US,
                [(section, title.url, raw.id) for section in sections],
                run.id,
            )
            for outcome, n in s_counts.items():
                if n:
                    run.counts["statutes_" + outcome] += n
            touched.update(title_touched)
            n_counts = store.upsert_nodes_batch(
                conn,
                US,
                [(node, node.heading, title.url, title.currency, node.depth) for node in nodes],
                run.id,
            )
            for outcome, n in n_counts.items():
                if n:
                    run.counts["nodes_" + outcome] += n
        if commit:
            commit()
    nodes_mutated = run.counts.get("nodes_added", 0) + run.counts.get("nodes_changed", 0)
    run.counts["section_counts_changed"] = (
        store.refresh_section_counts(conn, US) if nodes_mutated or force else 0
    )
    run.counts["child_counts_changed"] = store.refresh_child_counts(conn, US)
    for k, v in store.refresh_references(conn, US, cites=touched).items():
        run.counts[k] += v
    # Only a full walk knows the code's section count; --titles and --max-titles leave it out.
    if titles is None and max_titles is None and not run.errors:
        store.write_statute_code(conn, **US_CODE)


def _state_lock(abbr: str) -> Any:
    """One lock file per jurisdiction, so a state's fetch and load never run twice."""
    import fcntl
    from contextlib import contextmanager

    @contextmanager
    def held() -> Iterator[bool]:
        directory = os.environ.get("KESTREL_STATUTES_LOCK_DIR", "/tmp")
        path = os.path.join(directory, f"kestrel-statutes-{abbr}.lock")
        os.makedirs(directory, exist_ok=True)
        handle = open(path, "w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
            handle.close()

    return held()


def _write_parsed(
    load: parallel.CodeLoad,
    unit: FetchUnit,
    parsed: Any,
    raw_id: int | None,
) -> None:
    """Apply one parsed unit with the batched upserts and commit it (decisions 0613, 0615)."""
    code, run = load.code, load.run
    if looks_cut(parsed.sections):
        # Nothing of this unit is written, and the recorded error keeps removals from being marked.
        raise ValueError("the source's text is cut short: most sections end mid-sentence")
    _long(load.conn)  # a unit can be a whole code (D.C., 18,600 sections)
    if parsed.nodes:
        nodes = [(node, node.heading, unit.url, unit.stamp, node.depth) for node in parsed.nodes]
        counts = store.upsert_nodes_batch(load.conn, code.jurisdiction_id, nodes, run.id)
        for outcome, n in counts.items():
            if n:
                run.counts["nodes_" + outcome] += n
        load.seen.update(node.cite for node in parsed.nodes)
    if parsed.sections:
        load.sections_read += len(parsed.sections)
        load.sections_blank += sum(map(is_blank, parsed.sections))
        official = {node.cite: node.official_url for node in parsed.nodes}
        counts, touched = store.record_statutes_batch(
            load.conn,
            code.jurisdiction_id,
            [
                (section, official.get(section.cite, unit.url), raw_id)
                for section in parsed.sections
            ],
            run.id,
        )
        for outcome, n in counts.items():
            if n:
                run.counts["statutes_" + outcome] += n
        load.touched.update(touched)
    for node in parsed.nodes:
        load.stamps[node.cite] = unit.stamp
    load.conn.commit()


# The finish steps rebuild a whole state's counts, references, links and activity. A large code
# (New Jersey, 55,879 nodes) ran past the server's default statement timeout while other states
# were loading at the same time (K-665). Each step gets a longer limit for its own transaction;
# `set local` ends at the next commit, and the links pass commits in batches, so it is set again
# before every step.
FINISH_TIMEOUT = "15min"


def stored_urls(conn: Any, source: str, urls: Sequence[str]) -> set[str]:
    """The URLs among `urls` with a stored 200 page for `source` (K-689)."""
    if not urls:
        return set()
    cur = conn.cursor()
    cur.execute(
        "select distinct url from ingest.raw_objects"
        " where source = %s and http_status = 200 and url = any(%s)",
        (source, list(urls)),
    )
    return {row[0] for row in cur.fetchall()}


def _long(conn: Any) -> None:
    conn.cursor().execute(f"set local statement_timeout = '{FINISH_TIMEOUT}'")


def _finish_state(load: parallel.CodeLoad) -> None:
    """Mark removals after a complete walk, then rebuild counts, references, links, activity."""
    code, run, conn = load.code, load.run, load.conn
    _long(conn)
    removed = 0
    if load.sections_blank:
        run.counts["sections_blank"] = load.sections_blank
    if too_many_blank(load.sections_blank, load.sections_read):
        # The run ends as partial, which ingestion health reports.
        run.error(
            "finish",
            f"{load.sections_blank} of {load.sections_read} sections have no text: "
            "the loader is losing it",
        )
    if load.complete and not run.errors:
        removed = store.mark_removed(conn, code.jurisdiction_id, load.seen)
        run.counts["nodes_removed"] = removed
    mutated = run.counts.get("nodes_added", 0) + run.counts.get("nodes_changed", 0) + removed
    run.counts["section_counts_changed"] = (
        store.refresh_section_counts(conn, code.jurisdiction_id) if mutated else 0
    )
    # Every load recounts, not only one that changed nodes: a load whose finish failed after its
    # units committed still leaves the counts right at the next load (K-709).
    run.counts["child_counts_changed"] = store.refresh_child_counts(conn, code.jurisdiction_id)
    for k, v in store.refresh_references(
        conn, code.jurisdiction_id, cites=load.touched, finder=code.reference_cites
    ).items():
        run.counts[k] += v
    run.counts["cites_absent"] = store.cites_absent(conn, code.jurisdiction_id)
    _long(conn)
    for k, v in store.refresh_links(conn, code.jurisdiction_id).items():
        run.counts[k] += v
    _long(conn)
    for k, v in store.refresh_activity(conn, code.jurisdiction_id).items():
        run.counts[k] += v
    _long(conn)
    if load.complete and not run.errors:
        store.write_state_code(conn, code)
    conn.commit()


def cmd_states(args: argparse.Namespace) -> int:
    """Load every selected state's code in parallel across hosts, one writer queue."""
    from contextlib import ExitStack

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store

    only = {a.strip().lower() for a in (args.only or "").split(",") if a.strip()}
    codes = [code for code in registry().values() if not only or code.abbr in only]
    if not codes:
        print(f"no state code matches {sorted(only) or 'any'}", file=sys.stderr)
        return 2

    offline = bool(args.offline or args.load_only)
    client = _live_client(offline)
    force = bool(args.force or args.load_only or args.offline)
    raw_store = default_store()
    loads: dict[str, parallel.CodeLoad] = {}
    raw_conns: dict[str, Any] = {}
    loaders: dict[str, StatuteLoader] = {}
    code_units: dict[str, list[FetchUnit]] = {}
    remaining: dict[str, int] = {}
    remaining_lock = threading.Lock()

    closed: set[str] = set()
    state_locks: dict[str, Any] = {}
    done_events: dict[str, threading.Event] = {}
    owner: dict[int, str] = {}

    def close_run(abbr: str) -> None:
        """Write one state's run row as soon as that state is done, not when the batch is."""
        with remaining_lock:
            if abbr in closed:
                return
            closed.add(abbr)
        load = loads[abbr]
        load.run.finish("failed" if load.run.errors else None)
        raw_conns[abbr].commit()
        print(
            f"run {load.run.id} {load.run.adapter}: {dict(load.run.counts)}"
            f" errors={len(load.run.errors)}",
            flush=True,
        )
        # The run row keeps the errors, but a later process-exit guard can overwrite them; the
        # log keeps the first few so a failed state can be diagnosed (K-681).
        for err in load.run.errors[:20]:
            print(f"  {err.get('where', '')}: {err.get('message', '')}"[:500], file=sys.stderr)
        # A finished state gives its connections back at once (K-679): a batch of many states
        # holds connections only for the states still working, under the pooler's cap.
        for conn in {id(c): c for c in (load.conn, raw_conns[abbr])}.values():
            try:
                conn.close()
            except BaseException:
                pass
        lock = state_locks.get(abbr)
        if lock is not None:
            lock.close()
        with remaining_lock:
            event = done_events.get(abbr)
        if event is not None:
            event.set()

    def finish_code(load: parallel.CodeLoad) -> None:
        try:
            _finish_state(load)
        except BaseException as err:
            load.conn.rollback()
            load.run.error("finish", f"{type(err).__name__}: {err}")
        close_run(load.code.abbr)

    def apply(job: Any) -> None:
        abbr, unit, parsed, raw_id = job
        load = loads[abbr]
        if parsed is not None:
            try:
                _write_parsed(load, unit, parsed, raw_id)
            except BaseException as err:
                load.conn.rollback()
                load.run.error(unit.url, f"{type(err).__name__}: {err}")
        with remaining_lock:
            remaining[abbr] -= 1
            done = remaining[abbr] == 0
        if done:
            finish_code(load)

    writer = parallel.WriterQueue(apply, args.db_concurrency)
    stack = ExitStack()
    status = 0
    try:
        locked: list[Any] = []
        for code in codes:
            # Each state's lock is its own stack, released when that state's run closes
            # (K-682), so a finished state can be loaded while slower states still fetch.
            lock = ExitStack()
            if not lock.enter_context(_state_lock(code.abbr)):
                lock.close()
                print(f"{code.abbr}: another run holds the lock; skipped", file=sys.stderr)
                continue
            state_locks[code.abbr] = lock
            stack.callback(lock.close)
            locked.append(code)

        def prepare(code: Any) -> tuple[parallel.CodeLoad, Any, StatuteLoader, list[FetchUnit]]:
            raw_conn = connect()
            ensure_state(raw_conn, code.abbr)
            raw_conn.commit()
            # Fetch-only writes nothing but raw rows and the run row: one connection is enough
            # (K-679). A load needs its own write connection for the writer queue.
            write_conn = raw_conn if args.fetch_only else connect()
            # A repair stores words the law had all along, so it is a backfill and no news (rule 5).
            repair = args.load_only or getattr(args, "repair", False)
            kind = "backfill" if repair else "live"
            run = Run(raw_conn, code.source, kind, code.jurisdiction_id)
            loader = StatuteLoader(raw_conn, raw_store, run, code.source, client)
            load = parallel.CodeLoad(
                code=code,
                conn=write_conn,
                run=run,
                stamps=store.stamps(write_conn, code.jurisdiction_id),
            )
            # The plan reads the source's own lists, which takes hours on a slow host. A read left
            # open that long keeps the database from clearing old rows anywhere (K-988).
            write_conn.commit()
            try:
                units = code.plan(loader)
            except BaseException as err:
                load.complete = False
                run.error("plan", f"{type(err).__name__}: {err}")
                units = []
            if not units:
                # An empty plan (a keyed source whose key is missing on this machine, rule 1)
                # proves nothing about what the code holds: never mark removals or write a code
                # row from it (K-680).
                load.complete = False
            targets: list[FetchUnit] = []
            group_units: dict[str, int] = {}
            group_skipped: dict[str, int] = {}
            # A unit is skipped on its stamp only when its page is stored: a stamp can be written
            # by another unit of the run (a title's contents names its chapters) while this
            # unit's own fetch failed, and a skipped unit with no page is lost to every later
            # load (K-689).
            stored = (
                set()
                if force
                else stored_urls(
                    raw_conn,
                    code.source,
                    [
                        u.url
                        for u in units
                        if u.stamp is not None and load.stamps.get(u.group or "") == u.stamp
                    ],
                )
            )
            for unit in units:
                group = unit.group or ""
                group_units[group] = group_units.get(group, 0) + 1
                if (
                    not force
                    and unit.stamp is not None
                    and load.stamps.get(group) == unit.stamp
                    and unit.url in stored
                ):
                    run.counts["units_unchanged"] += 1
                    group_skipped[group] = group_skipped.get(group, 0) + 1
                    continue
                targets.append(unit)
            skipped_groups = {
                group
                for group, total in group_units.items()
                if group and group_skipped.get(group, 0) == total
            }
            if skipped_groups:
                # A chapter fetched last time whose stamp still matches was not read again;
                # its stored nodes are still listed, so the removal pass must treat them as seen.
                parent_map = store.parents(write_conn, code.jurisdiction_id)
                for cite in parent_map:
                    node: str | None = cite
                    keep = False
                    hops = 0
                    while node is not None and hops < 12:
                        if node in skipped_groups:
                            keep = True
                            break
                        node = parent_map.get(node)
                        hops += 1
                    if keep:
                        load.seen.add(cite)
            # The run row must be committed before the writer's connection writes rows that
            # point at it (`last_run_id`): K-677 dropped this commit, and every load failed its
            # foreign key until K-679 put it back.
            raw_conn.commit()
            # The stamps and parents reads opened a transaction on the write connection; a load
            # whose first write comes hours later must not hold it open (K-698).
            write_conn.commit()
            return load, raw_conn, loader, targets

        def fetch_one(unit: FetchUnit) -> Any:
            abbr = owner[id(unit)]
            load = loads[abbr]
            fallback = getattr(load.code, "fetch_fallback", None)
            extra = {"fallback": fallback} if fallback is not None else {}
            return loaders[abbr].fetch_unit(
                unit, prepare=lambda item: prepare_unit(load.code, item), **extra
            )

        parse_pool = (
            None if args.fetch_only else ThreadPoolExecutor(max_workers=max(1, args.parse_workers))
        )

        def parse_and_queue(unit: FetchUnit, raw: Any) -> None:
            abbr = owner[id(unit)]
            load = loads[abbr]
            parsed = None
            if raw is None:
                load.complete = False
            else:
                try:
                    parsed = load.code.parse(unit, raw.payload)
                except BaseException as err:
                    load.complete = False
                    load.run.error(unit.url, f"{type(err).__name__}: {err}")
            writer.submit(abbr, (abbr, unit, parsed, getattr(raw, "id", None)))

        # Each state is its own pipeline (K-677): plan, then fetch, then parse into the shared
        # writer queue, then finish. One state's slow plan no longer holds every other state's
        # fetch, and a state's run row is written when that state is done. The states still
        # plan at the same time (K-670), and the client paces each host however many states
        # share it.
        host_slots = (
            threading.BoundedSemaphore(args.hosts_parallel) if args.hosts_parallel > 0 else None
        )

        def pipeline(code: Any) -> None:
            load, raw_conn, loader, targets = prepare(code)
            abbr = load.code.abbr
            with remaining_lock:
                loads[abbr] = load
                done_events[abbr] = threading.Event()
                raw_conns[abbr] = raw_conn
                loaders[abbr] = loader
                code_units[abbr] = targets
                remaining[abbr] = len(targets)
                for unit in targets:
                    owner[id(unit)] = abbr
            if args.fetch_only:
                load.run.counts["units_planned"] = len(targets)
            if not targets:
                finish_code(load)  # nothing changed: the finish steps still run (K-670)
                return
            if host_slots is not None:
                host_slots.acquire()
            try:
                for unit, result in parallel.fetch_all(targets, fetch_one, hosts_parallel=0):
                    if args.fetch_only:
                        continue
                    if isinstance(result, BaseException):
                        load.run.error(unit.url, f"{type(result).__name__}: {result}")
                        load.complete = False
                        writer.submit(abbr, (abbr, unit, None, None))
                        continue
                    assert parse_pool is not None
                    parse_pool.submit(parse_and_queue, unit, result)
            finally:
                if host_slots is not None:
                    host_slots.release()
            if args.fetch_only:
                close_run(abbr)
            # Hold this state's slot until its writes and finish are done, so
            # `--states-parallel` bounds the connections a large load batch holds (K-679).
            done_events[abbr].wait()

        states_parallel = getattr(args, "states_parallel", 0)
        states_at_once = len(locked) if states_parallel <= 0 else states_parallel
        try:
            with ThreadPoolExecutor(max_workers=max(1, states_at_once)) as states_pool:
                for future in [states_pool.submit(pipeline, code) for code in locked]:
                    future.result()
        finally:
            if parse_pool is not None:
                parse_pool.shutdown(wait=True)

        writer.close()
        for abbr in list(loads):
            close_run(abbr)
        if any(load.run.errors for load in loads.values()):
            status = 1
    finally:
        writer.close(cancel=True)
        stack.close()
        for abbr, load in loads.items():
            for conn in (load.conn, raw_conns.get(abbr)):
                try:
                    if conn is not None:
                        conn.close()
                except BaseException:
                    pass
    return status


def _connect_run(
    kind: str, adapter: str = wa_rcw.ADAPTER, jurisdiction: str = WA
) -> tuple[Any, Run]:
    from kestrel_ingest.backfill.db import connect

    conn = connect()
    run = Run(conn, adapter, kind, jurisdiction)
    conn.commit()
    return conn, run


def _finish(conn: Any, run: Run, status: str | None) -> int:
    run.finish(status)
    conn.commit()
    print(f"run {run.id} {run.adapter}: {dict(run.counts)} errors={len(run.errors)}")
    for e in run.errors[:20]:
        print(f"  {e['where']}: {e['message']}", file=sys.stderr)
    conn.close()
    return 0 if not run.errors else 1


def _live_client(offline: bool) -> Any | None:
    if offline:
        return None
    from kestrel_ingest.http import PoliteClient, live_user_agent

    return PoliteClient(live_user_agent(), timeout=120.0)


def cmd_rcw(args: argparse.Namespace) -> int:
    from kestrel_ingest.backfill.rawstore import default_store

    conn, run = _connect_run("live")
    status = None
    try:
        loader = StatuteLoader(
            conn, default_store(), run, wa_rcw.ADAPTER, _live_client(args.offline)
        )
        titles = set(args.titles.split(",")) if args.titles else None
        load_rcw(
            conn,
            run,
            loader.get,
            get_many=loader.get_many,
            titles=titles,
            max_files=args.max_files,
            force=args.force,
            commit=conn.commit,
        )
        conn.commit()
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
    return _finish(conn, run, status)


def cmd_us_code(args: argparse.Namespace) -> int:
    from kestrel_ingest.backfill.rawstore import default_store

    conn, run = _connect_run("live", us_code.ADAPTER, US)
    status = None
    try:
        loader = StatuteLoader(
            conn, default_store(), run, us_code.ADAPTER, _live_client(args.offline)
        )
        titles = set(args.titles.split(",")) if args.titles else None
        load_us_code(
            conn,
            run,
            loader.get,
            iter_prefetched=loader.iter_prefetched,
            titles=titles,
            max_titles=args.max_titles,
            force=args.force,
            commit=conn.commit,
        )
        conn.commit()
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
    return _finish(conn, run, status)


def cmd_links(args: argparse.Namespace) -> int:
    """Rebuild each code's links and activity. The U.S. Code and the states read only the bill
    versions that changed since their links were built (K-1050, decision 0917): `--full` reads
    every one, and `--max-mb` stops reading bodies once one run has read that many megabytes.
    The versions left stay marked as unread, so the next run goes on from there, with or without
    `--full`: a full pass that is not finished is continued, never started again."""
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.db import bytes_received

    full = bool(getattr(args, "full", False))
    max_mb = getattr(args, "max_mb", None)
    left = None if max_mb is None else int(max_mb * 1_000_000)
    conn = connect()
    received = bytes_received(conn)
    try:
        states = {code.jurisdiction_id: code for code in registry().values()}
        jurisdictions = store.statute_jurisdictions(conn)
        if full:
            # Every code is marked in one transaction, so a stopped full pass covers them all.
            started = store.mark_full(conn, [j for j in jurisdictions if j == US or j in states])
            conn.commit()
            print(f"statute links: full pass {'started' if started else 'continued'}")
        for jurisdiction in jurisdictions:
            counts = {}
            if jurisdiction in (WA, US) or jurisdiction in states:
                read: dict[str, int] = {}
                counts = store.refresh_links(
                    conn,
                    jurisdiction,
                    commit_batches=True,
                    max_bytes=left,
                    stats=read,
                )
                if left is not None:
                    left = max(0, left - read.get("body_bytes", 0))
                counts.update(read)
            counts.update(store.refresh_activity(conn, jurisdiction))
            # A state loaded before core.statute_codes existed (K-652), or by a run that stopped
            # before its finish, still gets its code row and section count here (K-664).
            if jurisdiction in states:
                store.write_state_code(conn, states[jurisdiction])
            conn.commit()
            print(f"statute links {jurisdiction}: {counts}")
        # The command has no run row: the bytes the database sent go to the log (K-1050).
        now = bytes_received(conn)
        if now is not None and received is not None and now[0] == received[0]:
            print(f"statute links: db_bytes_received={now[1] - received[1]}")
    finally:
        conn.close()
    return 0


def cmd_code_bills(_: argparse.Namespace) -> int:
    """Rebuild core.statute_code_bills from the stored links, one jurisdiction and one commit at
    a time (K-695, decision 0686): the fill the K-694 migration could not do in one statement."""
    from kestrel_ingest.backfill.db import connect

    conn = connect()
    try:
        for jurisdiction in store.statute_jurisdictions(conn):
            counts = store.refresh_code_bills(conn, jurisdiction)
            conn.commit()
            print(f"statute code bills {jurisdiction}: {counts}", flush=True)
    finally:
        conn.close()
    return 0


def cmd_child_counts(args: argparse.Namespace) -> int:
    """Store each node's child count for codes loaded before K-709 (decision 0690): one
    jurisdiction per transaction, committed before the next, never one statement over every
    code (decision 0686). Every later load keeps the counts current at its finish."""
    from kestrel_ingest.backfill.db import connect

    known = {"wa": WA, "us": US}
    known.update({abbr: code.jurisdiction_id for abbr, code in registry().items()})
    only = [a.strip().lower() for a in (args.only or "").split(",") if a.strip()]
    unknown = [a for a in only if a not in known]
    if unknown:
        print(f"no statute code matches {unknown}", file=sys.stderr)
        return 2
    # The codes come from the loaders' registry, not a scan of core.statute_nodes for its
    # jurisdictions; a code with no stored nodes changes nothing and costs one index probe.
    jurisdictions = [known[a] for a in (only or sorted(known))]
    conn = connect()
    try:
        for jurisdiction in jurisdictions:
            _long(conn)
            changed = store.refresh_child_counts(conn, jurisdiction)
            conn.commit()
            print(f"statute child counts {jurisdiction}: {changed} changed", flush=True)
    finally:
        conn.close()
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from kestrel_ingest.backfill.db import connect

    conn = connect()
    missing = store.unresolved(conn, WA, args.session)
    conn.close()
    print(f"{len(missing)} amended cites in {args.session} with no stored statute")
    for cite in missing[:50]:
        print(f"  {cite}")
    return 1 if missing else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.statutes")
    sub = parser.add_subparsers(dest="command", required=True)
    rcw = sub.add_parser("rcw", help="read the RCW from the Code Reviser")
    rcw.add_argument("--offline", action="store_true", help="reuse stored payloads")
    rcw.add_argument("--titles", help="comma-separated title numbers, such as 49,82A")
    rcw.add_argument("--max-files", type=int, help="fetch at most this many files")
    rcw.add_argument("--force", action="store_true", help="fetch files whose stamp is unchanged")
    rcw.set_defaults(func=cmd_rcw)
    uscode = sub.add_parser("us-code", help="read the U.S. Code from the Law Revision Counsel")
    uscode.add_argument("--offline", action="store_true", help="reuse stored payloads")
    uscode.add_argument("--titles", help="comma-separated title numbers, such as 1,42")
    uscode.add_argument("--max-titles", type=int, help="read at most this many titles")
    uscode.add_argument(
        "--force", action="store_true", help="read titles whose release is unchanged"
    )
    uscode.set_defaults(func=cmd_us_code)
    links = sub.add_parser("links", help="rebuild the statute-to-bill links and activity")
    links.add_argument(
        "--full",
        action="store_true",
        help="read every live bill version, not only changed ones; continues an unfinished pass",
    )
    links.add_argument(
        "--max-mb", type=float, help="stop reading section bodies after this many megabytes"
    )
    links.set_defaults(func=cmd_links)
    code_bills = sub.add_parser(
        "code-bills", help="rebuild each code's bill list from the stored links"
    )
    code_bills.set_defaults(func=cmd_code_bills)
    child_counts = sub.add_parser(
        "child-counts", help="store each node's child count for codes already loaded"
    )
    child_counts.add_argument("--only", help="comma-separated abbreviations, such as ky,ca")
    child_counts.set_defaults(func=cmd_child_counts)
    states = sub.add_parser(
        "states", help="read every selected state code, in parallel across hosts"
    )
    states.add_argument("--only", help="comma-separated abbreviations, such as wv,or")
    states.add_argument(
        "--hosts-parallel", type=int, default=0, help="states fetching at once (0: all)"
    )
    states.add_argument("--db-concurrency", type=int, default=1, help="states written at once")
    states.add_argument(
        "--states-parallel",
        type=int,
        default=0,
        help="states planned, fetched and loaded at once, each with its connections (0: all)",
    )
    states.add_argument("--parse-workers", type=int, default=4, help="parsers at once")
    states.add_argument("--fetch-only", action="store_true", help="fetch and store raw files only")
    states.add_argument(
        "--load-only", action="store_true", help="parse the stored raw files only; writes no events"
    )
    states.add_argument(
        "--repair", action="store_true", help="put right text stored wrong; writes no events"
    )
    states.add_argument("--offline", action="store_true", help="reuse stored payloads")
    states.add_argument("--force", action="store_true", help="fetch units whose stamp is unchanged")
    states.set_defaults(func=cmd_states)
    check = sub.add_parser("check", help="list amended cites with no stored statute")
    check.add_argument("--session", default=current_session())
    check.set_defaults(func=cmd_check)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
