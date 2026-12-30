"""Bill text from official directory listings (K-249, decision 0319).

    python -m kestrel_ingest.text.listings [--states wa,hi,mi,ct] [--minutes 50] [--report]

Four legislatures publish their bill documents as plain directory listings that give each file's
date and size:

* Washington: `lawfilesext.leg.wa.gov/Biennium/<yyyy-yy>/Pdf|Htm/Bills/<folder>/` (IIS).
* Hawaii: `data.capitol.hawaii.gov/sessions/session<year>/bills/` (IIS). The `www` host answers
  with a Cloudflare challenge; the same paths answer on `data`.
* Michigan: `legislature.mi.gov/documents/<yyyy-yyyy>/<kind>/<chamber>/<pdf|htm>/` (IIS).
* Connecticut: the web folders refuse a listing (IIS 403.14), so the listing comes from the FTP
  mirror `ftp.cga.ct.gov/<year>/tob/<h|s>/pdf/` (DOS-style LIST lines), and each file is fetched
  from the same path on `www.cga.ct.gov` (one request instead of an FTP session's three).

One run per state:

1. Reads the state's current `core.bill_versions` rows whose URL is on one of its hosts: the
   versions with no text, the versions stored since the last run, and the versions whose file
   the listing shows changed since this job last handled it (K-312, decision 0385). The job
   remembers, for each version URL it read, the listed time and size of its file when it last
   handled it (`ingest.bulk_text_files`, source `bulk-text-<state>`), so a run whose listing is
   unchanged reads no version that has text. The first run of a state, and a `--report` run,
   read every version, a thousand bills a statement. A file is matched to a version by its
   path, without regard to case or percent-encoding (the servers ignore both): the bill key and
   version label come from the version row, which the adapter built (rule 6), so a listing never
   decides a bill's identity. Only the folders that hold a read or remembered version's file are
   listed.
2. Lists each folder through the polite client (robots.txt, 1 request a second per host shared
   with every machine through `ingest.host_pacing`, the rule 13 User-Agent) and stores each
   listing in object storage and `ingest.raw_objects` before parsing it (rule 3). A listing with
   the same bytes as the folder's last stored one is not stored again (rule 4, decision 0367);
   none of the four servers sends an ETag or Last-Modified for a listing, so there is no
   conditional GET to send. A folder that robots.txt disallows stops the state for this run.
3. Picks the files to fetch: a version with no text whose file was not fetched since the listing
   dates it, and a version with text whose file the listing dates after its last fetch (a
   changed file). A version whose `fetch_text` job another worker holds is left to it.
4. Claims each version's pending `fetch_text` job, fetches the file, stores the payload first
   (rule 3), reads the text (`fetch.read_text`), and publishes in batches through
   `fetch.publish_texts`, the fleet's writer, so the rows are the fleet's. A changed file is
   published with `replace`, which writes nothing when the text is the same (rule 4). The
   version's jobs are then marked done, so nothing fetches it twice.

Text is not part of a bill snapshot, so a publish records no event; the first run of each state
is still recorded as a backfill run (rule 5).
"""

from __future__ import annotations

import argparse
import hashlib
import html
import re
import sys
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import quote, unquote, urlsplit
from zoneinfo import ZoneInfo

from kestrel_ingest.http import FtpClient, PoliteClient, Response, RobotsDisallowed
from kestrel_ingest.jobs import Job, PermanentJobError, fail_many, worker_id
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import object_key
from kestrel_ingest.pipeline.runs import RunKind, finish_run, start_run, store_raw
from kestrel_ingest.text.after_enactment import is_session_law
from kestrel_ingest.text.fetch import (
    SOURCE,
    FetchResult,
    Publish,
    TextStore,
    bot_challenge,
    publish_texts,
    read_text,
)

LISTING_SOURCE = "bulk-text"
# Texts fetched, then published together through publish_texts.
BATCH = 25
# A listing gives the minute only, so a file changed later in the minute of a fetch could look
# unchanged; a file is fetched again unless its last fetch came this long after its listed time.
SLACK = timedelta(seconds=60)
# Keys (URLs, version ids, bill ids) per statement, with a commit between statements (K-312).
CHUNK = 1000
# A version stored this long before the last run started is read again by the next run: a
# version committed by a transaction that began before the last run read is not missed.
NEW_SINCE = timedelta(hours=1)


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


