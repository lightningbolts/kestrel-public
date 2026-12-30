"""California version text from the pubinfo zips (K-184, decision 0272).

    python -m kestrel_ingest.adapters.ca_leginfo.text [--writers 4] [--uploads 16] <zip url>

Each `BILL_VERSION_TBL` row names, in its `bill_xml` column, the `.lob` file in the same zip that
holds the version's text as the Legislative Counsel's XML (CAML). Open States lists the same
version as a `billPdf.xhtml` link on leginfo.legislature.ca.gov, which answers every automated
request with a Cloudflare challenge, so the text job can never read it there (decision 0221).

* **Reading.** `extract` turns one version's XML into the clean text the text pipeline stores:
  one paragraph per line, a section's number on the line of its first paragraph ("SEC. 2.
  Section 65583 of the Government Code is amended to read:"), table cells split by tabs. An
  amended version marks struck text as `xm-deletion_mark` processing instructions, which the XML
  parser drops, so the text is the version as it now reads. The digest and the vote key come
  first, as on the printed bill.
* **When.** The daily runner (`live.py`) reads the text of every version row in each zip it
  applies, while the zip is in memory and after it went to raw storage (rule 3). The text goes
  to object storage under its own hash (`text/<sha>.txt`), and the version's row in the mirror
  keeps the XML's hash, the text's hash, and the raw key of the zip it came from. A version
  whose XML hash is unchanged is not read again.
* **Writing.** After a bill is committed, each of its versions whose stored text differs is
  written through `text.fetch.publish_text`, the text job's own steps 2 to 4 (text, sections,
  diffs, summary jobs), matched to `core.bill_versions` by URL, so a version Open States listed
  (the same `billPdf.xhtml` URL) gets its text as well. The same text again writes nothing.
  The text is not part of the snapshot: `content_hash` and `changed_at` never move for it
  (rule 4), and no event is recorded (rule 5).
* **Backfill.** The command line reads one zip, such as the archive of a past session
  (`pubinfo_2023.zip`) or the newest full dump, and writes the text of every version core
  holds at the matching URL that has no text yet; a version with text keeps it, because an
  archive can be older than that text. It stores the zip raw first and writes nothing to the
  mirror.
"""

from __future__ import annotations

import hashlib
import io
import re
import sys
import threading
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from typing import Any
from xml.etree import ElementTree

from kestrel_ingest.adapters.ca_leginfo.mirror import Doc, bill_of_version
from kestrel_ingest.adapters.ca_leginfo.parse import SOURCE, VERSION_URL
from kestrel_ingest.adapters.ca_leginfo.pubinfo import Row, read_zip
from kestrel_ingest.identity import CA
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore, object_key
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw
from kestrel_ingest.text.fetch import TextStore, publish_text, text_key
from kestrel_ingest.text.pdf_lines import BillText

TEXT_MEDIA = "text/plain; charset=utf-8"
# The fields a mirror version row carries for its text.
FIELDS = ("xml_sha256", "text_sha256", "text_source")
Fields = dict[str, str]


class BadXml(ValueError):
    """A version's `.lob` that is not readable CAML, or holds no text."""


# --- the XML -------------------------------------------------------------------------------------

# Elements that hold one paragraph. A cell's paragraphs stay on its row's line.
_BLOCK = {
    "p",
    "Preamble",
    "ActionLine",
    "LawHeadingText",
    "BudgetHeadingText",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "tr",
    "Title",
}
_CELL = {"td", "th"}
# Elements whose text is not the bill's: the clerk's list of corrections to a print.
_SKIP = {"Correction"}
_SPACE_SPANS = {"EnSpace", "EmSpace", "ThinSpace", "DottedLeaders"}
_RUN = re.compile(r"\s+")
_CELL_END = "\ue000"  # a cell's end, kept apart from the source's own tabs until the line is done
_CELLS = re.compile(" ?\ue000 ?")


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


