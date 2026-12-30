"""Read a jurisdiction's stored bill PDFs again, with no new fetch (K-358, decision 0429).

    python -m kestrel_ingest.text.reread --jurisdiction mt [--limit N] [--dry-run]

A fix to the PDF reading (`pdf_lines`) changes nothing for a version whose text is already
stored: neither the backlog nor a `fetch_text` job reads it again. Montana's PDFs print a margin
number on their blank lines, and before K-358 the reader stopped at the first one, so each
Montana version stored only its first line or two. Rule 3 keeps every payload, so this command
reads each stored PDF again instead of fetching it:

* It takes the live versions of the jurisdiction whose text came from a stored PDF (a
  `pdf_object_key`, a page count, not OCR), reads the payload from object storage, and reads its
  text with `fetch.read_text`, as the fetch job does.
* A text that comes out the same writes nothing (rule 4). A different text is published with
  `replace` through `fetch.publish_texts`, the fleet's writer: the text, line map, sections and
  neighbour diffs, under the bill's lock. A version an amendment draft uses keeps its sections
  (decision 0280). Text is not part of a bill snapshot, so no event and no delivery is written
  (rule 5), and no request goes to the legislature.
* `--dry-run` reads and compares, and writes nothing.

Connects as the normalizer (rule 2) and reads object storage as the text worker does.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest.text.after_enactment import is_session_law
from kestrel_ingest.text.fetch import FetchResult, Publish, TextStore, publish_texts, read_text

# Versions read and published per round.
BATCH = 200

_STORED = """
select v.id::text, v.bill_id::text, v.url, v.pdf_object_key, v.text_sha256
from core.bill_versions v
join core.bills b on b.id = v.bill_id
where b.jurisdiction_id = %s
  and v.removed_at is null
  and v.text_object_key is not null
  and v.pdf_object_key is not null
  and v.page_count is not null
  and not v.text_from_ocr
  and v.id::text > %s
order by v.id::text
limit %s
"""


@dataclass
class Counts:
    read: int = 0
    same: int = 0
    replaced: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


def reread(
    conn: Any,
    store: TextStore,
    jurisdiction: str,
    *,
    limit: int | None = None,
    dry_run: bool = False,
) -> Counts:
    counts = Counts()
    after = ""
    while limit is None or counts.read < limit:
        size = BATCH if limit is None else min(BATCH, limit - counts.read)
        cur = conn.cursor()
        cur.execute(_STORED, (jurisdiction, after, size))
        rows = cur.fetchall()
        conn.commit()
        if not rows:
            break
        after = str(rows[-1][0])
        items: list[Publish] = []
        for version_id, bill_id, url, pdf_key, stored_sha in rows:
            counts.read += 1
            try:
                body = store.get(str(pdf_key))
                if not body.startswith(b"%PDF-"):
                    counts.same += 1  # an HTML page or a Word file: no PDF reading to redo
                    continue
                text = read_text(str(url), body, "application/pdf")
            except Exception as e:  # noqa: BLE001 - this version's error; the run goes on
                counts.failed += 1
                counts.errors.append(f"{version_id}: {type(e).__name__}: {e}"[:300])
                continue
            sha = hashlib.sha256(text.text.encode("utf-8")).digest()
            if stored_sha is not None and bytes(stored_sha) == sha:
                counts.same += 1
                continue
            items.append(
                Publish(
                    bill_id,
                    version_id,
                    str(url),
                    text,
                    str(pdf_key),
                    enactment=is_session_law(str(url)),
                    replace=True,
                )
            )
        if dry_run:
            counts.replaced += len(items)
            continue
        for p, r in zip(items, publish_texts(conn, store, items), strict=True):
            if isinstance(r, FetchResult):
                counts.replaced += 1
            else:
                counts.failed += 1
                counts.errors.append(f"{p.version_id}: {type(r).__name__}: {r}"[:300])
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jurisdiction", required=True, help="two-letter state code")
    parser.add_argument("--limit", type=int, help="read at most this many versions")
    parser.add_argument("--dry-run", action="store_true", help="read and compare, write nothing")
    args = parser.parse_args(argv)

    from kestrel_ingest.db import connect
    from kestrel_ingest.text.backfill import jurisdiction_id
    from kestrel_ingest.text.worker import _normalizer_url, _store

    conn, store = connect(_normalizer_url()), _store()
    try:
        c = reread(
            conn, store, jurisdiction_id(args.jurisdiction), limit=args.limit, dry_run=args.dry_run
        )
    finally:
        conn.close()
    verb = "would replace" if args.dry_run else "replaced"
    print(f"read {c.read}; same {c.same}; {verb} {c.replaced}; failed {c.failed}")
    for e in c.errors[:20]:
        print(f"  {e}", file=sys.stderr)
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
