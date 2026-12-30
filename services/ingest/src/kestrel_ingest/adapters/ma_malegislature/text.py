"""Massachusetts version text from the General Court's keyless API (K-248, decision 0323).

    python -m kestrel_ingest.adapters.ma_malegislature.text [--minutes 55]

A Massachusetts bill has one printed version, which Kestrel links as the bill page's PDF
(`https://malegislature.gov/Bills/194/H4585.pdf`, from `bills.py` and from Open States). The API's
document (`/api/GeneralCourts/194/Documents/H4585`) carries the same bill's text as plain text in
`DocumentText`, with its title and any emergency preamble, so the text needs neither the PDF nor
OCR of a scanned page. A run reads one document a second (rules 12 and 13; robots.txt allows the
API).

* **Matching.** The version's URL names the court and the document (`194/H4585`); the bill's type
  and number must equal the document's (rule 6).
* **What to fetch.** Only versions with no text: a bill's text is printed once and the API gives
  no change date. A document with no text (a report, or a bill not yet printed) is remembered and
  tried again after `RETRY` days; its `fetch_text` job stays with the fleet.
* **Writing.** `text.bulk`, as for Texas: raw first (rule 3), `publish_texts`, jobs settled, no
  event (rules 4 and 5).
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ma_malegislature.bills import MA, document_url, split_key
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from kestrel_ingest.text import bulk
from kestrel_ingest.text.fetch import TextStore
from kestrel_ingest.text.pdf_lines import BillText

SOURCE = "ma-malegislature-text"
RETRY = timedelta(days=7)  # a document with no text is asked again after this

# `https://malegislature.gov/Bills/194/H4585.pdf`, any letter case.
_URL = re.compile(r"malegislature\.gov/Bills/(\d{3})/([HS]\d{1,5})\.pdf$", re.I)
_SPACES = re.compile(r"[ \t ]+")


def key(url: str) -> str | None:
    """The API document a version URL names: '194/H4585'."""
    m = _URL.search(url)
    return f"{m[1]}/{m[2].upper()}" if m else None


def _clean(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    lines = (_SPACES.sub(" ", ln).strip() for ln in value.replace("\r\n", "\n").split("\n"))
    return [ln for ln in lines if ln]


def read_document(body: bytes) -> BillText:
    """A document's text: its title, its emergency preamble when it has one, then the bill, one
    paragraph a line. A document with no text is unreadable, and the fleet keeps its job."""
    doc = json.loads(body)
    if not isinstance(doc, dict):
        raise ValueError("the document is not a JSON object")
    bill = _clean(doc.get("DocumentText"))
    if not bill:
        raise ValueError("the document has no text")
    text = "\n".join([*_clean(doc.get("Title")), *_clean(doc.get("EmergencyPreamble")), *bill])
    return BillText(text, (), None)


def run(
    conn: Any,
    store: TextStore,
    client: Any,
    *,
    minutes: float = 55,
    now: datetime | None = None,
    deadline: bulk.Deadline | None = None,
) -> tuple[int, Counter[str], list[dict[str, str]]]:
    """One run. Returns the run id, its counts and its errors."""
    now = now or datetime.now(UTC)
    deadline = deadline or bulk.Deadline(minutes)
    cursor = load_cursor(conn, SOURCE, MA).value
    run_id = start_run(conn, SOURCE, MA, "live" if cursor.get("runs") else "backfill")
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    queue: list[bulk.Fetched] = []

    def flush() -> None:
        if not queue:
            return
        out = bulk.publish(
            conn, store, run_id, SOURCE, list(queue), counts, note=f"text from {SOURCE}"
        )
        errors.extend(out.errors)
        # A document with no text waits RETRY days; a failed write is tried next run.
        bulk.remember(conn, SOURCE, {u: now.isoformat() for u in out.unreadable})
        queue.clear()

    try:
        found = bulk.targets(conn, MA, key)
        tried = bulk.seen(conn, SOURCE, "https://")
        todo = sorted(
            ((k, ts) for k, ts in found.items() if any(not t.has_text for t in ts)),
            key=lambda kv: (int(kv[0].split("/")[0]), kv[0]),
            reverse=True,
        )
        for k, ts in todo:
            court, doc = k.split("/")
            parts = split_key(doc)
            fill = [t for t in ts if not t.has_text and parts == (t.bill_type, t.number)]
            counts["identity_mismatch"] += sum(1 for t in ts if not t.has_text) - len(fill)
            url = document_url(int(court), doc)
            last = tried.get(url)
            if not fill or (last and now - datetime.fromisoformat(last) < RETRY):
                continue
            if deadline.passed():
                counts["stopped_at_deadline"] = 1
                break
            resp = client.get(url)
            if resp.status != 200:
                counts["missing"] += 1
                errors.append({"ref": url, "error": f"HTTP {resp.status}"})
                continue
            counts["fetched"] += 1
            queue.append(
                bulk.Fetched(
                    tuple(fill),
                    url,
                    datetime.now(UTC),
                    "application/json",
                    resp.body,
                    read_document,
                )
            )
            if len(queue) >= bulk.BATCH:
                flush()
        flush()
        cursor["runs"] = int(cursor.get("runs", 0)) + 1
        save_cursor(conn, SOURCE, MA, Cursor(cursor))
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", dict(counts), [*errors, {"ref": "run", "error": str(e)}])
        raise
    finish_run(conn, run_id, "partial" if errors else "succeeded", dict(counts), errors)
    return run_id, counts, errors


def main(argv: list[str]) -> int:
    args = list(argv)
    minutes = 55.0
    if "--minutes" in args:
        i = args.index("--minutes")
        minutes = float(args[i + 1])
        del args[i : i + 2]
    if args:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(normalizer_url())
    try:
        run_id, counts, errors = run(
            conn, raw_store(), PoliteClient(live_user_agent()), minutes=minutes
        )
    finally:
        conn.close()
    print(f"run {run_id} {SOURCE}: {dict(counts)}")
    for error in errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