class FtpLister(Protocol):
    def dir_lines(self, url: str) -> list[str]: ...


@dataclass(frozen=True)
class Listed:
    """One file in a listing."""

    path: str  # as listed, percent-encoded: '/Biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf'
    modified: datetime
    size: int


@dataclass(frozen=True)
class State:
    code: str
    jurisdiction_id: str
    tz: str
    hosts: frozenset[str]  # version URL hosts whose files the listing covers
    fetch_base: str  # files are fetched from here
    list_base: str  # folders are listed from here ('ftp://...' for an FTP LIST)

    @property
    def adapter(self) -> str:
        return f"bulk-text-{self.code}"

    def listing_url(self, folder: str) -> str:
        if self.list_base.startswith("ftp://"):
            return self.list_base + quote(folder, safe="/%-_.~")
        return self.list_base + quote(folder, safe="/%-_.~") + "/"

    def fetch_url(self, listed: Listed) -> str:
        return self.fetch_base + listed.path


def _jur(st: str) -> str:
    return f"ocd-jurisdiction/country:us/state:{st}/government"


STATES: dict[str, State] = {
    "wa": State(
        "wa",
        _jur("wa"),
        "America/Los_Angeles",
        frozenset({"lawfilesext.leg.wa.gov"}),
        "https://lawfilesext.leg.wa.gov",
        "https://lawfilesext.leg.wa.gov",
    ),
    "hi": State(
        "hi",
        _jur("hi"),
        "Pacific/Honolulu",
        frozenset({"data.capitol.hawaii.gov", "www.capitol.hawaii.gov", "capitol.hawaii.gov"}),
        "https://data.capitol.hawaii.gov",
        "https://data.capitol.hawaii.gov",
    ),
    "mi": State(
        "mi",
        _jur("mi"),
        "America/Detroit",
        frozenset({"legislature.mi.gov", "www.legislature.mi.gov"}),
        "https://legislature.mi.gov",
        "https://legislature.mi.gov",
    ),
    "ct": State(
        "ct",
        _jur("ct"),
        "America/New_York",
        frozenset({"ftp.cga.ct.gov", "www.cga.ct.gov", "cga.ct.gov"}),
        "https://www.cga.ct.gov",
        "ftp://ftp.cga.ct.gov",
    ),
}


# --- listings ----------------------------------------------------------------------------------


def key(url_or_path: str) -> str:
    """A file's matching key: its path decoded and in lower case. The four servers are IIS, which
    ignores case, and a version URL may spell a space as ' ' or '%20'."""
    path = urlsplit(url_or_path).path if "://" in url_or_path else url_or_path
    return unquote(path).lower()


def folder_of(url: str) -> str:
    """The decoded folder of a version URL, in its own case: '/biennium/2025-26/Pdf/Bills/House
    Bills'."""
    return unquote(urlsplit(url).path).rsplit("/", 1)[0]


_IIS = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2} [AP]M)\s+(\d+|&lt;dir&gt;)\s+<A HREF=\"([^\"]+)\">",
    re.I,
)


def parse_iis(body: bytes, tz: str) -> list[Listed]:
    """The files (not folders) of an IIS directory listing page."""
    text = body.decode("utf-8", "replace")
    zone = ZoneInfo(tz)
    out = []
    for day, clock, size, href in _IIS.findall(text):
        if not size.isdigit():
            continue
        modified = datetime.strptime(f"{day} {clock}", "%m/%d/%Y %I:%M %p").replace(tzinfo=zone)
        out.append(Listed(html.unescape(href), modified, int(size)))
    return out


_DOS = re.compile(r"^(\d\d-\d\d-\d\d)\s+(\d\d:\d\d[AP]M)\s+(<DIR>|\d+)\s+(.+?)\s*$", re.I)


def parse_dos(lines: Iterable[str], folder: str, tz: str) -> list[Listed]:
    """The files of a Windows FTP server's LIST lines:
    '03-05-26  04:59PM   479794 2026HB-05001-R00-HB.PDF'."""
    zone = ZoneInfo(tz)
    out = []
    for line in lines:
        m = _DOS.match(line)
        if m is None or not m[3].isdigit():
            continue
        modified = datetime.strptime(f"{m[1]} {m[2]}", "%m-%d-%y %I:%M%p").replace(tzinfo=zone)
        path = quote(f"{folder.rstrip('/')}/{m[4]}", safe="/-_.~")
        out.append(Listed(path, modified, int(m[3])))
    return out


