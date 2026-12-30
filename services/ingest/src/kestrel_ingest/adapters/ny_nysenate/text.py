"""New York bill text in bulk from Open Legislation (K-247, decision 0327).

    python -m kestrel_ingest.adapters.ny_nysenate.text [--session YEAR ...] [--workers 4]
        [--limit N]

Every New York version row points at its PDF on legislation.nysenate.gov
(`/pdf/bills/<session>/<printNo>`: the fast adapter writes https, Open States http). The text
fleet reads those PDFs one page fetch at a time. Open Legislation gives the same text as plain
text, every amendment version of a bill in one response, so one request fills a whole bill.

* **Which bills.** Each start reads the New York versions with no text yet whose URL is such a
  PDF, for the session years followed (`live.sessions_followed`: the current one, and the next
  from December of an even year), or the `--session` years given. They are grouped by bill, so
  each bill costs one request (`endpoints.bill_text`). A version that already has text keeps it:
  the text is the same words, and a PDF's text keeps its printed page numbers.
* **Pace.** The host's approved rate, 9 requests a second (`http.HOST_RATES`, decision 0327),
  from `--workers` threads (default 4, the key's limit of requests at once). A 429 waits and
  tries again, up to `RETRIES` times; then the bill waits for the next start.
* **Writing.** Each response goes to object storage from its fetch thread, and its
  `ingest.raw_objects` row is committed (25 to a statement) before it is read (rule 3). The
  plain text has the printed margin numbers of the PDF, so `read_plain` gives the same clean
  text and the same page and line table as the PDF reading would. The texts go through
  `text.fetch.publish_texts`, the text job's own steps (text, line map, sections, neighbour
  diffs, summary jobs), so versions, sections and diffs are written exactly as the fleet writes
  them. Text is not part of the bill
  snapshot: `content_hash` and `changed_at` never move (rule 4) and no event is recorded.
* **The fleet's jobs.** A version this fills has its waiting `fetch_text` job marked done, so
  the fleet makes no page fetch for it. The normalizer still queues the jobs: without the key
  (decision 0045) the fleet's PDF fetches are New York's only text.
* **Runs.** One `ingest.runs` row (adapter `ny-nysenate-text`). The first, with no cursor, is a
  backfill (rule 5); later ones are live. Neither writes an event.

Without `NEW_YORK_API_KEY` it prints that it skipped New York and opens no database connection.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.adapters.ny_nysenate.parse import NY, ShapeChanged
from kestrel_ingest.pipeline.adapter import Cursor, RawPart
from kestrel_ingest.pipeline.raw_store import object_key
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
)
from kestrel_ingest.text.fetch import FetchResult, Publish, TextStore, publish_texts
from kestrel_ingest.text.pdf_lines import BillText, PrintedLine, _numbered_lines, _plain_lines

SOURCE = "ny-nysenate-text"
WORKERS = 4  # Open Legislation allows 4 requests at once per key
RETRIES = 4  # tries of a bill that answers 429 before it waits for the next start
BATCH = 50  # texts per publish_texts call
RAW_BATCH = 25  # raw_objects rows per statement
_PDF = re.compile(r"^https?://legislation\.nysenate\.gov/pdf/bills/(\d{4})/([A-Z])(\d+)([A-Z]?)$")
# A margin number: '  12  text' (the same form pdf_lines reads in a PDF's layout text).
_MARGIN = re.compile(r"^ *(\d{1,3}) {2,}\S")


@dataclass(frozen=True)
class Version:
    id: str
    bill_id: str
    url: str
    print_no: str  # 'S1234A'


def bill_of(url: str) -> tuple[int, str, str] | None:
    """(session year, base print number, print number) of a version URL Open Legislation
    serves, or None for any other URL."""
    m = _PDF.match(url)
    if not m:
        return None
    return int(m[1]), f"{m[2]}{m[3]}", f"{m[2]}{m[3]}{m[4]}"


# --- reading ----------------------------------------------------------------------------------


def _pages(full_text: str) -> list[str]:
    """The printed pages of a plain full text. A form feed ends a page where the text has one;
    otherwise a margin number 1 after higher ones starts the next page, as each page's lines
    are numbered from 1."""
    chunks = full_text.replace("\r\n", "\n").split("\f")
    pages: list[str] = []
    for chunk in chunks:
        current: list[str] = []
        last = 0
        for line in chunk.split("\n"):
            m = _MARGIN.match(line)
            if m and int(m[1]) == 1 and last > 1:
                pages.append("\n".join(current))
                current, last = [], 0
            if m:
                last = int(m[1])
            current.append(line)
        pages.append("\n".join(current))
    return [p for p in pages if p.strip()]


def read_plain(full_text: str) -> BillText:
    """The clean text and printed line table of a version's plain full text, read as
    `pdf_lines.extract` reads the PDF's layout text: the margin-numbered lines are the bill
    text, and a page header or footer is not. A text with no margin numbers (some resolutions)
    reads with the plain-page rule and no line table (decision 0077)."""
    pages = _pages(full_text)
    parts: list[str] = []
    lines: list[PrintedLine] = []
    pos = 0
    for page_no, page in enumerate(pages, start=1):
        for number, indented, text in _numbered_lines(page):
            if parts:
                sep = "\n" if indented else ("" if parts[-1].endswith("-") else " ")
                parts.append(sep)
                pos += len(sep)
            parts.append(text)
            lines.append(PrintedLine(page_no, number, text, pos, pos + len(text)))
            pos += len(text)
    if lines:
        return BillText("".join(parts), tuple(lines), len(pages))
    plain: list[str] = []
    for page_no, page in enumerate(pages, start=1):
        for starts, text in _plain_lines(page, page_no):
            if plain:
                plain.append("\n" if starts else ("" if plain[-1].endswith("-") else " "))
            plain.append(text)
    return BillText("".join(plain), (), len(pages) or None)


def version_texts(body: bytes) -> dict[str, str]:
    """Each amendment version's plain full text by print number ('S1234A'), from a bill
    response. A version with no text yet (not printed) is left out. A response that is not a
    bill raises ShapeChanged."""
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ShapeChanged(f"not JSON: {e}") from None
    if (
        not isinstance(doc, dict)
        or not doc.get("success")
        or not isinstance(doc.get("result"), dict)
    ):
        raise ShapeChanged(f"not a bill response: {str(doc.get('message', ''))[:200]}")
    items = (doc["result"].get("amendments") or {}).get("items")
    if not isinstance(items, dict):
        raise ShapeChanged("amendments.items is not a map")
    out: dict[str, str] = {}
    for amendment in items.values():
        print_no = amendment.get("printNo") if isinstance(amendment, dict) else None
        if not print_no:
            raise ShapeChanged("an amendment has no printNo")
        text = amendment.get("fullText")
        if isinstance(text, str) and text.strip():
            out[str(print_no)] = text
    return out


# --- the database -------------------------------------------------------------------------------

_WANTED = r"""
select v.id::text, v.bill_id::text, v.url
from core.bill_versions v
join core.bills b on b.id = v.bill_id
where b.jurisdiction_id = %s
  and v.removed_at is null
  and v.text_sha256 is null
  and v.url ~ '^https?://legislation\.nysenate\.gov/pdf/bills/\d{4}/[A-Z]\d+[A-Z]?$'
  and substring(v.url from '/pdf/bills/(\d{4})/')::int = any(%s::int[])
