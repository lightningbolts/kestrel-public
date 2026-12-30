"""Version text from a legislature's bulk source, written the way the text fleet writes it (K-248,
decision 0323).

A bulk source publishes every version's printed file in a place Kestrel can list or read without
the bill page: the Texas Legislative Council's FTP site, the Illinois General Assembly's file
repository, the Massachusetts Legislature's API. Each state module (`adapters/<state>/text.py`)
lists its source and fetches the files; this module does the rest, the same way for every state:

1. **Targets.** `targets` reads the live `core.bill_versions` rows of the jurisdiction that have
   no text and keys each by the bulk file its URL names (the state's `key` function: a Texas URL
   `.../tlodocs/90R/billtext/pdf/HB01200I.PDF` is the file `90R/HB01200I`). The key comes from the
   version's own URL, which carries the session and the bill (rule 6), and the state module checks
   the bill's type and number against the file name before it fetches anything. A version with
   text matters only for a file whose listing entry is new or changed since the listing last
   seen; the state module reads those with `with_text`, by the bills the files name, so a run
   whose listing is unchanged reads no version that has text (K-312, decision 0385).
2. **What to fetch.** A version with no text is always fetched. A version with text is fetched
   again only when the source's listing shows its file changed (time or size) since the listing
   last seen; then its text is replaced if it differs (`replace`), and the same text again writes
   nothing (rule 4). A version whose file first appears in a listing after it already has text
   (the fleet read the same file from the bill page) only has the file's listing remembered.
3. **Writing.** Each fetched payload goes to object storage and one `ingest.raw_objects` row before
   it is parsed (rule 3). Its text is read by the state's reader and written by
   `text.fetch.publish_texts`, the fleet's own batch writer, so sections, line maps, diffs and
   follow-up jobs are the ones the fleet would write. No step records an event (rules 5 and 26).
4. **Jobs.** The `fetch_text` jobs of the versions written are marked done (`settle`), pending or
   dead ones, with a note naming the source, so the fleet never fetches a page the bulk source
   already gave. A running job is left to the worker holding it: it finds the text stored and
   writes nothing.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import object_key
from kestrel_ingest.pipeline.runs import store_raw
from kestrel_ingest.text.after_enactment import is_session_law
from kestrel_ingest.text.fetch import FetchResult, Publish, TextStore, publish_texts
from kestrel_ingest.text.pdf_lines import BillText

# Texts per `publish_texts` call: the fleet's writer batch (decision 0313).
BATCH = 25


@dataclass(frozen=True)
class Target:
    """One live version a bulk file may fill."""

    version_id: str
    bill_id: str
    url: str
    has_text: bool
    bill_type: str
    number: int
    session: str  # core.sessions.identifier
    started: str  # the session's start date, ISO, '' when unknown: newest sessions go first


# Statements read at most this many keys at once (K-312, decision 0385).
CHUNK = 1000

_SELECT = (
    "select v.id, v.bill_id, v.url, v.text_sha256 is not null, b.bill_type, b.base_number,"
    " s.identifier, coalesce(s.start_date::text, '')"
    " from core.bill_versions v join core.bills b on b.id = v.bill_id"
    " join core.sessions s on s.id = b.session_id"
)


def _keyed(rows: Iterable[Any], key: Callable[[str], str | None]) -> dict[str, list[Target]]:
    out: dict[str, list[Target]] = {}
    for vid, bid, url, has, btype, number, session, started in rows:
        k = key(str(url))
        if k is not None:
            out.setdefault(k, []).append(
                Target(
                    str(vid),
                    str(bid),
                    str(url),
                    bool(has),
                    str(btype),
                    int(number),
                    str(session),
                    str(started),
                )
            )
    return out


def targets(
    conn: Any, jurisdiction_id: str, key: Callable[[str], str | None]
) -> dict[str, list[Target]]:
    """Every live version of the jurisdiction that has no text and whose URL names a bulk file,
    by that file's key. A file may serve two versions (a bill listed twice by two sources at one
    URL is one row, but the same file at two spellings of the URL is two). The partial index
    `bill_versions_no_text` serves the read, so it touches no version that has text."""
    cur = conn.cursor()
    cur.execute(
        _SELECT + " where b.jurisdiction_id = %s and b.removed_at is null"
        " and v.removed_at is null and v.text_sha256 is null",
        (jurisdiction_id,),
    )
    rows = cur.fetchall()
    conn.commit()
    return _keyed(rows, key)


def with_text(
    conn: Any,
    jurisdiction_id: str,
    key: Callable[[str], str | None],
    session_ids: Sequence[str],
    bills: Iterable[tuple[str, int]],
) -> dict[str, list[Target]]:
    """The live versions with text of these bills (bill type, base number) in these sessions, by
    file key: the versions a new or changed listing entry may fill. A file names its bill, and
    `identity` keeps only the versions of that bill, so reading by bill finds every version the
    file could fill, whatever spelling its URL has. At most `CHUNK` bills a statement."""
    pairs = sorted(set(bills))
    if not pairs or not session_ids:
        return {}
    cur = conn.cursor()
    out: dict[str, list[Target]] = {}
    for i in range(0, len(pairs), CHUNK):
        part = pairs[i : i + CHUNK]
        cur.execute(
            _SELECT + " join unnest(%s::text[], %s::int[]) q(t, n)"
            " on b.bill_type = q.t and b.base_number = q.n"
            " where b.session_id = any(%s::uuid[]) and b.jurisdiction_id = %s"
            " and b.removed_at is null and v.removed_at is null and v.text_sha256 is not null",
            ([t for t, _ in part], [n for _, n in part], list(session_ids), jurisdiction_id),
        )
        rows = cur.fetchall()
        conn.commit()
        for k, ts in _keyed(rows, key).items():
            out.setdefault(k, []).extend(ts)
    return out


@dataclass(frozen=True)
class Session:
    """A session of the jurisdiction that holds a live version."""

    id: str
    identifier: str
    started: str  # ISO, '' when unknown


def sessions(conn: Any, jurisdiction_id: str) -> list[Session]:
    """The jurisdiction's sessions with at least one live version, newest first: the sessions
    `targets` used to name when it read every version. One probe a session, not a read of its
    versions."""
    cur = conn.cursor()
    # A lateral `limit 1` in the order of the (session_id, bill_type, base_number) key keeps the
    # probe a walk of that index that stops at the first live version; an `exists` was planned
    # as a hash join of every version.
    cur.execute(
        "select s.id, s.identifier, coalesce(s.start_date::text, '') from core.sessions s"
        " cross join lateral (select 1 from core.bills b join core.bill_versions v"
        " on v.bill_id = b.id where b.session_id = s.id and b.removed_at is null"
        " and v.removed_at is null order by b.bill_type, b.base_number limit 1) x"
        " where s.jurisdiction_id = %s",
        (jurisdiction_id,),
    )
    out = [Session(str(i), str(ident), str(start)) for i, ident, start in cur.fetchall()]
    conn.commit()
    return sorted(out, key=lambda s: (s.started, s.identifier), reverse=True)


def types(conn: Any, session_ids: Sequence[str], candidates: Iterable[str]) -> set[str]:
    """The bill types among `candidates` that have a live version in these sessions: the
    folders a listing walks. One index probe a type."""
    names = sorted(set(candidates))
    if not names or not session_ids:
        return set()
    cur = conn.cursor()
    cur.execute(
        "select q.t from unnest(%s::text[]) q(t) cross join unnest(%s::uuid[]) s(id)"
        " cross join lateral (select 1 from core.bills b join core.bill_versions v"
        " on v.bill_id = b.id where b.session_id = s.id and b.bill_type = q.t"
        " and b.removed_at is null and v.removed_at is null order by b.base_number limit 1) x",
        (names, list(session_ids)),
    )
    out = {str(r[0]) for r in cur.fetchall()}
    conn.commit()
    return out


def wanted(found: Sequence[Target], marker: str, seen: str | None) -> tuple[list[Target], bool]:
    """The versions a listed file should be fetched for, and whether a stored text is replaced.
    `marker` is the file's time and size in this listing, `seen` the one remembered."""
    changed = seen is not None and seen != marker
    return [t for t in found if not t.has_text or changed], changed