class _Lines:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.buf: list[str] = []
        self.hold = False  # a section number waits for its first paragraph
        self.cells = 0

    def flush(self) -> None:
        line = _CELLS.sub("\t", _RUN.sub(" ", "".join(self.buf)).strip(" " + _CELL_END))
        self.buf = []
        if line:
            self.lines.append(line)

    def start_block(self) -> None:
        if self.cells:
            self.buf.append(" ")
        elif self.hold:
            self.hold = False
            self.buf.append(" ")
        else:
            self.flush()

    def end_block(self) -> None:
        if self.cells:
            self.buf.append(" ")
        elif not self.hold:
            self.flush()

    def walk(self, el: ElementTree.Element) -> None:
        name = _local(el.tag)
        if name in _SKIP:
            self._tail(el)
            return
        block = name in _BLOCK
        if name == "Num" and not self.cells:
            self.start_block()
        elif block:
            self.start_block()
        elif name in _CELL:
            self.cells += 1
        elif name == "br":
            if self.cells:
                self.buf.append(" ")
            else:
                self.flush()
        elif name == "Denominator":
            self.buf.append("/")
        elif name == "span" and (el.get("class") or "") in _SPACE_SPANS:
            self.buf.append(" ")
        if el.text:
            self.buf.append(el.text)
        for child in el:
            self.walk(child)
        if name == "Num" and not self.cells:
            self.buf.append(" ")
            self.hold = True
        elif block:
            self.end_block()
        elif name in _CELL:
            self.cells -= 1
            self.buf.append(_CELL_END)
        self._tail(el)

    def _tail(self, el: ElementTree.Element) -> None:
        if el.tail:
            self.buf.append(el.tail)


def _child(el: ElementTree.Element | None, name: str) -> ElementTree.Element | None:
    if el is None:
        return None
    for child in el:
        if _local(child.tag) == name:
            return child
    return None


def _plain(el: ElementTree.Element | None) -> str:
    return _RUN.sub(" ", "".join(el.itertext())).strip() if el is not None else ""


_KEY_LABELS = (
    ("VoteRequired", "Vote"),
    ("Appropriation", "Appropriation"),
    ("FiscalCommittee", "Fiscal Committee"),
    ("LocalProgram", "Local Program"),
)


def extract(xml: bytes) -> BillText:
    """One version's clean text from its CAML document."""
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as e:
        raise BadXml(f"unreadable XML: {e}") from e
    out = _Lines()
    desc = _child(root, "Description")
    title = _plain(_child(desc, "Title"))
    if title:
        out.lines.append(title)
    digest = _child(desc, "DigestText")
    if digest is not None and _plain(digest):
        out.lines.append("LEGISLATIVE COUNSEL'S DIGEST")
        out.walk(digest)
        out.flush()
    key = _child(desc, "DigestKey")
    if key is not None:
        parts = [
            f"{label}: {_plain(_child(key, tag)).replace('_', ' ').lower()}"
            for tag, label in _KEY_LABELS
            if _plain(_child(key, tag))
        ]
        if parts:
            out.lines.append("\t".join(parts))
    body = _child(root, "Bill")
    if body is None:
        body = _child(root, "Resolution")
    if body is not None:
        out.walk(body)
        out.hold = False
        out.flush()
    text = "\n".join(out.lines).replace("\x00", "")
    if body is None or not text.strip():
        raise BadXml("no bill text")
    return BillText(text, (), None)


# --- reading a zip -------------------------------------------------------------------------------


def text_fields(versions: Iterable[tuple[str, Mapping[str, Any]]]) -> dict[str, Fields]:
    """The text fields of mirror version rows, by version id."""
    return {
        vid: {f: str(v[f]) for f in FIELDS} for vid, v in versions if all(v.get(f) for f in FIELDS)
    }


def stored_fields(conn: Any) -> dict[str, Fields]:
    """The text fields of every version row in the mirror, by version id."""
    cur = conn.cursor()
    cur.execute(
        "select v.key, v.value from ingest.ca_pubinfo_bills b"
        " cross join lateral jsonb_each(b.doc -> 'versions') v"
        " where v.value ? 'xml_sha256'"
    )
    out = text_fields((str(k), v) for k, v in cur.fetchall())
    conn.commit()
    return out