order by v.url
"""


def wanted(conn: Any, sessions: Iterable[int]) -> dict[tuple[int, str], list[Version]]:
    """The versions with no text, by (session year, base print number), newest session first."""
    cur = conn.cursor()
    cur.execute(_WANTED, (NY, sorted(set(sessions))))
    rows = cur.fetchall()
    conn.commit()
    bills: dict[tuple[int, str], list[Version]] = {}
    for version_id, bill_id, url in rows:
        found = bill_of(url)
        if found is None:
            continue
        session, base, print_no = found
        bills.setdefault((session, base), []).append(Version(version_id, bill_id, url, print_no))
    return dict(sorted(bills.items(), key=lambda kv: (-kv[0][0], kv[0][1])))


def settle_jobs(conn: Any, version_ids: Sequence[str]) -> int:
    """Mark the waiting `fetch_text` jobs of versions that now have text done, so the fleet
    fetches nothing for them. A running job is left to finish: it finds the text and stops."""
    if not version_ids:
        return 0
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set status = 'done', finished_at = now(), last_error = null"
        " where kind = 'fetch_text' and status in ('pending', 'failed')"
        " and dedupe_key = any(%s::text[])",
        ([f"fetch_text:{v}" for v in version_ids],),
    )
    n = max(int(cur.rowcount), 0)
    conn.commit()
    return n


# --- the run ------------------------------------------------------------------------------------


def fetch_bill(client: Any, session: int, base: str, sleep: Callable[[float], None]) -> RawPart:
    """One bill with its texts. A 429 (too many requests) waits 1, 2, 4 seconds and tries again;
    the last answer is returned whatever it is."""
    url = endpoints.bill_text(session, base)
    for attempt in range(RETRIES):
        resp = client.get(url)
        if resp.status != 429:
            break
        if attempt + 1 < RETRIES:
            sleep(float(2**attempt))
    return RawPart("bill", resp.url, datetime.now(UTC), resp.status, resp.media_type, resp.body)


def fetch_and_put(
    client: Any, store: TextStore, session: int, base: str, sleep: Callable[[float], None]
) -> RawPart:
    """`fetch_bill`, then the payload into object storage, in the fetch thread: object storage
    needs no database connection. Its `ingest.raw_objects` row follows in `record_raw`."""
    part = fetch_bill(client, session, base, sleep)
    store.put(object_key(SOURCE, part.sha256), part.body, part.media_type)
    return part


def record_raw(conn: Any, run_id: int, parts: Sequence[tuple[str, RawPart]]) -> None:
    """The `ingest.raw_objects` rows of payloads already in object storage, in one statement,
    committed before any of them is parsed (rule 3). Each is (ref key, part)."""
    if not parts:
        return
    values = ", ".join(["(%s, %s, %s, %s, %s, %s, %s, %s, %s)"] * len(parts))
    args: list[Any] = []
    for _, part in parts:
        args += [
            run_id,
            SOURCE,
            part.url,
            part.fetched_at,
            part.http_status,
            part.media_type,
            len(part.body),
            part.sha256,
            object_key(SOURCE, part.sha256),
        ]
    conn.cursor().execute(
        "insert into ingest.raw_objects"
        " (run_id, source, url, fetched_at, http_status, media_type, bytes, sha256, object_key)"
        f" values {values}",
        tuple(args),
    )
    conn.commit()


@dataclass
class Loaded:
    run_id: int
    status: str
    counts: Counter[str]
    errors: list[dict[str, str]]


def load(
    conn: Any,
    store: TextStore,
    client: Any,
    *,
    sessions: Iterable[int],
    workers: int = WORKERS,
    limit: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Loaded:
    """Fill the text of every wanted New York version (module docstring)."""
    cursor = load_cursor(conn, SOURCE, NY)
    kind: RunKind = "backfill" if not cursor.value else "live"
    run_id = start_run(conn, SOURCE, NY, kind)
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    bills = list(wanted(conn, sessions).items())
    if limit is not None:
        bills = bills[:limit]
    counts["bills"] = len(bills)
    counts["versions_wanted"] = sum(len(v) for _, v in bills)
    pending: list[Publish] = []

    def flush() -> None:
        if not pending:
            return
        results = publish_texts(conn, store, pending)
        filled: list[str] = []
        for item, result in zip(pending, results, strict=True):
            if isinstance(result, FetchResult):
                counts["published" if result.fetched else "text_kept"] += 1
                filled.append(str(item.version_id))
            else:
                counts["publish_failed"] += 1
                errors.append({"ref": item.url, "error": f"{type(result).__name__}: {result}"})
        counts["jobs_settled"] += settle_jobs(conn, filled)
        pending.clear()

    fetched: list[tuple[tuple[int, str], list[Version], RawPart]] = []

    def parse_fetched() -> None:
        """Record the fetched payloads' raw rows, then read and queue their texts."""
        if not fetched:
            return
        record_raw(conn, run_id, [(f"{k[0]}/{k[1]}", part) for k, _, part in fetched])
        for key, versions, part in fetched:
            counts["fetched"] += 1
            try:
                read_bill(key, versions, part)
            except Exception as e:  # noqa: BLE001 - this bill's error; the run goes on
                counts["failed"] += 1
                errors.append({"ref": f"{key[0]}/{key[1]}", "error": f"{type(e).__name__}: {e}"})
        fetched.clear()
        if len(pending) >= BATCH:
            flush()

    def read_bill(key: tuple[int, str], versions: list[Version], part: RawPart) -> None:
        session, base = key
        if part.http_status != 200:
            counts["http_error"] += 1
            errors.append({"ref": f"{session}/{base}", "error": f"HTTP {part.http_status}"})
            return
        texts = version_texts(part.body)
        source_key = object_key(SOURCE, part.sha256)
        for v in versions:
            raw = texts.get(v.print_no)
            text = read_plain(raw) if raw is not None else None
            if text is None or not text.text.strip():
                counts["no_text"] += 1
                continue
            counts["lined" if text.lines else "unlined"] += 1
            pending.append(Publish(v.bill_id, v.id, v.url, text, source_key))

    status = "succeeded"
    try:
        with ThreadPoolExecutor(max(1, workers)) as pool:
            queue = iter(bills)
            running: dict[Future[RawPart], tuple[tuple[int, str], list[Version]]] = {}

            def top_up() -> None:
                while len(running) < 2 * max(1, workers):
                    item = next(queue, None)
                    if item is None:
                        return
                    (session, base), versions = item
                    future = pool.submit(fetch_and_put, client, store, session, base, sleep)
                    running[future] = ((session, base), versions)

            top_up()
            while running:
                done, _ = wait(list(running), return_when=FIRST_COMPLETED)
                for future in done:
                    key, versions = running.pop(future)
                    try:
                        fetched.append((key, versions, future.result()))
                    except endpoints.KeyRejected:
                        raise
                    except Exception as e:  # noqa: BLE001 - this bill's error; the run goes on
                        counts["failed"] += 1
                        errors.append(
                            {"ref": f"{key[0]}/{key[1]}", "error": f"{type(e).__name__}: {e}"}
                        )
                top_up()
                if len(fetched) >= RAW_BATCH:
                    parse_fetched()
        parse_fetched()
        flush()
    except BaseException as e:
        status = "failed"
        errors.append({"ref": SOURCE, "error": f"{type(e).__name__}: {e}"})
        conn.rollback()
        finish_run(conn, run_id, status, dict(counts), errors[-50:])
        raise
    if errors:
        status = "partial"
    finish_run(conn, run_id, status, dict(counts), errors[-50:])
    save_cursor(
        conn,
        SOURCE,
        NY,
        Cursor({"checked_at": datetime.now(UTC).isoformat(), "last_run_id": run_id}),
    )
    return Loaded(run_id, status, counts, errors)