# --- the run -----------------------------------------------------------------------------------


@dataclass
class Version:
    id: str
    bill_id: str
    url: str
    has_text: bool
    version_date: Any


@dataclass
class Counts:
    versions: int = 0  # current versions on the state's hosts
    listed: int = 0  # ... whose file a listing shows
    missing: int = 0  # versions with no text
    missing_listed: int = 0  # ... whose file a listing shows
    folders: int = 0
    listings_unchanged: int = 0  # listings the same as the last one stored, not stored again
    folders_missing: int = 0  # folders that answered 404
    fetched: int = 0
    published: int = 0  # texts written
    unchanged: int = 0  # fetched again, same text
    failed: int = 0
    held: int = 0  # versions another worker's job holds
    skipped_robots: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        return {k: v for k, v in vars(self).items() if isinstance(v, int)}


_COLUMNS = (
    "select v.id, v.bill_id, v.url, v.text_sha256 is not null, v.version_date"
    " from core.bill_versions v join core.bills b on b.id = v.bill_id"
)

# The versions with no text (the partial index bill_versions_no_text serves it).
_VERSIONS = (
    _COLUMNS + " where b.jurisdiction_id = %s and v.removed_at is null and v.url is not null"
    " and v.text_sha256 is null"
)

# The versions stored since a time: ids are uuid v7, so a range of the primary key.
_NEW = (
    _COLUMNS + " where v.id >= %s::uuid and b.jurisdiction_id = %s and v.removed_at is null"
    " and v.url is not null"
)

# The versions at these URLs (the hash index bill_versions_url serves each).
_AT = (
    _COLUMNS + " where v.url = any(%s::text[]) and b.jurisdiction_id = %s and v.removed_at is null"
)

# Every version of these bills: the first run's read, a thousand bills a statement.
_OF_BILLS = _COLUMNS + " where v.bill_id = any(%s::uuid[]) and v.removed_at is null"


def _versions(conn: Any, state: State, sql: str, params: tuple[Any, ...]) -> list[Version]:
    cur = conn.cursor()
    cur.execute(sql, params)
    out = [
        Version(str(r[0]), str(r[1]), r[2], bool(r[3]), r[4])
        for r in cur.fetchall()
        if r[2] is not None and (urlsplit(r[2]).hostname or "").lower() in state.hosts
    ]
    conn.commit()
    return out


def versions(conn: Any, state: State) -> list[Version]:
    """The state's live versions with no text."""
    return _versions(conn, state, _VERSIONS, (state.jurisdiction_id,))


def new_versions(conn: Any, state: State, since: datetime) -> list[Version]:
    """The state's live versions stored since `since`, with text or not."""
    return _versions(conn, state, _NEW, (str(_uuid_at(since)), state.jurisdiction_id))


def versions_at(conn: Any, state: State, urls: Iterable[str]) -> list[Version]:
    """The state's live versions at these URLs, at most `CHUNK` URLs a statement."""
    todo = sorted(set(urls))
    out: list[Version] = []
    for i in range(0, len(todo), CHUNK):
        out += _versions(conn, state, _AT, (todo[i : i + CHUNK], state.jurisdiction_id))
    return out


def all_versions(conn: Any, state: State) -> list[Version]:
    """Every live version of the state, `CHUNK` bills a statement."""
    cur = conn.cursor()
    cur.execute("select id from core.bills where jurisdiction_id = %s", (state.jurisdiction_id,))
    bills = sorted(str(r[0]) for r in cur.fetchall())
    conn.commit()
    out: list[Version] = []
    for i in range(0, len(bills), CHUNK):
        out += _versions(conn, state, _OF_BILLS, (bills[i : i + CHUNK],))
    return out


def _uuid_at(when: datetime) -> uuid.UUID:
    """The smallest uuid v7 of the millisecond `when`."""
    ms = int(when.timestamp() * 1000) & ((1 << 48) - 1)
    return uuid.UUID(int=ms << 80)