def doc_versions(docs: Mapping[str, Doc]) -> Iterable[tuple[str, Mapping[str, Any]]]:
    for doc in docs.values():
        yield from doc["versions"].items()


def read_texts(
    store: RawStore,
    body: bytes,
    rows: Iterable[Row],
    prior: Mapping[str, Fields],
    source_key: str,
    counts: Counter[str],
    *,
    uploads: int = 1,
) -> dict[str, Fields]:
    """The text of every version row whose `.lob` this zip holds, by version id. A version whose
    XML is the one already read keeps its fields without being read again. Each new text goes to
    object storage under its own hash before the caller records it. `uploads` above 1 sends that
    many texts to object storage at once (each one is a HEAD and a PUT), and every upload has
    finished before this returns; the first upload error is raised."""
    pool = ThreadPoolExecutor(uploads, thread_name_prefix="ca-text-put") if uploads > 1 else None
    pending: set[Future[None]] = set()
    sent: set[str] = set()  # versions with the same text share one object; send it once

    def put(key: str, data: bytes) -> None:
        if key in sent:
            return
        sent.add(key)
        if pool is None:
            store.put(key, data, TEXT_MEDIA)
            return
        if len(pending) >= 4 * uploads:  # bound the texts held in memory
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            pending.difference_update(done)
            for f in done:
                f.result()
        pending.add(pool.submit(store.put, key, data, TEXT_MEDIA))

    try:
        out = _read_texts(body, rows, prior, source_key, counts, put)
        for f in pending:
            f.result()
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
    return out


def _read_texts(
    body: bytes,
    rows: Iterable[Row],
    prior: Mapping[str, Fields],
    source_key: str,
    counts: Counter[str],
    put: Callable[[str, bytes], None],
) -> dict[str, Fields]:
    out: dict[str, Fields] = {}
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = {n.upper(): n for n in z.namelist()}
        for row in rows:
            vid, lob = str(row["bill_version_id"]), row.get("bill_xml")
            name = names.get(str(lob or "").upper())
            if name is None:
                counts["text_missing"] += 1
                continue
            xml = z.read(name)
            xml_sha = hashlib.sha256(xml).hexdigest()
            old = prior.get(vid)
            if old is not None and old["xml_sha256"] == xml_sha:
                out[vid] = dict(old)
                continue
            try:
                text = extract(xml)
            except BadXml:
                counts["text_unreadable"] += 1
                continue
            data = text.text.encode("utf-8")
            sha = hashlib.sha256(data).digest()
            put(text_key(sha), data)
            out[vid] = {"xml_sha256": xml_sha, "text_sha256": sha.hex(), "text_source": source_key}
            counts["texts_read"] += 1
    return out


def apply_texts(
    docs: Mapping[str, Doc], texts: Mapping[str, Fields], prior: Mapping[str, Fields]
) -> set[str]:
    """Put the text fields on the documents' version rows: the zip's own, else the ones the row
    had before it was replaced. Returns the bills a version's text changed for."""
    changed: set[str] = set()
    for bill_id, doc in docs.items():
        for vid, row in doc["versions"].items():
            fields = texts.get(vid) or prior.get(vid)
            if fields is None:
                continue
            if prior.get(vid, {}).get("text_sha256") != fields["text_sha256"]:
                changed.add(bill_id)
            row.update(fields)
    return changed


# --- writing core --------------------------------------------------------------------------------


def _urls(bill_id: str, vid: str) -> tuple[str, str]:
    url = VERSION_URL.format(bill=bill_id, version=vid)
    return url, url.replace("https://", "http://", 1)