# --- command line -------------------------------------------------------------------------------


def _args(argv: list[str]) -> tuple[list[int], int, int | None] | None:
    sessions: list[int] = []
    workers, limit = WORKERS, None
    it = iter(argv)
    for flag in it:
        value = next(it, None)
        if value is None or not value.isdigit():
            return None
        if flag == "--session":
            sessions.append(int(value))
        elif flag == "--workers":
            workers = int(value)
        elif flag == "--limit":
            limit = int(value)
        else:
            return None
    if not 1 <= workers <= WORKERS:
        return None
    return sessions, workers, limit


def main(argv: list[str]) -> int:
    parsed = _args(argv)
    if parsed is None:
        print(__doc__, file=sys.stderr)
        return 2
    sessions, workers, limit = parsed
    key = endpoints.api_key()
    if key is None:
        # Decision 0045: a state whose legislature-issued key is missing is skipped, not failed.
        print(f"{SOURCE}: skipped: no key ({endpoints.KEY_VAR})")
        return 0
    from kestrel_ingest.adapters.ny_nysenate.live import sessions_followed
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    client = endpoints.KeyedClient(PoliteClient(live_user_agent()), key)
    conn = connect(normalizer_url())
    try:
        result = load(
            conn,
            raw_store(),
            client,
            sessions=sessions or sessions_followed(date.today()),
            workers=workers,
            limit=limit,
        )
    finally:
        conn.close()
    print(f"run {result.run_id} {SOURCE}: {result.status} {dict(result.counts)}")
    for error in result.errors[:20]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