def _since(conn: Any, state: State) -> datetime | None:
    """When the versions the next run reads as new begin: NEW_SINCE before the last succeeded
    run of the state started. None when no run succeeded."""
    cur = conn.cursor()
    cur.execute(
        "select max(started_at) from ingest.runs where adapter = %s and status = 'succeeded'",
        (state.adapter,),
    )
    row = cur.fetchone()
    conn.commit()
    return None if row is None or row[0] is None else row[0] - NEW_SINCE


def marker(f: Listed) -> str:
    """A listed file's time and size, as `ingest.bulk_text_files` remembers it."""
    return f"{f.modified.isoformat()} {f.size}"


def _last_fetched(conn: Any, urls: list[str]) -> dict[str, datetime]:
    """The newest stored text fetch of each URL that answered with the file. An error answer
    (Hawaii's `www` host answers with a bot challenge) does not count as a fetch. At most `CHUNK`
    URLs a statement, committed between statements (K-312)."""
    out: dict[str, datetime] = {}
    cur = conn.cursor()
    for i in range(0, len(urls), CHUNK):
        cur.execute(
            "select url, max(fetched_at) from ingest.raw_objects"
            " where source = %s and http_status = 200 and url = any(%s::text[]) group by url",
            (SOURCE, urls[i : i + CHUNK]),
        )
        out.update({r[0]: r[1] for r in cur.fetchall()})
        conn.commit()
    return out


def _last_listings(conn: Any, urls: list[str]) -> dict[str, tuple[bytes, int]]:
    """The SHA-256 and HTTP status of the newest stored listing of each URL, in one read on the
    raw_objects (url, fetched_at) index."""
    if not urls:
        return {}
    cur = conn.cursor()
    cur.execute(
        "select distinct on (url) url, sha256, http_status from ingest.raw_objects"
        " where source = %s and url = any(%s::text[]) order by url, fetched_at desc, id desc",
        (LISTING_SOURCE, urls),
    )
    out = {r[0]: (bytes(r[1]), int(r[2] or 0)) for r in cur.fetchall()}
    conn.commit()
    return out


def _open_jobs(conn: Any, version_ids: list[str]) -> dict[str, str]:
    """version id -> the status of its open fetch_text job (pending or running)."""
    out: dict[str, str] = {}
    cur = conn.cursor()
    for i in range(0, len(version_ids), CHUNK):
        cur.execute(
            "select payload ->> 'version_id', status from ingest.jobs"
            " where kind = 'fetch_text' and status in ('pending', 'running')"
            " and dedupe_key = any(%s::text[])",
            ([f"fetch_text:{v}" for v in version_ids[i : i + CHUNK]],),
        )
        out.update({r[0]: r[1] for r in cur.fetchall()})
        conn.commit()
    return out


def _claim(conn: Any, version_ids: list[str], me: str) -> dict[str, Job]:
    """Claim the pending fetch_text jobs of these versions, as a worker claims one."""
    if not version_ids:
        return {}
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set status = 'running', attempts = attempts + 1, locked_by = %s,"
        " locked_at = now() where kind = 'fetch_text' and status = 'pending'"
        " and dedupe_key = any(%s::text[])"
        " returning id, kind, payload, attempts, max_attempts",
        (me, [f"fetch_text:{v}" for v in version_ids]),
    )
    out = {
        r[2]["version_id"]: Job(int(r[0]), r[1], r[2], int(r[3]), int(r[4])) for r in cur.fetchall()
    }
    conn.commit()
    return out


def _finish_jobs(conn: Any, version_ids: list[str], me: str) -> int:
    """Mark the fetch_text jobs of versions that now have text done: the one this run claimed,
    a pending one, and a dead one (an earlier fetch that failed for good, from another host)."""
    if not version_ids:
        return 0
    cur = conn.cursor()
    keys = [f"fetch_text:{v}" for v in version_ids]
    done = (
        "update ingest.jobs set status = 'done', finished_at = now(), last_error = null,"
        " locked_by = null, locked_at = null"
        " where kind = 'fetch_text' and dedupe_key = any(%s::text[])"
    )
    # The open jobs and the dead ones apart, so each statement fits one partial index
    # (jobs_open_dedupe, jobs_dead_dedupe); together they read all of ingest.jobs (decision 0371).
    cur.execute(
        done + " and status in ('pending', 'running') and (status = 'pending' or locked_by = %s)",
        (keys, me),
    )
    n = max(int(cur.rowcount), 0)
    cur.execute(done + " and status = 'dead'", (keys,))
    n += max(int(cur.rowcount), 0)
    conn.commit()
    return n


