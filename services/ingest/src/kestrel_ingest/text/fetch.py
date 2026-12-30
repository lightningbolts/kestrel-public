"""The text fetch job: one bill version's printed PDF to text, lines, and diffs (K-12).

A version published only as an HTML page or a Word file stores its text with no line table
(decision 0091), as a PDF without margin numbers does (decision 0077). A scanned PDF with no text
layer is read by OCR (decision 0103): its text is marked as OCR text, and no diff is stored
between it and another version, so an OCR misread never shows as a change.

The normalizer queues a `fetch_text` job for each new version (spec section 5, step 5). The
worker runs it:

1. Fetch the version's URL with the polite client, then store the payload in object storage and
   one `ingest.raw_objects` row before anything parses it (AGENTS.md rule 3), even when the
   answer is an HTTP error.
2. Extract the clean text and the printed line table (`pdf_lines`), store the text in object
   storage, and write `core.bill_versions` (text hash and keys, page count) and its printed
   line map (`core.bill_version_line_maps`, decision 0050) in one transaction, with the
   version's sections in `core.bill_version_sections` (K-17), the base text of amendment
   drafts. The transaction holds a per-bill advisory lock through steps 3 and 4, so two
   versions of one bill never publish at once. The diffs of step 3 are computed before that
   transaction opens, and it only writes them, after checking under the lock that the
   neighbours diffed are still the neighbours (decision 0286).
3. Diff the version against its neighbours, the versions just before and just after it among the
   bill's versions with text, and store each diff in `core.bill_version_diffs`, with the page and
   line of each change in both versions. Any other pair waits for a reader to ask for it: the bill
   page queues a `diff_versions` job (`diff_pair`), and the diff is kept from then on (decision
   0050). Storing every pair grew as the square of a bill's versions.
4. Queue a `summarize` job and a `summarize_detail` job for the version, and a `related_bills`
   job for the bill (decision 0065). A Washington session law also gets a `parse_enactment`
   job (K-68, `text/after_enactment.py`).

A version whose URL another version's text was read from, around when it appeared, takes that
text, line map and payload with no request (`text/reuse.py`, decision 0367).

The job runs as the normalizer role, the only writer of `core` (rule 2). Running it again on a
version that already has text only fills in its sections if they are missing (a version fetched
before K-17), from the stored text, without fetching again.
"""

from __future__ import annotations

import hashlib
import json
import uuid
import zipfile
from bisect import bisect_right
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote, urlsplit, urlunsplit
from xml.etree import ElementTree

from kestrel_ingest.http import Response
from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import (
    clear_version_text,
    set_version_sections,
    set_version_texts,
    set_versions_sections,
    version_has_drafts,
)
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runs import store_raw
from kestrel_ingest.text import diff as text_diff
from kestrel_ingest.text import documents, reuse
from kestrel_ingest.text.after_enactment import is_session_law, queue_enactments
from kestrel_ingest.text.detail import queue_details
from kestrel_ingest.text.embeddings import queue_newest as queue_embeddings
from kestrel_ingest.text.hosts import (
    no_answer,
    no_answer_error,
    not_version_text,
    robots_disallowed,
    unreachable,
)
from kestrel_ingest.text.ocr import extract_ocr
from kestrel_ingest.text.pdf_lines import BillText, extract_text, without_nul
from kestrel_ingest.text.related import queue_related_many
from kestrel_ingest.text.sections import Section
from kestrel_ingest.text.sections import split as split_sections

SOURCE = "bill-text"

# The diff of one pair that is no longer a neighbour pair, except a pair a reader asked for: its
# diff_versions job, in any status, keeps it (decision 0050). The job check reads the
# jobs_diff_versions index (K-300, decision 0375); without it every publish scanned ingest.jobs.
# One statement a pair, by the whole primary key, with no join: a delete that joined an unnest
# of the pairs ran as a hash join under a generic plan and read all of the 2 GB table on every
# publish, 356 million pages in eleven days (K-706, decision 0687). A round drops at most one
# pair per text it publishes.
DROP_NEIGHBOUR_DIFF = (
    "delete from core.bill_version_diffs"
    " where from_version_id = %s and to_version_id = %s"
    " and not exists (select 1 from ingest.jobs j where j.kind = 'diff_versions'"
    " and j.dedupe_key = %s)"
)


def drop_neighbour_diffs(cur: Any, pairs: Sequence[tuple[str, str]]) -> None:
    """Delete the diffs of these (from, to) pairs, keeping the pairs a reader asked for."""
    for f, t in pairs:
        # The key as the job's own: 'diff_versions:' and each id as Postgres prints a uuid.
        f, t = str(uuid.UUID(str(f))), str(uuid.UUID(str(t)))
        cur.execute(DROP_NEIGHBOUR_DIFF, (f, t, f"diff_versions:{f}:{t}"))


class TextStore(RawStore, Protocol):
    def get(self, key: str) -> bytes: ...


class Fetcher(Protocol):
    def get(self, url: str) -> Response: ...