def publish(
    conn: Any,
    store: TextStore,
    docs: Mapping[str, Doc],
    counts: Counter[str],
    *,
    replace: bool = True,
) -> tuple[list[dict[str, str]], set[str]]:
    """Write the text of these bills' versions to every live core version at the same URL
    whose text differs. Returns the versions that failed and the pubinfo bills they belong to,
    so one bad version stops nothing and the runner can keep those bills pending.

    `replace` is for the runner, which reads the newest zip: a differing stored text is a
    correction. The backfill command passes False, because an archive may be older than the text
    core holds; it then fills only versions with no text."""
    wanted: dict[str, Fields] = {}
    owner: dict[str, str] = {}
    for bill_id, doc in docs.items():
        for vid, fields in text_fields(doc["versions"].items()).items():
            for url in _urls(bill_id, vid):
                wanted[url] = fields
                owner[url] = bill_id
    if not wanted:
        return [], set()
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.bill_id, v.url, v.text_sha256 from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s and v.removed_at is null and v.url = any(%s)"
        " order by v.bill_id, v.ordinal, v.id",
        (CA, sorted(wanted)),
    )
    rows = cur.fetchall()
    conn.commit()
    errors: list[dict[str, str]] = []
    failed: set[str] = set()
    for version_id, bill_id, url, stored in rows:
        fields = wanted[url]
        if stored is not None and bytes(stored).hex() == fields["text_sha256"]:
            counts["text_unchanged"] += 1
            continue
        if stored is not None and not replace:
            counts["text_kept"] += 1
            continue
        try:
            body = store.get(text_key(bytes.fromhex(fields["text_sha256"])))
            done = publish_text(
                conn,
                store,
                bill_id=str(bill_id),
                version_id=str(version_id),
                url=url,
                text=BillText(body.decode("utf-8"), (), None),
                source_object_key=fields["text_source"],
                replace=replace,
            )
        except Exception as e:  # noqa: BLE001 - one bad version must not stop the others
            conn.rollback()
            errors.append({"ref": str(version_id), "error": f"{type(e).__name__}: {e}"})
            failed.add(owner[url])
            continue
        counts["texts_written" if done.fetched else "text_kept"] += 1
    return errors, failed


# --- the backfill command ------------------------------------------------------------------------


def publish_in_parallel(
    connect: Callable[[], Any],
    store: TextStore,
    docs: Mapping[str, Doc],
    counts: Counter[str],
    *,
    writers: int,
    batch: int = 10,
) -> list[dict[str, str]]:
    """The backfill's `publish` (no replacing) on `writers` connections at once. Each writer
    takes whole bills, so the versions of one bill are always written by one connection, in
    order, and `publish_text`'s per-bill lock never waits on another writer. Returns the
    versions that failed; a writer that cannot connect, or a batch whose lookup fails, fails
    those bills and no others, so the run is never marked complete without them.

    A stop (the run guard's SystemExit on TERM, or any error in the calling thread) tells every
    writer to finish its current batch and quit, waits for them, and is raised again. Batches
    are small so that takes seconds, inside systemd's stop timeout."""
    bills = sorted(docs)
    shares = [bills[i::writers] for i in range(writers)]
    lock = threading.Lock()
    stop = threading.Event()
    errors: list[dict[str, str]] = []

    def fail(refs: Iterable[str], e: BaseException) -> list[dict[str, str]]:
        return [{"ref": b, "error": f"{type(e).__name__}: {e}"} for b in refs]

    def write(share: list[str]) -> None:
        mine: Counter[str] = Counter()
        failed: list[dict[str, str]] = []
        try:
            conn = connect()
        except Exception as e:  # noqa: BLE001 - report it with the bills it held
            failed = fail(share, e)
        else:
            try:
                for start in range(0, len(share), batch):
                    if stop.is_set():
                        break
                    part = {b: docs[b] for b in share[start : start + batch]}
                    try:
                        failed += publish(conn, store, part, mine, replace=False)[0]
                    except Exception as e:  # noqa: BLE001 - one failed batch stops no other
                        conn.rollback()
                        failed += fail(part, e)
            finally:
                conn.close()
        with lock:
            counts.update(mine)
            errors.extend(failed)

    threads = [
        threading.Thread(target=write, args=(share,), name=f"ca-text-writer:{i}", daemon=True)
        for i, share in enumerate(shares)
        if share
    ]
    for t in threads:
        t.start()
    try:
        for t in threads:
            while t.is_alive():
                t.join(timeout=1)  # a timed wait, so the run guard's signal is handled here
    except BaseException:
        stop.set()
        for t in threads:
            t.join()
        raise
    return errors