@dataclass(frozen=True)
class Fetched:
    """One bulk payload for the versions it fills."""

    targets: tuple[Target, ...]
    source_url: str
    fetched_at: datetime
    media_type: str | None
    body: bytes
    read: Callable[[bytes], BillText]
    replace: bool = False


@dataclass
class Outcome:
    """What one `publish` call did."""

    written: set[str] = field(default_factory=set)  # version ids whose text is now stored
    failed: set[str] = field(default_factory=set)  # source URLs to try again next run
    # Source URLs no reader could read: remembered, not retried until the file changes, and
    # their versions' jobs left to the fleet, which reads the bill page's own file.
    unreadable: set[str] = field(default_factory=set)
    errors: list[dict[str, str]] = field(default_factory=list)


def store_listing(
    conn: Any, store: TextStore, run_id: int, source: str, url: str, when: datetime, body: bytes
) -> None:
    """A listing (a directory page, an FTP LIST) to raw storage before it is parsed (rule 3)."""
    part = RawPart("listing", url, when, 200, "text/plain", body)
    store_raw(conn, store, run_id, RawObject(RawRef(source, url), (part,)))


def publish(
    conn: Any,
    store: TextStore,
    run_id: int,
    source: str,
    fetched: Iterable[Fetched],
    counts: Counter[str],
    *,
    note: str,
) -> Outcome:
    """Store each payload raw, read its text, and write it to its versions with
    `publish_texts`, then settle their `fetch_text` jobs. One unreadable file or failed version
    stops nothing: it is counted and reported, and a failed write's source URL is returned to try
    again."""
    out = Outcome()
    items: list[Publish] = []
    owner: list[Fetched] = []
    for f in fetched:
        part = RawPart("text", f.source_url, f.fetched_at, 200, f.media_type, f.body)
        store_raw(conn, store, run_id, RawObject(RawRef(source, f.source_url), (part,)))
        key = object_key(source, hashlib.sha256(f.body).digest())
        try:
            text = f.read(f.body)
        except Exception as e:  # noqa: BLE001 - one unreadable file stops no other
            counts["unreadable"] += 1
            out.unreadable.add(f.source_url)
            out.errors.append({"ref": f.source_url, "error": f"{type(e).__name__}: {e}"})
            continue
        for t in f.targets:
            items.append(
                Publish(
                    t.bill_id,
                    t.version_id,
                    t.url,
                    text,
                    key,
                    enactment=is_session_law(t.url) and f.body.startswith(b"%PDF-"),
                    replace=f.replace,
                )
            )
            owner.append(f)
    for start in range(0, len(items), BATCH):
        batch = items[start : start + BATCH]
        for p, f, result in zip(
            batch, owner[start : start + BATCH], publish_texts(conn, store, batch), strict=True
        ):
            if isinstance(result, FetchResult):
                counts["texts_written" if result.fetched else "text_kept"] += 1
                out.written.add(p.version_id)
            else:
                conn.rollback()
                counts["publish_failed"] += 1
                out.failed.add(f.source_url)
                out.errors.append(
                    {"ref": p.version_id, "error": f"{type(result).__name__}: {result}"}
                )
    counts["jobs_settled"] += settle(conn, out.written, note)
    return out