def first_run(conn: Any, state: State) -> bool:
    """No earlier run of this state finished: this one is the backfill (rule 5)."""
    cur = conn.cursor()
    cur.execute(
        "select 1 from ingest.runs where adapter = %s and status = 'succeeded' limit 1",
        (state.adapter,),
    )
    found = cur.fetchone() is not None
    conn.commit()
    return not found


@dataclass
class _Fetched:
    listed: Listed
    url: str  # the URL fetched
    group: list[Version]  # the versions whose URL is this file
    replace: bool


def list_state(
    conn: Any,
    store: TextStore,
    run_id: int,
    state: State,
    http: Fetcher,
    ftp: FtpLister | None,
    folders: Iterable[str],
    counts: Counts,
) -> dict[str, Listed] | None:
    """Each folder's listing, stored first (rule 3), as key -> file. None when robots.txt
    disallows a listing: the state is skipped for this run."""
    files: dict[str, Listed] = {}
    folders = sorted(folders)
    last = _last_listings(conn, [state.listing_url(f) for f in folders])
    for folder in folders:
        url = state.listing_url(folder)
        try:
            if url.startswith("ftp://"):
                assert ftp is not None, "an FTP listing needs an FTP client"
                lines = ftp.dir_lines(url)
                resp = Response(url, 200 if lines else 404, "text/plain", "\n".join(lines).encode())
            else:
                resp = http.get(url)
        except RobotsDisallowed:
            counts.skipped_robots += 1
            counts.errors.append({"url": url, "error": "robots.txt disallows the listing"})
            return None
        part = RawPart("listing", url, datetime.now(UTC), resp.status, resp.media_type, resp.body)
        if last.get(url) == (part.sha256, resp.status):
            # The same bytes as the last stored listing of this folder: that row and its object
            # are the raw payload of this parse, and an unchanged fetch writes nothing (rule 4).
            counts.listings_unchanged += 1
        else:
            store_raw(
                conn,
                store,
                run_id,
                RawObject(RawRef(LISTING_SOURCE, f"{state.code}:{folder}"), (part,)),
            )
            conn.commit()
        counts.folders += 1
        if resp.status == 404:
            counts.folders_missing += 1
            continue
        if resp.status != 200:
            counts.errors.append({"url": url, "error": f"HTTP {resp.status}"})
            continue
        if url.startswith("ftp://"):
            found = parse_dos(resp.body.decode("utf-8", "replace").splitlines(), folder, state.tz)
        else:
            found = parse_iis(resp.body, state.tz)
        for f in found:
            files[key(f.path)] = f
    return files


def plan(
    vs: list[Version],
    files: dict[str, Listed],
    last: dict[str, datetime],
    jobs: dict[str, str],
    state: State,
    counts: Counts,
) -> list[_Fetched]:
    """The files to fetch, newest versions first: each with every version whose URL it is."""
    groups: dict[str, list[Version]] = defaultdict(list)
    for v in vs:
        counts.versions += 1
        counts.missing += not v.has_text
        k = key(v.url)
        if k in files:
            counts.listed += 1
            counts.missing_listed += not v.has_text
            groups[k].append(v)
    out: list[_Fetched] = []
    for k, group in groups.items():
        listed = files[k]
        url = state.fetch_url(listed)
        if any(jobs.get(v.id) == "running" for v in group):
            counts.held += len(group)
            continue
        fetched = max(
            (t for t in (last.get(u) for v in group for u in (v.url, url)) if t is not None),
            default=None,
        )
        if fetched is not None and fetched >= listed.modified + SLACK:
            continue  # fetched since the file last changed
        need = [v for v in group if not v.has_text]
        if fetched is None and not need:
            continue  # text from before any stored fetch: nothing says the file changed
        out.append(_Fetched(listed, url, group, replace=not need))
    out.sort(key=lambda f: max(str(v.version_date or "") for v in f.group), reverse=True)
    return out