# Hosts a legislature retired whose files still sit at the same path on another host. Open
# States stores Illinois versions under beta.ilga.gov, which stopped resolving in 2026; the
# same paths answer on www.ilga.gov (decision 0079). ingest.url_host maps the same hosts, so a
# job's host is the one paced here (decision 0093); change both together.
MOVED_HOSTS = {"beta.ilga.gov": "www.ilga.gov"}


def quote_url(url: str) -> str:
    """Percent-encode the path ("House Bills" has a space), leaving encoded bytes alone, and
    send a retired host's URL to the host that now serves it."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host in MOVED_HOSTS:
        parts = parts._replace(netloc=parts.netloc.replace(host, MOVED_HOSTS[host], 1))
    return urlunsplit(parts._replace(path=quote(parts.path, safe="/%-_.~")))


# Documents listed as versions (by a fast adapter or by Open States) whose robots.txt disallows
# them, by host and path prefix: SUTRA's `/SutraFiles/*` and `/SutraFilesGen/*` (K-150). The job
# fails these for good without a fetch. Since K-236 the polite client reads robots.txt by RFC
# 9309 and refuses these paths itself (decision 0314); this list stays so the job needs no
# robots.txt request to know it.
_DISALLOWED_DOCUMENTS = (("sutra.oslpr.org", "/SutraFiles"),)


def disallowed_document(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return any(host == h and parts.path.startswith(p) for h, p in _DISALLOWED_DOCUMENTS)


def bot_challenge(resp: Response) -> bool:
    """A bot challenge page (Cloudflare's "Just a moment..."), not the document. Retrying gets
    the same page, so the job fails for good instead of asking six more times."""
    return resp.status in (403, 429, 503) and (
        b"challenges.cloudflare.com" in resp.body[:20000] or b"cf_chl_opt" in resp.body[:20000]
    )


# Listed media types of a document that is not a web page. An HTML answer for one is an error or
# notice page (a moved file, a sign-in page), not the document.
_DOCUMENT_MEDIA = ("application/pdf", "application/msword", "application/vnd.openxmlformats")


def read_text(url: str, body: bytes, media_type: str | None, listed: str | None = None) -> BillText:
    """The version's text from the fetched bytes. The bytes decide the format, not the media
    type, except that an HTML answer for a version listed as a PDF or a Word file is refused.
    A PDF reads with its printed line table when it has margin numbers; a PDF without them, an
    HTML page, and a Word file read as text alone, with no line table (decisions 0077 and
    0091). A PDF with no text layer (a scan) is read by OCR (decision 0103). A document with no
    text fails for good."""
    if body.startswith(b"%PDF-"):
        # One parse of the pages: the margin-numbered text, or, with no margin numbers
        # (Oregon's enrolled bills), the text alone (decisions 0077 and 0367).
        text = extract_text(body)
        if text.lines:
            return _no_nul(text)
        kind = "PDF has no text layer"
        if not text.text.strip():
            # A scan: read the page images (decision 0103).
            text, kind = extract_ocr(body), "scanned PDF has no text OCR can read"
    else:
        try:
            if documents.is_docx(body):
                text, kind = documents.extract_docx(body), "Word document has no text"
            elif documents.is_doc(body):
                text, kind = documents.extract_doc(body), "Word document has no text"
            elif documents.is_html(body):
                if (listed or "").lower().startswith(_DOCUMENT_MEDIA):
                    raise PermanentJobError(f"{url}: an HTML page, not the {listed} it lists")
                text, kind = documents.extract_html(body), "page has no bill text"
            else:
                raise PermanentJobError(
                    f"{url}: no text extractor for {media_type or 'unknown media'}"
                )
        except (documents.DocError, zipfile.BadZipFile, ElementTree.ParseError) as e:
            raise PermanentJobError(f"{url}: unreadable document: {e}") from e
    if not text.text.strip():
        raise PermanentJobError(f"{url}: the {kind}")
    return _no_nul(text)


def _no_nul(text: BillText) -> BillText:
    """Postgres text holds no NUL, and a NUL in a section body failed the whole job (decision
    0221). A NUL is never part of the printed text. Line offsets shift with the text, so a version
    with a line table drops the NULs line by line."""
    return without_nul(text) if "\x00" in text.text else text


def text_key(sha256: bytes) -> str:
    h = sha256.hex()
    return f"text/{h[:2]}/{h}.txt"


@dataclass(frozen=True)
class FetchResult:
    version_id: str
    fetched: bool  # False when the version already had text
    lines: int = 0
    diffs: int = 0
    coarse: int = 0  # changed pieces the diffs left whole (decision 0286)


def _locate(
    lines: Sequence[tuple[int, int, int, int]], offset: int, ends: Sequence[int] | None = None
) -> list[int] | None:
    """[page, line] of the first printed line that ends after `offset` (the line holding it, or
    the next line after a gap). `ends` is each line's end, in order, to search by halves."""
    if not lines:
        return None
    k = bisect_right(ends if ends is not None else [ln[3] for ln in lines], offset)
    page, line = (lines[k] if k < len(lines) else lines[-1])[:2]
    return [page, line]


def _stored_lines(cur: Any, version_id: str) -> list[tuple[int, int, int, int]]:
    cur.execute(
        "select pages, lines, char_starts, char_ends from core.bill_version_line_maps"
        " where version_id = %s",
        (version_id,),
    )
    row = cur.fetchone()
    if row is None:
        return []
    return [(int(p), int(n), int(a), int(b)) for p, n, a, b in zip(*row, strict=True)]


def diff_record(
    old: str,
    new: str,
    old_lines: Sequence[tuple[int, int, int, int]],
    new_lines: Sequence[tuple[int, int, int, int]],
    budget: text_diff.Budget | None = None,
) -> tuple[int, int, list[dict[str, Any]]]:
    """(words added, words removed, hunks), each hunk with the [page, line] where its change
    starts in the old (`old_at`) and the new (`new_at`) version. `budget` bounds the diff's
    work and counts the changed pieces it left whole (decision 0286)."""
    segments = text_diff.diff(old, new, budget)
    hunks = text_diff.hunks(segments)
    old_ends, new_ends = [ln[3] for ln in old_lines], [ln[3] for ln in new_lines]
    for h in hunks:
        h["old_at"] = _locate(old_lines, h["change_old_offset"], old_ends)
        h["new_at"] = _locate(new_lines, h["change_new_offset"], new_ends)
    added, removed = text_diff.word_counts(segments)
    return added, removed, hunks


Diff = tuple[int, int, list[dict[str, Any]]]


def write_diff(cur: Any, from_id: str, to_id: str, record: Diff) -> None:
    """Insert or replace one computed diff."""
    write_diffs(cur, [(from_id, to_id, record)])


def write_diffs(cur: Any, diffs: Sequence[tuple[str, str, Diff]]) -> None:
    """Insert or replace computed diffs, each (from id, to id, diff), in one statement; no pair
    may come twice (decision 0313)."""
    if not diffs:
        return
    cur.execute(
        "insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version,"
        " words_added, words_removed, hunks)"
        " select f, t, %s, a, r, h::jsonb from unnest(%s::uuid[], %s::uuid[], %s::int[],"
        " %s::int[], %s::text[]) with ordinality x(f, t, a, r, h, i) order by i"
        " on conflict (from_version_id, to_version_id) do update set"
        " diff_version = excluded.diff_version, words_added = excluded.words_added,"
        " words_removed = excluded.words_removed, hunks = excluded.hunks, created_at = now()",
        (
            text_diff.DIFF_VERSION,
            [str(f) for f, _, _ in diffs],
            [str(t) for _, t, _ in diffs],
            [d[0] for _, _, d in diffs],
            [d[1] for _, _, d in diffs],
            [json.dumps(d[2]) for _, _, d in diffs],
        ),
    )


def _line_rows(version_id: str, text: BillText) -> tuple[Any, ...]:
    return (
        version_id,
        [ln.page for ln in text.lines],
        [ln.line for ln in text.lines],
        [ln.char_start for ln in text.lines],
        [ln.char_end for ln in text.lines],
    )


# The bill page's order of versions (apps/web/lib/data/versions.ts, billVersions).
_TEXT_ORDER = "ordinal, version_date nulls last, id"


def neighbours(
    cur: Any, bill_id: str, version_id: str
) -> tuple[tuple[str, str, bool] | None, tuple[str, str, bool] | None]:
    """(id, text key, read by OCR) of the versions just before and just after `version_id` among
    the bill's versions with text that are not removed, in the bill page's order, or None at
    either end."""
    cur.execute(
        "select id, text_object_key, text_from_ocr from core.bill_versions where bill_id = %s"
        " and removed_at is null and (text_object_key is not null or id = %s)"
        f" order by {_TEXT_ORDER}",
        (bill_id, version_id),
    )
    rows = [(str(r[0]), r[1], bool(r[2])) for r in cur.fetchall()]
    ids = [r[0] for r in rows]
    if version_id not in ids:
        return None, None
    i = ids.index(version_id)
    return (rows[i - 1] if i > 0 else None), (rows[i + 1] if i + 1 < len(rows) else None)


def diff_pair(conn: Any, store: TextStore, from_id: str, to_id: str) -> bool:
    """Store the diff of two versions of one bill that a reader asked for (a `diff_versions`
    job). Returns False when it is already stored, when either version is removed or has no text
    yet, or when either was read by OCR (decision 0103), or when either got new text while the
    diff was computed (that text's own job diffs it again)."""
    cur = conn.cursor()
    pair = (
        "select f.text_object_key, t.text_object_key, f.text_from_ocr or t.text_from_ocr"
        " from core.bill_versions f"
        " join core.bill_versions t on t.bill_id = f.bill_id and t.id = %s"
        " and t.removed_at is null"
        " where f.id = %s and f.removed_at is null and not exists (select 1"
        "   from core.bill_version_diffs d"
        "   where d.from_version_id = f.id and d.to_version_id = t.id)"
    )
    cur.execute(pair, (to_id, from_id))
    row = cur.fetchone()
    if row is None or row[0] is None or row[1] is None or row[2]:
        conn.commit()
        return False
    from_lines, to_lines = _stored_lines(cur, from_id), _stored_lines(cur, to_id)
    # The diff is computed with no transaction open, so no lock or snapshot is held meanwhile
    # (decision 0286).
    conn.commit()
    record = diff_record(
        store.get(row[0]).decode("utf-8"), store.get(row[1]).decode("utf-8"), from_lines, to_lines
    )
    try:
        # Hold both versions until the diff is stored: a new document under either one clears
        # its text and deletes its diffs (pipeline/commit.py), and that update now waits for
        # this one, so a diff of the old text never outlives it. Locked in id order, so two such
        # jobs never deadlock.
        cur.execute(
            "select id from core.bill_versions where id = any(%s::uuid[]) order by id for share",
            ([from_id, to_id],),
        )
        cur.execute(pair, (to_id, from_id))
        now = cur.fetchone()
        if (
            now is None
            or tuple(now) != tuple(row)
            or _stored_lines(cur, from_id) != from_lines
            or _stored_lines(cur, to_id) != to_lines
        ):
            # Either version got new text, or the same words on other pages, meanwhile.
            conn.rollback()
            return False
        write_diff(cur, from_id, to_id, record)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return True


def _backfill_sections(conn: Any, store: TextStore, version_id: str) -> None:
    """Sections for a version whose text was stored before K-17 split versions into sections, or
    before an unsectioned version got its one "Text" section (decision 0056): any version with
    text and no section past the title."""
    cur = conn.cursor()
    cur.execute(
        "select v.text_object_key from core.bill_versions v where v.id = %s"
        " and v.text_object_key is not null and not exists"
        " (select 1 from core.bill_version_sections s where s.version_id = v.id"
        " and s.ordinal > 0)",
        (version_id,),
    )
    row = cur.fetchone()
    if row is None:
        conn.commit()
        return
    try:
        set_version_sections(cur, version_id, split_sections(store.get(row[0]).decode("utf-8")))
    except Exception:
        conn.rollback()
        raise
    conn.commit()


def fetch_text(
    conn: Any, store: TextStore, fetcher: Fetcher, run_id: int, version_id: str
) -> FetchResult:
    cur = conn.cursor()
    # The version, and another version's text from the same URL to take instead of a fetch
    # (text/reuse.py), in one statement.
    cur.execute(
        "select v.bill_id, v.url, v.media_type, v.text_sha256, d.id, d.text_object_key,"
        " d.pdf_object_key, d.page_count, d.text_from_ocr from core.bill_versions v"
        + reuse.donor_join("v.id", "v.url")
        + " where v.id = %s",
        (reuse.REUSE_WINDOW, version_id),
    )
    row = cur.fetchone()
    conn.commit()
    if row is None:
        raise PermanentJobError(f"no core.bill_versions row {version_id}")
    bill_id, url, listed, existing = str(row[0]), row[1], row[2], row[3]
    if existing is not None:
        _backfill_sections(conn, store, version_id)
        return FetchResult(version_id, False)
    if not_version_text(url):
        raise PermanentJobError(f"{url}: a bill page, not the text of a version")
    if unreachable(url):
        # A bot challenge on every request, or a robots.txt that disallows us (decision 0392).
        why = "robots.txt disallows fetching it" if robots_disallowed(url) else "a bot challenge"
        raise PermanentJobError(f"{url}: the site restricts automated access ({why})")
    donor = reuse.donor_of(row[4:])
    if donor is not None:
        # The same file's text, read for another version: no request (decision 0367).
        got = reuse.donor_texts(conn.cursor(), store, [donor])[donor.version_id]
        conn.commit()
        if isinstance(got, Exception):
            raise got
        return publish_text(
            conn,
            store,
            bill_id=bill_id,
            version_id=version_id,
            url=url,
            text=got,
            source_object_key=donor.source_key,
            enactment=is_session_law(url) and donor.is_pdf,
        )
    if disallowed_document(url):
        # Before robots.txt: a host we never read from costs no robots.txt request (K-289).
        raise PermanentJobError(f"{url}: listed only; the site's robots.txt disallows it")
    allowed = getattr(fetcher, "allowed", None)
    try:
        if allowed is not None and not allowed(quote_url(url)):
            # Colorado lists its versions, but robots.txt disallows the downloads (K-122): asking
            # again will not change the answer.
            raise PermanentJobError(f"{url}: robots.txt disallows fetching it")

        # Step 1: fetch, then store the payload before any parsing.
        # An error answer is stored too, so its body is there to read when the job fails.
        fetch_url = quote_url(url)
        resp = fetcher.get(fetch_url)
    except Exception as e:
        # A site that never answers (decision 0293): the worker pauses its other fetches.
        if no_answer(e):
            raise no_answer_error(url, e) from e
        raise
    part = RawPart("text", url, datetime.now(UTC), resp.status, resp.media_type, resp.body)
    store_raw(conn, store, run_id, RawObject(RawRef(SOURCE, version_id), (part,)))
    if bot_challenge(resp):
        raise PermanentJobError(f"{url}: HTTP {resp.status}, a bot challenge, not the document")
    if resp.status != 200:
        raise RuntimeError(f"{url}: HTTP {resp.status}")

    # Step 2: text and printed lines.
    text = read_text(url, resp.body, resp.media_type, listed)
    return publish_text(
        conn,
        store,
        bill_id=bill_id,
        version_id=version_id,
        url=url,
        text=text,
        source_object_key=object_key(SOURCE, part.sha256),
        enactment=is_session_law(url) and resp.body.startswith(b"%PDF-"),
    )


# A publish computes its diffs again at most this many times when a neighbour gets new text
# while they are computed; past that the attempt fails and the job retries.
PLAN_TRIES = 3
# Object storage reads and writes of one batch run this many at a time (decision 0313). They hold
# no database connection.
STORE_THREADS = 8

Neighbour = tuple[str, str, bool]
LineRow = tuple[int, int, int, int]


@dataclass(frozen=True)
class Publish:
    """One text for `publish_texts`: the arguments of `publish_text`."""

    bill_id: str
    version_id: str
    url: str
    text: BillText
    source_object_key: str | None
    enactment: bool = False
    replace: bool = False


@dataclass(frozen=True)
class _Plan:
    """The diffs one version's text makes with its neighbours, computed before any write."""

    neighbours: tuple[Neighbour | None, Neighbour | None]
    # The neighbours' line maps the diffs placed their hunks on: a new PDF of the same words
    # keeps the text key but can print them on other pages.
    lines: dict[str, list[tuple[int, int, int, int]]]
    diffs: list[tuple[str, str, Diff]]  # (from id, to id, diff), earlier to later
    coarse: int


def _settled(stored_sha: Any, sha: bytes, replace: bool) -> bool:
    """Another worker stored this version's text while this one fetched, or it is the same text
    again."""
    return stored_sha is not None and (not replace or bytes(stored_sha) == sha)


def publish_text(
    conn: Any,
    store: TextStore,
    *,
    bill_id: str,
    version_id: str,
    url: str,
    text: BillText,
    source_object_key: str | None,
    enactment: bool = False,
    replace: bool = False,
) -> FetchResult:
    """Steps 2 to 4 for a version's text, however it was read: store the text, then write the
    version's text, line map and sections, its diffs against its neighbours, and its follow-up
    jobs in one transaction. `source_object_key` is the stored payload the text was read from.

    The diffs are computed first, with no transaction open; the transaction takes the bill's
    lock, checks that the neighbours are the ones diffed, and only writes (decision 0286). When
    a neighbour changed meanwhile, the diffs are computed again.

    A version that already has text is left alone, unless `replace` is set and the new text
    differs: then the old text and what was made from it are cleared first (California's pubinfo
    zips resend a version whose XML the Legislature corrected, K-184). The same text again writes
    nothing. The text is not part of a bill snapshot, so this never changes `content_hash` or
    `changed_at` (rule 4) and records no event (rule 5).

    It is `publish_texts` with one text, so the job worker and the fleet's batches write the
    same rows the same way."""
    item = Publish(bill_id, version_id, url, text, source_object_key, enactment, replace)
    [result] = publish_texts(conn, store, [item])
    if isinstance(result, Exception):
        raise result
    return result


def publish_texts(
    conn: Any, store: TextStore, items: Sequence[Publish], *, threads: int = STORE_THREADS
) -> list[FetchResult | Exception]:
    """`publish_text` for many texts, with a few statements and one transaction for each round
    of them however many there are (decision 0313). Returns each text's result, or the error
    that `publish_text` would have raised for it, in order.

    A round holds at most one version of each bill, so a bill's versions publish one after
    another, in the order given, each seeing the one before it, as one call each would. A round
    whose transaction fails is published again one text at a time, so one bad text fails alone.
    A text whose neighbours changed while its diffs were computed goes to the next round, up to
    PLAN_TRIES times, as in `publish_text`."""
    n = len(items)
    results: list[FetchResult | Exception | None] = [None] * n
    keys: dict[int, tuple[str, str]] = {}  # (bill, version) as the database prints them
    shas: dict[int, bytes] = {}
    for i, p in enumerate(items):
        try:
            keys[i] = (str(uuid.UUID(str(p.bill_id))), str(uuid.UUID(str(p.version_id))))
        except ValueError as e:
            results[i] = e
            continue
        shas[i] = hashlib.sha256(p.text.text.encode("utf-8")).digest()
    # Each text in object storage first, once per distinct text.
    first: dict[bytes, int] = {}
    for i, sha in shas.items():
        first.setdefault(sha, i)

    def put(i: int) -> None:
        store.put(
            text_key(shas[i]), items[i].text.text.encode("utf-8"), "text/plain; charset=utf-8"
        )

    stored = dict(zip(first, _each(put, list(first.values()), threads), strict=True))
    sections: dict[int, list[Section]] = {}
    for i, sha in shas.items():
        if isinstance(stored[sha], Exception):
            results[i] = stored[sha]
            continue
        try:
            sections[i] = split_sections(items[i].text.text)
        except Exception as e:  # noqa: BLE001 - this text's error, as publish_text raises it
            results[i] = e

    ctx = _Batch(conn, store, items, keys, shas, sections, threads)
    tries = dict.fromkeys(range(n), 0)
    todo = [i for i in range(n) if results[i] is None]
    while todo:
        round_: list[int] = []
        later: list[int] = []
        bills: set[str] = set()
        for i in todo:
            (later if keys[i][0] in bills else round_).append(i)
            bills.add(keys[i][0])
        try:
            done, retry = ctx.round(round_)
        except Exception as e:  # noqa: BLE001 - a round that failed goes one text at a time
            if len(round_) == 1:
                done, retry = {round_[0]: e}, []
            else:
                done, retry = {}, []
                for i in round_:
                    try:
                        one_done, one_retry = ctx.round([i])
                    except Exception as e1:  # noqa: BLE001 - this text's own error
                        one_done, one_retry = {i: e1}, []
                    done.update(one_done)
                    retry += one_retry
        for i, r in done.items():
            results[i] = r
        for i in retry:
            tries[i] += 1
            if tries[i] >= PLAN_TRIES:
                results[i] = RuntimeError(
                    f"{items[i].url}: the bill's other versions kept changing while it was diffed"
                )
        todo = sorted([i for i in retry if results[i] is None] + later)
    out: list[FetchResult | Exception] = []
    for res in results:
        assert res is not None
        out.append(res)
    return out


def _each(fn: Any, args: list[Any], threads: int) -> list[Any]:
    """`fn` of each argument, `threads` at a time: each result, or the exception it raised."""

    def one(a: Any) -> Any:
        try:
            return fn(a)
        except Exception as e:  # noqa: BLE001 - handed back for its own item
            return e

    if len(args) <= 1 or threads <= 1:
        return [one(a) for a in args]
    with ThreadPoolExecutor(min(threads, len(args))) as pool:
        return list(pool.map(one, args))


def _neighbours_many(cur: Any, pairs: list[tuple[str, str]]) -> list[tuple[Any, Any]]:
    """`neighbours` for many (bill, version) pairs, at most one version of each bill, in one
    statement."""
    bills = [b for b, _ in pairs]
    assert len(set(bills)) == len(bills), "one version of a bill at a time"
    cur.execute(
        "select bill_id, id, text_object_key, text_from_ocr from core.bill_versions"
        " where bill_id = any(%s::uuid[]) and removed_at is null"
        " and (text_object_key is not null or id = any(%s::uuid[]))"
        f" order by bill_id, {_TEXT_ORDER}",
        (bills, [v for _, v in pairs]),
    )
    by_bill: dict[str, list[Neighbour]] = {}
    for r in cur.fetchall():
        by_bill.setdefault(str(r[0]), []).append((str(r[1]), r[2], bool(r[3])))
    out: list[tuple[Any, Any]] = []
    for bill, version_id in pairs:
        rows = by_bill.get(bill, [])
        ids = [r[0] for r in rows]
        if version_id not in ids:
            out.append((None, None))
            continue
        k = ids.index(version_id)
        out.append(((rows[k - 1] if k > 0 else None), (rows[k + 1] if k + 1 < len(rows) else None)))
    return out


def _stored_lines_many(cur: Any, version_ids: list[str]) -> dict[str, list[LineRow]]:
    """`_stored_lines` for many versions in one statement; a version with none is missing."""
    if not version_ids:
        return {}
    cur.execute(
        "select version_id, pages, lines, char_starts, char_ends from core.bill_version_line_maps"
        " where version_id = any(%s::uuid[])",
        (version_ids,),
    )
    return {
        str(r[0]): [(int(p), int(n), int(a), int(b)) for p, n, a, b in zip(*r[1:], strict=True)]
        for r in cur.fetchall()
    }


@dataclass
class _Batch:
    conn: Any
    store: TextStore
    items: Sequence[Publish]
    keys: dict[int, tuple[str, str]]
    shas: dict[int, bytes]
    sections: dict[int, list[Section]]
    threads: int

    def round(self, idx: list[int]) -> tuple[dict[int, FetchResult | Exception], list[int]]:
        """Publish these texts, of distinct bills, in one transaction. Returns each finished
        text's result or its own error, and the texts whose neighbours changed while they were
        diffed. Rolls back and raises when a statement fails."""
        try:
            return self._round(idx)
        except Exception:
            self.conn.rollback()
            raise

    def _round(self, idx: list[int]) -> tuple[dict[int, FetchResult | Exception], list[int]]:
        conn, items, keys = self.conn, self.items, self.keys
        cur = conn.cursor()
        out: dict[int, FetchResult | Exception] = {}
        cur.execute(
            "select id, text_sha256 from core.bill_versions where id = any(%s::uuid[])",
            ([keys[i][1] for i in idx],),
        )
        stored = {str(r[0]): r[1] for r in cur.fetchall()}
        conn.commit()
        live: list[int] = []
        for i in idx:
            p = items[i]
            if keys[i][1] not in stored:
                out[i] = RuntimeError(f"no core.bill_versions row {p.version_id}")
            elif _settled(stored[keys[i][1]], self.shas[i], p.replace):
                out[i] = FetchResult(p.version_id, False)
            else:
                live.append(i)
        if not live:
            return out, []
        plans = self._plan(live, out)
        ready = [i for i in live if i in plans]
        if not ready:
            return out, []

        # One text job per bill at a time from here to commit. Without this, two workers that
        # publish two versions of one bill at once each miss the other's uncommitted text, and
        # the pair never gets a diff. The locks are held to the end of the transaction, and each
        # statement after them sees every version that was committed before they were granted,
        # so the neighbours read here are the ones to diff. A batch takes its bills' locks in
        # one order, so two writers never wait on each other's.
        cur.execute(
            "select count(pg_advisory_xact_lock(hashtextextended('bill-text:' || b, 0)))"
            " from unnest(%s::text[]) with ordinality x(b, i)",
            (sorted({str(items[i].bill_id) for i in ready}),),
        )
        cur.execute(
            "select id, text_sha256, url from core.bill_versions where id = any(%s::uuid[])",
            ([keys[i][1] for i in ready],),
        )
        now = {str(r[0]): (r[1], r[2]) for r in cur.fetchall()}
        current = dict(zip(ready, _neighbours_many(cur, [keys[i] for i in ready]), strict=True))
        lines = _stored_lines_many(cur, sorted({v for i in ready for v in plans[i].lines}))
        write: list[tuple[int, Any]] = []
        retry: list[int] = []
        for i in ready:
            p, plan = items[i], plans[i]
            if keys[i][1] not in now:
                out[i] = RuntimeError(f"no core.bill_versions row {p.version_id}")
                continue
            stored_sha, stored_url = now[keys[i][1]]
            if _settled(stored_sha, self.shas[i], p.replace):
                out[i] = FetchResult(p.version_id, False)
            elif stored_url != p.url:
                # The committer gave the version a new document while this job fetched the old
                # one (decision 0057). Its new job is deduplicated against this running one, so
                # fail this attempt and let the retry read the new URL.
                out[i] = RuntimeError(
                    f"{p.url}: the version's URL changed to {stored_url} during the fetch"
                )
            elif current[i] != plan.neighbours or any(
                lines.get(v, []) != had for v, had in plan.lines.items()
            ):
                # A neighbour got, changed or lost its text or line map while the diffs were
                # computed.
                retry.append(i)
            else:
                write.append((i, stored_sha))
        if not write:
            conn.rollback()
            return out, retry
        self._write(cur, write, plans)
        conn.commit()
        for i, _ in write:
            p, plan = items[i], plans[i]
            out[i] = FetchResult(
                p.version_id, True, len(p.text.lines), len(plan.diffs), plan.coarse
            )
        return out, retry

    def _plan(self, live: list[int], out: dict[int, FetchResult | Exception]) -> dict[int, _Plan]:
        """Read the neighbours and their line maps, end the read transaction, then diff with none
        open: a 1,167-page diff held its locks for over an hour (decision 0286). A text whose
        neighbour cannot be read gets that error."""
        conn, items, keys = self.conn, self.items, self.keys
        cur = conn.cursor()
        around = dict(zip(live, _neighbours_many(cur, [keys[i] for i in live]), strict=True))
        # No diff touches OCR text, whose misreads would show as changes (decision 0103).
        others = {
            i: [] if items[i].text.ocr else [v for v in around[i] if v is not None and not v[2]]
            for i in live
        }
        lines = _stored_lines_many(cur, sorted({v[0] for i in live for v in others[i]}))
        conn.commit()
        text_keys = sorted({v[1] for i in live for v in others[i]})
        texts = dict(zip(text_keys, _each(self.store.get, text_keys, self.threads), strict=True))
        plans: dict[int, _Plan] = {}
        for i in live:
            p, (before, after) = items[i], around[i]
            new_lines = [(ln.page, ln.line, ln.char_start, ln.char_end) for ln in p.text.lines]
            had = {v[0]: lines.get(v[0], []) for v in others[i]}
            diffs: list[tuple[str, str, Diff]] = []
            coarse = 0
            try:
                for other_id, other_key, _ in others[i]:
                    body = texts[other_key]
                    if isinstance(body, Exception):
                        raise body
                    other_text = body.decode("utf-8")
                    budget = (
                        text_diff.Budget()
                    )  # each diff its own, so one never coarsens the other
                    if before is not None and other_id == before[0]:
                        record = diff_record(
                            other_text, p.text.text, had[other_id], new_lines, budget
                        )
                        diffs.append((other_id, p.version_id, record))
                    else:
                        record = diff_record(
                            p.text.text, other_text, new_lines, had[other_id], budget
                        )
                        diffs.append((p.version_id, other_id, record))
                    coarse += budget.coarse
            except Exception as e:  # noqa: BLE001 - this text's error, as publish_text raises it
                out[i] = e
                continue
            plans[i] = _Plan((before, after), had, diffs, coarse)
        return plans

    def _write(self, cur: Any, write: list[tuple[int, Any]], plans: dict[int, _Plan]) -> None:
        """Steps 2 to 4 for the texts that are ready, inside the round's transaction."""
        items, shas = self.items, self.shas
        _write_texts(
            cur,
            [
                (items[i].version_id, shas[i], stored_sha, items[i].source_object_key)
                for i, stored_sha in write
            ],
            [items[i].text for i, _ in write],
            [self.sections[i] for i, _ in write],
        )
        # Step 3: the diffs against the neighbours, computed above.
        write_diffs(cur, [d for i, _ in write for d in plans[i].diffs])
        # This version now sits between two that were neighbours: their diff, stored when one of
        # them was published first, is no longer a neighbour pair. A pair a reader asked for (its
        # diff_versions job) is kept (decision 0050).
        pairs = [
            (plans[i].neighbours[0][0], plans[i].neighbours[1][0])  # type: ignore[index]
            for i, _ in write
            if not items[i].text.ocr
            and plans[i].neighbours[0] is not None
            and plans[i].neighbours[1] is not None
        ]
        drop_neighbour_diffs(cur, pairs)
        # Step 4: a summary follows the text.
        version_ids = [str(items[i].version_id) for i, _ in write]
        cur.execute(
            "insert into ingest.jobs (kind, payload, dedupe_key)"
            " select 'summarize', jsonb_build_object('version_id', v), 'summarize:' || v"
            " from unnest(%s::text[]) with ordinality x(v, i) order by i on conflict do nothing",
            (version_ids,),
        )
        # K-54: the detailed summary, and the bill's related list from its newest text.
        queue_details(cur, version_ids)
        queue_related_many(cur, [str(items[i].bill_id) for i, _ in write])
        queue_embeddings(cur, version_ids)
        # K-68: a Washington session law's dates and vetoes, from the stored PDF.
        queue_enactments(cur, [str(items[i].version_id) for i, _ in write if items[i].enactment])


def _write_texts(
    cur: Any,
    versions: list[tuple[str, bytes, Any, str | None]],
    texts: list[BillText],
    sections: list[list[Section]],
) -> None:
    """The versions' texts, line maps and sections, inside the publish transaction. Each version
    is (id, text hash, the hash it had, the stored payload's key)."""
    for (version_id, _, stored_sha, _), _text in zip(versions, texts, strict=True):
        if stored_sha is not None:
            clear_version_text(cur, version_id)
    set_version_texts(
        cur,
        [
            (version_id, sha, text_key(sha), source_object_key, text.page_count, text.ocr)
            for (version_id, sha, _, source_object_key), text in zip(versions, texts, strict=True)
        ],
    )
    # A version an amendment draft uses keeps its line map and sections, the base the draft's
    # edits and citations were written against (decision 0280).
    drafted = [
        stored_sha is not None and version_has_drafts(cur, version_id)
        for version_id, _, stored_sha, _ in versions
    ]
    lined = [
        (v[0], t) for v, t, d in zip(versions, texts, drafted, strict=True) if t.lines and not d
    ]
    if lined:
        cur.execute(
            "insert into core.bill_version_line_maps"
            " (version_id, pages, lines, char_starts, char_ends)"
            " select v, array_agg(p order by i), array_agg(n order by i), array_agg(a order by i),"
            " array_agg(b order by i) from unnest(%s::uuid[], %s::smallint[], %s::smallint[],"
            " %s::int[], %s::int[]) with ordinality x(v, p, n, a, b, i) group by v"
            " on conflict (version_id) do update set pages = excluded.pages,"
            " lines = excluded.lines, char_starts = excluded.char_starts,"
            " char_ends = excluded.char_ends",
            (
                [v for v, t in lined for _ in t.lines],
                [ln.page for _, t in lined for ln in t.lines],
                [ln.line for _, t in lined for ln in t.lines],
                [ln.char_start for _, t in lined for ln in t.lines],
                [ln.char_end for _, t in lined for ln in t.lines],
            ),
        )
    # A version read with no margin numbers has no line table, and none from an earlier PDF of
    # the same version may stay behind to cite the wrong lines.
    unlined = [
        v[0] for v, t, d in zip(versions, texts, drafted, strict=True) if not t.lines and not d
    ]
    if unlined:
        cur.execute(
            "delete from core.bill_version_line_maps where version_id = any(%s::uuid[])",
            (unlined,),
        )
    set_versions_sections(
        cur,
        [(v[0], s, d) for v, s, d in zip(versions, sections, drafted, strict=True)],
    )