def docs_of(rows: Iterable[Row], texts: Mapping[str, Fields]) -> dict[str, Doc]:
    """The version rows that have text, as documents by pubinfo bill id."""
    docs: dict[str, Doc] = {}
    for row in rows:
        vid = str(row["bill_version_id"])
        bill_id = str(row["bill_id"] or bill_of_version(vid) or "")
        if vid in texts and bill_id:
            docs.setdefault(bill_id, {"versions": {}})["versions"][vid] = dict(texts[vid])
    return docs


def load_zip(
    conn: Any,
    store: TextStore,
    client: Any,
    url: str,
    *,
    now: datetime | None = None,
    connect: Callable[[], Any] | None = None,
    writers: int = 1,
    uploads: int = 1,
) -> tuple[int, Counter[str], list[dict[str, str]]]:
    """Fetch one pubinfo zip, store it raw (rule 3), and write the text of every version core
    holds at the matching URL with no text yet. A version that has text keeps it (`text_kept`),
    since the zip may be an archive older than that text. Returns the run id, its counts, and
    its errors.

    `uploads` texts go to object storage at once, and with `connect`, `writers` extra
    connections write versions at once; `conn` keeps the run row. One at a time, a full dump
    took hours, nearly all of it waiting on single round trips (decision 0272)."""
    counts: Counter[str] = Counter()
    run_id = start_run(conn, SOURCE, CA, "backfill")
    errors: list[dict[str, str]] = []
    try:
        resp = client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        fetched = now or datetime.now(UTC)
        part = RawPart("text", url, fetched, resp.status, resp.media_type, resp.body)
        ref = RawRef(SOURCE, f"text/{url.rsplit('/', 1)[-1]}")
        store_raw(conn, store, run_id, RawObject(ref, (part,)))
        body = part.body
        del part, resp
        rows = read_zip(body, tables=("BILL_VERSION_TBL",)).get("BILL_VERSION_TBL", [])
        source_key = object_key(SOURCE, hashlib.sha256(body).digest())
        texts = read_texts(store, body, rows, {}, source_key, counts, uploads=uploads)
        del body
        docs = docs_of(rows, texts)
        if connect is not None and writers > 1:
            errors += publish_in_parallel(connect, store, docs, counts, writers=writers)
        else:
            bills = sorted(docs)
            for start in range(0, len(bills), 250):
                batch = {b: docs[b] for b in bills[start : start + 250]}
                errors += publish(conn, store, batch, counts, replace=False)[0]
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", dict(counts), [{"ref": url, "error": str(e)}])
        raise
    finish_run(conn, run_id, "partial" if errors else "succeeded", dict(counts), errors)
    return run_id, counts, errors


# The backfill's defaults. Four writers stay inside the normalizer's pooled connections with the
# archbox jobs' four kc-slot connections and the text fleet's three (decision 0281).
WRITERS = 4
UPLOADS = 16


def main(argv: list[str]) -> int:
    args = list(argv)
    opts = {"--writers": WRITERS, "--uploads": UPLOADS}
    for flag in opts:
        if flag in args:
            i = args.index(flag)
            opts[flag] = int(args[i + 1])
            del args[i : i + 2]
    if (
        len(args) != 1
        or not args[0].startswith("https://downloads.leginfo.legislature.ca.gov/")
        or min(opts.values()) < 1
    ):
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    client = PoliteClient(live_user_agent())
    db_url = normalizer_url()
    conn = connect(db_url)
    try:
        run_id, counts, errors = load_zip(
            conn,
            raw_store(),
            client,
            args[0],
            connect=lambda: connect(db_url),
            writers=opts["--writers"],
            uploads=opts["--uploads"],
        )
    finally:
        conn.close()
    print(f"run {run_id} {SOURCE} text: {dict(counts)}")
    for error in errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