def sync(
    conn: Any,
    store: TextStore,
    state: State,
    http: Fetcher,
    ftp: FtpLister | None = None,
    *,
    deadline: float | None = None,
    report: bool = False,
    clock: Callable[[], float] = time.monotonic,
) -> Counts:
    """One run for one state. `report` lists the folders and counts coverage, fetching no file."""
    counts = Counts()
    kind: RunKind = "backfill" if first_run(conn, state) else "live"
    run_id = start_run(conn, state.adapter, state.jurisdiction_id, kind)
    status = "failed"
    try:
        remembered = [] if report else remembered_folders(conn, state)
        since = _since(conn, state) if remembered else None
        if since is None:
            vs = all_versions(conn, state)
        else:
            vs = _unique(versions(conn, state) + new_versions(conn, state, since))
        folders = {f.lower(): f for f in [*remembered, *(folder_of(v.url) for v in vs)]}
        files = list_state(conn, store, run_id, state, http, ftp, folders.values(), counts)
        if files is None:
            status = "succeeded"
            return counts
        if since is not None:
            vs = _changed(conn, state, vs, files)
        listed = [v for v in vs if key(v.url) in files]
        jobs = _open_jobs(conn, [v.id for v in listed])
        urls = sorted(
            {v.url for v in listed} | {state.fetch_url(files[key(v.url)]) for v in listed}
        )
        todo = plan(vs, files, _last_fetched(conn, urls), jobs, state, counts)
        if not report:
            done = _fetch_all(conn, store, run_id, state, http, todo, counts, deadline, clock)
            _remember(conn, state, vs, files, jobs, todo, done)
        status = "succeeded"
        return counts
    except BaseException as e:
        # A database error (a statement timeout) aborts the transaction: roll it back, so the run
        # can be closed with the reason instead of the process dying with it (K-300).
        conn.rollback()
        counts.errors.append({"ref": "", "error": f"{type(e).__name__}: {e}"})
        raise
    finally:
        finish_run(conn, run_id, status, counts.as_dict(), counts.errors[:50])


def _unique(vs: Iterable[Version]) -> list[Version]:
    return list({v.id: v for v in vs}.values())


# A remembered URL's path decoded as `key` and `folder_of` decode it (before lower case), when
# SQL can do it exactly as urllib does: 'scheme://host/path' in printable ASCII with no query, no
# fragment, no trailing space, and no percent escape but '%20'. Null for any other URL, which
# Python decodes itself. Lets the database send folders and changed files, not every URL
# remembered (K-1050).
_DECODED = (
    "with f as (select path, marker,"
    " case when raw ~ '^/[ -~]*$' and raw !~ '[?#]' and raw !~ ' $'"
    " and strpos(replace(raw, '%20', ' '), '%') = 0 then replace(raw, '%20', ' ') end as dec"
    " from (select path, marker,"
    " substring(path from '^[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9.:@_-]*(/.*)$') as raw"
    " from ingest.bulk_text_files where source = %s) r)"
)
# Each remembered folder once (`folder_of`), or the whole URL when SQL cannot decode it.
_FOLDERS = (
    _DECODED + " select distinct regexp_replace(dec, '/[^/]*$', ''),"
    " case when dec is null then path end from f"
)
# The remembered URLs whose file the listing (key, marker) shows with another marker, and every
# URL SQL cannot decode: the rest are unchanged or not listed, which `_changed` skips anyway. A
# listing holds each key once. An equality join, and not an `exists` with the marker test inside:
# that one compared every URL with every file (Hawaii: 37,652 by 37,647).
_CHANGED = (
    _DECODED + " select f.path, f.marker from f left join unnest(%s::text[], %s::text[]) l(k, m)"
    ' on l.k = lower(f.dec collate "C") where f.dec is null or l.m <> f.marker'
)


def remembered_folders(conn: Any, state: State) -> list[str]:
    """The folder (`folder_of`) of every URL the state remembers, each once: empty when it
    remembers none."""
    cur = conn.cursor()
    cur.execute(_FOLDERS, (state.adapter,))
    rows = cur.fetchall()
    conn.commit()
    return [str(f) if f is not None else folder_of(str(p)) for f, p in rows]


def _remembered_changed(conn: Any, state: State, files: dict[str, Listed]) -> list[tuple[str, str]]:
    """(URL, marker) of the remembered URLs whose listed file may have changed: a superset of
    those whose file the listing shows with another time or size."""
    keys = sorted(files)
    cur = conn.cursor()
    # Always a hash or merge join: a table with no statistics yet looks like one row, and a
    # nested loop would then scan the whole listing for each URL.
    cur.execute("set local enable_nestloop = off")
    cur.execute(_CHANGED, (state.adapter, keys, [marker(files[k]) for k in keys]))
    rows = [(str(p), str(m)) for p, m in cur.fetchall()]
    conn.commit()
    return rows