def settle(conn: Any, version_ids: Iterable[str], note: str) -> int:
    """Mark the pending or dead `fetch_text` jobs of these versions done, since their text is
    stored. Returns how many."""
    keys = sorted(f"fetch_text:{v}" for v in version_ids)
    if not keys:
        return 0
    cur = conn.cursor()
    n = 0
    # One statement per status: 'pending' or 'dead' together fits neither partial index
    # (jobs_open_dedupe, jobs_dead_dedupe), so it read all of ingest.jobs (decision 0371).
    for status in ("pending", "dead"):
        cur.execute(
            "update ingest.jobs set status = 'done', finished_at = now(), last_error = %s"
            " where kind = 'fetch_text' and status = %s and dedupe_key = any(%s)",
            (note, status, keys),
        )
        n += max(int(cur.rowcount), 0)
    conn.commit()
    return n


# The markers of one source's paths that start with a prefix, as a range of the C-collated index
# bulk_text_files_path_c (K-706): byte order, so the paths that start with a prefix are exactly
# those from it up to `_after(prefix)`, a range a generic plan reads through the index. The old
# `path like %s` was a filter on all of the source's rows, since no plan can turn a LIKE
# parameter into an index range (and under en_US no index range is a prefix).
SEEN_RANGE = (
    "select path, marker from ingest.bulk_text_files where source = %s"
    ' and path collate "C" >= %s and path collate "C" < %s'
)
_SEEN_FROM = (
    'select path, marker from ingest.bulk_text_files where source = %s and path collate "C" >= %s'
)


def _after(prefix: str) -> str | None:
    """The least string greater than every string that starts with `prefix`, in byte (code
    point) order, or None when there is none."""
    while prefix:
        o = ord(prefix[-1]) + 1
        if 0xD800 <= o <= 0xDFFF:
            o = 0xE000
        if o <= 0x10FFFF:
            return prefix[:-1] + chr(o)
        prefix = prefix[:-1]
    return None


def _folder(path: str) -> str:
    return path[: path.rfind("/") + 1]