def _changed(
    conn: Any,
    state: State,
    vs: list[Version],
    files: dict[str, Listed],
) -> list[Version]:
    """`vs` with the versions at the remembered URLs whose file the listing now shows with
    another time or size (or shows at all, for a URL remembered as not handled). A remembered
    URL no live version has any more is forgotten."""
    have = {v.url for v in vs}
    want = []
    for url, seen in _remembered_changed(conn, state, files):
        f = files.get(key(url))
        if url not in have and f is not None and marker(f) != seen:
            want.append(url)
    found = versions_at(conn, state, want)
    gone = sorted(set(want) - {v.url for v in found})
    for i in range(0, len(gone), CHUNK):
        conn.cursor().execute(
            "delete from ingest.bulk_text_files where source = %s and path = any(%s::text[])",
            (state.adapter, gone[i : i + CHUNK]),
        )
        conn.commit()
    return _unique(vs + found)


def _remember(
    conn: Any,
    state: State,
    vs: list[Version],
    files: dict[str, Listed],
    jobs: dict[str, str],
    todo: list[_Fetched],
    done: set[str],
) -> None:
    """Remember each read version's URL with its file's listed time and size, once this run
    handled it: found it current or wrote its text. A version this run left (another worker
    holds it, its fetch failed, the run ran out of time) or whose file no listing shows is
    remembered with '' so the next listing that shows its file reads it again. A URL already
    remembered with the same marker is left as it is, compared in the database (K-1050)."""
    held = {key(v.url) for v in vs if jobs.get(v.id) == "running"}
    left = {v.id for f in todo for v in f.group} - done
    marks: dict[str, str] = {}
    for v in vs:
        k = key(v.url)
        m = "" if k not in files or k in held or v.id in left else marker(files[k])
        marks[v.url] = "" if marks.get(v.url) == "" else m
    paths = sorted(marks)
    for i in range(0, len(paths), CHUNK):
        chunk = paths[i : i + CHUNK]
        conn.cursor().execute(_REMEMBER, (state.adapter, chunk, [marks[p] for p in chunk]))
        conn.commit()


# `bulk.remember`, writing only a URL that is new or whose marker changed (K-1050).
_REMEMBER = (
    "insert into ingest.bulk_text_files (source, path, marker)"
    " select %s, p, m from unnest(%s::text[], %s::text[]) x(p, m)"
    " on conflict (source, path) do update set marker = excluded.marker, seen_at = now()"
    " where ingest.bulk_text_files.marker <> excluded.marker"
)


def _fetch_all(
    conn: Any,
    store: TextStore,
    run_id: int,
    state: State,
    http: Fetcher,
    todo: list[_Fetched],
    counts: Counts,
    deadline: float | None,
    clock: Callable[[], float],
) -> set[str]:
    """Fetch and publish the planned files. Returns the ids of the versions whose text is now
    stored (written, or the same text again)."""
    me = f"{worker_id()}:{state.adapter}"
    finished: set[str] = set()
    for i in range(0, len(todo), BATCH):
        if deadline is not None and clock() >= deadline:
            return finished
        batch = todo[i : i + BATCH]
        claimed = _claim(conn, [v.id for f in batch for v in f.group if not v.has_text], me)
        # A job another worker claimed since the plan was made stays its own.
        now_open = _open_jobs(conn, [v.id for f in batch for v in f.group])
        items: list[Publish] = []
        owners: list[str] = []
        failures: list[tuple[Job, str, bool]] = []
        for f in batch:
            if any(now_open.get(v.id) == "running" and v.id not in claimed for v in f.group):
                counts.held += len(f.group)
                continue
            try:
                text, source_key, is_pdf = _fetch_one(conn, store, run_id, http, f)
            except Exception as e:  # noqa: BLE001 - this file's error; the run goes on
                counts.failed += 1
                counts.errors.append({"url": f.url, "error": f"{type(e).__name__}: {e}"[:500]})
                failures += [
                    (claimed[v.id], str(e), isinstance(e, PermanentJobError))
                    for v in f.group
                    if v.id in claimed
                ]
                continue
            counts.fetched += 1
            for v in f.group:
                items.append(
                    Publish(
                        v.bill_id,
                        v.id,
                        v.url,
                        text,
                        source_key,
                        enactment=is_session_law(v.url) and is_pdf,
                        replace=f.replace,
                    )
                )
                owners.append(v.id)
        results = publish_texts(conn, store, items)
        done: list[str] = []
        for p, r in zip(items, results, strict=True):
            if isinstance(r, Exception):
                counts.failed += 1
                counts.errors.append({"url": p.url, "error": f"{type(r).__name__}: {r}"[:500]})
                if p.version_id in claimed:
                    failures.append((claimed[p.version_id], str(r), False))
                continue
            assert isinstance(r, FetchResult)
            if r.fetched:
                counts.published += 1
            else:
                counts.unchanged += 1
            done.append(p.version_id)
        _finish_jobs(conn, done, me)
        fail_many(conn, failures)
        finished.update(done)
    return finished


def _fetch_one(
    conn: Any, store: TextStore, run_id: int, http: Fetcher, f: _Fetched
) -> tuple[Any, str, bool]:
    """Fetch one listed file, store it first (rule 3), and read its text."""
    try:
        resp = http.get(f.url)
    except RobotsDisallowed as e:
        raise PermanentJobError(f"{f.url}: robots.txt disallows fetching it") from e
    part = RawPart("text", f.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)
    store_raw(conn, store, run_id, RawObject(RawRef(SOURCE, f.group[0].id), (part,)))
    conn.commit()
    if bot_challenge(resp):
        raise PermanentJobError(f"{f.url}: HTTP {resp.status}, a bot challenge, not the document")
    if resp.status != 200:
        raise RuntimeError(f"{f.url}: HTTP {resp.status}")
    text = read_text(f.url, resp.body, resp.media_type)
    return (
        text,
        object_key(SOURCE, hashlib.sha256(resp.body).digest()),
        resp.body.startswith(b"%PDF-"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--states", default=",".join(STATES), help="comma-separated: wa,hi,mi,ct")
    parser.add_argument("--minutes", type=float, default=50.0, help="stop fetching after this")
    parser.add_argument(
        "--report", action="store_true", help="list the folders and count coverage only"
    )
    args = parser.parse_args(argv)

    from kestrel_ingest.db import connect
    from kestrel_ingest.http import live_user_agent
    from kestrel_ingest.text.worker import _normalizer_url, _store

    ua = live_user_agent()
    http, ftp = PoliteClient(ua), FtpClient(ua)
    conn, store = connect(_normalizer_url()), _store()
    codes = [c.strip() for c in args.states.split(",") if c.strip()]
    return run_states(conn, store, http, ftp, codes, minutes=args.minutes, report=args.report)


def run_states(
    conn: Any,
    store: TextStore,
    http: Fetcher,
    ftp: FtpClient,
    codes: list[str],
    *,
    minutes: float,
    report: bool = False,
) -> int:
    """One run per state in turn. A state whose run fails is closed as failed and the next state
    still runs (K-300): one state's database error used to end the job for every state after it.
    Returns 1 when any state failed."""
    end = time.monotonic() + minutes * 60
    failed = 0
    for n, code in enumerate(codes):
        state = STATES[code]
        # Each state gets an even share of the time left, so one state's backfill never takes
        # the others' turn.
        deadline = time.monotonic() + (end - time.monotonic()) / (len(codes) - n)
        session = None
        try:
            if state.list_base.startswith("ftp://"):
                session = ftp.open(urlsplit(state.list_base).hostname or "")
            counts = sync(conn, store, state, http, session, deadline=deadline, report=report)
        except Exception as e:  # noqa: BLE001 - the run row holds the reason; the next state runs
            failed += 1
            print(f"bulk text {code}: failed: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            continue
        finally:
            if session is not None:
                session.close()
        share = counts.listed / counts.versions if counts.versions else 0.0
        missing = counts.missing_listed / counts.missing if counts.missing else 0.0
        print(
            f"bulk text {code}: {counts.listed}/{counts.versions} versions listed ({share:.1%}),"
            f" {counts.missing_listed}/{counts.missing} without text ({missing:.1%}); "
            f"{counts.as_dict()}",
            flush=True,
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