class Markers(dict[str, str]):
    """The markers (listed time and size) last read for a source's files under a prefix, read a
    folder at a time when first looked up (K-706, decision 0687).

    A bulk run looks up the files of the folders it walks, and walks only the folders that
    changed: reading the whole prefix sent every marker of a session every hour. A lookup reads
    the file's folder (its path up to the last '/') once; iterating, counting or comparing reads
    the whole prefix once. A folder already read is never read again, so this run's own writes
    stand. The read is cached for this object only: a run makes a new one, so nothing is served
    from an earlier run. Each read commits, as `seen` always did."""

    def __init__(self, conn: Any, source: str, prefix: str) -> None:
        super().__init__()
        self._conn, self._source, self._prefix = conn, source, prefix
        self._read: list[str] = []  # the prefixes read

    def _covered(self, prefix: str) -> bool:
        return any(prefix.startswith(r) for r in self._read)

    def _load(self, prefix: str) -> None:
        if self._covered(prefix):
            return
        cur = self._conn.cursor()
        if prefix:
            upper = _after(prefix)
            if upper is None:
                cur.execute(_SEEN_FROM, (self._source, prefix))
            else:
                cur.execute(SEEN_RANGE, (self._source, prefix, upper))
        else:
            cur.execute(
                "select path, marker from ingest.bulk_text_files where source = %s",
                (self._source,),
            )
        rows = cur.fetchall()
        self._conn.commit()
        for p, m in rows:
            path = str(p)
            if path.startswith(prefix) and not self._covered(_folder(path)):
                dict.__setitem__(self, path, str(m))
        self._read.append(prefix)

    def _need(self, key: object) -> None:
        if isinstance(key, str) and key.startswith(self._prefix):
            folder = _folder(key)
            self._load(folder if folder.startswith(self._prefix) else self._prefix)

    def _all(self) -> None:
        self._load(self._prefix)

    def __getitem__(self, key: str) -> str:
        self._need(key)
        return dict.__getitem__(self, key)

    def __contains__(self, key: object) -> bool:
        self._need(key)
        return dict.__contains__(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        self._need(key)
        return dict.get(self, key, default)

    def __setitem__(self, key: str, value: str) -> None:
        self._need(key)
        dict.__setitem__(self, key, value)

    def __delitem__(self, key: str) -> None:
        self._need(key)
        dict.__delitem__(self, key)

    def update(self, other: Any = (), /, **kw: str) -> None:
        for k, v in dict(other, **kw).items():
            self[k] = v

    def pop(self, key: str, *default: Any) -> Any:
        self._need(key)
        return dict.pop(self, key, *default)

    def setdefault(self, key: str, default: Any = None) -> Any:
        self._need(key)
        return dict.setdefault(self, key, default)

    def __iter__(self) -> Any:
        self._all()
        return dict.__iter__(self)

    def __len__(self) -> int:
        self._all()
        return dict.__len__(self)

    def __bool__(self) -> bool:
        return len(self) > 0

    def keys(self) -> Any:
        self._all()
        return dict.keys(self)

    def values(self) -> Any:
        self._all()
        return dict.values(self)

    def items(self) -> Any:
        self._all()
        return dict.items(self)

    def copy(self) -> dict[str, str]:
        return dict(self.items())

    def __or__(self, other: Any) -> dict[str, str]:  # type: ignore[override]
        return self.copy() | dict(other)

    def __eq__(self, other: object) -> bool:
        self._all()
        if isinstance(other, Markers):
            other._all()
        return dict.__eq__(self, other)

    def __ne__(self, other: object) -> bool:
        return not self == other

    __hash__ = None

    def __repr__(self) -> str:
        self._all()
        return dict.__repr__(self)


def seen(conn: Any, source: str, prefix: str) -> dict[str, str]:
    """The markers (listed time and size) last read for the source's files under `prefix`, read
    a folder at a time as they are looked up (`Markers`)."""
    return Markers(conn, source, prefix)


def remember(conn: Any, source: str, markers: dict[str, str]) -> None:
    """Record files' markers once their text is stored, in one statement."""
    if not markers:
        return
    paths = sorted(markers)
    conn.cursor().execute(
        "insert into ingest.bulk_text_files (source, path, marker)"
        " select %s, p, m from unnest(%s::text[], %s::text[]) x(p, m)"
        " on conflict (source, path) do update set marker = excluded.marker, seen_at = now()",
        (source, paths, [markers[p] for p in paths]),
    )
    conn.commit()


class Deadline:
    """A run's time budget, so an hourly cron start ends before the next one."""

    def __init__(self, minutes: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.end = clock() + minutes * 60

    def passed(self) -> bool:
        return self.clock() >= self.end


def newest_first(groups: Iterable[Sequence[Target]]) -> list[Sequence[Target]]:
    """Groups of targets, the newest session first, so current bills fill before history."""
    return sorted(groups, key=lambda g: max(t.started for t in g), reverse=True)
